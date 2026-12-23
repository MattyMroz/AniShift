from __future__ import annotations

import json
import threading
import wave
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import requires_binaries

from anishift.application.artifacts import Artifact, ArtifactKind, ArtifactLifetime, ArtifactState
from anishift.application.audio_handler import AudioProgressObserver, AudioTaskHandler
from anishift.application.cancellation import EventCancellationToken, NeverCancelledToken
from anishift.application.events import WorkerNotification
from anishift.application.planning import PlanTask, TaskKind
from anishift.application.results import ArtifactSnapshot, TaskResult
from anishift.errors import ErrorCode, ExecutionError
from anishift.platform.binaries import Binary, resolve_binary
from anishift.services.audio import (
    AudioConfig,
    AudioRenderRequest,
    AudioRenderResult,
    AudioRenderStatus,
    AudioTranscodeService,
)

FFMPEG = resolve_binary(Binary.FFMPEG)
FFPROBE = resolve_binary(Binary.FFPROBE)


class _Progress:
    def __init__(self) -> None:
        self.notifications: list[WorkerNotification] = []

    def emit(self, notification: WorkerNotification) -> None:
        self.notifications.append(notification)


class _Mixer:
    def __init__(self) -> None:
        self.requests: list[AudioRenderRequest] = []

    def render(
        self,
        request: AudioRenderRequest,
        *,
        callbacks: AudioProgressObserver | None = None,
        on_percent: Callable[[int], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> AudioRenderResult:
        self.requests.append(request)
        assert cancel is not None
        assert cancel.is_set() is False
        if callbacks is not None:
            callbacks.on_audio_phase(request.scope_id, "mixing")
        if on_percent is not None:
            on_percent(40)
            on_percent(100)
        output = request.source_path.with_suffix(".eac3")
        output.write_bytes(b"mixed")
        return AudioRenderResult(request.scope_id, AudioRenderStatus.COMPLETED, None, output, None, (), (), "n", "m")


class _Transcoder:
    def __init__(self, *, invalid_output: bool = False) -> None:
        self.invalid_output: bool = invalid_output

    def transcode(
        self,
        source: Path,
        destination: Path,
        *,
        cancel: threading.Event,
        on_percent: Callable[[int], None] | None = None,
    ) -> Path:
        assert cancel.is_set() is False
        destination.write_bytes(source.read_bytes())
        if on_percent is not None:
            on_percent(50)
            on_percent(100)
        return source if self.invalid_output else destination


def _ready(artifact_id: str, kind: ArtifactKind, path: Path) -> Artifact:
    return Artifact(artifact_id, "group-1", kind, path, ArtifactState.READY, ArtifactLifetime.SOURCE, path)


def _output(artifact_id: str) -> Artifact:
    return Artifact(
        artifact_id,
        "group-1",
        ArtifactKind.NARRATION_AUDIO,
        None,
        ArtifactState.MISSING,
        ArtifactLifetime.INTERMEDIATE,
        audio_codec="eac3",
    )


@pytest.mark.unit
@pytest.mark.parametrize("offset", [None, 5_005_000, -1_234_500, True, "5005"])
def test_audio_handler_mixes_manifest_and_source_audio(tmp_path: Path, offset: int | str | None) -> None:
    source_path = tmp_path / "source.ac3"
    source_path.write_bytes(b"source")
    clip_path = tmp_path / "clip.mp3"
    clip_path.write_bytes(b"clip")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "scope_id": "group-1",
                "timeline": "source_times",
                "tempo": 1.35,
                "clips": [
                    {
                        "request_id": "r1",
                        "start_ms": 100,
                        "end_ms": 900,
                        "source_order": 0,
                        "path": str(clip_path),
                        "format": "mp3",
                        "sample_rate": 24000,
                        "channels": 1,
                        "duration_ms": 500,
                        "speed_up_percent": 14,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    source = _ready("source", ArtifactKind.SOURCE_AUDIO, source_path)
    manifest = _ready("manifest", ArtifactKind.TTS_MANIFEST, manifest_path)
    output = _output("narration")
    task = PlanTask(
        "mix",
        "group-1",
        TaskKind.MIX_NARRATION,
        ("source", "manifest"),
        ("narration",),
        (),
        (("mix_source", "video"), ("output_profile", "eac3"))
        + (() if offset is None else (("source_offset_us", offset),)),
    )

    progress: _Progress = _Progress()
    mixer: _Mixer = _Mixer()
    handler: AudioTaskHandler = AudioTaskHandler(mixer, _Transcoder(), run_root=tmp_path / "run")
    snapshot: ArtifactSnapshot = ArtifactSnapshot({"source": source, "manifest": manifest}, {"narration": output})
    if offset is not None and (type(offset) is not int or offset < 0):
        with pytest.raises(ExecutionError, match="non-negative integer"):
            handler.execute(task, snapshot, NeverCancelledToken(), progress)
        assert mixer.requests == []
        return
    result: TaskResult = handler.execute(
        task,
        snapshot,
        NeverCancelledToken(),
        progress,
    )

    assert result.outputs[0].path.read_bytes() == b"mixed"
    assert result.outputs[0].metadata["validated"] is True
    assert mixer.requests[0].source_offset_us == (offset or 0)
    assert mixer.requests[0].post_process_tempo == 1.35
    assert mixer.requests[0].clips[0].speed_up_percent == 14
    assert [event.progress_percent for event in progress.notifications] == [0, 40, 99, 100]


@pytest.mark.parametrize("invalid_output", [False, True])
def test_audio_handler_transcodes_ready_narration(tmp_path: Path, invalid_output: bool) -> None:
    source_path = tmp_path / "narration.wav"
    source_path.write_bytes(b"audio")
    source = _ready("source", ArtifactKind.NARRATION_AUDIO, source_path)
    output = _output("transcoded")
    task = PlanTask(
        "transcode",
        "group-1",
        TaskKind.TRANSCODE_AUDIO,
        ("source",),
        ("transcoded",),
        (),
        (("output_profile", "eac3"),),
    )

    progress: _Progress = _Progress()
    handler: AudioTaskHandler = AudioTaskHandler(
        _Mixer(),
        _Transcoder(invalid_output=invalid_output),
        run_root=tmp_path / "run",
    )
    snapshot: ArtifactSnapshot = ArtifactSnapshot({"source": source}, {"transcoded": output})
    if invalid_output:
        with pytest.raises(ExecutionError, match="invalid output"):
            handler.execute(task, snapshot, NeverCancelledToken(), progress)
        assert [event.progress_percent for event in progress.notifications] == [0, 50, 99]
        return
    result: TaskResult = handler.execute(
        task,
        snapshot,
        NeverCancelledToken(),
        progress,
    )

    assert result.outputs[0].path.suffix == ".eac3"
    assert result.outputs[0].path.read_bytes() == b"audio"
    assert [event.progress_percent for event in progress.notifications] == [0, 50, 99, 100]


def test_audio_handler_rejects_cancelled_task_before_service_call(tmp_path: Path) -> None:
    token = EventCancellationToken()
    token.cancel()
    task = PlanTask(
        "audio",
        "group-1",
        TaskKind.TRANSCODE_AUDIO,
        ("source",),
        ("output",),
        (),
        (("output_profile", "eac3"),),
    )

    with pytest.raises(ExecutionError) as raised:
        AudioTaskHandler(_Mixer(), _Transcoder(), run_root=tmp_path / "run").execute(
            task,
            ArtifactSnapshot({}, {}),
            token,
            _Progress(),
        )

    assert raised.value.context.code is ErrorCode.CANCELLED


@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
def test_real_audio_handler_reports_measured_progress_before_success(tmp_path: Path) -> None:
    source_path: Path = tmp_path / "narration.wav"
    with wave.open(str(source_path), "wb") as source_wav:
        source_wav.setnchannels(1)
        source_wav.setsampwidth(2)
        source_wav.setframerate(48_000)
        source_wav.writeframes(b"\x00" * 96_000)
    source: Artifact = _ready("source", ArtifactKind.NARRATION_AUDIO, source_path)
    output: Artifact = _output("transcoded")
    task: PlanTask = PlanTask(
        "transcode",
        "group-1",
        TaskKind.TRANSCODE_AUDIO,
        ("source",),
        ("transcoded",),
        (),
        (("output_profile", "eac3"),),
    )

    progress: _Progress = _Progress()
    transcoder: AudioTranscodeService = AudioTranscodeService(AudioConfig(), ffmpeg=FFMPEG, ffprobe=FFPROBE)

    result: TaskResult = AudioTaskHandler(_Mixer(), transcoder, run_root=tmp_path / "run").execute(
        task,
        ArtifactSnapshot({"source": source}, {"transcoded": output}),
        NeverCancelledToken(),
        progress,
    )

    assert result.outputs[0].metadata["validated"] is True
    assert result.outputs[0].path.stat().st_size > 0
    assert progress.notifications[0].progress_percent == 0
    assert any(event.progress_percent == 99 for event in progress.notifications[:-1])
    assert all(event.progress_percent != 100 for event in progress.notifications[:-1])
    assert progress.notifications[-1].progress_percent == 100


class _RecordingMixer(_Mixer):
    def __init__(self) -> None:
        self.requests: list[AudioRenderRequest] = []

    def render(
        self,
        request: AudioRenderRequest,
        *,
        callbacks: AudioProgressObserver | None = None,
        on_percent: Callable[[int], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> AudioRenderResult:
        self.requests.append(request)
        return super().render(request, callbacks=callbacks, on_percent=on_percent, cancel=cancel)


def _manifest_file(tmp_path: Path, timeline: str = "source_times") -> Path:
    clip_path: Path = tmp_path / "clip.mp3"
    clip_path.write_bytes(b"clip")
    manifest_path: Path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "scope_id": "group-1",
                "timeline": timeline,
                "tempo": 1.0,
                "clips": [
                    {
                        "request_id": "r1",
                        "start_ms": 0,
                        "end_ms": 1,
                        "source_order": 0,
                        "path": str(clip_path),
                        "format": "mp3",
                        "sample_rate": 24000,
                        "channels": 1,
                        "duration_ms": 500,
                        "speed_up_percent": 14,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return manifest_path


def _mix_task(mix_source: str, requires: tuple[str, ...]) -> PlanTask:
    return PlanTask(
        "mix",
        "group-1",
        TaskKind.MIX_NARRATION,
        requires,
        ("narration",),
        (),
        (("mix_source", mix_source), ("output_profile", "eac3")),
    )


def test_a_standalone_recording_is_mixed_from_the_manifest_with_no_audio_to_mix_under_it(tmp_path: Path) -> None:
    manifest: Artifact = _ready("manifest", ArtifactKind.TTS_MANIFEST, _manifest_file(tmp_path))
    mixer = _RecordingMixer()

    result: TaskResult = AudioTaskHandler(mixer, _Transcoder(), run_root=tmp_path / "run").execute(
        _mix_task("standalone", ("manifest",)),
        ArtifactSnapshot({"manifest": manifest}, {"narration": _output("narration")}),
        NeverCancelledToken(),
        _Progress(),
    )

    assert result.outputs[0].path.read_bytes() == b"mixed"
    assert mixer.requests[0].source_audio_path is None


def test_a_recording_for_a_film_still_refuses_to_run_without_the_film_audio(tmp_path: Path) -> None:
    manifest: Artifact = _ready("manifest", ArtifactKind.TTS_MANIFEST, _manifest_file(tmp_path))
    mixer = _RecordingMixer()

    with pytest.raises(ExecutionError):
        AudioTaskHandler(mixer, _Transcoder(), run_root=tmp_path / "run").execute(
            _mix_task("video", ("manifest",)),
            ArtifactSnapshot({"manifest": manifest}, {"narration": _output("narration")}),
            NeverCancelledToken(),
            _Progress(),
        )

    assert mixer.requests == []


def test_a_standalone_recording_refuses_an_extra_audio_input_it_was_not_planned_with(tmp_path: Path) -> None:
    source_path: Path = tmp_path / "source.ac3"
    source_path.write_bytes(b"source")
    manifest: Artifact = _ready("manifest", ArtifactKind.TTS_MANIFEST, _manifest_file(tmp_path))
    source: Artifact = _ready("source", ArtifactKind.SOURCE_AUDIO, source_path)
    mixer = _RecordingMixer()

    with pytest.raises(ExecutionError):
        AudioTaskHandler(mixer, _Transcoder(), run_root=tmp_path / "run").execute(
            _mix_task("standalone", ("source", "manifest")),
            ArtifactSnapshot({"source": source, "manifest": manifest}, {"narration": _output("narration")}),
            NeverCancelledToken(),
            _Progress(),
        )

    assert mixer.requests == []


@pytest.mark.parametrize(("timeline", "pauses"), [("continuous", True), ("source_times", False)])
def test_the_mixer_pauses_between_paragraphs_only_for_the_reading_the_manifest_records(
    tmp_path: Path,
    timeline: str,
    pauses: bool,
) -> None:
    manifest: Artifact = _ready("manifest", ArtifactKind.TTS_MANIFEST, _manifest_file(tmp_path, timeline))
    mixer = _RecordingMixer()

    AudioTaskHandler(mixer, _Transcoder(), run_root=tmp_path / "run").execute(
        _mix_task("standalone", ("manifest",)),
        ArtifactSnapshot({"manifest": manifest}, {"narration": _output("narration")}),
        NeverCancelledToken(),
        _Progress(),
    )

    assert mixer.requests[0].paragraph_pauses is pauses


class _PhasedMixer(_Mixer):
    def render(
        self,
        request: AudioRenderRequest,
        *,
        callbacks: AudioProgressObserver | None = None,
        on_percent: Callable[[int], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> AudioRenderResult:
        assert callbacks is not None
        assert on_percent is not None
        callbacks.on_audio_phase(request.scope_id, "normalizing")
        callbacks.on_audio_phase(request.scope_id, "wrapping")
        on_percent(60)
        on_percent(99)
        callbacks.on_audio_phase(request.scope_id, "mixing")
        on_percent(30)
        on_percent(99)
        callbacks.on_audio_phase(request.scope_id, "done")
        output = request.source_path.with_suffix(".eac3")
        output.write_bytes(b"mixed")
        return AudioRenderResult(request.scope_id, AudioRenderStatus.COMPLETED, None, output, None, (), (), "n", "m")


def test_each_audio_phase_starts_from_its_own_zero_instead_of_the_previous_phase_percent(tmp_path: Path) -> None:
    manifest: Artifact = _ready("manifest", ArtifactKind.TTS_MANIFEST, _manifest_file(tmp_path))
    progress: _Progress = _Progress()

    AudioTaskHandler(_PhasedMixer(), _Transcoder(), run_root=tmp_path / "run").execute(
        _mix_task("standalone", ("manifest",)),
        ArtifactSnapshot({"manifest": manifest}, {"narration": _output("narration")}),
        NeverCancelledToken(),
        progress,
    )

    assert [(event.message, event.progress_percent) for event in progress.notifications] == [
        ("normalizing", 0),
        ("wrapping", 0),
        ("wrapping", 60),
        ("wrapping", 99),
        ("mixing", 0),
        ("mixing", 30),
        ("mixing", 99),
        ("done", 99),
        (None, 100),
    ]
