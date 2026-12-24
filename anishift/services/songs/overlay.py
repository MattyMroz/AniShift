"""Add song lines to a finished ASS file and take them out again without touching any other byte."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Final

import pysubs2
from pysubs2 import SSAEvent, SSAFile, SSAStyle

from anishift.services.fonts import FontIndex
from anishift.services.songs.errors import SongFileError, SongLookError
from anishift.services.songs.look import BASE_HEIGHT, Frame, render, song_styles, words_at_rest
from anishift.services.songs.types import ShownLine
from anishift.services.subtitles import is_drawing, is_song_style
from anishift.services.subtitles.classifier import sung
from anishift.services.subtitles.geometry import Rect, RenderProfile, screen_rects
from anishift.utils.logger import get_logger
from anishift.utils.safe_fs import safe_replace

__all__ = ["with_songs", "without_songs", "write_songs"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_STYLE_ROW: Final[tuple[str, ...]] = ("Style:",)
"""Beginning of a style row."""

_EVENT_ROW: Final[tuple[str, ...]] = ("Dialogue:", "Comment:")
"""Beginnings of an event row."""

_BRIEF_MS: Final[int] = 150
"""Longest time a song line may share its place with another line, which the lead of a line before it is sung causes."""

_STYLE_FIELD: Final[int] = 3
"""Position of the style name among the comma-separated fields of an event row."""


# ── Files ─────────────────────────────────────────────────────────────────────


def write_songs(path: Path, lines: Sequence[ShownLine], fonts: FontIndex | None) -> int:
    """Replace the song lines of one ASS file and return how many fit; no lines bring the old file back."""
    temporary: Path = path.with_name(path.name + ".tmp")
    try:
        content: str = path.read_bytes().decode("utf-8")
        changed, shown = with_songs(content, lines, fonts)
        if changed != content:
            temporary.write_bytes(changed.encode("utf-8"))
            safe_replace(temporary, path)
    except (OSError, UnicodeDecodeError) as error:
        logger.warning("Song lines could not be written", reason=type(error).__name__)
        temporary.unlink(missing_ok=True)
        message: str = f"Song lines could not be written: {path.name}"
        raise SongFileError(message) from error
    logger.info("Song lines written", lines=shown, skipped=len(lines) - shown, changed=changed != content)
    return shown


# ── Rows ──────────────────────────────────────────────────────────────────────


def with_songs(content: str, lines: Sequence[ShownLine], fonts: FontIndex | None) -> tuple[str, int]:
    """Return the file text with these song lines instead of its old ones, and how many of them fit."""
    plain: str = without_songs(content)
    subs: SSAFile = _parsed(plain)
    frame: Frame = _frame(subs)
    styles: dict[str, SSAStyle] = song_styles(frame)
    subs.styles.update(styles)
    free: list[ShownLine] = _free_lines(lines, subs.events, RenderProfile.from_subs(subs, fonts), frame)
    shown: list[list[SSAEvent]] = [events for line in free if (events := render(line, line.colors, frame))]
    if not shown:
        return plain, 0
    drawn: SSAFile = SSAFile()
    drawn.styles = styles
    drawn.events = [event for events in shown for event in events]
    if not all(is_song_style(name) for name in (*styles, *(event.style for event in drawn.events))):
        message: str = "A song effect uses a style outside the song styles"
        raise SongLookError(message)
    added: list[str] = drawn.to_string("ass").split("\n")
    rows: list[str] = plain.split("\n")
    for kinds in (_STYLE_ROW, _EVENT_ROW):
        _insert(rows, added, kinds)
    return "\n".join(rows), len(shown)


def without_songs(content: str) -> str:
    """Return the file text without the song styles and their lines."""
    return "\n".join(row for row in content.split("\n") if not _song_row(row))


def _song_row(row: str) -> bool:
    if row.startswith(_STYLE_ROW):
        return is_song_style(row.removeprefix(_STYLE_ROW[0]).split(",", 1)[0].strip())
    fields: list[str] = row.split(",", _STYLE_FIELD + 1)
    return row.startswith(_EVENT_ROW) and len(fields) > _STYLE_FIELD and is_song_style(fields[_STYLE_FIELD].strip())


def _insert(rows: list[str], added: Sequence[str], kinds: tuple[str, ...]) -> None:
    """Put the added rows of one kind before the first own row, so the last row keeps its missing line end."""
    fresh: int = next(index for index, row in enumerate(added) if row.startswith(kinds))
    for index in range(1, len(rows)):
        if rows[index].startswith(kinds) and rows[index - 1].rstrip("\r") == added[fresh - 1]:
            ending: str = "\r" if rows[index - 1].endswith("\r") else ""
            rows[index:index] = [row + ending for row in added if row.startswith(kinds)]
            return
    message: str = "Subtitle file has another field order than AniShift writes"
    raise SongFileError(message)


def _frame(subs: SSAFile) -> Frame:
    canvas: RenderProfile = RenderProfile.from_subs(subs, None)
    layout_height: str = subs.info.get("LayoutResY", "").strip()
    return Frame(
        canvas.play_res_x,
        canvas.play_res_y,
        int(layout_height) if layout_height.isdecimal() and int(layout_height) else BASE_HEIGHT,
    )


def _parsed(content: str) -> SSAFile:
    try:
        return SSAFile.from_string(content.removeprefix("\ufeff"), format_="ass")
    except (pysubs2.exceptions.Pysubs2Error, ValueError) as error:
        message: str = "Subtitle file could not be parsed"
        raise SongFileError(message) from error


# ── Collisions ────────────────────────────────────────────────────────────────


def _free_lines(
    lines: Iterable[ShownLine], events: Sequence[SSAEvent], profile: RenderProfile, frame: Frame
) -> list[ShownLine]:
    others: list[SSAEvent] = [event for event in events if event.type == "Dialogue" and not is_drawing(event.text)]
    return [line for line in lines if not _collides(words_at_rest(line, frame), others, profile)]


def _collides(words: SSAEvent, events: Iterable[SSAEvent], profile: RenderProfile) -> bool:
    together: list[SSAEvent] = [
        event for event in events if min(event.end, words.end) - max(event.start, words.start) > _BRIEF_MS
    ]
    if any(sung(event) for event in together):
        return True
    places: tuple[Rect, ...] = screen_rects(words, words.text, profile)
    return any(
        _touch(place, other)
        for event in together
        for other in screen_rects(event, event.text, profile)
        for place in places
    )


def _touch(first: Rect, second: Rect) -> bool:
    return (
        first.left < second.right
        and second.left < first.right
        and first.top < second.bottom
        and second.top < first.bottom
    )
