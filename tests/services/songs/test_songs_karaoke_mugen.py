from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from anishift.services.http_requests import MAX_BODY_BYTES, USER_AGENT, RequestControl
from anishift.services.songs.errors import SongSourceError
from anishift.services.songs.karaoke_mugen import KaraokeMugen
from anishift.services.songs.lyrics import sung_lines
from anishift.services.songs.types import CatalogSong

_SONG: CatalogSong = CatalogSong("kid-1", "OP2", "Kawa", "Nikt", "kid-1.ass", "kid-1.mp4", 10)


def _base(respond: Callable[[httpx.Request], httpx.Response]) -> KaraokeMugen:
    return KaraokeMugen(httpx.Client(transport=httpx.MockTransport(respond)))


def _entry(kind: str, *, version: str | None = None, lyrics: bool = True, order: int | None = 2) -> dict[str, object]:
    return {
        "kid": "kid-1",
        "titles": {"jpn": "川", "qro": "Kawa"},
        "titles_default_language": "qro",
        "songorder": order,
        "songtypes": [{"name": kind}],
        "versions": [] if version is None else [{"name": version}],
        "singers": [{"name": "Nikt"}],
        "lyrics_infos": [{"filename": "kid-1.ass", "default": True}] if lyrics else [],
        "mediafile": "kid-1.mp4",
        "mediasize": 10,
    }


@pytest.mark.unit
def test_songs_reads_tv_size_songs_with_lyrics_of_one_anilist_entry() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "kara.moe"
        assert request.url.params["q"] == "eid:anilist,7"
        assert request.headers["User-Agent"] == USER_AGENT
        entries: list[dict[str, object]] = [
            _entry("OP"),
            _entry("ED", order=None),
            _entry("MV"),
            _entry("OP", version="Full"),
            _entry("IN", lyrics=False),
        ]
        return httpx.Response(200, json={"content": entries})

    songs: tuple[CatalogSong, ...] = _base(respond).songs(7)

    assert songs == (_SONG, replace(_SONG, name="ED1"))


@pytest.mark.unit
@pytest.mark.parametrize(
    "answer",
    [httpx.Response(503), httpx.Response(200, text="<html>"), httpx.Response(200, json={"content": [{"kid": "a"}]})],
)
def test_songs_with_an_unusable_answer_is_a_source_error(answer: httpx.Response) -> None:
    with pytest.raises(SongSourceError):
        _base(lambda _: answer).songs(7)


@pytest.mark.unit
def test_songs_without_a_connection_is_a_source_error() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        message: str = "refused"
        raise httpx.ConnectError(message, request=request)

    with pytest.raises(SongSourceError):
        _base(respond).songs(7)


@pytest.mark.unit
def test_download_recording_reads_parts_that_pass_the_shared_response_limit(tmp_path: Path) -> None:
    media: bytes = bytes(range(256)) * (MAX_BODY_BYTES // 256) + b"end"
    asked: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        asked.append(request.headers["Range"])
        first, last = (int(value) for value in request.headers["Range"].removeprefix("bytes=").split("-"))
        return httpx.Response(206, content=media[first : last + 1])

    recording: Path = tmp_path / "recording"
    now: list[float] = [1000.0]
    control: RequestControl = RequestControl(
        httpx.MockTransport(respond),
        clock=lambda: now[0],
        sleep=lambda delay: now.__setitem__(0, now[0] + delay),
    )
    with httpx.Client(transport=control) as http:
        KaraokeMugen(http).download_recording(replace(_SONG, media_bytes=len(media)), recording)

    assert recording.read_bytes() == media
    assert asked == [f"bytes=0-{MAX_BODY_BYTES - 1}", f"bytes={MAX_BODY_BYTES}-{MAX_BODY_BYTES + 2}"]


@pytest.mark.unit
@pytest.mark.parametrize("answer", [httpx.Response(200, content=b"0123456789"), httpx.Response(206, content=b"01")])
def test_download_recording_with_another_part_is_a_source_error(answer: httpx.Response, tmp_path: Path) -> None:
    with pytest.raises(SongSourceError):
        _base(lambda _: answer).download_recording(_SONG, tmp_path / "recording")


@pytest.mark.unit
def test_download_recording_above_the_size_limit_asks_for_nothing(tmp_path: Path) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        raise AssertionError(request.url)

    with pytest.raises(SongSourceError):
        _base(respond).download_recording(replace(_SONG, media_bytes=10**9), tmp_path / "recording")
    assert not list(tmp_path.iterdir())


@pytest.mark.network
def test_karaoke_mugen_still_gives_songs_lyrics_and_parts_of_recordings(tmp_path: Path) -> None:
    recording: Path = tmp_path / "recording"
    with httpx.Client(transport=RequestControl(httpx.HTTPTransport())) as http:
        base: KaraokeMugen = KaraokeMugen(http)
        song: CatalogSong = next(song for song in base.songs(16498) if song.name == "OP1")
        lines: int = len(sung_lines(base.lyrics(song)))
        base.download_recording(replace(song, media_bytes=1000), recording)

    assert song.media_bytes > 1_000_000
    assert lines > 5
    assert recording.stat().st_size == 1000
