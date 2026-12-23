from __future__ import annotations

import threading
import wave
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from audio_test_helpers import write_tone_wav, write_wav
from conftest import requires_binaries

from anishift.application.artifacts import ArtifactKind
from anishift.application.products import product_suffix
from anishift.errors import ErrorCode, ErrorContext
from anishift.platform.binaries import Binary, resolve_binary
from anishift.services.audio.commands import CommandResult, SubprocessRunner
from anishift.services.audio.config import AudioConfig
from anishift.services.audio.errors import AudioProcessError
from anishift.services.audio.probe import measure_decoded_duration, probe_audio, probe_pcm_wav
from anishift.services.audio.service import AudioService, _notify, _replace_output
from anishift.services.audio.transcode import AudioTranscodeService
from anishift.services.audio.types import (
    AudioCodecProfile,
    AudioFormat,
    AudioProbe,
    AudioRenderRequest,
    AudioRenderResult,
    AudioRenderStatus,
    TimedClip,
)

FFMPEG = resolve_binary(Binary.FFMPEG)
FFPROBE = resolve_binary(Binary.FFPROBE)


class _ThrowingProgress:
    def on_audio_phase(self, scope_id: str, phase: str) -> None:
        del scope_id, phase
        raise RuntimeError("renderer unavailable")


class _RecordingRunner:
    def __init__(
        self,
        *,
        fail_operation: str = "",
        fail_occurrence: int = 1,
        force_rf64: bool = False,
    ) -> None:
        self._delegate = SubprocessRunner()
        self._fail_operation = fail_operation
        self._fail_occurrence = fail_occurrence
        self._force_rf64: bool = force_rf64
        self.rf64_operations: list[str] = []
        self._operation_counts: dict[str, int] = {}
        self.operations: list[str] = []
        self.timeouts: dict[str, float] = {}

    def run(
        self,
        command: tuple[str, ...],
        *,
        operation: str,
        timeout_s: float,
        cancel: threading.Event | None = None,
        on_stdout_line: Callable[[str], None] | None = None,
    ) -> CommandResult:
        if self._force_rf64 and "-rf64" in command:
            mode_index: int = command.index("-rf64") + 1
            assert command[mode_index] == "auto"
            command = (*command[:mode_index], "always", *command[mode_index + 1 :])
            self.rf64_operations.append(operation)
        self.operations.append(operation)
        self.timeouts[operation] = timeout_s
        occurrence: int = self._operation_counts.get(operation, 0) + 1
        self._operation_counts[operation] = occurrence
        if operation == self._fail_operation and occurrence == self._fail_occurrence:
            raise AudioProcessError(
                context=ErrorContext(
                    code=ErrorCode.AUDIO_FAILED,
                    message="forced audio failure",
                ),
            )
        return self._delegate.run(
            command,
            operation=operation,
            timeout_s=timeout_s,
            cancel=cancel,
            on_stdout_line=on_stdout_line,
        )


def test_audio_progress_observer_cannot_fail_audio_execution() -> None:
    _notify(_ThrowingProgress(), "scope", "mixing")


@pytest.mark.integration
@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
@pytest.mark.parametrize(
    ("offset_us", "offset_ms", "offset_samples"), [(5_005_000, 5005, 240_240), (4_983_667, 4984, 239_216)]
)
def test_source_offset_moves_decoded_signal_and_reuses_narrator(
    tmp_path: Path, offset_us: int, offset_ms: int, offset_samples: int
) -> None:
    source: Path = tmp_path / "source.wav"
    clip: Path = tmp_path / "clip.wav"
    write_tone_wav(source, frames=24_000)
    write_tone_wav(clip, frames=24_000)
    runner: _RecordingRunner = _RecordingRunner()
    service: AudioService = AudioService(
        AudioConfig(codec_profile=AudioCodecProfile.WAV), runner=runner, ffmpeg=FFMPEG, ffprobe=FFPROBE
    )
    late_clip: TimedClip = replace(_timed_clip(clip), start_ms=7_000, end_ms=7_500)
    request: AudioRenderRequest = AudioRenderRequest(
        "offset", tmp_path / "Episode.mkv", source, (late_clip,), tmp_path / "tmp", tmp_path / "mix.wav"
    )
    baseline: AudioRenderResult = service.render(request)
    result: AudioRenderResult = service.render(replace(request, source_offset_us=offset_us))

    assert result.status is AudioRenderStatus.COMPLETED
    assert result.narration_fingerprint == baseline.narration_fingerprint
    assert result.mix_fingerprint != baseline.mix_fingerprint
    assert runner.operations.count("wrap_narrator") == 1
    assert result.output_probe is not None
    assert result.narrator_path is not None
    narrator: AudioProbe | None = probe_pcm_wav(result.narrator_path)
    assert narrator is not None
    assert result.output_probe.duration_ms == max(narrator.duration_ms, 500 + offset_ms)
    with wave.open(str(request.destination), "rb") as decoded:
        frames: bytes = decoded.readframes(decoded.getnframes())
    samples: list[int] = [
        int.from_bytes(frames[index : index + 2], "little", signed=True) for index in range(0, len(frames), 2)
    ]
    active: list[int] = [index for index, sample in enumerate(samples) if abs(sample) > 100]
    assert active[0] == offset_samples


@pytest.mark.skipif(
    FFMPEG is None or FFPROBE is None,
    reason="bundled FFmpeg is unavailable",
)
def test_audio_service_renders_and_resumes_real_eac3(tmp_path: Path) -> None:
    clip_path = tmp_path / "clip.wav"
    write_wav(clip_path, frames=9_600)
    output_path = tmp_path / "Episode.eac3"
    output_path.write_bytes(b"foreign sidecar")
    request = AudioRenderRequest(
        scope_id="episode-scope",
        source_path=tmp_path / "Episode.mkv",
        source_audio_path=None,
        clips=(_timed_clip(clip_path),),
        tmp_root=tmp_path / "tmp" / "episode-scope" / "audio",
        destination=output_path,
    )
    runner = _RecordingRunner()
    service = AudioService(
        AudioConfig(codec_profile=AudioCodecProfile.EAC3),
        runner=runner,
        ffmpeg=FFMPEG,
        ffprobe=FFPROBE,
    )

    progress: list[int] = []
    first = service.render(request, on_percent=progress.append)
    assert runner.operations.count("decode") == 0
    second = service.render(request)

    assert first.status is AudioRenderStatus.COMPLETED
    assert first.output_path == output_path
    assert output_path.read_bytes() != b"foreign sidecar"
    assert first.output_probe is not None
    assert first.output_probe.codec_name == "eac3"
    assert first.output_probe.sample_rate == 48_000
    assert first.output_probe.channel_layout == "mono"
    assert first.output_probe.duration_ms >= 300
    assert first.narrator_path is not None
    assert first.narrator_path.is_file()
    assert runner.operations.count("decode") == 2
    assert second.status is AudioRenderStatus.RESUME_HIT
    assert second.output_path == first.output_path
    assert runner.timeouts["probe"] == 30.0
    assert {runner.timeouts[operation] for operation in ("wrap_narrator", "render_output", "decode")} == {14_400.0}
    assert progress
    assert all(0 <= percent < 100 for percent in progress)


@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
def test_real_transcode_reports_progress_before_publishing_output(tmp_path: Path) -> None:
    source: Path = tmp_path / "Narration.wav"
    write_wav(source, frames=96_000)
    destination: Path = tmp_path / "Narration.m4a"
    service: AudioTranscodeService = AudioTranscodeService(
        AudioConfig(codec_profile=AudioCodecProfile.AAC),
        ffmpeg=FFMPEG,
        ffprobe=FFPROBE,
    )
    progress: list[int] = []
    destination_existed: list[bool] = []

    def on_percent(percent: int) -> None:
        progress.append(percent)
        destination_existed.append(destination.exists())

    result: Path = service.transcode(source, destination, cancel=threading.Event(), on_percent=on_percent)

    assert result == destination
    assert destination.stat().st_size > 0
    assert progress
    assert progress[-1] == 99
    assert not any(destination_existed)


@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
def test_small_real_rf64_clip_normalizes_and_renders_rf64_narrator_and_sidecar(tmp_path: Path) -> None:
    assert FFMPEG is not None
    assert FFPROBE is not None
    clip_path: Path = tmp_path / "rf64-clip.wav"
    SubprocessRunner().run(
        (
            str(FFMPEG),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=0.2",
            "-c:a",
            "pcm_s16le",
            "-rf64",
            "always",
            "-y",
            str(clip_path),
        ),
        operation="rf64_fixture",
        timeout_s=15.0,
    )
    assert clip_path.read_bytes()[:4] == b"RF64"
    assert probe_pcm_wav(clip_path) is None
    runner: _RecordingRunner = _RecordingRunner(force_rf64=True)
    service: AudioService = AudioService(
        AudioConfig(codec_profile=AudioCodecProfile.WAV),
        runner=runner,
        ffmpeg=FFMPEG,
        ffprobe=FFPROBE,
    )
    request: AudioRenderRequest = AudioRenderRequest(
        scope_id="rf64-acceptance",
        source_path=tmp_path / "Episode.mkv",
        source_audio_path=None,
        clips=(_timed_clip(clip_path),),
        tmp_root=tmp_path / "audio-temp",
        destination=tmp_path / "Episode.wav",
    )

    result: AudioRenderResult = service.render(request)

    assert result.status is AudioRenderStatus.COMPLETED
    assert result.output_path is not None
    assert result.narrator_path is not None
    assert result.output_probe is not None
    assert runner.operations.count("normalize_clip") == 1
    assert runner.rf64_operations == ["wrap_narrator", "render_output"]
    assert result.narrator_path.read_bytes()[:4] == b"RF64"
    assert result.output_path.read_bytes()[:4] == b"RF64"
    assert result.output_path.stat().st_size < 100_000
    assert result.output_probe.codec_name == "pcm_s16le"
    assert result.output_probe.duration_ms == 300
    assert (
        measure_decoded_duration(
            result.output_path,
            ffmpeg=FFMPEG,
            runner=SubprocessRunner(),
            timeout_s=15.0,
        )
        == 300
    )


@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
def test_a_recovered_render_still_reports_the_times_its_audio_really_has(tmp_path: Path) -> None:
    clip_path: Path = tmp_path / "clip.wav"
    write_wav(clip_path, frames=9_600)
    request = AudioRenderRequest(
        scope_id="placement-resume",
        source_path=tmp_path / "Episode.mkv",
        source_audio_path=None,
        clips=(_timed_clip(clip_path),),
        tmp_root=tmp_path / "tmp" / "placement-resume" / "audio",
        destination=tmp_path / "Episode.eac3",
    )
    runner = _RecordingRunner()
    service = AudioService(
        AudioConfig(codec_profile=AudioCodecProfile.EAC3),
        runner=runner,
        ffmpeg=FFMPEG,
        ffprobe=FFPROBE,
    )

    first: AudioRenderResult = service.render(request)
    request.destination.unlink()
    second: AudioRenderResult = service.render(request)

    assert first.status is AudioRenderStatus.COMPLETED
    assert second.status is AudioRenderStatus.COMPLETED
    assert runner.operations.count("wrap_narrator") == 1
    assert first.placements
    assert second.placements == first.placements


@pytest.mark.skipif(
    FFMPEG is None or FFPROBE is None,
    reason="bundled FFmpeg is unavailable",
)
def test_stream_preparation_is_reused_without_second_normalization(
    tmp_path: Path,
) -> None:
    clip_path = tmp_path / "clip.wav"
    write_wav(clip_path, frames=9_600)
    clip = _timed_clip(clip_path)
    request = AudioRenderRequest(
        scope_id="stream-reuse",
        source_path=tmp_path / "Episode.mkv",
        source_audio_path=None,
        clips=(clip,),
        tmp_root=tmp_path / "tmp" / "stream-reuse" / "audio",
        destination=tmp_path / "Episode.eac3",
        post_process_tempo=1.25,
    )
    runner = _RecordingRunner()
    service = AudioService(
        AudioConfig(codec_profile=AudioCodecProfile.EAC3),
        runner=runner,
        ffmpeg=FFMPEG,
        ffprobe=FFPROBE,
    )

    service.prepare_clip(
        clip,
        tmp_root=request.tmp_root,
        tempo=request.post_process_tempo,
        cancel=None,
    )
    result = service.render(request)

    assert result.status is AudioRenderStatus.COMPLETED
    assert runner.operations.count("normalize_clip") == 1


@pytest.mark.integration
@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
@pytest.mark.parametrize("percent", [1, 10, 15, 20])
@pytest.mark.parametrize("tempo", [1.0, 1.35])
def test_a_sped_up_clip_lasts_as_planned_and_only_that_clip_is_shorter_in_the_mix(
    tmp_path: Path, percent: int, tempo: float
) -> None:
    source: Path = tmp_path / "clip.wav"
    write_tone_wav(source, frames=48_000 * 3)
    plain: TimedClip = _timed_clip(source)
    faster: TimedClip = replace(
        plain, request_id="sign-1", start_ms=5_000, end_ms=8_000, source_order=1, speed_up_percent=percent
    )
    request = AudioRenderRequest(
        scope_id="sped-up",
        source_path=tmp_path / "Episode.mkv",
        source_audio_path=None,
        clips=(plain, faster),
        tmp_root=tmp_path / "tmp" / "sped-up" / "audio",
        destination=tmp_path / "Episode.eac3",
        post_process_tempo=tempo,
    )
    runner = _RecordingRunner()
    service = AudioService(
        AudioConfig(codec_profile=AudioCodecProfile.EAC3), runner=runner, ffmpeg=FFMPEG, ffprobe=FFPROBE
    )

    spoken = service.prepare_clip(plain, tmp_root=request.tmp_root, tempo=tempo, cancel=None)
    sped_up = service.prepare_clip(faster, tmp_root=request.tmp_root, tempo=tempo, cancel=None)
    result = service.render(request)

    assert abs(sped_up.duration_ms - spoken.duration_ms * 100 / (100 + percent)) <= 20
    assert [placement.clip_duration_ms for placement in result.placements] == [spoken.duration_ms, sped_up.duration_ms]
    assert [placement.actual_start_ms for placement in result.placements] == [100, 5_000]
    assert runner.operations.count("normalize_clip") == 2


@pytest.mark.skipif(
    FFMPEG is None or FFPROBE is None,
    reason="bundled FFmpeg is unavailable",
)
def test_failed_output_validation_preserves_existing_sidecar_bit_for_bit(
    tmp_path: Path,
) -> None:
    clip_path = tmp_path / "clip.wav"
    write_wav(clip_path, frames=9_600)
    output_path = tmp_path / "Episode.eac3"
    original_bytes = b"user-owned sidecar"
    output_path.write_bytes(original_bytes)
    request = AudioRenderRequest(
        scope_id="failed-replacement",
        source_path=tmp_path / "Episode.mkv",
        source_audio_path=None,
        clips=(_timed_clip(clip_path),),
        tmp_root=tmp_path / "tmp" / "failed-replacement" / "audio",
        destination=output_path,
    )
    service = AudioService(
        AudioConfig(codec_profile=AudioCodecProfile.EAC3),
        runner=_RecordingRunner(fail_operation="probe", fail_occurrence=2),
        ffmpeg=FFMPEG,
        ffprobe=FFPROBE,
    )

    with pytest.raises(AudioProcessError, match="forced audio failure"):
        service.render(request)

    assert output_path.read_bytes() == original_bytes


def test_audio_service_skips_empty_speech_without_sidecar(tmp_path: Path) -> None:
    service = AudioService(
        AudioConfig(),
        ffmpeg=Path("ffmpeg"),
        ffprobe=Path("ffprobe"),
    )
    request = AudioRenderRequest(
        scope_id="episode-scope",
        source_path=tmp_path / "Episode.mkv",
        source_audio_path=None,
        clips=(),
        tmp_root=tmp_path / "audio",
        destination=tmp_path / "Episode.eac3",
    )

    result = service.render(request)

    assert result.status is AudioRenderStatus.SKIPPED_NO_SPOKEN
    assert result.output_path is None
    assert not (tmp_path / "Episode.eac3").exists()


def test_replace_output_retries_transient_permission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "out.tmp.eac3"
    destination = tmp_path / "out.eac3"
    source.write_bytes(b"payload")
    attempts: list[int] = []
    original_replace = Path.replace

    def flaky_replace(self: Path, target: str | Path) -> Path:
        attempts.append(1)
        if len(attempts) < 3:
            raise PermissionError(13, "Access is denied")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", flaky_replace)
    monkeypatch.setattr("anishift.services.audio.service.time.sleep", lambda _delay: None)

    _replace_output(source, destination)

    assert destination.read_bytes() == b"payload"
    assert len(attempts) == 3


def test_replace_output_raises_when_lock_persists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[int] = []

    def locked_replace(self: Path, target: str | Path) -> Path:
        attempts.append(1)
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(Path, "replace", locked_replace)
    monkeypatch.setattr("anishift.services.audio.service.time.sleep", lambda _delay: None)

    with pytest.raises(PermissionError):
        _replace_output(tmp_path / "out.tmp.eac3", tmp_path / "out.eac3")

    assert len(attempts) == 4


@pytest.mark.skipif(
    FFMPEG is None or FFPROBE is None,
    reason="bundled FFmpeg is unavailable",
)
@pytest.mark.parametrize(
    ("profile", "source_layout", "expected_layout", "expected_channels"),
    [
        (AudioCodecProfile.MP3, "5.1(side)", "stereo", 2),
        (AudioCodecProfile.EAC3, "7.1", "5.1(side)", 6),
        (AudioCodecProfile.AAC, "7.1", "7.1", 8),
        (AudioCodecProfile.OPUS, "7.1", "7.1", 8),
        (AudioCodecProfile.FLAC, "7.1", "7.1", 8),
        (AudioCodecProfile.WAV, "7.1", "7.1", 8),
    ],
)
def test_audio_service_real_codec_and_channel_matrix(
    tmp_path: Path,
    profile: AudioCodecProfile,
    source_layout: str,
    expected_layout: str,
    expected_channels: int,
) -> None:
    assert FFMPEG is not None
    assert FFPROBE is not None
    clip_path = tmp_path / "clip.wav"
    write_tone_wav(clip_path, frames=24_000)
    original_path = tmp_path / "original.wav"
    runner = SubprocessRunner()
    command = (
        str(FFMPEG),
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"aevalsrc=exprs=0.25*sin(2*PI*440*t):channel_layout={source_layout}:sample_rate=48000",
        "-t",
        "0.6",
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        "-y",
        str(original_path),
    )
    runner.run(command, operation="fixture", timeout_s=10)
    request = AudioRenderRequest(
        scope_id=f"scope-{profile.value}",
        source_path=tmp_path / "Episode.mkv",
        source_audio_path=original_path,
        clips=(_timed_clip(clip_path),),
        tmp_root=tmp_path / "tmp" / profile.value / "audio",
        destination=tmp_path / f"Episode{product_suffix(ArtifactKind.NARRATION_AUDIO, audio_profile=profile.value)}",
    )
    service = AudioService(
        AudioConfig(codec_profile=profile),
        ffmpeg=FFMPEG,
        ffprobe=FFPROBE,
    )

    result = service.render(request)

    assert result.output_probe is not None
    assert result.output_probe.channel_layout == expected_layout
    assert result.output_probe.channels == expected_channels


@pytest.mark.skipif(
    FFMPEG is None or FFPROBE is None,
    reason="bundled FFmpeg is unavailable",
)
def test_audio_service_uses_decoded_duration_for_vbr_adts_aac(
    tmp_path: Path,
) -> None:
    assert FFMPEG is not None
    assert FFPROBE is not None
    original_path = tmp_path / "variable.aac"
    runner = SubprocessRunner()
    fixture_command = (
        str(FFMPEG),
        "-v",
        "error",
        "-nostdin",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo:d=10",
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=r=48000:d=10:a=0.5",
        "-filter_complex",
        "[1:a]pan=stereo|c0=c0|c1=c0[noise];[0:a][noise]concat=n=2:v=0:a=1[out]",
        "-map",
        "[out]",
        "-c:a",
        "aac",
        "-q:a",
        "5",
        "-f",
        "adts",
        "-y",
        str(original_path),
    )
    runner.run(fixture_command, operation="fixture", timeout_s=10)
    metadata_probe = probe_audio(
        original_path,
        ffprobe=FFPROBE,
        runner=runner,
        timeout_s=10,
    )
    decoded_duration_ms = measure_decoded_duration(
        original_path,
        ffmpeg=FFMPEG,
        runner=runner,
        timeout_s=10,
    )
    clip_path = tmp_path / "clip.wav"
    write_tone_wav(clip_path, frames=24_000)
    request = AudioRenderRequest(
        scope_id="scope-vbr-aac",
        destination=tmp_path / f"Episode{product_suffix(ArtifactKind.NARRATION_AUDIO, audio_profile='aac')}",
        source_path=tmp_path / "Episode.mkv",
        source_audio_path=original_path,
        clips=(_timed_clip(clip_path),),
        tmp_root=tmp_path / "tmp" / "vbr-aac" / "audio",
    )
    service = AudioService(
        AudioConfig(codec_profile=AudioCodecProfile.EAC3),
        ffmpeg=FFMPEG,
        ffprobe=FFPROBE,
    )

    result = service.render(request)

    assert abs(metadata_probe.duration_ms - decoded_duration_ms) > 1_000
    assert result.output_probe is not None
    assert abs(result.output_probe.duration_ms - decoded_duration_ms) <= 33


def _timed_clip(path: Path) -> TimedClip:
    return TimedClip(
        request_id="spoken-1",
        start_ms=100,
        end_ms=500,
        source_order=0,
        clip_path=path,
        clip_format=AudioFormat.WAV,
        sample_rate=48_000,
        channels=1,
        duration_ms=200,
    )
