from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest

import anishift.services.tts.service as tts_service_module
from anishift.services.tts import (
    AudioFormat,
    AvailabilityProbeKind,
    AvailabilitySource,
    AvailabilityStatus,
    CancellationToken,
    ClipExpectation,
    ClipValidation,
    EngineAvailability,
    EngineCapabilities,
    EngineClipResult,
    EngineLocality,
    SpeechBatch,
    SpeechBatchProgress,
    SpeechBatchResult,
    SpeechBatchStatus,
    SpeechClip,
    SpeechRequest,
    SpeechRequestProgress,
    SpeechRetryProgress,
    SynthesisProfile,
    SynthesisRequest,
    SynthesisStatus,
    TtsCancelledError,
    TtsConfig,
    TtsConfigError,
    TtsRateLimitError,
    TtsService,
    VoiceInfo,
)

_HANG_GUARD_S: Final[float] = 25.0


class _Validator:
    def __init__(self) -> None:
        self.calls: list[Path] = []

    def validate_clip(
        self,
        path: Path,
        expectation: ClipExpectation,
    ) -> ClipValidation | None:
        self.calls.append(path)
        if path.is_file() and path.read_bytes() == b"valid":
            return ClipValidation(
                format=expectation.format,
                sample_rate=24000,
                channels=1,
                duration_ms=1000,
            )
        return None


class _Progress:
    def __init__(self) -> None:
        self.batches: list[SpeechBatchProgress] = []
        self.requests: list[SpeechRequestProgress] = []
        self.retries: list[SpeechRetryProgress] = []

    def on_batch_state(self, state: SpeechBatchProgress) -> None:
        self.batches.append(state)

    def on_request_committed(self, update: SpeechRequestProgress) -> None:
        self.requests.append(update)

    def on_request_retry(self, update: SpeechRetryProgress) -> None:
        self.retries.append(update)


class _Engine:
    engine_id = "fake"
    is_available = True
    capabilities = EngineCapabilities(
        locality=EngineLocality.REMOTE,
        native_output_formats=(AudioFormat.MP3,),
        supports_concurrency=True,
        supports_native_rate=False,
        supports_native_volume=False,
        supports_pitch=False,
        supports_voice_settings=False,
        requires_api_key=False,
        min_text_chars=1,
        max_text_chars=100,
        max_text_bytes=400,
        availability_probe=AvailabilityProbeKind.CONFIG,
    )
    synthesis_profile = SynthesisProfile(
        engine_id="fake",
        endpoint_id="fake-v1",
        provider_model_id="fake-model",
        resolved_voice_id="fake-voice",
        provider_output_id="fake-mp3",
        provider_source_format=AudioFormat.MP3,
        adapter_version="fake:v1",
    )

    def __init__(self) -> None:
        self.calls = 0
        self.closed = 0

    async def availability(self, *, live: bool = False) -> EngineAvailability:
        del live
        return EngineAvailability(
            status=AvailabilityStatus.READY,
            message="ready",
            checked_at=datetime.now(UTC),
            source=AvailabilitySource.CONFIG,
        )

    async def list_voices(self) -> tuple[VoiceInfo, ...]:
        return ()

    async def synthesize(
        self,
        request: SynthesisRequest,
        *,
        cancel: CancellationToken,
    ) -> EngineClipResult:
        assert not cancel.is_cancelled
        self.calls += 1
        request.destination.write_bytes(b"valid")
        return EngineClipResult(
            request_id=request.request_id,
            path=request.destination,
            format=AudioFormat.MP3,
            engine_id=self.engine_id,
            provider_model_id="fake-model",
            voice_id="fake-voice",
            request_time_ms=2.0,
        )

    async def close(self) -> None:
        self.closed += 1


class _ResolvedVoiceEngine(_Engine):
    synthesis_profile = SynthesisProfile(
        engine_id="fake",
        endpoint_id="fake-endpoint",
        provider_model_id="resolved-model",
        resolved_voice_id="resolved-voice-id",
        provider_output_id="mp3",
        provider_source_format=AudioFormat.MP3,
        adapter_version="test-v1",
    )

    async def synthesize(
        self,
        request: SynthesisRequest,
        *,
        cancel: CancellationToken,
    ) -> EngineClipResult:
        del cancel
        self.calls += 1
        request.destination.write_bytes(b"valid")
        return EngineClipResult(
            request_id=request.request_id,
            path=request.destination,
            format=AudioFormat.MP3,
            engine_id=self.engine_id,
            provider_model_id="resolved-model",
            voice_id="resolved-voice-id",
            request_time_ms=1.0,
        )


def _config() -> TtsConfig:
    return TtsConfig(
        engine_id="fake",
        provider_model_id="fake-model",
        voice_id="fake-voice",
        max_concurrency=2,
        queue_capacity=4,
        request_timeout_s=2 * _HANG_GUARD_S,
        shutdown_deadline_s=2 * _HANG_GUARD_S,
    )


def _batch() -> SpeechBatch:
    return SpeechBatch(
        scope_id="episode-1",
        batch_rank=0,
        requests=(
            SpeechRequest(request_id="line-1", text="Dzień dobry.", request_rank=0),
            SpeechRequest(request_id="line-2", text="♪", request_rank=1),
        ),
    )


def test_service_commits_then_reuses_validated_resume_clip(tmp_path: Path) -> None:
    engine = _Engine()
    progress = _Progress()
    validator = _Validator()
    with TtsService(
        _config(),
        resume_root=tmp_path,
        validator=validator,
        engine_factory=lambda config: engine,
    ) as service:
        first = service.synthesize(_batch(), callbacks=progress)
        second = service.synthesize(_batch(), callbacks=progress)

    assert first.status is SpeechBatchStatus.COMPLETED
    assert first.requests[0].status is SynthesisStatus.SYNTHESIZED
    assert first.requests[1].status is SynthesisStatus.SKIPPED
    assert second.requests[0].status is SynthesisStatus.RESUME_HIT
    assert engine.calls == 1
    assert len(validator.calls) == 1
    assert engine.closed == 1
    assert {update.status for update in progress.requests[-2:]} == {
        SynthesisStatus.RESUME_HIT,
        SynthesisStatus.SKIPPED,
    }
    assert progress.batches[-1].total_required_requests == 1
    assert progress.batches[-1].committed_required_requests == 1


def test_service_reports_provider_response_before_clip_validation(tmp_path: Path) -> None:
    class _BlockingValidator(_Validator):
        def __init__(self) -> None:
            super().__init__()
            self.entered = threading.Event()
            self.release = threading.Event()

        def validate_clip(
            self,
            path: Path,
            expectation: ClipExpectation,
        ) -> ClipValidation | None:
            self.entered.set()
            self.release.wait()
            return super().validate_clip(path, expectation)

    engine = _Engine()
    progress = _Progress()
    validator = _BlockingValidator()
    with (
        TtsService(
            _config(),
            resume_root=tmp_path,
            validator=validator,
            engine_factory=lambda config: engine,
        ) as service,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        synthesis = pool.submit(service.synthesize, _batch(), callbacks=progress)
        try:
            assert validator.entered.wait(timeout=_HANG_GUARD_S)
            assert any(
                state.received_required_requests == 1 and state.committed_required_requests == 0
                for state in progress.batches
            )
        finally:
            validator.release.set()
        result = synthesis.result(timeout=_HANG_GUARD_S)

    assert result.status is SpeechBatchStatus.COMPLETED


def test_service_stops_timer_after_batch_completion(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    engine: _Engine = _Engine()
    stopped: list[bool] = []

    class _TimerProbe:
        def __init__(self, name: str, *, auto_start: bool) -> None:
            assert name == "tts_batch"
            assert auto_start

        def stop(self) -> int:
            assert engine.calls == 1
            stopped.append(True)
            return 1

        @property
        def duration_ms(self) -> float:
            assert stopped
            return 1.0

    monkeypatch.setattr(tts_service_module, "Timer", _TimerProbe)

    with TtsService(
        _config(),
        resume_root=tmp_path,
        validator=_Validator(),
        engine_factory=lambda config: engine,
    ) as service:
        service.synthesize(_batch(), callbacks=_Progress())

    assert stopped == [True]


def test_service_close_is_idempotent_and_rejects_new_calls(tmp_path: Path) -> None:
    engine = _Engine()
    service = TtsService(
        _config(),
        resume_root=tmp_path,
        validator=_Validator(),
        engine_factory=lambda config: engine,
    )
    service.synthesize(_batch(), callbacks=_Progress())
    service.close()
    service.close()

    assert engine.closed == 1
    with pytest.raises(TtsConfigError):
        service.synthesize(_batch(), callbacks=_Progress())


def test_service_cancel_wakes_active_provider_request(tmp_path: Path) -> None:
    class _BlockingEngine(_Engine):
        def __init__(self) -> None:
            super().__init__()
            self.started = threading.Event()

        async def synthesize(
            self,
            request: SynthesisRequest,
            *,
            cancel: CancellationToken,
        ) -> EngineClipResult:
            del request
            self.started.set()
            await cancel.wait()
            raise TtsCancelledError("cancelled")

    engine = _BlockingEngine()
    service = TtsService(
        _config(),
        resume_root=tmp_path,
        validator=_Validator(),
        engine_factory=lambda config: engine,
    )
    batch = SpeechBatch(
        scope_id="cancel-active",
        batch_rank=0,
        requests=(SpeechRequest(request_id="line-1", text="Tekst", request_rank=0),),
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        synthesis = pool.submit(service.synthesize, batch, callbacks=_Progress())
        assert engine.started.wait(timeout=_HANG_GUARD_S)

        service.cancel()
        result = synthesis.result(timeout=_HANG_GUARD_S)

    service.close()
    assert result.status is SpeechBatchStatus.CANCELLED
    assert engine.closed == 1


def test_service_reports_immediate_system_engine_retry(tmp_path: Path) -> None:
    class _RetryEngine(_Engine):
        capabilities = EngineCapabilities(
            locality=EngineLocality.SYSTEM,
            native_output_formats=(AudioFormat.MP3,),
            supports_concurrency=False,
            supports_native_rate=False,
            supports_native_volume=False,
            supports_pitch=False,
            supports_voice_settings=False,
            requires_api_key=False,
            min_text_chars=1,
            max_text_chars=100,
            max_text_bytes=400,
            availability_probe=AvailabilityProbeKind.LOCAL,
        )

        async def synthesize(
            self,
            request: SynthesisRequest,
            *,
            cancel: CancellationToken,
        ) -> EngineClipResult:
            if self.calls == 0:
                self.calls += 1
                raise TtsRateLimitError("retry")
            return await super().synthesize(request, cancel=cancel)

    engine = _RetryEngine()
    progress = _Progress()
    with TtsService(
        _config(),
        resume_root=tmp_path,
        validator=_Validator(),
        engine_factory=lambda config: engine,
    ) as service:
        result = service.synthesize(
            SpeechBatch(
                scope_id="retry-system",
                batch_rank=0,
                requests=(SpeechRequest(request_id="line-1", text="Tekst", request_rank=0),),
            ),
            callbacks=progress,
        )

    assert result.status is SpeechBatchStatus.COMPLETED
    assert result.stats.retries == 1
    assert len(progress.retries) == 1
    assert progress.retries[0].retry_number == 1
    assert progress.retries[0].delay_s == 0.0


def test_service_accepts_engine_resolved_voice_identity(tmp_path: Path) -> None:
    engine = _ResolvedVoiceEngine()
    with TtsService(
        _config(),
        resume_root=tmp_path,
        validator=_Validator(),
        engine_factory=lambda config: engine,
    ) as service:
        result = service.synthesize(_batch(), callbacks=_Progress())

    assert result.status is SpeechBatchStatus.COMPLETED
    clip = result.requests[0].speech_clip
    assert clip is not None
    assert clip.provider_model_id == "resolved-model"
    assert clip.voice_id == "resolved-voice-id"


def test_close_during_loop_start_does_not_leak_runtime(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    entered = threading.Event()
    release = threading.Event()
    original = TtsService._run_loop

    def delayed_start(service: TtsService) -> None:
        entered.set()
        release.wait()
        original(service)

    monkeypatch.setattr(TtsService, "_run_loop", delayed_start)
    service = TtsService(
        _config(),
        resume_root=tmp_path,
        validator=_Validator(),
        engine_factory=lambda config: _Engine(),
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        synthesis = pool.submit(service.synthesize, _batch(), callbacks=_Progress())
        assert entered.wait(timeout=_HANG_GUARD_S)
        closing = pool.submit(service.close)
        release.set()
        closing.result(timeout=_HANG_GUARD_S)
        with pytest.raises(TtsConfigError):
            synthesis.result(timeout=_HANG_GUARD_S)


def test_service_announces_its_loop_only_once_the_loop_runs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    service = TtsService(
        _config(),
        resume_root=tmp_path,
        validator=_Validator(),
        engine_factory=lambda config: _Engine(),
    )
    running: list[bool] = []

    class _ObservedReady(threading.Event):
        def set(self) -> None:
            loop: asyncio.AbstractEventLoop | None = service._loop
            running.append(loop is not None and loop.is_running())
            super().set()

    monkeypatch.setattr(service, "_loop_ready", _ObservedReady())
    with service:
        result = service.synthesize(_batch(), callbacks=_Progress())

    assert result.status is SpeechBatchStatus.COMPLETED
    assert running == [True]


def test_multichunk_local_failure_does_not_invent_retry(tmp_path: Path) -> None:
    engine = _Engine()
    long_text = " ".join(["długi"] * 40)
    batch = SpeechBatch(
        scope_id="episode-long",
        batch_rank=0,
        requests=(SpeechRequest(request_id="line-long", text=long_text, request_rank=0),),
    )
    with TtsService(
        _config(),
        resume_root=tmp_path,
        validator=_Validator(),
        engine_factory=lambda config: engine,
    ) as service:
        result = service.synthesize(batch, callbacks=_Progress())

    assert result.status is SpeechBatchStatus.FAILED
    assert result.requests[0].retries == 0
    assert result.stats.retries == 0


def _recovery_batch(*, changed_text: bool = False) -> SpeechBatch:
    return SpeechBatch(
        scope_id="process-recovery",
        batch_rank=0,
        requests=(
            SpeechRequest("line-1", "Changed line." if changed_text else "First line.", 0),
            SpeechRequest("line-2", "Second line.", 1),
        ),
    )


def _resume_in_new_process(root: Path, cache_state: str) -> None:
    engine: _Engine = _Engine()
    validator: _Validator = _Validator()
    with TtsService(
        replace(_config(), max_concurrency=1, queue_capacity=1),
        resume_root=root,
        validator=validator,
        engine_factory=lambda config: engine,
    ) as service:
        result: SpeechBatchResult = service.synthesize(
            _recovery_batch(changed_text=cache_state == "stale_text"),
            callbacks=_Progress(),
        )

    assert result.status is SpeechBatchStatus.COMPLETED
    assert all(
        item.speech_clip is not None and item.speech_clip.path.read_bytes() == b"valid" for item in result.requests
    )
    sys.stdout.write(
        json.dumps(
            {
                "pid": os.getpid(),
                "statuses": [item.status.value for item in result.requests],
                "provider_calls": engine.calls,
                "validations": len(validator.calls),
            },
        ),
    )


@pytest.mark.integration
@pytest.mark.parametrize("cache_state", ["valid", "truncated", "stale_text"])
def test_partial_cancelled_batch_recovers_in_new_process(tmp_path: Path, cache_state: str) -> None:
    class _InterruptedEngine(_Engine):
        def __init__(self) -> None:
            super().__init__()
            self.started: threading.Event = threading.Event()
            self.partial_path: Path | None = None

        async def synthesize(
            self,
            request: SynthesisRequest,
            *,
            cancel: CancellationToken,
        ) -> EngineClipResult:
            if request.text != "Second line.":
                return await super().synthesize(request, cancel=cancel)
            self.partial_path = request.destination
            request.destination.write_bytes(b"partial")
            self.started.set()
            await cancel.wait()
            raise TtsCancelledError("cancelled during provider output")

    engine: _InterruptedEngine = _InterruptedEngine()
    with (
        TtsService(
            replace(_config(), max_concurrency=1, queue_capacity=1),
            resume_root=tmp_path,
            validator=_Validator(),
            engine_factory=lambda config: engine,
        ) as service,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        synthesis: Future[SpeechBatchResult] = pool.submit(
            service.synthesize,
            _recovery_batch(),
            callbacks=_Progress(),
        )
        try:
            assert engine.started.wait(timeout=_HANG_GUARD_S)
        finally:
            service.cancel()
        partial: SpeechBatchResult = synthesis.result(timeout=_HANG_GUARD_S)

    assert partial.status is SpeechBatchStatus.PARTIAL
    assert [item.status for item in partial.requests] == [SynthesisStatus.SYNTHESIZED, SynthesisStatus.CANCELLED]
    assert engine.partial_path is not None
    assert not engine.partial_path.exists()
    cached: SpeechClip | None = partial.requests[0].speech_clip
    assert cached is not None
    original_bytes: bytes = cached.path.read_bytes()
    manifest: Path = tmp_path / "process-recovery" / "tts" / "manifest.json"
    assert len(json.loads(manifest.read_text(encoding="utf-8"))["entries"]) == 1
    if cache_state == "truncated":
        cached.path.write_bytes(b"va")

    script: str = (
        "import runpy, sys; from pathlib import Path; "
        "runpy.run_path(sys.argv[1])['_resume_in_new_process'](Path(sys.argv[2]), sys.argv[3])"
    )
    completed: subprocess.CompletedProcess[str] = subprocess.run(  # noqa: S603
        [sys.executable, "-c", script, str(Path(__file__).resolve()), str(tmp_path), cache_state],
        cwd=Path(__file__).resolve().parents[3],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    recovered: dict[str, object] = json.loads(completed.stdout)
    expected_first: SynthesisStatus = (
        SynthesisStatus.RESUME_HIT if cache_state == "valid" else SynthesisStatus.SYNTHESIZED
    )
    expected_calls: int = 1 if cache_state == "valid" else 2
    assert recovered["pid"] != os.getpid()
    assert recovered["statuses"] == [expected_first.value, SynthesisStatus.SYNTHESIZED.value]
    assert recovered["provider_calls"] == expected_calls
    assert recovered["validations"] == expected_calls
    assert cached.path.read_bytes() == original_bytes
