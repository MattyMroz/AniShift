"""Clone or update the owner's private font repository into external/fonts and choose its dialogue font."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Final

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
"""Longest a clone or an update may take, all its attempts together."""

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
    return _run_repeatedly(["git", "-C", str(root), "pull", "--ff-only", "--quiet"])


def _clone(root: Path) -> str | None:
    with tempfile.TemporaryDirectory(
        dir=root.parent, prefix="fonts-", suffix=".tmp", ignore_cleanup_errors=True
    ) as staging:
        clone: Path = Path(staging) / root.name
        problem: str | None = _run_repeatedly(["gh", "repo", "clone", FONTS_REPOSITORY, str(clone), "--", "--quiet"])
        if problem is None:
            if root.is_dir():
                root.rmdir()
            safe_replace(clone, root)
    return problem


def _run_repeatedly(command: list[str]) -> str | None:
    end: float = time.monotonic() + _TIMEOUT_S
    waits: Iterator[float] = iter(RETRY_WAITS_S)
    while True:
        done: subprocess.CompletedProcess[str] = _run_contained(command, end - time.monotonic())
        if done.returncode == 0:
            return None
        if _NETWORK_FAULT.search(done.stderr) is None:
            return "font repository not available to this account"
        wait_s: float | None = next(waits, None)
        if wait_s is None or time.monotonic() + wait_s >= end:
            return "font repository not reached because of a network fault"
        logger.warning("Font repository retry scheduled", tool=command[0], delay_s=wait_s, code=done.returncode)
        time.sleep(wait_s)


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
        errors.seek(0)
        return subprocess.CompletedProcess(command, done.returncode, stderr=errors.read().decode(errors="replace"))


def _choose_font(settings: UserSettings, font: Path) -> None:
    if not settings.dialogue_font_file:
        settings.dialogue_font_file = str(font)
