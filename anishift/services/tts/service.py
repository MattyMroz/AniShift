"""Synchronous facade over one run-scoped asynchronous TTS runtime."""

from __future__ import annotations

import asyncio
import concurrent.futures
import glob
import itertools
import json
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Never, Self

from anishift.errors import ErrorCode, ErrorContext
from anishift.services.tts.artifacts import atomic_json_snapshot
from anishift.services.tts.cancellation import TtsCancellation
from anishift.services.tts.chunking import chunk_speech_text
from anishift.services.tts.engines import create_engine
from anishift.services.tts.errors import (
    TtsCancelledError,
    TtsClipValidationError,
    TtsConfigError,
    TtsError,
    TtsInputError,
    TtsRecordingSplitError,
    TtsUnsupportedError,
)
from anishift.services.tts.fingerprint import SynthesisIdentity, artifact_key, synthesis_fingerprint
from anishift.services.tts.protocols import DocumentTtsEngine
from anishift.services.tts.resume import (
    CachedTtsClip,
    TtsResumeRepository,
    ValidatedClipReceipt,
)
from anishift.services.tts.scheduler import ScheduledSynthesis, TtsScheduler
from anishift.services.tts.types import (
    ClipExpectation,
    ClipSpan,
    DocumentPart,
    DocumentSynthesisRequest,
    EngineDocumentResult,
    PartTiming,
    SpeechBatch,
    SpeechBatchProgress,
    SpeechBatchResult,
    SpeechBatchStats,
    SpeechBatchStatus,
    SpeechClip,
    SpeechRequest,
    SpeechRequestProgress,
    SpeechRetryProgress,
    SynthesisRequest,
    SynthesisStatus,
    SynthesizedRequest,
)
from anishift.services.tts.validation import is_speech_text, validate_speech_batch
from anishift.text.boundaries import ends_sentence
from anishift.utils.logger import get_logger
from anishift.utils.mp3_frames import iter_frames
from anishift.utils.timer import Timer

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from anishift.services.tts.config import TtsConfig
    from anishift.services.tts.fingerprint import SynthesisProfile
    from anishift.services.tts.protocols import (
        ClipAssembler,
        ClipSplitter,
        ClipValidator,
        TtsEngine,
        TtsProgressSink,
    )
    from anishift.services.tts.types import AudioFormat, EngineClipResult, SplitResult

logger = get_logger(__name__)

__all__ = ["TtsService"]

type TtsEngineFactory = Callable[[TtsConfig], TtsEngine]
"""Lazy engine constructor used by the run-scoped facade."""


@dataclass(frozen=True, slots=True)
class _RequestExecution:
    result: SynthesizedRequest
    provider_calls: int
    request_time_ms: float
    failure: ErrorContext | None = None


@dataclass(frozen=True, slots=True)
class _AttemptContext:
    config: TtsConfig
    repository: TtsResumeRepository
    expectation: ClipExpectation
    engine_id: str
    provider_model_id: str
    resolved_voice_id: str


@dataclass(frozen=True, slots=True)
class _MissingContext:
    batch: SpeechBatch
    request: SpeechRequest
    chunks: tuple[str, ...]
    identity: SynthesisIdentity
    expectation: ClipExpectation
    repository: TtsResumeRepository
    engine: TtsEngine
    scheduler: TtsScheduler


@dataclass(frozen=True, slots=True)
class _ProgressContext:
    callbacks: TtsProgressSink
    on_provider_response: Callable[[str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class _DocumentContext:
    batch: SpeechBatch
    engine: DocumentTtsEngine
    splitter: ClipSplitter
    scheduler: TtsScheduler
    progress: _DocumentProgress


class _ProviderAttempt:
    """Create isolated temp destinations and validate every provider attempt."""

    __slots__ = (
        "_config",
        "_current_path",
        "_current_request_id",
        "_engine_id",
        "_expectation",
        "_part_index",
        "_paths",
        "_provider_model_id",
        "_receipt",
        "_repository",
        "_request",
        "_resolved_voice_id",
        "_text",
    )

    def __init__(
        self,
        *,
        context: _AttemptContext,
        request: SpeechRequest,
        text: str,
        part_index: int,
    ) -> None:
        """Store immutable request data and an attempt-local path registry."""
        self._config: TtsConfig = context.config
        self._request: SpeechRequest = request
        self._text: str = text
        self._part_index: int = part_index
        self._repository: TtsResumeRepository = context.repository
        self._expectation: ClipExpectation = context.expectation
        self._engine_id: str = context.engine_id
        self._provider_model_id: str = context.provider_model_id
        self._resolved_voice_id: str = context.resolved_voice_id
        self._receipt: ValidatedClipReceipt | None = None
        self._paths: set[Path] = set()
        self._current_path: Path | None = None
        self._current_request_id: str = ""

    @property
    def paths(self) -> tuple[Path, ...]:
        """Return every destination reserved across retries."""
        return tuple(self._paths)

    def receipt_for(self, path: Path) -> ValidatedClipReceipt | None:
        """Return the trusted receipt only when it belongs to the accepted path."""
        receipt: ValidatedClipReceipt | None = self._receipt
        if receipt is None or receipt.path != path:
            return None
        return receipt

    def request_for_attempt(self, attempt: int) -> SynthesisRequest:
        """Build one request with a destination unique to this payload attempt."""
        destination: Path = self._repository.temporary_clip_path(clip_format=self._expectation.format)
        self._paths.add(destination)
        request_id: str = f"{self._request.request_id}:part:{self._part_index}:attempt:{attempt}"
        self._current_path = destination
        self._current_request_id = request_id
        return SynthesisRequest(
            request_id=request_id,
            text=self._text,
            voice_id=self._config.voice_id,
            provider_model_id=self._config.provider_model_id,
            native_rate=self._config.native_rate,
            native_volume=self._config.native_volume,
            native_pitch=self._config.native_pitch,
            options=self._config.engine_options,
            destination=destination,
            deadline_s=self._config.request_timeout_s,
        )

    async def accept_result(self, result: EngineClipResult) -> EngineClipResult:
        """Decode-check a provider result before the scheduler accepts success."""
        if (
            result.path != self._current_path
            or result.request_id != self._current_request_id
            or result.format is not self._expectation.format
            or result.engine_id != self._engine_id
            or result.provider_model_id != self._provider_model_id
            or result.voice_id != self._resolved_voice_id
        ):
            raise _unowned_clip_error()
        receipt = await asyncio.to_thread(
            self._repository.validate_temporary_clip,
            result.path,
            self._expectation,
        )
        if receipt is None or receipt.validation.format is not self._expectation.format:
            result.path.unlink(missing_ok=True)
            raise _invalid_audio_error()
        self._receipt = receipt
        return result


@dataclass(frozen=True, slots=True)
class _DocumentLine:
    index: int
    request: SpeechRequest
    identity: SynthesisIdentity

    @property
    def part(self) -> DocumentPart:
        """Return the document part read for this line."""
        return DocumentPart(request_id=self.request.request_id, text=self.request.text)


class _DocumentProgress:
    """Report document-path progress in completion order for one batch."""

    __slots__ = ("_batch", "_callbacks", "_cancel", "_finished", "_generation", "_required_total")

    def __init__(
        self,
        batch: SpeechBatch,
        callbacks: TtsProgressSink,
        *,
        cancel: TtsCancellation,
        generation: int,
    ) -> None:
        """Store the observer and an empty completion log."""
        self._batch: SpeechBatch = batch
        self._callbacks: TtsProgressSink = callbacks
        self._cancel: TtsCancellation = cancel
        self._generation: int = generation
        self._required_total: int = sum(is_speech_text(request.text) for request in batch.requests)
        self._finished: list[tuple[int, _RequestExecution]] = []

    @property
    def callbacks(self) -> TtsProgressSink:
        """Return the observer of this batch."""
        return self._callbacks

    @property
    def executions(self) -> tuple[_RequestExecution, ...]:
        """Return finished executions in batch order."""
        return tuple(execution for _, execution in sorted(self._finished, key=lambda item: item[0]))

    def document_observer(self, document_lines: int) -> Callable[[int, int], Awaitable[None]]:
        """Return the engine progress callback of one document."""

        async def observe(received: int, total: int) -> None:
            await self.report_received(document_lines, received, total)

        return observe

    async def record(self, index: int, execution: _RequestExecution) -> None:
        """Store one terminal execution and notify observers."""
        self._finished.append((index, execution))
        snapshot: tuple[_RequestExecution, ...] = tuple(item for _, item in self._finished)
        await _notify_execution(
            self._callbacks,
            self._batch.scope_id,
            execution,
            len(snapshot),
            len(self._batch.requests),
            self._required_total,
            snapshot,
            received_required=self._committed(),
            cancel=self._cancel,
            generation=self._generation,
        )

    async def report_received(self, document_lines: int, received: int, total: int) -> None:
        """Project received document characters onto the required request count."""
        in_document: int = min(document_lines, received * document_lines // total) if total > 0 else 0
        committed: int = self._committed()
        await _notify_batch(
            self._callbacks,
            SpeechBatchProgress(
                scope_id=self._batch.scope_id,
                completed_requests=len(self._finished),
                total_requests=len(self._batch.requests),
                committed_required_requests=committed,
                total_required_requests=self._required_total,
                status=SpeechBatchStatus.PARTIAL,
                received_required_requests=min(self._required_total, committed + in_document),
            ),
            cancel=self._cancel,
            generation=self._generation,
        )

    def _committed(self) -> int:
        return sum(
            execution.result.status in {SynthesisStatus.SYNTHESIZED, SynthesisStatus.RESUME_HIT}
            for _, execution in self._finished
        )


class _DocumentAttempt:
    """Own the recording and split clips of one document, keeping only the current attempt's files."""

    __slots__ = (
        "_cancel",
        "_config",
        "_document_id",
        "_engine",
        "_expectation",
        "_incomplete",
        "_incomplete_cause",
        "_kept",
        "_lines",
        "_paths",
        "_progress",
        "_receipts",
        "_recording",
        "_recording_format",
        "_repository",
        "_splitter",
        "_unspoken",
    )

    def __init__(  # noqa: PLR0913 - one attempt binds every collaborator of a document
        self,
        *,
        document_id: str,
        lines: tuple[_DocumentLine, ...],
        engine: DocumentTtsEngine,
        splitter: ClipSplitter,
        repository: TtsResumeRepository,
        config: TtsConfig,
        cancel: TtsCancellation,
        progress: Callable[[int, int], Awaitable[None]],
    ) -> None:
        """Store immutable document data and an attempt-local path registry."""
        self._document_id: str = document_id
        self._lines: tuple[_DocumentLine, ...] = lines
        self._engine: DocumentTtsEngine = engine
        self._splitter: ClipSplitter = splitter
        self._repository: TtsResumeRepository = repository
        self._config: TtsConfig = config
        self._cancel: TtsCancellation = cancel
        self._progress: Callable[[int, int], Awaitable[None]] = progress
        self._expectation: ClipExpectation = ClipExpectation(format=engine.synthesis_profile.provider_source_format)
        self._recording_format: AudioFormat = engine.capabilities.native_output_formats[0]
        self._paths: set[Path] = set()
        self._recording: Path | None = None
        self._receipts: dict[str, ValidatedClipReceipt] = {}
        self._unspoken: frozenset[str] = frozenset()
        self._incomplete: frozenset[str] = frozenset()
        self._incomplete_cause: ErrorContext | None = None
        key: str = artifact_key("document", "\0".join(synthesis_fingerprint(line.identity) for line in lines))
        self._kept: tuple[Path, Path] = repository.kept_document_paths(key, self._recording_format)

    @property
    def lines(self) -> tuple[_DocumentLine, ...]:
        """Return the document lines in reading order."""
        return self._lines

    @property
    def expectation(self) -> ClipExpectation:
        """Return the format expected of every split clip."""
        return self._expectation

    @property
    def unspoken(self) -> frozenset[str]:
        """Return the request ids of the accepted recording's lines the engine did not speak."""
        return self._unspoken

    @property
    def incomplete(self) -> frozenset[str]:
        """Return the request ids of lines that still miss words after the engine read them again."""
        return self._incomplete

    @property
    def incomplete_error(self) -> TtsError:
        """Return the failure of an incomplete line: what stopped the engine's redo, or the words left unread."""
        if self._incomplete_cause is not None:
            return TtsError(context=self._incomplete_cause)
        return _incomplete_line_error()

    def receipt_for(self, request_id: str) -> ValidatedClipReceipt | None:
        """Return the accepted clip receipt of one document line."""
        return self._receipts.get(request_id)

    def discard(self) -> None:
        """Delete the attempt's recording, clips and every file the engine wrote under the recording's name."""
        _discard_paths(tuple(self._paths))
        recording: Path | None = self._recording
        if recording is None:
            return
        name: str = recording.name.removesuffix(f".{self._recording_format.value}.tmp")
        _discard_paths(tuple(recording.parent.glob(f"{glob.escape(name)}.*")))

    async def call(self, attempt: int) -> EngineDocumentResult:
        """Discard the previous attempt's files, then return the kept recording or record the document anew."""
        del attempt
        self.discard()
        self._paths.clear()
        self._receipts = {}
        self._unspoken = frozenset()
        self._incomplete = frozenset()
        self._incomplete_cause = None
        kept: EngineDocumentResult | None = await asyncio.to_thread(self._kept_result)
        if kept is not None:
            logger.info("TTS document cuts its kept recording instead of recording it again", lines=len(self._lines))
            self._recording = kept.recording
            return kept
        recording: Path = self._reserve(self._recording_format)
        self._recording = recording
        request: DocumentSynthesisRequest = DocumentSynthesisRequest(
            request_id=self._document_id,
            parts=tuple(line.part for line in self._lines),
            voice_id=self._config.voice_id,
            provider_model_id=self._config.provider_model_id,
            options=self._config.engine_options,
            recording=recording,
            deadline_s=self._config.request_timeout_s,
            progress=self._progress,
        )
        try:
            return await self._engine.synthesize_document(request, cancel=self._cancel)
        except TtsError:
            raise
        except Exception as error:
            logger.exception("TTS document engine failed outside its typed contract")
            message: str = "TTS engine failed outside its typed contract"
            raise _document_result_error(message) from error

    async def accept_result(self, result: EngineDocumentResult) -> EngineDocumentResult:
        """Split an owned recording into the spoken lines and decode-check every clip before success."""
        profile: SynthesisProfile = self._engine.synthesis_profile
        if (
            result.recording != self._recording
            or result.request_id != self._document_id
            or result.format is not self._recording_format
            or result.engine_id != self._engine.engine_id
            or result.provider_model_id != profile.provider_model_id
            or result.voice_id != profile.resolved_voice_id
        ):
            message: str = "TTS engine returned a document result for another request"
            raise _document_result_error(message)
        if tuple(timing.request_id for timing in result.parts) != tuple(
            line.request.request_id for line in self._lines
        ):
            message = "TTS document timings do not match its lines"
            raise _document_result_error(message)
        try:
            await self._cut(result)
        except TtsError:
            await asyncio.to_thread(self._keep, result)
            raise
        except (OSError, RuntimeError, ValueError) as error:
            raise _split_error(kept=await asyncio.to_thread(self._keep, result)) from error
        except Exception as error:
            logger.exception("TTS document recording could not be cut into line clips")
            raise _split_error(kept=await asyncio.to_thread(self._keep, result)) from error
        self._paths.update(self._kept)
        return result

    async def _cut(self, result: EngineDocumentResult) -> None:
        if self._cancel.is_cancelled:
            raise _document_cancelled_error()
        incomplete: frozenset[str] = frozenset(result.incomplete)
        spans: tuple[ClipSpan, ...] = tuple(
            ClipSpan(
                request_id=timing.request_id,
                start_ms=timing.start_ms,
                end_ms=timing.end_ms,
                open_end=not ends_sentence(line.request.text),
                destination=self._reserve(self._expectation.format),
            )
            for line, timing in zip(self._lines, result.parts, strict=True)
            if timing.spoken
        )
        if spans:
            await self._split(result.recording, spans)
        receipts: dict[str, ValidatedClipReceipt] = {}
        for span in spans:
            if span.request_id in incomplete:
                continue
            receipt: ValidatedClipReceipt | None = await asyncio.to_thread(
                self._repository.validate_temporary_clip,
                span.destination,
                self._expectation,
            )
            if receipt is None:
                logger.warning("TTS document line clip is not valid audio; only its line fails")
                continue
            receipts[span.request_id] = receipt
        self._receipts = receipts
        self._incomplete = incomplete
        self._incomplete_cause = result.incomplete_cause
        self._unspoken = frozenset(
            timing.request_id for timing in result.parts if not timing.spoken and timing.request_id not in incomplete
        )
        if self._cancel.is_cancelled:
            raise _document_cancelled_error()

    async def _split(self, recording: Path, spans: tuple[ClipSpan, ...]) -> None:
        try:
            split: SplitResult = await asyncio.to_thread(self._splitter.split_clip, recording, spans, self._expectation)
        except OSError, RuntimeError:
            logger.warning("TTS document split failed; the recording is cut once more")
            split = await asyncio.to_thread(self._splitter.split_clip, recording, spans, self._expectation)
        if split.written != tuple(span.request_id for span in spans):
            message: str = "TTS clip splitter did not write every line clip"
            raise ValueError(message)
        if split.uncertain_boundaries:
            logger.warning(
                "TTS document split {count} boundaries without silence",
                count=split.uncertain_boundaries,
                lines=len(spans),
            )

    def _reserve(self, clip_format: AudioFormat) -> Path:
        path: Path = self._repository.temporary_clip_path(clip_format=clip_format)
        self._paths.add(path)
        return path

    def _keep(self, result: EngineDocumentResult) -> bool:
        """Keep a readable recording with its timings for the next attempt and tell whether one is kept."""
        recording, saved = self._kept
        try:
            readable: bool = next(iter_frames(result.recording.read_bytes()), None) is not None
        except OSError, ValueError:
            readable = False
        if not readable:
            logger.warning("TTS document recording holds no MPEG audio; the next attempt records it again")
            _discard_paths(self._kept)
            return False
        if result.recording == recording:
            return True
        try:
            atomic_json_snapshot(saved, _kept_payload(result))
            result.recording.replace(recording)
        except OSError:
            logger.exception("TTS document recording could not be kept; the next attempt records it again")
            _discard_paths(self._kept)
            return False
        logger.info("TTS document recording is kept for the next attempt", lines=len(self._lines))
        return True

    def _kept_result(self) -> EngineDocumentResult | None:
        recording, saved = self._kept
        if not recording.is_file() or not saved.is_file():
            _discard_paths(self._kept)
            return None
        parts: tuple[PartTiming, ...] = ()
        incomplete: tuple[str, ...] = ()
        cause: ErrorContext | None = None
        try:
            parts, incomplete, cause = _kept_fields(json.loads(saved.read_text(encoding="utf-8")))
        except OSError, ValueError:
            parts = ()
        if tuple(timing.request_id for timing in parts) != tuple(line.request.request_id for line in self._lines):
            logger.warning("TTS kept document recording has unreadable timings; the document is recorded again")
            _discard_paths(self._kept)
            return None
        profile: SynthesisProfile = self._engine.synthesis_profile
        return EngineDocumentResult(
            request_id=self._document_id,
            recording=recording,
            format=self._recording_format,
            engine_id=self._engine.engine_id,
            provider_model_id=profile.provider_model_id,
            voice_id=profile.resolved_voice_id,
            request_time_ms=0.0,
            parts=parts,
            incomplete=incomplete,
            incomplete_cause=cause,
        )


class TtsService:
    """Thread-safe sync API sharing one loop, scheduler, circuit, and engine."""

    __slots__ = (
        "_assembler",
        "_cancel",
        "_closed",
        "_config",
        "_documents",
        "_engine",
        "_engine_factory",
        "_lifecycle_lock",
        "_loop",
        "_loop_ready",
        "_repositories",
        "_resume_root",
        "_scheduler",
        "_splitter",
        "_thread",
        "_validator",
    )

    def __init__(  # noqa: PLR0913 - the facade receives every injected collaborator
        self,
        config: TtsConfig,
        *,
        resume_root: Path,
        validator: ClipValidator,
        assembler: ClipAssembler | None = None,
        splitter: ClipSplitter | None = None,
        engine_factory: TtsEngineFactory = create_engine,
    ) -> None:
        """Store dependencies while keeping provider construction lazy."""
        self._config: TtsConfig = config
        self._resume_root: Path = resume_root
        self._validator: ClipValidator = validator
        self._assembler: ClipAssembler | None = assembler
        self._splitter: ClipSplitter | None = splitter
        self._engine_factory: TtsEngineFactory = engine_factory
        self._cancel: TtsCancellation = TtsCancellation()
        self._lifecycle_lock: threading.RLock = threading.RLock()
        self._closed: bool = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_ready: threading.Event = threading.Event()
        self._thread: threading.Thread | None = None
        self._engine: TtsEngine | None = None
        self._scheduler: TtsScheduler | None = None
        self._repositories: dict[str, TtsResumeRepository] = {}
        self._documents: itertools.count[int] = itertools.count()

    def synthesize(
        self,
        batch: SpeechBatch,
        *,
        callbacks: TtsProgressSink,
    ) -> SpeechBatchResult:
        """Synthesize exactly one neutral batch on the shared runtime."""
        validated: SpeechBatch = validate_speech_batch(batch)
        timer: Timer = Timer("tts_batch", auto_start=True)
        logger.debug(
            "TTS service batch started",
            scope_id=validated.scope_id,
            request_count=len(validated.requests),
            engine=self._config.engine_id,
            model=self._config.provider_model_id,
        )
        loop: asyncio.AbstractEventLoop = self._ensure_loop()
        with self._lifecycle_lock:
            if self._closed or not loop.is_running():
                _raise_closed()
            future: concurrent.futures.Future[SpeechBatchResult] = asyncio.run_coroutine_threadsafe(
                self._run_batch(validated, callbacks),
                loop,
            )
        try:
            result: SpeechBatchResult = future.result()
        except KeyboardInterrupt:
            self.cancel()
            raise
        timer.stop()
        logger.debug(
            "TTS service batch completed",
            scope_id=result.scope_id,
            status=result.status.value,
            synthesized=result.stats.synthesized,
            resumed=result.stats.resume_hits,
            failed=result.stats.failed,
            retries=result.stats.retries,
            duration_ms=round(timer.duration_ms),
        )
        return result

    def cancel(self) -> None:
        """Cancel the run once and close the late-result commit gate."""
        self._cancel.cancel()
        logger.warning("TTS service cancellation requested")
        loop: asyncio.AbstractEventLoop | None = self._loop
        scheduler: TtsScheduler | None = self._scheduler
        if loop is not None and scheduler is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(scheduler.cancel_pending(), loop)

    def close(self) -> None:
        """Idempotently close admission and provider resources by deadline."""
        with self._lifecycle_lock:
            if self._closed:
                return
            self._closed = True
            self._cancel.cancel()
            loop: asyncio.AbstractEventLoop | None = self._loop
            thread: threading.Thread | None = self._thread
        if thread is None:
            return
        if loop is None:
            self._loop_ready.wait(timeout=self._config.shutdown_deadline_s)
            loop = self._loop
        if loop is None or not loop.is_running():
            thread.join(timeout=self._config.shutdown_deadline_s)
            return
        future: concurrent.futures.Future[None] = asyncio.run_coroutine_threadsafe(
            self._shutdown_async(),
            loop,
        )
        try:
            future.result(timeout=self._config.shutdown_deadline_s)
        except concurrent.futures.TimeoutError:
            future.cancel()
        finally:
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=self._config.shutdown_deadline_s)

    def __enter__(self) -> Self:
        """Enter without creating a provider client."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the shared runtime on every context-manager exit."""
        self.close()

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._lifecycle_lock:
            if self._closed:
                _raise_closed()
            existing_loop: asyncio.AbstractEventLoop | None = self._loop
            if existing_loop is not None:
                return existing_loop
            if self._thread is None:
                thread: threading.Thread = threading.Thread(
                    target=self._run_loop,
                    name="anishift-tts",
                    daemon=True,
                )
                self._thread = thread
                thread.start()
            ready: threading.Event = self._loop_ready
        ready.wait()
        loop: asyncio.AbstractEventLoop | None = self._loop
        if loop is None:
            _raise_closed()
        return loop

    def _run_loop(self) -> None:
        loop: asyncio.AbstractEventLoop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        with self._lifecycle_lock:
            should_run: bool = not self._closed
        if should_run:
            loop.call_soon(self._publish_loop, loop)
            loop.run_forever()
        else:
            self._loop_ready.set()
        pending: set[asyncio.Task[object]] = asyncio.all_tasks(loop)
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        loop.close()

    def _publish_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        with self._lifecycle_lock:
            self._loop = loop
            self._loop_ready.set()

    async def _ensure_runtime(self) -> tuple[TtsEngine, TtsScheduler]:
        if self._engine is None:
            engine: TtsEngine = self._engine_factory(self._config)
            scheduler: TtsScheduler = TtsScheduler(
                locality=engine.capabilities.locality,
                config=self._config,
            )
            self._engine = engine
            self._scheduler = scheduler
            logger.debug(
                "TTS provider runtime created",
                engine=self._config.engine_id,
                model=self._config.provider_model_id,
                concurrency=self._config.max_concurrency,
            )
        if self._scheduler is None:
            _raise_closed()
        resolved_engine: TtsEngine | None = self._engine
        resolved_scheduler: TtsScheduler | None = self._scheduler
        if resolved_engine is None or resolved_scheduler is None:
            _raise_closed()
        return resolved_engine, resolved_scheduler

    async def _run_batch(
        self,
        batch: SpeechBatch,
        callbacks: TtsProgressSink,
    ) -> SpeechBatchResult:
        total: int = len(batch.requests)
        required_total: int = sum(is_speech_text(request.text) for request in batch.requests)
        generation: int = self._cancel.generation
        await _notify_batch(
            callbacks,
            SpeechBatchProgress(
                scope_id=batch.scope_id,
                completed_requests=0,
                total_requests=total,
                committed_required_requests=0,
                total_required_requests=required_total,
                status=SpeechBatchStatus.COMPLETED if total == 0 else SpeechBatchStatus.PARTIAL,
                received_required_requests=0,
            ),
            cancel=self._cancel,
            generation=generation,
        )
        if not any(is_speech_text(request.text) for request in batch.requests):
            executions: tuple[_RequestExecution, ...] = tuple(_skipped_execution(request) for request in batch.requests)
            for completed_count, execution in enumerate(executions, start=1):
                await _notify_execution(
                    callbacks,
                    batch.scope_id,
                    execution,
                    completed_count,
                    total,
                    required_total,
                    executions[:completed_count],
                    received_required=0,
                    cancel=self._cancel,
                    generation=generation,
                )
            return _batch_result_without_engine(batch, executions, self._config)

        engine, scheduler = await self._ensure_runtime()
        if engine.capabilities.reads_documents:
            return await self._run_document_batch(
                batch,
                _DocumentProgress(batch, callbacks, cancel=self._cancel, generation=generation),
                engine,
                scheduler,
            )
        indexed_executions: list[tuple[int, _RequestExecution]] = []
        received_required_requests: set[str] = set()
        next_index: int = 0
        completed: int = 0
        index_lock: asyncio.Lock = asyncio.Lock()
        progress_lock: asyncio.Lock = asyncio.Lock()

        async def on_provider_response(request_id: str) -> None:
            async with progress_lock:
                if request_id in received_required_requests:
                    return
                received_required_requests.add(request_id)
                snapshot: tuple[_RequestExecution, ...] = tuple(item for _, item in indexed_executions)
                await _notify_batch(
                    callbacks,
                    SpeechBatchProgress(
                        scope_id=batch.scope_id,
                        completed_requests=completed,
                        total_requests=total,
                        committed_required_requests=sum(
                            item.result.status in {SynthesisStatus.SYNTHESIZED, SynthesisStatus.RESUME_HIT}
                            for item in snapshot
                        ),
                        total_required_requests=required_total,
                        status=SpeechBatchStatus.PARTIAL,
                        received_required_requests=len(received_required_requests),
                    ),
                    cancel=self._cancel,
                    generation=generation,
                )

        progress_context = _ProgressContext(
            callbacks=callbacks,
            on_provider_response=on_provider_response,
        )

        async def worker() -> None:
            nonlocal completed, next_index
            while True:
                async with index_lock:
                    if next_index >= total:
                        return
                    index: int = next_index
                    next_index += 1
                request: SpeechRequest = batch.requests[index]
                execution: _RequestExecution = await self._execute_request(
                    batch,
                    request,
                    engine,
                    scheduler,
                    progress_context,
                )
                async with progress_lock:
                    indexed_executions.append((index, execution))
                    completed += 1
                    snapshot: tuple[_RequestExecution, ...] = tuple(item for _, item in indexed_executions)
                    completed_count: int = completed
                    await _notify_execution(
                        callbacks,
                        batch.scope_id,
                        execution,
                        completed_count,
                        total,
                        required_total,
                        snapshot,
                        received_required=len(received_required_requests),
                        cancel=self._cancel,
                        generation=generation,
                    )

        worker_count: int = min(total, self._config.queue_capacity)
        workers: tuple[asyncio.Task[None], ...] = tuple(
            asyncio.create_task(worker(), name=f"tts-batch-{batch.scope_id}-{index}") for index in range(worker_count)
        )
        await asyncio.gather(*workers)
        repository: TtsResumeRepository | None = self._repositories.get(batch.scope_id)
        if repository is not None:
            await asyncio.to_thread(repository.flush)
        ordered: tuple[_RequestExecution, ...] = tuple(
            execution for _, execution in sorted(indexed_executions, key=lambda item: item[0])
        )
        return _batch_result(batch, ordered, engine)

    async def _execute_request(
        self,
        batch: SpeechBatch,
        request: SpeechRequest,
        engine: TtsEngine,
        scheduler: TtsScheduler,
        progress: _ProgressContext,
    ) -> _RequestExecution:
        generation: int = self._cancel.generation
        if not is_speech_text(request.text):
            return _skipped_execution(request)
        chunks: tuple[str, ...] = chunk_speech_text(
            request.text,
            max_chars=engine.capabilities.max_text_chars,
            max_bytes=engine.capabilities.max_text_bytes,
        )
        identity: SynthesisIdentity = SynthesisIdentity(
            scope_id=batch.scope_id,
            request_id=request.request_id,
            text=request.text,
            chunks=chunks,
            profile=engine.synthesis_profile,
        )
        expectation: ClipExpectation = ClipExpectation(format=engine.synthesis_profile.provider_source_format)
        repository: TtsResumeRepository = self._repository(batch.scope_id)
        cached: CachedTtsClip | None = await asyncio.to_thread(
            repository.lookup,
            identity,
            expectation,
        )
        if cached is not None:
            return _cached_execution(request, cached, engine)
        return await self._synthesize_missing(
            _MissingContext(
                batch=batch,
                request=request,
                chunks=chunks,
                identity=identity,
                expectation=expectation,
                repository=repository,
                engine=engine,
                scheduler=scheduler,
            ),
            callbacks=progress.callbacks,
            generation=generation,
            on_provider_response=progress.on_provider_response,
        )

    async def _synthesize_missing(  # noqa: PLR0915 - explicit artifact lifecycle
        self,
        context: _MissingContext,
        *,
        callbacks: TtsProgressSink,
        generation: int,
        on_provider_response: Callable[[str], Awaitable[None]],
    ) -> _RequestExecution:
        batch: SpeechBatch = context.batch
        request: SpeechRequest = context.request
        chunks: tuple[str, ...] = context.chunks
        identity: SynthesisIdentity = context.identity
        expectation: ClipExpectation = context.expectation
        repository: TtsResumeRepository = context.repository
        engine: TtsEngine = context.engine
        scheduler: TtsScheduler = context.scheduler
        provider_attempts: list[_ProviderAttempt] = []
        indexed_outcomes: list[tuple[int, ScheduledSynthesis[EngineClipResult]]] = []
        next_part: int = 0
        received_parts: set[int] = set()
        response_reported: bool = False
        part_lock: asyncio.Lock = asyncio.Lock()
        response_lock: asyncio.Lock = asyncio.Lock()
        attempt_context = _AttemptContext(
            config=self._config,
            repository=repository,
            expectation=expectation,
            engine_id=engine.engine_id,
            provider_model_id=engine.synthesis_profile.provider_model_id,
            resolved_voice_id=engine.synthesis_profile.resolved_voice_id,
        )

        async def on_part_response(part_index: int) -> None:
            nonlocal response_reported
            async with response_lock:
                if response_reported:
                    return
                received_parts.add(part_index)
                if len(received_parts) != len(chunks):
                    return
                response_reported = True
            await on_provider_response(request.request_id)

        async def part_worker() -> None:
            nonlocal next_part
            while True:
                async with part_lock:
                    if next_part >= len(chunks):
                        return
                    part_index: int = next_part
                    next_part += 1
                provider_attempt = _ProviderAttempt(
                    context=attempt_context,
                    request=request,
                    text=chunks[part_index],
                    part_index=part_index,
                )
                provider_attempts.append(provider_attempt)

                async def call(
                    attempt: int,
                    current_attempt: _ProviderAttempt = provider_attempt,
                ) -> EngineClipResult:
                    return await engine.synthesize(current_attempt.request_for_attempt(attempt), cancel=self._cancel)

                async def on_result_received(
                    result: EngineClipResult,
                    received_part_index: int = part_index,
                ) -> None:
                    del result
                    await on_part_response(received_part_index)

                outcome: ScheduledSynthesis[EngineClipResult] = await scheduler.submit(
                    call,
                    batch_rank=batch.batch_rank,
                    request_rank=request.request_rank,
                    cancel=self._cancel,
                    accept_result=provider_attempt.accept_result,
                    on_result=on_result_received,
                    on_retry=lambda retry_number, max_retries, delay_s, error: _notify_retry(
                        callbacks,
                        SpeechRetryProgress(
                            scope_id=batch.scope_id,
                            request_id=request.request_id,
                            retry_number=retry_number,
                            max_retries=max_retries,
                            delay_s=delay_s,
                            error_code=error.context.code.value,
                        ),
                        cancel=self._cancel,
                        generation=generation,
                    ),
                )
                indexed_outcomes.append((part_index, outcome))

        part_worker_count: int = min(len(chunks), self._config.queue_capacity)
        part_workers: tuple[asyncio.Task[None], ...] = tuple(
            asyncio.create_task(part_worker()) for _ in range(part_worker_count)
        )
        await asyncio.gather(*part_workers)
        outcomes: tuple[ScheduledSynthesis[EngineClipResult], ...] = tuple(
            outcome for _, outcome in sorted(indexed_outcomes, key=lambda item: item[0])
        )
        attempts: int = sum(outcome.attempts for outcome in outcomes)
        retries: int = sum(max(0, outcome.attempts - 1) for outcome in outcomes)
        request_time_ms: float = sum(
            outcome.result.request_time_ms for outcome in outcomes if outcome.result is not None
        )
        error: TtsError | None = next(
            (outcome.error for outcome in outcomes if outcome.error is not None),
            None,
        )
        clips: tuple[EngineClipResult, ...] = tuple(
            outcome.result for outcome in outcomes if outcome.result is not None
        )
        all_paths: tuple[Path, ...] = tuple(
            path for provider_attempt in provider_attempts for path in provider_attempt.paths
        )
        if error is not None or len(clips) != len(chunks):
            _discard_paths(all_paths)
            return _failed_execution(
                request,
                error or _incomplete_error(),
                attempts,
                retries,
                request_time_ms,
            )
        temporary: Path = clips[0].path
        if len(clips) > 1:
            if self._assembler is None:
                _discard_paths(all_paths)
                return _failed_execution(
                    request,
                    _missing_assembler_error(),
                    attempts,
                    retries,
                    request_time_ms,
                )
            temporary = repository.temporary_clip_path(clip_format=expectation.format)
            try:
                await asyncio.to_thread(
                    self._assembler.join_clips,
                    tuple(clip.path for clip in clips),
                    temporary,
                    expectation,
                )
            except (OSError, RuntimeError, ValueError) as assembler_error:
                _discard_paths((*all_paths, temporary))
                failure: TtsClipValidationError = _assembly_error()
                failure.__cause__ = assembler_error
                return _failed_execution(
                    request,
                    failure,
                    attempts,
                    retries,
                    request_time_ms,
                )
            _discard_paths(all_paths)
        try:
            validation_receipt: ValidatedClipReceipt | None = None
            if len(clips) == 1:
                validation_receipt = provider_attempts[0].receipt_for(temporary)
            committed: CachedTtsClip = await asyncio.to_thread(
                repository.commit_clip,
                identity,
                temporary,
                expectation,
                can_commit=lambda: self._cancel.can_commit(generation),
                validation_receipt=validation_receipt,
            )
        except TtsError as commit_error:
            _discard_paths(all_paths)
            return _failed_execution(
                request,
                commit_error,
                attempts,
                retries,
                request_time_ms,
            )
        _discard_paths(all_paths)
        return _synthesized_execution(
            request,
            committed,
            engine,
            attempts=attempts,
            retries=retries,
            provider_calls=attempts,
            request_time_ms=request_time_ms,
        )

    async def _run_document_batch(
        self,
        batch: SpeechBatch,
        progress: _DocumentProgress,
        engine: TtsEngine,
        scheduler: TtsScheduler,
    ) -> SpeechBatchResult:
        splitter: ClipSplitter | None = self._splitter
        if not isinstance(engine, DocumentTtsEngine) or splitter is None:
            for index, request in enumerate(batch.requests):
                await progress.record(index, _unsupported_document_execution(request))
            return _batch_result(batch, progress.executions, engine)
        context: _DocumentContext = _DocumentContext(batch, engine, splitter, scheduler, progress)
        pending: list[_DocumentLine] = []
        for index, request in enumerate(batch.requests):
            prepared: _RequestExecution | _DocumentLine = await self._prepare_document_line(
                batch,
                index,
                request,
                engine,
            )
            if isinstance(prepared, _DocumentLine):
                pending.append(prepared)
            else:
                await progress.record(index, prepared)
        if pending:
            await self._read_lines(tuple(pending), context)
        await asyncio.to_thread(self._repository(batch.scope_id).flush)
        return _batch_result(batch, progress.executions, engine)

    async def _read_lines(self, lines: tuple[_DocumentLine, ...], context: _DocumentContext) -> None:
        """Read *lines* as one document, then its unspoken lines again: together first, then each still silent alone."""
        failures: dict[int, _RequestExecution] = {}
        read: tuple[_DocumentLine, ...] = lines
        silent: tuple[_DocumentLine, ...] = await self._read_document(read, failures, context)
        if 1 < len(silent) < len(read):
            logger.info(
                "TTS document reads its unspoken lines again", scope_id=context.batch.scope_id, lines=len(silent)
            )
            read = silent
            silent = await self._read_document(read, failures, context)
        if len(read) > 1 and silent:
            logger.info(
                "TTS document reads each unspoken line alone", scope_id=context.batch.scope_id, lines=len(silent)
            )
            alone: list[_DocumentLine] = []
            for line in silent:
                alone.extend(await self._read_document((line,), failures, context))
            silent = tuple(alone)
        if silent:
            logger.warning(
                "TTS lines stayed unspoken when read alone", scope_id=context.batch.scope_id, lines=len(silent)
            )
        for line in silent:
            await context.progress.record(line.index, failures[line.index])

    async def _read_document(
        self,
        lines: tuple[_DocumentLine, ...],
        failures: dict[int, _RequestExecution],
        context: _DocumentContext,
    ) -> tuple[_DocumentLine, ...]:
        """Record *lines* as one document, report every line but the unspoken ones and return those."""
        attempt: _DocumentAttempt = _DocumentAttempt(
            document_id=f"{context.batch.scope_id}:document:{next(self._documents)}",
            lines=lines,
            engine=context.engine,
            splitter=context.splitter,
            repository=self._repository(context.batch.scope_id),
            config=self._config,
            cancel=self._cancel,
            progress=context.progress.document_observer(len(lines)),
        )
        executions: tuple[_RequestExecution, ...]
        silent: tuple[_DocumentLine, ...]
        executions, silent = await self._synthesize_document(
            attempt,
            context.batch,
            context.engine,
            context.scheduler,
            context.progress,
        )
        for line, execution in zip(lines, executions, strict=True):
            counted: _RequestExecution = _with_earlier_reads(execution, failures.pop(line.index, None))
            if line in silent:
                failures[line.index] = counted
            else:
                await context.progress.record(line.index, counted)
        return silent

    async def _prepare_document_line(
        self,
        batch: SpeechBatch,
        index: int,
        request: SpeechRequest,
        engine: DocumentTtsEngine,
    ) -> _RequestExecution | _DocumentLine:
        if not is_speech_text(request.text):
            return _skipped_execution(request)
        chunks: tuple[str, ...] = chunk_speech_text(
            request.text,
            max_chars=engine.capabilities.max_text_chars,
            max_bytes=engine.capabilities.max_text_bytes,
        )
        part: DocumentPart = DocumentPart(request_id=request.request_id, text=request.text)
        if len(chunks) != 1:
            return _failed_execution(request, _document_line_too_long_error(), 0, 0, 0.0)
        try:
            engine.validate_part(part)
        except TtsInputError as error:
            return _failed_execution(request, error, 0, 0, 0.0)
        identity: SynthesisIdentity = SynthesisIdentity(
            scope_id=batch.scope_id,
            request_id=request.request_id,
            text=request.text,
            chunks=chunks,
            profile=engine.synthesis_profile,
        )
        expectation: ClipExpectation = ClipExpectation(format=engine.synthesis_profile.provider_source_format)
        cached: CachedTtsClip | None = await asyncio.to_thread(
            self._repository(batch.scope_id).lookup,
            identity,
            expectation,
        )
        if cached is not None:
            return _cached_execution(request, cached, engine)
        return _DocumentLine(index=index, request=request, identity=identity)

    async def _synthesize_document(
        self,
        attempt: _DocumentAttempt,
        batch: SpeechBatch,
        engine: DocumentTtsEngine,
        scheduler: TtsScheduler,
        progress: _DocumentProgress,
    ) -> tuple[tuple[_RequestExecution, ...], tuple[_DocumentLine, ...]]:
        generation: int = self._cancel.generation
        lines: tuple[_DocumentLine, ...] = attempt.lines
        first: SpeechRequest = lines[0].request
        logger.debug(
            "TTS document started",
            scope_id=batch.scope_id,
            lines=len(lines),
            chars=sum(len(line.request.text) for line in lines),
        )
        try:
            outcome: ScheduledSynthesis[EngineDocumentResult] = await scheduler.submit(
                attempt.call,
                batch_rank=batch.batch_rank,
                request_rank=first.request_rank,
                cancel=self._cancel,
                accept_result=attempt.accept_result,
                on_retry=lambda retry_number, max_retries, delay_s, error: _notify_retry(
                    progress.callbacks,
                    SpeechRetryProgress(
                        scope_id=batch.scope_id,
                        request_id=first.request_id,
                        retry_number=retry_number,
                        max_retries=max_retries,
                        delay_s=delay_s,
                        error_code=error.context.code.value,
                    ),
                    cancel=self._cancel,
                    generation=generation,
                ),
            )
            executions: list[_RequestExecution] = [
                await self._finish_document_line(
                    line,
                    outcome,
                    attempt,
                    engine,
                    generation=generation,
                    counts_calls=position == 0,
                )
                for position, line in enumerate(lines)
            ]
        finally:
            attempt.discard()
        logger.debug(
            "TTS document finished",
            scope_id=batch.scope_id,
            lines=len(lines),
            attempts=outcome.attempts,
            error_code="" if outcome.error is None else outcome.error.context.code.value,
        )
        silent: tuple[_DocumentLine, ...] = (
            tuple(line for line in lines if line.request.request_id in attempt.unspoken)
            if outcome.error is None and outcome.result is not None
            else ()
        )
        return tuple(executions), silent

    async def _finish_document_line(  # noqa: PLR0913 - one line outcome needs the shared document attempt
        self,
        line: _DocumentLine,
        outcome: ScheduledSynthesis[EngineDocumentResult],
        attempt: _DocumentAttempt,
        engine: DocumentTtsEngine,
        *,
        generation: int,
        counts_calls: bool,
    ) -> _RequestExecution:
        result: EngineDocumentResult | None = outcome.result
        calls: int = outcome.attempts if counts_calls else 0
        retries: int = max(0, outcome.attempts - 1) if counts_calls else 0
        request_time_ms: float = result.request_time_ms if counts_calls and result is not None else 0.0
        if outcome.error is not None or result is None:
            error: TtsError = outcome.error or _incomplete_error()
            return _failed_execution(line.request, error, calls, retries, request_time_ms)
        if line.request.request_id in attempt.incomplete:
            return _failed_execution(line.request, attempt.incomplete_error, calls, retries, request_time_ms)
        if line.request.request_id in attempt.unspoken:
            return _failed_execution(line.request, _unspoken_line_error(), calls, retries, request_time_ms)
        receipt: ValidatedClipReceipt | None = attempt.receipt_for(line.request.request_id)
        if receipt is None:
            return _failed_execution(line.request, _invalid_audio_error(), calls, retries, request_time_ms)
        try:
            committed: CachedTtsClip = await asyncio.to_thread(
                self._repository(line.identity.scope_id).commit_clip,
                line.identity,
                receipt.path,
                attempt.expectation,
                can_commit=lambda: self._cancel.can_commit(generation),
                validation_receipt=receipt,
            )
        except TtsError as commit_error:
            return _failed_execution(line.request, commit_error, calls, retries, request_time_ms)
        return _synthesized_execution(
            line.request,
            committed,
            engine,
            attempts=outcome.attempts,
            retries=retries,
            provider_calls=calls,
            request_time_ms=request_time_ms,
        )

    def _repository(self, scope_id: str) -> TtsResumeRepository:
        repository: TtsResumeRepository | None = self._repositories.get(scope_id)
        if repository is None:
            root: Path = self._resume_root / scope_id / "tts"
            repository = TtsResumeRepository(root, scope_id, self._validator)
            self._repositories[scope_id] = repository
        return repository

    async def _shutdown_async(self) -> None:
        scheduler: TtsScheduler | None = self._scheduler
        engine: TtsEngine | None = self._engine
        if scheduler is not None:
            await scheduler.close()
        if engine is not None:
            await engine.close()
        await asyncio.get_running_loop().shutdown_default_executor()


def _cached_execution(
    request: SpeechRequest,
    cached: CachedTtsClip,
    engine: TtsEngine,
) -> _RequestExecution:
    clip = SpeechClip(
        request_id=request.request_id,
        path=cached.path,
        format=cached.format,
        sample_rate=cached.sample_rate,
        channels=cached.channels,
        duration_ms=cached.duration_ms,
        engine_id=engine.engine_id,
        provider_model_id=engine.synthesis_profile.provider_model_id,
        voice_id=engine.synthesis_profile.resolved_voice_id,
        attempts=0,
        request_time_ms=0.0,
        from_resume=True,
    )
    result = SynthesizedRequest(
        request=request,
        status=SynthesisStatus.RESUME_HIT,
        speech_clip=clip,
        error_code="",
        retries=0,
    )
    return _RequestExecution(result=result, provider_calls=0, request_time_ms=0.0)


def _synthesized_execution(  # noqa: PLR0913 - counters differ between line and document paths
    request: SpeechRequest,
    committed: CachedTtsClip,
    engine: TtsEngine,
    *,
    attempts: int,
    retries: int,
    provider_calls: int,
    request_time_ms: float,
) -> _RequestExecution:
    speech_clip = SpeechClip(
        request_id=request.request_id,
        path=committed.path,
        format=committed.format,
        sample_rate=committed.sample_rate,
        channels=committed.channels,
        duration_ms=committed.duration_ms,
        engine_id=engine.engine_id,
        provider_model_id=engine.synthesis_profile.provider_model_id,
        voice_id=engine.synthesis_profile.resolved_voice_id,
        attempts=attempts,
        request_time_ms=request_time_ms,
        from_resume=False,
    )
    result = SynthesizedRequest(
        request=request,
        status=SynthesisStatus.SYNTHESIZED,
        speech_clip=speech_clip,
        error_code="",
        retries=retries,
    )
    return _RequestExecution(
        result=result,
        provider_calls=provider_calls,
        request_time_ms=request_time_ms,
    )


def _with_earlier_reads(execution: _RequestExecution, earlier: _RequestExecution | None) -> _RequestExecution:
    if earlier is None:
        return execution
    result: SynthesizedRequest = replace(execution.result, retries=execution.result.retries + earlier.result.retries)
    return replace(
        execution,
        result=result,
        provider_calls=execution.provider_calls + earlier.provider_calls,
        request_time_ms=execution.request_time_ms + earlier.request_time_ms,
    )


def _skipped_execution(request: SpeechRequest) -> _RequestExecution:
    result = SynthesizedRequest(
        request=request,
        status=SynthesisStatus.SKIPPED,
        speech_clip=None,
        error_code="",
        retries=0,
    )
    return _RequestExecution(result=result, provider_calls=0, request_time_ms=0.0)


def _unsupported_document_execution(request: SpeechRequest) -> _RequestExecution:
    if not is_speech_text(request.text):
        return _skipped_execution(request)
    return _failed_execution(request, _document_unsupported_error(), 0, 0, 0.0)


async def _notify_execution(  # noqa: PLR0913, PLR0917 - immutable progress snapshot
    callbacks: TtsProgressSink,
    scope_id: str,
    execution: _RequestExecution,
    completed: int,
    total: int,
    required_total: int,
    snapshot: tuple[_RequestExecution, ...],
    *,
    received_required: int,
    cancel: TtsCancellation,
    generation: int,
) -> None:
    if not cancel.can_commit(generation):
        return
    result: SynthesizedRequest = execution.result
    await _safe_callback(
        callbacks.on_request_committed,
        SpeechRequestProgress(
            scope_id=scope_id,
            request_id=result.request.request_id,
            status=result.status,
            attempts=execution.provider_calls,
            clip=result.speech_clip,
        ),
    )
    await _notify_batch(
        callbacks,
        SpeechBatchProgress(
            scope_id=scope_id,
            completed_requests=completed,
            total_requests=total,
            committed_required_requests=sum(
                item.result.status in {SynthesisStatus.SYNTHESIZED, SynthesisStatus.RESUME_HIT} for item in snapshot
            ),
            total_required_requests=required_total,
            status=_batch_status(tuple(item.result for item in snapshot), total),
            received_required_requests=received_required,
        ),
        cancel=cancel,
        generation=generation,
    )


async def _notify_batch(
    callbacks: TtsProgressSink,
    progress: SpeechBatchProgress,
    *,
    cancel: TtsCancellation,
    generation: int,
) -> None:
    if cancel.can_commit(generation):
        await _safe_callback(callbacks.on_batch_state, progress)


async def _notify_retry(
    callbacks: TtsProgressSink,
    progress: SpeechRetryProgress,
    *,
    cancel: TtsCancellation,
    generation: int,
) -> None:
    if cancel.can_commit(generation):
        await _safe_callback(callbacks.on_request_retry, progress)


async def _safe_callback[T](callback: Callable[[T], None], value: T) -> None:
    try:
        await asyncio.to_thread(callback, value)
    except Exception:  # noqa: BLE001 - observers cannot own domain execution
        return


def _failed_execution(
    request: SpeechRequest,
    error: TtsError,
    attempts: int,
    retries: int,
    request_time_ms: float,
) -> _RequestExecution:
    status: SynthesisStatus = (
        SynthesisStatus.CANCELLED if isinstance(error, TtsCancelledError) else SynthesisStatus.FAILED
    )
    result = SynthesizedRequest(
        request=request,
        status=status,
        speech_clip=None,
        error_code=error.context.code.value,
        retries=retries,
    )
    return _RequestExecution(
        result=result,
        provider_calls=attempts,
        request_time_ms=request_time_ms,
        failure=error.context,
    )


def _batch_result(
    batch: SpeechBatch,
    executions: tuple[_RequestExecution, ...],
    engine: TtsEngine,
) -> SpeechBatchResult:
    requests: tuple[SynthesizedRequest, ...] = tuple(item.result for item in executions)
    failed: tuple[SynthesizedRequest, ...] = tuple(
        item for item in requests if item.status in {SynthesisStatus.FAILED, SynthesisStatus.CANCELLED}
    )
    stats = SpeechBatchStats(
        total_requests=len(requests),
        synthesized=sum(item.status is SynthesisStatus.SYNTHESIZED for item in requests),
        resume_hits=sum(item.status is SynthesisStatus.RESUME_HIT for item in requests),
        skipped=sum(item.status is SynthesisStatus.SKIPPED for item in requests),
        failed=len(failed),
        provider_calls=sum(item.provider_calls for item in executions),
        retries=sum(item.result.retries for item in executions),
        synthesis_time_ms=sum(item.request_time_ms for item in executions),
        engine_id=engine.engine_id,
        provider_model_id=engine.synthesis_profile.provider_model_id,
        voice_id=engine.synthesis_profile.resolved_voice_id,
    )
    status: SpeechBatchStatus = _batch_status(requests, len(requests))
    failure: ErrorContext | None = next(
        (item.failure for item in executions if item.failure is not None),
        None,
    )
    return SpeechBatchResult(
        scope_id=batch.scope_id,
        status=status,
        requests=requests,
        stats=stats,
        failure=failure,
    )


def _batch_result_without_engine(
    batch: SpeechBatch,
    executions: tuple[_RequestExecution, ...],
    config: TtsConfig,
) -> SpeechBatchResult:
    requests: tuple[SynthesizedRequest, ...] = tuple(item.result for item in executions)
    stats = SpeechBatchStats(
        total_requests=len(requests),
        synthesized=0,
        resume_hits=0,
        skipped=len(requests),
        failed=0,
        provider_calls=0,
        retries=0,
        synthesis_time_ms=0.0,
        engine_id=config.engine_id,
        provider_model_id=config.provider_model_id,
        voice_id=config.voice_id,
    )
    return SpeechBatchResult(
        scope_id=batch.scope_id,
        status=SpeechBatchStatus.COMPLETED,
        requests=requests,
        stats=stats,
        failure=None,
    )


def _batch_status(
    requests: tuple[SynthesizedRequest, ...],
    total: int,
) -> SpeechBatchStatus:
    if total == 0:
        return SpeechBatchStatus.COMPLETED
    cancelled: int = sum(item.status is SynthesisStatus.CANCELLED for item in requests)
    failed: int = sum(item.status is SynthesisStatus.FAILED for item in requests)
    if cancelled == total:
        return SpeechBatchStatus.CANCELLED
    if failed + cancelled == total:
        return SpeechBatchStatus.FAILED
    if failed or cancelled or len(requests) < total:
        return SpeechBatchStatus.PARTIAL
    return SpeechBatchStatus.COMPLETED


def _discard_paths(paths: tuple[Path, ...]) -> None:
    for path in paths:
        path.unlink(missing_ok=True)


def _missing_assembler_error() -> TtsUnsupportedError:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_UNSUPPORTED,
        message="Long TTS input requires a provider-native clip assembler",
        suggestion="Provide the shared audio clip assembler dependency.",
    )
    return TtsUnsupportedError(context=context)


def _incomplete_error() -> TtsError:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_FAILED,
        message="TTS provider did not return every requested chunk",
        suggestion="Retry the request to resume validated work.",
    )
    return TtsError(context=context)


def _unowned_clip_error() -> TtsClipValidationError:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_CLIP_INVALID,
        message="TTS engine returned an unowned artifact path",
        suggestion="Retry the request; the invalid provider artifact was discarded.",
    )
    return TtsClipValidationError(context=context)


def _invalid_audio_error() -> TtsClipValidationError:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_CLIP_INVALID,
        message="TTS engine returned an invalid audio clip",
        suggestion="Retry the request; the invalid provider artifact was discarded.",
    )
    return TtsClipValidationError(context=context)


def _document_unsupported_error() -> TtsUnsupportedError:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_UNSUPPORTED,
        message="Document TTS engine requires a document contract and a clip splitter",
        suggestion="Provide the shared audio clip splitter dependency.",
    )
    return TtsUnsupportedError(context=context)


def _document_line_too_long_error() -> TtsInputError:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_INPUT_INVALID,
        message="TTS line does not fit one document part",
        suggestion="Shorten the line below the engine text limit.",
    )
    return TtsInputError(context=context)


def _unspoken_line_error() -> TtsInputError:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_INPUT_INVALID,
        message="TTS engine did not speak the line, even read as its own document",
        suggestion="Retry the task or rewrite the line as readable words; the other lines were kept.",
    )
    return TtsInputError(context=context)


def _incomplete_line_error() -> TtsInputError:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_INPUT_INVALID,
        message="TTS engine left words of the line unread, also when it read the line again",
        suggestion="Retry the task or rewrite the line; the other lines were kept.",
    )
    return TtsInputError(context=context)


def _document_result_error(message: str) -> TtsRecordingSplitError:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_CLIP_INVALID,
        message=message,
        suggestion="Report the engine error with the log; the task records its lines again only when retried.",
    )
    return TtsRecordingSplitError(context=context)


def _split_error(*, kept: bool) -> TtsRecordingSplitError:
    suggestion: str = (
        "Retry the task; it cuts the kept recording again without recording the lines."
        if kept
        else "Retry the task; no readable recording was kept, so its lines are recorded again."
    )
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_CLIP_INVALID,
        message="TTS document recording could not be split into valid line clips",
        suggestion=suggestion,
    )
    return TtsRecordingSplitError(context=context)


def _document_cancelled_error() -> TtsCancelledError:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.CANCELLED,
        message="TTS document was cancelled after its recording arrived",
        suggestion="Run synthesis again; it cuts a kept recording instead of recording the lines again.",
    )
    return TtsCancelledError(context=context)


def _kept_payload(result: EngineDocumentResult) -> dict[str, object]:
    cause: ErrorContext | None = result.incomplete_cause
    return {
        "parts": [[timing.request_id, timing.start_ms, timing.end_ms] for timing in result.parts],
        "incomplete": list(result.incomplete),
        "incomplete_cause": None
        if cause is None
        else {"code": cause.code.value, "message": cause.message, "suggestion": cause.suggestion},
    }


def _kept_fields(payload: object) -> tuple[tuple[PartTiming, ...], tuple[str, ...], ErrorContext | None]:
    match payload:
        case {"parts": list() as parts, "incomplete": list() as incomplete, "incomplete_cause": cause}:
            pass
        case _:
            message: str = "Kept document result has another shape"
            raise ValueError(message)
    if not all(isinstance(request_id, str) for request_id in incomplete):
        message = "Kept document result names a part that is not text"
        raise ValueError(message)
    return tuple(_kept_timing(part) for part in parts), tuple(incomplete), _kept_cause(cause)


def _kept_timing(part: object) -> PartTiming:
    match part:
        case [str() as request_id, int() | float() as start_ms, int() | float() as end_ms]:
            return PartTiming(request_id=request_id, start_ms=float(start_ms), end_ms=float(end_ms))
        case _:
            message: str = "Kept document part timing has another shape"
            raise ValueError(message)


def _kept_cause(cause: object) -> ErrorContext | None:
    match cause:
        case None:
            return None
        case {"code": str() as code, "message": str() as message, "suggestion": str() as suggestion}:
            return ErrorContext(code=ErrorCode(code), message=message, suggestion=suggestion)
        case _:
            error: str = "Kept document incomplete cause has another shape"
            raise ValueError(error)


def _assembly_error() -> TtsClipValidationError:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_CLIP_INVALID,
        message="TTS chunks could not be assembled into one valid clip",
        suggestion="Retry the request or inspect the shared audio assembler.",
    )
    return TtsClipValidationError(context=context)


def _raise_closed() -> Never:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_CONFIG_INVALID,
        message="TTS service is closed",
        suggestion="Create one new run-scoped TTS service.",
    )
    raise TtsConfigError(context=context)
