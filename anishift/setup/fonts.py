"""Clone or update the owner's private font repository into external/fonts and choose its dialogue font."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Final
from uuid import uuid4

from anishift.config.user_settings import UserSettings, load_user_settings, update_user_settings
from anishift.paths import external_dir
from anishift.platform.binaries import is_windows
from anishift.setup.installer import RETRY_WAITS_S, ResourceResult
from anishift.utils.logger import get_logger
from anishift.utils.safe_fs import safe_replace

__all__ = ["DIALOGUE_FONT", "FONTS_REPOSITORY", "install_fonts"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

FONTS_REPOSITORY: Final[str] = "MattyMroz/fonts"
"""Private GitHub repository holding the owner's licensed font files."""

DIALOGUE_FONT: Final[Path] = Path("video") / "ITC Officina Sans Std PL - Bold.ttf"
"""Dialogue font inside the font repository."""

_TIMEOUT_S: Final[float] = 120.0
"""Longest a clone or a fetch may take, all its attempts together."""

_MERGE_TIMEOUT_S: Final[float] = 120.0
"""Longest a merge of the fetched fonts may take; it uses no network, and one cut in the middle blocks later merges."""

_CONTAINED: Final[str] = (
    "import subprocess, sys; "
    "from anishift.platform.child_processes import contain_children; "
    "contain_children(); "
    "sys.exit(subprocess.call(sys.argv[1:]))"
)
"""Helper program that runs one command; Windows ends every process below the helper when the helper ends."""

_NETWORK_FAULT: Final[re.Pattern[str]] = re.compile(
    r"error connecting to|(?:Get|Post) \"https?://|HTTP (?:429|5\d\d)"
    r"|unable to access '[^']*': (?!The requested URL returned error: 4(?!08|29))"
    r"|RPC failed|early EOF|unexpected disconnect|hung up unexpectedly"
)
"""English part of gh and git messages about the network; Windows writes the reason after it in its own language."""

_UNTRUSTED_CERTIFICATE: Final[re.Pattern[str]] = re.compile(
    r"x509:|SSL certificate|certificate verif|SEC_E_(?:UNTRUSTED_ROOT|WRONG_PRINCIPAL|CERT_EXPIRED)|CERT_TRUST"
)
"""Messages about a certificate; gh and git write some of them inside a message that :data:`_NETWORK_FAULT` matches."""

_NO_ACCESS: Final[re.Pattern[str]] = re.compile(
    r"HTTP 40[14]|HTTP 403(?!.*rate limit)|returned error: 40[13]|Could not resolve to a Repository"
    r"|repository '[^']*' not found|Authentication failed|could not read Username|Permission denied \(publickey"
)
"""Messages of gh and git about an account that may not read the repository."""

_SIGN_IN_CODE: Final[int] = 4
"""Exit code of gh for a command that needs a signed-in account."""

_BY_HAND: Final[dict[str, str]] = {
    "gh": f"gh repo clone {FONTS_REPOSITORY}",
    "git": "git -C external/fonts pull --ff-only",
}
"""Command that shows the user why a tool failed."""


# ── Repository ────────────────────────────────────────────────────────────────


def install_fonts() -> ResourceResult:
    """Clone or update the font repository and choose its dialogue font when none is set; never raise."""
    root: Path = external_dir() / "fonts"
    cloned: bool = (root / ".git").is_dir()
    tool: str = "git" if cloned else "gh"
    if shutil.which(tool) is None:
        return ResourceResult("fonts", "skipped", f"{tool} is not installed")
    try:
        problem: str | None = _update(root) if cloned else _clone(root)
    except subprocess.TimeoutExpired:
        problem = "font repository timed out"
    except OSError as error:
        problem = f"font repository could not be saved: {error.strerror}"
    if problem is not None:
        logger.warning("Font repository skipped", tool=tool, problem=problem)
        return ResourceResult("fonts", "skipped", problem)
    font: Path = root / DIALOGUE_FONT
    if not load_user_settings().dialogue_font_file and font.is_file():
        update_user_settings(UserSettings(), lambda stored: _choose_font(stored, font))
    logger.info("Font repository ready", tool=tool)
    return ResourceResult("fonts", "installed", "font repository ready")


def _update(root: Path) -> str | None:
    problem: str | None = _run_repeatedly(["git", "-C", str(root), "fetch", "--quiet"])
    if problem is not None:
        return problem
    merge: list[str] = ["git", "-C", str(root), "merge", "--ff-only", "--quiet", "@{upstream}"]
    done: subprocess.CompletedProcess[str] = _run_contained(merge, _MERGE_TIMEOUT_S)
    return None if done.returncode == 0 else _failure(done)


def _clone(root: Path) -> str | None:
    if not _vacate(root):
        return "external/fonts holds something else than the font repository; move it away to get the fonts"
    # git creates this folder, so it inherits the access rights of external; TemporaryDirectory would narrow them.
    staging: Path = root.with_name(f"{root.name}-{uuid4().hex[:8]}.tmp")
    try:
        problem: str | None = _run_repeatedly(["gh", "repo", "clone", FONTS_REPOSITORY, str(staging), "--", "--quiet"])
        if problem is None:
            safe_replace(staging, root)
        return problem
    finally:
        _discard(staging)


def _vacate(root: Path) -> bool:
    if root.is_symlink() or root.is_junction():
        return False
    if not root.exists():
        return True
    if not root.is_dir() or any(root.iterdir()):
        return False
    root.rmdir()
    return True


def _discard(folder: Path) -> None:
    if not folder.exists():
        return
    try:
        shutil.rmtree(folder, onexc=_delete_read_only)
    except OSError as error:
        logger.warning("Font staging folder left behind", folder=folder.name, error_type=type(error).__name__)


def _delete_read_only(delete: Callable[[str], object], path: str, _error: BaseException) -> None:
    Path(path).chmod(stat.S_IWRITE)
    delete(path)


def _run_repeatedly(command: list[str]) -> str | None:
    end: float = time.monotonic() + _TIMEOUT_S
    waits: Iterator[float] = iter(RETRY_WAITS_S)
    while True:
        done: subprocess.CompletedProcess[str] = _run_contained(command, end - time.monotonic())
        if done.returncode == 0:
            return None
        if _UNTRUSTED_CERTIFICATE.search(done.stderr) or not _NETWORK_FAULT.search(done.stderr):
            return _failure(done)
        wait_s: float | None = next(waits, None)
        if wait_s is None or time.monotonic() + wait_s >= end:
            return "font repository not reached because of a network fault"
        logger.warning("Font repository retry scheduled", tool=command[0], delay_s=wait_s)
        time.sleep(wait_s)


def _failure(done: subprocess.CompletedProcess[str]) -> str:
    tool: str = done.args[0]
    if _UNTRUSTED_CERTIFICATE.search(done.stderr):
        return "the certificate of GitHub is not trusted on this computer"
    if (tool == "gh" and done.returncode == _SIGN_IN_CODE) or _NO_ACCESS.search(done.stderr):
        return "font repository not available to this account"
    return f"{tool} ended with code {done.returncode}; run `{_BY_HAND[tool]}` to see why"


def _run_contained(command: list[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
    # The launcher of a virtual environment leaves a suspended child behind when the limit ends it early.
    python: str = getattr(sys, "_base_executable", sys.executable) if is_windows() else sys.executable
    # A file instead of a pipe: a pipe stays open, and its reader waits, as long as any child process holds it.
    with tempfile.TemporaryFile() as errors:
        done: subprocess.CompletedProcess[bytes] = subprocess.run(  # noqa: S603 - fixed command, no shell
            [python, "-c", _CONTAINED, *command],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=errors,
            check=False,
            timeout=timeout_s,
            env={
                **os.environ,
                "__PYVENV_LAUNCHER__": sys.executable,
                "GIT_TERMINAL_PROMPT": "0",
                "LC_ALL": "C",
            },
        )
        if done.returncode != 0:
            logger.warning("Font repository command failed", tool=command[0], code=done.returncode)
        errors.seek(0)
        return subprocess.CompletedProcess(command, done.returncode, stderr=errors.read().decode(errors="replace"))


def _choose_font(settings: UserSettings, font: Path) -> None:
    if not settings.dialogue_font_file:
        settings.dialogue_font_file = str(font)
