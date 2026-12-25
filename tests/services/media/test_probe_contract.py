from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import BASE_PYTHON, DATA_DIR

from anishift.application.cancellation import CancellationToken, NeverCancelledToken
from anishift.errors import ErrorCode, UnsupportedMediaError
from anishift.services.extraction.service import parse_media_info
from anishift.services.media import probe
from anishift.services.media._process import (
    ProcessExecutionError,
    ProcessFailureReason,
    SubprocessRunner,
)
from anishift.services.media.mkv import parse_mkv_catalog
from anishift.services.media.mp4 import parse_mp4_catalog
from anishift.services.media.probe import DefaultMediaProbe
from anishift.services.media.types import ContainerKind, MediaCatalog, MediaTrack, MediaTrackKind


def _mkv_payload() -> str:
    return json.dumps(
        {
            "container": {
                "recognized": True,
                "supported": True,
                "properties": {"duration": 2_000_000_000},
            },
            "tracks": [
                {
                    "id": 0,
                    "type": "video",
                    "properties": {"codec_id": "V_MPEG4/ISO/AVC", "language": "und"},
                },
                {
                    "id": 1,
                    "type": "audio",
                    "properties": {
                        "codec_id": "A_AAC",
                        "language": "jpn",
                        "track_name": "Main",
                        "default_track": True,
                    },
                },
                {
                    "id": 2,
                    "type": "subtitles",
                    "properties": {
                        "codec_id": "S_TEXT/UTF8",
                        "language": "pol",
                        "forced_track": True,
                    },
                },
            ],
            "attachments": [{"file_name": "font.ttf"}],
        }
    )


def _mp4_payload() -> str:
    return json.dumps(
        {
            "streams": [
                {"index": 0, "codec_type": "video", "codec_name": "h264", "tags": {}},
                {
                    "index": 1,
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "tags": {"language": "jpn", "title": "Main"},
                    "disposition": {"default": 1},
                },
                {
                    "index": 2,
                    "codec_type": "subtitle",
                    "codec_name": "mov_text",
                    "codec_tag_string": "tx3g",
                    "tags": {"language": "pol"},
                    "disposition": {"forced": 1},
                },
            ],
            "format": {"duration": "2.000000"},
        }
    )


def _neutral_tracks(catalog: MediaCatalog) -> tuple[tuple[object, ...], ...]:
    return tuple(
        (
            track.track_id,
            track.kind,
            track.language,
            track.name,
            track.is_default,
            track.is_forced,
            track.subtitle_format,
        )
        for track in catalog.tracks
    )


def test_mkv_and_mp4_map_the_same_material_to_neutral_tracks() -> None:
    mkv = parse_mkv_catalog(Path("episode.mkv"), _mkv_payload())
    mp4 = parse_mp4_catalog(Path("episode.mp4"), _mp4_payload())
    assert mkv.container is ContainerKind.MKV
    assert mp4.container is ContainerKind.MP4
    assert mkv.duration_us == mp4.duration_us == 2_000_000
    assert _neutral_tracks(mkv) == _neutral_tracks(mp4)
    assert mkv.attachments == ("font.ttf",)
    assert mp4.attachments == ()


def test_missing_or_und_language_maps_to_none() -> None:
    mkv = parse_mkv_catalog(Path("episode.mkv"), _mkv_payload())
    mp4 = parse_mp4_catalog(Path("episode.mp4"), _mp4_payload())
    assert mkv.tracks[0].language is None
    assert mp4.tracks[0].language is None


@pytest.mark.unit
@pytest.mark.parametrize(
    ("picture", "expected_us"),
    [
        ("00:23:40.045000000", 1_420_045_000),
        ("00:23:40.5", 1_420_500_000),
        ("01:00:00.000000000", 1_479_980_000),
        ("00:00:00.000000000", 1_479_980_000),
        ("unknown", 1_479_980_000),
        (None, 1_479_980_000),
    ],
)
def test_mkv_duration_is_the_length_of_the_picture_when_another_track_runs_longer(
    picture: str | None, expected_us: int
) -> None:
    raw: dict[str, Any] = json.loads(_mkv_payload())
    raw["container"]["properties"]["duration"] = 1_479_980_000_000
    if picture is not None:
        raw["tracks"][0]["properties"]["tag_duration"] = picture
    raw["tracks"][2]["properties"]["tag_duration"] = "00:24:39.980000000"

    assert parse_mkv_catalog(Path("episode.mkv"), json.dumps(raw)).duration_us == expected_us


@pytest.mark.unit
@pytest.mark.parametrize("cover_first", [True, False])
def test_mkv_duration_ignores_a_cover_image_and_counts_the_hours_of_the_film(*, cover_first: bool) -> None:
    raw: dict[str, Any] = json.loads(_mkv_payload())
    raw["container"]["properties"]["duration"] = 7_500_000_000_000
    film: dict[str, Any] = raw["tracks"][0]
    film["properties"]["tag_duration"] = "02:01:05.250000000"
    cover: dict[str, Any] = {
        "id": 9,
        "type": "video",
        "properties": {"codec_id": "V_MJPEG", "tag_duration": "00:00:00.040000000"},
    }
    raw["tracks"] = [cover, *raw["tracks"]] if cover_first else [*raw["tracks"], cover]

    assert parse_mkv_catalog(Path("film.mkv"), json.dumps(raw)).duration_us == 7_265_250_000


@pytest.mark.unit
@pytest.mark.parametrize("start_ns", [None, 0, 5_005_000_000, -5_005_000_000])
def test_mkv_track_start_survives_legacy_and_neutral_mapping(start_ns: int | None) -> None:
    raw: dict[str, Any] = json.loads((DATA_DIR / "youjo-senki-ii-01.json").read_text(encoding="utf-8"))
    for track in raw["tracks"]:
        track["properties"].pop("minimum_timestamp", None)
    if start_ns is not None:
        raw["tracks"][0]["properties"]["minimum_timestamp"] = start_ns
    payload: str = json.dumps(raw)
    expected: int | None = None if start_ns is None else start_ns // 1000

    assert parse_media_info(Path("episode.mkv"), payload).tracks[0].start_us == expected
    assert parse_mkv_catalog(Path("episode.mkv"), payload).tracks[0].start_us == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    ("start", "expected"),
    [(None, None), ("N/A", None), ("0", 0), ("5.005", 5_005_000), ("-0.0000015", -2), ("1.0000005", 1_000_001)],
)
def test_mp4_track_start_uses_decimal_microseconds(start: str | None, expected: int | None) -> None:
    raw: dict[str, Any] = json.loads(_mp4_payload())
    if start is not None:
        raw["streams"][1]["start_time"] = start
    catalog: MediaCatalog = parse_mp4_catalog(Path("episode.mp4"), json.dumps(raw))

    assert catalog.tracks[0].start_us is None
    assert catalog.tracks[1].start_us == expected


def test_default_probe_forwards_cancel_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Path, CancellationToken, float]] = []
    expected = MediaCatalog(Path("episode.mkv"), ContainerKind.MKV, 0, ())

    def fake_identify(
        path: Path,
        *,
        cancel: CancellationToken,
        timeout_s: float,
        runner: object,
    ) -> MediaCatalog:
        calls.append((path, cancel, timeout_s))
        return expected

    monkeypatch.setattr(probe, "identify_mkv", fake_identify)
    token = NeverCancelledToken()
    result = DefaultMediaProbe().identify(Path("episode.mkv"), cancel=token, timeout_s=12.5)
    assert result is expected
    assert calls == [(Path("episode.mkv"), token, 12.5)]


def test_default_probe_rejects_unsupported_suffix() -> None:
    with pytest.raises(UnsupportedMediaError) as raised:
        DefaultMediaProbe().identify(
            Path("episode.avi"),
            cancel=NeverCancelledToken(),
            timeout_s=1.0,
        )
    assert raised.value.context.code is ErrorCode.MEDIA_UNSUPPORTED


class _CancelsAfterFirstPoll:
    def __init__(self) -> None:
        self.checks: int = 0

    def is_cancelled(self) -> bool:
        self.checks += 1
        return self.checks > 1

    def raise_if_cancelled(self) -> None:
        return None


def test_subprocess_runner_terminates_on_cancel() -> None:
    command = (BASE_PYTHON, "-c", "import time; time.sleep(5)")
    with pytest.raises(ProcessExecutionError) as raised:
        SubprocessRunner().run(command, cancel=_CancelsAfterFirstPoll(), timeout_s=2.0)
    assert raised.value.reason is ProcessFailureReason.CANCELLED


def test_subprocess_runner_terminates_on_timeout() -> None:
    command = (BASE_PYTHON, "-c", "import time; time.sleep(5)")
    with pytest.raises(ProcessExecutionError) as raised:
        SubprocessRunner().run(command, cancel=NeverCancelledToken(), timeout_s=0.01)
    assert raised.value.reason is ProcessFailureReason.TIMED_OUT


def test_media_track_rejects_subtitle_format_on_audio() -> None:
    with pytest.raises(ValueError, match="Only subtitle"):
        MediaTrack(
            track_id=1,
            kind=MediaTrackKind.AUDIO,
            codec_id="aac",
            language=None,
            name=None,
            is_default=False,
            is_forced=False,
            subtitle_format="srt",
        )


@pytest.mark.unit
@pytest.mark.parametrize(("count", "expected"), [(303, 303), (0, 0), (None, None)])
def test_mkv_subtitle_track_carries_its_event_count(count: int | None, expected: int | None) -> None:
    payload: dict[str, Any] = json.loads(_mkv_payload())
    payload["tracks"][1]["properties"]["num_index_entries"] = 40
    if count is not None:
        payload["tracks"][2]["properties"]["num_index_entries"] = count
    catalog: MediaCatalog = parse_mkv_catalog(Path("episode.mkv"), json.dumps(payload))
    assert catalog.tracks[1].entries is None
    assert catalog.tracks[2].entries == expected


@pytest.mark.unit
def test_mp4_subtitle_stream_is_kept_as_a_subtitle_track() -> None:
    catalog: MediaCatalog = parse_mp4_catalog(Path("episode.mp4"), _mp4_payload())
    assert [track.kind for track in catalog.tracks] == [
        MediaTrackKind.VIDEO,
        MediaTrackKind.AUDIO,
        MediaTrackKind.SUBTITLES,
    ]


@pytest.mark.unit
def test_media_track_rejects_entries_on_audio() -> None:
    with pytest.raises(ValueError, match="Only subtitle"):
        MediaTrack(1, MediaTrackKind.AUDIO, "aac", None, None, is_default=False, is_forced=False, entries=3)


@pytest.mark.unit
def test_media_track_rejects_negative_entries() -> None:
    with pytest.raises(ValueError, match="negative"):
        MediaTrack(2, MediaTrackKind.SUBTITLES, "ass", None, None, is_default=False, is_forced=False, entries=-1)
