from __future__ import annotations

import asyncio
import threading
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from conftest import HANG_GUARD_S
from loguru import logger as loguru_logger

from anishift.errors import ErrorCode, ErrorContext
from anishift.services.tts import (
    AudioFormat,
    AvailabilityProbeKind,
    AvailabilitySource,
    AvailabilityStatus,
    CancellationToken,
    EngineAvailability,
    EngineCapabilities,
    EngineClipResult,
    EngineLocality,
    SynthesisProfile,
    SynthesisRequest,
    TtsCancellation,
    TtsClipValidationError,
    TtsConfig,
    TtsError,
    TtsQuotaError,
    TtsRateLimitError,
    VoiceInfo,
)
from anishift.services.tts.scheduler import TtsScheduler

if TYPE_CHECKING:
    from loguru import Message


def test_cancellation_wakes_many_waiters_from_another_thread() -> None:
    async def scenario() -> None:
        token = TtsCancellation()
        waiters = [asyncio.create_task(token.wait()) for _ in range(1_000)]
        await asyncio.sleep(0)
        thread = threading.Thread(target=token.cancel)
        thread.start()
        thread.join()
        await asyncio.wait_for(asyncio.gather(*waiters), timeout=HANG_GUARD_S)
        await asyncio.wait_for(token.wait(), timeout=HANG_GUARD_S)

    asyncio.run(scenario())


class _Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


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
        max_text_chars=None,
        max_text_bytes=None,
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
        self.calls: defaultdict[str, int] = defaultdict(int)
        self.started: asyncio.Queue[str] = asyncio.Queue()
        self.release: dict[str, asyncio.Event] = {}
        self.fail_once: set[str] = set()
        self.active = 0
        self.peak = 0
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
        del cancel
        text = request.text
        self.calls[text] += 1
        self.active += 1
        self.peak = max(self.peak, self.active)
        await self.started.put(text)
        gate = self.release.get(text)
        if gate is not None:
            await gate.wait()
        self.active -= 1
        if text in self.fail_once and self.calls[text] == 1:
            raise TtsRateLimitError("limited")
        request.destination.write_bytes(b"valid")
        return EngineClipResult(
            request_id=request.request_id,
            path=request.destination,
            format=AudioFormat.MP3,
            engine_id=self.engine_id,
            provider_model_id="fake-model",
            voice_id="fake-voice",
            request_time_ms=1.0,
        )

    async def close(self) -> None:
        self.closed += 1


def _config(*, concurrency: int = 2, retries: int = 3) -> TtsConfig:
    return TtsConfig(
        engine_id="fake",
        provider_model_id="fake-model",
        voice_id="fake-voice",
        max_concurrency=concurrency,
        queue_capacity=4,
        max_retries=retries,
        request_timeout_s=30.0,
        shutdown_deadline_s=1.0,
    )


def _call(
    engine: _Engine,
    tmp_path: Path,
    text: str,
    cancel: CancellationToken,
) -> Callable[[int], Awaitable[EngineClipResult]]:
    async def call(attempt: int) -> EngineClipResult:
        request = SynthesisRequest(
            request_id=f"{text}-{attempt}",
            text=text,
            voice_id="fake-voice",
            provider_model_id="fake-model",
            native_rate=None,
            native_volume=None,
            native_pitch=None,
            options={},
            destination=tmp_path / f"{text}-{attempt}.mp3",
            deadline_s=30.0,
        )
        return await engine.synthesize(request, cancel=cancel)

    return call


async def _accept(result: EngineClipResult) -> EngineClipResult:
    return result


def test_scheduler_enforces_one_global_concurrency_limit(tmp_path: Path) -> None:
    async def scenario() -> None:
        engine = _Engine()
        token = TtsCancellation()
        for text in ("one", "two", "three"):
            engine.release[text] = asyncio.Event()
        scheduler = TtsScheduler(locality=engine.capabilities.locality, config=_config(concurrency=2))
        tasks = [
            asyncio.create_task(
                scheduler.submit(
                    _call(engine, tmp_path, text, token),
                    batch_rank=index,
                    request_rank=0,
                    cancel=token,
                    accept_result=_accept,
                )
            )
            for index, text in enumerate(("one", "two", "three"))
        ]
        first = await engine.started.get()
        second = await engine.started.get()
        assert {first, second} == {"one", "two"}
        assert engine.peak == 2
        assert engine.started.empty()
        engine.release[first].set()
        third = await engine.started.get()
        assert third == "three"
        engine.release[second].set()
        engine.release[third].set()
        await asyncio.gather(*tasks)
        await scheduler.close()

    asyncio.run(scenario())


def test_scheduler_reuses_provider_slot_while_previous_result_is_accepted(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        engine = _Engine()
        token = TtsCancellation()
        acceptance_started = asyncio.Event()
        release_acceptance = asyncio.Event()

        async def delayed_accept(result: EngineClipResult) -> EngineClipResult:
            acceptance_started.set()
            await release_acceptance.wait()
            return result

        scheduler = TtsScheduler(locality=engine.capabilities.locality, config=_config(concurrency=1))
        first = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "first", token),
                batch_rank=0,
                request_rank=0,
                cancel=token,
                accept_result=delayed_accept,
            )
        )
        assert await engine.started.get() == "first"
        await acceptance_started.wait()
        second = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "second", token),
                batch_rank=1,
                request_rank=0,
                cancel=token,
                accept_result=_accept,
            )
        )

        assert await asyncio.wait_for(engine.started.get(), timeout=HANG_GUARD_S) == "second"
        assert not first.done()
        assert engine.peak == 1
        release_acceptance.set()
        await asyncio.gather(first, second)
        await scheduler.close()

    asyncio.run(scenario())


def test_scheduler_can_delegate_timeout_to_engine(tmp_path: Path) -> None:
    async def scenario() -> None:
        engine = _Engine()
        engine.release["vpn"] = asyncio.Event()
        config = replace(
            _config(concurrency=1, retries=0),
            request_timeout_s=0.01,
            scheduler_timeout_enabled=False,
        )
        token = TtsCancellation()
        scheduler = TtsScheduler(locality=engine.capabilities.locality, config=config)
        task = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "vpn", token),
                batch_rank=0,
                request_rank=0,
                cancel=token,
                accept_result=_accept,
            )
        )

        assert await engine.started.get() == "vpn"
        await asyncio.sleep(0.03)
        assert not task.done()
        engine.release["vpn"].set()
        result = await task

        assert result.error is None
        assert result.attempts == 1
        await scheduler.close()

    asyncio.run(scenario())


def test_scheduler_enforces_composed_timeout_by_default(tmp_path: Path) -> None:
    async def scenario() -> None:
        engine = _Engine()
        engine.release["timeout"] = asyncio.Event()
        config = replace(
            _config(concurrency=1, retries=0),
            request_timeout_s=0.01,
        )
        token = TtsCancellation()
        scheduler = TtsScheduler(locality=engine.capabilities.locality, config=config)

        result = await scheduler.submit(
            _call(engine, tmp_path, "timeout", token),
            batch_rank=0,
            request_rank=0,
            cancel=token,
            accept_result=_accept,
        )

        assert result.error is not None
        assert result.error.context.code.value == "TTS_TIMEOUT"
        assert result.attempts == 1
        await scheduler.close()

    asyncio.run(scenario())


def test_acceptance_failure_retries_through_scheduler(tmp_path: Path) -> None:
    async def scenario() -> None:
        clock = _Clock()
        engine = _Engine()
        token = TtsCancellation()
        acceptance_calls = 0
        first_acceptance = asyncio.Event()

        async def accept_once(result: EngineClipResult) -> EngineClipResult:
            nonlocal acceptance_calls
            acceptance_calls += 1
            if acceptance_calls == 1:
                first_acceptance.set()
                raise TtsRateLimitError("invalid provider clip")
            return result

        scheduler = TtsScheduler(
            locality=engine.capabilities.locality,
            config=_config(concurrency=1),
            clock=clock,
        )
        task = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "retry-accept", token),
                batch_rank=0,
                request_rank=0,
                cancel=token,
                accept_result=accept_once,
            )
        )
        assert await engine.started.get() == "retry-accept"
        await first_acceptance.wait()
        clock.advance(15.0)
        await scheduler.wake()
        assert await engine.started.get() == "retry-accept"

        result = await task

        assert result.error is None
        assert result.attempts == 2
        assert acceptance_calls == 2
        await scheduler.close()

    asyncio.run(scenario())


def test_cancelled_result_cannot_finish_after_acceptance(tmp_path: Path) -> None:
    async def scenario() -> None:
        engine = _Engine()
        token = TtsCancellation()
        acceptance_started = asyncio.Event()
        release_acceptance = asyncio.Event()

        async def delayed_accept(result: EngineClipResult) -> EngineClipResult:
            acceptance_started.set()
            await release_acceptance.wait()
            return result

        scheduler = TtsScheduler(locality=engine.capabilities.locality, config=_config(concurrency=1))
        task = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "cancel-accept", token),
                batch_rank=0,
                request_rank=0,
                cancel=token,
                accept_result=delayed_accept,
            )
        )
        assert await engine.started.get() == "cancel-accept"
        await acceptance_started.wait()
        token.cancel()
        release_acceptance.set()

        result = await task

        assert result.result is None
        assert result.error is not None
        assert result.error.context.code.value == "CANCELLED"
        await scheduler.close()

    asyncio.run(scenario())


def test_retry_backoff_releases_slot_and_ready_retry_has_priority(tmp_path: Path) -> None:
    async def scenario() -> None:
        clock = _Clock()
        engine = _Engine()
        engine.fail_once.add("retry")
        token = TtsCancellation()
        scheduler = TtsScheduler(
            locality=engine.capabilities.locality,
            config=_config(concurrency=1),
            clock=clock,
        )
        retry_task = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "retry", token),
                batch_rank=0,
                request_rank=0,
                cancel=token,
                accept_result=_accept,
            )
        )
        assert await engine.started.get() == "retry"
        new_task = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "new", token),
                batch_rank=1,
                request_rank=0,
                cancel=token,
                accept_result=_accept,
            )
        )
        assert await engine.started.get() == "new"
        clock.advance(15.0)
        await scheduler.wake()
        assert await engine.started.get() == "retry"
        retry_result, new_result = await asyncio.gather(retry_task, new_task)
        assert retry_result.attempts == 2
        assert new_result.attempts == 1
        assert engine.calls["retry"] == 2
        await scheduler.close()

    asyncio.run(scenario())


def test_scheduler_uses_composed_retry_backoff(tmp_path: Path) -> None:
    async def scenario() -> None:
        clock = _Clock()
        engine = _Engine()
        engine.fail_once.add("retry")
        token = TtsCancellation()
        scheduler = TtsScheduler(
            locality=engine.capabilities.locality,
            config=replace(
                _config(concurrency=1),
                retry_backoff_seconds=(5.0, 10.0, 15.0),
            ),
            clock=clock,
        )
        task = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "retry", token),
                batch_rank=0,
                request_rank=0,
                cancel=token,
                accept_result=_accept,
            )
        )

        assert await engine.started.get() == "retry"
        clock.advance(5.0)
        await scheduler.wake()
        assert await engine.started.get() == "retry"
        result = await task

        assert result.attempts == 2
        await scheduler.close()

    asyncio.run(scenario())


def test_system_engine_retries_immediately_and_reports_retry(tmp_path: Path) -> None:
    class _SystemEngine(_Engine):
        capabilities = replace(
            _Engine.capabilities,
            locality=EngineLocality.SYSTEM,
        )

    async def scenario() -> None:
        clock = _Clock()
        engine = _SystemEngine()
        engine.fail_once.add("retry")
        retries: list[tuple[int, int, float, str]] = []

        async def on_retry(
            retry_number: int,
            max_retries: int,
            delay_s: float,
            error: TtsError,
        ) -> None:
            retries.append(
                (
                    retry_number,
                    max_retries,
                    delay_s,
                    error.context.code.value,
                ),
            )

        token = TtsCancellation()
        scheduler = TtsScheduler(
            locality=engine.capabilities.locality,
            config=_config(concurrency=1),
            clock=clock,
        )
        task = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "retry", token),
                batch_rank=0,
                request_rank=0,
                cancel=token,
                accept_result=_accept,
                on_retry=on_retry,
            ),
        )

        assert await engine.started.get() == "retry"
        assert await asyncio.wait_for(engine.started.get(), timeout=HANG_GUARD_S) == "retry"
        result = await task

        assert result.attempts == 2
        assert result.error is None
        assert retries == [(1, 3, 0.0, "TTS_RATE_LIMITED")]
        await scheduler.close()

    asyncio.run(scenario())


def test_max_retries_means_initial_attempt_plus_retries(tmp_path: Path) -> None:
    class _AlwaysLimited(_Engine):
        async def synthesize(
            self,
            request: SynthesisRequest,
            *,
            cancel: CancellationToken,
        ) -> EngineClipResult:
            del cancel
            self.calls[request.text] += 1
            await self.started.put(request.text)
            raise TtsRateLimitError("limited", retry_after_s=20.0)

    async def scenario() -> None:
        clock = _Clock()
        engine = _AlwaysLimited()
        token = TtsCancellation()
        scheduler = TtsScheduler(locality=engine.capabilities.locality, config=_config(concurrency=1), clock=clock)
        task = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "limited", token),
                batch_rank=0,
                request_rank=0,
                cancel=token,
                accept_result=_accept,
            )
        )
        for delay in (20.0, 30.0, 60.0):
            assert await engine.started.get() == "limited"
            clock.advance(delay)
            await scheduler.wake()
        assert await engine.started.get() == "limited"
        result = await task
        assert result.attempts == 4
        assert isinstance(result.error, TtsRateLimitError)
        await scheduler.close()

    asyncio.run(scenario())


def test_cancel_resolves_delayed_retry_without_advancing_clock(tmp_path: Path) -> None:
    async def scenario() -> None:
        clock = _Clock()
        engine = _Engine()
        engine.fail_once.add("cancelled")
        token = TtsCancellation()
        scheduler = TtsScheduler(locality=engine.capabilities.locality, config=_config(concurrency=1), clock=clock)
        task = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "cancelled", token),
                batch_rank=0,
                request_rank=0,
                cancel=token,
                accept_result=_accept,
            )
        )
        assert await engine.started.get() == "cancelled"
        token.cancel()
        await scheduler.cancel_pending()
        result = await task
        assert result.attempts == 1
        assert result.error is not None
        assert result.error.context.code.value == "CANCELLED"
        await scheduler.close()

    asyncio.run(scenario())


def test_cancel_while_a_retry_is_being_scheduled_ends_without_waiting_for_its_delay(tmp_path: Path) -> None:
    async def scenario() -> None:
        clock = _Clock()
        engine = _Engine()
        engine.fail_once.add("closing")
        token = TtsCancellation()
        scheduler = TtsScheduler(locality=engine.capabilities.locality, config=_config(concurrency=1), clock=clock)

        async def on_retry(attempt: int, maximum: int, delay: float, error: TtsError) -> None:
            del attempt, maximum, delay, error
            token.cancel()
            await scheduler.cancel_pending()

        result = await asyncio.wait_for(
            scheduler.submit(
                _call(engine, tmp_path, "closing", token),
                batch_rank=0,
                request_rank=0,
                cancel=token,
                accept_result=_accept,
                on_retry=on_retry,
            ),
            timeout=1.0,
        )

        assert result.attempts == 1
        assert result.error is not None
        assert result.error.context.code is ErrorCode.CANCELLED
        assert engine.calls["closing"] == 1
        await scheduler.close()

    asyncio.run(scenario())


def test_a_failure_after_cancellation_schedules_no_retry(tmp_path: Path) -> None:
    token = TtsCancellation()

    class _FailsAfterCancel(_Engine):
        async def synthesize(
            self,
            request: SynthesisRequest,
            *,
            cancel: CancellationToken,
        ) -> EngineClipResult:
            del cancel
            self.calls[request.text] += 1
            token.cancel()
            raise TtsRateLimitError("limited", retry_after_s=600.0)

    async def scenario() -> None:
        clock = _Clock()
        engine = _FailsAfterCancel()
        scheduler = TtsScheduler(locality=engine.capabilities.locality, config=_config(concurrency=1), clock=clock)
        retries: list[int] = []

        async def on_retry(attempt: int, maximum: int, delay: float, error: TtsError) -> None:
            del maximum, delay, error
            retries.append(attempt)

        result = await asyncio.wait_for(
            scheduler.submit(
                _call(engine, tmp_path, "late", token),
                batch_rank=0,
                request_rank=0,
                cancel=token,
                accept_result=_accept,
                on_retry=on_retry,
            ),
            timeout=1.0,
        )

        assert result.attempts == 1
        assert result.error is not None
        assert result.error.context.code is ErrorCode.CANCELLED
        assert retries == []
        await scheduler.close()

    asyncio.run(scenario())


def test_older_ready_retry_precedes_lower_rank_retry(tmp_path: Path) -> None:
    class _DifferentDelays(_Engine):
        async def synthesize(
            self,
            request: SynthesisRequest,
            *,
            cancel: CancellationToken,
        ) -> EngineClipResult:
            self.calls[request.text] += 1
            await self.started.put(request.text)
            if self.calls[request.text] == 1:
                delay = 15.0 if request.text == "older" else 30.0
                raise TtsRateLimitError("limited", retry_after_s=delay)
            del cancel
            request.destination.write_bytes(b"valid")
            return EngineClipResult(
                request_id=request.request_id,
                path=request.destination,
                format=AudioFormat.MP3,
                engine_id=self.engine_id,
                provider_model_id="fake-model",
                voice_id="fake-voice",
                request_time_ms=1.0,
            )

    async def scenario() -> None:
        clock = _Clock()
        engine = _DifferentDelays()
        scheduler = TtsScheduler(locality=engine.capabilities.locality, config=_config(concurrency=1), clock=clock)
        token = TtsCancellation()
        older = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "older", token),
                batch_rank=9,
                request_rank=0,
                cancel=token,
                accept_result=_accept,
            )
        )
        assert await engine.started.get() == "older"
        newer = asyncio.create_task(
            scheduler.submit(
                _call(engine, tmp_path, "newer", token),
                batch_rank=0,
                request_rank=0,
                cancel=token,
                accept_result=_accept,
            )
        )
        assert await engine.started.get() == "newer"
        clock.advance(30.0)
        await scheduler.wake()
        assert await engine.started.get() == "older"
        assert await engine.started.get() == "newer"
        await asyncio.gather(older, newer)
        await scheduler.close()

    asyncio.run(scenario())


def test_scheduler_quota_error_opens_circuit_for_later_work(tmp_path: Path) -> None:
    class _NoCredits(_Engine):
        async def synthesize(
            self,
            request: SynthesisRequest,
            *,
            cancel: CancellationToken,
        ) -> EngineClipResult:
            del cancel
            self.calls[request.text] += 1
            raise TtsQuotaError("no credits")

    async def scenario() -> None:
        engine = _NoCredits()
        token = TtsCancellation()
        scheduler = TtsScheduler(locality=engine.capabilities.locality, config=_config(concurrency=1))
        first = await scheduler.submit(
            _call(engine, tmp_path, "quota", token),
            batch_rank=0,
            request_rank=0,
            cancel=token,
            accept_result=_accept,
        )
        later = await scheduler.submit(
            _call(engine, tmp_path, "later", token),
            batch_rank=0,
            request_rank=1,
            cancel=token,
            accept_result=_accept,
        )

        assert isinstance(first.error, TtsQuotaError)
        assert first.attempts == 1
        assert later.error is first.error
        assert engine.calls["later"] == 0
        await scheduler.close()

    asyncio.run(scenario())


def test_retry_warning_and_final_error_log_message_and_numeric_details_only(tmp_path: Path) -> None:
    async def reject(result: EngineClipResult) -> EngineClipResult:
        del result
        context = ErrorContext(
            code=ErrorCode.TTS_CLIP_INVALID,
            message="ElevenReader line text mismatch",
            details={"line": 336, "request_id": "Tajny tekst"},
        )
        raise TtsClipValidationError(context=context)

    async def scenario() -> None:
        engine = _Engine()
        token = TtsCancellation()
        scheduler = TtsScheduler(locality=EngineLocality.SYSTEM, config=_config(concurrency=1, retries=1))
        result = await scheduler.submit(
            _call(engine, tmp_path, "clip", token),
            batch_rank=0,
            request_rank=0,
            cancel=token,
            accept_result=reject,
        )
        assert isinstance(result.error, TtsClipValidationError)
        await scheduler.close()

    captured: list[Message] = []
    handler_id: int = loguru_logger.add(captured.append, format="{level} {message} {extra}", level="DEBUG")
    try:
        asyncio.run(scenario())
    finally:
        loguru_logger.remove(handler_id)

    records: list[str] = [str(message) for message in captured if "TTS_CLIP_INVALID" in str(message)]
    assert [record.split()[0] for record in records] == ["WARNING", "ERROR"]
    assert all("ElevenReader line text mismatch" in record for record in records)
    assert all("'line': 336" in record for record in records)
    assert not any("Tajny tekst" in record for record in records)
