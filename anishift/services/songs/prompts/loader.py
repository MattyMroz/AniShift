"""Load the packaged Markdown prompts of the song translation."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
from importlib.resources.abc import Traversable
from typing import Final

from anishift.services.songs.errors import SongFileError

__all__ = ["LINE_CHARS", "SongPrompts", "load_prompts"]

# ── Constants ─────────────────────────────────────────────────────────────────

LINE_CHARS: Final[int] = 45
"""Longest line the model may write, which fits one row at the top of the screen."""

_LINE_CHARS_PLACEHOLDER: Final[str] = "{line_chars}"
"""Place of ``LINE_CHARS`` in the prompts."""

_REASON_PLACEHOLDER: Final[str] = "{reason}"
"""Place of the validator's diagnosis in the correction prompt."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class SongPrompts:
    """Role, rules, editing request and the request for a correction."""

    system: str
    rules: str
    edit: str
    correction: str

    def correct(self, reason: str) -> str:
        """Return the correction request with the diagnosis of the refused answer."""
        return self.correction.replace(_REASON_PLACEHOLDER, reason)


# ── Prompts ───────────────────────────────────────────────────────────────────


def load_prompts() -> SongPrompts:
    """Read every prompt with its numbers filled in; raise when the package lacks one."""
    root: Traversable = files(__package__)
    return SongPrompts(
        system=_read(root, "system.md"),
        rules=_read(root, "rules.md", needs=_LINE_CHARS_PLACEHOLDER),
        edit=_read(root, "edit.md", needs=_LINE_CHARS_PLACEHOLDER),
        correction=_read(root, "correction.md", needs=_REASON_PLACEHOLDER),
    )


def _read(root: Traversable, name: str, *, needs: str = "") -> str:
    message: str
    try:
        text: str = root.joinpath(name).read_text(encoding="utf-8").replace("\r\n", "\n").strip()
    except (OSError, UnicodeError) as error:
        message = f"Song prompt could not be read: {name}"
        raise SongFileError(message) from error
    if not text or needs not in text:
        message = f"Song prompt is empty or lacks its placeholder: {name}"
        raise SongFileError(message)
    return text.replace(_LINE_CHARS_PLACEHOLDER, str(LINE_CHARS))
