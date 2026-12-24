"""Songs domain value objects."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

__all__ = ["CatalogSong", "Mood", "Place", "ShownLine", "Song", "SongColors", "SongLine", "Syllable"]


class Mood(StrEnum):
    """Mood of a song, written as the word the prompt asks the model for."""

    GENTLE = "delikatny"
    JOYFUL = "radosny"
    FIERCE = "bojowy"
    DARK = "mroczny"
    LONGING = "tęskny"
    CHEEKY = "zadziorny"

    @classmethod
    def named(cls, word: str) -> Mood | None:
        """Return the mood a written word names, none for an unknown word."""
        return next((mood for mood in cls if mood == word.strip().casefold()), None)


@dataclass(frozen=True, slots=True)
class CatalogSong:
    """One TV-size song of a series in Karaoke Mugen; ``name`` is its type and number, such as ``OP1``."""

    song_id: str
    name: str
    title: str = field(repr=False)
    singers: str = field(repr=False)
    lyrics_file: str
    media_file: str
    media_bytes: int


@dataclass(frozen=True, slots=True)
class Syllable:
    """One sung syllable with its time, which counts from the start of the recording or, when shown, of the episode."""

    start_ms: int
    length_ms: int
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class SongLine:
    """One sung line with its time in the reference recording, source words and Polish translation."""

    start_ms: int
    end_ms: int
    source: str = field(repr=False)
    polish: str = field(default="", repr=False)
    syllables: tuple[Syllable, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class SongColors:
    """Colours of the glow and of the letter outline, written as ``#RRGGBB``."""

    glow: str
    outline: str


@dataclass(frozen=True, slots=True)
class Song:
    """One translated song of a season file with its mood and the audio fingerprint of its reference recording."""

    song_id: str
    name: str
    title: str = field(repr=False)
    colors: SongColors
    lines: tuple[SongLine, ...]
    fingerprint: bytes = field(repr=False)
    mood: Mood | None = None


@dataclass(frozen=True, slots=True)
class Place:
    """Where one song plays in an episode: its shift and the parts of the recording heard there."""

    offset_ms: int
    spans: tuple[tuple[int, int], ...]
    error: float

    def covers(self, line: SongLine) -> bool:
        """Tell whether the whole line lies in a part of the recording that the episode plays."""
        return any(start <= line.start_ms and line.end_ms <= end for start, end in self.spans)


@dataclass(frozen=True, slots=True)
class ShownLine:
    """One Polish song line with its time in the episode, its colours and the sung syllables it follows."""

    start_ms: int
    end_ms: int
    text: str = field(repr=False)
    colors: SongColors
    syllables: tuple[Syllable, ...] = field(default=(), repr=False)
