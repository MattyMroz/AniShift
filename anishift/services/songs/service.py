"""Prepare the songs of one series and find the lines each episode plays."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from anishift.errors import AniShiftError
from anishift.services.songs.colors import song_colors
from anishift.services.songs.karaoke_mugen import KaraokeMugen
from anishift.services.songs.lyrics import sung_lines
from anishift.services.songs.placement import find_place, heard_again, shown_lines
from anishift.services.songs.recording import read_fingerprint, read_frames
from anishift.services.songs.season import load_season, save_season
from anishift.services.songs.translation import SongModels, TranslatedSong, translate_song
from anishift.services.songs.types import CatalogSong, Place, ShownLine, Song, SongLine
from anishift.utils.logger import get_logger

__all__ = ["SongService"]

logger = get_logger(__name__)


class SongService:
    """Join the song base, FFmpeg and the models around one season file per series."""

    def __init__(self, base: KaraokeMugen, models: SongModels, ffmpeg: Path) -> None:
        self._base: KaraokeMugen = base
        self._models: SongModels = models
        self._ffmpeg: Path = ffmpeg

    def update_season(self, path: Path, anilist_id: int, *, about: str) -> tuple[Song, ...]:
        """Add the songs a season file lacks and return all of them; a song already saved is never changed.

        A song that fails is logged and left for the next call. Raise when the base or the season file fails.
        """
        saved: set[str] = {song.song_id for song in load_season(path)}
        for entry in self._base.songs(anilist_id):
            if entry.song_id in saved:
                continue
            try:
                song: Song | None = self._prepare(entry, about)
            except AniShiftError as error:
                logger.warning(
                    "Song not prepared", song=entry.name, code=error.context.code, reason=type(error).__name__
                )
                continue
            if song is not None:
                _add_song(path, song)
        return load_season(path)

    def places(self, video: Path, songs: Iterable[Song]) -> tuple[tuple[Song, Place], ...]:
        """Return the songs an episode plays, by time; of two versions heard at one time only the closer one stays."""
        episode: bytes = read_fingerprint(self._ffmpeg, video)
        heard: list[tuple[Song, Place]] = [
            (song, place) for song in songs if (place := find_place(song.fingerprint, episode)) is not None
        ]
        chosen: list[tuple[Song, Place]] = []
        for song, place in sorted(heard, key=lambda item: item[1].error):
            if not any(_overlap(place, other) for _, other in chosen):
                chosen.append((song, place))
                if heard_again(song.fingerprint, episode, place):
                    logger.warning("Song plays twice and gets its lines once", song=song.name)
        logger.info("Songs placed", heard=len(heard), chosen=[song.name for song, _ in chosen])
        return tuple(sorted(chosen, key=lambda item: item[1].offset_ms))

    def episode_lines(self, video: Path, songs: Iterable[Song]) -> tuple[ShownLine, ...]:
        """Return every Polish song line of one episode with its time and colours."""
        return tuple(line for song, place in self.places(video, songs) for line in shown_lines(song, place))

    def _prepare(self, entry: CatalogSong, about: str) -> Song | None:
        lines: tuple[SongLine, ...] = sung_lines(self._base.lyrics(entry))
        if not lines:
            logger.warning("Song without lines skipped", song=entry.name)
            return None
        with TemporaryDirectory(prefix="anishift-song-") as folder:
            recording: Path = Path(folder) / "recording"
            self._base.download_recording(entry, recording)
            fingerprint: bytes = read_fingerprint(self._ffmpeg, recording)
            frames: bytes = read_frames(self._ffmpeg, recording)
        translated: TranslatedSong = translate_song(self._models, entry, lines, about=about)
        logger.info("Song prepared", song=entry.name, lines=len(lines), mood=translated.mood)
        return Song(
            song_id=entry.song_id,
            name=entry.name,
            title=entry.title,
            colors=song_colors(frames),
            lines=tuple(replace(line, polish=text) for line, text in zip(lines, translated.texts, strict=True)),
            fingerprint=fingerprint,
            mood=translated.mood,
        )


def _add_song(path: Path, song: Song) -> None:
    """Read the season file again before the write, because the owner may have edited it while the song was prepared."""
    songs: tuple[Song, ...] = load_season(path)
    if all(saved.song_id != song.song_id for saved in songs):
        save_season(path, (*songs, song))


def _overlap(place: Place, other: Place) -> bool:
    return any(
        place.offset_ms + start < other.offset_ms + other_end and other.offset_ms + other_start < place.offset_ms + end
        for start, end in place.spans
        for other_start, other_end in other.spans
    )
