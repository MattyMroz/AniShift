"""Polish subtitles of openings, endings and songs inside episodes."""

from __future__ import annotations

from anishift.services.songs.errors import (
    SongError,
    SongFileError,
    SongLookError,
    SongSourceError,
    SongTranslationError,
)
from anishift.services.songs.karaoke_mugen import KaraokeMugen
from anishift.services.songs.overlay import write_songs
from anishift.services.songs.service import SongService
from anishift.services.songs.translation import EDITOR_TEMPERATURE, WRITER_TEMPERATURE, SongModels
from anishift.services.songs.types import Mood, Place, ShownLine, Song

__all__ = [
    "EDITOR_TEMPERATURE",
    "WRITER_TEMPERATURE",
    "KaraokeMugen",
    "Mood",
    "Place",
    "ShownLine",
    "Song",
    "SongError",
    "SongFileError",
    "SongLookError",
    "SongModels",
    "SongService",
    "SongSourceError",
    "SongTranslationError",
    "write_songs",
]
