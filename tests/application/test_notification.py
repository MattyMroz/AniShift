from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from secrets import token_hex
from typing import Any, cast
from unittest.mock import Mock

import pytest
from fakes import FakeMediaProbe, FakeTranslationService, write_media_source, write_text_source
from rich.text import Text
from test_automation import (
    _INSTANCE,
    _TIMEOUT_S,
    _await,
    _completed_library,
    _MadeStep,
    _owned,
    _real_service,
    _request,
    _serving,
)
from test_service import _service

import anishift.application.automation as automation_module
import anishift.application.episode_fonts as episode_fonts_module
import anishift.application.watch as watch_module
from anishift.application.artifacts import Artifact, ArtifactLifetime, SourceGroup
from anishift.application.automation import AutomationOwner, _NotificationTarget
from anishift.application.cancellation import CancellationToken
from anishift.application.control import (
    AutomationPolicy,
    ProcessingRequest,
    ProductConfirmation,
    ReadyGroup,
    RecipePreferences,
    RequestState,
    SourceSelection,
    TextResultFormat,
    TranslateRecipe,
    WatchState,
    WorkRetry,
    planned_retry,
    record_request,
    with_interruptions,
)
from anishift.application.control_views import LibraryFileIdentity, encode_view
from anishift.application.events import RunEvent, RunEventKind
from anishift.application.inspection import InspectedSourceGroup, InspectedWorkspace, WorkspaceInspector
from anishift.application.intents import (
    AutoPreset,
    GroupIntent,
    ProductIntent,
    ProductKind,
    RebuildRequest,
    RequestOrigin,
    RunMode,
)
from anishift.application.library import file_identity
from anishift.application.planning import (
    ExecutionPlan,
    GroupPlan,
    PlanProblem,
    PlanTask,
    RunSettingsSnapshot,
    TaskKind,
    TaskState,
)
from anishift.application.ready import ReadyMove, ReadyStore
from anishift.application.recovery import RunJournal
from anishift.application.results import DISPLAYED_ABSENCE_NOTE, ArtifactSnapshot, TaskResult
from anishift.application.scheduler_contracts import TaskHandler, TaskProgressSink
from anishift.application.service import AppService
from anishift.application.watch_state import WatchStateStore
from anishift.cli.interactive import app as interactive_app
from anishift.cli.interactive.state import StateController, _Tab
from anishift.cli.interactive.state_library import library_rows
from anishift.cli.interactive.state_processing import download_progress, failure_reason
from anishift.cli.resident import ResidentSession
from anishift.config import user_settings as user_settings_module
from anishift.config.presets import PRESET_SCHEMA_VERSION, AutoPresetFile
from anishift.config.settings import Settings
from anishift.config.user_settings import UserSettings, save_user_settings
from anishift.errors import ErrorCode, ErrorContext, ExecutionError, MediaProbeError
from anishift.platform import tray as tray_module
from anishift.platform.directory_watch import DirectoryChange
from anishift.platform.local_control import (
    ControlClient,
    ControlRequest,
    ControlResponse,
    ControlServer,
    control_endpoint,
)
from anishift.platform.tray import TrayIcon, _Message
from anishift.services.media._errors import process_probe_error
from anishift.services.media._process import ProcessExecutionError, ProcessFailureReason
from anishift.services.media.types import MediaCatalog
from anishift.services.translation.types import FileTranslation
from anishift.services.tts.engines.edge.constants import MAREK_VOICE_ID


@contextmanager
def _notifications(
    service: AppService,
    store: WatchStateStore,
    *,
    ready: bool = True,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Iterator[tuple[AutomationOwner, list[Mapping[str, object]], list[Path]]]:
    frames: list[Mapping[str, object]] = []
    opened: list[Path] = []

    def broadcast(frame: Mapping[str, object], _terminal: bool) -> None:
        if frame.get("event") == "notification":
            frames.append(cast("Mapping[str, object]", frame["payload"]))

    owner: AutomationOwner = AutomationOwner(
        service,
        store,
        instance_id=_INSTANCE,
        clock=clock,
        broadcast=broadcast,
        open_result=opened.append,
        ready_store=ReadyStore(service.workspace_root / ".control" / "relocations", service.workspace_root)
        if ready
        else None,
    )
    thread: threading.Thread = _serving(owner)
    try:
        yield owner, frames, opened
    finally:
        owner.request_shutdown()
        thread.join(_TIMEOUT_S)
        service.close()
        assert not thread.is_alive()


def _start(  # noqa: PLR0913
    owner: AutomationOwner,
    service: AppService,
    *,
    rebuild: bool = False,
    auto: bool = False,
    products: frozenset[ProductKind] = frozenset({ProductKind.FULL_PL}),
    only: str | None = None,
) -> str:
    identifier: str = token_hex(8)
    groups: tuple[str, ...] = tuple(
        group.group_id for group in service.discover().groups if only in {None, group.source.stem}
    )
    intents: list[dict[str, object]] = [
        encode_view(GroupIntent(group_id, RunMode.MANUAL, ProductIntent(products))) for group_id in groups
    ]
    payload: dict[str, object] = {
        "client_id": "notification-test",
        "group_ids": list(groups),
        "source_selection": "manual",
        "intents": intents,
    }
    if rebuild or auto:
        payload.pop("intents")
        payload["source_selection"] = "auto"
        payload["preset"] = encode_view(AutoPreset("notification", "Notification", ProductIntent(products)))
        if rebuild:
            payload["rebuild"] = encode_view(RebuildRequest(products))
    preview: ControlResponse = owner.handle(_request("preview", payload, command_id=f"preview-{identifier}"))
    assert preview.ok, preview
    answer: ControlResponse = owner.handle(
        _request(
            "start",
            {"client_id": "notification-test", "preview_id": preview.result["preview_id"]},
            command_id=f"start-{identifier}",
        )
    )
    assert answer.ok, answer
    return str(answer.result["run_id"])


def test_real_completion_notifies_only_after_ready_and_does_not_repeat_after_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "translate").mkdir()
    write_text_source(tmp_path / "translate" / "One.txt", "First text")
    write_text_source(tmp_path / "translate" / "Two.txt", "Second text")
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    service: AppService = _service(tmp_path, FakeTranslationService())
    with _notifications(service, store) as (owner, frames, opened):
        _start(owner, service)
        assert _await(lambda: len(frames) == 2)
        assert len(owner.state.ready_groups) == 2
        monkeypatch.setattr(TrayIcon, "_run", lambda self: self._ready.set())
        tray: TrayIcon = TrayIcon(owner.tray_action)
        tray._window = 1
        tray._arm_timer = lambda _identifier: 1
        selected: list[str] = []
        for frame in frames:
            tray.notify(str(frame["title"]), str(frame["message"]), str(frame["notification_id"]))
        for frame in frames:
            tray._submit_balloon(lambda _balloon: True)
            tray._balloon_event(_Message.BALLOON_SHOW, 1)
            tray._balloon_event(_Message.BALLOON_CLICK, 1)
            assert owner.handle(_request("status")).ok
            panel_id: str = f"panel-{frame['notification_id']}"
            navigation: Mapping[str, object] = cast(
                "Mapping[str, object]",
                owner.handle(replace(_request("panel_attach"), session_id=panel_id)).result["navigation"],
            )
            selected.append(str(navigation["set_id"]))
            record: ReadyGroup = next(item for item in owner.state.ready_groups if item.set_id == selected[-1])
            assert record.stem == frame["message"]
            owner.disconnect(panel_id)
            assert owner.handle(_request("status")).ok
        tray._window = 0
        tray.close()
        assert len(set(selected)) == 2
        assert not opened
        assert len(store.load().notified) == 2
        expired: str = str(frames[0]["notification_id"])
    restarted: AppService = _service(tmp_path, FakeTranslationService())
    with _notifications(restarted, store) as (owner, frames, opened):
        owner.files_changed(DirectoryChange(reconcile=True))
        assert _await(lambda: owner.handle(_request("status")).result.get("watch_mode") != "inactive")
        owner._queue.put(lambda: owner._notify_ready_results(tuple(item.group_id for item in owner.state.ready_groups)))
        assert owner.handle(_request("status")).ok
        assert not frames
        assert not opened
        assert len(store.load().notified) == 2
        owner.tray_action(f"notification:{expired}")
        assert owner.handle(_request("status")).result["notification_problem"]
        assert not opened


def _failing_translation(monkeypatch: pytest.MonkeyPatch, text: str) -> FakeTranslationService:
    translation: FakeTranslationService = FakeTranslationService()
    translate: Callable[..., FileTranslation] = translation.translate_file

    def selected(*args: object, **kwargs: object) -> FileTranslation:
        if text in str(args[0]):
            raise ExecutionError("Synthetic translation failure")
        return translate(*args, **kwargs)

    monkeypatch.setattr(translation, "translate_file", Mock(side_effect=selected))
    return translation


def _reconcile_automatic(owner: AutomationOwner) -> None:
    owner.files_changed(DirectoryChange(reconcile=True))
    assert owner.handle(_request("status")).ok
    assert _await(
        lambda: owner._on_owner(lambda: owner._library is not None and not owner._inspecting and not owner._recovering)
    )
    owner._on_owner(owner._refresh_automatic)


class _FailingProbe(FakeMediaProbe):
    def __init__(self, failures: int, *, audio: bool = True) -> None:
        self.failures: int = failures
        self.audio: bool = audio
        self.calls: int = 0

    def identify(self, path: Path, *, cancel: CancellationToken, timeout_s: float) -> MediaCatalog:
        self.calls += 1
        if self.calls <= self.failures:
            raise MediaProbeError(context=ErrorContext(code=ErrorCode.TIMEOUT, message="slow"))
        found: MediaCatalog = super().identify(path, cancel=cancel, timeout_s=timeout_s)
        return found if self.audio else replace(found, tracks=found.tracks[:1])


@pytest.mark.parametrize("failures", [1, 2])
def test_a_video_whose_probe_fails_at_first_is_taken_by_auto_without_a_file_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failures: int
) -> None:
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    write_media_source(tmp_path / "One.mkv")
    write_text_source(tmp_path / "One.srt", "1\n00:00:01,000 --> 00:00:02,000\nHello\n")
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    store.save(WatchState(policy=AutomationPolicy(auto_enabled=True, retry_delays_s=(0,))))
    probe: _FailingProbe = _FailingProbe(failures)
    service: AppService = _service(tmp_path, FakeTranslationService(), inspector=WorkspaceInspector(probe))
    with _notifications(service, store) as (owner, frames, _opened):
        owner.files_changed(DirectoryChange(reconcile=True))
        assert _await(lambda: bool(owner.state.requests))
        assert not [frame for frame in frames if "odczytać" in str(frame["message"])]
    assert probe.calls == failures + 1


@pytest.mark.parametrize("unreadable", [True, False])
def test_a_video_auto_cannot_take_is_reported_once_also_after_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, unreadable: bool
) -> None:
    calls: int = 3 if unreadable else 1
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    write_media_source(tmp_path / "One.mkv")
    write_text_source(tmp_path / "One.srt", "1\n00:00:01,000 --> 00:00:02,000\nHello\n")
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    store.save(WatchState(policy=AutomationPolicy(auto_enabled=True, retry_delays_s=(0,))))
    messages: list[object] = []
    probes: list[int] = []
    for _attempt in range(2):
        probe: _FailingProbe = _FailingProbe(99 if unreadable else 0, audio=False)
        service: AppService = _service(tmp_path, FakeTranslationService(), inspector=WorkspaceInspector(probe))
        with _notifications(service, store) as (owner, frames, _opened):
            owner.files_changed(DirectoryChange(reconcile=True))
            assert _await(lambda: probe.calls >= calls and bool(owner.state.notified))  # noqa: B023
            _reconcile_automatic(owner)
            _reconcile_automatic(owner)
            messages.extend(frame["message"] for frame in frames)
            probes.append(probe.calls)

    assert messages == [
        "One.mkv: nie da się odczytać pliku wideo"
        if unreadable
        else "One.mkv: brak ścieżki audio, więc nie ma czego zmiksować z lektorem"
    ]
    assert probes == [calls, calls]
    assert store.load().requests == ()


class _UnsteadyVoice:
    def __init__(self, *failures: ErrorCode) -> None:
        self.failures: list[ErrorCode] = list(failures)
        self.calls: list[TaskKind] = []
        self.held: threading.Event | None = None
        self.unsteady: TaskKind = TaskKind.SYNTHESIZE_SPEECH

    def __call__(
        self, run_root: Path, plan: ExecutionPlan, source_groups: Mapping[str, InspectedSourceGroup]
    ) -> TaskHandler:
        del plan, source_groups
        return _UnsteadyStep(run_root, self)


class _UnsteadyStep:
    def __init__(self, run_root: Path, voice: _UnsteadyVoice) -> None:
        self.run_root: Path = run_root
        self.voice: _UnsteadyVoice = voice

    def execute(
        self,
        task: PlanTask,
        artifacts: ArtifactSnapshot,
        settings: RunSettingsSnapshot,
        cancel: CancellationToken,
        progress: TaskProgressSink,
    ) -> TaskResult:
        self.voice.calls.append(task.kind)
        if task.kind is self.voice.unsteady and self.voice.failures:
            raise ExecutionError(context=ErrorContext(code=self.voice.failures.pop(0), message="Refused"))
        if task.kind is self.voice.unsteady and self.voice.held is not None:
            self.voice.held.set()
            while True:
                cancel.raise_if_cancelled()
                threading.Event().wait(0.01)
        return _MadeStep(self.run_root, []).execute(task, artifacts, settings, cancel, progress)


class _Narration:
    def __init__(self, root: Path, *failures: ErrorCode) -> None:
        self.root: Path = root
        self.voice: _UnsteadyVoice = _UnsteadyVoice(*failures)
        self.now: datetime = datetime(2026, 12, 21, 12, tzinfo=UTC)
        self.store: WatchStateStore = WatchStateStore(root / ".control" / "state.json")
        self.book: Path = root / "audiobook" / "Book.txt"
        self.book.parent.mkdir()
        self.book.write_text("Zdanie do przeczytania.", encoding="utf-8")
        self.store.save(WatchState(policy=AutomationPolicy(auto_enabled=True)))

    @contextmanager
    def running(self) -> Iterator[tuple[AutomationOwner, list[Mapping[str, object]]]]:
        service: AppService = _real_service(self.root, handler_factory=self.voice)
        service.save_settings(UserSettings(tts_engine="edge"))
        with _notifications(service, self.store, ready=False, clock=lambda: self.now) as (owner, frames, _opened):
            _reconcile_automatic(owner)
            yield owner, frames

    def pass_time(self, owner: AutomationOwner, minutes: int) -> None:
        self.now += timedelta(minutes=minutes)
        owner._on_owner(owner._schedule_work_retries)
        assert _await(lambda: owner._on_owner(lambda: not owner._recovering and not owner._pending))

    def failed(self, owner: AutomationOwner, attempts: int) -> ProcessingRequest:
        assert _await(
            lambda: [(item.state, item.attempts) for item in owner.state.requests] == [(RequestState.FAILED, attempts)]
        )
        return owner.state.requests[0]

    @property
    def spoken(self) -> int:
        return self.voice.calls.count(TaskKind.SYNTHESIZE_SPEECH)


@pytest.fixture
def narration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., _Narration]:
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    return partial(_Narration, tmp_path)


def test_twelve_episodes_without_a_chosen_voice_share_one_notice_and_start_when_it_is_chosen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    monkeypatch.setattr(user_settings_module, "config_path", lambda: tmp_path / ".control" / "settings.json")
    monkeypatch.setenv("ANISHIFT_ELEVENLABS_API_KEY", "key")
    work: _Narration = _Narration(tmp_path)
    for number in range(2, 13):
        write_text_source(work.book.with_name(f"Book {number}.txt"), "Zdanie do przeczytania.")
    save_user_settings(UserSettings(tts_engine="elevenlabs", tts_voice_id=MAREK_VOICE_ID))
    heard: list[object] = []
    for attempt in range(2):
        service: AppService = _real_service(tmp_path, handler_factory=work.voice)
        service.reload_preferences()
        with _notifications(service, work.store) as (owner, frames, _opened):
            _reconcile_automatic(owner)
            _reconcile_automatic(owner)
            assert (work.voice.calls, owner.state.requests) == ([], ())
            heard.extend(_attention(frames))
            if attempt == 0:
                continue
            save_user_settings(UserSettings(tts_engine="elevenlabs", tts_voice_id="own-voice-id"))
            reloaded: ControlResponse = owner.handle(_request("reload_settings", command_id="reload-voice"))
            assert reloaded.ok, reloaded.message
            assert _await(lambda: [item.state for item in owner.state.requests] == [RequestState.SUCCEEDED] * 12)

    assert work.voice.calls.count(TaskKind.TRANSLATE_SUBTITLES) == 12
    assert heard == [_VOICE_NOTICE]


_VOICE_NOTICE: str = "Praca stoi: nie wybrano głosu ElevenLabs, wybierz go w Ustawienia → Lektor → Głos"


def _attention(frames: list[Mapping[str, object]]) -> list[object]:
    return [frame["message"] for frame in frames if frame["title"] == "Materiał do sprawdzenia"]


def _waiting_row(owner: AutomationOwner) -> tuple[Mapping[str, object], Mapping[str, int]]:
    status: Mapping[str, object] = owner.handle(_request("status", command_id=token_hex(8))).result
    rows: list[Mapping[str, object]] = cast("list[Mapping[str, object]]", status["materials"])
    return rows[0], cast("Mapping[str, int]", status["material_counts"])


def test_a_temporary_failure_repeats_only_its_step_after_ten_minutes_and_shows_when(
    narration: Callable[..., _Narration],
) -> None:
    work: _Narration = narration(ErrorCode.TTS_RATE_LIMITED)
    with work.running() as (owner, frames):
        waiting: WorkRetry | None = planned_retry(work.failed(owner, 1))
        row, counts = _waiting_row(owner)
        shown: tuple[str, float | None] = download_progress(row, {}, connected=True)
        reason: Text | None = failure_reason(row)
        work.pass_time(owner, 9)
        early: int = work.spoken
        work.pass_time(owner, 1)
        assert _await(lambda: owner.state.requests[0].state is RequestState.SUCCEEDED)

    due: datetime = datetime(2026, 12, 21, 12, 10, tzinfo=UTC)
    assert waiting == WorkRetry(ErrorCode.TTS_RATE_LIMITED, due)
    assert (counts["waiting"], counts["attention"]) == (1, 0)
    assert shown == (f"Ponowię o {due.astimezone():%H:%M}", None)
    assert reason is not None
    assert f"limit zapytań lektora · ponowię sam o {due.astimezone():%H:%M}" in reason.plain
    assert early == 1
    assert work.spoken == 2
    assert work.voice.calls.count(TaskKind.MIX_NARRATION) == 1
    assert len([kind for kind in work.voice.calls if kind is not TaskKind.SYNTHESIZE_SPEECH]) == len(
        {kind for kind in work.voice.calls if kind is not TaskKind.SYNTHESIZE_SPEECH}
    )
    assert _attention(frames) == []


@pytest.mark.parametrize("restart", [False, True])
def test_work_that_keeps_failing_is_repeated_three_times_and_reported_once(
    narration: Callable[..., _Narration], restart: bool
) -> None:
    work: _Narration = narration(*[ErrorCode.LLM_PROVIDER_UNAVAILABLE] * 9)
    messages: list[object] = []
    waits: list[int] = [10, 30, 60, 6000]
    if restart:
        for attempts, wait in enumerate(waits, start=1):
            with work.running() as (owner, frames):
                work.failed(owner, attempts)
            messages.extend(_attention(frames))
            work.now += timedelta(minutes=wait)
    with work.running() as (owner, frames):
        for attempts, wait in enumerate(() if restart else waits, start=1):
            assert work.failed(owner, attempts)
            assert not _attention(frames) or attempts == len(waits)
            work.pass_time(owner, wait - 1)
            assert work.spoken == attempts
            work.pass_time(owner, 1)
        request: ProcessingRequest = work.failed(owner, 4)
    messages.extend(_attention(frames))

    assert work.spoken == 4
    assert messages == ["Book.txt"]
    assert request.problem is None


@pytest.mark.parametrize(
    "code", [ErrorCode.TTS_AUTH_FAILED, ErrorCode.LLM_PAYMENT_REQUIRED, ErrorCode.TTS_CLIP_INVALID]
)
def test_a_lasting_failure_is_reported_at_once_and_never_repeated(
    narration: Callable[..., _Narration], code: ErrorCode
) -> None:
    work: _Narration = narration(code)
    with work.running() as (owner, frames):
        request: ProcessingRequest = work.failed(owner, 1)
        assert _await(lambda: _attention(frames) == ["Book.txt"])
        work.pass_time(owner, 6000)

    assert planned_retry(request) is None
    assert work.spoken == 1


def test_an_explicit_retry_replaces_the_planned_one_and_starts_a_new_series(
    narration: Callable[..., _Narration],
) -> None:
    work: _Narration = narration(*[ErrorCode.TIMEOUT] * 3)
    with work.running() as (owner, _frames):
        work.failed(owner, 1)
        work.pass_time(owner, 10)
        request: ProcessingRequest = work.failed(owner, 2)
        preview: ControlResponse = owner.handle(
            _request("resume_preview", {"client_id": "p", "group_ids": list(request.group_ids)}, command_id="resume")
        )
        assert preview.ok, preview
        assert owner.handle(
            _request("start", {"client_id": "p", "preview_id": preview.result["preview_id"]}, command_id="start")
        ).ok
        assert _await(lambda: work.spoken == 3 and owner.state.requests[0].generation == 2)
        again: WorkRetry | None = planned_retry(work.failed(owner, 2))
        work.pass_time(owner, 9)
        early: int = work.spoken
        work.pass_time(owner, 1)
        assert _await(lambda: owner.state.requests[0].state is RequestState.SUCCEEDED)
        work.pass_time(owner, 6000)

    assert again is not None
    assert again.due == datetime(2026, 12, 21, 12, 20, tzinfo=UTC)
    assert (early, work.spoken) == (3, 4)


@pytest.mark.parametrize("ending", ["cancel", "delete", "history"])
def test_work_without_a_planned_repeat_never_starts_by_itself(
    narration: Callable[..., _Narration], ending: str
) -> None:
    work: _Narration = narration(ErrorCode.TIMEOUT)
    with work.running() as (owner, frames):
        request: ProcessingRequest = work.failed(owner, 1)
        if ending == "cancel":
            assert owner.handle(_request("cancel", {"run_id": request.request_id}, command_id="cancel")).ok
        if ending == "delete":
            work.book.unlink()
            _reconcile_automatic(owner)
        if ending == "history":
            assert owner._on_owner(lambda: owner._save(record_request(owner.state, replace(request, problem=None))))
        work.pass_time(owner, 6000)
    with work.running() as (owner, restarted):
        work.pass_time(owner, 6000)
        state: RequestState = owner.state.requests[0].state

    assert work.spoken == 1
    assert state is (RequestState.CANCELLED if ending == "cancel" else RequestState.FAILED)
    assert planned_retry(work.store.load().requests[0]) is None
    assert _attention([*frames, *restarted]) == []


def test_a_changed_file_is_taken_as_new_work_instead_of_the_planned_repeat(
    narration: Callable[..., _Narration],
) -> None:
    work: _Narration = narration(ErrorCode.TIMEOUT)
    with work.running() as (owner, _frames):
        work.failed(owner, 1)
        work.book.write_text("Zupełnie inne, dłuższe zdanie do przeczytania.", encoding="utf-8")
        _reconcile_automatic(owner)
        assert _await(lambda: owner.state.requests[-1].state is RequestState.SUCCEEDED)
        work.pass_time(owner, 6000)

    assert work.spoken == 2
    assert [item.attempts for item in owner.state.requests] == [1, 1]


class _TwoBooks:
    def __init__(self, root: Path) -> None:
        self.root: Path = root
        self.refusing: bool = True
        self.exploding: str = ""
        self.codes: dict[str, ErrorCode] = {}
        self.gate: threading.Event = threading.Event()
        self.gate.set()
        self.calls: list[str] = []
        self.now: datetime = datetime(2026, 12, 21, 12, tzinfo=UTC)
        self.store: WatchStateStore = WatchStateStore(root / ".control" / "state.json")
        (root / "translate").mkdir()
        for name in ("One", "Two"):
            write_text_source(root / "translate" / f"{name}.txt", f"{name} text")
        self.store.save(WatchState(policy=AutomationPolicy(auto_enabled=True)))

    def __call__(
        self, run_root: Path, plan: ExecutionPlan, source_groups: Mapping[str, InspectedSourceGroup]
    ) -> TaskHandler:
        del plan
        if any(group.source.stem == self.exploding for group in source_groups.values()):
            raise RuntimeError("unexpected")
        return _BookStep(run_root, self, {key: group.source.stem for key, group in source_groups.items()})

    @contextmanager
    def running(self) -> Iterator[tuple[AutomationOwner, AppService, list[Mapping[str, object]]]]:
        service: AppService = _real_service(self.root, handler_factory=self)
        with _notifications(service, self.store, clock=lambda: self.now) as (owner, frames, _opened):
            _reconcile_automatic(owner)
            yield owner, service, frames

    def path(self, name: str) -> Path:
        return next(self.root.rglob(f"{name}.txt"))


class _BookStep:
    def __init__(self, run_root: Path, books: _TwoBooks, stems: dict[str, str]) -> None:
        self.run_root: Path = run_root
        self.books: _TwoBooks = books
        self.stems: dict[str, str] = stems

    def execute(
        self,
        task: PlanTask,
        artifacts: ArtifactSnapshot,
        settings: RunSettingsSnapshot,
        cancel: CancellationToken,
        progress: TaskProgressSink,
    ) -> TaskResult:
        if task.kind is TaskKind.TRANSLATE_SUBTITLES:
            stem: str = self.stems[task.group_id]
            self.books.calls.append(stem)
            if self.books.refusing and stem == "Two":
                raise ExecutionError(context=ErrorContext(code=ErrorCode.LLM_RATE_LIMITED, message="Busy"))
            if stem == "One":
                assert self.books.gate.wait(_TIMEOUT_S)
            if stem in self.books.codes:
                raise ExecutionError(context=ErrorContext(code=self.books.codes[stem], message="Busy"))
        return _MadeStep(self.run_root, []).execute(task, artifacts, settings, cancel, progress)


def _after_one_book_failed(books: _TwoBooks, owner: AutomationOwner, service: AppService) -> ProcessingRequest:
    _start(owner, service)
    assert _await(
        lambda: (
            bool(owner.state.requests) and owner.state.requests[0].state in {RequestState.FAILED, RequestState.PARTIAL}
        )
    )
    assert _await((books.root / "ready" / "One.txt").is_file)
    _reconcile_automatic(owner)
    assert planned_retry(owner.state.requests[0]) is not None
    return owner.state.requests[0]


def _newer(owner: AutomationOwner, stem: str) -> None:
    def record() -> None:
        assert owner._library is not None
        group_id: str = next(item.group_id for item in owner._library.groups if item.source.stem == stem)
        newer: ProcessingRequest = replace(
            owner.state.requests[0],
            request_id="newer",
            group_ids=(group_id,),
            state=RequestState.SUCCEEDED,
            problem=None,
        )
        assert owner._save(record_request(owner.state, newer))

    owner._on_owner(record)


@pytest.mark.parametrize("change", ["none", "deleted", "newer"])
def test_a_repeat_runs_only_the_failed_group_whatever_happened_to_the_finished_one(tmp_path: Path, change: str) -> None:
    books: _TwoBooks = _TwoBooks(tmp_path)
    with books.running() as (owner, service, frames):
        run_id: str = _after_one_book_failed(books, owner, service).request_id
        if change == "deleted":
            for path in (tmp_path / "ready").glob("One*"):
                path.unlink()
            _reconcile_automatic(owner)
        if change == "newer":
            _newer(owner, "One")
        books.refusing = False
        books.now += timedelta(minutes=10)
        owner._on_owner(owner._schedule_work_retries)
        assert _await((tmp_path / "ready" / "Two.txt").is_file)
        settled: ProcessingRequest = next(item for item in owner.state.requests if item.request_id == run_id)

    assert settled.state is RequestState.SUCCEEDED
    assert (settled.attempts, settled.generation) == (2, 1)
    assert sorted(books.calls) == ["One", "Two", "Two"]
    assert _attention(frames) == []


def _run(owner: AutomationOwner, run_id: str) -> ProcessingRequest:
    return next(item for item in owner.state.requests if item.request_id == run_id)


def _rebuilt(books: _TwoBooks, owner: AutomationOwner, service: AppService, ending: str) -> str:
    if ending in {"waiting", "cancelled"}:
        books.codes["One"] = ErrorCode.LLM_RATE_LIMITED
    if ending == "failed":
        books.codes["One"] = ErrorCode.LLM_PAYMENT_REQUIRED
    if ending == "active":
        books.gate.clear()
    books.now += timedelta(minutes=2)
    newer: str = _start(owner, service, rebuild=True, only="One")
    if ending == "active":
        assert _await(lambda: books.calls.count("One") == 2)
    else:
        state: RequestState = RequestState.SUCCEEDED if ending == "succeeded" else RequestState.FAILED
        assert _await(lambda: _run(owner, newer).state is state)
    if ending == "cancelled":
        assert owner.handle(_request("cancel", {"run_id": newer}, command_id="cancel-newer")).ok
    return newer


@pytest.mark.parametrize(
    ("explicit", "ending"),
    [
        *((False, ending) for ending in ("waiting", "active", "succeeded", "failed", "cancelled")),
        *((True, ending) for ending in ("waiting", "succeeded", "failed", "cancelled")),
    ],
)
def test_a_finished_group_stays_with_the_newer_run_that_took_it_when_the_old_run_works_again(
    tmp_path: Path, explicit: bool, ending: str
) -> None:
    settled: RequestState = {"failed": RequestState.FAILED, "cancelled": RequestState.CANCELLED}.get(
        ending, RequestState.SUCCEEDED
    )
    books: _TwoBooks = _TwoBooks(tmp_path)
    with books.running() as (owner, service, frames):
        old: ProcessingRequest = _after_one_book_failed(books, owner, service)
        newer: str = _rebuilt(books, owner, service, ending)
        books.refusing = False
        if explicit:
            preview: ControlResponse = owner.handle(
                _request("resume_preview", {"client_id": "p", "group_ids": list(old.group_ids)}, command_id="resume")
            )
            assert preview.ok, preview
            assert owner.handle(
                _request("start", {"client_id": "p", "preview_id": preview.result["preview_id"]}, command_id="again")
            ).ok
        else:
            books.now += timedelta(minutes=8)
            owner._on_owner(owner._schedule_work_retries)
            assert _await(lambda: _run(owner, old.request_id).attempts == 2)
        books.gate.set()
        assert _await(lambda: _run(owner, old.request_id).state is RequestState.SUCCEEDED)
        books.codes.clear()
        _reconcile_automatic(owner)
        books.now += timedelta(minutes=10)
        owner._on_owner(owner._schedule_work_retries)
        assert _await(lambda: _run(owner, newer).state is settled)
        assert _await(lambda: owner._on_owner(lambda: not owner._recovering and not service.active_run_ids()))
        holder: str = owner._on_owner(lambda: owner._latest_requests()[_run(owner, newer).group_ids[0]])

    assert holder == newer
    assert books.calls.count("One") == (3 if ending == "waiting" else 2)
    assert len(owner.state.requests) == 2
    assert _attention(frames) == (["One.txt"] if ending == "failed" else [])


@pytest.mark.parametrize("change", ["gone", "newer", "changed", "unreadable"])
def test_a_repeat_that_cannot_run_vanishes_and_is_reported_only_while_its_files_exist(
    tmp_path: Path, change: str
) -> None:
    books: _TwoBooks = _TwoBooks(tmp_path)
    with books.running() as (owner, service, frames):
        request: ProcessingRequest = _after_one_book_failed(books, owner, service)
        if change == "gone":
            books.path("Two").unlink()
        if change == "changed":
            write_text_source(books.path("Two"), "Another and longer text")
        if change == "unreadable":
            books.store.run_path(request.request_id).write_text("{", encoding="utf-8")
        _reconcile_automatic(owner)
        if change == "newer":
            _newer(owner, "Two")
        else:
            books.now += timedelta(minutes=10)
            owner._on_owner(owner._schedule_work_retries)
        assert _await(
            lambda: all(
                planned_retry(item) is None for item in owner.state.requests if item.request_id == request.request_id
            )
        )
        assert _await(lambda: owner._on_owner(lambda: not owner._recovering))

    assert books.calls.count("Two") == 1
    assert (
        _attention(frames)
        == {
            "gone": [],
            "newer": [],
            "changed": ["Two.txt: pliki zmieniły się albo zniknęły w trakcie pracy"],
            "unreadable": ["Two.txt: przerwanego zlecenia nie da się wznowić, uruchom je w Ręcznym"],
        }[change]
    )


def test_a_temporary_failure_while_auto_is_off_is_reported_at_once_without_a_plan(tmp_path: Path) -> None:
    books: _TwoBooks = _TwoBooks(tmp_path)
    books.store.save(WatchState())
    with books.running() as (owner, service, frames):
        _start(owner, service)
        assert _await(lambda: _attention(frames) == ["Two.txt"])
        assert planned_retry(owner.state.requests[0]) is None


@pytest.mark.parametrize("failure", [OSError(5, "Input/output error"), RuntimeError("unexpected")])
def test_a_new_file_is_taken_after_the_library_could_not_be_read_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    books: _TwoBooks = _TwoBooks(tmp_path)
    books.refusing = False
    books.store.save(WatchState(policy=AutomationPolicy(auto_enabled=True, retry_delays_s=(0,))))
    refusals: list[Exception] = [failure, failure]
    with books.running() as (owner, service, _frames):
        assert _await(lambda: all((tmp_path / "ready" / f"{name}.txt").is_file() for name in ("One", "Two")))
        monkeypatch.setattr(owner, "_scan_interval_s", 0.01)
        discover: Callable[..., InspectedWorkspace] = service.discover

        def unreadable(**options: object) -> InspectedWorkspace:
            if refusals:
                raise refusals.pop()
            return discover(**options)

        monkeypatch.setattr(service, "discover", unreadable)
        third: Path = tmp_path / "translate" / "Three.txt"
        write_text_source(third, "Third text")
        owner.files_changed(DirectoryChange(paths=(third,)))
        assert _await((tmp_path / "ready" / "Three.txt").is_file)

    assert refusals == []


@pytest.mark.parametrize("folder", ["translate", "ready"])
def test_a_library_that_stays_unreadable_is_reported_once_per_outage_also_across_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str
) -> None:
    books: _TwoBooks = _TwoBooks(tmp_path)
    books.refusing = False
    books.store.save(WatchState(policy=AutomationPolicy(auto_enabled=True, retry_delays_s=(0,))))
    broken: threading.Event = threading.Event()
    failed: list[bool] = []

    def refusing(read: Callable[..., Any]) -> Callable[..., Any]:
        def reading(*paths: object, **options: object) -> object:
            failed.append(broken.is_set())
            if failed[-1]:
                raise OSError(5, "Input/output error")
            return read(*paths, **options)

        return reading

    def refused(count: int) -> bool:
        return _await(lambda: failed[-count:] == [True] * count and len(failed) >= count)

    def changed() -> None:
        owner.files_changed(DirectoryChange(paths=(tmp_path / folder / "One.txt",)))

    monkeypatch.setattr(AppService, "discover", refusing(AppService.discover))
    monkeypatch.setattr(AppService, "library_inventory", refusing(AppService.library_inventory))
    defaults: dict[str, Any] = cast("dict[str, Any]", AutomationOwner.__init__.__kwdefaults__)
    monkeypatch.setitem(defaults, "scan_interval_s", 0.01)
    heard: list[object] = []
    with books.running() as (owner, _app, frames):
        assert _await(lambda: all((tmp_path / "ready" / f"{name}.txt").is_file() for name in ("One", "Two")))
        assert _await(lambda: owner._on_owner(lambda: not owner._inspecting and not owner._changed_paths))
        for _outage in range(2):
            broken.set()
            changed()
            assert refused(6)
            broken.clear()
            assert _await(lambda: automation_module._LIBRARY_OUTAGE not in owner.state.notified)
        broken.set()
        changed()
        assert refused(6)
        heard.extend(_attention(frames))
    failed.clear()
    with _notifications(_real_service(tmp_path, handler_factory=books), books.store) as (owner, frames, _opened):
        owner.files_changed(DirectoryChange(reconcile=True))
        assert refused(6)
        broken.clear()
        assert _await(lambda: automation_module._LIBRARY_OUTAGE not in owner.state.notified)
        heard.extend(_attention(frames))

    assert heard == ["Biblioteka: nie da się odczytać plików, próbuję dalej co 5 min"] * 3


@pytest.mark.parametrize("failing", ["submission", "planning"])
def test_an_unexpected_error_in_one_automatic_start_is_reported_and_the_other_group_still_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    books: _TwoBooks = _TwoBooks(tmp_path)
    books.refusing = False
    plan_auto: Callable[..., ExecutionPlan] = AppService.plan_auto

    def broken(service: AppService, group_ids: Sequence[str], preset: AutoPreset, **options: Any) -> ExecutionPlan:
        plan: ExecutionPlan = plan_auto(service, group_ids, preset, **options)
        if any(item.path is not None and item.path.stem == "One" for item in plan.artifacts):
            raise RuntimeError("unexpected")
        return plan

    if failing == "submission":
        books.exploding = "One"
    else:
        monkeypatch.setattr(AppService, "plan_auto", broken)
    with books.running() as (owner, _service, frames):
        assert _await((tmp_path / "ready" / "Two.txt").is_file)
        assert _await(lambda: bool(_attention(frames)))
        _reconcile_automatic(owner)
        states: set[RequestState] = {item.state for item in owner.state.requests}

    assert _attention(frames) == [
        "One.txt: nie udało się uruchomić zlecenia"
        if failing == "submission"
        else "One.txt: Auto nie mogło zacząć pracy, szczegóły w logu"
    ]
    assert (RequestState.FAILED in states) is (failing == "submission")


@pytest.mark.parametrize("cuts", [1, 2, 3])
def test_a_resident_that_dies_during_a_repeat_resumes_it_without_spending_another_one(
    narration: Callable[..., _Narration], cuts: int
) -> None:
    work: _Narration = narration(*[ErrorCode.TIMEOUT] * 2)
    with work.running() as (owner, _frames):
        work.failed(owner, 1)
        work.pass_time(owner, 10)
        request: ProcessingRequest = work.failed(owner, 2)
    work.now += timedelta(minutes=30)
    journal: Path = work.store.run_path(request.request_id)
    for _cut in range(cuts):
        work.voice.held = threading.Event()
        with work.running() as (owner, _frames):
            assert work.voice.held.wait(_TIMEOUT_S)
            dying: WatchState = owner.state
            document: dict[str, object] = json.loads(journal.read_bytes())
        document["inflight"] = []
        journal.write_text(json.dumps(document), encoding="utf-8")
        work.store.save(dying)
    work.voice.held = None
    expected: list[object] = ["Book.txt: przerywany za każdym razem, P dokończy pracę"] if cuts == 3 else []
    with work.running() as (owner, frames):
        assert _await(lambda: owner.state.requests[0].state in {RequestState.SUCCEEDED, RequestState.FAILED})
        finished: ProcessingRequest = owner.state.requests[0]
        assert _await(lambda: _attention(frames) == expected)

    assert (finished.attempts, finished.generation) == (3, 1)
    assert finished.state is (RequestState.FAILED if cuts == 3 else RequestState.SUCCEEDED)


def test_a_pause_holds_the_planned_repeat_until_auto_works_again(narration: Callable[..., _Narration]) -> None:
    work: _Narration = narration(ErrorCode.TIMEOUT)
    with work.running() as (owner, _frames):
        work.failed(owner, 1)
        assert owner.handle(_request("set_auto", {"enabled": False}, command_id="pause")).ok
        work.pass_time(owner, 600)
        held: int = work.spoken
        assert owner.handle(_request("set_auto", {"enabled": True}, command_id="resume")).ok
        assert _await(lambda: owner.state.requests[0].state is RequestState.SUCCEEDED)

    assert (held, work.spoken) == (1, 2)


_NOT_RESUMED: Mapping[str, str] = {
    "remote": "One.txt: przerwany razem z AniShift w trakcie pracy usługi, P dokończy pracę",
    "exhausted": "One.txt: przerywany za każdym razem, P dokończy pracę",
    "unreadable": "One.txt: przerwanego zlecenia nie da się wznowić, uruchom je w Ręcznym",
}


@pytest.mark.parametrize("refused", [False, True])
@pytest.mark.parametrize("cause", list(_NOT_RESUMED))
def test_an_interrupted_run_that_is_not_resumed_is_reported_once_with_its_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cause: str, *, refused: bool
) -> None:
    (tmp_path / "translate").mkdir()
    write_text_source(tmp_path / "translate" / "One.txt", "First text")
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    store.save(WatchState(policy=AutomationPolicy(auto_enabled=True, retry_delays_s=(0,))))
    entered: threading.Event = threading.Event()
    service: AppService = _service(tmp_path, FakeTranslationService(entered=entered, hold_until_cancelled=True))
    with _notifications(service, store) as (owner, _frames, _opened):
        run_id: str = _start(owner, service)
        assert entered.wait(_TIMEOUT_S)
        interrupted: WatchState = owner.state
        journal: dict[str, object] = json.loads(store.run_path(run_id).read_bytes())
        assert owner.handle(_request("shutdown", command_id="shutdown")).ok
    if cause == "exhausted":
        interrupted = replace(interrupted, requests=(with_interruptions(interrupted.requests[0], 2),))
        journal["inflight"] = []
    store.save(interrupted)
    store.run_path(run_id).write_text("{" if cause == "unreadable" else json.dumps(journal), encoding="utf-8")
    refusals: list[bool] = [refused]
    save: Callable[[WatchState], None] = store.save

    def refuse_first_failure(state: WatchState) -> None:
        if refusals[0] and state.requests[0].state is RequestState.FAILED:
            refusals[0] = False
            raise OSError(28, "No space left on device")
        save(state)

    monkeypatch.setattr(store, "save", refuse_first_failure)
    messages: list[object] = []
    for _attempt in range(2):
        with _notifications(_service(tmp_path, FakeTranslationService()), store) as (owner, frames, _opened):
            _reconcile_automatic(owner)
            assert _await(lambda: owner.state.requests[0].state is RequestState.FAILED)
            _reconcile_automatic(owner)
            messages.extend((frame["title"], frame["message"]) for frame in frames)

    assert messages == [("Materiał do sprawdzenia", _NOT_RESUMED[cause])]
    assert [item.state for item in store.load().requests] == [RequestState.FAILED]


def _auto_store(root: Path) -> WatchStateStore:
    store: WatchStateStore = WatchStateStore(root / ".control" / "state.json")
    store.save(WatchState(policy=AutomationPolicy(auto_enabled=True, retry_delays_s=(0,))))
    return store


def _waits_for(owner: AutomationOwner, videos: int) -> bool:
    return owner._on_owner(
        lambda: owner._library is not None and not owner._library.pending_paths and len(owner._unsubtitled) == videos
    )


@pytest.mark.parametrize(
    ("folder", "count", "expected"),
    [
        (".", 1, "01.mkv: brak napisów tekstowych, dołóż plik .ass albo .srt o tej samej nazwie"),
        ("subs", 1, "01.mkv: brak napisów tekstowych, dołóż plik .ass albo .srt o tej samej nazwie"),
        (".", 12, "12 filmów bez napisów tekstowych, dołóż do każdego plik .ass albo .srt o tej samej nazwie"),
    ],
)
def test_videos_without_subtitles_share_one_notice_also_across_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str, count: int, expected: str
) -> None:
    (tmp_path / folder).mkdir(exist_ok=True)
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    monkeypatch.setattr(automation_module, "SUBTITLE_NOTICE_S", 3600.0)
    store: WatchStateStore = _auto_store(tmp_path)
    videos: list[Path] = [tmp_path / folder / f"{index:02d}.mkv" for index in range(1, count + 1)]
    heard: list[object] = []
    for attempt in range(2):
        service: AppService = _service(
            tmp_path, FakeTranslationService(), inspector=WorkspaceInspector(FakeMediaProbe())
        )
        with _notifications(service, store) as (owner, frames, _opened):
            for video in videos if attempt == 0 else ():
                video.write_bytes(b"fake media")
                owner.files_changed(DirectoryChange(paths=(video,)))
            _reconcile_automatic(owner)
            assert _await(partial(_waits_for, owner, count if attempt == 0 else 0))
            assert (owner._on_owner(lambda: owner._unsubtitled_at) is None) is (attempt == 1)
            if attempt == 0:
                owner._on_owner(lambda: setattr(owner, "_unsubtitled_at", 0.0))
            assert _await(lambda: owner._on_owner(lambda: owner._unsubtitled_at is None))
            _reconcile_automatic(owner)
            heard.extend(_attention(frames))

    assert len(store.load().notified) == count
    assert heard == [expected]


@pytest.mark.parametrize("complete", [False, True])
def test_a_video_without_subtitles_is_reported_only_while_an_ordered_product_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, complete: bool
) -> None:
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    monkeypatch.setattr(automation_module, "SUBTITLE_NOTICE_S", 3600.0)
    (tmp_path / "One.mkv").write_bytes(b"fake media")
    write_text_source(tmp_path / "One.pl.srt", "1\n00:00:01,000 --> 00:00:02,000\nCześć\n")
    if complete:
        (tmp_path / "One.pl.mkv").write_bytes(b"finished film")
    ordered: AutoPreset = AutoPreset(
        "ordered", "Ordered", ProductIntent(frozenset({ProductKind.FULL_PL, ProductKind.MKV}))
    )
    service: AppService = _service(
        tmp_path,
        FakeTranslationService(),
        inspector=WorkspaceInspector(FakeMediaProbe()),
        preset_store=[AutoPresetFile(PRESET_SCHEMA_VERSION, (ordered,), "ordered")],
    )
    with _notifications(service, _auto_store(tmp_path)) as (owner, _frames, _opened):
        _reconcile_automatic(owner)
        missing: int = owner._on_owner(lambda: len(owner._subtitles_missing))
        waiting: int = owner._on_owner(lambda: len(owner._unsubtitled))

    assert missing == 1
    assert waiting == (0 if complete else 1)


@pytest.mark.parametrize("change", ["subtitled", "removed", "paused"])
def test_a_video_that_got_its_subtitles_vanished_or_waits_for_auto_is_not_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    monkeypatch.setattr(automation_module, "SUBTITLE_NOTICE_S", 3600.0)
    video: Path = tmp_path / "One.mkv"
    video.write_bytes(b"fake media")
    service: AppService = _service(tmp_path, FakeTranslationService(), inspector=WorkspaceInspector(FakeMediaProbe()))
    with _notifications(service, _auto_store(tmp_path)) as (owner, frames, _opened):
        _reconcile_automatic(owner)
        assert owner._on_owner(lambda: owner._unsubtitled_at) is not None
        if change == "subtitled":
            write_text_source(tmp_path / "One.srt", "1\n00:00:01,000 --> 00:00:02,000\nHello\n")
        if change == "removed":
            assert _await(partial(_unlinked, video))
        if change == "paused":
            assert owner.handle(_request("set_auto", {"enabled": False}, command_id="pause")).ok
        else:
            _reconcile_automatic(owner)
        owner._on_owner(lambda: setattr(owner, "_unsubtitled_at", 0.0))
        assert _await(lambda: owner._on_owner(lambda: owner._unsubtitled_at is None))

    assert [message for message in _attention(frames) if "napisów" in str(message)] == []


_TOOLS_NOTICE: str = "Praca stoi: nie da się uruchomić FFmpeg albo MKVToolNix, próbuję dalej co 5 min"


class _Tools:
    def __init__(self) -> None:
        self.broken: threading.Event = threading.Event()
        self.refused: list[bool] = []

    def read(self) -> bool:
        self.refused.append(self.broken.is_set())
        return not self.refused[-1]

    def prepare(self, _discovery: object, _cancel: CancellationToken) -> None:
        if not self.read():
            raise ExecutionError(context=ErrorContext(code=ErrorCode.NETWORK_ERROR, message="download failed"))


class _BlockedProbe(FakeMediaProbe):
    def __init__(self, tools: _Tools) -> None:
        self.tools: _Tools = tools

    def identify(self, path: Path, *, cancel: CancellationToken, timeout_s: float) -> MediaCatalog:
        if not self.tools.read():
            raise process_probe_error(path, "mkvmerge", ProcessExecutionError(ProcessFailureReason.START_FAILED))
        return super().identify(path, cancel=cancel, timeout_s=timeout_s)


@pytest.fixture
def quick_scans(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    defaults: dict[str, Any] = cast("dict[str, Any]", AutomationOwner.__init__.__kwdefaults__)
    monkeypatch.setitem(defaults, "scan_interval_s", 0.01)


@pytest.mark.usefixtures("quick_scans")
@pytest.mark.parametrize("blocked", [False, True])
def test_missing_tools_are_reported_once_and_work_starts_by_itself_once_they_are_back(
    tmp_path: Path, *, blocked: bool
) -> None:
    tools: _Tools = _Tools()
    tools.broken.set()
    for name in ("One", "Two"):
        write_media_source(tmp_path / f"{name}.mkv")
    service: AppService = _service(
        tmp_path,
        FakeTranslationService(),
        inspector=WorkspaceInspector(_BlockedProbe(tools) if blocked else FakeMediaProbe()),
        prepare_workspace=None if blocked else tools.prepare,
    )
    with _notifications(service, _auto_store(tmp_path)) as (owner, frames, _opened):
        owner.files_changed(DirectoryChange(reconcile=True))
        assert _await(lambda: len(tools.refused) >= 12)
        started: int = len(owner.state.requests)
        heard: list[object] = _attention(frames)
        tools.broken.clear()
        assert _await(lambda: len(owner.state.requests) == 2)

    assert started == 0
    assert heard == [_TOOLS_NOTICE]


@pytest.mark.usefixtures("quick_scans")
def test_work_cut_by_a_missing_tool_waits_for_it_and_then_repeats_only_its_step(
    narration: Callable[..., _Narration], monkeypatch: pytest.MonkeyPatch
) -> None:
    work: _Narration = narration(ErrorCode.BINARY_NOT_FOUND)
    tools: _Tools = _Tools()
    compose: Callable[..., None] = AppService.__init__
    execute: Callable[..., TaskResult] = _UnsteadyStep.execute

    def with_tools(service: AppService, **options: Any) -> None:
        compose(service, prepare_workspace=tools.prepare, **options)

    def losing_the_tool(step: _UnsteadyStep, task: PlanTask, *others: Any) -> TaskResult:
        if step.voice.failures and task.kind is TaskKind.SYNTHESIZE_SPEECH:
            tools.broken.set()
        return execute(step, task, *others)

    monkeypatch.setattr(AppService, "__init__", with_tools)
    monkeypatch.setattr(_UnsteadyStep, "execute", losing_the_tool)
    monkeypatch.setattr(AutomationOwner, "_step_delays", lambda _owner: (0.01,))
    with work.running() as (owner, frames):
        work.failed(owner, 1)
        assert _await(lambda: tools.refused[-6:] == [True] * 6)
        work.pass_time(owner, 600)
        held: int = work.spoken
        tools.broken.clear()
        assert _await(lambda: owner.state.requests[0].state is RequestState.SUCCEEDED)

    assert (held, work.spoken) == (1, 2)
    assert work.voice.calls.count(TaskKind.TRANSLATE_SUBTITLES) == 1
    assert _attention(frames) == [_TOOLS_NOTICE]


def test_work_that_never_gets_its_tool_back_is_reported_with_the_tool_to_install(
    narration: Callable[..., _Narration],
) -> None:
    work: _Narration = narration(*[ErrorCode.BINARY_NOT_FOUND] * 4)
    with work.running() as (owner, frames):
        for attempt, minutes in enumerate((10, 30, 60), start=1):
            work.failed(owner, attempt)
            work.pass_time(owner, minutes)
        work.failed(owner, 4)
        assert _await(
            lambda: (
                _attention(frames)
                == ["Book.txt: brakuje FFmpeg albo MKVToolNix, uruchom „anishift setup” i naciśnij P"]
            )
        )
        work.pass_time(owner, 6000)

    assert work.spoken == 4


def test_an_outage_of_the_tools_holds_no_repeat_that_only_translates(tmp_path: Path) -> None:
    books: _TwoBooks = _TwoBooks(tmp_path)
    with books.running() as (owner, service, _frames):
        _after_one_book_failed(books, owner, service)
        books.refusing = False
        owner._on_owner(lambda: owner._report_outage(automation_module._TOOLS_OUTAGE))
        books.now += timedelta(minutes=10)
        owner._on_owner(owner._schedule_work_retries)
        assert _await((tmp_path / "ready" / "Two.txt").is_file)

    assert books.calls.count("Two") == 2


@pytest.mark.usefixtures("quick_scans")
@pytest.mark.parametrize("tools", [False, True])
def test_a_read_of_the_ready_folder_never_ends_an_outage_of_the_other_files(tmp_path: Path, *, tools: bool) -> None:
    (tmp_path / "ready").mkdir()
    finished: Path = tmp_path / "ready" / "Old.txt"
    write_text_source(finished, "Finished")
    outage: tuple[str, str, str] = automation_module._TOOLS_OUTAGE if tools else automation_module._LIBRARY_OUTAGE
    store: WatchStateStore = _auto_store(tmp_path)
    store.save(replace(store.load(), notified=frozenset({outage})))
    service: AppService = _service(tmp_path, FakeTranslationService())
    with _notifications(service, store) as (owner, _frames, _opened):
        owner.files_changed(DirectoryChange(paths=(finished,)))
        assert _await(lambda: owner._on_owner(lambda: bool(owner._ready_groups) and not owner._inspecting))
        kept: bool = outage in owner.state.notified
        owner.files_changed(DirectoryChange(reconcile=True))
        assert _await(lambda: outage not in owner.state.notified)

    assert kept


_VOICE_KEY_NOTICE: str = "Praca stoi: brak klucza ElevenLabs, dodaj go w Ustawienia → Połączenia"

_TRANSLATION_KEY_NOTICE: str = "Praca stoi: brak klucza usługi tłumaczenia, dodaj go w Ustawienia → Połączenia"


def _use(service: AppService, preferences: UserSettings, secrets: Mapping[str, Any]) -> None:
    def reload() -> None:
        service._settings = Settings(_env_file=None, **secrets)
        service.save_settings(preferences)

    service.reload_preferences = reload  # type: ignore[method-assign]
    reload()


@pytest.mark.parametrize(
    ("preferences", "secrets", "expected"),
    [
        (
            UserSettings(tts_engine="elevenlabs", tts_voice_id="chosen"),
            {"elevenlabs_api_key": "key"},
            _VOICE_KEY_NOTICE,
        ),
        (
            UserSettings(translation_engine="deepl", tts_engine="edge"),
            {"deepl_api_key": "key"},
            _TRANSLATION_KEY_NOTICE,
        ),
        (
            UserSettings(translation_engine="llm", llm_provider="openrouter", tts_engine="edge"),
            {"openrouter_api_keys": ("key",)},
            _TRANSLATION_KEY_NOTICE,
        ),
    ],
)
def test_a_missing_service_key_stops_auto_before_any_paid_step_and_is_reported_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    preferences: UserSettings,
    secrets: Mapping[str, Any],
    expected: str,
) -> None:
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    (tmp_path / "audiobook").mkdir()
    for name in ("One", "Two", "Three"):
        write_text_source(tmp_path / "audiobook" / f"{name}.txt", "Zdanie do przeczytania.")
    store: WatchStateStore = _auto_store(tmp_path)
    voice: _UnsteadyVoice = _UnsteadyVoice()
    heard: list[object] = []
    for attempt in range(2):
        service: AppService = _real_service(tmp_path, handler_factory=voice)
        _use(service, preferences, {})
        with _notifications(service, store, ready=False) as (owner, frames, _opened):
            _reconcile_automatic(owner)
            _reconcile_automatic(owner)
            assert owner.state.requests == ()
            assert len(owner.state.notified) == 1
            heard.extend(_attention(frames))
            if attempt == 0:
                continue
            _use(service, preferences, secrets)
            assert owner.handle(_request("reload_settings", command_id="key")).ok
            assert _await(lambda: [item.state for item in owner.state.requests] == [RequestState.SUCCEEDED] * 3)
            assert not [key for key in owner.state.notified if key[0] == "settings"]

    assert heard == [expected]


def _interrupted_after_translation(work: _Narration) -> str:
    work.voice.held = threading.Event()
    with work.running() as (owner, _frames):
        assert work.voice.held.wait(_TIMEOUT_S)
        dying: WatchState = owner.state
        run_id: str = dying.requests[0].request_id
        document: dict[str, object] = json.loads(work.store.run_path(run_id).read_bytes())
    document["inflight"] = []
    work.store.run_path(run_id).write_text(json.dumps(document), encoding="utf-8")
    work.store.save(dying)
    work.voice.held = None
    return run_id


def _finished_steps(work: _Narration, run_id: str) -> list[object]:
    document: dict[str, Any] = json.loads(work.store.run_path(run_id).read_bytes())
    return [item["kind"] for item in document["done"]]


def _until_published(work: _Narration, kind: TaskKind) -> int:
    calls: list[TaskKind] = work.voice.calls
    return calls[: calls.index(TaskKind.PUBLISH_ARTIFACT)].count(kind)


def _blocked(plan: ExecutionPlan) -> ExecutionPlan:
    group: GroupPlan = plan.groups[0]
    problem: PlanProblem = PlanProblem("audio_source_missing", "No audio", group.group_id)
    sources: tuple[Artifact, ...] = tuple(item for item in plan.artifacts if item.lifetime is ArtifactLifetime.SOURCE)
    identifiers: tuple[str, ...] = tuple(item.artifact_id for item in sources)
    stopped: GroupPlan = replace(group, artifact_ids=identifiers, task_ids=(), problems=(problem,))
    return ExecutionPlan((stopped,), sources, (), (problem,))


def test_an_interrupted_run_its_new_plan_refuses_keeps_its_paid_steps_and_is_reported_once(
    narration: Callable[..., _Narration], monkeypatch: pytest.MonkeyPatch
) -> None:
    work: _Narration = narration()
    run_id: str = _interrupted_after_translation(work)
    done: list[object] = _finished_steps(work, run_id)
    replan: Callable[..., ExecutionPlan] = AppService.replan
    heard: list[object] = []
    with monkeypatch.context() as patched:
        patched.setattr(AppService, "replan", lambda *groups, **options: _blocked(replan(*groups, **options)))
        for _attempt in range(2):
            with work.running() as (owner, frames):
                assert _await(lambda: owner.state.requests[0].state is RequestState.FAILED)
                _reconcile_automatic(owner)
                heard.extend(_attention(frames))
    kept: list[object] = _finished_steps(work, run_id)
    with work.running() as (owner, _frames):
        preview: ControlResponse = owner.handle(
            _request(
                "resume_preview",
                {"client_id": "p", "group_ids": list(owner.state.requests[0].group_ids)},
                command_id="resume",
            )
        )
        assert preview.ok, preview
        assert owner.handle(
            _request("start", {"client_id": "p", "preview_id": preview.result["preview_id"]}, command_id="start")
        ).ok
        assert _await(lambda: owner.state.requests[0].state is RequestState.SUCCEEDED)

    assert TaskKind.TRANSLATE_SUBTITLES in done
    assert kept == done
    assert _until_published(work, TaskKind.TRANSLATE_SUBTITLES) == 1
    assert heard == ["Book.txt: ustawienia albo pliki nie pozwalają dokończyć pracy, popraw je i naciśnij P"]


@pytest.mark.parametrize("repeated", [False, True])
@pytest.mark.parametrize("secrets", [{}, {"elevenlabs_api_key": "key"}])
def test_a_lost_voice_or_its_key_does_not_stop_the_mix_of_a_finished_recording(
    narration: Callable[..., _Narration], secrets: Mapping[str, Any], *, repeated: bool
) -> None:
    work: _Narration = narration(*([ErrorCode.TIMEOUT] if repeated else []))
    work.voice.unsteady = TaskKind.MIX_NARRATION
    run_id: str = _cut_after_translation(work, repeated=repeated)
    done: list[object] = _finished_steps(work, run_id)
    service: AppService = _real_service(work.root, handler_factory=work.voice)
    _use(service, UserSettings(tts_engine="elevenlabs", tts_voice_id=MAREK_VOICE_ID), secrets)
    with _notifications(service, work.store, clock=lambda: work.now) as (owner, frames, _opened):
        _reconcile_automatic(owner)
        assert _await(lambda: owner.state.requests[0].state is RequestState.SUCCEEDED)

    assert TaskKind.SYNTHESIZE_SPEECH in done
    assert work.spoken == 1
    assert _attention(frames) == []


def _cut_after_translation(work: _Narration, *, repeated: bool) -> str:
    if not repeated:
        return _interrupted_after_translation(work)
    with work.running() as (owner, _frames):
        run_id: str = work.failed(owner, 1).request_id
    work.now += timedelta(minutes=10)
    return run_id


@pytest.mark.parametrize("way", ["restart", "repeat", "resume"])
def test_a_lost_translation_key_does_not_stop_work_that_is_already_translated(
    narration: Callable[..., _Narration], way: str
) -> None:
    failure: list[ErrorCode] = {
        "restart": [],
        "repeat": [ErrorCode.TIMEOUT],
        "resume": [ErrorCode.TTS_AUTH_FAILED],
    }[way]
    work: _Narration = narration(*failure)
    _cut_after_translation(work, repeated=way != "restart")
    service: AppService = _real_service(work.root, handler_factory=work.voice)
    _use(service, UserSettings(translation_engine="deepl", tts_engine="edge"), {})
    with _notifications(service, work.store, clock=lambda: work.now) as (owner, frames, _opened):
        _reconcile_automatic(owner)
        if way == "resume":
            groups: list[str] = list(owner.state.requests[0].group_ids)
            preview: ControlResponse = owner.handle(
                _request("resume_preview", {"client_id": "p", "group_ids": groups}, command_id="resume")
            )
            assert preview.result["can_execute"]
            assert owner.handle(
                _request("start", {"client_id": "p", "preview_id": preview.result["preview_id"]}, command_id="start")
            ).ok
        assert _await(lambda: owner.state.requests[0].state is RequestState.SUCCEEDED)
        assert _await(lambda: bool(owner.state.ready_groups))
        _reconcile_automatic(owner)

    assert _attention(frames) == []
    assert work.voice.calls.count(TaskKind.TRANSLATE_SUBTITLES) == 1
    assert len(owner.state.requests) == 1


@pytest.mark.parametrize("repeated", [False, True])
@pytest.mark.parametrize("voiceless", [False, True])
def test_unfinished_work_waits_for_its_missing_key_or_voice_and_then_finishes_without_paying_again(
    narration: Callable[..., _Narration], *, voiceless: bool, repeated: bool
) -> None:
    work: _Narration = narration(*([ErrorCode.TIMEOUT] if repeated else []))
    run_id: str = _cut_after_translation(work, repeated=repeated)
    done: list[object] = _finished_steps(work, run_id)
    key: dict[str, str] = {"elevenlabs_api_key": "key"}
    preferences: UserSettings = UserSettings(tts_engine="elevenlabs", tts_voice_id="chosen")
    lacking: UserSettings = replace(preferences, tts_voice_id=MAREK_VOICE_ID) if voiceless else preferences
    service: AppService = _real_service(work.root, handler_factory=work.voice)
    _use(service, lacking, key if voiceless else {})
    with _notifications(service, work.store, clock=lambda: work.now) as (owner, frames, _opened):
        _reconcile_automatic(owner)
        assert _await(lambda: bool(_attention(frames)))
        _reconcile_automatic(owner)
        waiting: ProcessingRequest = owner.state.requests[0]
        kept: list[object] = _finished_steps(work, run_id)
        spoken: int = work.spoken
        _use(service, preferences, key)
        assert owner.handle(_request("reload_settings", command_id="key")).ok
        assert _await(lambda: owner.state.requests[0].state is RequestState.SUCCEEDED)
        assert _await(lambda: bool(owner.state.ready_groups))
        _reconcile_automatic(owner)

    assert waiting.state is (RequestState.FAILED if repeated else RequestState.PAUSED)
    assert TaskKind.TRANSLATE_SUBTITLES in done
    assert kept == done
    assert work.voice.calls.count(TaskKind.TRANSLATE_SUBTITLES) == 1
    assert work.spoken == spoken + 1
    assert _attention(frames) == [_VOICE_NOTICE if voiceless else _VOICE_KEY_NOTICE]


@pytest.mark.parametrize("terminal", [RequestState.FAILED, RequestState.PARTIAL])
@pytest.mark.parametrize("followup", ["rebuild", "resume", "changed_source"])
@pytest.mark.parametrize("automatic", [False, True])
def test_terminal_failure_stays_stopped_on_reconcile_and_owner_restart(  # noqa: PLR0915
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, terminal: RequestState, followup: str, *, automatic: bool
) -> None:
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    write_media_source(tmp_path / "One.mkv")
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    store.save(WatchState(policy=AutomationPolicy(auto_enabled=True)))
    translation: FakeTranslationService = FakeTranslationService()
    translate: Mock = Mock(wraps=translation.translate_file)
    monkeypatch.setattr(translation, "translate_file", translate)
    preset: AutoPreset = AutoPreset(
        "notification", "Notification", ProductIntent(frozenset({ProductKind.FULL_PL, ProductKind.SPOKEN_PL}))
    )
    presets: list[AutoPresetFile] = [AutoPresetFile(1, (preset,), preset.preset_id)]
    service: AppService = _service(
        tmp_path, translation, inspector=WorkspaceInspector(FakeMediaProbe()), preset_store=presets
    )
    original_replace: Callable[[Path, Path], Path] = Path.replace
    published: list[Path] = []

    def fail_second_product(source: Path, destination: Path) -> Path:
        if destination.parent == tmp_path and destination.name.endswith(".pl.srt"):
            if published:
                raise OSError("Synthetic publication failure")
            published.append(destination)
        return original_replace(source, destination)

    with _notifications(service, store) as (owner, frames, _opened):
        with monkeypatch.context() as failure:
            if terminal is RequestState.FAILED:
                translate.side_effect = ExecutionError("Synthetic translation failure")
            else:
                failure.setattr(Path, "replace", fail_second_product)
            if automatic:
                _reconcile_automatic(owner)
            else:
                _start(owner, service, auto=True, products=preset.products.requested_products)
            assert _await(lambda: bool(owner.state.requests) and owner.state.requests[0].state is terminal)
            run_id: str = owner.state.requests[0].request_id
        assert owner.handle(_request("status")).ok
        assert owner.state.requests[0].problem is None
        assert len(frames) == 1
        assert frames[0]["title"] == "Materiał do sprawdzenia"
        calls: int = translate.call_count
        _reconcile_automatic(owner)
        assert [item.request_id for item in owner.state.requests] == [run_id]
        assert translate.call_count == calls
        assert len(frames) == 1
    restarted: AppService = _service(
        tmp_path, translation, inspector=WorkspaceInspector(FakeMediaProbe()), preset_store=presets
    )
    with _notifications(restarted, store) as (owner, frames, _opened):
        _reconcile_automatic(owner)
        assert [item.request_id for item in owner.state.requests] == [run_id]
        assert translate.call_count == calls
        assert not frames
        translate.side_effect = None
        if followup == "changed_source":
            write_text_source(tmp_path / "One.srt", "1\n00:00:00,000 --> 00:00:01,000\nChanged text\n")
            _reconcile_automatic(owner)
            assert len(owner.state.requests) == 2
        elif followup == "resume":
            preview: ControlResponse = owner.handle(
                _request(
                    "preview",
                    {
                        "client_id": "notification-test",
                        "group_ids": list(owner.state.requests[0].group_ids),
                        "resume_run_id": run_id,
                    },
                    command_id="resume-preview",
                )
            )
            assert preview.ok, preview
            command: ControlRequest = _request(
                "start",
                {"client_id": "notification-test", "preview_id": preview.result["preview_id"]},
                command_id="resume-start",
            )
            response: ControlResponse = owner.handle(command)
            assert response.ok
            assert response.result["run_id"] == run_id
            assert owner.handle(command) == response
        else:
            retry_id: str = _start(
                owner, restarted, rebuild=True, products=frozenset({ProductKind.FULL_PL, ProductKind.SPOKEN_PL})
            )
            assert retry_id != run_id
        assert _await(lambda: owner.state.requests[-1].state is RequestState.SUCCEEDED)
        if terminal is RequestState.FAILED or followup == "rebuild":
            assert translate.call_count > calls


def test_successful_group_in_failed_run_can_regenerate_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    (tmp_path / "translate").mkdir()
    write_text_source(tmp_path / "translate" / "One.txt", "First text")
    write_text_source(tmp_path / "translate" / "Two.txt", "Second text")
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    store.save(
        WatchState(
            policy=AutomationPolicy(auto_enabled=True),
            recipes=RecipePreferences(translate=TranslateRecipe(text_result=TextResultFormat.SUBTITLES)),
        )
    )
    service: AppService = _service(tmp_path, _failing_translation(monkeypatch, "Second text"))
    with _notifications(service, store, ready=False) as (owner, _frames, _opened):
        run_id: str = _start(owner, service)
        assert _await(lambda: bool(owner.state.requests) and owner.state.requests[0].state is RequestState.FAILED)
    (tmp_path / "translate" / "One.pl.srt").unlink()
    translation: FakeTranslationService = FakeTranslationService()
    restarted: AppService = _service(tmp_path, translation)
    with _notifications(restarted, store, ready=False) as (owner, frames, _opened):
        _reconcile_automatic(owner)
        assert _await(
            lambda: len(owner.state.requests) == 2 and owner.state.requests[-1].state is RequestState.SUCCEEDED
        )
        assert owner.state.requests[0].request_id == run_id
        assert translation.calls == [("First text",)]
        assert not frames


@pytest.mark.parametrize("ready", [False, True])
def test_displayed_only_absence_is_noop_and_does_not_restart_unchanged_sources(  # noqa: PLR0915
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, ready: bool
) -> None:
    monkeypatch.setattr(watch_module, "QUIET_S", 0.0)
    write_media_source(tmp_path / "One.mkv")
    (tmp_path / "One.pl.srt").write_bytes((tmp_path / "One.srt").read_bytes())
    original: bytes = (tmp_path / "One.mkv").read_bytes()
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    store.save(WatchState(policy=AutomationPolicy(auto_enabled=True)))
    preset: AutoPreset = AutoPreset("signless", "Signless", ProductIntent(frozenset({ProductKind.DISPLAYED_PL})))
    presets: list[AutoPresetFile] = [AutoPresetFile(1, (preset,), preset.preset_id)]
    translation: FakeTranslationService = FakeTranslationService()
    service: AppService = _service(
        tmp_path, translation, inspector=WorkspaceInspector(FakeMediaProbe()), preset_store=presets
    )
    with _notifications(service, store, ready=ready) as (owner, frames, _opened):
        _reconcile_automatic(owner)
        assert _await(lambda: bool(owner.state.requests) and owner.state.requests[0].state is RequestState.SUCCEEDED)
        run_id: str = owner.state.requests[0].request_id
        assert owner.state.products == ()
        assert owner.state.ready_groups == ()
        response: ControlResponse = owner.handle(_request("run_result", {"run_id": run_id}))
        assert response.result["result"]["warnings"] == [DISPLAYED_ABSENCE_NOTE]  # type: ignore[index]
        assert not frames
        assert not owner._on_owner(lambda: owner._ready_library)
        _reconcile_automatic(owner)
        assert len(owner.state.requests) == 1
    restarted: AppService = _service(
        tmp_path, translation, inspector=WorkspaceInspector(FakeMediaProbe()), preset_store=presets
    )
    with _notifications(restarted, store, ready=ready) as (owner, frames, _opened):
        _reconcile_automatic(owner)
        assert [request.request_id for request in owner.state.requests] == [run_id]
        loaded: list[str] = []
        original_load: Callable[[Path], RunJournal] = RunJournal.load

        def observed_load(path: Path) -> RunJournal:
            loaded.append(threading.current_thread().name)
            return original_load(path)

        monkeypatch.setattr(RunJournal, "load", observed_load)
        for _ in range(3):
            owner._on_owner(owner._refresh_automatic)
        assert loaded == []
        for _ in range(3):
            _reconcile_automatic(owner)
        assert loaded == []
        response = owner.handle(_request("run_result", {"run_id": run_id}))
        assert response.result["result"]["warnings"] == [DISPLAYED_ABSENCE_NOTE]  # type: ignore[index]
        journal_path: Path = store.run_path(run_id)
        journal_path.write_bytes(journal_path.read_bytes() + b"\n")
        _reconcile_automatic(owner)
        assert loaded
        assert all(name != "anishift-owner" for name in loaded)
        assert len(owner.state.requests) == 1
        assert not owner.state.ready_groups
        assert not frames
        assert (tmp_path / "One.mkv").read_bytes() == original
        assert not (tmp_path / "One.displayed.pl.srt").exists()
        assert translation.calls == []
        (tmp_path / "One.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nChanged\n", encoding="utf-8")
        _reconcile_automatic(owner)
        assert _await(lambda: len(owner.state.requests) == 2)


def test_signless_regeneration_retains_existing_good_library_product(tmp_path: Path) -> None:
    write_media_source(tmp_path / "One.mkv")
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    service: AppService = _service(tmp_path, FakeTranslationService(), inspector=WorkspaceInspector(FakeMediaProbe()))
    with _notifications(service, store) as (owner, frames, _opened):
        _start(owner, service)
        assert _await(lambda: len(frames) == 1)
        original: ReadyGroup = owner.state.ready_groups[0]
        assert original.main_result is not None
        original_bytes: bytes = (tmp_path / original.main_result).read_bytes()
        _start(owner, service, rebuild=True, products=frozenset({ProductKind.DISPLAYED_PL}))
        assert _await(
            lambda: len(owner.state.requests) == 2 and owner.state.requests[-1].state is RequestState.SUCCEEDED
        )
        assert owner.state.ready_groups[0].main_result == original.main_result
        assert (tmp_path / original.main_result).read_bytes() == original_bytes
        assert all(record.available for record in owner._on_owner(lambda: owner._ready_library))


def test_partial_manual_notifies_the_success_and_reports_the_failed_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "translate").mkdir()
    write_text_source(tmp_path / "translate" / "One.txt", "First text")
    write_text_source(tmp_path / "translate" / "Two.txt", "Second text")
    entered: threading.Event = threading.Event()
    release: threading.Event = threading.Event()
    translation: FakeTranslationService = FakeTranslationService()
    translate: Callable[..., FileTranslation] = translation.translate_file

    def selected(*args: object, **kwargs: object) -> FileTranslation:
        if "Second text" in str(args[0]):
            entered.set()
            assert release.wait(_TIMEOUT_S)
            raise ExecutionError("Synthetic translation failure")
        return translate(*args, **kwargs)

    monkeypatch.setattr(translation, "translate_file", Mock(side_effect=selected))
    service: AppService = _service(tmp_path, translation)
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    with _notifications(service, store) as (owner, frames, opened):
        try:
            _start(owner, service)
            assert entered.wait(_TIMEOUT_S)
            assert _await((tmp_path / "translate" / "One.pl.srt").is_file)
            assert owner.handle(_request("status")).ok
            assert not frames
            assert not owner.state.ready_groups
        finally:
            release.set()
        assert _await(lambda: len(frames) == 2)
        successes: list[Mapping[str, object]] = [frame for frame in frames if frame["title"] == "Gotowy materiał"]
        assert len(successes) == 1
        assert successes[0]["message"] == "One"
        owner.tray_action(f"notification:{successes[0]['notification_id']}")
        assert owner.handle(_request("status")).ok
        navigation: Mapping[str, object] = cast(
            "Mapping[str, object]",
            owner.handle(replace(_request("panel_attach"), session_id="panel")).result["navigation"],
        )
        assert navigation["set_id"] == owner.state.ready_groups[0].set_id
        assert not opened
        assert any(frame["title"] == "Materiał do sprawdzenia" for frame in frames)


@pytest.mark.parametrize("fail", [False, True])
def test_inline_regeneration_notifies_only_its_successful_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail: bool
) -> None:
    (tmp_path / "translate").mkdir()
    write_text_source(tmp_path / "translate" / "One.txt", "First text")
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    store.save(
        WatchState(
            policy=AutomationPolicy(auto_enabled=True),
            recipes=RecipePreferences(translate=TranslateRecipe(text_result=TextResultFormat.SUBTITLES)),
        )
    )
    service: AppService = _service(tmp_path, FakeTranslationService())
    with _notifications(service, store) as (owner, frames, _opened):
        _start(owner, service)
        assert _await(lambda: len(frames) == 1)
        old: bytes = (tmp_path / "ready" / "One.pl.srt").read_bytes()
    service = _service(tmp_path, _failing_translation(monkeypatch, "First text") if fail else FakeTranslationService())
    with _notifications(service, store) as (owner, frames, _opened):
        _start(owner, service, rebuild=True)
        assert _await(lambda: len(frames) == 1)
        assert frames[0]["title"] == ("Materiał do sprawdzenia" if fail else "Gotowy materiał")
        assert len(owner.state.ready_groups) == 1
        assert len(owner.state.notified) == 2
        if fail:
            assert (tmp_path / "ready" / "One.pl.srt").read_bytes() == old


@pytest.mark.parametrize("change", ["none", "missing", "replaced", "generation", "attempt", "unknown", "ambiguous"])
def test_notification_refuses_changed_missing_or_unidentified_results_with_a_visible_hint(
    tmp_path: Path, change: str
) -> None:
    service, store, state = _completed_library(tmp_path)
    product: ProductConfirmation = state.products[0]
    request: ProcessingRequest = ProcessingRequest(
        product.request_id,
        product.generation,
        (product.group_id,),
        {},
        product.origin,
        SourceSelection.MANUAL,
        None,
        RequestState.SUCCEEDED,
        1,
        "2026-09-17T12:00:00+00:00",
    )
    state = replace(state, requests=(request,))
    store.save(state)
    opened: list[Path] = []
    panels: list[str] = []
    owner: AutomationOwner = AutomationOwner(
        service, store, instance_id=_INSTANCE, open_result=opened.append, open_panel=lambda: panels.append("Home")
    )
    record: ReadyGroup = state.ready_groups[0]
    identity: LibraryFileIdentity | None = file_identity(tmp_path, product.path)
    assert identity is not None
    owner._publish_notification(
        "Ready", "One", _NotificationTarget(record.set_id, product, identity, (product.request_id, product.generation))
    )
    identifier: str = next(iter(owner._notification_targets))
    path: Path = tmp_path / product.path
    if change == "missing":
        path.unlink()
    elif change == "replaced":
        replacement: Path = tmp_path / "replacement"
        replacement.write_bytes(path.read_bytes())
        os.utime(replacement, ns=(identity.modified_ns, identity.modified_ns))
        replacement.replace(path)
    elif change == "generation":
        owner._state = replace(state, products=(replace(product, generation=product.generation + 1),))
    elif change == "attempt":
        owner._state = replace(state, requests=(replace(request, generation=request.generation + 1),))
    elif change == "unknown":
        identifier = "previous-owner-id"
    elif change == "ambiguous":
        identifier = ""
    thread: threading.Thread = _serving(owner)
    try:
        owner.tray_action(f"notification:{identifier}")
        status: ControlResponse = owner.handle(_request("status"))
        if change == "none":
            assert status.result["notification_problem"] is None
            assert panels == ["Home"]
        else:
            assert bool(status.result["notification_problem"]) is (change != "ambiguous")
            assert panels == ["Home"]
            assert not opened
        navigation: Mapping[str, object] = cast(
            "Mapping[str, object]",
            owner.handle(replace(_request("panel_attach"), session_id="panel")).result["navigation"],
        )
        assert navigation["tab"] == "library"
        assert navigation.get("set_id") == (record.set_id if change == "none" else None)
        assert not opened
    finally:
        owner.request_shutdown()
        thread.join(_TIMEOUT_S)
        service.close()
        assert not thread.is_alive()


def test_group_finished_cannot_claim_ready_before_confirmation(tmp_path: Path) -> None:
    service, store, state = _completed_library(tmp_path)
    owner: AutomationOwner = AutomationOwner(service, store, instance_id=_INSTANCE)
    owner._notify_group(
        RunEvent(
            "new-attempt",
            1,
            RunEventKind.GROUP_FINISHED,
            group_id=state.ready_groups[0].group_id,
            state=TaskState.SUCCEEDED,
        )
    )
    assert owner.state.notified == frozenset()
    assert not owner._notification_targets
    owner._pool.shutdown()
    service.close()


def test_new_products_notify_once_and_a_cache_only_run_does_not_repeat(tmp_path: Path) -> None:
    write_media_source(tmp_path / "One.mkv")
    service: AppService = _service(tmp_path, FakeTranslationService(), inspector=WorkspaceInspector(FakeMediaProbe()))
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    with _notifications(service, store) as (owner, frames, opened):
        first: str = _start(owner, service)
        assert _await(lambda: len(frames) == 1)
        second: str = _start(owner, service, products=frozenset({ProductKind.FULL_PL, ProductKind.SPOKEN_PL}))
        assert _await(lambda: len(frames) == 2)
        assert first != second
        record: ReadyGroup = owner.state.ready_groups[0]
        product: ProductConfirmation = next(item for item in owner.state.products if item.path == record.main_result)
        assert product.request_id == second
        owner.tray_action(f"notification:{frames[-1]['notification_id']}")
        assert owner.handle(_request("status")).ok
        assert owner._pending_panel_open == {"tab": "library", "set_id": record.set_id}
        assert not opened
        third: str = _start(owner, service, auto=True, products=frozenset({ProductKind.FULL_PL, ProductKind.SPOKEN_PL}))
        assert _await(
            lambda: owner.handle(_request("run_result", {"run_id": third})).result.get("state") == "succeeded"
        )
        assert len(frames) == 2
        assert len(owner.state.notified) == 2


def test_failed_notification_receipt_does_not_change_processing_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "translate").mkdir()
    write_text_source(tmp_path / "translate" / "One.txt", "First text")
    service: AppService = _service(tmp_path, FakeTranslationService())
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    save: Callable[[WatchState], None] = store.save

    def without_notifications(state: WatchState) -> None:
        if state.notified:
            raise OSError("Synthetic notification receipt failure")
        save(state)

    monkeypatch.setattr(store, "save", without_notifications)
    with _notifications(service, store) as (owner, frames, opened):
        run_id: str = _start(owner, service)
        assert _await(lambda: bool(owner.state.ready_groups))
        answer: ControlResponse = owner.handle(_request("run_result", {"run_id": run_id}))
        assert answer.result["state"] == "succeeded"
        assert (tmp_path / "ready" / "One.pl.srt").is_file()
        assert not frames
        assert not opened
        assert not store.load().notified


def test_evicted_notification_ids_refuse_instead_of_selecting_a_recent_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, store, _state = _completed_library(tmp_path)
    owner: AutomationOwner = AutomationOwner(service, store, instance_id=_INSTANCE)
    monkeypatch.setattr(automation_module, "_NOTIFICATION_LIMIT", 2)
    owner._publish_notification("Decision", "One", None)
    first: str = next(iter(owner._notification_targets))
    owner._publish_notification("Decision", "Two", None)
    owner._publish_notification("Decision", "Three", None)
    assert len(owner._notification_targets) == 2
    owner._open_notification(first)
    assert owner._status()["notification_problem"]
    owner._pool.shutdown()
    service.close()


def test_pending_source_does_not_delay_notification_or_exact_main_result_opening(tmp_path: Path) -> None:
    source: Path = tmp_path / "translate" / "One.txt"
    source.parent.mkdir()
    write_text_source(source, "First text")
    service: AppService = _service(tmp_path, FakeTranslationService())
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    store.save(
        WatchState(
            policy=AutomationPolicy(auto_enabled=True),
            acquisitions=(_owned(("One.txt", "Two.txt"), ("One.txt",), RequestOrigin.USER, source.stat().st_size),),
        )
    )
    with _notifications(service, store) as (owner, frames, opened):
        _start(owner, service)
        assert _await(lambda: len(frames) == 1)
        record: ReadyGroup = owner.state.ready_groups[0]
        assert record.pending_sources == ("translate/One.txt",)
        assert source.is_file()
        owner.tray_action(f"notification:{frames[0]['notification_id']}")
        assert owner.handle(_request("status")).ok
        assert owner._pending_panel_open == {"tab": "library", "set_id": record.set_id}
        assert not opened
        owner._queue.put(lambda: owner._notify_ready_results((record.group_id,)))
        assert owner.handle(_request("status")).ok
        assert len(frames) == 1


def test_inline_ready_completion_uses_library_provenance_without_a_relocation_record(tmp_path: Path) -> None:
    (tmp_path / "ready").mkdir()
    write_media_source(tmp_path / "ready" / "One.mkv")
    service: AppService = _service(tmp_path, FakeTranslationService(), inspector=WorkspaceInspector(FakeMediaProbe()))
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    with _notifications(service, store) as (owner, frames, opened):
        _start(owner, service)
        assert _await(lambda: len(frames) == 1)
        assert not owner.state.ready_groups
        owner.tray_action(f"notification:{frames[0]['notification_id']}")
        assert owner.handle(_request("status")).result["notification_problem"] is None
        assert owner._pending_panel_open == {"tab": "library", "set_id": owner._ready_library[0].set_id}
        assert not opened


@pytest.mark.parametrize("changed", [False, True])
def test_notification_inventory_and_click_do_not_block_owner_pause_behind_an_independent_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    changed: bool,
) -> None:
    (tmp_path / "ready").mkdir()
    write_media_source(tmp_path / "ready" / "One.mkv")
    translating: threading.Event = threading.Event()
    release: threading.Event = threading.Event()
    inventory_entered: threading.Event = threading.Event()
    service: AppService = _service(
        tmp_path,
        FakeTranslationService(entered=translating, release=release),
        inspector=WorkspaceInspector(FakeMediaProbe()),
    )
    inventory: Callable[[Sequence[Path] | None], tuple[SourceGroup, ...]] = service.library_inventory

    def observed_inventory(paths: Sequence[Path] | None = None) -> tuple[SourceGroup, ...]:
        inventory_entered.set()
        return inventory(paths)

    monkeypatch.setattr(service, "library_inventory", observed_inventory)
    monkeypatch.setattr(episode_fonts_module, "extract_attachments", lambda *_args: ())
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    with _notifications(service, store) as (owner, frames, opened), ThreadPoolExecutor(max_workers=2) as clients:
        try:
            _start(owner, service)
            assert translating.wait(_TIMEOUT_S)
            with service._discover_lock:
                release.set()
                assert inventory_entered.wait(_TIMEOUT_S)
                answer: ControlResponse = clients.submit(
                    owner.handle,
                    _request("set_auto", {"enabled": False}, command_id="pause-during-offer"),
                ).result(timeout=_TIMEOUT_S)
                assert answer.ok
                assert not frames
        finally:
            release.set()
        assert _await(lambda: len(frames) == 1)
        assert not owner.state.ready_groups
        product: Path = tmp_path / "ready" / "One.pl.srt"
        if changed:
            product.write_bytes(b"Replaced result")
        inventory_entered.clear()
        with service._discover_lock:
            independent: Future[tuple[SourceGroup, ...]] = clients.submit(service.library_inventory)
            assert inventory_entered.wait(_TIMEOUT_S)
            owner.tray_action(f"notification:{frames[0]['notification_id']}")
            answer = clients.submit(
                owner.handle,
                _request("set_auto", {"enabled": False}, command_id="pause-after-click"),
            ).result(timeout=_TIMEOUT_S)
            assert answer.ok
            assert not opened
            assert owner._pending_panel_open is not None
            assert owner._pending_panel_open.get("set_id") == (None if changed else owner._ready_library[0].set_id)
        independent.result(timeout=_TIMEOUT_S)
        assert bool(owner.handle(_request("status")).result["notification_problem"]) is changed


def test_notification_navigation_does_not_require_explorer_and_owner_answers_the_next_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "translate").mkdir()
    write_text_source(tmp_path / "translate" / "One.txt", "First text")
    service: AppService = _service(tmp_path, FakeTranslationService())
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    with _notifications(service, store) as (owner, frames, opened):
        _start(owner, service)
        assert _await(lambda: len(frames) == 1)
        launch: Mock = Mock()
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.delenv("SYSTEMROOT", raising=False)
        monkeypatch.setattr(subprocess, "Popen", launch)
        owner._open_result = lambda path: tray_module.open_path(path, show_folder=True)
        owner.tray_action(f"notification:{frames[0]['notification_id']}")
        answer: ControlResponse = owner.handle(_request("set_auto", {"enabled": False}))
        assert answer.ok
        status: ControlResponse = owner.handle(_request("status"))
        assert status.ok
        assert status.result["notification_problem"] is None
        assert owner._pending_panel_open == {"tab": "library", "set_id": owner.state.ready_groups[0].set_id}
        assert not opened
        launch.assert_not_called()


def test_previous_notification_cannot_open_the_next_regenerated_revision(tmp_path: Path) -> None:
    (tmp_path / "translate").mkdir()
    write_text_source(tmp_path / "translate" / "One.txt", "First text")
    service: AppService = _service(tmp_path, FakeTranslationService())
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    store.save(
        WatchState(
            policy=AutomationPolicy(auto_enabled=True),
            recipes=RecipePreferences(translate=TranslateRecipe(text_result=TextResultFormat.SUBTITLES)),
        )
    )
    with _notifications(service, store) as (owner, frames, opened):
        _start(owner, service)
        assert _await(lambda: len(frames) == 1)
        _start(owner, service, rebuild=True)
        assert _await(lambda: len(frames) == 2)
        owner.tray_action(f"notification:{frames[0]['notification_id']}")
        assert owner.handle(_request("status")).result["notification_problem"]
        assert not opened
        owner.tray_action(f"notification:{frames[1]['notification_id']}")
        assert owner.handle(_request("status")).result["notification_problem"] is None
        assert owner._pending_panel_open == {"tab": "library", "set_id": owner.state.ready_groups[0].set_id}
        assert not opened


def test_legacy_success_receipt_still_suppresses_an_offer_after_relocation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "translate").mkdir()
    write_text_source(tmp_path / "translate" / "One.txt", "First text")
    service: AppService = _service(tmp_path, FakeTranslationService())
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    entered: threading.Event = threading.Event()
    release: threading.Event = threading.Event()
    execute: Callable[[ReadyStore, ReadyMove], None] = ReadyStore.execute

    def held(ready: ReadyStore, move: ReadyMove) -> None:
        entered.set()
        assert release.wait(_TIMEOUT_S)
        execute(ready, move)

    monkeypatch.setattr(ReadyStore, "execute", held)
    with _notifications(service, store) as (owner, frames, _opened):
        try:
            run_id: str = _start(owner, service)
            assert entered.wait(_TIMEOUT_S)
            assert owner.handle(_request("status")).ok
            assert not frames
            request: ProcessingRequest = owner.state.requests[0]
            key: tuple[str, str, str] = (
                request.group_ids[0],
                f"{run_id}:{request.generation}",
                str(TaskState.SUCCEEDED),
            )

            def record_receipt() -> None:
                assert owner._save(replace(owner.state, notified=frozenset({key})))

            owner._queue.put(record_receipt)
            assert owner.handle(_request("status")).ok
        finally:
            release.set()
        assert _await(lambda: bool(owner.state.ready_groups))
        assert owner.handle(_request("status")).ok
        assert not frames
        record: ReadyGroup = owner.state.ready_groups[0]
        assert owner.state.notified == frozenset({(record.group_id, key[1], key[2])})


def test_ambiguous_native_click_selects_nothing_and_requests_visible_panel_feedback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "translate").mkdir()
    write_text_source(tmp_path / "translate" / "One.txt", "First text")
    write_text_source(tmp_path / "translate" / "Two.txt", "Second text")
    service: AppService = _service(tmp_path, FakeTranslationService())
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    with _notifications(service, store) as (owner, frames, opened):
        _start(owner, service)
        assert _await(lambda: len(frames) == 2)
        desktop_frames: list[Mapping[str, object]] = []
        owner.attach_broadcast(lambda frame, _terminal: desktop_frames.append(frame))
        assert owner.handle(replace(_request("panel_attach"), session_id="notification-panel")).ok
        monkeypatch.setattr(TrayIcon, "_run", lambda self: self._ready.set())
        tray: TrayIcon = TrayIcon(owner.tray_action)
        tray._window = 1
        tray._arm_timer = lambda _identifier: 1
        try:
            for frame in frames:
                tray.notify(str(frame["title"]), str(frame["message"]), str(frame["notification_id"]))
            tray._submit_balloon(lambda _balloon: True)
            tray._tray_event(1, (1 << 16) | _Message.BALLOON_SHOW)
            tray._tray_event(1, (1 << 16) | _Message.BALLOON_TIMEOUT)
            tray._submit_balloon(lambda _balloon: True)
            tray._tray_event(1, (1 << 16) | _Message.BALLOON_SHOW)
            tray._tray_event(1, (1 << 16) | _Message.BALLOON_CLICK)
            status: ControlResponse = owner.handle(_request("status"))
            assert status.result["notification_problem"] is None
            assert {"event": "panel_open", "payload": {"tab": "library"}} in desktop_frames
            assert not opened
            owner.tray_action("open")
            assert owner.handle(_request("status")).result["notification_problem"] is None
            assert {"event": "panel_open", "payload": {}} in desktop_frames
        finally:
            tray._window = 0
            tray.close()


def _unlinked(path: Path) -> bool:
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        return False
    return True


@pytest.mark.parametrize("attached", [False, True])
@pytest.mark.parametrize("change", ["valid", "unknown", "deleted", "deleted_before_attach"])
def test_notification_routes_through_owner_session_and_app_to_library(  # noqa: PLR0915
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, attached: bool, change: str
) -> None:
    (tmp_path / "translate").mkdir()
    write_text_source(tmp_path / "translate" / "One.txt", "First text")
    write_text_source(tmp_path / "translate" / "Two.txt", "Second text")
    service: AppService = _service(tmp_path, FakeTranslationService())
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    monkeypatch.setattr(interactive_app, "TerminalRenderer", Mock())
    monkeypatch.setattr(tray_module, "raise_panel", Mock())
    with _notifications(service, store) as (owner, frames, opened):
        _start(owner, service)
        assert _await(lambda: len(frames) == 2)
        frame: Mapping[str, object] = next(item for item in frames if item["message"] == "Two")
        record: ReadyGroup = next(item for item in owner.state.ready_groups if item.stem == "Two")
        assert record.main_result is not None
        main_result: Path = tmp_path / record.main_result
        launch: Mock = Mock()
        owner._open_panel = launch
        endpoint: str = control_endpoint(tmp_path / ".control")
        key: bytes = os.urandom(32)
        server: ControlServer = ControlServer(endpoint, key, owner.handle, on_disconnect=owner.disconnect)
        owner.attach_broadcast(server.broadcast)
        session: ResidentSession = ResidentSession(tmp_path, lambda: ControlClient(endpoint, key))
        application: interactive_app._InteractiveApplication = interactive_app._InteractiveApplication(service)
        controller: StateController | None = None
        try:
            if attached:
                controller = StateController(session, lambda: None)
                application._state = controller
                assert _await(lambda: bool(owner._panels))
            if change == "deleted":
                assert _await(lambda: _unlinked(main_result))
            identifier: str = "" if change == "unknown" else str(frame["notification_id"])
            owner.tray_action(f"notification:{identifier}")
            assert owner.handle(_request("status")).ok
            if not attached:
                launch.assert_called_once_with()
                if change == "deleted_before_attach":
                    assert _await(lambda: _unlinked(main_result))
                controller = StateController(session, lambda: None)
                application._state = controller
            else:
                launch.assert_not_called()
            assert controller is not None
            assert _await(lambda: controller is not None and controller._open_requested is not None)
            application._handle_idle()
            assert application._mode is interactive_app._ViewMode.STATE
            assert controller._tab == _Tab.FILES
            assert _await(lambda: controller is not None and controller._connected)
            if change == "valid" or (attached and change == "deleted_before_attach"):
                assert _await(lambda: controller is not None and controller._library_target is None)
                assert library_rows(controller._snapshot)[controller._selected]["set_id"] == record.set_id
            else:
                assert controller._library_target is None
                rows: list[Mapping[str, object]] = library_rows(controller._snapshot)
                assert not rows or rows[controller._selected]["set_id"] != record.set_id
            owner.tray_action(f"notification:{identifier}")
            assert owner.handle(_request("status")).ok
            assert _await(lambda: controller is not None and controller._open_requested is not None)
            application._handle_idle()
            assert controller._library_target is None
            assert controller._tab == _Tab.FILES
            owner.tray_action("open")
            assert owner.handle(_request("status")).ok
            assert _await(lambda: controller is not None and controller._open_requested is not None)
            application._handle_idle()
            assert str(application._mode) == "home"
            assert not opened
        finally:
            if controller is not None:
                controller.close()
                controller._thread.join(_TIMEOUT_S)
            application._mascot.close()
            session.close()
            server.close()
