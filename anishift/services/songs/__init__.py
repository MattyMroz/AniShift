"""Polish subtitles of openings, endings and songs inside episodes."""

from __future__ import annotations

from anishift.services.songs.errors import SongError, SongFileError, SongSourceError, SongTranslationError
from anishift.services.songs.karaoke_mugen import KaraokeMugen
from anishift.services.songs.overlay import write_songs
from anishift.services.songs.service import SongService
from anishift.services.songs.types import Place, ShownLine, Song

__all__ = [
    "KaraokeMugen",
    "Place",
    "ShownLine",
    "Song",
    "SongError",
    "SongFileError",
    "SongService",
    "SongSourceError",
    "SongTranslationError",
    "write_songs",
]
