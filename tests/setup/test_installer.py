from __future__ import annotations

import errno
import hashlib
import ssl
import threading
import time
import zipfile
from collections.abc import Iterator
from contextlib import nullcontext
from dataclasses import replace
from http.server import BaseHTTPRequestHandler
from itertools import accumulate
from pathlib import Path

import httpx
import pytest
from conftest import HANG_GUARD_S
from download_support import Reply, broken_halfway, dripping, serving, silent, status, whole

from anishift.errors import ErrorCode
from anishift.platform import binaries
from anishift.platform.binaries import Binary, BinaryNotFoundError
from anishift.setup import installer
from anishift.setup.installer import (
    HashMismatchError,
    InstallCancelledError,
    InstallerError,
    ResourceResult,
    ensure_binary,
    ensure_resource,
    extract_members,
    install_resource,
    is_installed,
    run_setup,
    sha256_file,
)
from anishift.setup.manifest import Member, Resource, UrlSource
from anishift.utils.rich_console import MultiProgressManager


def _zip(tmp_path: Path, entries: dict[str, bytes], name: str = "pkg.zip") -> Path:
    archive = tmp_path / name
    with zipfile.ZipFile(archive, "w") as zf:
        for entry, data in entries.items():
            zf.writestr(entry, data)
    return archive


def _resource(archive: Path, members: list[Member], name: str = "tool") -> Resource:
    return Resource(
        name=name,
        kind="binary",
        source=UrlSource(type="url", url=f"https://example.test/{name}.zip"),
        sha256=sha256_file(archive),
        size_bytes=archive.stat().st_size,
        archive="zip",
        members=tuple(members),
    )


def _hosted(archive: Path, url: str) -> Resource:
    resource: Resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    return replace(resource, source=UrlSource(type="url", url=f"{url}/tool.zip"))


class _Clock:
    def __init__(self) -> None:
        self.now: float = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class _Paced(httpx.SyncByteStream):
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *pieces: tuple[float, int]) -> None:
        self.sent: int = 0
        self._pieces: tuple[tuple[float, int], ...] = pieces
        self._clock: _Clock = _Clock()
        request: httpx.Request = httpx.Request("GET", "https://example.test/tool.zip")
        response: httpx.Response = httpx.Response(200, stream=self, request=request)
        monkeypatch.setattr(installer, "time", self._clock)
        monkeypatch.setattr(httpx, "stream", lambda *_, **__: nullcontext(response))

    def __iter__(self) -> Iterator[bytes]:
        for seconds, size in self._pieces:
            self._clock.now += seconds
            self.sent += 1
            yield bytes(size)


def _set_up(monkeypatch: pytest.MonkeyPatch, resource: Resource, dest_root: Path) -> ResourceResult:
    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "RETRY_WAITS_S", (0.0, 0.0, 0.0))
    [result] = run_setup(resources=(resource,), dest_root=dest_root, show_progress=False)
    return result


def test_sha256_file_matches_hashlib(tmp_path: Path) -> None:
    file = tmp_path / "x.bin"
    file.write_bytes(b"hello world")
    assert sha256_file(file) == hashlib.sha256(b"hello world").hexdigest()


def test_interrupted_raw_install_leaves_no_binary_and_retries_verified_bytes(tmp_path: Path) -> None:
    payload: bytes = b"MZ verified bootstrap"
    resource: Resource = Resource(
        name="bootstrap",
        kind="binary",
        source=UrlSource(type="url", url="https://example.test/bootstrap.exe"),
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        archive="raw",
        members=(Member("bootstrap.exe", "7zip/bootstrap.exe"),),
    )
    root: Path = tmp_path / "bin"

    def interrupted(_resource: Resource, target: Path) -> None:
        target.write_bytes(payload[:4])
        raise InstallCancelledError

    with pytest.raises(InstallCancelledError):
        install_resource(resource, dest_root=root, download=interrupted)
    assert not is_installed(resource, root)

    def completed(_resource: Resource, target: Path) -> None:
        assert target.suffix == ".exe"
        target.write_bytes(payload)

    install_resource(resource, dest_root=root, download=completed)
    assert (root / "7zip/bootstrap.exe").read_bytes() == payload


def test_extract_members_writes_dest_tree(tmp_path: Path) -> None:
    archive = _zip(tmp_path, {"root/bin/tool.exe": b"MZbinary", "root/README.txt": b"junk"})
    resource = _resource(archive, [Member("root/bin/tool.exe", "tool/tool.exe")])
    dest_root = tmp_path / "bin"
    extract_members(archive, resource, dest_root)
    assert (dest_root / "tool" / "tool.exe").read_bytes() == b"MZbinary"
    assert not (dest_root / "root").exists()


def test_extract_members_rejects_missing_member(tmp_path: Path) -> None:
    archive = _zip(tmp_path, {"root/other.exe": b"x"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    with pytest.raises(InstallerError, match="member not found"):
        extract_members(archive, resource, tmp_path / "bin")


def test_extract_members_rejects_broken_archive(tmp_path: Path) -> None:
    archive = tmp_path / "pkg.zip"
    archive.write_bytes(b"this is not a zip")
    resource = Resource(
        name="tool",
        kind="binary",
        source=UrlSource(type="url", url="https://example.test/tool.zip"),
        sha256="00" * 32,
        size_bytes=1,
        archive="zip",
        members=(Member("root/tool.exe", "tool/tool.exe"),),
    )
    with pytest.raises(InstallerError, match="broken zip"):
        extract_members(archive, resource, tmp_path / "bin")


def test_is_installed_true_when_all_present(tmp_path: Path) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"x"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    dest = tmp_path / "bin" / "tool"
    dest.mkdir(parents=True)
    (dest / "tool.exe").write_bytes(b"x")
    assert is_installed(resource, tmp_path / "bin") is True


def test_is_installed_false_when_missing(tmp_path: Path) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"x"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    assert is_installed(resource, tmp_path / "bin") is False


def test_is_installed_false_when_empty_file(tmp_path: Path) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"x"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    dest = tmp_path / "bin" / "tool"
    dest.mkdir(parents=True)
    (dest / "tool.exe").write_bytes(b"")
    assert is_installed(resource, tmp_path / "bin") is False


def test_install_resource_skips_when_present(tmp_path: Path) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"x"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    dest_root = tmp_path / "bin"
    (dest_root / "tool").mkdir(parents=True)
    (dest_root / "tool" / "tool.exe").write_bytes(b"x")

    def _never(_resource: Resource, _target: Path) -> None:
        raise AssertionError("download must not be called when already present")

    result = install_resource(resource, dest_root=dest_root, download=_never)
    assert result.outcome == "skipped"


def test_install_resource_downloads_and_extracts(tmp_path: Path) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    dest_root = tmp_path / "bin"

    def _fake(_resource: Resource, target: Path) -> None:
        target.write_bytes(archive.read_bytes())

    result = install_resource(resource, dest_root=dest_root, download=_fake)
    assert result.outcome == "installed"
    assert (dest_root / "tool" / "tool.exe").read_bytes() == b"MZ"


def test_install_resource_force_replaces_existing(tmp_path: Path) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"NEW"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    dest_root = tmp_path / "bin"
    (dest_root / "tool").mkdir(parents=True)
    (dest_root / "tool" / "tool.exe").write_bytes(b"OLD")

    def _fake(_resource: Resource, target: Path) -> None:
        target.write_bytes(archive.read_bytes())

    result = install_resource(resource, dest_root=dest_root, download=_fake, force=True)
    assert result.outcome == "installed"
    assert (dest_root / "tool" / "tool.exe").read_bytes() == b"NEW"


def test_install_resource_rejects_bad_hash(tmp_path: Path) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    resource = Resource(
        name="tool",
        kind="binary",
        source=UrlSource(type="url", url="https://example.test/tool.zip"),
        sha256="00" * 32,
        size_bytes=archive.stat().st_size,
        archive="zip",
        members=(Member("root/tool.exe", "tool/tool.exe"),),
    )
    dest_root = tmp_path / "bin"

    def _fake(_resource: Resource, target: Path) -> None:
        target.write_bytes(archive.read_bytes())

    with pytest.raises(HashMismatchError):
        install_resource(resource, dest_root=dest_root, download=_fake)
    assert not (dest_root / "tool" / "tool.exe").exists()


def test_run_setup_skips_all_without_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"x"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    dest_root = tmp_path / "bin"
    (dest_root / "tool").mkdir(parents=True)
    (dest_root / "tool" / "tool.exe").write_bytes(b"x")

    def _never(_resource: Resource, _target: Path, **_kwargs: object) -> None:
        raise AssertionError("no network calls expected")

    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "_download_httpx", _never)
    results = run_setup(resources=(resource,), dest_root=dest_root)
    assert [r.outcome for r in results] == ["skipped"]


def test_run_setup_reports_unavailable_off_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"x"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    monkeypatch.setattr(installer, "is_windows", lambda: False)
    results = run_setup(resources=(resource,), dest_root=tmp_path / "bin")
    assert [r.outcome for r in results] == ["unavailable"]


def test_run_setup_installs_missing_and_isolates_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    good_archive = _zip(tmp_path, {"root/good.exe": b"MZ"}, name="good.zip")
    good = _resource(good_archive, [Member("root/good.exe", "good/good.exe")], name="good")
    bad = Resource(
        name="bad",
        kind="binary",
        source=UrlSource(type="url", url="https://example.test/bad.zip"),
        sha256="00" * 32,
        size_bytes=good_archive.stat().st_size,
        archive="zip",
        members=(Member("root/good.exe", "bad/bad.exe"),),
    )
    dest_root = tmp_path / "bin"

    def _fake(_resource: Resource, target: Path, **_kwargs: object) -> None:
        target.write_bytes(good_archive.read_bytes())

    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "_download_httpx", _fake)
    results = {r.name: r for r in run_setup(resources=(good, bad), dest_root=dest_root)}
    assert results["good"].outcome == "installed"
    assert results["bad"].outcome == "failed"
    assert (dest_root / "good" / "good.exe").read_bytes() == b"MZ"
    assert not (dest_root / "bad" / "bad.exe").exists()


def test_run_setup_can_install_without_terminal_progress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    dest_root = tmp_path / "bin"

    def _fake_install(
        selected: Resource,
        *,
        dest_root: Path,
        force: bool,
    ) -> ResourceResult:
        del force
        target = dest_root / selected.members[0].dest
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"MZ")
        return ResourceResult(selected.name, "installed", "verified")

    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "install_resource", _fake_install)
    monkeypatch.setattr(
        installer,
        "MultiProgressManager",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("progress UI must stay silent")),
    )

    results = run_setup(resources=(resource,), dest_root=dest_root, show_progress=False)

    assert [result.outcome for result in results] == ["installed"]


def test_run_setup_swallows_network_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"x"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])

    def _boom(_resource: Resource, _target: Path, **_kwargs: object) -> None:
        raise httpx.ConnectError("no network")

    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "RETRY_WAITS_S", ())
    monkeypatch.setattr(installer, "_download_httpx", _boom)
    results = run_setup(resources=(resource,), dest_root=tmp_path / "bin")
    assert [r.outcome for r in results] == ["failed"]


def test_run_setup_waits_longer_before_each_of_3_repeats(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"x"})
    resource: Resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    clock: _Clock = _Clock()
    attempts: list[float] = []

    def _boom(_resource: Resource, _target: Path, **_kwargs: object) -> None:
        attempts.append(clock.now)
        raise httpx.ConnectError("no network")

    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "time", clock)
    monkeypatch.setattr(installer, "_download_httpx", _boom)
    run_setup(resources=(resource,), dest_root=tmp_path / "bin", show_progress=False)

    waits: tuple[float, ...] = installer.RETRY_WAITS_S
    assert len(attempts) == 4
    assert attempts == pytest.approx([0.0, *accumulate(waits)])
    assert list(waits) == sorted(waits)
    assert waits[0] >= 1.0
    assert 4 * sum(waits) <= 60.0


def test_run_setup_shows_the_attempt_of_a_repeated_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    resource: Resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    faults: list[httpx.HTTPError] = [httpx.ReadTimeout("silent"), httpx.ConnectError("refused")]
    labels: list[str] = []

    def _recover(_resource: Resource, target: Path, **_kwargs: object) -> None:
        if faults:
            raise faults.pop()
        target.write_bytes(archive.read_bytes())

    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "RETRY_WAITS_S", (0.0, 0.0, 0.0))
    monkeypatch.setattr(installer, "_download_httpx", _recover)
    monkeypatch.setattr(MultiProgressManager, "update_description", lambda _bar, _task, label: labels.append(label))
    results = run_setup(resources=(resource,), dest_root=tmp_path / "bin")

    assert [result.outcome for result in results] == ["installed"]
    assert labels == ["tool: attempt 2/4", "tool: attempt 3/4", "tool"]


def test_download_keeps_a_slow_connection_that_still_sends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    resource: Resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    _Paced(monkeypatch, *[(10.0, 120_000)] * 30)

    installer._download_httpx(resource, tmp_path / "download")

    assert (tmp_path / "download").stat().st_size == 30 * 120_000


def test_download_ends_when_a_fast_start_turns_into_dripping(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    resource: Resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    paced: _Paced = _Paced(monkeypatch, *[(1.0, 1_000_000)] * 5, *[(10.0, 1)] * 100)

    with pytest.raises(httpx.ReadTimeout):
        installer._download_httpx(resource, tmp_path / "download")

    assert paced.sent < 15


def test_download_cancelled_between_chunks_takes_no_more(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    resource: Resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    paced: _Paced = _Paced(monkeypatch, *[(0.1, 10)] * 100)

    with pytest.raises(InstallCancelledError):
        installer._download_httpx(resource, tmp_path / "download", cancel=lambda: paced.sent >= 3)

    assert paced.sent == 3


@pytest.mark.integration
def test_run_setup_does_not_repeat_a_download_with_an_untrusted_certificate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    handshakes: list[str] = []

    def _refuse(_context: ssl.SSLContext, *_: object, server_hostname: str, **__: object) -> None:
        handshakes.append(server_hostname)
        refusal: ssl.SSLCertVerificationError = ssl.SSLCertVerificationError(1, "certificate verify failed")
        refusal.verify_message = "self-signed certificate"
        raise refusal

    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", _refuse)
    with serving(whole(archive.read_bytes())) as host:
        resource: Resource = _hosted(archive, host.url.replace("http:", "https:"))
        result: ResourceResult = _set_up(monkeypatch, resource, tmp_path / "bin")

    assert result.outcome == "failed"
    assert "the certificate of 127.0.0.1 is not trusted: self-signed certificate" in result.detail
    assert handshakes == ["127.0.0.1"]


@pytest.mark.integration
def test_run_setup_repeats_a_download_after_a_refused_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})

    with serving(whole(archive.read_bytes()), listening=False) as host:
        monkeypatch.setattr(installer, "_pause", lambda *_: host.listen())
        result: ResourceResult = _set_up(monkeypatch, _hosted(archive, host.url), tmp_path / "bin")

    assert result.outcome == "installed", result.detail
    assert host.requests == 1


@pytest.mark.integration
def test_download_asks_for_the_file_without_compression(tmp_path: Path) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    accepted: list[str | None] = []

    def _note(handler: BaseHTTPRequestHandler) -> None:
        accepted.append(handler.headers["Accept-Encoding"])
        whole(archive.read_bytes())(handler)

    with serving(_note) as host:
        installer._download_httpx(_hosted(archive, host.url), tmp_path / "download")

    assert accepted == ["identity"]


@pytest.mark.integration
def test_run_setup_repeats_a_download_broken_halfway(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    payload: bytes = archive.read_bytes()

    with serving(broken_halfway(payload), whole(payload)) as host:
        result: ResourceResult = _set_up(monkeypatch, _hosted(archive, host.url), tmp_path / "bin")

    assert result.outcome == "installed", result.detail
    assert host.requests == 2
    assert (tmp_path / "bin" / "tool" / "tool.exe").read_bytes() == b"MZ"


@pytest.mark.integration
@pytest.mark.parametrize("code", [408, 429, 500, 503, 618])
def test_run_setup_repeats_a_download_refused_for_a_moment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})

    with serving(status(code), whole(archive.read_bytes())) as host:
        result: ResourceResult = _set_up(monkeypatch, _hosted(archive, host.url), tmp_path / "bin")

    assert result.outcome == "installed", result.detail
    assert host.requests == 2


@pytest.mark.integration
@pytest.mark.parametrize("code", [403, 404, 410])
def test_run_setup_does_not_repeat_a_download_refused_for_good(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})

    with serving(status(code), whole(archive.read_bytes())) as host:
        result: ResourceResult = _set_up(monkeypatch, _hosted(archive, host.url), tmp_path / "bin")

    assert result.outcome == "failed"
    assert str(code) in result.detail
    assert host.requests == 1


@pytest.mark.integration
def test_run_setup_gives_up_after_the_last_attempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})

    with serving(broken_halfway(archive.read_bytes())) as host:
        result: ResourceResult = _set_up(monkeypatch, _hosted(archive, host.url), tmp_path / "bin")

    assert result.outcome == "failed"
    assert host.requests == 4
    assert list((tmp_path / "bin").iterdir()) == []


@pytest.mark.integration
@pytest.mark.parametrize("reply", [silent, dripping])
def test_run_setup_ends_when_the_server_falls_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reply: Reply
) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    results: list[ResourceResult] = []
    monkeypatch.setattr(installer, "_DOWNLOAD_TIMEOUT", 0.3)

    with serving(reply) as host:
        resource: Resource = _hosted(archive, host.url)
        setup: threading.Thread = threading.Thread(
            target=lambda: results.append(_set_up(monkeypatch, resource, tmp_path / "bin")), daemon=True
        )
        setup.start()
        setup.join(HANG_GUARD_S)

        assert [result.outcome for result in results] == ["failed"]
        assert host.asked(4)
        assert host.everyone_left()

    assert host.requests == 4
    assert list((tmp_path / "bin").iterdir()) == []


@pytest.mark.integration
@pytest.mark.parametrize(("wrong", "outcome"), [(1, "installed"), (2, "failed")])
def test_run_setup_downloads_a_wrong_archive_only_once_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrong: int, outcome: str
) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})

    with serving(*[whole(b"mirror page")] * wrong, whole(archive.read_bytes())) as host:
        result: ResourceResult = _set_up(monkeypatch, _hosted(archive, host.url), tmp_path / "bin")

    assert result.outcome == outcome, result.detail
    assert host.requests == 2


@pytest.mark.integration
def test_repeated_download_counts_its_bytes_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    payload: bytes = archive.read_bytes()
    observed: list[int] = []
    monkeypatch.setattr(installer, "RETRY_WAITS_S", (0.0, 0.0, 0.0))

    with serving(broken_halfway(payload), status(503), whole(b"mirror page"), whole(payload)) as host:
        installer._download_repeatedly(_hosted(archive, host.url), tmp_path / "download", progress=observed.append)

    assert host.requests == 4
    assert sum(observed) == len(payload)


@pytest.mark.integration
def test_repeated_download_stops_when_the_disk_refuses(tmp_path: Path) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})

    def full(_amount: int) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    with serving(whole(archive.read_bytes())) as host, pytest.raises(OSError, match="No space left"):
        installer._download_repeatedly(_hosted(archive, host.url), tmp_path / "download", progress=full)

    assert host.requests == 1


@pytest.mark.integration
def test_run_setup_interrupted_between_attempts_stops_without_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "RETRY_WAITS_S", (2 * HANG_GUARD_S,))
    started: float = time.monotonic()

    with serving(status(503)) as host:

        def _interrupt(*_: object, **__: object) -> None:
            assert host.asked(1)
            raise KeyboardInterrupt

        monkeypatch.setattr(installer, "wait", _interrupt)
        results = run_setup(resources=(_hosted(archive, host.url),), dest_root=tmp_path / "bin")

    assert [result.outcome for result in results] == ["cancelled"]
    assert time.monotonic() - started < HANG_GUARD_S


@pytest.mark.integration
@pytest.mark.parametrize("reply", [status(503), whole(b"mirror page")], ids=["busy", "wrong"])
def test_ensure_resource_makes_one_attempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reply: Reply) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    monkeypatch.setattr(installer, "is_windows", lambda: True)

    with serving(reply, whole(archive.read_bytes())) as host:
        resource: Resource = _hosted(archive, host.url)
        with pytest.raises(InstallerError):
            ensure_resource(resource.name, resources=(resource,), dest_root=tmp_path / "bin", show_progress=False)

    assert host.requests == 1


def test_run_setup_marks_cancelled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"x"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])

    def _cancelled(_resource: Resource, _target: Path, **_kwargs: object) -> None:
        raise InstallCancelledError("cancelled")

    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "_download_httpx", _cancelled)
    results = run_setup(resources=(resource,), dest_root=tmp_path / "bin")
    assert [r.outcome for r in results] == ["cancelled"]


def test_ensure_resource_noop_when_installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"x"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    dest_root = tmp_path / "bin"
    (dest_root / "tool").mkdir(parents=True)
    (dest_root / "tool" / "tool.exe").write_bytes(b"x")

    def _never(_resource: Resource, _target: Path, **_kwargs: object) -> None:
        raise AssertionError("no network calls expected")

    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "_download_httpx", _never)
    ensure_resource(resource.name, resources=(resource,), dest_root=dest_root)


def test_ensure_resource_installs_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    dest_root = tmp_path / "bin"

    def _fake(_resource: Resource, target: Path, **_kwargs: object) -> None:
        target.write_bytes(archive.read_bytes())

    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "_download_httpx", _fake)
    ensure_resource(resource.name, resources=(resource,), dest_root=dest_root)
    assert (dest_root / "tool" / "tool.exe").read_bytes() == b"MZ"


def test_ensure_resource_maps_network_error_to_domain_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"x"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    dest_root = tmp_path / "bin"

    def _boom(_resource: Resource, _target: Path, **_kwargs: object) -> None:
        raise httpx.ConnectError("no network")

    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "_download_httpx", _boom)
    with pytest.raises(InstallerError, match="download failed"):
        ensure_resource(resource.name, resources=(resource,), dest_root=dest_root)
    assert not (dest_root / "tool" / "tool.exe").exists()


def test_ensure_resource_propagates_hash_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    resource = Resource(
        name="tool",
        kind="binary",
        source=UrlSource(type="url", url="https://example.test/tool.zip"),
        sha256="00" * 32,
        size_bytes=archive.stat().st_size,
        archive="zip",
        members=(Member("root/tool.exe", "tool/tool.exe"),),
    )

    def _fake(_resource: Resource, target: Path, **_kwargs: object) -> None:
        target.write_bytes(archive.read_bytes())

    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "_download_httpx", _fake)
    with pytest.raises(HashMismatchError):
        ensure_resource("tool", resources=(resource,), dest_root=tmp_path / "bin")


def test_ensure_resource_noop_off_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _zip(tmp_path, {"root/tool.exe": b"x"})
    resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])

    def _never(_resource: Resource, _target: Path, **_kwargs: object) -> None:
        raise AssertionError("no network calls expected off Windows")

    monkeypatch.setattr(installer, "is_windows", lambda: False)
    monkeypatch.setattr(installer, "_download_httpx", _never)
    ensure_resource(resource.name, resources=(resource,), dest_root=tmp_path / "bin")


def test_ensure_resource_unknown_name_raises(tmp_path: Path) -> None:
    with pytest.raises(InstallerError, match="unknown resource"):
        ensure_resource("nope", resources=(), dest_root=tmp_path / "bin")


def test_ensure_binary_resolves_installed_without_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = tmp_path / "mkvextract.exe"
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(installer, "resolve_binary", lambda _binary: exe)

    def _never(_name: str, **_kwargs: object) -> None:
        raise AssertionError("ensure_resource must not run when the binary resolves")

    monkeypatch.setattr(installer, "ensure_resource", _never)
    assert ensure_binary(Binary.MKVEXTRACT) == exe


def test_ensure_binary_installs_then_resolves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = tmp_path / "ffmpeg.exe"
    ensured: list[str] = []

    def _ensure(name: str, **_kwargs: object) -> None:
        ensured.append(name)
        exe.write_bytes(b"MZ")

    monkeypatch.setattr(installer, "resolve_binary", lambda _binary: None)
    monkeypatch.setattr(installer, "ensure_resource", _ensure)
    monkeypatch.setattr(installer, "require_binary", lambda _binary: exe)
    assert ensure_binary(Binary.FFMPEG) == exe
    assert ensured == ["ffmpeg"]


def test_ensure_binary_unmapped_raises_binary_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(installer, "resolve_binary", lambda _binary: None)
    monkeypatch.setattr(binaries, "resolve_binary", lambda _binary: None)
    monkeypatch.setattr(installer, "load_manifest", lambda: ())

    def _never(_name: str, **_kwargs: object) -> None:
        raise AssertionError("ensure_resource must not run for a binary without a resource")

    monkeypatch.setattr(installer, "ensure_resource", _never)
    with pytest.raises(BinaryNotFoundError):
        ensure_binary(Binary.FFMPEG)


@pytest.mark.parametrize("cancel_during_download", [False, True])
def test_silent_install_reports_bytes_and_honors_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cancel_during_download: bool,
) -> None:
    archive: Path = _zip(tmp_path, {"root/tool.exe": b"MZ"})
    resource: Resource = _resource(archive, [Member("root/tool.exe", "tool/tool.exe")])
    destination: Path = tmp_path / "bin"
    cancelled: bool = False
    observed: list[int] = []
    response: httpx.Response = httpx.Response(
        200,
        stream=httpx.ByteStream(archive.read_bytes()),
        request=httpx.Request("GET", resource.source.url),
    )

    def progress(amount: int) -> None:
        nonlocal cancelled
        observed.append(amount)
        cancelled = cancel_during_download

    def no_renderer(*_: object, **__: object) -> None:
        pytest.fail("Silent preparation must not create a terminal renderer")

    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "ProgressBarManager", no_renderer)
    monkeypatch.setattr(httpx, "stream", lambda *args, **kwargs: nullcontext(response))

    if cancel_during_download:
        with pytest.raises(InstallCancelledError) as captured:
            ensure_resource(
                resource.name,
                resources=(resource,),
                dest_root=destination,
                show_progress=False,
                progress=progress,
                cancel=lambda: cancelled,
            )
        assert captured.value.context.code is ErrorCode.CANCELLED
        assert not (destination / "tool" / "tool.exe").exists()
    else:
        ensure_resource(
            resource.name,
            resources=(resource,),
            dest_root=destination,
            show_progress=False,
            progress=progress,
            cancel=lambda: cancelled,
        )
        assert (destination / "tool" / "tool.exe").read_bytes() == b"MZ"
    assert sum(observed) == archive.stat().st_size


def test_cancelled_binary_preparation_does_not_read_manifest(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_manifest() -> tuple[Resource, ...]:
        pytest.fail("Cancelled preparation must not read the manifest")

    monkeypatch.setattr(installer, "load_manifest", no_manifest)

    with pytest.raises(InstallCancelledError) as captured:
        ensure_binary(Binary.FFMPEG, show_progress=False, cancel=lambda: True)

    assert captured.value.context.code is ErrorCode.CANCELLED


def test_ensure_binary_repairs_zero_byte_tool_through_verified_bundle(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    archive: Path = _zip(tmp_path, {"ffmpeg.exe": b"MZ-new-ffmpeg", "ffprobe.exe": b"MZ-new-ffprobe"})
    resource: Resource = _resource(
        archive,
        [Member("ffmpeg.exe", "ffmpeg/ffmpeg.exe"), Member("ffprobe.exe", "ffmpeg/ffprobe.exe")],
        name="ffmpeg",
    )
    destination: Path = tmp_path / "bin"
    broken: Path = destination / "ffmpeg" / "ffmpeg.exe"
    intact: Path = destination / "ffmpeg" / "ffprobe.exe"
    broken.parent.mkdir(parents=True)
    broken.touch()
    intact.write_bytes(b"MZ-old-ffprobe")
    downloads: list[str] = []

    def download(selected: Resource, target: Path, **kwargs: object) -> None:
        assert broken.exists()
        assert broken.stat().st_size == 0
        assert intact.read_bytes() == b"MZ-old-ffprobe"
        assert target.is_relative_to(destination)
        downloads.append(selected.name)
        target.write_bytes(archive.read_bytes())

    monkeypatch.setattr(binaries, "is_windows", lambda: True)
    monkeypatch.setattr(installer, "is_windows", lambda: True)
    monkeypatch.setattr(binaries, "external_bin_root", lambda: destination)
    monkeypatch.setattr(installer, "external_bin_root", lambda: destination)
    monkeypatch.setattr(installer, "load_manifest", lambda: (resource,))
    monkeypatch.setattr(installer, "_download_httpx", download)

    assert ensure_binary(Binary.FFMPEG, show_progress=False) == broken
    assert ensure_binary(Binary.FFPROBE, show_progress=False) == intact
    assert downloads == ["ffmpeg"]
    assert broken.read_bytes() == b"MZ-new-ffmpeg"
    assert intact.read_bytes() == b"MZ-new-ffprobe"
