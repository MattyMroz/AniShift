from __future__ import annotations

import json
import math
import re
import threading
import wave
from array import array
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from conftest import HANG_GUARD_S, requires_binaries
from loguru import logger as loguru_logger

from anishift.application.artifacts import Artifact, ArtifactKind, ArtifactLifetime, ArtifactState
from anishift.application.audio_handler import AudioTaskHandler
from anishift.application.cancellation import EventCancellationToken, NeverCancelledToken
from anishift.application.events import WorkerNotification
from anishift.application.intents import NarrationTimeline
from anishift.application.planning import PlanTask, ProcessingOrderPolicy, RunSettingsSnapshot, TaskKind
from anishift.application.results import ArtifactSnapshot, TaskResult
from anishift.application.runtime import RunServices
from anishift.application.scheduler_runtime import public_error
from anishift.application.sign_narration import write_sign_candidates
from anishift.application.tts_clips import FfmpegClipService
from anishift.application.tts_handler import (
    NarrationManifest,
    NarrationTiming,
    TtsProgressObserver,
    TtsTaskHandler,
    _narration_batch,
    build_narration_manifest,
    load_narration_manifest,
)
from anishift.config.settings import Settings
from anishift.errors import ErrorCode, ErrorContext, ExecutionError
from anishift.paths import quality_dir
from anishift.platform.binaries import Binary
from anishift.services.audio import AudioConfig, AudioService
from anishift.services.audio.commands import CommandResult
from anishift.services.audio.errors import AudioProcessError
from anishift.services.audio.transcode import AudioTranscodeService
from anishift.services.audio.types import (
    AudioCodecProfile,
    AudioRenderRequest,
    AudioRenderResult,
    NormalizedClip,
    PlacementReason,
    TimedClip,
)
from anishift.services.subtitles import SignCandidate, SpokenLine
from anishift.services.tts import (
    AudioFormat,
    ClipExpectation,
    SpeechBatch,
    SpeechBatchProgress,
    SpeechBatchResult,
    SpeechBatchStats,
    SpeechBatchStatus,
    SpeechClip,
    SpeechRequest,
    SynthesisStatus,
    SynthesizedRequest,
)
from anishift.services.tts.engines.elevenreader.api_backend import SIGN_IN_HINT, auth_error, refused_error

if TYPE_CHECKING:
    from loguru import Message

_SPOKEN_PARAMETERS: tuple[tuple[str, str | int | bool], ...] = (
    ("narration_timeline", "source_times"),
    ("script_kind", "spoken_pl"),
)

_OPEN_PAIR: tuple[tuple[int, int, str], ...] = ((1_000, 2_000, "Kiedy wrócisz"), (2_000, 3_500, "do domu?"))
_TANTEI_LINES: Path = quality_dir() / "elevenreader" / "tantei" / "lines.json"
_REJECTED: ErrorContext = ErrorContext(code=ErrorCode.TTS_INPUT_INVALID, message="rejected")


class _Progress:
    def __init__(self) -> None:
        self.notifications: list[WorkerNotification] = []

    def emit(self, notification: WorkerNotification) -> None:
        self.notifications.append(notification)


class _Tts:
    def __init__(self, root: Path) -> None:
        self.root: Path = root
        self.batches: list[SpeechBatch] = []
        self.close_calls: int = 0

    def synthesize(self, batch: SpeechBatch, *, callbacks: TtsProgressObserver) -> SpeechBatchResult:
        del callbacks
        self.batches.append(batch)
        executions: list[SynthesizedRequest] = []
        for request in batch.requests:
            path = self.root / f"{request.request_id}.mp3"
            path.write_bytes(b"audio")
            clip = SpeechClip(
                request.request_id,
                path,
                AudioFormat.MP3,
                24_000,
                1,
                500,
                "edge",
                "edge-default",
                "voice",
                1,
                10.0,
                False,
            )
            executions.append(SynthesizedRequest(request, SynthesisStatus.SYNTHESIZED, clip, "", 0))
        stats = SpeechBatchStats(
            len(executions), len(executions), 0, 0, 0, len(executions), 0, 10.0, "edge", "edge-default", "voice"
        )
        return SpeechBatchResult(batch.scope_id, SpeechBatchStatus.COMPLETED, tuple(executions), stats, None)

    def cancel(self) -> None:
        raise AssertionError

    def close(self) -> None:
        self.close_calls += 1


class _ProgressTts(_Tts):
    def synthesize(self, batch: SpeechBatch, *, callbacks: TtsProgressObserver) -> SpeechBatchResult:
        callbacks.on_batch_state(SpeechBatchProgress(batch.scope_id, 0, 4, 0, 4, SpeechBatchStatus.PARTIAL, 1))
        callbacks.on_batch_state(SpeechBatchProgress(batch.scope_id, 1, 4, 1, 4, SpeechBatchStatus.PARTIAL, 3))
        callbacks.on_batch_state(SpeechBatchProgress(batch.scope_id, 1, 4, 1, 4, SpeechBatchStatus.PARTIAL, 2))
        callbacks.on_batch_state(SpeechBatchProgress(batch.scope_id, 4, 4, 4, 4, SpeechBatchStatus.COMPLETED, 4))
        return super().synthesize(batch, callbacks=callbacks)


def test_tts_handler_writes_timed_clip_manifest(tmp_path: Path) -> None:
    source_path = tmp_path / "episode.spoken.pl.srt"
    source_path.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nCześć\n\n2\n00:00:03,000 --> 00:00:04,000\n...\n",
        encoding="utf-8",
    )
    source = Artifact(
        "spoken",
        "group-1",
        ArtifactKind.SPOKEN_PL,
        source_path,
        ArtifactState.READY,
        ArtifactLifetime.SOURCE,
        source_path,
    )
    output = Artifact(
        "manifest", "group-1", ArtifactKind.TTS_MANIFEST, None, ArtifactState.MISSING, ArtifactLifetime.INTERMEDIATE
    )
    task = PlanTask(
        "tts",
        "group-1",
        TaskKind.SYNTHESIZE_SPEECH,
        ("spoken",),
        ("manifest",),
        (),
        _SPOKEN_PARAMETERS,
    )

    service = _Tts(tmp_path)
    result: TaskResult = TtsTaskHandler(
        service,
        run_root=tmp_path / "run",
        group_ranks={"group-1": 0},
    ).execute(
        task,
        ArtifactSnapshot({"spoken": source}, {"manifest": output}),
        NeverCancelledToken(),
        _Progress(),
    )

    manifest = load_narration_manifest(result.outputs[0].path)
    assert manifest.scope_id == "group-1"
    assert manifest.clips[0].start_ms == 1000
    assert manifest.clips[0].end_ms == 2000
    assert manifest.clips[0].path.read_bytes() == b"audio"
    assert service.batches[0].batch_rank == 0
    assert len(service.batches[0].requests) == 1


def test_a_subtitle_without_duration_still_gets_a_placement_window(tmp_path: Path) -> None:
    source_path = tmp_path / "episode.spoken.pl.srt"
    source_path.write_text(
        "1\n00:11:18,240 --> 00:11:18,240\nSzybko!\n",
        encoding="utf-8",
    )
    source = Artifact(
        "spoken",
        "group-1",
        ArtifactKind.SPOKEN_PL,
        source_path,
        ArtifactState.READY,
        ArtifactLifetime.SOURCE,
        source_path,
    )
    output = Artifact(
        "manifest", "group-1", ArtifactKind.TTS_MANIFEST, None, ArtifactState.MISSING, ArtifactLifetime.INTERMEDIATE
    )
    task = PlanTask(
        "tts",
        "group-1",
        TaskKind.SYNTHESIZE_SPEECH,
        ("spoken",),
        ("manifest",),
        (),
        _SPOKEN_PARAMETERS,
    )

    result: TaskResult = TtsTaskHandler(
        _Tts(tmp_path),
        run_root=tmp_path / "run",
        group_ranks={"group-1": 0},
    ).execute(
        task,
        ArtifactSnapshot({"spoken": source}, {"manifest": output}),
        NeverCancelledToken(),
        _Progress(),
    )

    manifest = load_narration_manifest(result.outputs[0].path)
    assert manifest.clips[0].start_ms == 678240
    assert manifest.clips[0].end_ms == 678241


class _Preparer:
    def __init__(self) -> None:
        self.roots: set[Path] = set()
        self.tempos: set[float] = set()

    def prepare_clip(
        self, clip: TimedClip, *, tmp_root: Path, tempo: float, cancel: threading.Event | None
    ) -> NormalizedClip:
        del cancel
        self.roots.add(tmp_root)
        self.tempos.add(tempo)
        return NormalizedClip(clip, tmp_root / f"{clip.request_id}.pcm", 1000, 2, 1, 500)


def _signed_synthesis(tmp_path: Path) -> tuple[PlanTask, ArtifactSnapshot]:
    script_path = tmp_path / "episode.spoken.pl.srt"
    script_path.write_text("1\n00:00:05,000 --> 00:00:05,500\nCześć\n", encoding="utf-8")
    signs_path: Path = write_sign_candidates(
        (
            SignCandidate(3, 1000, 4000, "Brama szkoły", "brama szkoły", 0.9, 0.0),
            SignCandidate(7, 5000, 5400, "Napis", "napis", 0.3, 0.8),
        ),
        tmp_path / "signs.json",
    )
    spoken = Artifact(
        "spoken", "group-1", ArtifactKind.SPOKEN_PL, script_path, ArtifactState.READY, ArtifactLifetime.INTERMEDIATE
    )
    signs = Artifact(
        "signs", "group-1", ArtifactKind.SIGN_CANDIDATES, signs_path, ArtifactState.READY, ArtifactLifetime.INTERMEDIATE
    )
    output = Artifact(
        "manifest", "group-1", ArtifactKind.TTS_MANIFEST, None, ArtifactState.MISSING, ArtifactLifetime.INTERMEDIATE
    )
    task = PlanTask(
        "tts",
        "group-1",
        TaskKind.SYNTHESIZE_SPEECH,
        ("spoken", "signs"),
        ("manifest",),
        (),
        _SPOKEN_PARAMETERS,
    )
    return task, ArtifactSnapshot({"spoken": spoken, "signs": signs}, {"manifest": output})


def test_signs_are_read_in_free_pauses_and_rejected_signs_stay_out_of_the_manifest(tmp_path: Path) -> None:
    task, snapshot = _signed_synthesis(tmp_path)
    service = _Tts(tmp_path)
    preparer = _Preparer()
    handler = TtsTaskHandler(
        service,
        run_root=tmp_path / "run",
        group_ranks={"group-1": 0},
        audio=preparer,
        tempo=1.25,
        sign_narration="smart",
    )

    first: TaskResult = handler.execute(task, snapshot, NeverCancelledToken(), _Progress())
    second: TaskResult = handler.execute(task, snapshot, NeverCancelledToken(), _Progress())

    manifest = load_narration_manifest(first.outputs[0].path)
    assert [(clip.request_id, clip.start_ms, clip.end_ms) for clip in manifest.clips] == [
        ("group-1-0", 5000, 5500),
        ("group-1-sign-3", 1000, 1500),
    ]
    assert [request.request_id for request in service.batches[0].requests] == ["group-1-0"]
    assert [request.request_id for request in service.batches[1].requests] == ["group-1-sign-3", "group-1-sign-7"]
    assert len(service.batches) == 4
    assert first.outputs[0].metadata == {
        "sign_decisions": "3:read,7:weight",
        "sign_chars_synthesized": len("Brama szkoły") + len("Napis"),
        "signs_read": 1,
        "signs_unrecorded": "",
        "clip_count": 2,
    }
    assert second.outputs[0].metadata == first.outputs[0].metadata
    assert load_narration_manifest(second.outputs[0].path) == manifest
    assert preparer.roots == {tmp_path / "run" / "group-1" / "audio"}
    assert preparer.tempos == {1.25}
    assert manifest.tempo == 1.25


def test_narrator_gets_the_number_of_an_episode_sign_in_words(tmp_path: Path) -> None:
    task, snapshot = _signed_synthesis(tmp_path)
    write_sign_candidates(
        (SignCandidate(3, 1000, 4000, "Odcinek 12: Druga próba", "odcinek 12 druga próba", 0.9, 0.0),),
        tmp_path / "signs.json",
    )
    service = _Tts(tmp_path)
    handler = TtsTaskHandler(
        service, run_root=tmp_path / "run", group_ranks={"group-1": 0}, audio=_Preparer(), sign_narration="smart"
    )

    handler.execute(task, snapshot, NeverCancelledToken(), _Progress())

    assert [request.text for request in service.batches[1].requests] == ["Odcinek dwunasty: Druga próba"]


class _WatchedPreparer(_Preparer):
    def __init__(self, progress: _Progress) -> None:
        super().__init__()
        self.progress: _Progress = progress
        self.percents_seen: list[int | None] = []

    def prepare_clip(
        self, clip: TimedClip, *, tmp_root: Path, tempo: float, cancel: threading.Event | None
    ) -> NormalizedClip:
        self.percents_seen.extend(notification.progress_percent for notification in self.progress.notifications)
        return super().prepare_clip(clip, tmp_root=tmp_root, tempo=tempo, cancel=cancel)


def test_recording_reaches_100_only_after_clips_are_prepared_and_signs_recorded(tmp_path: Path) -> None:
    task, snapshot = _signed_synthesis(tmp_path)
    service = _ProgressTts(tmp_path)
    progress = _Progress()
    preparer = _WatchedPreparer(progress)
    handler = TtsTaskHandler(
        service, run_root=tmp_path / "run", group_ranks={"group-1": 0}, audio=preparer, sign_narration="smart"
    )

    handler.execute(task, snapshot, NeverCancelledToken(), progress)

    percents: list[int | None] = [notification.progress_percent for notification in progress.notifications]
    assert len(service.batches) == 2
    assert preparer.percents_seen
    assert 100 not in preparer.percents_seen
    assert percents == [25, 75, 75, 99, 25, 75, 75, 99, 100]


class _WindowPreparer:
    def prepare_clip(
        self, clip: TimedClip, *, tmp_root: Path, tempo: float, cancel: threading.Event | None
    ) -> NormalizedClip:
        del tempo, cancel
        return NormalizedClip(clip, tmp_root / f"{clip.request_id}.pcm", 1000, 2, 1, clip.end_ms - clip.start_ms)


def _hidden_sign_synthesis(tmp_path: Path) -> tuple[PlanTask, ArtifactSnapshot]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    script_path = tmp_path / "episode.spoken.pl.srt"
    script_path.write_text("1\n00:00:01,000 --> 00:00:09,000\nCześć\n", encoding="utf-8")
    signs_path: Path = write_sign_candidates(
        (
            SignCandidate(3, 2000, 3000, "Brama szkoły", "brama szkoły", 0.9, 0.0),
            SignCandidate(7, 10_000, 10_500, "Napis", "napis", 0.9, 0.0),
        ),
        tmp_path / "signs.json",
    )
    spoken = Artifact(
        "spoken", "group-1", ArtifactKind.SPOKEN_PL, script_path, ArtifactState.READY, ArtifactLifetime.INTERMEDIATE
    )
    signs = Artifact(
        "signs", "group-1", ArtifactKind.SIGN_CANDIDATES, signs_path, ArtifactState.READY, ArtifactLifetime.INTERMEDIATE
    )
    output = Artifact(
        "manifest", "group-1", ArtifactKind.TTS_MANIFEST, None, ArtifactState.MISSING, ArtifactLifetime.INTERMEDIATE
    )
    task = PlanTask(
        "tts",
        "group-1",
        TaskKind.SYNTHESIZE_SPEECH,
        ("spoken", "signs"),
        ("manifest",),
        (),
        _SPOKEN_PARAMETERS,
    )
    return task, ArtifactSnapshot({"spoken": spoken, "signs": signs}, {"manifest": output})


def _signed_reading(tmp_path: Path, *, reads_document: bool) -> tuple[_Tts, TaskResult]:
    task, snapshot = _hidden_sign_synthesis(tmp_path)
    service = _Tts(tmp_path)
    handler = TtsTaskHandler(
        service,
        run_root=tmp_path / "run",
        group_ranks={"group-1": 0},
        audio=_WindowPreparer(),
        reads_document=reads_document,
        sign_narration="always",
    )
    return service, handler.execute(task, snapshot, NeverCancelledToken(), _Progress())


def _placements(result: TaskResult) -> list[tuple[str, int, int, int]]:
    return [
        (clip.request_id, clip.start_ms, clip.end_ms, clip.source_order)
        for clip in load_narration_manifest(result.outputs[0].path).clips
    ]


def test_tts_handler_line_by_line_engine_records_only_reachable_signs_in_second_batch(tmp_path: Path) -> None:
    service, result = _signed_reading(tmp_path, reads_document=False)

    assert [[request.request_id for request in batch.requests] for batch in service.batches] == [
        ["group-1-0"],
        ["group-1-sign-7"],
    ]
    assert _placements(result) == [("group-1-0", 1000, 9000, 0), ("group-1-sign-7", 10_000, 10_500, 7)]
    assert result.outputs[0].metadata == {
        "sign_decisions": "3:no_pause,7:read",
        "sign_chars_synthesized": len("Napis"),
        "signs_read": 1,
        "signs_unrecorded": "",
        "clip_count": 2,
    }


def test_tts_handler_document_engine_reads_signs_in_script_batch_with_line_by_line_placements(
    tmp_path: Path,
) -> None:
    _, line_by_line = _signed_reading(tmp_path / "line_by_line", reads_document=False)
    service, document = _signed_reading(tmp_path / "document", reads_document=True)

    assert len(service.batches) == 1
    assert [(request.request_id, request.request_rank) for request in service.batches[0].requests] == [
        ("group-1-0", 0),
        ("group-1-sign-3", 1),
        ("group-1-sign-7", 2),
    ]
    assert _placements(document) == _placements(line_by_line)
    assert document.outputs[0].metadata == {
        "sign_decisions": "3:no_pause,7:read",
        "sign_chars_synthesized": len("Brama szkoły") + len("Napis"),
        "signs_read": 1,
        "signs_unrecorded": "",
        "clip_count": 2,
    }


_PLATES: tuple[tuple[int, int, str], ...] = (
    (221_740, 223_950, "Destra, Dar: Bliźniaczy Szermierz (S)"),
    (223_990, 226_450, "Sinistra, Dar: Bliźniaczy Szermierz (S)"),
    (226_490, 228_830, "Rory, Dar: Zwiadowca Superwysokiego Poziomu (A)"),
    (228_870, 231_460, "Celica, Dar: Uzdrowicielka Wysokiego Poziomu (B)"),
    (231_500, 233_960, "Shannon, Dar: Mag Superwysokiego Poziomu (A)"),
)


class _ToneTts(_Tts):
    def synthesize(self, batch: SpeechBatch, *, callbacks: TtsProgressObserver) -> SpeechBatchResult:
        result: SpeechBatchResult = super().synthesize(batch, callbacks=callbacks)
        return replace(result, requests=tuple(self._recorded(item) for item in result.requests))

    def _recorded(self, item: SynthesizedRequest) -> SynthesizedRequest:
        assert item.speech_clip is not None
        duration_ms: int = round(len(item.request.text) * 1000 * 1.35 / 17.4)
        path: Path = self.root / f"{item.request.request_id}.wav"
        samples: array[int] = array(
            "h", (round(8000 * math.sin(2 * math.pi * 220 * index / 48_000)) for index in range(duration_ms * 48))
        )
        with wave.open(str(path), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(48_000)
            stream.writeframes(samples.tobytes())
        clip: SpeechClip = replace(
            item.speech_clip, path=path, format=AudioFormat.WAV, sample_rate=48_000, duration_ms=duration_ms
        )
        return replace(item, speech_clip=clip)


class _WatchedMixer:
    def __init__(self, service: AudioService) -> None:
        self.service: AudioService = service
        self.results: list[AudioRenderResult] = []

    def render(
        self,
        request: AudioRenderRequest,
        *,
        callbacks: object = None,
        on_percent: Callable[[int], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> AudioRenderResult:
        del callbacks
        self.results.append(self.service.render(request, on_percent=on_percent, cancel=cancel))
        return self.results[-1]


def _plate_synthesis(tmp_path: Path) -> tuple[PlanTask, ArtifactSnapshot]:
    task, snapshot = _signed_synthesis(tmp_path)
    script: Artifact = snapshot.require_ready("spoken")
    signs: Artifact = snapshot.require_ready("signs")
    assert script.path is not None
    assert signs.path is not None
    script.path.write_text(
        "1\n00:03:37,560 --> 00:03:41,440\nKwestia przed tabliczkami.\n\n"
        "2\n00:03:54,170 --> 00:03:56,950\nKwestia po tabliczkach.\n",
        encoding="utf-8",
    )
    write_sign_candidates(
        tuple(
            SignCandidate(47 + 2 * index, start, end, text, text, 0.57, 0.11)
            for index, (start, end, text) in enumerate(_PLATES)
        ),
        signs.path,
    )
    return task, snapshot


@pytest.mark.integration
@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
def test_regenerating_an_episode_mixes_plates_at_the_speed_its_own_recording_chose(tmp_path: Path) -> None:
    task, snapshot = _plate_synthesis(tmp_path)
    service = _ToneTts(tmp_path)
    config = AudioConfig(codec_profile=AudioCodecProfile.EAC3)
    audio = AudioService(config)
    mixer = _WatchedMixer(audio)
    mix = PlanTask(
        "mix",
        "group-1",
        TaskKind.MIX_NARRATION,
        ("manifest",),
        ("narration",),
        (),
        (("mix_source", "standalone"), ("output_profile", "eac3")),
    )
    narration = Artifact(
        "narration",
        "group-1",
        ArtifactKind.NARRATION_AUDIO,
        None,
        ArtifactState.MISSING,
        ArtifactLifetime.INTERMEDIATE,
        audio_codec="eac3",
    )
    speeds: list[list[int]] = []
    recorded: list[int] = []
    for limit in (15, 0, 15):
        synthesized: TaskResult = TtsTaskHandler(
            service,
            run_root=tmp_path / "run",
            group_ranks={"group-1": 0},
            audio=audio,
            tempo=1.35,
            sign_narration="smart",
            sign_speed_up_percent=limit,
        ).execute(task, snapshot, NeverCancelledToken(), _Progress())
        path: Path = synthesized.outputs[0].path
        manifest: NarrationManifest = load_narration_manifest(path)
        AudioTaskHandler(mixer, AudioTranscodeService(config), run_root=tmp_path / "run").execute(
            mix,
            ArtifactSnapshot(
                {"manifest": replace(_manifest_slot(), path=path, state=ArtifactState.READY)}, {"narration": narration}
            ),
            NeverCancelledToken(),
            _Progress(),
        )
        placements = {item.request_id: item for item in mixer.results[-1].placements}
        assert set(placements) == {clip.request_id for clip in manifest.clips}
        for clip in manifest.clips:
            assert placements[clip.request_id].reason is PlacementReason.ON_TIME
            assert placements[clip.request_id].actual_start_ms == clip.start_ms
        assert all(
            abs(placements[clip.request_id].clip_duration_ms - (clip.end_ms - clip.start_ms)) <= 1
            for clip in manifest.clips
            if "sign" in clip.request_id
        )
        speeds.append([clip.speed_up_percent for clip in manifest.clips])
        recorded.append(sum(len(batch.requests) for batch in service.batches))

    assert speeds[1] == [0] * 6
    assert speeds[0] == speeds[2]
    assert speeds[0][:2] == [0, 0]
    assert len(speeds[0]) == 7
    assert speeds[0][2:] == [speeds[0][2]] * 5
    assert 13 <= speeds[0][2] <= 14
    assert recorded == [7, 14, 21]


class _FailingTts(_Tts):
    def __init__(
        self,
        root: Path,
        failing: frozenset[str],
        failure: ErrorContext = _REJECTED,
    ) -> None:
        super().__init__(root)
        self.failing: frozenset[str] = failing
        self.failure: ErrorContext = failure

    def synthesize(self, batch: SpeechBatch, *, callbacks: TtsProgressObserver) -> SpeechBatchResult:
        result: SpeechBatchResult = super().synthesize(batch, callbacks=callbacks)
        failure: ErrorContext = self.failure
        executions: tuple[SynthesizedRequest, ...] = tuple(
            replace(item, status=SynthesisStatus.FAILED, speech_clip=None, error_code=failure.code.value)
            if item.request.request_id in self.failing
            else item
            for item in result.requests
        )
        if executions == result.requests:
            return result
        return replace(result, status=SpeechBatchStatus.PARTIAL, requests=executions, failure=failure)


@pytest.mark.unit
@pytest.mark.parametrize("reads_document", [False, True])
def test_tts_handler_failed_sign_is_left_out_with_warning_and_metadata(tmp_path: Path, *, reads_document: bool) -> None:
    task, snapshot = _signed_synthesis(tmp_path)
    service = _FailingTts(tmp_path, frozenset({"group-1-sign-7"}))
    handler = TtsTaskHandler(
        service,
        run_root=tmp_path / "run",
        group_ranks={"group-1": 0},
        audio=_Preparer(),
        reads_document=reads_document,
        sign_narration="smart",
    )
    captured: list[Message] = []
    handler_id: int = loguru_logger.add(captured.append, format="{message} {extra}", level="WARNING")

    try:
        result: TaskResult = handler.execute(task, snapshot, NeverCancelledToken(), _Progress())
    finally:
        loguru_logger.remove(handler_id)

    assert [
        (clip.request_id, clip.start_ms, clip.end_ms) for clip in load_narration_manifest(result.outputs[0].path).clips
    ] == [
        ("group-1-0", 5000, 5500),
        ("group-1-sign-3", 1000, 1500),
    ]
    assert result.outputs[0].metadata == {
        "sign_decisions": "3:read,7:missing",
        "sign_chars_synthesized": len("Brama szkoły") + len("Napis"),
        "signs_read": 1,
        "signs_unrecorded": "7",
        "clip_count": 2,
    }
    assert [message.record["extra"]["unrecorded"] for message in captured] == [1]


@pytest.mark.unit
@pytest.mark.parametrize("reads_document", [False, True])
def test_tts_handler_failed_line_fails_task_with_engine_message_and_hint(
    tmp_path: Path, *, reads_document: bool
) -> None:
    task, snapshot = _signed_synthesis(tmp_path)
    failure: ErrorContext = auth_error("ElevenReader session is signed out").context
    service = _FailingTts(tmp_path, frozenset({"group-1-0"}), failure)
    handler = TtsTaskHandler(
        service,
        run_root=tmp_path / "run",
        group_ranks={"group-1": 0},
        audio=_Preparer(),
        reads_document=reads_document,
        sign_narration="smart",
    )

    with pytest.raises(ExecutionError) as caught:
        handler.execute(task, snapshot, NeverCancelledToken(), _Progress())

    assert caught.value.context.code is ErrorCode.TTS_AUTH_FAILED
    assert caught.value.context.suggestion == SIGN_IN_HINT
    assert public_error(caught.value) == f"ElevenReader session is signed out. {SIGN_IN_HINT}"
    assert len(service.batches) == 1


@pytest.mark.unit
def test_tts_handler_app_check_refusal_tells_owner_in_polish_to_sign_out_and_in_again(tmp_path: Path) -> None:
    task, snapshot = _signed_synthesis(tmp_path)
    failure: ErrorContext = refused_error("AppCheck: 403").context
    service = _FailingTts(tmp_path, frozenset({"group-1-0"}), failure)
    handler = TtsTaskHandler(
        service, run_root=tmp_path / "run", group_ranks={"group-1": 0}, audio=_Preparer(), reads_document=True
    )

    with pytest.raises(ExecutionError) as caught:
        handler.execute(task, snapshot, NeverCancelledToken(), _Progress())

    shown: str = public_error(caught.value)
    assert caught.value.context.code is ErrorCode.TTS_AUTH_FAILED
    assert shown.startswith("ElevenReader odrzucił przeglądarkę AniShift. Blokada trwa dobę.")
    assert "Wyloguj (usuń ciasteczka ElevenReadera)" in shown
    assert "Zaloguj (otwórz okno Chrome) i zaloguj się w otwartym oknie" in shown
    assert "spróbuj ponownie po dobie" in shown
    assert "inny silnik lektora" in shown
    assert shown.count("odrzucił") == 1
    assert not re.search(r"(?i)\b(the|and|or|to|of|is|refused|browser|session|sign|engine|ElevenBytes)\b", shown)
    assert not any(technical in shown for technical in ("App Check", "AppCheck", "403", "<path>"))


def test_tts_handler_document_engine_without_audio_service_refuses_signs_before_synthesis(tmp_path: Path) -> None:
    task, snapshot = _signed_synthesis(tmp_path)
    service = _Tts(tmp_path)
    handler = TtsTaskHandler(
        service, run_root=tmp_path / "run", group_ranks={"group-1": 0}, reads_document=True, sign_narration="smart"
    )

    with pytest.raises(ExecutionError):
        handler.execute(task, snapshot, NeverCancelledToken(), _Progress())

    assert service.batches == []


class _CancellingPreparer(_Preparer):
    def __init__(self, token: EventCancellationToken) -> None:
        super().__init__()
        self.token: EventCancellationToken = token
        self.signalled: list[bool] = []

    def prepare_clip(
        self, clip: TimedClip, *, tmp_root: Path, tempo: float, cancel: threading.Event | None
    ) -> NormalizedClip:
        self.token.cancel()
        self.signalled.append(cancel is not None and cancel.wait(HANG_GUARD_S))
        return super().prepare_clip(clip, tmp_root=tmp_root, tempo=tempo, cancel=cancel)


def test_cancelling_the_task_stops_the_normalization_of_its_clips(tmp_path: Path) -> None:
    task, snapshot = _signed_synthesis(tmp_path)
    token = EventCancellationToken()
    preparer = _CancellingPreparer(token)
    handler = TtsTaskHandler(
        _Tts(tmp_path), run_root=tmp_path / "run", group_ranks={"group-1": 0}, audio=preparer, sign_narration="smart"
    )

    with pytest.raises(ExecutionError) as caught:
        handler.execute(task, snapshot, token, _Progress())

    assert caught.value.context.code is ErrorCode.CANCELLED
    assert preparer.signalled == [True]


def test_without_sign_narration_the_manifest_holds_only_the_spoken_lines_in_their_times(tmp_path: Path) -> None:
    script_path = tmp_path / "episode.spoken.pl.srt"
    script_path.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nCześć\n\n2\n00:00:05,000 --> 00:00:06,500\nNa razie\n", encoding="utf-8"
    )
    spoken = Artifact(
        "spoken", "group-1", ArtifactKind.SPOKEN_PL, script_path, ArtifactState.READY, ArtifactLifetime.INTERMEDIATE
    )
    output = Artifact(
        "manifest", "group-1", ArtifactKind.TTS_MANIFEST, None, ArtifactState.MISSING, ArtifactLifetime.INTERMEDIATE
    )
    task = PlanTask("tts", "group-1", TaskKind.SYNTHESIZE_SPEECH, ("spoken",), ("manifest",), (), _SPOKEN_PARAMETERS)
    service = _Tts(tmp_path)
    preparer = _Preparer()
    handler = TtsTaskHandler(service, run_root=tmp_path / "run", group_ranks={"group-1": 0}, audio=preparer)

    result: TaskResult = handler.execute(
        task, ArtifactSnapshot({"spoken": spoken}, {"manifest": output}), NeverCancelledToken(), _Progress()
    )

    manifest = load_narration_manifest(result.outputs[0].path)
    assert [(clip.request_id, clip.start_ms, clip.end_ms, clip.source_order) for clip in manifest.clips] == [
        ("group-1-0", 1000, 2000, 0),
        ("group-1-1", 5000, 6500, 1),
    ]
    assert result.outputs[0].metadata == {"clip_count": 2}
    assert len(service.batches) == 1
    assert preparer.roots == set()


def test_sign_narration_without_the_run_audio_service_is_refused(tmp_path: Path) -> None:
    task, snapshot = _signed_synthesis(tmp_path)
    handler = TtsTaskHandler(
        _Tts(tmp_path), run_root=tmp_path / "run", group_ranks={"group-1": 0}, sign_narration="smart"
    )

    with pytest.raises(ExecutionError):
        handler.execute(task, snapshot, NeverCancelledToken(), _Progress())


def test_signs_planned_while_sign_narration_was_off_are_read_once_it_is_on_when_the_task_starts(
    tmp_path: Path,
) -> None:
    task, snapshot = _signed_synthesis(tmp_path)
    quiet = _Tts(tmp_path)
    reading = _Tts(tmp_path)

    TtsTaskHandler(quiet, run_root=tmp_path / "off", group_ranks={"group-1": 0}, audio=_Preparer()).execute(
        task, snapshot, NeverCancelledToken(), _Progress()
    )
    TtsTaskHandler(
        reading, run_root=tmp_path / "smart", group_ranks={"group-1": 0}, audio=_Preparer(), sign_narration="smart"
    ).execute(task, snapshot, NeverCancelledToken(), _Progress())

    assert [len(batch.requests) for batch in quiet.batches] == [1]
    assert [request.request_id for request in reading.batches[1].requests] == ["group-1-sign-3", "group-1-sign-7"]


def test_a_stored_manifest_window_without_duration_is_repaired_on_load(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text(
        json.dumps(
            {
                "scope_id": "group-1",
                "timeline": "source_times",
                "tempo": 1.0,
                "clips": [
                    {
                        "request_id": "group-1-214",
                        "start_ms": 678240,
                        "end_ms": 678240,
                        "source_order": 214,
                        "path": str(tmp_path / "clip.wav"),
                        "format": "wav",
                        "sample_rate": 24000,
                        "channels": 1,
                        "duration_ms": 900,
                        "speed_up_percent": 0,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    manifest = load_narration_manifest(path)

    assert manifest.clips[0].start_ms == 678240
    assert manifest.clips[0].end_ms == 678241


def test_tts_handler_forwards_legacy_visible_required_percentages(tmp_path: Path) -> None:
    source_path = tmp_path / "episode.spoken.pl.srt"
    source_path.write_text("1\n00:00:01,000 --> 00:00:02,000\nCześć\n", encoding="utf-8")
    source = Artifact(
        "spoken",
        "group-1",
        ArtifactKind.SPOKEN_PL,
        source_path,
        ArtifactState.READY,
        ArtifactLifetime.SOURCE,
        source_path,
    )
    output = Artifact(
        "manifest", "group-1", ArtifactKind.TTS_MANIFEST, None, ArtifactState.MISSING, ArtifactLifetime.INTERMEDIATE
    )
    task = PlanTask(
        "tts",
        "group-1",
        TaskKind.SYNTHESIZE_SPEECH,
        ("spoken",),
        ("manifest",),
        (),
        _SPOKEN_PARAMETERS,
    )
    progress = _Progress()

    TtsTaskHandler(
        _ProgressTts(tmp_path),
        run_root=tmp_path / "run",
        group_ranks={"group-1": 0},
    ).execute(
        task,
        ArtifactSnapshot({"spoken": source}, {"manifest": output}),
        NeverCancelledToken(),
        progress,
    )

    assert [notification.progress_percent for notification in progress.notifications] == [25, 75, 75, 99, 100]


def test_tts_handler_reuses_its_service_and_never_closes_it(tmp_path: Path) -> None:
    source_path = tmp_path / "episode.spoken.pl.srt"
    source_path.write_text("1\n00:00:01,000 --> 00:00:02,000\nCześć\n", encoding="utf-8")
    service = _Tts(tmp_path)
    handler = TtsTaskHandler(
        service,
        run_root=tmp_path / "run",
        group_ranks={"group-1": 0, "group-2": 1},
    )
    for group_id in ("group-1", "group-2"):
        source = Artifact(
            f"spoken-{group_id}",
            group_id,
            ArtifactKind.SPOKEN_PL,
            source_path,
            ArtifactState.READY,
            ArtifactLifetime.SOURCE,
            source_path,
        )
        output = Artifact(
            f"manifest-{group_id}",
            group_id,
            ArtifactKind.TTS_MANIFEST,
            None,
            ArtifactState.MISSING,
            ArtifactLifetime.INTERMEDIATE,
        )
        task = PlanTask(
            f"tts-{group_id}",
            group_id,
            TaskKind.SYNTHESIZE_SPEECH,
            (source.artifact_id,),
            (output.artifact_id,),
            (),
            _SPOKEN_PARAMETERS,
        )
        handler.execute(
            task,
            ArtifactSnapshot({source.artifact_id: source}, {output.artifact_id: output}),
            NeverCancelledToken(),
            _Progress(),
        )

    assert len(service.batches) == 2
    assert [batch.batch_rank for batch in service.batches] == [0, 1]
    assert service.close_calls == 0


def test_tts_handler_rejects_cancelled_task_before_synthesis(tmp_path: Path) -> None:
    token = EventCancellationToken()
    token.cancel()
    service = _Tts(tmp_path)
    task = PlanTask(
        "tts",
        "group-1",
        TaskKind.SYNTHESIZE_SPEECH,
        ("spoken",),
        ("manifest",),
        (),
        _SPOKEN_PARAMETERS,
    )

    with pytest.raises(ExecutionError) as raised:
        TtsTaskHandler(service, run_root=tmp_path / "run", group_ranks={"group-1": 0}).execute(
            task,
            ArtifactSnapshot({}, {}),
            token,
            _Progress(),
        )

    assert raised.value.context.code is ErrorCode.CANCELLED
    assert service.batches == []


def test_manifest_rejects_submitted_request_without_clip(tmp_path: Path) -> None:
    request = SpeechRequest("request-1", "Cześć", 0)
    callbacks: TtsProgressObserver = cast(TtsProgressObserver, _Progress())
    result = _Tts(tmp_path).synthesize(SpeechBatch("group-1", 0, (request,)), callbacks=callbacks)
    missing_clip = replace(result.requests[0], speech_clip=None)

    with pytest.raises(ExecutionError, match="lacks a required clip"):
        build_narration_manifest(
            replace(result, requests=(missing_clip,)),
            (NarrationTiming("request-1", 1000, 2000, 0),),
            expected_scope_id="group-1",
            timeline=NarrationTimeline.SOURCE_TIMES,
            tempo=1.0,
        )


class _ClipRunner:
    def __init__(self, *, fail_decode: bool = False) -> None:
        self.operations: list[str] = []
        self.fail_decode: bool = fail_decode

    def run(
        self,
        command: tuple[str, ...],
        *,
        operation: str,
        timeout_s: float,
        cancel: threading.Event | None = None,
        on_stdout_line: Callable[[str], None] | None = None,
    ) -> CommandResult:
        del timeout_s, cancel
        self.operations.append(operation)
        if operation == "probe":
            payload: str = json.dumps(
                {
                    "streams": [
                        {
                            "codec_type": "audio",
                            "codec_name": "pcm_s16le",
                            "sample_rate": "48000",
                            "channels": 1,
                            "duration": "1",
                        },
                    ],
                    "format": {"format_name": "wav", "duration": "1"},
                },
            )
            return CommandResult(command, payload, "", 0)
        if operation == "decode" and self.fail_decode:
            raise AudioProcessError(context=ErrorContext(code=ErrorCode.AUDIO_FAILED, message="decode failed"))
        return CommandResult(command, "", "", 0)


def _write_pcm_wav(path: Path) -> None:
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(48_000)
        stream.writeframes(bytes(96_000))


def _clips(runner: _ClipRunner, *, cancel: threading.Event | None = None) -> FfmpegClipService:
    return FfmpegClipService(
        cancel=cancel if cancel is not None else threading.Event(),
        runner=runner,
        ffmpeg=Path("ffmpeg"),
        ffprobe=Path("ffprobe"),
        timeout_s=1,
        recording_timeout_s=1,
    )


def test_clip_validation_trusts_a_readable_pcm_wav_without_any_process(tmp_path: Path) -> None:
    path: Path = tmp_path / "voice.wav"
    _write_pcm_wav(path)
    runner = _ClipRunner()

    validation = _clips(runner).validate_clip(path, ClipExpectation(AudioFormat.WAV))

    assert validation is not None
    assert validation.sample_rate == 48_000
    assert validation.channels == 1
    assert validation.duration_ms == 1000
    assert runner.operations == []


def test_clip_validation_falls_back_to_ffmpeg_for_an_unsupported_wav(tmp_path: Path) -> None:
    path: Path = tmp_path / "voice.wav"
    _write_pcm_wav(path)
    payload: bytearray = bytearray(path.read_bytes())
    payload[20:22] = (6).to_bytes(2, byteorder="little")
    path.write_bytes(payload)
    runner = _ClipRunner()

    validation = _clips(runner).validate_clip(path, ClipExpectation(AudioFormat.WAV))

    assert validation is not None
    assert runner.operations == ["probe", "decode"]


def test_clip_validation_rejects_a_truncated_wav_that_cannot_decode_completely(tmp_path: Path) -> None:
    path: Path = tmp_path / "voice.wav"
    _write_pcm_wav(path)
    path.write_bytes(path.read_bytes()[:-2])
    runner = _ClipRunner(fail_decode=True)

    validation = _clips(runner).validate_clip(path, ClipExpectation(AudioFormat.WAV))

    assert validation is None
    assert runner.operations == ["probe", "decode"]


def test_clip_validation_starts_no_process_once_cancelled(tmp_path: Path) -> None:
    path: Path = tmp_path / "voice.wav"
    _write_pcm_wav(path)
    runner = _ClipRunner()
    cancel = threading.Event()
    cancel.set()

    validation = _clips(runner, cancel=cancel).validate_clip(path, ClipExpectation(AudioFormat.WAV))

    assert validation is None
    assert runner.operations == []


def _script(path: Path, kind: ArtifactKind) -> Artifact:
    return Artifact("script", "group-1", kind, path, ArtifactState.READY, ArtifactLifetime.SOURCE, path)


def _manifest_slot() -> Artifact:
    return Artifact(
        "manifest", "group-1", ArtifactKind.TTS_MANIFEST, None, ArtifactState.MISSING, ArtifactLifetime.INTERMEDIATE
    )


def _speech_task(timeline: str, script_kind: ArtifactKind) -> PlanTask:
    return PlanTask(
        "tts",
        "group-1",
        TaskKind.SYNTHESIZE_SPEECH,
        ("script",),
        ("manifest",),
        (),
        (("narration_timeline", timeline), ("script_kind", script_kind.value)),
    )


def _read_aloud(
    tmp_path: Path,
    path: Path,
    kind: ArtifactKind,
    timeline: str,
    service: _Tts | None = None,
) -> TaskResult:
    return TtsTaskHandler(
        service if service is not None else _Tts(tmp_path),
        run_root=tmp_path / "run",
        group_ranks={"group-1": 0},
    ).execute(
        _speech_task(timeline, kind),
        ArtifactSnapshot({"script": _script(path, kind)}, {"manifest": _manifest_slot()}),
        NeverCancelledToken(),
        _Progress(),
    )


def _book_srt(tmp_path: Path) -> Path:
    path: Path = tmp_path / "book.pl.srt"
    path.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nPierwsze zdanie\n\n"
        "2\n00:05:00,000 --> 00:05:04,000\nDrugie zdanie\n\n"
        "3\n00:05:03,000 --> 00:05:08,000\nTrzecie zdanie\n",
        encoding="utf-8",
    )
    return path


def test_a_continuous_reading_asks_for_no_place_in_time_at_all(tmp_path: Path) -> None:
    path: Path = _book_srt(tmp_path)

    result: TaskResult = _read_aloud(tmp_path, path, ArtifactKind.FULL_PL, "continuous")

    manifest = load_narration_manifest(result.outputs[0].path)
    assert [(clip.start_ms, clip.end_ms) for clip in manifest.clips] == [(0, 1), (0, 1), (0, 1)]
    assert [clip.source_order for clip in manifest.clips] == [0, 1, 2]


def test_a_reading_that_keeps_the_book_times_keeps_them_exactly(tmp_path: Path) -> None:
    path: Path = _book_srt(tmp_path)

    result: TaskResult = _read_aloud(tmp_path, path, ArtifactKind.FULL_PL, "source_times")

    manifest = load_narration_manifest(result.outputs[0].path)
    assert [(clip.start_ms, clip.end_ms) for clip in manifest.clips] == [
        (1_000, 2_000),
        (300_000, 304_000),
        (303_000, 308_000),
    ]


def test_a_book_is_read_with_its_headings_in_capitals(tmp_path: Path) -> None:
    path: Path = tmp_path / "book.pl.srt"
    texts: tuple[str, ...] = ("ROZDZIAŁ PIERWSZY", "PRZEDMOWA", "STARY MŁYN", "NOWY DOM", "KONIEC", "Dobranoc.")
    path.write_text(
        "\n".join(f"{n}\n00:00:{n:02},000 --> 00:00:{n:02},900\n{text}\n" for n, text in enumerate(texts, start=1)),
        encoding="utf-8",
    )
    service = _Tts(tmp_path)

    _read_aloud(tmp_path, path, ArtifactKind.FULL_PL, "continuous", service)

    assert tuple(request.text for request in service.batches[0].requests) == texts


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("prefix", [b"", b"\xef\xbb\xbf"])
def test_reading_a_book_never_rewrites_one_byte_of_the_book(tmp_path: Path, newline: str, prefix: bytes) -> None:
    path: Path = tmp_path / "book.pl.srt"
    lines: str = newline.join(
        (
            "1",
            "00:00:01,000 --> 00:00:02,000",
            "Pierwsze zdanie",
            "",
            "2",
            "00:05:00,000 --> 00:05:04,000",
            "Drugie zdanie",
            "",
        )
    )
    before: bytes = prefix + lines.encode("utf-8")
    path.write_bytes(before)

    result: TaskResult = _read_aloud(tmp_path, path, ArtifactKind.FULL_PL, "continuous")

    assert len(load_narration_manifest(result.outputs[0].path).clips) == 2
    assert path.read_bytes() == before


def test_a_plain_text_is_read_in_the_order_it_was_written(tmp_path: Path) -> None:
    path: Path = tmp_path / "book.txt"
    paragraphs: tuple[str, ...] = ("Alfa " * 100, "Beta " * 100, "Gamma " * 80)
    path.write_text("".join(f"{paragraph.strip()}.\n\n" for paragraph in paragraphs), encoding="utf-8")
    service = _Tts(tmp_path)

    result: TaskResult = _read_aloud(tmp_path, path, ArtifactKind.STANDALONE_TEXT, "continuous", service)

    manifest = load_narration_manifest(result.outputs[0].path)
    spoken: tuple[str, ...] = tuple(request.text for request in service.batches[0].requests)
    assert [text.split()[0] for text in spoken] == ["Alfa", "Beta", "Gamma"]
    assert [clip.source_order for clip in manifest.clips] == [0, 1, 2]
    assert [(clip.start_ms, clip.end_ms) for clip in manifest.clips] == [(0, 1), (0, 1), (0, 1)]


def test_a_plain_text_cannot_be_read_at_times_it_never_had(tmp_path: Path) -> None:
    path: Path = tmp_path / "book.txt"
    path.write_text("Pierwsze zdanie.\n", encoding="utf-8")
    service = _Tts(tmp_path)

    with pytest.raises(ExecutionError, match="times"):
        _read_aloud(tmp_path, path, ArtifactKind.STANDALONE_TEXT, "source_times", service)

    assert service.batches == []


def test_a_book_with_nothing_to_pronounce_fails_before_any_voice_is_asked(tmp_path: Path) -> None:
    path: Path = tmp_path / "book.pl.srt"
    path.write_text("1\n00:00:01,000 --> 00:00:02,000\n...\n\n2\n00:00:03,000 --> 00:00:04,000\n♪\n", encoding="utf-8")
    service = _Tts(tmp_path)

    with pytest.raises(ExecutionError, match="no pronounceable text"):
        _read_aloud(tmp_path, path, ArtifactKind.FULL_PL, "continuous", service)

    assert service.batches == []


def test_a_script_that_is_not_the_one_the_plan_promised_is_refused(tmp_path: Path) -> None:
    path: Path = _book_srt(tmp_path)
    service = _Tts(tmp_path)
    handler = TtsTaskHandler(service, run_root=tmp_path / "run", group_ranks={"group-1": 0})

    with pytest.raises(ExecutionError, match="does not match the document"):
        handler.execute(
            _speech_task("continuous", ArtifactKind.SPOKEN_PL),
            ArtifactSnapshot({"script": _script(path, ArtifactKind.FULL_PL)}, {"manifest": _manifest_slot()}),
            NeverCancelledToken(),
            _Progress(),
        )

    assert service.batches == []


def test_a_voice_the_engine_does_not_offer_is_refused_before_any_request_is_paid_for(tmp_path: Path) -> None:
    path: Path = _book_srt(tmp_path)
    service = _Tts(tmp_path)
    handler = TtsTaskHandler(
        service,
        run_root=tmp_path / "run",
        group_ranks={"group-1": 0},
        voice_id="pl-PL-SomeoneElseNeural",
        allowed_voice_ids=frozenset({"pl-PL-MarekNeural", "pl-PL-ZofiaNeural"}),
    )

    with pytest.raises(ExecutionError, match="not one the chosen TTS engine offers"):
        handler.execute(
            _speech_task("continuous", ArtifactKind.FULL_PL),
            ArtifactSnapshot({"script": _script(path, ArtifactKind.FULL_PL)}, {"manifest": _manifest_slot()}),
            NeverCancelledToken(),
            _Progress(),
        )

    assert service.batches == []


def test_a_voice_only_the_provider_can_name_is_never_refused_locally(tmp_path: Path) -> None:
    path: Path = _book_srt(tmp_path)
    service = _Tts(tmp_path)
    handler = TtsTaskHandler(
        service,
        run_root=tmp_path / "run",
        group_ranks={"group-1": 0},
        voice_id="a-provider-only-id",
    )

    handler.execute(
        _speech_task("continuous", ArtifactKind.FULL_PL),
        ArtifactSnapshot({"script": _script(path, ArtifactKind.FULL_PL)}, {"manifest": _manifest_slot()}),
        NeverCancelledToken(),
        _Progress(),
    )

    assert len(service.batches) == 1


@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
def test_the_production_speech_handler_refuses_a_voice_its_own_engine_never_offered(tmp_path: Path) -> None:
    settings = RunSettingsSnapshot(
        translation_profile_id="google",
        translation_max_retries=2,
        translation_concurrency=2,
        llm_profile_id="gemini",
        llm_max_concurrency=2,
        tts_profile_id="edge",
        tts_max_retries=2,
        tts_group_jobs=2,
        composition_profile_id="balanced",
        processing_order_policy=ProcessingOrderPolicy.READY_FIRST,
        tts_voice_id="pl-PL-SomeoneElseNeural",
        tts_allowed_voice_ids=("pl-PL-MarekNeural", "pl-PL-ZofiaNeural"),
    )
    handler: TtsTaskHandler = RunServices(lambda: Settings(_env_file=None), tmp_path / "run", {"group-1": 0}).tts(
        settings
    )
    path: Path = _book_srt(tmp_path)

    with pytest.raises(ExecutionError, match="not one the chosen TTS engine offers"):
        handler.execute(
            _speech_task("continuous", ArtifactKind.FULL_PL),
            ArtifactSnapshot({"script": _script(path, ArtifactKind.FULL_PL)}, {"manifest": _manifest_slot()}),
            NeverCancelledToken(),
            _Progress(),
        )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("profile", "joins"),
    [(("elevenreader", "eleven_v4", "fronczewski"), True), (("elevenbytes", "run5", "dallin"), False)],
)
@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
def test_production_tts_handler_document_engine_reads_document(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: tuple[str, str, str],
    *,
    joins: bool,
) -> None:
    monkeypatch.setenv("ANISHIFT_CONFIG_DIR", str(tmp_path / "config"))
    engine, model, voice = profile
    settings = RunSettingsSnapshot(
        translation_profile_id="google",
        translation_max_retries=2,
        translation_concurrency=2,
        llm_profile_id="gemini",
        llm_max_concurrency=2,
        tts_profile_id=engine,
        tts_model_id=model,
        tts_voice_id=voice,
        tts_max_retries=2,
        tts_group_jobs=1,
        composition_profile_id="balanced",
        processing_order_policy=ProcessingOrderPolicy.READY_FIRST,
    )

    handler: TtsTaskHandler = RunServices(lambda: Settings(_env_file=None), tmp_path / "run", {}).tts(settings)

    assert handler._reads_document is joins


def _ass_script(path: Path) -> Path:
    path.write_text(
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1280\nPlayResY: 720\n\n"
        "[V4+ Styles]\nFormat: Name\nStyle: Default\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Cześć wszystkim.\n"
        "Dialogue: 0,0:00:03.00,0:00:04.00,Default,,0,0,0,,{\\an7}WKURZONY\n",
        encoding="utf-8",
    )
    return path


@pytest.mark.unit
@pytest.mark.parametrize(
    ("kind", "texts"),
    [
        (ArtifactKind.SPOKEN_PL, ["Cześć wszystkim.", "WKURZONY"]),
        (ArtifactKind.FULL_PL, ["Cześć wszystkim."]),
    ],
)
def test_a_spoken_only_script_is_read_whole_while_a_full_script_is_classified(
    tmp_path: Path, kind: ArtifactKind, texts: list[str]
) -> None:
    service: _Tts = _Tts(tmp_path)

    _read_aloud(tmp_path, _ass_script(tmp_path / "episode.ass"), kind, "source_times", service)

    assert [request.text for request in service.batches[0].requests] == texts


def _cues_srt(tmp_path: Path, cues: tuple[tuple[int, int, str], ...]) -> Path:
    path: Path = tmp_path / "cues.pl.srt"
    blocks: list[str] = [
        f"{number}\n{_srt_time(start)} --> {_srt_time(end)}\n{text}\n"
        for number, (start, end, text) in enumerate(cues, start=1)
    ]
    path.write_text("\n".join(blocks), encoding="utf-8")
    return path


def _srt_time(milliseconds: int) -> str:
    seconds, millis = divmod(milliseconds, 1_000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{millis:03}"


def _joined_reading(
    tmp_path: Path, cues: tuple[tuple[int, int, str], ...], *, join_open_lines: bool, timeline: str = "source_times"
) -> tuple[SpeechBatch, NarrationManifest]:
    service = _Tts(tmp_path)
    path: Path = _cues_srt(tmp_path, cues)
    result: TaskResult = TtsTaskHandler(
        service, run_root=tmp_path / "run", group_ranks={"group-1": 0}, reads_document=join_open_lines
    ).execute(
        _speech_task(timeline, ArtifactKind.FULL_PL),
        ArtifactSnapshot({"script": _script(path, ArtifactKind.FULL_PL)}, {"manifest": _manifest_slot()}),
        NeverCancelledToken(),
        _Progress(),
    )
    return service.batches[0], load_narration_manifest(result.outputs[0].path)


def test_narration_without_joining_open_pair_keeps_two_requests(tmp_path: Path) -> None:
    batch, manifest = _joined_reading(tmp_path, _OPEN_PAIR, join_open_lines=False)

    assert [(request.request_id, request.text) for request in batch.requests] == [
        ("group-1-0", "Kiedy wrócisz"),
        ("group-1-1", "do domu?"),
    ]
    assert [(clip.start_ms, clip.end_ms, clip.source_order) for clip in manifest.clips] == [
        (1_000, 2_000, 0),
        (2_000, 3_500, 1),
    ]


def test_narration_joining_open_pair_without_gap_sends_one_request_over_both_windows(tmp_path: Path) -> None:
    batch, manifest = _joined_reading(tmp_path, _OPEN_PAIR, join_open_lines=True)

    assert [(request.request_id, request.text) for request in batch.requests] == [
        ("group-1-0", "Kiedy wrócisz do domu?"),
    ]
    assert [(clip.start_ms, clip.end_ms, clip.source_order) for clip in manifest.clips] == [(1_000, 3_500, 0)]


def test_narration_joining_open_line_before_non_speech_line_joins_next_spoken_line(tmp_path: Path) -> None:
    cues: tuple[tuple[int, int, str], ...] = (
        (1_000, 2_000, "Kiedy wrócisz"),
        (1_500, 1_900, "♪"),
        (2_000, 3_500, "do domu?"),
    )

    batch, manifest = _joined_reading(tmp_path, cues, join_open_lines=True)

    assert [(request.request_id, request.text) for request in batch.requests] == [
        ("group-1-0", "Kiedy wrócisz do domu?"),
    ]
    assert [(clip.start_ms, clip.end_ms, clip.source_order) for clip in manifest.clips] == [(1_000, 3_500, 0)]


def test_narration_joining_open_pair_with_one_ms_gap_keeps_two_requests(tmp_path: Path) -> None:
    cues: tuple[tuple[int, int, str], ...] = ((1_000, 2_000, "Kiedy wrócisz"), (2_001, 3_500, "do domu?"))

    batch, _ = _joined_reading(tmp_path, cues, join_open_lines=True)

    assert [request.request_id for request in batch.requests] == ["group-1-0", "group-1-1"]


def test_narration_joining_closed_line_keeps_two_requests(tmp_path: Path) -> None:
    cues: tuple[tuple[int, int, str], ...] = ((1_000, 2_000, "Wróciłem."), (2_000, 3_500, "Jestem w domu."))

    batch, _ = _joined_reading(tmp_path, cues, join_open_lines=True)

    assert [request.request_id for request in batch.requests] == ["group-1-0", "group-1-1"]


def test_narration_joining_three_open_lines_joins_only_the_first_pair(tmp_path: Path) -> None:
    cues: tuple[tuple[int, int, str], ...] = (
        (1_000, 2_000, "Kiedy"),
        (2_000, 3_000, "wrócisz"),
        (3_000, 4_000, "do domu"),
    )

    batch, manifest = _joined_reading(tmp_path, cues, join_open_lines=True)

    assert [(request.request_id, request.text, request.request_rank) for request in batch.requests] == [
        ("group-1-0", "Kiedy wrócisz", 0),
        ("group-1-2", "do domu", 1),
    ]
    assert [(clip.start_ms, clip.end_ms, clip.source_order) for clip in manifest.clips] == [
        (1_000, 3_000, 0),
        (3_000, 4_000, 2),
    ]


def test_narration_joining_continuous_timeline_keeps_every_line(tmp_path: Path) -> None:
    batch, manifest = _joined_reading(tmp_path, _OPEN_PAIR, join_open_lines=True, timeline="continuous")

    assert [request.request_id for request in batch.requests] == ["group-1-0", "group-1-1"]
    assert [(clip.start_ms, clip.end_ms) for clip in manifest.clips] == [(0, 1), (0, 1)]


@pytest.mark.skipif(not _TANTEI_LINES.is_file(), reason="Tantei lines.json is not available")
def test_narration_joining_tantei_lines_makes_eleven_joins() -> None:
    raw: list[dict[str, str | int]] = json.loads(_TANTEI_LINES.read_text(encoding="utf-8"))
    lines: tuple[SpokenLine, ...] = tuple(
        SpokenLine(int(line["start"]), int(line["end"]), str(line["text"]), "", int(line["order"])) for line in raw
    )

    requests, _ = _narration_batch("tantei", lines, NarrationTimeline.SOURCE_TIMES, join_open_lines=True)

    assert len(lines) - len(requests) == 11
