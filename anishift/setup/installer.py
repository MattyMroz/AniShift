"""Download and install external resources per the manifest."""

from __future__ import annotations

import hashlib
import ssl
import subprocess
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import nullcontext
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Final, Literal
from urllib.parse import urlsplit

import httpx

from anishift.errors import ErrorCode, ErrorContext, FatalError
from anishift.platform.binaries import (
    Binary,
    bundled_binary_path,
    external_bin_root,
    is_windows,
    require_binary,
    resolve_binary,
)
from anishift.setup.manifest import Resource, load_manifest
from anishift.utils.logger import get_logger
from anishift.utils.rich_console import MultiProgressManager, ProgressBarManager

__all__ = [
    "RETRY_WAITS_S",
    "HashMismatchError",
    "InstallCancelledError",
    "InstallerError",
    "ResourceOutcome",
    "ResourceResult",
    "ensure_binary",
    "ensure_resource",
    "extract_members",
    "install_resource",
    "is_installed",
    "run_setup",
    "sha256_file",
]

# ── Constants ─────────────────────────────────────────────────────────────────

_CHUNK_SIZE: Final[int] = 1 << 20
"""Bytes of a file hashed at once (1 MiB)."""

RETRY_WAITS_S: Final[tuple[float, ...]] = (2.0, 4.0, 8.0)
"""Waits before the 3 repeats of a broken download in `anishift setup`, which pays them 4 times without a network."""

_DOWNLOAD_TIMEOUT: Final[float] = 30.0
"""Per-operation (connect/read/write) HTTP timeout in seconds, and the period :data:`_STALL_BYTES` is counted over."""

_STALL_BYTES: Final[int] = 300_000
"""Fewest bytes of a live download per period; at this 10 kB/s the largest archive would take over 7 hours."""

_TRANSIENT_ERRORS: Final[tuple[type[httpx.HTTPError], ...]] = (
    httpx.TimeoutException,
    httpx.NetworkError,
    httpx.RemoteProtocolError,
)
"""Faults of the connection that a repeated download may not meet again."""

_TRANSIENT_REFUSALS: Final[frozenset[int]] = frozenset({HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.TOO_MANY_REQUESTS})
"""Client-error statuses that ask for a repeat; every status from 500 up does too, also the 618 of GitHub's storage."""

_MAX_PARALLEL: Final[int] = 2
"""Maximum resources downloaded at the same time."""

_WAIT_POLL_SECONDS: Final[float] = 0.2
"""Future-poll interval that keeps Ctrl+C responsive on Windows."""

_EXE_SUFFIX: Final[str] = ".exe"
"""Extension stripped from a member destination to read its binary stem."""

_EXTRACTION_TIMEOUT_S: Final[float] = 60.0
"""Maximum duration of one verified archive member extraction."""

_TOOLCHAIN_LOCK: Final[threading.RLock] = threading.RLock()
"""Serializes preparation and use of the shared extraction executables."""

_EXTRACTORS: Final[dict[str, tuple[str, Binary]]] = {
    "7z": ("7zr", Binary.SEVEN_ZIP_REDUCED),
    "nsis": ("7zip", Binary.SEVEN_ZIP),
}
"""Manifest resources and installed executables needed by non-ZIP archives."""

logger = get_logger(__name__)

# ── Types ─────────────────────────────────────────────────────────────────────

ResourceOutcome = Literal["installed", "skipped", "failed", "unavailable", "cancelled"]
"""What happened to one resource during a setup run."""

DownloadFn = Callable[[Resource, Path], None]
"""Downloads a resource's archive to the given target path."""

ProgressFn = Callable[[int], None]
"""Advances the shared progress bar by a number of bytes."""

RepeatFn = Callable[[int], None]
"""Shows the user the number of the attempt that a broken download waits for."""


class InstallerError(FatalError):
    """Raised when installing a resource fails."""


class HashMismatchError(InstallerError):
    """Raised when a downloaded archive fails SHA256 verification."""


class InstallCancelledError(InstallerError):
    """Raised inside a download worker when the user cancelled the run."""


@dataclass(frozen=True, slots=True)
class ResourceResult:
    """Outcome of handling one resource during a setup run."""

    name: str
    outcome: ResourceOutcome
    detail: str


# ── Checks ────────────────────────────────────────────────────────────────────


def sha256_file(path: Path) -> str:
    """Return the SHA256 hex digest of *path*, streamed in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def is_installed(resource: Resource, dest_root: Path) -> bool:
    """Return ``True`` when every member of *resource* exists and is non-empty."""
    for member in resource.members:
        target = dest_root / member.dest
        if not target.is_file() or target.stat().st_size == 0:
            return False
    return True


# ── Archives ──────────────────────────────────────────────────────────────────


def _fail(message: str) -> InstallerError:
    """Build an :class:`InstallerError` with a consistent context."""
    return InstallerError(
        context=ErrorContext(
            code=ErrorCode.IO_ERROR,
            message=message,
            suggestion="Re-run `anishift setup`",
        ),
    )


def _read_member(archive: Path, resource: Resource, archive_path: str, extractor: Path | None) -> bytes:
    if resource.archive == "raw":
        return archive.read_bytes()
    if resource.archive != "zip":
        return _extract_member(archive, archive_path, extractor)
    try:
        with zipfile.ZipFile(archive) as zf:
            if archive_path not in zf.namelist():
                msg = f"member not found in archive: {archive_path}"
                raise _fail(msg)
            return zf.read(archive_path)
    except zipfile.BadZipFile as exc:
        msg = f"{resource.name}: broken zip archive"
        raise _fail(msg) from exc


def _extract_member(archive: Path, archive_path: str, extractor: Path | None) -> bytes:
    if extractor is None:
        message: str = "Archive extraction requires a prepared executable"
        raise _fail(message)
    try:
        result: subprocess.CompletedProcess[bytes] = subprocess.run(  # noqa: S603 - verified extractor and manifest member
            [str(extractor), "e", "-so", "-y", "-spd", str(archive), archive_path],
            capture_output=True,
            check=False,
            timeout=_EXTRACTION_TIMEOUT_S,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as error:
        message = "Archive member extraction timed out"
        raise _fail(message) from error
    if result.returncode != 0 or not result.stdout:
        message = "Archive member extraction failed or returned an empty member"
        raise _fail(message)
    return result.stdout


def extract_members(archive: Path, resource: Resource, dest_root: Path, *, extractor: Path | None = None) -> None:
    """Extract *resource*'s named members from *archive* into *dest_root*."""
    root = dest_root.resolve()
    for member in resource.members:
        target = (dest_root / member.dest).resolve()
        if not target.is_relative_to(root):
            msg = f"member dest escapes the install root: {member.dest}"
            raise _fail(msg)
        data = _read_member(archive, resource, member.archive_path, extractor)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


# ── Downloads ─────────────────────────────────────────────────────────────────


def _download_repeatedly(
    resource: Resource,
    target: Path,
    *,
    progress: ProgressFn | None = None,
    cancel: Callable[[], bool] | None = None,
    repeat: RepeatFn | None = None,
) -> None:
    _outlast_faults(resource, target, progress=progress, cancel=cancel, repeat=repeat)
    if sha256_file(target) == resource.sha256:
        return
    logger.warning("External resource checksum differs; downloading once more", resource=resource.name)
    _outlast_faults(resource, target, progress=progress, cancel=cancel, repeat=repeat)


def _outlast_faults(
    resource: Resource,
    target: Path,
    *,
    progress: ProgressFn | None,
    cancel: Callable[[], bool] | None,
    repeat: RepeatFn | None,
) -> None:
    for attempt, wait_s in enumerate(RETRY_WAITS_S, start=1):
        try:
            _download_httpx(resource, target, progress=progress, cancel=cancel)
        except httpx.HTTPError as error:
            if not _is_transient(error):
                raise
            logger.warning(
                "External resource download retry scheduled",
                resource=resource.name,
                attempt=attempt,
                delay_s=wait_s,
                error_type=type(error).__name__,
            )
        else:
            return
        if repeat is not None:
            repeat(attempt + 1)
        _pause(wait_s, cancel)
    _download_httpx(resource, target, progress=progress, cancel=cancel)


def _download_httpx(
    resource: Resource,
    target: Path,
    *,
    progress: ProgressFn | None = None,
    cancel: Callable[[], bool] | None = None,
) -> None:
    """Stream *resource*'s archive to *target* over HTTPS in one attempt."""
    _raise_if_cancelled(cancel)
    try:
        with httpx.stream(
            "GET",
            resource.source.url,
            headers={"Accept-Encoding": "identity"},
            follow_redirects=True,
            timeout=_DOWNLOAD_TIMEOUT,
        ) as response:
            response.raise_for_status()
            _save(response, target, progress=progress, cancel=cancel)
    except httpx.ConnectError as error:
        refusal: ssl.SSLCertVerificationError | None = _untrusted_certificate(error)
        if refusal is None:
            raise
        message: str = f"the certificate of {error.request.url.host} is not trusted: {refusal.verify_message}"
        raise httpx.ConnectError(message, request=error.request) from refusal
    _raise_if_cancelled(cancel)


def _save(
    response: httpx.Response,
    target: Path,
    *,
    progress: ProgressFn | None,
    cancel: Callable[[], bool] | None,
) -> None:
    if progress is not None and target.exists():
        progress(-target.stat().st_size)
    with target.open("wb") as handle:
        for chunk in _live_chunks(response):
            _raise_if_cancelled(cancel)
            handle.write(chunk)
            if progress is not None:
                progress(len(chunk))


def _live_chunks(response: httpx.Response) -> Iterator[bytes]:
    started: float = time.monotonic()
    received: int = 0
    for chunk in response.iter_raw():
        yield chunk
        received += len(chunk)
        elapsed: float = time.monotonic() - started
        if elapsed < _DOWNLOAD_TIMEOUT:
            continue
        if received < _STALL_BYTES:
            message: str = f"the server sent only {received} bytes in {elapsed:.0f} s"
            raise httpx.ReadTimeout(message, request=response.request)
        started += elapsed
        received = 0


def _is_transient(error: httpx.HTTPError) -> bool:
    if isinstance(error, httpx.HTTPStatusError):
        status: int = error.response.status_code
        return status in _TRANSIENT_REFUSALS or status >= HTTPStatus.INTERNAL_SERVER_ERROR
    return isinstance(error, _TRANSIENT_ERRORS) and _untrusted_certificate(error) is None


def _untrusted_certificate(error: BaseException) -> ssl.SSLCertVerificationError | None:
    cause: BaseException | None = error
    while cause is not None and not isinstance(cause, ssl.SSLCertVerificationError):
        # httpcore raises its error "from None", which leaves the ssl error only in __context__.
        cause = cause.__cause__ or cause.__context__
    return cause


def _pause(wait_s: float, cancel: Callable[[], bool] | None) -> None:
    end: float = time.monotonic() + wait_s
    while (left := end - time.monotonic()) > 0:
        _raise_if_cancelled(cancel)
        time.sleep(min(left, _WAIT_POLL_SECONDS))


def _raise_if_cancelled(cancel: Callable[[], bool] | None) -> None:
    """Stop resource preparation at a cooperative cancellation boundary."""
    if cancel is not None and cancel():
        raise InstallCancelledError(
            context=ErrorContext(code=ErrorCode.CANCELLED, message="Resource preparation cancelled"),
        )


# ── Resources ─────────────────────────────────────────────────────────────────


def install_resource(
    resource: Resource,
    *,
    dest_root: Path,
    download: DownloadFn = _download_repeatedly,
    force: bool = False,
) -> ResourceResult:
    """Install one resource, skipping when already present."""
    with _TOOLCHAIN_LOCK if resource.archive != "zip" else nullcontext():
        return _install_resource(resource, dest_root=dest_root, download=download, force=force)


def _install_resource(
    resource: Resource,
    *,
    dest_root: Path,
    download: DownloadFn,
    force: bool,
) -> ResourceResult:
    if not force and is_installed(resource, dest_root):
        logger.debug("External resource installation skipped", resource=resource.name, reason="already_present")
        return ResourceResult(resource.name, "skipped", "already present")

    logger.info("External resource installation started", resource=resource.name, force=force)
    dest_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest_root, ignore_cleanup_errors=True) as tmp:
        tmp_dir: Path = Path(tmp)
        suffix: str = Path(urlsplit(resource.source.url).path).suffix or f".{resource.archive}"
        archive: Path = tmp_dir / f"{resource.name}{suffix}"
        download(resource, archive)

        actual: str = sha256_file(archive)
        if actual != resource.sha256:
            raise HashMismatchError(
                context=ErrorContext(
                    code=ErrorCode.BINARY_HASH_MISMATCH,
                    message=f"{resource.name}: sha256 mismatch — corrupt download or stale manifest",
                    suggestion="Re-run `anishift setup`; if it persists, update external/bin_hashes.json",
                    details={"expected": resource.sha256, "actual": actual},
                ),
            )

        staged: Path = tmp_dir / "staged"
        extractor: Path | None = _prepare_extractor(resource, dest_root, download)
        extract_members(archive, resource, staged, extractor=extractor)
        for member in resource.members:
            final: Path = dest_root / member.dest
            final.parent.mkdir(parents=True, exist_ok=True)
            (staged / member.dest).replace(final)

    logger.info("External resource installation completed", resource=resource.name)
    return ResourceResult(resource.name, "installed", "downloaded and verified")


def _prepare_extractor(resource: Resource, dest_root: Path, download: DownloadFn) -> Path | None:
    dependency: tuple[str, Binary] | None = _EXTRACTORS.get(resource.archive)
    if dependency is None:
        return None
    name, binary = dependency
    helper: Resource = next(entry for entry in load_manifest() if entry.name == name)
    install_resource(helper, dest_root=dest_root, download=download)
    return bundled_binary_path(binary, root=dest_root).resolve()


def _install_single(
    resource: Resource,
    dest_root: Path,
    *,
    show_progress: bool,
    progress: ProgressFn | None,
    cancel: Callable[[], bool] | None,
) -> None:
    """Install one resource with optional terminal and byte progress observers."""
    with (
        ProgressBarManager(
            f"Downloading {resource.name}",
            total=resource.size_bytes,
            bar="blocks",
            show_download=True,
            show_speed=True,
            show_percentage=True,
            show_elapsed=True,
            show_eta=False,
            show_spinner=False,
        )
        if show_progress
        else nullcontext()
    ) as bar:

        def advance(amount: int) -> None:
            if bar is not None:
                bar.advance(amount)
            if progress is not None:
                progress(amount)

        def _download(res: Resource, target: Path) -> None:
            _download_httpx(res, target, progress=advance, cancel=cancel)
            _raise_if_cancelled(cancel)

        install_resource(resource, dest_root=dest_root, download=_download)


def ensure_resource(  # noqa: PLR0913 - optional install boundary controls
    name: str,
    *,
    resources: tuple[Resource, ...] | None = None,
    dest_root: Path | None = None,
    show_progress: bool = True,
    progress: ProgressFn | None = None,
    cancel: Callable[[], bool] | None = None,
) -> None:
    """Ensure one manifest resource is installed, downloading it on demand."""
    _raise_if_cancelled(cancel)
    loaded = resources if resources is not None else load_manifest()
    root = dest_root if dest_root is not None else external_bin_root()
    resource = next((entry for entry in loaded if entry.name == name), None)
    if resource is None:
        raise InstallerError(
            context=ErrorContext(
                code=ErrorCode.CONFIG_INVALID,
                message=f"unknown resource: {name}",
                suggestion="Fix the resource name or add it to external/bin_hashes.json",
            ),
        )
    if resource.kind == "binary" and not is_windows():
        return
    if is_installed(resource, root):
        return
    try:
        _install_single(resource, root, show_progress=show_progress, progress=progress, cancel=cancel)
    except httpx.HTTPError as exc:
        raise InstallerError(
            context=ErrorContext(
                code=ErrorCode.NETWORK_ERROR,
                message=f"{name}: download failed: {exc}",
                suggestion="Check your internet connection, then retry or run `anishift setup`",
            ),
        ) from exc
    except OSError as exc:
        raise InstallerError(
            context=ErrorContext(
                code=ErrorCode.IO_ERROR,
                message=f"{name}: install failed: {exc}",
                suggestion="Check disk space and permissions, then run `anishift setup`",
            ),
        ) from exc


def _resource_for(binary: Binary, resources: tuple[Resource, ...]) -> str | None:
    """Return the name of the resource whose members install *binary*."""
    for resource in resources:
        for member in resource.members:
            stem = Path(member.dest).name.removesuffix(_EXE_SUFFIX)
            if stem == binary.value:
                return resource.name
    return None


def ensure_binary(
    binary: Binary,
    *,
    show_progress: bool = True,
    progress: ProgressFn | None = None,
    cancel: Callable[[], bool] | None = None,
) -> Path:
    """Return *binary*'s path, installing its resource first when missing."""
    _raise_if_cancelled(cancel)
    path = resolve_binary(binary)
    if path is not None:
        return path
    resource_name = _resource_for(binary, load_manifest())
    if resource_name is not None:
        ensure_resource(resource_name, show_progress=show_progress, progress=progress, cancel=cancel)
    _raise_if_cancelled(cancel)
    return require_binary(binary)


# ── Setup runs ────────────────────────────────────────────────────────────────


def _result_of(name: str, future: Future[ResourceResult]) -> ResourceResult:
    """Map one worker future to a :class:`ResourceResult`, never raising."""
    try:
        result = future.result()
    except InstallCancelledError:
        return ResourceResult(name, "cancelled", "download interrupted — will retry on next start")
    except InstallerError as exc:
        return ResourceResult(name, "failed", str(exc))
    except httpx.HTTPError as exc:
        return ResourceResult(name, "failed", f"download failed: {exc}")
    except OSError as exc:
        return ResourceResult(name, "failed", f"install failed: {exc}")
    return result


def _collect(futures: dict[str, Future[ResourceResult]]) -> dict[str, ResourceResult]:
    """Turn finished worker futures into a name-keyed result map."""
    return {name: _result_of(name, future) for name, future in futures.items()}


def _install_parallel(
    to_install: list[Resource],
    dest_root: Path,
    *,
    force: bool,
    show_progress: bool,
) -> dict[str, ResourceResult]:
    """Download and install *to_install* in parallel, one progress bar per resource."""
    if not show_progress:
        return _install_parallel_silent(to_install, dest_root, force=force)
    cancel = threading.Event()
    futures: dict[str, Future[ResourceResult]] = {}
    try:
        with (
            MultiProgressManager(show_download=True) as bar,
            ThreadPoolExecutor(max_workers=_MAX_PARALLEL) as pool,
        ):
            tasks = {resource.name: bar.add_task(resource.name, total=resource.size_bytes) for resource in to_install}

            def _download_for(resource: Resource) -> DownloadFn:
                task = tasks[resource.name]

                def _download(res: Resource, target: Path) -> None:
                    def _advance(amount: int) -> None:
                        bar.advance(task, amount)

                    def _show(attempt: int) -> None:
                        attempts: int = len(RETRY_WAITS_S) + 1
                        bar.update_description(task, f"{resource.name}: attempt {attempt}/{attempts}")

                    try:
                        _download_repeatedly(res, target, progress=_advance, cancel=cancel.is_set, repeat=_show)
                    finally:
                        bar.update_description(task, resource.name)
                    bar.update(task, res.size_bytes)

                return _download

            futures = {
                resource.name: pool.submit(
                    install_resource,
                    resource,
                    dest_root=dest_root,
                    download=_download_for(resource),
                    force=force,
                )
                for resource in to_install
            }
            pending = set(futures.values())
            try:
                while pending:
                    _done, pending = wait(pending, timeout=_WAIT_POLL_SECONDS)
            except KeyboardInterrupt:
                cancel.set()
                raise
    except KeyboardInterrupt:
        return _collect(futures)
    return _collect(futures)


def _install_parallel_silent(
    to_install: list[Resource],
    dest_root: Path,
    *,
    force: bool,
) -> dict[str, ResourceResult]:
    futures: dict[str, Future[ResourceResult]] = {}
    with ThreadPoolExecutor(max_workers=_MAX_PARALLEL) as pool:
        futures = {
            resource.name: pool.submit(
                install_resource,
                resource,
                dest_root=dest_root,
                force=force,
            )
            for resource in to_install
        }
    return _collect(futures)


def run_setup(
    *,
    force: bool = False,
    resources: tuple[Resource, ...] | None = None,
    dest_root: Path | None = None,
    show_progress: bool = True,
) -> list[ResourceResult]:
    """Install every manifest resource up front; never crash the caller."""
    loaded = resources if resources is not None else load_manifest()
    root = dest_root if dest_root is not None else external_bin_root()
    logger.info("Setup run started", resource_count=len(loaded), force=force)

    results: dict[str, ResourceResult] = {}
    to_install: list[Resource] = []
    for resource in loaded:
        if resource.kind == "binary" and not is_windows():
            results[resource.name] = ResourceResult(resource.name, "unavailable", "install via your OS package manager")
        elif not force and is_installed(resource, root):
            results[resource.name] = ResourceResult(resource.name, "skipped", "already present")
        else:
            to_install.append(resource)

    if to_install:
        results.update(_install_parallel(to_install, root, force=force, show_progress=show_progress))
    ordered = [results[resource.name] for resource in loaded]
    logger.info(
        "Setup run completed",
        installed=sum(result.outcome == "installed" for result in ordered),
        skipped=sum(result.outcome == "skipped" for result in ordered),
        failed=sum(result.outcome == "failed" for result in ordered),
        cancelled=sum(result.outcome == "cancelled" for result in ordered),
        unavailable=sum(result.outcome == "unavailable" for result in ordered),
    )
    return ordered
