"""Find where a song plays in an episode by comparing audio fingerprints."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import combinations, pairwise
from statistics import mean, median
from typing import Final

from anishift.services.songs.types import Place, ShownLine, Song, SongLine
from anishift.utils.logger import get_logger

__all__ = ["find_place", "heard_again", "shown_lines"]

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

_SECOND_VOICE_SHARE: Final[float] = 0.5
"""Share of the shorter of two lines sung during the other one above which it is a second voice."""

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
    agreeing: list[_Piece] = _agreeing_pieces(song, episode)
    if len(agreeing) < _MIN_PIECES:
        logger.info("Song not placed", matched=len(agreeing), pieces=len(_piece_starts(song)))
        return None
    shift: int = round(median(piece.shift for piece in agreeing))
    # Of a song played twice, some pieces fit the other play a little better, so every piece is compared again here.
    pieces: list[_Piece] = [
        _Piece(start, shift, _error(song, episode, start, start + shift, _PIECE_ITEMS)) for start in _piece_starts(song)
    ]
    heard: list[_Piece] = [piece for piece in pieces if piece.error < _MAX_ERROR] or agreeing
    logger.info("Song placed", matched=len(heard), pieces=len(pieces))
    return Place(
        offset_ms=round(shift * _STEP_MS),
        spans=tuple(_heard(song, episode, run, shift) for run in _runs(heard)),
        error=mean(piece.error for piece in heard),
    )


def heard_again(song: bytes, episode: bytes, place: Place) -> bool:
    """Tell whether the episode plays the song once more before or after its place."""
    first: int = round(place.offset_ms / _STEP_MS)
    sides: tuple[bytes, bytes] = (
        episode[: max(0, first) * _ITEM_BYTES],
        episode[max(0, first) * _ITEM_BYTES + len(song) :],
    )
    return any(len(_agreeing_pieces(song, side)) >= _MIN_PIECES for side in sides)


def _agreeing_pieces(song: bytes, episode: bytes) -> list[_Piece]:
    pieces: list[_Piece] = [_best_match(song, start, episode) for start in _piece_starts(song)]
    good: list[_Piece] = [piece for piece in pieces if piece.error < _MAX_ERROR]
    return max((_same_shift(good, piece) for piece in good), key=len, default=[])


def _piece_starts(song: bytes) -> list[int]:
    last: int = len(song) // _ITEM_BYTES - _PIECE_ITEMS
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
    good: list[int] = [at for at in windows if _error(song, episode, at, at + shift, _EDGE_ITEMS) < _MAX_ERROR] or list(
        windows
    )
    middle_ms: float = (_EDGE_ITEMS * _STEP_MS + _ITEM_MS) / 2
    start_ms: float = good[0] * _STEP_MS + (middle_ms if good[0] > windows[0] else 0)
    end_ms: float = good[-1] * _STEP_MS + (middle_ms if good[-1] < windows[-1] else 2 * middle_ms)
    return round(start_ms), round(end_ms)


def _error(song: bytes, episode: bytes, at: int, episode_at: int, items: int) -> float:
    size: int = items * _ITEM_BYTES
    ours, theirs = (
        int.from_bytes(audio[max(0, start) * _ITEM_BYTES :][:size], "little")
        for audio, start in ((song, at), (episode, episode_at))
    )
    return (ours ^ theirs).bit_count() / (8 * size)


# ── Lines ─────────────────────────────────────────────────────────────────────


def shown_lines(song: Song, place: Place) -> tuple[ShownLine, ...]:
    """Return the translated lines the episode plays, one at a time; a second voice and an empty one are left out."""
    translated: list[SongLine] = [line for line in song.lines if line.polish.strip()]
    played: list[SongLine] = [line for line in translated if place.covers(line)]
    leading: list[SongLine] = _leading_voices(played)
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
        for line in leading
    ]
    ends: list[int] = [min(line.end_ms, after.start_ms) for line, after in pairwise(heard)]
    ends.extend(line.end_ms for line in heard[-1:])
    shown: tuple[ShownLine, ...] = tuple(
        replace(line, end_ms=end) for line, end in zip(heard, ends, strict=True) if end > line.start_ms
    )
    logger.info(
        "Song lines chosen",
        song=song.name,
        shown=len(shown),
        empty=len(song.lines) - len(translated),
        not_played=len(translated) - len(played),
        second_voices=len(played) - len(leading),
        without_time=len(heard) - len(shown),
    )
    return shown


def _leading_voices(lines: Sequence[SongLine]) -> list[SongLine]:
    """Return the lines without second voices, in the order of singing.

    Of two lines sung at once the longer one leads, but a long note held over several lines is the second voice.
    """
    leading: list[SongLine] = []
    for line in sorted(lines, key=_length, reverse=True):
        under: list[SongLine] = [other for other in lines if _length(other) < _length(line) and _under(other, line)]
        held: bool = any(_shared_ms(one, two) <= 0 for one, two in combinations(under, 2))
        if not held and not any(_under(line, longer) for longer in leading):
            leading.append(line)
    return sorted(leading, key=lambda line: line.start_ms)


def _under(line: SongLine, longer: SongLine) -> bool:
    return _shared_ms(line, longer) > _SECOND_VOICE_SHARE * _length(line)


def _shared_ms(line: SongLine, other: SongLine) -> int:
    return min(line.end_ms, other.end_ms) - max(line.start_ms, other.start_ms)


def _length(line: SongLine) -> int:
    return line.end_ms - line.start_ms
