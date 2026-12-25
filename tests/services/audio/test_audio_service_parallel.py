from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import HANG_GUARD_S

from anishift.services.audio.commands import CommandResult
from anishift.services.audio.config import AudioConfig
from anishift.services.audio.errors import AudioConfigError
from anishift.services.audio.service import AudioService
from anishift.services.audio.types import AudioFormat, AudioRenderRequest, TimedClip


class ConcurrentNormalizationRunner:
    def __init__(self) -> None:
        self.barrier: threading.Barrier = threading.Barrier(4, timeout=HANG_GUARD_S)
        self.met: list[str] = []

    def run(
        self,
        command: tuple[str, ...],
        *,
        operation: str,
        timeout_s: float,
        cancel: threading.Event | None = None,
        on_stdout_line: Callable[[str], None] | None = None,
    ) -> CommandResult:
        del operation, timeout_s, cancel, on_stdout_line
        self.barrier.wait()
        self.met.append(command[-1])
        Path(command[-1]).write_bytes(b"\x00" * 480)
        return CommandResult(command=command, stdout="", stderr="", returncode=0)


def test_audio_service_normalizes_clips_concurrently_in_source_order(tmp_path: Path) -> None:
    clips: list[TimedClip] = []
    for index in range(4):
        source = tmp_path / f"clip-{index}.mp3"
        source.write_bytes(b"provider audio")
        clips.append(
            TimedClip(
                request_id=f"speech-{index}",
                start_ms=index * 1_000,
                end_ms=index * 1_000 + 500,
                source_order=index,
                clip_path=source,
                clip_format=AudioFormat.MP3,
                sample_rate=24_000,
                channels=1,
                duration_ms=500,
            ),
        )
    request = AudioRenderRequest(
        scope_id="parallel-normalization",
        source_path=tmp_path / "Episode.mkv",
        source_audio_path=None,
        clips=tuple(clips),
        tmp_root=tmp_path / "audio",
        destination=tmp_path / "Episode.eac3",
    )
    runner = ConcurrentNormalizationRunner()
    service = AudioService(
        AudioConfig(normalization_concurrency=4),
        runner=runner,
        ffmpeg=Path("ffmpeg"),
        ffprobe=Path("ffprobe"),
    )

    normalized = service._normalize_many(
        request,
        cancel=None,
    )

    assert not runner.barrier.broken
    assert len(runner.met) == 4
    assert [clip.timed_clip.request_id for clip in normalized] == [
        "speech-0",
        "speech-1",
        "speech-2",
        "speech-3",
    ]


def test_audio_config_rejects_non_positive_normalization_concurrency() -> None:
    with pytest.raises(AudioConfigError, match="normalization_concurrency"):
        AudioConfig(normalization_concurrency=0)
