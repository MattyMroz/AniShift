"""Read the sung lines of a karaoke file, without its legend and repeated backing vocals."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Final

import pysubs2
from pysubs2 import SSAEvent, SSAFile

from anishift.services.songs.errors import SongSourceError
from anishift.services.songs.types import SongLine, Syllable
from anishift.services.subtitles import visible_text
from anishift.utils.logger import get_logger

__all__ = ["sung_lines"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_KARAOKE_EFFECT: Final[str] = "karaoke"
"""Effect of the comments with the sung times; the lines generated from them appear up to 0.9 s early."""

_LEGEND_STYLE: Final[str] = "legend"
"""Part of the style name of the line explaining the colours of the voices."""

_LEGEND_SEPARATOR: Final[str] = "|"
"""Mark between the voice names of a legend, which no sung line uses."""

_BACKING_SHARE: Final[float] = 0.5
"""Share of a line sung during another line from which it is a backing vocal."""

_RE_TAG_OR_TEXT: Final[re.Pattern[str]] = re.compile(r"\{([^}]*)\}|([^{]+)")
"""One tag block or one run of text."""

_RE_LENGTH: Final[re.Pattern[str]] = re.compile(r"\\k[fo]?(\d+)", re.I)
"""Length of one syllable in hundredths of a second."""


# ── Lines ─────────────────────────────────────────────────────────────────────


def sung_lines(karaoke: str) -> tuple[SongLine, ...]:
    """Return the lines of an ASS karaoke file worth translating, sorted by their sung time."""
    try:
        subs: SSAFile = SSAFile.from_string(karaoke)
    except (pysubs2.exceptions.Pysubs2Error, ValueError) as error:
        message: str = "Karaoke Mugen lyrics could not be parsed"
        raise SongSourceError(message) from error
    timed: list[SSAEvent] = [
        event for event in subs.events if event.type == "Comment" and event.effect.strip().lower() == _KARAOKE_EFFECT
    ]
    events: list[SSAEvent] = timed or [event for event in subs.events if event.type == "Dialogue"]
    found: set[SongLine] = {
        line for event in events if not _legend(event) for line in (_line(event),) if line is not None
    }
    lines: list[SongLine] = sorted(found, key=lambda line: (line.start_ms, -line.end_ms, line.source))
    voiced: list[SongLine] = _without_echoes(lines)
    kept: tuple[SongLine, ...] = tuple(_without_repeated_backing(voiced))
    logger.info(
        "Song lyrics read",
        events=len(events),
        lines=len(kept),
        echoes_removed=len(lines) - len(voiced),
        repeats_removed=len(voiced) - len(kept),
    )
    return kept


def _line(event: SSAEvent) -> SongLine | None:
    source: str = visible_text(event.text)
    if not source:
        return None
    syllables: tuple[Syllable, ...] = _syllables(event) or (Syllable(event.start, event.end - event.start, source),)
    return SongLine(syllables[0].start_ms, event.end, source, syllables=syllables)


def _syllables(event: SSAEvent) -> tuple[Syllable, ...]:
    """Return the timed syllables that have letters; the time of the others only moves the next ones."""
    timed: list[Syllable] = []
    for tags, text in _RE_TAG_OR_TEXT.findall(event.text):
        for length in _RE_LENGTH.findall(tags):
            start_ms: int = timed[-1].start_ms + timed[-1].length_ms if timed else event.start
            timed.append(Syllable(start_ms, 10 * int(length), ""))
        if text and timed:
            timed[-1] = replace(timed[-1], text=timed[-1].text + text)
    return tuple(syllable for syllable in timed if syllable.text.strip())


def _legend(event: SSAEvent) -> bool:
    return _LEGEND_STYLE in event.style.casefold() or _LEGEND_SEPARATOR in visible_text(event.text)


# ── Backing vocals ────────────────────────────────────────────────────────────


def _without_echoes(lines: list[SongLine]) -> list[SongLine]:
    return [
        line
        for index, line in enumerate(lines)
        if not any(_backs(line, other) and _key(line) in _key(other) for other in lines[:index])
    ]


def _without_repeated_backing(lines: list[SongLine]) -> list[SongLine]:
    """Drop a line sung before only where it sounds under another line; sung alone it is the refrain."""
    return [
        line
        for index, line in enumerate(lines)
        if not any(_key(line) == _key(earlier) for earlier in lines[:index])
        or not any(_backs(line, other) for other in lines[:index])
    ]


def _backs(line: SongLine, other: SongLine) -> bool:
    shared_ms: int = min(line.end_ms, other.end_ms) - max(line.start_ms, other.start_ms)
    return shared_ms >= _BACKING_SHARE * (line.end_ms - line.start_ms) and other.start_ms <= line.start_ms


def _key(line: SongLine) -> str:
    return line.source.casefold()
