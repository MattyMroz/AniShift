from __future__ import annotations

import asyncio
import errno
import io
import subprocess
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from conftest import HANG_GUARD_S, part_timings
from elevenreader_fakes import (
    ADAM_ID,
    BREAK,
    FRONCZEWSKI_ID,
    READ_ID,
    READS_URL,
    TOKEN,
    FakePage,
    FakeSession,
    FakeSite,
    audio_frame,
    document_trace,
    fake_engine,
    fake_profile,
    mp3_frames,
    read_id_of,
    read_url,
    stream_frames,
    tts_config,
)
from loguru import logger as loguru_logger

from anishift.services.tts import (
    AudioFormat,
    AvailabilityStatus,
    DocumentPart,
    DocumentSynthesisRequest,
    DocumentTtsEngine,
    EngineDocumentResult,
    SynthesisRequest,
    TtsAuthError,
    TtsCancellation,
    TtsCancelledError,
    TtsClipValidationError,
    TtsError,
    TtsInputError,
    TtsProviderUnavailableError,
    TtsTimeoutError,
    TtsUnsupportedError,
    TtsVoiceError,
)
from anishift.services.tts.engines.elevenreader import (
    CLEANUP_WARNING,
    MAX_PARALLEL_DOCUMENTS,
    ElevenReaderTtsEngine,
    host,
    hub,
    read_session,
    service,
)
from anishift.services.tts.engines.elevenreader import browser as browser_module
from anishift.services.tts.engines.elevenreader import config as config_module
from anishift.services.tts.engines.elevenreader.api_backend import (
    app_check_due,
    save_app_check_renewal,
    save_cleanup,
    write_session,
)
from anishift.services.tts.engines.elevenreader.browser import ChromeBusyError
from anishift.services.tts.engines.elevenreader.config import (
    copies_dir,
    copy_root,
    hub_lock_file,
    lock_file,
    profile_dir,
)
from anishift.services.tts.engines.elevenreader.host import RENEWAL_HINT, RENEWAL_MESSAGE, ProcessLock
from anishift.services.tts.engines.elevenreader.recorder import StreamRecorder
from anishift.services.tts.engines.elevenreader.redo import read_parts
from anishift.services.tts.engines.elevenreader.service import document_text
from anishift.services.tts.engines.elevenreader.types import (
    AccountCleanup,
    AccountSettings,
    AlignmentChunk,
    LibraryState,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine, Iterator
    from pathlib import Path

    from loguru import Message

pytestmark = pytest.mark.unit

TEXTS = ("Pierwsza kwestia.", "Druga [kwestia].")
UNREADABLE_PARTS = ("", "   ", "…", " … ", 'Raz <break time="1s"/> dwa', "Raz <BREAK/>", "Raz <break dwa")
HUB_THREAD = "anishift-elevenreader"

type EngineFor = Callable[..., ElevenReaderTtsEngine]


@pytest.fixture(autouse=True)
def _fast_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "POLL_S", 0.001)
    monkeypatch.setattr(service, "END_IDLE_S", 0.0)
    monkeypatch.setattr(service, "START_TIMEOUT_S", 0.02)
    monkeypatch.setattr(service, "STALL_S", 0.1)
    monkeypatch.setattr(service, "SPEED_CHECK_S", 0.0)


@pytest.fixture
def engine_for(tmp_path: Path) -> Iterator[EngineFor]:
    created: list[ElevenReaderTtsEngine] = []

    def make(site: FakeSite, *, voice_id: str = "fronczewski") -> ElevenReaderTtsEngine:
        engine: ElevenReaderTtsEngine = fake_engine(tmp_path, site, voice_id=voice_id)
        created.append(engine)
        return engine

    yield make
    for engine in created:
        asyncio.run(engine.close())


def _run[T](work: Coroutine[object, object, T]) -> T:
    return asyncio.run(work)


def _request(
    tmp_path: Path,
    *,
    texts: tuple[str, ...] = TEXTS,
    voice_id: str = "fronczewski",
    deadline_s: float = 60.0,
    name: str = "recording",
) -> DocumentSynthesisRequest:
    return DocumentSynthesisRequest(
        request_id="episode:document:0",
        parts=tuple(DocumentPart(request_id=f"line-{index}", text=text) for index, text in enumerate(texts)),
        voice_id=voice_id,
        provider_model_id="eleven_v4",
        options={},
        recording=tmp_path / "rec" / f"{name}.mp3",
        deadline_s=deadline_s,
    )


async def _record(engine: ElevenReaderTtsEngine, request: DocumentSynthesisRequest) -> EngineDocumentResult:
    return await engine.synthesize_document(request, cancel=TtsCancellation())


async def _record_past(
    engine: ElevenReaderTtsEngine, site: FakeSite, request: DocumentSynthesisRequest, seconds: float
) -> EngineDocumentResult:
    recording = asyncio.create_task(_record(engine, request))
    await asyncio.to_thread(site.hung.wait)
    loop: asyncio.AbstractEventLoop = engine._hub._loop
    loop.call_soon_threadsafe(setattr, loop, "time", lambda: time.monotonic() + seconds)
    return await recording


def _assert_cleaned(site: FakeSite) -> None:
    assert site.account["default_voice_id"] == "previous-voice"
    assert site.account["playback_speed_rate"] == 1.5
    assert site.account["theme"] == "dark"
    assert site.deleted == [f"https://api.elevenlabs.io/v1/reader/reads/{READ_ID}"]


def _in_thread(
    pool: ThreadPoolExecutor,
    engine: ElevenReaderTtsEngine,
    request: DocumentSynthesisRequest,
    cancel: TtsCancellation | None = None,
) -> Future[EngineDocumentResult]:
    token: TtsCancellation = cancel or TtsCancellation()
    return pool.submit(asyncio.run, engine.synthesize_document(request, cancel=token))


def _wait_until(condition: Callable[[], bool]) -> None:
    deadline: float = time.monotonic() + HANG_GUARD_S
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.005)


def _hub_threads() -> int:
    return sum(thread.name == HUB_THREAD for thread in threading.enumerate())


def test_engine_satisfies_document_protocol_with_document_limit(engine_for: EngineFor) -> None:
    engine = engine_for(FakeSite())

    assert isinstance(engine, DocumentTtsEngine)
    assert engine.capabilities.reads_documents
    assert engine.capabilities.supports_concurrency
    assert engine.capabilities.native_output_formats == (AudioFormat.MP3,)
    assert engine.synthesis_profile.provider_source_format is AudioFormat.WAV
    assert engine.synthesis_profile.resolved_voice_id == FRONCZEWSKI_ID


def test_synthesize_document_success_returns_ordered_timings_and_cleans_account(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS)
    request = _request(tmp_path)

    result = _run(_record(engine_for(site), request))

    assert [timing.request_id for timing in result.parts] == ["line-0", "line-1"]
    assert result.parts[0].end_ms <= result.parts[1].start_ms
    assert result.recording == request.recording
    assert request.recording.stat().st_size > 0
    assert result.format is AudioFormat.MP3
    assert result.voice_id == FRONCZEWSKI_ID
    assert result.provider_model_id == "eleven_v4"
    assert site.uploaded == ["Pierwsza kwestia.\n\n…\n\nDruga (kwestia).\n"]
    assert "set_page_speed" in site.events
    _assert_cleaned(site)
    assert site.pages[0].closed
    assert not site.pages[0].watching
    assert site.sessions[0].alive


def test_synthesize_document_sets_voice_and_speed_before_opening_document(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS)

    _run(_record(engine_for(site, voice_id="adam"), _request(tmp_path, voice_id="adam")))

    assert site.events.index("set_account") < site.events.index("open_document")
    assert site.events.index("upload") < site.events.index("set_account")


def test_synthesize_document_signed_in_records_session(tmp_path: Path, engine_for: EngineFor) -> None:
    _run(_record(engine_for(FakeSite(texts=TEXTS)), _request(tmp_path)))

    record = read_session(tmp_path)
    assert record is not None
    assert record.signed_in


def test_synthesize_document_signed_out_raises_auth_error_and_records_session(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(library=LibraryState.SIGNED_OUT)

    with pytest.raises(TtsAuthError) as error:
        _run(_record(engine_for(site), _request(tmp_path)))

    assert "Zaloguj (otwórz okno Chrome)" in error.value.context.suggestion
    assert "upload" not in site.events
    record = read_session(tmp_path)
    assert record is not None
    assert not record.signed_in


def test_synthesize_document_default_browser_starts_one_chrome_session_on_the_profile_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    site = FakeSite(library=LibraryState.SIGNED_OUT)
    roots: list[Path] = []

    def session(root: Path, *, headless: bool) -> FakeSession:
        assert headless
        roots.append(root)
        created: FakeSession = FakeSession(site)
        site.sessions.append(created)
        return created

    async def window(root: Path, wait_s: float) -> None:
        raise AssertionError((root, wait_s))

    monkeypatch.setattr(browser_module, "ChromeSession", session)
    monkeypatch.setattr(browser_module, "hidden_window", window)
    fake_profile(tmp_path)
    save_app_check_renewal(tmp_path, datetime.now(UTC))
    engine = ElevenReaderTtsEngine(tts_config(tmp_path))

    try:
        with pytest.raises(TtsAuthError):
            _run(_record(engine, _request(tmp_path)))
    finally:
        _run(engine.close())

    assert roots == [tts_config(tmp_path).elevenreader_profile_root]


def test_synthesize_document_without_renewal_renews_app_check_before_the_recording_browser(tmp_path: Path) -> None:
    site = FakeSite(texts=TEXTS)
    engine = fake_engine(tmp_path, site, renewed=False)
    started_at: datetime = datetime.now(UTC)

    try:
        _run(_record(engine, _request(tmp_path)))
    finally:
        _run(engine.close())

    assert site.events[:9] == [
        "start_browser",
        "open_library",
        "forget_app_check",
        "close_browser",
        "window",
        "start_browser",
        "open_library",
        "read_app_check",
        "open_library",
    ]
    assert site.events.count("window") == 1
    assert site.events.index("read_app_check") < site.events.index("upload")
    assert len(site.sessions) == 2
    record = read_session(tmp_path)
    assert record is not None
    assert record.app_check_renewed_at is not None
    assert record.app_check_renewed_at >= started_at


def test_synthesize_document_renewal_in_a_windowed_browser_records_in_the_checked_tab(tmp_path: Path) -> None:
    site = FakeSite(texts=TEXTS, windowed=True)
    engine = fake_engine(tmp_path, site, renewed=False)

    try:
        _run(_record(engine, _request(tmp_path)))
    finally:
        _run(engine.close())

    assert "browser_exited" not in site.events[: site.events.index("upload")]
    assert len(site.sessions) == 2
    assert not app_check_due(tmp_path)


def test_synthesize_document_renewed_within_a_day_opens_no_window(tmp_path: Path) -> None:
    site = FakeSite(texts=TEXTS)
    save_app_check_renewal(tmp_path, datetime.now(UTC) - timedelta(hours=23))
    engine = fake_engine(tmp_path, site, renewed=False)

    try:
        _run(_record(engine, _request(tmp_path)))
    finally:
        _run(engine.close())

    assert "window" not in site.events
    assert "forget_app_check" not in site.events
    assert len(site.sessions) == 1


def test_synthesize_document_renewed_a_day_ago_restarts_the_lone_browser_to_renew(tmp_path: Path) -> None:
    site = FakeSite(texts=TEXTS)
    engine = fake_engine(tmp_path, site)

    try:
        _run(_record(engine, _request(tmp_path)))
        save_app_check_renewal(tmp_path, datetime.now(UTC) - timedelta(days=1))
        _run(_record(engine, _request(tmp_path, name="second")))
    finally:
        _run(engine.close())

    assert site.events.count("window") == 1
    assert site.sessions[0].closed
    assert site.sessions[1].closed
    assert len(site.sessions) == 3
    assert not app_check_due(tmp_path)


def test_synthesize_document_window_without_new_pass_fails_permanently_once(tmp_path: Path) -> None:
    site = FakeSite(texts=TEXTS, app_check_issued_ms=time.time() * 1000 - 1000, window_renews=False)
    engine = fake_engine(tmp_path, site, renewed=False)

    try:
        with pytest.raises(TtsAuthError) as raised:
            _run(_record(engine, _request(tmp_path)))
    finally:
        _run(engine.close())

    assert raised.value.context.message == RENEWAL_MESSAGE
    assert raised.value.context.suggestion == RENEWAL_HINT
    assert site.events.count("window") == 1
    assert "upload" not in site.events
    assert app_check_due(tmp_path)


def test_synthesize_document_unavailable_library_stops_its_browser_and_next_attempt_starts_one(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, library=LibraryState.UNAVAILABLE)
    engine = engine_for(site)

    with pytest.raises(TtsProviderUnavailableError) as error:
        _run(_record(engine, _request(tmp_path)))

    assert error.value.retry_after_s == 60.0
    assert site.pages[0].closed
    assert site.sessions[0].closed
    site.library = LibraryState.READY

    _run(_record(engine, _request(tmp_path)))

    assert site.sessions[0].closed
    assert site.sessions[1].alive


def test_synthesize_document_account_ignoring_voice_raises_voice_error_and_cleans(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, ignore_voice=True)

    with pytest.raises(TtsVoiceError):
        _run(_record(engine_for(site), _request(tmp_path)))

    _assert_cleaned(site)
    assert "open_document" not in site.events


def test_synthesize_document_stream_without_voice_raises_voice_error(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite(texts=TEXTS, voice_in_url=False)

    with pytest.raises(TtsVoiceError):
        _run(_record(engine_for(site), _request(tmp_path)))

    _assert_cleaned(site)


def test_synthesize_document_v2_stream_raises_transient_error_and_stops_its_browser(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, listening_speed=3.0)

    with pytest.raises(TtsProviderUnavailableError, match="Eleven v2"):
        _run(_record(engine_for(site), _request(tmp_path)))

    _assert_cleaned(site)
    assert site.pages[0].closed
    assert site.sessions[0].closed


def test_synthesize_document_other_length_than_uploaded_only_warns(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite(texts=TEXTS, char_count=10_000, player_done=True)

    result = _run(_record(engine_for(site), _request(tmp_path)))

    assert all(timing.spoken for timing in result.parts)
    assert result.incomplete == ()
    assert len(site.uploaded) == 1
    _assert_cleaned(site)


def test_synthesize_document_silent_chunk_leaves_only_its_lines_unspoken(tmp_path: Path, engine_for: EngineFor) -> None:
    texts = ("Pierwsza kwestia.", "Druga kwestia, która ma sporo liter.", "Trzecia kwestia.")
    frames: list[str] = [
        audio_frame(f"{texts[0]} {BREAK} … {BREAK} ", frames=22, fill=1),
        audio_frame(f"{texts[1]} {BREAK} … {BREAK} ", frames=1, fill=2, step_ms=1.0),
        audio_frame(f'{texts[2]} <break time="2s"/>', frames=22, fill=3),
    ]
    site = FakeSite(texts=texts, frames=frames)

    result = _run(_record(engine_for(site), _request(tmp_path, texts=texts)))

    assert [timing.spoken for timing in result.parts] == [True, False, True]
    _assert_cleaned(site)


def test_synthesize_document_lines_joined_by_the_server_keep_both_parts(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite(texts=TEXTS, frames=stream_frames(("Pierwsza kwestia. Druga (kwestia).",)))

    result = _run(_record(engine_for(site), _request(tmp_path)))

    assert all(timing.spoken for timing in result.parts)
    assert result.incomplete == ()
    assert len(site.uploaded) == 1


def test_synthesize_document_without_audio_opens_the_document_again_then_times_out(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, send_audio=False)

    with pytest.raises(TtsTimeoutError, match="no audio"):
        _run(_record(engine_for(site), _request(tmp_path)))

    assert site.plays == 3
    assert site.events.count("open_document") == 3
    _assert_cleaned(site)
    assert site.pages[0].closed


def test_synthesize_document_app_check_refusal_fails_at_once_without_play(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, refusal="AppCheck: 403 error. Attempts allowed again after 01d:00m:00s")

    with pytest.raises(TtsAuthError, match="odrzucił przeglądarkę AniShift") as error:
        _run(_record(engine_for(site), _request(tmp_path)))

    assert error.value.context.details == {"console": site.refusal}
    assert site.plays == 0
    _assert_cleaned(site)


def test_synthesize_document_stalled_stream_keeps_the_speech_and_lists_what_its_redo_missed(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    frames: list[str] = [audio_frame("Pierwsza kwestia. " + BREAK, frames=3)]
    site = FakeSite(texts=TEXTS, frames=frames, char_count=10_000)

    result = _run(_record(engine_for(site), _request(tmp_path)))

    assert result.incomplete == ("line-1",)
    assert [timing.spoken for timing in result.parts] == [True, False]
    assert len(site.uploaded) == 2
    assert result.recording.read_bytes() == mp3_frames(3)
    assert sorted(path.name for path in result.recording.parent.iterdir()) == [
        "recording.mp3",
        "recording.stream.txt",
    ]


def test_synthesize_document_progress_reports_received_characters_on_engine_thread(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS)
    seen: list[tuple[int, int, int]] = []

    async def observe(received: int, total: int) -> None:
        seen.append((received, total, threading.get_ident()))

    base = _request(tmp_path)
    request = DocumentSynthesisRequest(
        request_id=base.request_id,
        parts=base.parts,
        voice_id=base.voice_id,
        provider_model_id=base.provider_model_id,
        options=base.options,
        recording=base.recording,
        deadline_s=base.deadline_s,
        progress=observe,
    )

    _run(_record(engine_for(site), request))

    assert seen
    assert seen[-1][:2] == (site.count(), site.count())
    assert {thread for _, _, thread in seen} == {threading.get_ident()}


def test_synthesize_document_cancel_while_waiting_stops_quickly_and_cleans(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, hang_on="open_document")
    engine = engine_for(site)
    cancel = TtsCancellation()

    async def scenario() -> float:
        started: float = time.monotonic()
        task = asyncio.create_task(engine.synthesize_document(_request(tmp_path), cancel=cancel))
        await asyncio.to_thread(site.hung.wait)
        cancel.cancel()
        with pytest.raises(TtsCancelledError):
            await task
        return time.monotonic() - started

    elapsed: float = _run(scenario())

    assert elapsed < 2.0
    _assert_cleaned(site)
    assert site.pages[0].closed


@pytest.mark.parametrize("hung", ["set_page_speed", "press_play", "check_page_speed", "player_state"])
def test_synthesize_document_cancel_while_page_hangs_stops_quickly_and_cleans(
    tmp_path: Path, engine_for: EngineFor, hung: str
) -> None:
    site = FakeSite(texts=TEXTS, char_count=10_000, hang_on=hung)
    engine = engine_for(site)
    cancel = TtsCancellation()

    async def scenario() -> None:
        async with asyncio.timeout(HANG_GUARD_S):
            task = asyncio.create_task(engine.synthesize_document(_request(tmp_path), cancel=cancel))
            await asyncio.to_thread(site.hung.wait)
            cancel.cancel()
            with pytest.raises(TtsCancelledError):
                await task

    _run(scenario())

    _assert_cleaned(site)
    assert site.pages[0].closed


def test_synthesize_document_hung_page_times_out_at_deadline_and_cleans(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite(texts=TEXTS, char_count=10_000, hang_on="press_play")

    async def scenario() -> None:
        async with asyncio.timeout(HANG_GUARD_S):
            await _record_past(engine_for(site), site, _request(tmp_path, deadline_s=60.0), 60.0)

    with pytest.raises(TtsTimeoutError, match="deadline"):
        _run(scenario())

    _assert_cleaned(site)
    assert site.pages[0].closed


def test_synthesize_document_task_cancelled_still_cleans_and_closes_tab(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite(texts=TEXTS, hang_on="open_document")
    engine = engine_for(site)

    async def scenario() -> None:
        task = asyncio.create_task(_record(engine, _request(tmp_path)))
        await asyncio.to_thread(site.hung.wait)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    _run(scenario())

    _assert_cleaned(site)
    assert site.pages[0].closed


def test_synthesize_document_cancel_during_upload_deletes_document_found_by_title(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, hang_on="upload")
    engine = engine_for(site)
    cancel = TtsCancellation()

    async def scenario() -> None:
        task = asyncio.create_task(engine.synthesize_document(_request(tmp_path), cancel=cancel))
        await asyncio.to_thread(site.hung.wait)
        cancel.cancel()
        with pytest.raises(TtsCancelledError):
            await task

    _run(scenario())

    assert site.deleted == [f"{READS_URL}/{READ_ID}"]
    assert site.reads == []
    record = read_session(tmp_path)
    assert record is not None
    assert not record.cleanup_pending
    assert site.pages[0].closed


def test_synthesize_document_task_cancelled_during_upload_deletes_document_found_by_title(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, hang_on="upload")
    engine = engine_for(site)

    async def scenario() -> None:
        task = asyncio.create_task(_record(engine, _request(tmp_path)))
        await asyncio.to_thread(site.hung.wait)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    _run(scenario())

    assert site.deleted == [f"{READS_URL}/{READ_ID}"]
    assert site.pages[0].closed


def test_synthesize_document_cancel_during_upload_before_document_appears_keeps_saved_trace(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, hang_on="upload")
    engine = engine_for(site)
    cancel = TtsCancellation()

    async def scenario() -> None:
        task = asyncio.create_task(engine.synthesize_document(_request(tmp_path), cancel=cancel))
        await asyncio.to_thread(site.hung.wait)
        site.reads.clear()
        cancel.cancel()
        with pytest.raises(TtsCancelledError):
            await task
        await engine.close()

    _run(scenario())

    record = read_session(tmp_path)
    assert record is not None
    assert record.delete_document
    assert READ_ID not in (tmp_path / "session.json").read_text(encoding="utf-8")


def test_saved_document_trace_is_cleaned_by_next_engine_before_upload(tmp_path: Path, engine_for: EngineFor) -> None:
    first = FakeSite(texts=TEXTS, hang_on="upload", failing={"list_reads"})
    engine = engine_for(first)
    cancel = TtsCancellation()

    async def interrupted() -> None:
        task = asyncio.create_task(engine.synthesize_document(_request(tmp_path), cancel=cancel))
        await asyncio.to_thread(first.hung.wait)
        cancel.cancel()
        with pytest.raises(TtsCancelledError):
            await task
        await engine.close()

    _run(interrupted())
    saved = read_session(tmp_path)
    assert saved is not None
    assert saved.delete_document
    second = FakeSite(texts=TEXTS, reads=[READ_ID])

    _run(_record(engine_for(second), _request(tmp_path)))

    assert second.events.index("list_reads") < second.events.index("upload")
    assert second.deleted == [f"{READS_URL}/{READ_ID}", f"{READS_URL}/{READ_ID}"]
    record = read_session(tmp_path)
    assert record is not None
    assert not record.cleanup_pending


def test_failed_restore_is_saved_and_run_by_next_engine_after_its_recording(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    first = FakeSite(texts=TEXTS, failing={"restore_account"})
    engine = engine_for(first)
    _run(_record(engine, _request(tmp_path)))
    _run(engine.close())
    saved = read_session(tmp_path)
    assert saved is not None
    assert saved.restore == AccountSettings(voice_id="previous-voice", speed=1.5)
    assert not saved.delete_document
    second = FakeSite(texts=TEXTS, account={"default_voice_id": FRONCZEWSKI_ID, "playback_speed_rate": 1.0})

    _run(_record(engine_for(second), _request(tmp_path, name="second")))

    assert second.events.index("upload") < second.events.index("restore_account")
    assert second.account["default_voice_id"] == "previous-voice"
    assert second.account["playback_speed_rate"] == 1.5
    record = read_session(tmp_path)
    assert record is not None
    assert not record.cleanup_pending


def test_synthesize_document_unwritable_recording_raises_clip_error_without_waiting_for_stall(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    engine_for: EngineFor,
) -> None:
    monkeypatch.setattr(service, "STALL_S", 300.0)
    monkeypatch.setattr(service, "StreamRecorder", lambda output: StreamRecorder(_FullDisk()))
    site = FakeSite(texts=TEXTS)
    started: float = time.monotonic()

    with pytest.raises(TtsClipValidationError) as error:
        _run(_record(engine_for(site), _request(tmp_path)))

    assert time.monotonic() - started < 2.0
    assert error.value.context.details == {"error_class": "OSError", "errno": errno.ENOSPC}
    _assert_cleaned(site)


class _FullDisk(io.BytesIO):
    def write(self, data: object) -> int:
        raise OSError(errno.ENOSPC, "No space left on device")


@pytest.mark.parametrize("text", UNREADABLE_PARTS)
def test_synthesize_document_part_unreadable_as_paragraph_is_refused_without_browser(
    tmp_path: Path, engine_for: EngineFor, text: str
) -> None:
    site = FakeSite()

    with pytest.raises(TtsInputError) as error:
        _run(_record(engine_for(site), _request(tmp_path, texts=("Dobrze.", text))))

    assert error.value.context.details == {"request_id": "line-1"}
    assert site.sessions == []
    assert site.uploaded == []


@pytest.mark.parametrize("text", UNREADABLE_PARTS)
def test_validate_part_unreadable_as_paragraph_raises_input_error(engine_for: EngineFor, text: str) -> None:
    site = FakeSite()

    with pytest.raises(TtsInputError) as error:
        engine_for(site).validate_part(DocumentPart(request_id="line-7", text=text))

    assert error.value.context.details == {"request_id": "line-7"}
    assert site.sessions == []


@pytest.mark.parametrize("text", ["Zobacz filmik…", "Raz [dwa].", "  Trzy\ncztery.  "])
def test_validate_part_readable_paragraph_accepts_part(engine_for: EngineFor, text: str) -> None:
    engine_for(FakeSite()).validate_part(DocumentPart(request_id="line-0", text=text))


def test_synthesize_document_cancelled_before_start_opens_no_browser(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite()
    cancel = TtsCancellation()
    cancel.cancel()

    with pytest.raises(TtsCancelledError):
        _run(engine_for(site).synthesize_document(_request(tmp_path), cancel=cancel))

    assert site.sessions == []


def test_synthesize_document_after_close_is_refused_without_browser(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite()
    engine = engine_for(site)
    _run(engine.close())

    with pytest.raises(TtsProviderUnavailableError, match="closed"):
        _run(_record(engine, _request(tmp_path)))

    assert site.sessions == []


def test_failed_delete_stays_pending_and_runs_before_next_upload(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite(texts=TEXTS, failing={"delete_read"})
    engine = engine_for(site)

    async def scenario() -> None:
        await _record(engine, _request(tmp_path))
        site.failing.clear()
        site.events.clear()
        await _record(engine, _request(tmp_path, name="second"))

    _run(scenario())

    assert site.events.index("delete_read") < site.events.index("upload")
    assert site.deleted == [read_url(0), read_url(1)]


def test_close_runs_pending_cleanup_while_browser_lives(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite(texts=TEXTS, failing={"delete_read"})
    engine = engine_for(site)

    async def scenario() -> None:
        await _record(engine, _request(tmp_path))
        site.failing.clear()
        await engine.close()

    _run(scenario())

    assert len(site.deleted) == 1
    assert site.sessions[0].closed


def test_close_with_cleanup_failing_for_good_warns_owner(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite(texts=TEXTS, failing={"delete_read", "restore_account"})
    engine = engine_for(site)
    captured: list[Message] = []
    handler_id: int = loguru_logger.add(captured.append, format="{message} {extra}", level="DEBUG")

    async def scenario() -> None:
        await _record(engine, _request(tmp_path))
        await engine.close()

    try:
        _run(scenario())
    finally:
        loguru_logger.remove(handler_id)

    warnings: list[str] = [str(message) for message in captured if CLEANUP_WARNING in str(message)]
    assert len(warnings) == 1
    assert "restore_settings" in warnings[0]
    assert "delete_read" in warnings[0]
    assert site.sessions[0].closed
    record = read_session(tmp_path)
    assert record is not None
    assert record.restore == AccountSettings(voice_id="previous-voice", speed=1.5)
    assert record.delete_document


class _BrokenTabPage(FakePage):
    async def close(self) -> None:
        await super().close()
        message: str = "tab gone"
        raise RuntimeError(message)


def test_synthesize_document_tab_close_breaking_still_frees_the_recording_slot(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, listening_speed=3.0, page_type=_BrokenTabPage)
    engine = engine_for(site)

    with pytest.raises(RuntimeError, match="tab gone"):
        _run(_record(engine, _request(tmp_path)))

    _assert_cleaned(site)
    assert site.sessions[0].alive
    site.page_type = FakePage
    site.listening_speed = 1.0

    async def other_voice() -> EngineDocumentResult:
        async with asyncio.timeout(HANG_GUARD_S):
            return await _record(engine_for(site, voice_id="adam"), _request(tmp_path, voice_id="adam"))

    assert _run(other_voice()).voice_id == ADAM_ID


def test_synthesize_document_cleanup_breaking_unexpectedly_still_closes_tab(
    tmp_path: Path,
    engine_for: EngineFor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(page: object, cleanup: object, *, restore: bool) -> None:
        message: str = "cleanup bug"
        raise RuntimeError(message)

    site = FakeSite(texts=TEXTS, listening_speed=3.0)
    engine = engine_for(site)

    with monkeypatch.context() as patch:
        patch.setattr(hub, "clean_account", broken)
        with pytest.raises(RuntimeError, match="cleanup bug"):
            _run(_record(engine, _request(tmp_path)))

    assert site.pages[0].closed
    assert site.sessions[0].closed


def test_logs_never_contain_token_read_id_or_stream_address(tmp_path: Path) -> None:
    captured: list[Message] = []
    handler_id: int = loguru_logger.add(captured.append, format="{message} {extra}", level="DEBUG")

    async def scenario() -> None:
        engine = fake_engine(tmp_path, FakeSite(texts=TEXTS))
        await _record(engine, _request(tmp_path))
        await engine.close()
        failing = fake_engine(tmp_path, FakeSite(texts=TEXTS, failing={"delete_read", "restore_account"}))
        await _record(failing, _request(tmp_path, name="second"))
        await failing.close()

    try:
        _run(scenario())
    finally:
        loguru_logger.remove(handler_id)

    text: str = "\n".join(str(message) for message in captured)
    assert captured
    assert TOKEN not in text
    assert READ_ID not in text
    assert "wss://" not in text
    assert str(tmp_path) not in text


def test_two_engines_on_two_threads_record_together_in_browsers_of_the_profile_and_its_copy(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, held={0, 1})
    first, second = engine_for(site), engine_for(site)

    with ThreadPoolExecutor(max_workers=2) as pool:
        recordings = [
            _in_thread(pool, engine, _request(tmp_path, name=name))
            for engine, name in ((first, "first"), (second, "second"))
        ]
        _wait_until(lambda: site.streams == 2)
        site.held.clear()
        results = [recording.result(timeout=HANG_GUARD_S) for recording in recordings]

    assert [session.root for session in site.sessions] == [tmp_path, copy_root(tmp_path, 1)]
    assert len(site.pages) == 2
    assert all([timing.request_id for timing in result.parts] == ["line-0", "line-1"] for result in results)
    uploads: list[int] = [index for index, event in enumerate(site.events) if event == "upload"]
    streams: list[int] = [index for index, event in enumerate(site.events) if event.startswith("stream_")]
    assert streams[0] < uploads[1]
    assert sorted(site.deleted) == sorted([read_url(0), read_url(1)])
    assert site.events.count("restore_account") == 1


def test_profile_browser_start_copies_the_profile_without_caches_and_last_close_deletes_the_copies(
    tmp_path: Path,
) -> None:
    site = FakeSite(texts=TEXTS)
    engine = fake_engine(tmp_path, site)
    copies: list[Path] = [profile_dir(copy_root(tmp_path, slot)) for slot in range(1, MAX_PARALLEL_DOCUMENTS)]

    try:
        _run(_record(engine, _request(tmp_path)))

        assert [(copy / "Default" / "Cookies").read_text(encoding="utf-8") for copy in copies] == ["signed-in"] * len(
            copies
        )
        assert all((copy / "Local State").is_file() for copy in copies)
        assert not any((copy / "Default" / "Cache").exists() for copy in copies)
    finally:
        _run(engine.close())

    assert len(copies) == MAX_PARALLEL_DOCUMENTS - 1
    assert not copies_dir(tmp_path).exists()


def test_profile_held_by_another_browser_refuses_the_copy_as_busy(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite(texts=TEXTS)
    engine = engine_for(site)
    holder = ProcessLock(lock_file(tmp_path))
    assert holder.acquire()

    try:
        with pytest.raises(ChromeBusyError):
            _run(_record(engine, _request(tmp_path)))
    finally:
        holder.release()

    assert site.sessions == []


def test_profile_copy_held_by_another_process_refuses_the_refresh_as_busy(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS)
    engine = engine_for(site)
    holder = ProcessLock(lock_file(copy_root(tmp_path, 1)))
    assert holder.acquire()

    try:
        with pytest.raises(ChromeBusyError):
            _run(_record(engine, _request(tmp_path)))
    finally:
        holder.release()

    assert site.sessions == []


def test_closing_host_keeps_the_profile_copy_another_process_records_on(tmp_path: Path) -> None:
    site = FakeSite(texts=TEXTS)
    engine = fake_engine(tmp_path, site)
    held: Path = copy_root(tmp_path, 1)
    holder = ProcessLock(lock_file(held))

    try:
        _run(_record(engine, _request(tmp_path)))
        assert holder.acquire()
        _run(engine.close())
        assert (profile_dir(held) / "Default" / "Cookies").read_text(encoding="utf-8") == "signed-in"
    finally:
        holder.release()

    assert sorted(path.name for path in copies_dir(tmp_path).iterdir()) == ["1"]


def test_host_holds_the_profile_from_its_first_browser_until_close_even_with_no_browser_alive(
    tmp_path: Path,
) -> None:
    site = FakeSite(texts=TEXTS, listening_speed=3.0)
    engine = fake_engine(tmp_path, site)
    other = ProcessLock(hub_lock_file(tmp_path))

    try:
        with pytest.raises(TtsProviderUnavailableError, match="Eleven v2"):
            _run(_record(engine, _request(tmp_path)))
        assert all(session.closed for session in site.sessions)
        assert not other.acquire()
    finally:
        _run(engine.close())

    assert other.acquire()
    other.release()


def test_second_host_on_a_held_profile_leaves_the_first_hosts_documents_and_copies(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    trace = document_trace(read_id="u:recording-elsewhere")
    save_cleanup(tmp_path, AccountCleanup(documents=[trace]))
    fake_profile(copy_root(tmp_path, 1))
    site = FakeSite(texts=TEXTS)
    engine = engine_for(site)
    first = ProcessLock(hub_lock_file(tmp_path))
    assert first.acquire()

    try:
        with pytest.raises(ChromeBusyError):
            _run(_record(engine, _request(tmp_path)))
        _run(engine.close())
    finally:
        first.release()

    record = read_session(tmp_path)
    assert record is not None
    assert [saved.read_id for saved in record.documents] == ["u:recording-elsewhere"]
    assert (profile_dir(copy_root(tmp_path, 1)) / "Default" / "Cookies").is_file()
    assert site.sessions == []
    assert site.deleted == []


def test_signed_out_profile_copy_fails_transiently_and_keeps_the_session_signed_in(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    class SignedOutCopyPage(FakePage):
        async def open_library(self) -> LibraryState:
            state: LibraryState = await super().open_library()
            assert self.session is not None
            return state if self.session.root == tmp_path else LibraryState.SIGNED_OUT

    site = FakeSite(texts=TEXTS, held={0}, page_type=SignedOutCopyPage)
    first, second = engine_for(site), engine_for(site)

    with ThreadPoolExecutor(max_workers=2) as pool:
        kept = _in_thread(pool, first, _request(tmp_path, name="first"))
        _wait_until(lambda: site.streams == 1)
        refused = _in_thread(pool, second, _request(tmp_path, name="second"))
        with pytest.raises(TtsProviderUnavailableError, match="copy is not signed in"):
            refused.result(timeout=HANG_GUARD_S)
        site.held.clear()
        kept.result(timeout=HANG_GUARD_S)

    record = read_session(tmp_path)
    assert record is not None
    assert record.signed_in


def test_close_after_a_failed_delete_in_a_stopped_browser_cleans_in_a_new_browser(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, listening_speed=3.0, failing={"delete_read"})
    engine = engine_for(site)

    with pytest.raises(TtsProviderUnavailableError, match="Eleven v2"):
        _run(_record(engine, _request(tmp_path)))
    assert site.sessions[0].closed
    site.failing.clear()
    _run(engine.close())

    assert site.deleted == [read_url(0)]
    assert len(site.sessions) == 2
    assert site.sessions[1].closed
    record = read_session(tmp_path)
    assert record is not None
    assert not record.cleanup_pending


def test_recording_beyond_the_document_limit_waits_for_a_free_browser(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite(texts=TEXTS, held=set(range(MAX_PARALLEL_DOCUMENTS + 1)))
    engines: list[ElevenReaderTtsEngine] = [engine_for(site) for _ in range(MAX_PARALLEL_DOCUMENTS + 1)]

    with ThreadPoolExecutor(max_workers=len(engines)) as pool:
        recordings = [
            _in_thread(pool, engine, _request(tmp_path, name=f"episode-{index}"))
            for index, engine in enumerate(engines)
        ]
        _wait_until(lambda: site.streams == MAX_PARALLEL_DOCUMENTS)
        time.sleep(0.2)
        assert site.streams == MAX_PARALLEL_DOCUMENTS
        site.held.clear()
        for recording in recordings:
            recording.result(timeout=HANG_GUARD_S)

    assert site.streams == MAX_PARALLEL_DOCUMENTS + 1
    assert len({session.root for session in site.sessions}) == MAX_PARALLEL_DOCUMENTS


def test_first_recording_ending_deletes_only_its_document_and_last_one_restores_account(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    stale: str = "u:stale"
    save_cleanup(tmp_path, AccountCleanup(documents=[document_trace(read_id=stale)]))
    site = FakeSite(texts=TEXTS, held={0, 1})
    first, second = engine_for(site), engine_for(site)

    with ThreadPoolExecutor(max_workers=2) as pool:
        earlier = _in_thread(pool, first, _request(tmp_path, name="first"))
        _wait_until(lambda: site.streams == 1)
        later = _in_thread(pool, second, _request(tmp_path, name="second"))
        _wait_until(lambda: site.streams == 2)
        assert site.deleted == [f"{READS_URL}/{stale}"]
        site.held.discard(0)
        earlier.result(timeout=HANG_GUARD_S)
        assert site.deleted == [f"{READS_URL}/{stale}", read_url(0)]
        assert site.account["default_voice_id"] == FRONCZEWSKI_ID
        midway = read_session(tmp_path)
        assert midway is not None
        assert midway.restore == AccountSettings(voice_id="previous-voice", speed=1.5)
        assert [trace.read_id for trace in midway.documents] == [read_id_of(1)]
        site.held.clear()
        later.result(timeout=HANG_GUARD_S)

    assert site.deleted == [f"{READS_URL}/{stale}", read_url(0), read_url(1)]
    assert site.account["default_voice_id"] == "previous-voice"
    record = read_session(tmp_path)
    assert record is not None
    assert not record.cleanup_pending


class _YieldingPage(FakePage):
    async def delete(self, url: str, token: str, *, action: str) -> None:
        await asyncio.sleep(0.05)
        await super().delete(url, token, action=action)

    async def close(self) -> None:
        await asyncio.sleep(0.05)
        await super().close()


def _end_together(site: FakeSite, tokens: list[TtsCancellation], ending: str) -> None:
    if ending == "finish":
        site.held.clear()
        return
    for token in tokens:
        token.cancel()


@pytest.mark.parametrize("ending", ["finish", "cancel"])
def test_recordings_ending_together_restore_account_once_both_left(
    tmp_path: Path, engine_for: EngineFor, ending: str
) -> None:
    site = FakeSite(texts=TEXTS, held={0, 1}, page_type=_YieldingPage)
    tokens: list[TtsCancellation] = [TtsCancellation(), TtsCancellation()]

    with ThreadPoolExecutor(max_workers=2) as pool:
        recordings = [
            _in_thread(pool, engine_for(site), _request(tmp_path, name=name), token)
            for name, token in zip(("first", "second"), tokens, strict=True)
        ]
        _wait_until(lambda: site.streams == 2)
        _end_together(site, tokens, ending)
        for recording in recordings:
            recording.exception(timeout=HANG_GUARD_S)

    assert site.account["default_voice_id"] == "previous-voice"
    assert site.account["playback_speed_rate"] == 1.5
    record = read_session(tmp_path)
    assert record is not None
    assert not record.cleanup_pending


class _SlowRestorePage(FakePage):
    async def post_json(self, url: str, token: str, data: dict[str, object], *, action: str) -> None:
        if action == "restore_account":
            self.site.events.append("restore_begin")
            self.site.hung.set()
            await asyncio.sleep(0.2)
        await super().post_json(url, token, data, action=action)


def test_recording_starting_while_last_one_restores_account_waits_for_the_restore(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, page_type=_SlowRestorePage)
    first, second = engine_for(site), engine_for(site)

    with ThreadPoolExecutor(max_workers=2) as pool:
        earlier = _in_thread(pool, first, _request(tmp_path, name="first"))
        assert site.hung.wait(timeout=HANG_GUARD_S)
        later = _in_thread(pool, second, _request(tmp_path, name="second"))
        earlier.result(timeout=HANG_GUARD_S)
        later.result(timeout=HANG_GUARD_S)

    restored: int = site.events.index("restore_account")
    uploads: list[int] = [index for index, event in enumerate(site.events) if event == "upload"]
    assert site.events.index("restore_begin") < restored < uploads[1]
    assert site.events.count("restore_account") == 2
    assert site.account["default_voice_id"] == "previous-voice"


def test_recording_in_another_voice_waits_until_active_recordings_finish(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite(texts=TEXTS, held={0})
    fronczewski, adam = engine_for(site), engine_for(site, voice_id="adam")

    with ThreadPoolExecutor(max_workers=2) as pool:
        earlier = _in_thread(pool, fronczewski, _request(tmp_path, name="first"))
        _wait_until(lambda: site.streams == 1)
        later = _in_thread(pool, adam, _request(tmp_path, voice_id="adam", name="second"))
        time.sleep(0.2)
        assert len(site.uploaded) == 1
        site.held.clear()
        results = [earlier.result(timeout=HANG_GUARD_S), later.result(timeout=HANG_GUARD_S)]

    assert [result.voice_id for result in results] == [FRONCZEWSKI_ID, ADAM_ID]
    sets: list[int] = [index for index, event in enumerate(site.events) if event == "set_account"]
    assert site.events.index("restore_account") < sets[1]
    assert site.account["default_voice_id"] == "previous-voice"


def test_cancelling_one_recording_stops_only_its_browser_and_keeps_the_other(
    tmp_path: Path, engine_for: EngineFor
) -> None:
    site = FakeSite(texts=TEXTS, held={0, 1})
    first, second = engine_for(site), engine_for(site)
    cancel = TtsCancellation()

    with ThreadPoolExecutor(max_workers=2) as pool:
        cancelled = _in_thread(pool, first, _request(tmp_path, name="first"), cancel)
        _wait_until(lambda: site.streams == 1)
        kept = _in_thread(pool, second, _request(tmp_path, name="second"))
        _wait_until(lambda: site.streams == 2)
        cancel.cancel()
        with pytest.raises(TtsCancelledError):
            cancelled.result(timeout=HANG_GUARD_S)
        assert site.deleted == [read_url(0)]
        assert [page.closed for page in site.pages] == [True, False]
        assert [session.alive for session in site.sessions] == [False, True]
        assert site.account["default_voice_id"] == FRONCZEWSKI_ID
        site.held.clear()
        kept.result(timeout=HANG_GUARD_S)

    _run(_record(first, _request(tmp_path, name="third")))

    assert [session.root for session in site.sessions] == [tmp_path, copy_root(tmp_path, 1), tmp_path]
    assert [session.alive for session in site.sessions] == [False, False, True]
    assert site.deleted == [read_url(0), read_url(1), read_url(2)]
    assert site.account["default_voice_id"] == "previous-voice"


def test_mono_pcm_runs_ffmpeg_without_a_console_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, object]] = []

    def run(command: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(options)
        return subprocess.CompletedProcess(command, 0, stdout=bytes(4))

    monkeypatch.setattr(host, "require_binary", lambda binary: tmp_path / binary.value)
    monkeypatch.setattr(subprocess, "run", run)

    pcm = host.mono_pcm(tmp_path / "take.mp3")

    assert list(pcm) == [0, 0]
    assert [call["creationflags"] for call in calls] == [getattr(subprocess, "CREATE_NO_WINDOW", 0)]


def test_recording_timed_out_before_speech_stops_only_its_browser(tmp_path: Path, engine_for: EngineFor) -> None:
    site = FakeSite(texts=TEXTS, held={0}, silent={1})
    first, second = engine_for(site), engine_for(site)

    with ThreadPoolExecutor(max_workers=2) as pool:
        kept = _in_thread(pool, second, _request(tmp_path, name="second"))
        _wait_until(lambda: site.streams == 1)
        expiring = _in_thread(pool, first, _request(tmp_path, name="first"))
        with pytest.raises(TtsTimeoutError, match="no audio"):
            expiring.result(timeout=HANG_GUARD_S)
        assert [session.alive for session in site.sessions] == [True, False]
        site.held.clear()
        kept.result(timeout=HANG_GUARD_S)

    _run(_record(first, _request(tmp_path, name="third")))

    assert len(site.sessions) == 2
    assert site.sessions[0].alive


def test_recording_reaching_its_deadline_after_speech_ends_with_what_came(
    tmp_path: Path, engine_for: EngineFor, monkeypatch: pytest.MonkeyPatch
) -> None:
    pause: Callable[[float], Coroutine[object, object, None]] = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda _: pause(0))
    monkeypatch.setattr(service, "POLL_S", 30.0)
    site = FakeSite(texts=TEXTS, hang_on="check_page_speed")

    result = _run(_record_past(engine_for(site), site, _request(tmp_path, deadline_s=60.0), 30.0))

    assert all(timing.spoken for timing in result.parts)
    assert site.sessions[0].alive


def test_last_engine_closing_stops_browser_and_host_thread(tmp_path: Path) -> None:
    threads: int = _hub_threads()
    site = FakeSite(texts=TEXTS)
    first, second = fake_engine(tmp_path, site), fake_engine(tmp_path, site)
    _run(_record(first, _request(tmp_path)))

    _run(first.close())

    assert site.sessions[0].alive
    assert _hub_threads() == threads + 1

    _run(second.close())

    assert site.sessions[0].closed
    assert _hub_threads() == threads


def test_synthesize_single_request_is_unsupported(tmp_path: Path, engine_for: EngineFor) -> None:
    request = SynthesisRequest(
        request_id="line-0",
        text="Tekst.",
        voice_id="fronczewski",
        provider_model_id="eleven_v4",
        native_rate=None,
        native_volume=None,
        native_pitch=None,
        options={},
        destination=tmp_path / "clip.mp3",
        deadline_s=1.0,
    )

    with pytest.raises(TtsUnsupportedError):
        _run(engine_for(FakeSite()).synthesize(request, cancel=TtsCancellation()))


@pytest.mark.parametrize(
    ("change", "error_type"),
    [
        ({"voice_id": ADAM_ID}, TtsInputError),
        ({"voice_id": "dallin"}, TtsVoiceError),
        ({"provider_model_id": "eleven_v2"}, TtsInputError),
        ({"options": {"stability": 0.5}}, TtsUnsupportedError),
    ],
)
def test_synthesize_document_invalid_request_is_refused_without_browser(
    tmp_path: Path,
    engine_for: EngineFor,
    change: dict[str, object],
    error_type: type[TtsError],
) -> None:
    site = FakeSite()
    base = _request(tmp_path)
    values: dict[str, object] = {
        "request_id": base.request_id,
        "parts": base.parts,
        "voice_id": base.voice_id,
        "provider_model_id": base.provider_model_id,
        "options": base.options,
        "recording": base.recording,
        "deadline_s": base.deadline_s,
    }
    values.update(change)
    request = DocumentSynthesisRequest(**values)  # type: ignore[arg-type]

    with pytest.raises(error_type):
        _run(_record(engine_for(site), request))

    assert site.sessions == []


def test_availability_without_chrome_reports_missing_binary(
    monkeypatch: pytest.MonkeyPatch, engine_for: EngineFor
) -> None:
    monkeypatch.setattr(config_module, "find_chrome", lambda: None)

    availability = _run(engine_for(FakeSite()).availability())

    assert availability.status is AvailabilityStatus.MISSING_BINARY


@pytest.mark.parametrize(
    ("signed_in", "status"), [(True, AvailabilityStatus.READY), (False, AvailabilityStatus.MISSING_KEY)]
)
def test_availability_live_reads_saved_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    engine_for: EngineFor,
    signed_in: bool,
    status: AvailabilityStatus,
) -> None:
    monkeypatch.setattr(config_module, "find_chrome", lambda: tmp_path / "chrome.exe")
    write_session(tmp_path, signed_in=signed_in)

    availability = _run(engine_for(FakeSite()).availability(live=True))

    assert availability.status is status
    assert [voice.id for voice in availability.voices] == [FRONCZEWSKI_ID, ADAM_ID]


def test_availability_live_without_saved_session_reports_missing_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    engine_for: EngineFor,
) -> None:
    monkeypatch.setattr(config_module, "find_chrome", lambda: tmp_path / "chrome.exe")

    availability = _run(engine_for(FakeSite()).availability(live=True))

    assert availability.status is AvailabilityStatus.MISSING_KEY


def test_package_import_does_not_load_playwright() -> None:
    script = (
        "import sys\n"
        "import anishift.services.tts.engines.elevenreader\n"
        "loaded = [name for name in sys.modules if name.startswith('playwright')]\n"
        "if loaded:\n"
        "    raise SystemExit(','.join(loaded))\n"
    )

    completed = subprocess.run(  # noqa: S603
        [sys.executable, "-c", script],
        capture_output=True,
        check=False,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[śmiech] No [tak]", "(śmiech) No (tak)"),
        ("Dwie\n linie\t i  spacje ", "Dwie linie i spacje"),
        ("Bez zmian: „cudzysłów”…", "Bez zmian: „cudzysłów”…"),
    ],
)
def test_document_text_part_returns_round_brackets_and_single_spaces(text: str, expected: str) -> None:
    assert document_text((DocumentPart(request_id="a", text=text),)) == expected + "\n"


def test_document_text_parts_returns_separator_paragraph_between_parts() -> None:
    parts = (DocumentPart(request_id="a", text="Raz [dwa]."), DocumentPart(request_id="b", text="Trzy\ncztery."))

    assert document_text(parts) == "Raz (dwa).\n\n…\n\nTrzy cztery.\n"


def test_document_text_single_part_returns_one_paragraph() -> None:
    assert document_text((DocumentPart(request_id="a", text="Tylko."),)) == "Tylko.\n"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("wzrosły dwu- albo trzykrotnie.", "wzrosły dwu albo trzykrotnie."),
        ("dwu-\nalbo", "dwu albo"),
        ("biało-czerwony", "biało-czerwony"),
        ("Tak - nie", "Tak - nie"),
        ("- Idź.", "- Idź."),
    ],
)
def test_document_text_suspended_hyphen_becomes_space_and_inner_hyphen_stays(text: str, expected: str) -> None:
    assert document_text((DocumentPart(request_id="a", text=text),)) == expected + "\n"


@pytest.mark.parametrize("tags", [False, True])
def test_document_text_suspended_hyphen_glued_by_server_reads_without_difference(*, tags: bool) -> None:
    parts: tuple[DocumentPart, ...] = _parts("moje obowiązki strażnika wzrosły dwu- albo trzykrotnie.")
    streamed: str = document_text(parts, tags=tags).replace("- ", "")

    assert read_parts(streamed, [part.text for part in parts]).differences == ()


def _chunk(text: str, *, offset_ms: float = 0.0, step_ms: float = 10.0, silent: bool = False) -> AlignmentChunk:
    return AlignmentChunk(
        offset_ms=offset_ms,
        chars=tuple(text),
        starts_ms=tuple(index * step_ms for index in range(len(text))),
        durations_ms=(step_ms,) * len(text),
        silent=silent,
    )


def _parts(*texts: str) -> tuple[DocumentPart, ...]:
    return tuple(DocumentPart(request_id=f"line-{index}", text=text) for index, text in enumerate(texts))


def _spans(chunks: tuple[AlignmentChunk, ...], *texts: str) -> list[tuple[float, float]]:
    return [(timing.start_ms, timing.end_ms) for timing in part_timings(chunks, _parts(*texts))]


def test_part_timings_break_tags_split_parts_in_server_time() -> None:
    chunks = (_chunk('Ab. <break time="0.6s"/> Cd.'),)

    assert _spans(chunks, "Ab.", "Cd.") == [(0.0, 30.0), (250.0, 280.0)]


def test_part_timings_separator_paragraph_is_not_a_part() -> None:
    chunks = (_chunk('Ab. <break time="0.6s"/> … <break time="0.6s"/> Cd.'),)

    assert _spans(chunks, "Ab.", "Cd.") == [(0.0, 30.0), (480.0, 510.0)]


def test_part_timings_adjacent_break_tags_form_one_boundary() -> None:
    chunks = (_chunk('Ab.<break time="0.6s"/> <break time="0.6s"/>Cd.'),)

    assert _spans(chunks, "Ab.", "Cd.") == [(0.0, 30.0), (440.0, 470.0)]


def test_part_timings_part_the_server_did_not_speak_returns_empty_span() -> None:
    silent = AlignmentChunk(
        offset_ms=250.0, chars=tuple("j g"), starts_ms=(0.0, 0.0, 0.0), durations_ms=(0.0, 0.0, 0.0)
    )
    chunks = (_chunk('Ab. <break time="0.6s"/> '), silent, _chunk(' <break time="0.6s"/> Cd.', offset_ms=300.0))

    assert _spans(chunks, "Ab.", "j g", "Cd.") == [(0.0, 30.0), (250.0, 250.0), (520.0, 550.0)]


def test_part_timings_parts_touching_a_silent_chunk_return_empty_spans() -> None:
    chunks = (
        _chunk('Ab. <break time="0.6s"/> C'),
        _chunk('d. <break time="0.6s"/> Ef.', offset_ms=300.0, step_ms=1.0, silent=True),
        _chunk(' <break time="0.6s"/> Gh.', offset_ms=330.0),
    )

    timings = part_timings(chunks, _parts("Ab.", "Cd.", "Ef.", "Gh."))

    assert [timing.spoken for timing in timings] == [True, False, False, True]
    assert _spans(chunks, "Ab.", "Cd.", "Ef.", "Gh.")[3] == (550.0, 580.0)


def test_part_timings_ellipsis_ending_a_part_stays_in_its_text() -> None:
    chunks = (_chunk('Zobacz filmik… <break time="0.6s"/> … <break time="0.6s"/> Cd.'),)

    timings = part_timings(chunks, _parts("Zobacz filmik…", "Cd."))

    assert [(timing.start_ms, timing.end_ms) for timing in timings] == [(0.0, 140.0), (590.0, 620.0)]


def test_part_timings_final_break_adds_no_empty_part() -> None:
    chunks = (_chunk('Ab. <break time="0.6s"/> Cd. <break time="2s"/>'),)

    assert len(_spans(chunks, "Ab.", "Cd.")) == 2


def test_part_timings_tag_cut_between_chunks_still_splits() -> None:
    chunks = (_chunk("Ab. <break ti"), _chunk('me="0.6s"/> Cd.', offset_ms=1000.0))

    assert _spans(chunks, "Ab.", "Cd.") == [(0.0, 30.0), (1120.0, 1150.0)]


def test_part_timings_unclosed_tag_at_end_is_dropped() -> None:
    chunks = (_chunk('Ab. <break time="2'),)

    assert _spans(chunks, "Ab.") == [(0.0, 30.0)]


def test_part_timings_part_ending_before_it_starts_returns_empty_span() -> None:
    reversed_chunk = AlignmentChunk(
        offset_ms=0.0, chars=tuple("Ab."), starts_ms=(100.0, 50.0, 0.0), durations_ms=(10.0, 10.0, 10.0)
    )

    assert _spans((reversed_chunk,), "Ab.") == [(100.0, 100.0)]


def test_part_timings_surrounding_whitespace_is_trimmed() -> None:
    chunks = (_chunk("  Ab  "),)

    assert _spans(chunks, "Ab") == [(20.0, 40.0)]


def test_part_timings_bracketed_part_matches_round_brackets_in_server_text() -> None:
    chunks = (_chunk("(Ab)"),)

    assert _spans(chunks, "[Ab]") == [(0.0, 40.0)]


def test_part_timings_part_the_server_split_in_two_lines_spans_both() -> None:
    chunks = (_chunk('Ab. <break time="0.6s"/> Cd.'),)

    assert _spans(chunks, "Ab. Cd.") == [(0.0, 280.0)]


def test_part_timings_part_ending_with_em_dash_matches_server_text_without_it() -> None:
    chunks = (_chunk('Szybki Kr <break time="0.6s"/> Kula ognia!'),)

    assert _spans(chunks, "Szybki Kr—", "Kula ognia!") == [(0.0, 90.0), (310.0, 420.0)]


@pytest.mark.parametrize(
    ("received", "sent"),
    [
        ("Szybki Kr-", "Szybki Kr—"),
        ("Szybki Kr–", "Szybki Kr—"),
        ("Czekaj...", "Czekaj…"),
        ('"Tak" - powiedział.', "„Tak” — powiedział."),
        ("Nie wiem", "Nie, wiem?!"),
    ],
)
def test_part_timings_punctuation_only_difference_is_accepted(received: str, sent: str) -> None:
    timings = part_timings((_chunk(received),), _parts(sent))

    assert [timing.request_id for timing in timings] == ["line-0"]


def test_part_timings_part_with_other_words_gets_no_span_and_counts_as_missing() -> None:
    chunks = (_chunk('Ab. <break time="0.6s"/> Cd.'),)

    assert _spans(chunks, "Ab.", "Ef.") == [(0.0, 30.0), (30.0, 30.0)]
    assert read_parts('Ab. <break time="0.6s"/> Cd.', ["Ab.", "Ef."]).missing == (1,)


def test_part_timings_no_chunks_and_no_parts_returns_nothing() -> None:
    assert part_timings((), ()) == ()
