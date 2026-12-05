"""Validated configuration for the ElevenReader engine and the files under its profile root."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from .constants import CHROME_LOCATIONS, CHROME_STEM, VOICES
from .host import UNKNOWN_VOICE_HINT, ErrorCode, ErrorContext, TtsVoiceError, find_installed
from .types import ElevenReaderVoice

if TYPE_CHECKING:
    from pathlib import Path

    from .types import Redo

__all__ = [
    "ElevenReaderConfig",
    "copies_dir",
    "copy_profile",
    "copy_root",
    "find_chrome",
    "hub_lock_file",
    "lock_file",
    "profile_dir",
    "remove_profile",
    "resolve_voice",
    "session_file",
]

# ── Constants ─────────────────────────────────────────────────────────────────

_PROFILE_DIR_NAME: Final[str] = "chrome-profile"
"""Chrome user data directory inside the ElevenReader root."""

_HUB_LOCK_FILE_NAME: Final[str] = "hub.lock"
"""Lock file a recording host holds for its whole life, so another process never touches its documents or copies."""

_COPIES_DIR_NAME: Final[str] = "tmp"
"""Directory inside the ElevenReader root holding one profile copy per extra recording browser."""

_LOCAL_STATE_NAME: Final[str] = "Local State"
"""Chrome file with the key that decrypts the profile's cookies; a copy needs it to stay signed in."""

_PROFILE_NAME: Final[str] = "Default"
"""Chrome profile directory with the site's cookies and storage."""

_SKIPPED_IN_COPY: Final[frozenset[str]] = frozenset(
    {"Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache"}
)
"""Caches left out of a profile copy; Chrome rebuilds them."""

_SESSION_FILE_NAME: Final[str] = "session.json"
"""Last session check result inside the ElevenReader root."""

_LOCK_FILE_NAME: Final[str] = "chrome.lock"
"""Lock file guarding the profile against a second browser of this program, inside the ElevenReader root."""

_VOICE_ID_LENGTH: Final[int] = 20
"""Length of an ElevenLabs voice id; any such id from the voice library is accepted as a voice."""


@dataclass(frozen=True, slots=True)
class ElevenReaderConfig:
    """Voice, profile root and redo mode of one ElevenReader engine."""

    voice: ElevenReaderVoice
    profile_root: Path
    redo: Redo


def profile_dir(root: Path) -> Path:
    """Return the Chrome user data directory under the ElevenReader *root*."""
    return root / _PROFILE_DIR_NAME


def session_file(root: Path) -> Path:
    """Return the session check record under the ElevenReader *root*."""
    return root / _SESSION_FILE_NAME


def lock_file(root: Path) -> Path:
    """Return the lock file held while this program uses the Chrome profile under *root*."""
    return root / _LOCK_FILE_NAME


def hub_lock_file(root: Path) -> Path:
    """Return the lock file held by the one program process recording on the profile under *root*."""
    return root / _HUB_LOCK_FILE_NAME


def copies_dir(root: Path) -> Path:
    """Return the directory of the profile copies under the ElevenReader *root*."""
    return root / _COPIES_DIR_NAME


def copy_root(root: Path, slot: int) -> Path:
    """Return the root of the profile copy used by recording browser *slot* (1 and up) under *root*."""
    return copies_dir(root) / str(slot)


def copy_profile(root: Path, target: Path) -> None:
    """Replace the profile under *target* with a copy of the signed-in profile under *root*, without caches."""
    source: Path = profile_dir(root)
    copy: Path = profile_dir(target)
    remove_profile(target)
    copy.mkdir(parents=True)
    shutil.copy2(source / _LOCAL_STATE_NAME, copy / _LOCAL_STATE_NAME)
    shutil.copytree(source / _PROFILE_NAME, copy / _PROFILE_NAME, ignore=_skipped_in_copy)


def remove_profile(root: Path) -> None:
    """Delete the Chrome profile under *root*, keeping the root and its lock file."""
    try:
        shutil.rmtree(profile_dir(root))
    except FileNotFoundError:
        return


def _skipped_in_copy(_folder: str, names: list[str]) -> set[str]:
    return {name for name in names if name in _SKIPPED_IN_COPY}


def find_chrome() -> Path | None:
    """Return the Google Chrome executable from a standard install location, then from ``PATH``, or None."""
    return find_installed(CHROME_LOCATIONS, CHROME_STEM)


def resolve_voice(alias_or_id: str) -> ElevenReaderVoice:
    """Return the offered voice named by alias (any case) or id, or the voice library voice with that id."""
    wanted: str = alias_or_id.strip()
    by_alias: ElevenReaderVoice | None = VOICES.get(wanted.casefold())
    if by_alias is not None:
        return by_alias
    for voice in VOICES.values():
        if voice.voice_id == wanted:
            return voice
    if len(wanted) == _VOICE_ID_LENGTH and wanted.isalnum() and wanted.isascii():
        return ElevenReaderVoice(alias=wanted, label=wanted, voice_id=wanted)
    offered: str = ", ".join(VOICES)
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_VOICE_INVALID,
        message=f"Unknown ElevenReader voice. Offered: {offered}",
        suggestion=UNKNOWN_VOICE_HINT.format(offered=offered),
        details={"voice_id": wanted},
    )
    raise TtsVoiceError(context=context)
