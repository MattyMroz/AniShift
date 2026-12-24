from __future__ import annotations

import array
import json
import math
import random
import subprocess
import wave
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import requires_binaries

from anishift.platform.binaries import Binary, require_binary
from anishift.services.llm.types import LlmRequest, LlmResponse, LlmUsage
from anishift.services.songs import service
from anishift.services.songs.errors import SongFileError, SongSourceError
from anishift.services.songs.karaoke_mugen import KaraokeMugen
from anishift.services.songs.placement import find_place
from anishift.services.songs.recording import read_fingerprint, read_frames
from anishift.services.songs.season import load_season, save_season
from anishift.services.songs.service import SongService
from anishift.services.songs.translation import SongModels
from anishift.services.songs.types import CatalogSong, Mood, Place, Song, SongColors, SongLine, Syllable

_KARAOKE: str = (
    "[Script Info]\nScriptType: v4.00+\n\n[V4+ Styles]\nFormat: Name, Fontname\nStyle: Main,Arial\n\n[Events]\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    "Comment: 0,0:00:05.00,0:00:08.00,Main,,0,0,0,karaoke,{\\k20}ka{\\k30}wa mo\n"
)
_RATE: int = 11025


def _fingerprint(items: int, seed: int) -> bytes:
    return random.Random(seed).randbytes(4 * items)  # noqa: S311


def _entry(song_id: str, name: str) -> CatalogSong:
    return CatalogSong(song_id, name, "Kawa", "Nikt", f"{song_id}.ass", f"{song_id}.mp4", 1)


class _Base(KaraokeMugen):
    def __init__(self, *songs: CatalogSong, broken: str = "") -> None:
        self.listed: tuple[CatalogSong, ...] = songs
        self.broken: str = broken

    def songs(self, anilist_id: int) -> tuple[CatalogSong, ...]:
        assert anilist_id == 7
        return self.listed

    def lyrics(self, song: CatalogSong) -> str:
        if song.song_id == self.broken:
            raise SongSourceError(song.song_id)
        return _KARAOKE

    def download_recording(self, song: CatalogSong, destination: Path) -> None:
        destination.write_text(song.song_id, encoding="utf-8")


class _Model:
    def __init__(self) -> None:
        self.calls: int = 0

    def complete(self, request: LlmRequest) -> LlmResponse:
        assert request.messages
        self.calls += 1
        return LlmResponse(
            "# Sens\nNastrój: bojowy\n[1] rzeka\n# Piosenka\n[1] i rzeka", "fake", "fake", "stop", 0.0, LlmUsage()
        )


class _Editor:
    def complete(self, request: LlmRequest) -> LlmResponse:
        assert request.messages
        return LlmResponse("[1] i rzeka", "fake", "fake", "stop", 0.0, LlmUsage())


def _service(base: KaraokeMugen, writer: _Model, folder: Path) -> SongService:
    return SongService(base, SongModels(writer, _Editor()), folder)


@pytest.fixture
def heard(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    audio: dict[str, bytes] = {"first": _fingerprint(700, 1), "second": _fingerprint(700, 2)}

    def fingerprint(_: Path, media: Path) -> bytes:
        return audio[media.stem] if media.stem in audio else audio[media.read_text(encoding="utf-8")]

    monkeypatch.setattr(service, "read_fingerprint", fingerprint)
    monkeypatch.setattr(service, "read_frames", lambda *_: bytes((20, 60, 240)) * 10)
    return audio


@pytest.mark.unit
@pytest.mark.usefixtures("heard")
def test_update_season_translates_each_song_once_and_keeps_the_edits_of_the_owner(tmp_path: Path) -> None:
    path: Path = tmp_path / "songs" / "7.json"
    model: _Model = _Model()

    songs: tuple[Song, ...] = _service(_Base(_entry("first", "OP1")), model, tmp_path).update_season(
        path, 7, about="Bajka."
    )
    assert songs[0].mood is Mood.FIERCE
    assert [line.polish for line in songs[0].lines] == ["i rzeka"]
    assert songs[0].lines[0].syllables == (Syllable(5000, 200, "ka"), Syllable(5200, 300, "wa mo"))
    path.write_text(path.read_text(encoding="utf-8").replace("i rzeka", "i strumień"), encoding="utf-8")
    both: _Base = _Base(_entry("first", "OP1"), _entry("second", "OP2"))
    songs = _service(both, model, tmp_path).update_season(path, 7, about="Bajka.")

    assert model.calls == 2
    assert [song.lines[0].polish for song in songs] == ["i strumień", "i rzeka"]
    assert load_season(path) == songs


@pytest.mark.unit
@pytest.mark.usefixtures("heard")
def test_update_season_keeps_an_edit_made_while_a_new_song_is_prepared(tmp_path: Path) -> None:
    path: Path = tmp_path / "7.json"
    base: _Base = _Base(_entry("first", "OP1"))
    _service(base, _Model(), tmp_path).update_season(path, 7, about="Bajka.")

    class _Owner(_Model):
        def complete(self, request: LlmRequest) -> LlmResponse:
            path.write_text(path.read_text(encoding="utf-8").replace("i rzeka", "i strumień"), encoding="utf-8")
            return super().complete(request)

    base.listed = (_entry("first", "OP1"), _entry("second", "OP2"))
    songs: tuple[Song, ...] = _service(base, _Owner(), tmp_path).update_season(path, 7, about="Bajka.")

    assert [song.lines[0].polish for song in songs] == ["i strumień", "i rzeka"]
    assert load_season(path) == songs


@pytest.mark.unit
@pytest.mark.usefixtures("heard")
def test_update_season_keeps_the_song_another_pass_saved_meanwhile(tmp_path: Path) -> None:
    path: Path = tmp_path / "7.json"
    base: _Base = _Base(_entry("first", "OP1"))

    class _Other(_Model):
        def complete(self, request: LlmRequest) -> LlmResponse:
            _service(base, _Model(), tmp_path).update_season(path, 7, about="Bajka.")
            path.write_text(path.read_text(encoding="utf-8").replace("i rzeka", "i strumień"), encoding="utf-8")
            return super().complete(request)

    songs: tuple[Song, ...] = _service(base, _Other(), tmp_path).update_season(path, 7, about="Bajka.")

    assert [song.lines[0].polish for song in songs] == ["i strumień"]


@pytest.mark.unit
@pytest.mark.usefixtures("heard")
def test_update_season_leaves_a_failed_song_for_the_next_call(tmp_path: Path) -> None:
    path: Path = tmp_path / "7.json"
    base: _Base = _Base(_entry("first", "OP1"), _entry("second", "OP2"), broken="first")

    songs: tuple[Song, ...] = _service(base, _Model(), tmp_path).update_season(path, 7, about="Bajka.")

    assert [song.name for song in songs] == ["OP2"]
    base.broken = ""
    songs = _service(base, _Model(), tmp_path).update_season(path, 7, about="Bajka.")
    assert [song.name for song in songs] == ["OP2", "OP1"]


@pytest.mark.unit
def test_episode_lines_recognise_a_new_opening_and_an_opening_at_the_end(
    tmp_path: Path, heard: dict[str, bytes]
) -> None:
    songs: list[Song] = [
        Song(name, name, "Kawa", SongColors("#0A84D2", "#5C0A0A"), (SongLine(5000, 8000, "a", name),), heard[name])
        for name in ("first", "second")
    ]
    heard["old"] = _fingerprint(500, 5) + heard["first"] + _fingerprint(800, 6)
    heard["new"] = _fingerprint(300, 7) + heard["second"] + _fingerprint(1000, 8)
    heard["final"] = _fingerprint(2000, 9) + heard["first"]
    heard["none"] = _fingerprint(2500, 10)
    finder: SongService = _service(_Base(), _Model(), tmp_path)

    shown: dict[str, list[tuple[int, str]]] = {
        episode: [(line.start_ms // 1000, line.text) for line in finder.episode_lines(Path(f"{episode}.mkv"), songs)]
        for episode in ("old", "new", "final", "none")
    }

    assert shown == {"old": [(66, "first")], "new": [(41, "second")], "final": [(252, "first")], "none": []}


@pytest.mark.unit
def test_places_keep_the_closer_of_two_versions_heard_at_one_time(tmp_path: Path, heard: dict[str, bytes]) -> None:
    close: bytes = heard["first"]
    other: bytes = bytes(byte ^ 1 for byte in close)
    songs: list[Song] = [
        Song(name, name, "Kawa", SongColors("#0A84D2", "#5C0A0A"), (), audio)
        for name, audio in (("other", other), ("close", close))
    ]
    heard["episode"] = _fingerprint(300, 7) + close

    places = _service(_Base(), _Model(), tmp_path).places(Path("episode.mkv"), songs)

    assert [song.name for song, _ in places] == ["close"]


@pytest.mark.unit
@pytest.mark.parametrize(("written", "mood"), [("Mroczny ", Mood.DARK), ("senny", None), ("", None), (None, None)])
def test_load_season_with_a_mood_typed_by_hand_keeps_the_songs(
    tmp_path: Path, written: str | None, mood: Mood | None
) -> None:
    path: Path = tmp_path / "7.json"
    colors: SongColors = SongColors("#0A84D2", "#5C0A0A")
    song: Song = Song("a", "OP1", "Kawa", colors, (SongLine(1, 2, "kawa", "rzeka"),), b"\x01", Mood.JOYFUL)
    save_season(path, [song])
    document: dict[str, list[dict[str, object]]] = json.loads(path.read_text(encoding="utf-8"))
    document["songs"][0]["mood"] = written
    path.write_text(json.dumps(document), encoding="utf-8")

    assert load_season(path) == (replace(song, mood=mood),)


@pytest.mark.unit
@pytest.mark.parametrize("change", [{"glow": "blue"}, {"lines": [{"polish": "a"}]}, {"fingerprint": "?"}])
def test_load_season_with_a_broken_edit_is_a_file_error(tmp_path: Path, change: dict[str, object]) -> None:
    path: Path = tmp_path / "7.json"
    song: Song = Song(
        "a", "OP1", "Kawa", SongColors("#0A84D2", "#5C0A0A"), (SongLine(1, 2, "kawa", "rzeka"),), b"\x01", Mood.DARK
    )
    save_season(path, [song, replace(song, song_id="b", mood=None)])
    assert load_season(path) == (song, replace(song, song_id="b", mood=None))
    document: dict[str, list[dict[str, object]]] = json.loads(path.read_text(encoding="utf-8"))
    document["songs"][0].update(change)
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(SongFileError):
        load_season(path)


def _melody(seconds: int, seed: int) -> array.array[int]:
    notes: random.Random = random.Random(seed)  # noqa: S311
    samples: array.array[int] = array.array("h")
    for _ in range(4 * seconds):
        tones: list[float] = [220 * 2 ** (notes.randrange(36) / 12) for _ in range(3)]
        samples.extend(
            int(6000 * sum(math.sin(2 * math.pi * tone * step / _RATE) for tone in tones) / 3)
            for step in range(_RATE // 4)
        )
    return samples


def _save(path: Path, samples: array.array[int]) -> Path:
    with wave.open(str(path), "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(_RATE)
        sound.writeframes(samples.tobytes())
    return path


@pytest.mark.integration
@requires_binaries(Binary.FFMPEG)
def test_ffmpeg_fingerprints_place_a_synthetic_song_within_the_sung_time(tmp_path: Path) -> None:
    ffmpeg: Path = require_binary(Binary.FFMPEG)
    melody: array.array[int] = _melody(60, 1)
    song: bytes = read_fingerprint(ffmpeg, _save(tmp_path / "song.wav", melody))
    episode: bytes = read_fingerprint(ffmpeg, _save(tmp_path / "episode.wav", _melody(33, 2) + melody + _melody(20, 3)))

    place: Place | None = find_place(song, episode)

    assert place is not None
    assert place.offset_ms == pytest.approx(33_000, abs=150)
    assert find_place(song, read_fingerprint(ffmpeg, _save(tmp_path / "other.wav", _melody(90, 4)))) is None


@pytest.mark.integration
@requires_binaries(Binary.FFMPEG)
def test_ffmpeg_reads_small_frames_and_reports_a_missing_picture(tmp_path: Path) -> None:
    ffmpeg: Path = require_binary(Binary.FFMPEG)
    video: Path = tmp_path / "video.mkv"
    subprocess.run(  # noqa: S603
        [str(ffmpeg), "-v", "error", "-f", "lavfi", "-i", "color=blue:s=128x72:d=4:r=10", str(video)], check=True
    )

    assert len(read_frames(ffmpeg, video)) == 2 * 64 * 36 * 3
    with pytest.raises(SongFileError):
        read_frames(ffmpeg, _save(tmp_path / "sound.wav", _melody(1, 1)))
