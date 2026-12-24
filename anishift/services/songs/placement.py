"""Find where a song plays in an episode by comparing audio fingerprints."""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import pairwise
from statistics import mean, median
from typing import Final

from anishift.services.songs.types import Place, ShownLine, Song
from anishift.utils.logger import get_logger

__all__ = ["find_place", "shown_lines"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_ITEM_BYTES: Final[int] = 4
"""Size of one raw chromaprint item."""

_STEP_MS: Final[float] = 1000 * 1365 / 11025
"""Time between two chromaprint items."""

_ITEM_MS: Final[float] = 19 * _STEP_MS + 1000 * 4096 / 11025
"""Audio heard by one chromaprint item: 16 columns, 4 more for the chroma filter and one 4096-sample window."""

_PIECE_ITEMS: Final[int] = 97
"""Items compared at once, about 12 seconds; pieces start every half of it."""

_MAX_ERROR: Final[float] = 0.36
"""Largest share of wrong bits in a matching piece; pieces of other songs start at 0.35."""

_SAME_SHIFT: Final[int] = 2
"""Largest difference in items, about 0.25 seconds, between the shifts of pieces that belong to one place."""

_EDGE_ITEMS: Final[int] = 16
"""Items compared, about 2 seconds, to find where a cut song starts or stops inside a matching piece."""

_MIN_PIECES: Final[int] = 5
"""Fewest pieces with one shift that prove a song, about 36 seconds; a melody in the background gave 2."""

_UNSAFE_LETTERS: Final[dict[int, str]] = str.maketrans({"{": "(", "}": ")", "\\": "/"})
"""Characters of a translation that would start a tag of the subtitle file."""

_LEAD_MS: Final[int] = 150
"""Time a line appears before it is sung."""

_TAIL_MS: Final[int] = 250
"""Time a line stays after it is sung, unless the next one starts."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class _Piece:
    start: int
    shift: int
    error: float


# ── Places ────────────────────────────────────────────────────────────────────


def find_place(song: bytes, episode: bytes) -> Place | None:
    """Return the place that most pieces of the song agree on, or None below ``_MIN_PIECES``."""
    pieces: list[_Piece] = [_best_match(song, start, episode) for start in _piece_starts(len(song) // _ITEM_BYTES)]
    good: list[_Piece] = [piece for piece in pieces if piece.error < _MAX_ERROR]
    agreeing: list[_Piece] = max((_same_shift(good, piece) for piece in good), key=len, default=[])
    if len(agreeing) < _MIN_PIECES:
        logger.info("Song not placed", matched=len(agreeing), pieces=len(pieces))
        return None
    shift: float = median(piece.shift for piece in agreeing)
    return Place(
        offset_ms=round(shift * _STEP_MS),
        spans=tuple(_heard(song, episode, run, round(shift)) for run in _runs(agreeing)),
        matched=len(agreeing),
        pieces=len(pieces),
        error=mean(piece.error for piece in agreeing),
    )


def _piece_starts(items: int) -> list[int]:
    last: int = items - _PIECE_ITEMS
    if last < 0:
        return []
    return sorted({*range(0, last + 1, _PIECE_ITEMS // 2), last})


def _best_match(song: bytes, start: int, episode: bytes) -> _Piece:
    size: int = _PIECE_ITEMS * _ITEM_BYTES
    piece: int = int.from_bytes(song[start * _ITEM_BYTES :][:size], "little")
    wrong, item = min(
        (
            ((piece ^ int.from_bytes(episode[at : at + size], "little")).bit_count(), at // _ITEM_BYTES)
            for at in range(0, len(episode) - size + 1, _ITEM_BYTES)
        ),
        default=(8 * size, 0),
    )
    return _Piece(start, item - start, wrong / (8 * size))


def _same_shift(pieces: list[_Piece], piece: _Piece) -> list[_Piece]:
    return [other for other in pieces if abs(other.shift - piece.shift) <= _SAME_SHIFT]


def _runs(pieces: list[_Piece]) -> list[range]:
    runs: list[range] = []
    for piece in pieces:
        end: int = piece.start + _PIECE_ITEMS
        if runs and piece.start <= runs[-1].stop:
            runs[-1] = range(runs[-1].start, end)
            continue
        runs.append(range(piece.start, end))
    return runs


def _heard(song: bytes, episode: bytes, run: range, shift: int) -> tuple[int, int]:
    """Return the audio time of a run of pieces, shortened where the song starts or stops inside its edge pieces."""
    windows: range = range(run.start, run.stop - _EDGE_ITEMS + 1)
    good: list[int] = [at for at in windows if _window_error(song, episode, at, at + shift) < _MAX_ERROR] or list(
        windows
    )
    middle_ms: float = (_EDGE_ITEMS * _STEP_MS + _ITEM_MS) / 2
    start_ms: float = good[0] * _STEP_MS + (middle_ms if good[0] > windows[0] else 0)
    end_ms: float = good[-1] * _STEP_MS + (middle_ms if good[-1] < windows[-1] else 2 * middle_ms)
    return round(start_ms), round(end_ms)


def _window_error(song: bytes, episode: bytes, at: int, episode_at: int) -> float:
    size: int = _EDGE_ITEMS * _ITEM_BYTES
    ours, theirs = (
        int.from_bytes(audio[max(0, start) * _ITEM_BYTES :][:size], "little")
        for audio, start in ((song, at), (episode, episode_at))
    )
    return (ours ^ theirs).bit_count() / (8 * size)


# ── Lines ─────────────────────────────────────────────────────────────────────


def shown_lines(song: Song, place: Place) -> tuple[ShownLine, ...]:
    """Return the translated lines the episode plays, one at a time; a line with an empty translation is left out."""
    heard: list[ShownLine] = [
        ShownLine(
            start_ms=max(0, place.offset_ms + line.start_ms - _LEAD_MS),
            end_ms=place.offset_ms + line.end_ms + _TAIL_MS,
            text=" ".join(line.polish.translate(_UNSAFE_LETTERS).split()),
            colors=song.colors,
            syllables=tuple(
                replace(syllable, start_ms=place.offset_ms + syllable.start_ms) for syllable in line.syllables
            ),
        )
        for line in song.lines
        if line.polish.strip() and place.covers(line)
    ]
    ends: list[int] = [min(line.end_ms, after.start_ms) for line, after in pairwise(heard)]
    ends.extend(line.end_ms for line in heard[-1:])
    return tuple(replace(line, end_ms=end) for line, end in zip(heard, ends, strict=True) if end > line.start_ms)
