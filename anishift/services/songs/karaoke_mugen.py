"""Read songs, timed lyrics and reference recordings from Karaoke Mugen."""

from __future__ import annotations

from collections.abc import Mapping
from http import HTTPStatus
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote

import httpx

from anishift.services.http_requests import MAX_BODY_BYTES, USER_AGENT
from anishift.services.songs.errors import SongFileError, SongSourceError
from anishift.services.songs.types import CatalogSong
from anishift.utils.logger import get_logger

__all__ = ["KaraokeMugen"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_SEARCH_URL: Final[str] = "https://kara.moe/api/karas/search"
"""Public song search."""

_LYRICS_URL: Final[str] = "https://kara.moe/downloads/lyrics/"
"""Folder of the timed ASS lyrics."""

_MEDIA_URL: Final[str] = "https://kara.moe/downloads/medias/"
"""Folder of the recordings the lyrics are timed to."""

_TIMEOUT_S: Final[float] = 60.0
"""Timeout of one request; one part of a recording has at most ``MAX_BODY_BYTES``."""

_MAX_MEDIA_BYTES: Final[int] = 200 * 1024 * 1024
"""Largest recording worth downloading; the largest of the first 45 had 74 MB."""

_MAX_SONGS: Final[int] = 50
"""Songs asked for at once; the largest series of the first study had 4."""

_SONG_TYPES: Final[tuple[str, ...]] = ("OP", "ED", "IN")
"""Openings, endings and songs inside a scene; music videos and full-length tracks do not play in episodes."""

_FULL_VERSION: Final[str] = "Full"
"""Version name of the full-length track, whose lines do not follow the TV size."""


# ── Requests ──────────────────────────────────────────────────────────────────


class KaraokeMugen:
    """Fetch songs through a caller-owned HTTP client, one request at a time."""

    def __init__(self, http: httpx.Client, *, timeout_s: float = _TIMEOUT_S) -> None:
        self._http: httpx.Client = http
        self._timeout_s: float = timeout_s

    def songs(self, anilist_id: int) -> tuple[CatalogSong, ...]:
        """Return the TV-size songs of one AniList entry that have timed lyrics."""
        response: httpx.Response = self._get(
            _SEARCH_URL, params={"q": f"eid:anilist,{anilist_id}", "size": str(_MAX_SONGS)}
        )
        try:
            entries: list[Mapping[str, Any]] = response.json()["content"]
            songs: tuple[CatalogSong, ...] = tuple(song for entry in entries if (song := _song(entry)) is not None)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
            message: str = "Karaoke Mugen returned an unknown song list"
            raise SongSourceError(message) from error
        logger.info("Song base read", anilist_id=anilist_id, entries=len(entries), songs=len(songs))
        return songs

    def lyrics(self, song: CatalogSong) -> str:
        """Return the timed ASS lyrics of one song."""
        response: httpx.Response = self._get(_LYRICS_URL + quote(song.lyrics_file, safe=""))
        try:
            return response.content.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            message: str = "Karaoke Mugen lyrics are not UTF-8"
            raise SongSourceError(message) from error

    def download_recording(self, song: CatalogSong, destination: Path) -> None:
        """Save the reference recording of one song, read in parts that fit the shared response limit."""
        message: str
        if song.media_bytes > _MAX_MEDIA_BYTES:
            message = "Karaoke Mugen lists a recording above the size limit"
            raise SongSourceError(message)
        url: str = _MEDIA_URL + quote(song.media_file, safe="")
        try:
            with destination.open("wb") as stream:
                for start in range(0, song.media_bytes, MAX_BODY_BYTES):
                    end: int = min(start + MAX_BODY_BYTES, song.media_bytes) - 1
                    stream.write(self._part(url, start, end))
        except OSError as error:
            message = "Song recording could not be saved"
            raise SongFileError(message) from error
        logger.info("Song recording downloaded", song=song.name, size=song.media_bytes)

    def _part(self, url: str, start: int, end: int) -> bytes:
        body: bytes = self._get(
            url, headers={"Range": f"bytes={start}-{end}"}, expected=HTTPStatus.PARTIAL_CONTENT
        ).content
        if len(body) != end - start + 1:
            message: str = "Karaoke Mugen returned a recording part of another size"
            raise SongSourceError(message)
        return body

    def _get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        expected: HTTPStatus = HTTPStatus.OK,
    ) -> httpx.Response:
        message: str
        try:
            response: httpx.Response = self._http.get(
                url, params=params, headers={"User-Agent": USER_AGENT, **(headers or {})}, timeout=self._timeout_s
            )
        except httpx.HTTPError as error:
            logger.warning("Song base request failed", provider="karaoke_mugen", reason=type(error).__name__)
            message = "Karaoke Mugen could not be reached"
            raise SongSourceError(message) from error
        if response.status_code != expected:
            logger.warning("Song base request refused", provider="karaoke_mugen", status=response.status_code)
            message = f"Karaoke Mugen answered with HTTP {response.status_code}"
            raise SongSourceError(message)
        return response


def _song(entry: Mapping[str, Any]) -> CatalogSong | None:
    types: list[str] = [tag["name"] for tag in entry["songtypes"]]
    kind: str | None = next((name for name in _SONG_TYPES if name in types), None)
    versions: list[str] = [tag["name"] for tag in entry["versions"]]
    if kind is None or not entry["lyrics_infos"] or _FULL_VERSION in versions:
        return None
    titles: Mapping[str, str] = entry["titles"]
    return CatalogSong(
        song_id=str(entry["kid"]),
        name=f"{kind}{entry['songorder'] or 1}",
        title=titles.get(entry["titles_default_language"]) or next(iter(titles.values()), ""),
        singers=", ".join(tag["name"] for tag in entry["singers"]),
        lyrics_file=str(entry["lyrics_infos"][0]["filename"]),
        media_file=str(entry["mediafile"]),
        media_bytes=int(entry["mediasize"]),
    )
