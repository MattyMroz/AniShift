from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from typing import Final, cast

import pytest
from conftest import HANG_GUARD_S
from rich.text import Text
from test_anime_episodes import _searching_panel

import anishift.application.automation as automation_module
from anishift.application import (
    DELETION_BATCH,
    AppService,
    EpisodeOfferView,
    GroupIntent,
    LibrarySet,
    ProductIntent,
    ProductKind,
    RefusalReason,
    RunEvent,
    RunEventKind,
    RunMode,
    SubscriptionRow,
    TaskKind,
    TaskState,
)
from anishift.application.control_views import (
    LibraryFile,
    LibraryFileIdentity,
    PlanPreview,
    PreviewGroup,
    PreviewTask,
    RunProgressSnapshot,
    encode_view,
)
from anishift.cli.exit_codes import EXIT_SUCCESS
from anishift.cli.interactive import app as interactive_app
from anishift.cli.interactive import state as state_module
from anishift.cli.interactive import state_library, state_texts
from anishift.cli.interactive.anime import _Screen
from anishift.cli.interactive.mascot import MascotController
from anishift.cli.interactive.progress import RichRunProgress
from anishift.cli.interactive.settings import SettingsController
from anishift.cli.interactive.state import StateController, StateResult, refusal_text
from anishift.cli.interactive.state_processing import cancel_command
from anishift.cli.resident import ResidentSession
from anishift.platform.local_control import (
    ControlClient,
    ControlError,
    ControlErrorCode,
    ControlRequest,
    ControlResponse,
    ControlServer,
    control_endpoint,
)

_SETTINGS_FAILURE: Final[str] = "The settings view could not be closed"
_SESSION_CLOSED: Final[str] = "The resident session is already closed"


@pytest.mark.integration
def test_observe_loss_keeps_open_offer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(state_module, "_RECONNECT_S", 0.01)
    with _searching_panel(tmp_path) as (controller, panel, session, release, _owner):
        catalog: ControlClient | None = session._catalog
        observed: ResidentSession | None = panel._session
        assert observed is not None
        observed.close()
        deadline: float = monotonic() + HANG_GUARD_S
        while (panel._session is observed or not panel._connected) and monotonic() < deadline:
            time.sleep(0.01)
        assert panel._session is not observed
        assert panel._connected
        assert session._catalog is catalog
        assert controller._offer_view is not None
        view: EpisodeOfferView = controller._offer_view
        assert session.episode_offer_get(view.offer_id)["state"] == "ready"
        session.episode_choose(
            view, view.offer.candidates[0].stream, command_id="reconnected", deviation_confirmed=True
        )
        assert not release.is_set()


@pytest.mark.integration
def test_catalog_session_closed_expires_offer(tmp_path: Path) -> None:
    with _searching_panel(tmp_path) as (controller, _panel, session, _release, _owner):
        session.interrupt_reads()
        controller.refresh_offer()
        deadline: float = monotonic() + HANG_GUARD_S
        while controller._screen is not _Screen.PROBLEM and monotonic() < deadline:
            time.sleep(0.01)
        assert "Oferta wygasła — otwórz ponownie" in controller.render(80, 24).plain


def _sent_cancels(targets: tuple[tuple[str, str], ...]) -> list[tuple[str, dict[str, object]]]:
    sent: list[tuple[str, dict[str, object]]] = []
    for target in targets:
        kind, payload = cancel_command(target, "batch")
        assert payload[DELETION_BATCH] == "batch"
        sent.append((kind, {key: value for key, value in payload.items() if key != DELETION_BATCH}))
    return sent


def _cancel_row(controller: StateController) -> None:
    known: set[threading.Thread] = set(threading.enumerate())
    controller.handle_key("delete")
    for thread in threading.enumerate():
        if thread.name == "anishift-processing-cancel" and thread not in known:
            thread.join(HANG_GUARD_S)
    controller._cancelled.clear()


def _live_snapshot(run_id: str, labels: dict[str, str], events: tuple[RunEvent, ...]) -> RunProgressSnapshot:
    return RunProgressSnapshot(
        run_id,
        PlanPreview(
            f"preview-{run_id}",
            "instance",
            tuple(
                PreviewGroup(
                    group_id,
                    GroupIntent(group_id, RunMode.AUTO, ProductIntent(frozenset({ProductKind.FULL_PL}))),
                    (),
                    (),
                )
                for group_id in labels
            ),
            tuple(PreviewTask(f"tts-{group_id}", group_id, TaskKind.SYNTHESIZE_SPEECH) for group_id in labels),
            (),
        ),
        labels,
        events,
    )


def _live_material(group_id: str, run_id: str = "run", state: str = "running") -> dict[str, object]:
    return {
        "material_id": group_id,
        "group_id": group_id,
        "name": group_id,
        "stage": "processing",
        "state": state,
        "run_id": run_id,
        "group_ids": [group_id],
        "active": True,
    }


@pytest.mark.parametrize(("columns", "rows"), [(80, 24), (120, 40)])
@pytest.mark.parametrize(
    ("state", "acquisition_state", "problem", "expected", "percentage"),
    [
        ("downloading", "accepted", None, "Pobieranie", True),
        ("metaDL", "accepted", None, "Łączenie", True),
        ("stoppedDL", "accepted", None, "Pobieranie", True),
        ("stoppedUP", "accepted", None, "Pobrane", True),
        (None, "accepted", None, "Łączenie", False),
        ("downloading", "accepted", "unavailable", "Brak połączenia", False),
        ("missingFiles", "accepted", None, "Błąd pobierania", False),
        ("uploading", "accepted", None, "Pobrane", True),
        ("stalledUP", "accepted", None, "Pobrane", True),
        ("forcedUP", "accepted", None, "Pobrane", True),
        ("queuedUP", "accepted", None, "Pobrane", True),
        ("moving", "accepted", None, "Przenoszenie", True),
    ],
)
def test_processing_renders_named_owner_download_states_without_invented_measurement(  # noqa: PLR0913, PLR0917
    monkeypatch: pytest.MonkeyPatch,
    columns: int,
    rows: int,
    state: str | None,
    acquisition_state: str,
    problem: str | None,
    expected: str,
    percentage: bool,
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    controller._connected = True
    controller._notice = ""
    controller._snapshot = {
        "auto_enabled": True,
        "transfers_problem": problem,
        "materials": [
            {
                "material_id": "hash:0",
                "acquisition_id": "order",
                "info_hash": "hash",
                "stage": "download",
                "name": "Episode 01.mkv",
                "state": state,
                "acquisition_state": acquisition_state,
                "progress": 0.37,
            }
        ],
    }
    calls: list[object] = []
    monkeypatch.setattr(controller, "_command", lambda *args: calls.append(args))
    monkeypatch.setattr(controller, "_cancel_hidden", lambda targets, *_: calls.extend(_sent_cancels(targets)))
    try:
        frame: str = controller.render(columns, rows).plain
        assert "Episode 01.mkv" in frame
        assert expected in frame
        assert ("37%" in frame) is percentage
        assert "%" in frame
        assert "--" not in frame
        assert "hash" not in frame
        assert "░" in frame
        assert ("█" in frame) is percentage
        assert "Del usuń" in frame
        assert len(frame.splitlines()) <= rows
        assert all(len(line) <= columns for line in frame.splitlines())
        _cancel_row(controller)
        assert calls == [("transfer", {"info_hash": "hash", "action": "cancel"})]
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize(
    ("state", "requested", "action", "hint"),
    [
        ("stoppedDL", "stop", "resume", "W wznów"),
        ("pausedDL", "stop", "resume", "W wznów"),
        ("stoppedDL", None, "stop", "W wstrzymaj"),
        ("downloading", None, "stop", "W wstrzymaj"),
        ("stalledDL", None, "stop", "W wstrzymaj"),
        ("queuedDL", None, "stop", "W wstrzymaj"),
    ],
)
def test_processing_toggles_one_download_with_w(
    monkeypatch: pytest.MonkeyPatch, state: str, requested: str | None, action: str, hint: str
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    controller._connected = True
    controller._snapshot = {
        "materials": [
            {
                "material_id": "download",
                "info_hash": "hash",
                "stage": "download",
                "acquisition_state": "accepted",
                "state": state,
                "action": requested,
                "name": "Episode.mkv",
            }
        ]
    }
    calls: list[object] = []
    monkeypatch.setattr(controller, "_command", lambda *args: calls.append(args))
    monkeypatch.setattr(controller, "_cancel_hidden", lambda targets, *_: calls.extend(_sent_cancels(targets)))
    try:
        assert hint in controller.render(120, 40).plain
        controller.handle_key("text:w")
        assert calls == [("transfer", {"info_hash": "hash", "action": action})]
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


_BLUE_BOX: Final[dict[str, object]] = {
    "anilist_id": 7,
    "series": "Blue Box",
    "entry_title": "Blue Box Season 2",
    "season": 2,
    "episode": 2,
}


def test_processing_names_a_keyed_row_after_its_entry_and_episode_and_another_after_its_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    controller._connected = True
    controller._episode_info = {7: {2: ("Admiration", None)}}
    download: dict[str, object] = {
        "material_id": "download",
        "info_hash": "hash",
        "stage": "download",
        "acquisition_state": "accepted",
        "state": "downloading",
        "progress": 0.5,
    }
    view: RunProgressSnapshot = _live_snapshot(
        "run",
        {"local": "Blue Box - S02E03 - Kiss.mkv"},
        (RunEvent("run", 1, RunEventKind.TASK_STARTED, group_id="local", task_id="tts-local"),),
    )
    controller._runs = {"run": (view.preview.preview_id, RichRunProgress.from_snapshot(view, lambda: None))}
    controller._snapshot = {
        "materials": [
            {**download, **_BLUE_BOX, "name": "[Grp] Ao no Hako - 26.mkv"},
            {**download, "material_id": "hand", "info_hash": "other", "name": "Hand.mkv"},
            {**_live_material("local"), **_BLUE_BOX, "episode": 3},
        ],
        "requests": [{"request_id": "run", "state": "running"}],
    }
    try:
        frame: str = controller.render(160, 40).plain
        assert "Blue Box Season 2 · S02E02 · Admiration" in frame
        assert "Blue Box Season 2 · S02E03" in frame
        assert "Hand.mkv" in frame
        assert "Ao no Hako" not in frame
        assert "Kiss" not in frame
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def test_processing_asks_once_for_the_episode_titles_of_each_keyed_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    asked: list[list[object]] = []
    monkeypatch.setattr(controller, "_load_episodes", lambda ids, key=None: asked.append(sorted(ids)))
    controller._snapshot = {
        "materials": [
            {
                "material_id": "download",
                "stage": "download",
                "acquisition_state": "accepted",
                "name": "a.mkv",
                **_BLUE_BOX,
            },
            {"material_id": "hand", "stage": "download", "acquisition_state": "accepted", "name": "Hand.mkv"},
        ]
    }
    try:
        controller.show_processing()
        controller._switch_tab(state_module._Tab.FILES)
        controller.show_processing()
        assert asked == [[7], []]
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize(
    ("state", "started", "action", "paused", "label", "hint", "command"),
    [
        ("stoppedDL", False, None, False, "Wybór pliku", None, None),
        ("stoppedDL", False, "resume", False, "Wybór pliku", None, None),
        ("stoppedDL", False, None, True, "Wstrzymane", None, None),
        ("stoppedDL", False, "stop", False, "Wstrzymane", "W wznów", "resume"),
        ("stoppedDL", True, "stop", False, "Wstrzymane", "W wznów", "resume"),
        ("stoppedDL", True, None, False, "Pobieranie", "W wstrzymaj", "stop"),
        ("stoppedDL", True, "resume", False, "Pobieranie", "W wstrzymaj", "stop"),
        ("stoppedUP", True, None, False, "Pobrane", "W wstrzymaj", "stop"),
        ("stoppedUP", True, "stop", False, "Wstrzymane", "W wznów", "resume"),
    ],
)
def test_processing_tells_a_download_the_owner_has_not_started_from_a_stopped_one(  # noqa: PLR0913
    monkeypatch: pytest.MonkeyPatch,
    *,
    state: str,
    started: bool,
    action: str | None,
    paused: bool,
    label: str,
    hint: str | None,
    command: str | None,
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    controller._connected = True
    controller._snapshot = {
        "paused": paused,
        "materials": [
            {
                "material_id": "download",
                "info_hash": "hash",
                "stage": "download",
                "acquisition_state": "accepted",
                "state": state,
                "content_started": started,
                "automatic": True,
                "action": action,
                "name": "Episode.mkv",
            }
        ],
    }
    calls: list[object] = []
    monkeypatch.setattr(controller, "_command", lambda *args: calls.append(args))
    monkeypatch.setattr(controller, "_cancel_hidden", lambda targets, *_: calls.extend(_sent_cancels(targets)))
    try:
        frame: str = controller.render(120, 40).plain
        assert label in frame
        assert ("Wstrzymane" in frame) is (label == "Wstrzymane")
        assert {text for text in ("W wznów", "W wstrzymaj") if text in frame} == ({hint} if hint else set())
        controller.handle_key("text:w")
        assert calls == ([] if command is None else [("transfer", {"info_hash": "hash", "action": command})])
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize(
    ("state", "acquisition_state"),
    [
        ("metaDL", "accepted"),
        ("forcedMetaDL", "accepted"),
        (None, "pending_send"),
        ("stoppedDL", "pending_send"),
        ("error", "accepted"),
        ("missingFiles", "accepted"),
    ],
)
def test_processing_only_allows_cancel_for_metadata_and_client_errors(
    monkeypatch: pytest.MonkeyPatch, state: str | None, acquisition_state: str
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    controller._connected = True
    controller._snapshot = {
        "materials": [
            {
                "material_id": "download",
                "info_hash": "hash",
                "stage": "download",
                "acquisition_state": acquisition_state,
                "state": state,
                "name": "Episode.mkv",
            }
        ]
    }
    calls: list[object] = []
    monkeypatch.setattr(controller, "_command", lambda *args: calls.append(args))
    monkeypatch.setattr(controller, "_cancel_hidden", lambda targets, *_: calls.extend(_sent_cancels(targets)))
    try:
        frame: str = controller.render(120, 40).plain
        assert "W wstrzymaj" not in frame
        assert "W wznów" not in frame
        assert "Del usuń" in frame
        controller.handle_key("text:w")
        assert calls == []
        _cancel_row(controller)
        assert calls == [("transfer", {"info_hash": "hash", "action": "cancel"})]
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def test_metadata_stop_refusal_has_a_polish_explanation() -> None:
    problem: ControlError = ControlError(
        "Metadata selection is unconfirmed",
        code=ControlErrorCode.REFUSED,
        reason="transfer_metadata_pending",
        answered=True,
    )
    assert refusal_text(problem) == "Trwa przygotowanie pobrania · poczekaj na potwierdzenie wyboru plików"


def test_processing_labels_predecessor_wait_without_attention_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    controller._connected = True
    controller._snapshot = {
        "materials": [
            {
                "material_id": "download",
                "info_hash": "hash",
                "stage": "download",
                "acquisition_state": "accepted",
                "state": "stoppedDL",
                "name": "Episode.mkv",
                "reason": "waiting_previous_transfer",
                "problem": None,
            }
        ]
    }
    try:
        frame: str = controller.render(120, 40).plain
        assert "W kolejce" in frame
        assert "Do sprawdzenia" not in frame
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def _failed_row(group_id: str, **fields: object) -> dict[str, object]:
    return {
        "material_id": group_id,
        "group_id": group_id,
        "name": f"{group_id}.mkv",
        "stage": "waiting",
        "state": "failed",
        "reason": "processing_failed",
        "run_id": "run",
        "active": False,
        "attention": True,
        **fields,
    }


def _failure_panel(monkeypatch: pytest.MonkeyPatch, failed: dict[str, object]) -> StateController:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    controller._connected = True
    controller._snapshot = {
        "auto_enabled": True,
        "materials": [
            failed,
            {
                "material_id": "Other",
                "group_id": "Other",
                "name": "Other.mkv",
                "stage": "waiting",
                "reason": "subtitle_source_missing",
                "active": False,
                "attention": True,
            },
        ],
    }
    return controller


@pytest.mark.parametrize(
    ("fields", "line"),
    [
        (
            {"failed_step": "synthesize_speech", "failure_code": "TTS_INPUT_INVALID"},
            "Błąd w kroku Nagrywanie · lektor odrzucił tekst do przeczytania · P sam nie pomoże",
        ),
        (
            {"failed_step": "translate_subtitles", "failure_code": "LLM_QUOTA_EXHAUSTED"},
            "Błąd w kroku Tłumaczenie · wyczerpany limit modelu · P pomoże po odnowieniu limitu",
        ),
        (
            {"failed_step": "translate_subtitles", "failure_code": "LLM_PROVIDER_UNAVAILABLE"},
            "Błąd w kroku Tłumaczenie · usługa modelu niedostępna · P może pomóc",
        ),
        (
            {"failed_step": "compose_mkv", "failure_code": "UNEXPECTED"},
            "Błąd w kroku Składanie · nieoczekiwany błąd, szczegóły w logu (L) · P może pomóc",
        ),
        ({"failed_step": "synthesize_speech", "failure_code": None}, "Błąd w kroku Nagrywanie · powód w logu (L)"),
        ({}, "Błąd · powód w logu (L)"),
        (
            {"state": "cancelled", "failed_step": "mix_narration", "failure_code": None},
            "Anulowano w kroku Miksowanie · P dokończy pracę",
        ),
    ],
)
def test_processing_names_the_failed_step_and_reason_under_the_cursor(
    monkeypatch: pytest.MonkeyPatch, fields: dict[str, object], line: str
) -> None:
    controller: StateController = _failure_panel(monkeypatch, _failed_row("Alpha", **fields))
    try:
        frame: list[str] = [row.strip() for row in controller.render(100, 24).plain.splitlines()]
        assert line in frame
        assert any("Alpha.mkv" in row and "Błąd przetwarzania" in row for row in frame)
        controller.handle_key("down")
        moved: str = controller.render(100, 24).plain
        assert line not in moved
        assert "Błąd w kroku" not in moved
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def test_processing_names_the_failed_step_of_the_row_under_the_mouse(monkeypatch: pytest.MonkeyPatch) -> None:
    failed: dict[str, object] = _failed_row("Alpha", failed_step="synthesize_speech", failure_code="TTS_INPUT_INVALID")
    controller: StateController = _failure_panel(monkeypatch, failed)
    line: str = "Błąd w kroku Nagrywanie · lektor odrzucił tekst do przeczytania · P sam nie pomoże"
    try:
        controller.handle_key("down")
        elsewhere: list[str] = controller.render(100, 24).plain.splitlines()
        assert line not in "\n".join(elsewhere)
        hovered: list[str] = controller.render(100, 24, hovered=0).plain.splitlines()
        assert line in "\n".join(hovered)
        assert [index for index, row in enumerate(hovered) if "Alpha.mkv" in row] == [
            index for index, row in enumerate(elsewhere) if "Alpha.mkv" in row
        ]
        controller.handle_key("up")
        assert line not in controller.render(100, 24, hovered=1).plain
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def test_download_handoff_keeps_selection_until_real_task_start_and_removes_finished_material(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    controller._connected = True
    controller._notice = ""
    item: dict[str, object] = {
        "material_id": "order",
        "acquisition_id": "order",
        "stage": "download",
        "acquisition_state": "accepted",
        "name": "Episode 01.mkv",
        "state": "metaDL",
    }
    controller._snapshot = {"materials": [item], "requests": [{"request_id": "run", "state": "accepted"}]}
    calls: list[object] = []
    monkeypatch.setattr(controller, "_command", lambda *args: calls.append(args))
    monkeypatch.setattr(controller, "_cancel_hidden", lambda targets, *_: calls.extend(_sent_cancels(targets)))
    try:
        identity: list[str] = controller._processing_row_ids()
        item.update(material_id="hash:0", group_id="a", state="downloading", progress=0.37)
        assert controller._processing_row_ids() == identity
        assert "37%" in controller.render(80, 24).plain
        item.update(stage="waiting", reason="preparing", downloaded=True)
        assert "Przygotowanie" in controller.render(80, 24).plain
        assert " |   0% | " in controller.render(80, 24).plain
        assert "Del usuń" not in controller.render(80, 24).plain
        item.update(reason="finalization_failed", problem="finalization_failed", acquisition_state="complete")
        assert "Błąd zapisu" in controller.render(80, 24).plain
        assert "Episode 01.mkv" in controller.render(80, 24).plain
        assert "Błąd pobierania" not in controller.render(80, 24).plain
        item.update(reason="preparing", problem=None)
        _cancel_row(controller)
        assert calls == []
        item.update(stage="processing", state="accepted", run_id="run", group_ids=["a"])
        view: RunProgressSnapshot = _live_snapshot("run", {"a": "Episode 01.mkv"}, ())
        progress: RichRunProgress = RichRunProgress.from_snapshot(view, lambda: None)
        controller._runs = {"run": (view.preview.preview_id, progress)}
        assert "Przygotowanie" in controller.render(80, 24).plain
        assert "Del usuń" in controller.render(80, 24).plain
        _cancel_row(controller)
        assert calls == [("cancel", {"run_id": "run"})]
        progress.emit(RunEvent("run", 1, RunEventKind.TASK_STARTED, group_id="a", task_id="tts-a"))
        progress.emit(
            RunEvent("run", 2, RunEventKind.TASK_PROGRESS, group_id="a", task_id="tts-a", progress_percent=42)
        )
        assert controller._processing_row_ids() == identity
        assert len(controller._processing_rows()) == 1
        assert "42%" in controller.render(80, 24).plain
        _cancel_row(controller)
        assert calls == [("cancel", {"run_id": "run"}), ("cancel", {"run_id": "run"})]
        progress.emit(RunEvent("run", 3, RunEventKind.GROUP_FINISHED, group_id="a", state=TaskState.SUCCEEDED))
        assert controller._processing_rows() == []
        assert "Episode 01.mkv" not in controller.render(80, 24).plain
        _cancel_row(controller)
        assert len(calls) == 2
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("request_state", ["accepted", "running"])
@pytest.mark.parametrize("acquisition_state", [None, "uncertain"])
def test_local_admitted_material_is_preparing_before_progress_restore_and_first_task(
    monkeypatch: pytest.MonkeyPatch, request_state: str, acquisition_state: str | None
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    item: dict[str, object] = {
        **_live_material("local", state=request_state),
        "name": "Local.mkv",
        "acquisition_state": acquisition_state,
    }
    controller._snapshot = {
        "auto_enabled": True,
        "materials": [item],
        "requests": [{"request_id": "run", "state": request_state}],
    }
    controller._notice = ""
    calls: list[object] = []
    monkeypatch.setattr(controller, "_command", lambda *args: calls.append(args))
    monkeypatch.setattr(controller, "_cancel_hidden", lambda targets, *_: calls.extend(_sent_cancels(targets)))
    try:
        initial: str = controller.render(80, 24).plain
        assert "Local.mkv" in initial
        assert "Przygotowanie" in initial
        assert len(controller._processing_rows()) == 1
        assert " |   0% | 00:00:00.000" in initial
        assert "Del usuń" in initial
        _cancel_row(controller)
        assert calls == [("cancel", {"run_id": "run"})]
        identity: list[str] = controller._processing_row_ids()
        view: RunProgressSnapshot = _live_snapshot("run", {"local": "Local.mkv"}, ())
        progress: RichRunProgress = RichRunProgress.from_snapshot(view, lambda: None)
        controller._runs = {"run": (view.preview.preview_id, progress)}
        assert "Przygotowanie" in controller.render(80, 24).plain
        progress.emit(RunEvent("run", 1, RunEventKind.TASK_STARTED, group_id="local", task_id="tts-local"))
        progress.emit(
            RunEvent("run", 2, RunEventKind.TASK_PROGRESS, group_id="local", task_id="tts-local", progress_percent=25)
        )
        assert "25%" in controller.render(80, 24).plain
        assert controller._processing_row_ids() == identity
        _cancel_row(controller)
        assert calls == [("cancel", {"run_id": "run"}), ("cancel", {"run_id": "run"})]
        progress.emit(RunEvent("run", 3, RunEventKind.GROUP_FINISHED, group_id="local", state=TaskState.SUCCEEDED))
        assert controller._processing_rows() == []
        assert "Local.mkv" not in controller.render(80, 24).plain
        item["state"] = "succeeded"
        controller._runs.clear()
        assert controller._processing_rows() == []
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def test_download_clock_tracks_observed_activity_freezes_and_drops_removed_materials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    clock: list[float] = [100.0]
    monkeypatch.setattr("anishift.cli.interactive.progress.time.monotonic", lambda: clock[0])
    session: ResidentSession = cast("ResidentSession", SimpleNamespace(command=lambda *args: {"subscriptions": []}))
    controller: StateController = StateController(session, lambda: None)
    controller.show_processing()
    item: dict[str, object] = {
        "material_id": "download",
        "acquisition_state": "accepted",
        "stage": "download",
        "state": "metaDL",
        "name": "Episode.mkv",
        "progress": None,
    }

    def receive() -> str:
        controller._receive(session, {"event": "state_changed", "payload": {"materials": [dict(item)]}})
        return controller.render(120, 40).plain

    try:
        assert " |   0% | 00:00:00.000" in receive()
        item.update(state="downloading", progress=0.37)
        assert "00:00:00.000" in receive()
        clock[0] = 112.5
        assert "00:00:12.500" in controller.render(120, 40).plain
        item["state"] = "stoppedDL"
        paused: str = receive()
        clock[0] = 200.0
        assert controller.render(120, 40).plain == paused
        assert "00:00:12.500" in paused
        assert "37%" in paused
        assert "█" in paused
        item["state"] = "downloading"
        receive()
        clock[0] = 202.0
        assert "00:00:14.500" in controller.render(120, 40).plain
        item["acquisition_state"] = "uncertain"
        unknown: str = receive()
        clock[0] = 300.0
        assert controller.render(120, 40).plain == unknown
        assert "Brak aktywnego przetwarzania" in unknown
        assert "Episode.mkv" not in unknown
        assert "Niepewne" not in unknown
        assert "%" not in unknown
        assert controller._download_timers == {}
        controller._receive(session, {"event": "state_changed", "payload": {"materials": []}})
        assert controller._download_timers == {}
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("columns", [80, 120])
@pytest.mark.parametrize("stage", ["download", "processing"])
def test_live_new_admission_starts_zero_and_reconnect_preserves_last_display_value(
    monkeypatch: pytest.MonkeyPatch, columns: int, stage: str
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    monkeypatch.setattr("anishift.cli.interactive.progress.time.monotonic", lambda: 100.0)
    session: ResidentSession = cast("ResidentSession", SimpleNamespace(command=lambda *args: {"subscriptions": []}))
    controller: StateController = StateController(session, lambda: None)
    controller.show_processing()
    item: dict[str, object] = {
        "material_id": "new",
        "name": "Episode.mkv",
        "stage": stage,
        "group_id": "new",
        "run_id": "run",
        "state": "queuedDL" if stage == "download" else "accepted",
        "acquisition_id": "order" if stage == "download" else None,
        "acquisition_state": "accepted" if stage == "download" else None,
        "progress": 0.0 if stage == "download" else None,
    }
    payload: dict[str, object] = {
        "materials": [item],
        "requests": [{"request_id": "run", "state": "accepted"}] if stage == "processing" else [],
        "acquisitions": [{"operation_id": "order"}] if stage == "download" else [],
    }
    try:
        controller._receive(session, {"event": "state_changed", "payload": {}})
        controller._receive(session, {"event": "state_changed", "payload": payload})
        assert " |   0% | 00:00:00.000" in controller.render(columns, 24).plain
        controller._receive(session, {"event": "state_changed", "payload": payload})
        assert " |   0% | 00:00:00.000" in controller.render(columns, 24).plain
        if stage == "download":
            item.update(state="downloading", progress=0.37)
            controller._receive(session, {"event": "state_changed", "payload": payload})
            assert "37%" in controller.render(columns, 24).plain
            item["progress"] = None
            controller._receive(session, {"event": "state_changed", "payload": payload})
            assert "37%" in controller.render(columns, 24).plain
        controller._connected = False
        controller._observe_downloads()
        controller._receive(session, {"event": "state_changed", "payload": payload})
        assert ("37%" if stage == "download" else "  0%") in controller.render(columns, 24).plain
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("stage", ["processing", "downloaded"])
@pytest.mark.parametrize("automatic", [False, True])
def test_global_pause_marks_only_automatic_processing_as_held(
    monkeypatch: pytest.MonkeyPatch, stage: str, *, automatic: bool
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    monkeypatch.setattr("anishift.cli.interactive.progress.time.monotonic", lambda: 100.0)
    session: ResidentSession = cast("ResidentSession", SimpleNamespace(command=lambda *args: {"subscriptions": []}))
    controller: StateController = StateController(session, lambda: None)
    controller.show_processing()
    item: dict[str, object] = (
        {
            "material_id": "run-group",
            "name": "Episode.mkv",
            "stage": "processing",
            "group_id": "run-group",
            "run_id": "run",
            "state": "accepted",
            "automatic": automatic,
        }
        if stage == "processing"
        else {
            "material_id": "operation",
            "name": "Episode.mkv",
            "stage": "waiting",
            "reason": "preparing",
            "acquisition_id": "operation",
            "acquisition_state": "complete",
            "automatic": automatic,
        }
    )
    payload: dict[str, object] = {
        "paused": True,
        "materials": [item],
        "requests": [{"request_id": "run", "state": "accepted"}] if stage == "processing" else [],
    }
    try:
        controller._receive(session, {"event": "state_changed", "payload": payload})
        frame: str = controller.render(120, 24).plain
        assert ("Wstrzymane" in frame) is automatic
        assert ("Przygotowanie" in frame) is not automatic
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("columns", [80, 120])
def test_download_numeric_display_retains_samples_and_freezes_until_verified_resume(
    monkeypatch: pytest.MonkeyPatch, columns: int
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    clock: list[float] = [100.0]
    monkeypatch.setattr("anishift.cli.interactive.progress.time.monotonic", lambda: clock[0])
    session: ResidentSession = cast("ResidentSession", SimpleNamespace(command=lambda *args: {"subscriptions": []}))
    controller: StateController = StateController(session, lambda: None)
    controller.show_processing()
    item: dict[str, object] = {
        "material_id": "download",
        "name": "Episode.mkv",
        "stage": "download",
        "acquisition_id": "first",
        "acquisition_state": "accepted",
        "state": "metaDL",
        "progress": None,
    }

    def receive() -> str:
        controller._receive(session, {"event": "state_changed", "payload": {"materials": [dict(item)]}})
        frame: str = controller.render(columns, 24).plain
        assert "--" not in frame
        return frame

    try:
        assert " |   0% | 00:00:00.000" in receive()
        assert controller._download_timers["download"].fraction is None
        assert item["progress"] is None
        item.update(state="downloading", progress=0.17)
        assert "17%" in receive()
        clock[0] = 102.0
        item["progress"] = 0.42
        assert "42% | 00:00:02.000" in receive()
        item["progress"] = None
        receive()
        clock[0] = 120.0
        assert "42% | 00:00:02.000" in controller.render(columns, 24).plain
        item.update(state="stoppedDL", action="stop")
        assert "Wstrzymane" in receive()
        controller._connected = False
        controller._observe_downloads()
        clock[0] = 150.0
        disconnected: str = controller.render(columns, 24).plain
        assert "Brak połączenia" in disconnected
        assert "42% | 00:00:02.000" in disconnected
        item.update(state="downloading", progress=0.42)
        receive()
        clock[0] = 153.0
        assert "42% | 00:00:05.000" in controller.render(columns, 24).plain
        item.update(acquisition_id="second", state="metaDL", progress=None)
        assert " |   0% | 00:00:00.000" in receive()
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def test_reconnected_task_keeps_verified_percentage_and_elapsed_for_the_same_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    clock: list[float] = [100.0]
    monkeypatch.setattr("anishift.cli.interactive.progress.time.monotonic", lambda: clock[0])
    view: RunProgressSnapshot = _live_snapshot(
        "run",
        {"group": "Episode.mkv"},
        (
            RunEvent("run", 1, RunEventKind.TASK_STARTED, group_id="group", task_id="tts-group"),
            RunEvent("run", 2, RunEventKind.TASK_PROGRESS, group_id="group", task_id="tts-group", progress_percent=42),
        ),
    )
    session: ResidentSession = cast("ResidentSession", SimpleNamespace(command=lambda *args: encode_view(view)))
    controller: StateController = StateController(session, lambda: None)
    controller.show_processing()
    payload: dict[str, object] = {
        "materials": [_live_material("group")],
        "requests": [{"request_id": "run", "state": "running"}],
        "run_progress": [{"run_id": "run", "preview_id": view.preview.preview_id}],
    }
    try:
        controller._receive(session, {"event": "state_changed", "payload": payload})
        clock[0] = 105.0
        controller._connected = False
        controller._observe_downloads()
        clock[0] = 120.0
        assert "42% | 00:00:05.000" in controller.render(120, 24).plain
        controller._receive(session, {"event": "state_changed", "payload": payload})
        clock[0] = 122.0
        assert "42% | 00:00:07.000" in controller.render(120, 24).plain
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def test_replayed_start_displays_zero_without_claiming_a_measurement(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("anishift.cli.interactive.progress.time.monotonic", lambda: 100.0)
    view: RunProgressSnapshot = _live_snapshot("run", {"old": "Old.mkv", "new": "New.mkv"}, ())
    progress: RichRunProgress = RichRunProgress.from_snapshot(view, lambda: None)
    assert " |   0% | 00:00:00.000" in progress.render(120).plain
    view = replace(view, events=(RunEvent("run", 1, RunEventKind.TASK_STARTED, group_id="old", task_id="tts-old"),))
    progress = RichRunProgress.from_snapshot(view, lambda: None)
    assert " |   0% | " in progress.render_group("old", 120).plain
    progress.emit(RunEvent("run", 2, RunEventKind.TASK_STARTED, group_id="new", task_id="tts-new"))
    assert " |   0% | 00:00:00.000" in progress.render_group("new", 120).plain
    assert " |   0% | " in progress.render_group("old", 120).plain


@pytest.mark.parametrize(("columns", "rows"), [(80, 24), (120, 40)])
def test_processing_hides_uncertain_downloads_and_handoffs_without_changing_live_selection(
    monkeypatch: pytest.MonkeyPatch, columns: int, rows: int
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    calls: list[object] = []
    monkeypatch.setattr(controller, "_command", lambda *args: calls.append(args))
    monkeypatch.setattr(controller, "_cancel_hidden", lambda targets, *_: calls.extend(_sent_cancels(targets)))
    hidden: list[dict[str, object]] = [
        {
            "material_id": f"ghost-{stage}-{state}",
            "name": "Ghost.mkv" if state else "",
            "stage": stage,
            "reason": "preparing",
            "state": state,
            "acquisition_state": "uncertain",
            "progress": 0.99,
            "run_id": "run",
        }
        for stage in ("download", "waiting")
        for state in (None, "downloading", "uploading")
    ]
    download: dict[str, object] = {
        "material_id": "download",
        "name": "Download.mkv",
        "stage": "download",
        "state": "downloading",
        "acquisition_state": "accepted",
        "progress": 0.37,
        "run_id": "run",
    }
    view: RunProgressSnapshot = _live_snapshot(
        "run",
        {"local": "Local.mkv"},
        (RunEvent("run", 1, RunEventKind.TASK_STARTED, group_id="local", task_id="tts-local"),),
    )
    controller._runs = {"run": (view.preview.preview_id, RichRunProgress.from_snapshot(view, lambda: None))}
    controller._snapshot = {
        "auto_enabled": True,
        "materials": [*hidden, download, {**_live_material("local"), "acquisition_state": "uncertain"}],
        "requests": [{"request_id": "run", "state": "running"}],
        "material_counts": {"downloading": 20, "processing": 1},
    }
    controller._connected = True
    controller._notice = ""
    try:
        frame: str = controller.render(columns, rows).plain
        assert "Download.mkv" in frame
        assert "Local.mkv" in frame
        assert "37%" in frame
        assert "Automat: praca · pobiera 20 · przetwarza 1 · O wyłącz" in frame
        assert not any(text in frame for text in ("Ghost", "Materiał", "Niepewne", "99%"))
        assert controller._processing_row_ids() == ["download", "local"]
        assert "Del usuń" not in frame
        _cancel_row(controller)
        assert calls == []
        controller.handle_key("end")
        assert controller._selected == 1
        assert "Del usuń" in controller.render(columns, rows).plain
        _cancel_row(controller)
        assert calls == [("cancel", {"run_id": "run"})]
        controller.handle_key("home")
        assert controller._selected == 0
        assert len(cast("list[object]", controller._snapshot["materials"])) == len(hidden) + 2
        assert all(item["acquisition_state"] == "uncertain" for item in hidden)
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize(
    ("snapshot", "action", "status"),
    [
        ({"auto_enabled": True}, "O automat", "Automat: bezczynny · O wyłącz"),
        ({"auto_enabled": False}, "O automat", "Automat wyłączony · O włącz"),
        ({"auto_enabled": False, "pausing": True}, "O automat", "Automat: zatrzymywanie · O włącz"),
        ({"auto_enabled": False, "pause_incomplete": True}, "O automat", "Automat: pauza niepełna · O włącz"),
    ],
)
def test_processing_footer_names_the_explicit_owner_action_and_current_pause_state(
    monkeypatch: pytest.MonkeyPatch, snapshot: dict[str, object], action: str, status: str
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    controller._snapshot = snapshot
    controller._connected = True
    controller._notice = ""
    calls: list[tuple[str, Mapping[str, object]]] = []
    monkeypatch.setattr(controller, "_command", lambda kind, payload: calls.append((kind, payload)))
    monkeypatch.setattr(controller, "_cancel_hidden", lambda targets, *_: calls.extend(_sent_cancels(targets)))
    try:
        frame: str = controller.render(80, 24).plain
        assert frame.splitlines()[-1].strip() == status
        assert "AniShift wstrzymany" not in frame
        controller.handle_key("text:?")
        assert action in " ".join(controller.render(80, 24).plain.split())
        controller.handle_key("escape")
        controller.handle_key("text:o")
        assert calls == [("set_auto", {"enabled": not snapshot["auto_enabled"]})]
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize(("columns", "rows"), [(80, 24), (120, 40)])
@pytest.mark.parametrize("finished", [TaskState.SUCCEEDED, TaskState.FAILED])
def test_processing_only_shows_live_material_bars_from_a_mixed_legacy_snapshot(  # noqa: PLR0915
    monkeypatch: pytest.MonkeyPatch, columns: int, rows: int, finished: TaskState
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    calls: list[tuple[str, Mapping[str, object]]] = []
    session: ResidentSession = cast("ResidentSession", SimpleNamespace())
    controller: StateController = StateController(session, lambda: None)
    controller.show_processing()
    monkeypatch.setattr(controller, "_command", lambda kind, payload: calls.append((kind, payload)))
    monkeypatch.setattr(controller, "_cancel_hidden", lambda targets, *_: calls.extend(_sent_cancels(targets)))
    labels: dict[str, str] = {"a": "Episode 01.mkv", "b": "Episode 02.mkv", "queued": "Queued.mkv"}
    view: RunProgressSnapshot = _live_snapshot(
        "run",
        labels,
        (
            RunEvent("run", 1, RunEventKind.RUN_STARTED),
            RunEvent("run", 2, RunEventKind.TASK_STARTED, group_id="a", task_id="tts-a"),
            RunEvent("run", 3, RunEventKind.TASK_PROGRESS, group_id="a", task_id="tts-a", progress_percent=25),
            RunEvent("run", 4, RunEventKind.TASK_STARTED, group_id="b", task_id="tts-b"),
        ),
    )
    controller._runs = {"run": (view.preview.preview_id, RichRunProgress.from_snapshot(view, lambda: None))}
    hidden: list[dict[str, object]] = [
        {"material_id": "acquisition", "stage": "download", "name": "a" * 40, "info_hash": "a" * 40},
        {"material_id": "waiting", "stage": "waiting", "name": "Missing image"},
        *(
            _live_material(state, state, state)
            for state in ("accepted", "paused", "failed", "partial", "cancelled", "succeeded")
        ),
    ]
    controller._snapshot = {
        "auto_enabled": True,
        "materials": [*hidden, *({**_live_material(group_id), "name": name} for group_id, name in labels.items())],
        "requests": [{"request_id": "run", "state": "running"}],
        "material_counts": {"downloading": 8, "processing": 9, "waiting": 7},
        "relocations": [{"group_id": "relocated", "name": "Relocation failure", "problem": "failed"}],
        "deletions": [{"operation_id": "delete", "name": "Deleted", "total": 2, "recycled": 1}],
    }
    controller._connected = True
    controller._notice = ""
    try:
        frame: str = controller.render(columns, rows).plain
        assert "Episode 01.mkv" in frame
        assert "Episode 02.mkv" in frame
        assert "Nagrywanie" in frame
        assert "25%" in frame
        assert "░" in frame
        assert "█" in frame
        assert "--" not in frame
        assert "0%" in frame
        assert len(controller._processing_rows()) == 3
        assert frame.splitlines()[-1].strip() == "Automat: praca · pobiera 8 · przetwarza 9 · w kolejce 7 · O wyłącz"
        assert "Queued.mkv" in frame
        assert "Przygotowanie" in frame
        assert not any(text in frame for text in ("a" * 40, "Missing", "Relocation", "Kosz", "Czeka", "↓ 8"))
        assert len(frame.splitlines()) <= rows
        assert all(len(line) <= columns for line in frame.splitlines())
        controller.handle_key("end")
        for key in ("text:p", "text:w", "text:x", "enter"):
            controller.handle_key(key)
        assert calls == []
        controller._receive(
            session,
            {
                "event": "run_event",
                "payload": encode_view(
                    RunEvent("run", 5, RunEventKind.TASK_PROGRESS, group_id="a", task_id="tts-a", progress_percent=60)
                ),
            },
        )
        assert "60%" in controller.render(columns, rows).plain
        controller._receive(
            session,
            {
                "event": "run_event",
                "payload": encode_view(RunEvent("run", 6, RunEventKind.GROUP_FINISHED, group_id="a", state=finished)),
            },
        )
        frame = controller.render(columns, rows).plain
        assert "Episode 01.mkv" not in frame
        assert "Episode 02.mkv" in frame
        assert len(controller._processing_rows()) == 2
        assert controller._selected == 1
        _cancel_row(controller)
        assert calls == [("cancel", {"run_id": "run"})]
        controller._receive(
            session,
            {
                "event": "run_event",
                "payload": encode_view(RunEvent("run", 7, RunEventKind.RUN_FINISHED, state=TaskState.CANCELLED)),
            },
        )
        frame = controller.render(columns, rows).plain
        assert "Brak aktywnego przetwarzania" in frame
        assert "Del usuń" not in frame
        assert "%" not in frame
        _cancel_row(controller)
        assert len(calls) == 1
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("state", ["accepted", "paused", "failed", "partial", "cancelled", "succeeded", "running"])
def test_processing_requires_live_request_and_distinguishes_preparing_from_started_groups(
    monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    view: RunProgressSnapshot = _live_snapshot("run", {"group": "Episode.mkv"}, ())
    if state not in {"accepted", "running"}:
        view = replace(
            view, events=(RunEvent("run", 1, RunEventKind.TASK_STARTED, group_id="group", task_id="tts-group"),)
        )
    controller._runs = {"run": (view.preview.preview_id, RichRunProgress.from_snapshot(view, lambda: None))}
    controller._snapshot = {
        "materials": [_live_material("group")],
        "requests": [{"request_id": "run", "state": state}],
    }
    try:
        frame: str = controller.render(80, 24).plain
        if state in {"accepted", "running"}:
            assert "Przygotowanie" in frame
            assert len(controller._processing_rows()) == 1
            assert "Del usuń" in frame
        else:
            assert "Brak aktywnego przetwarzania" in frame
            assert "Del usuń" not in frame
        assert "Episode.mkv" not in frame
        assert ("%" in frame) is (state in {"accepted", "running"})
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.integration
def test_reopened_state_restores_progress_and_keeps_settings_available_without_render_io(tmp_path: Path) -> None:
    plan: PlanPreview = PlanPreview(
        "preview",
        "instance",
        (
            PreviewGroup(
                "episode", GroupIntent("episode", RunMode.AUTO, ProductIntent(frozenset({ProductKind.FULL_PL}))), (), ()
            ),
        ),
        (PreviewTask("translation", "episode", TaskKind.TRANSLATE_SUBTITLES),),
        (),
    )
    events: tuple[RunEvent, ...] = (
        RunEvent("run", 1, RunEventKind.RUN_STARTED),
        RunEvent(
            "run", 2, RunEventKind.TASK_STARTED, group_id="episode", task_id="translation", state=TaskState.RUNNING
        ),
        RunEvent("run", 3, RunEventKind.TASK_PROGRESS, group_id="episode", task_id="translation", progress_percent=37),
    )
    view: RunProgressSnapshot = RunProgressSnapshot("run", plan, {"episode": "Episode.mkv"}, events)
    calls: list[str] = []
    refreshed: threading.Event = threading.Event()

    def handle(request: ControlRequest) -> ControlResponse:
        calls.append(request.kind)
        if request.kind == "status":
            return ControlResponse.succeeded(
                {
                    "auto_enabled": True,
                    "run_progress": [{"run_id": "run", "preview_id": "preview"}],
                    "requests": [{"request_id": "run", "state": "running"}],
                    "materials": [_live_material("episode")],
                }
            )
        if request.kind == "run_progress":
            return ControlResponse.succeeded(encode_view(view))
        if request.kind == "subscriptions_list":
            return ControlResponse.succeeded({"subscriptions": []})
        if request.kind == "library_refresh":
            return ControlResponse.succeeded({"sets": []})
        return ControlResponse.succeeded({})

    key: bytes = os.urandom(32)
    endpoint: str = control_endpoint(tmp_path)
    server: ControlServer = ControlServer(endpoint, key, handle)
    session: ResidentSession = ResidentSession(tmp_path, lambda: ControlClient(endpoint, key))
    controller: StateController = StateController(session, refreshed.set)
    controller.show_processing()
    try:
        deadline: float = time.monotonic() + HANG_GUARD_S
        while "37%" not in controller.render(120, 35).plain and time.monotonic() < deadline:
            refreshed.wait(0.05)
            refreshed.clear()
        frame: str = controller.render(120, 35).plain
        assert "Episode.mkv" in frame
        assert "37%" in frame
        styled = controller.render(120, 35)
        assert frame.splitlines()[0].strip() == "PANEL"
        assert any(span.style == "brand_accent" for span in styled.spans)
        assert len({str(span.style) for span in styled.spans if str(span.style).startswith("#")}) > 1
        assert not any(span.style in {"reverse", "yellow", "dim"} for span in styled.spans)
        assert "Stan · Auto" not in frame
        count: int = len(calls)
        for _ in range(20):
            controller.render(120, 35)
        assert len(calls) == count
        for _ in range(20):
            controller.handle_key("tab")
        assert set(calls[count:]) <= {"library_refresh", "list_status", "list_show"}
        assert controller.handle_key("text:u") is StateResult.SETTINGS
        assert controller.handle_key("escape") is StateResult.HOME
    finally:
        controller.close()
        session.close()
        server.close()
        controller._thread.join(HANG_GUARD_S)
    assert not controller._thread.is_alive()


@pytest.mark.parametrize("label", [None, "", "group", "translate/Book.srt"])
def test_new_progress_preview_discards_old_percentage_and_uses_only_source_labels(
    monkeypatch: pytest.MonkeyPatch, label: str | None
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    view: RunProgressSnapshot = _live_snapshot(
        "run",
        {"group": "Old.mkv"},
        (
            RunEvent("run", 1, RunEventKind.TASK_STARTED, group_id="group", task_id="tts-group"),
            RunEvent("run", 2, RunEventKind.TASK_PROGRESS, group_id="group", task_id="tts-group", progress_percent=60),
        ),
    )
    calls: list[str] = []

    def command(kind: str, payload: Mapping[str, object] | None = None) -> Mapping[str, object]:
        del payload
        calls.append(kind)
        return encode_view(view) if kind == "run_progress" else {"subscriptions": []}

    session: ResidentSession = cast("ResidentSession", SimpleNamespace(command=command))
    snapshot: dict[str, object] = {
        "materials": [_live_material("group", state="accepted")],
        "requests": [{"request_id": "run", "state": "accepted"}],
        "run_progress": [{"run_id": "run", "preview_id": view.preview.preview_id}],
    }
    try:
        controller._receive(session, {"event": "state_changed", "payload": snapshot})
        assert "60%" in controller.render(120, 40).plain
        view = replace(
            view,
            preview=replace(view.preview, preview_id="new"),
            labels={} if label is None else {"group": label},
            events=(),
        )
        snapshot = {**snapshot, "run_progress": [{"run_id": "run", "preview_id": "new"}]}
        controller._receive(session, {"event": "state_changed", "payload": snapshot})
        preparing: str = controller.render(120, 40).plain
        assert "Przygotowanie" in preparing
        assert len(controller._processing_rows()) == 1
        assert "Old.mkv" not in preparing
        assert " |   0% | " in preparing
        controller._receive(
            session,
            {
                "event": "run_event",
                "payload": encode_view(
                    RunEvent("run", 3, RunEventKind.TASK_STARTED, group_id="group", task_id="tts-group")
                ),
            },
        )
        frame: str = controller.render(120, 40).plain
        assert (label if label == "translate/Book.srt" else "Materiał") in frame
        assert "group" not in frame
        assert "Old.mkv" not in frame
        assert " |   0% | " in frame
        assert "░" in frame
        before: list[str] = calls.copy()
        controller.render(80, 24)
        assert calls == before
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("connected_client", [False, True])
def test_processing_excludes_saved_downloads_regardless_of_client_measurement(
    tmp_path: Path, connected_client: bool
) -> None:
    calls: list[ControlRequest] = []
    snapshot: dict[str, object] = {
        "auto_enabled": False,
        "materials": [
            {
                "material_id": "episode",
                "stage": "download",
                "info_hash": "episode",
                "name": "Episode.mkv",
                "progress": 0.37,
                "state": "downloading",
            }
        ],
        "transfers_problem": None
        if connected_client
        else ("The private torrent window was closed; downloads remain stopped until explicitly resumed"),
        "library": [
            {
                "name": "Episode",
                "directory": "ready",
                "products": [{"kind": "full_pl", "state": "ready"}, {"kind": "narration_audio", "state": "ready"}],
            }
        ],
    }

    def handle(request: ControlRequest) -> ControlResponse:
        calls.append(request)
        if request.kind == "status":
            return ControlResponse.succeeded(snapshot)
        if request.kind == "subscriptions_list":
            return ControlResponse.succeeded(
                {
                    "subscriptions": [
                        encode_view(_row("series", "Example", aired=22)),
                        encode_view(_row("other", "Other", paused=True)),
                    ]
                }
            )
        return ControlResponse.succeeded({})

    key: bytes = os.urandom(32)
    endpoint: str = control_endpoint(tmp_path)
    server: ControlServer = ControlServer(endpoint, key, handle)
    session: ResidentSession = ResidentSession(tmp_path, lambda: ControlClient(endpoint, key))
    refreshed: threading.Event = threading.Event()
    controller: StateController = StateController(session, refreshed.set)
    controller.show_processing()
    try:
        deadline: float = time.monotonic() + HANG_GUARD_S
        while not controller._connected and time.monotonic() < deadline:
            refreshed.wait(0.05)
            refreshed.clear()
        assert controller._connected
        frame: str = controller.render(80, 24).plain
        assert "Brak aktywnego przetwarzania" in frame
        assert "Episode.mkv" not in frame
        assert "%" not in frame
        assert len(frame.splitlines()) <= 24
        assert all(len(line) <= 80 for line in frame.splitlines())
        controller.handle_key("left")
        _assert_subscription_rows(controller.render(80, 24).plain)
        _assert_wrapping_navigation(controller)
        _assert_list_fills_available_rows(controller)
        _assert_a_long_title_keeps_the_state_beneath_the_table(controller)
        controller.handle_key("tab")
        controller.handle_key("tab")
        frame = controller.render(80, 24).plain
        assert "Biblioteka" in frame
        assert "\u276f Nie rozpoznano" in frame
        assert "○" not in frame
        assert frame.splitlines()[0].strip() == "PANEL"
        assert not any(item.kind in {"transfer", "download", "set_auto"} for item in calls)
    finally:
        controller.close()
        session.close()
        server.close()
        controller._thread.join(HANG_GUARD_S)


def _row(subscription_id: str, title: str, *, aired: int = 1, paused: bool = False) -> SubscriptionRow:
    return SubscriptionRow(
        subscription_id=subscription_id,
        anilist_id=None,
        title=title,
        aired=aired,
        due_at=None,
        paused=paused,
        pause_reason="user" if paused else None,
        problem=None,
        review_pending=not paused,
    )


def _assert_subscription_rows(frame: str) -> None:
    rows: list[str] = frame.splitlines()
    example: str = next(line for line in rows if "\u276f Example" in line)
    assert example.split()[2:] == ["22/?", "0", "Weryfikacja"]
    assert next(line for line in rows if " Other " in line).split()[-1] == "Wstrzymane"
    assert "Sprawdzam przeniesioną subskrypcję" in " ".join(frame.split())
    assert "pobrano" not in frame
    assert "Aktywne" not in frame
    assert "W wstrzymaj" in frame
    assert "? klawisze" in frame


def _assert_wrapping_navigation(controller: StateController) -> None:
    controller.handle_key("up")
    assert controller._selected == 1
    assert "\u276f Other" in controller.render(80, 24).plain
    controller.handle_key("down")
    assert controller._selected == 0


def _assert_list_fills_available_rows(controller: StateController) -> None:
    controller._subscriptions.extend(encode_view(_row(f"s{index}", f"Series {index}")) for index in range(20))
    frame: str = controller.render(80, 24).plain
    assert len(frame.splitlines()) <= 24
    assert "Series 0" in frame
    controller.handle_key("end")
    assert controller._selected == 21
    assert "\u276f Series 19" in controller.render(80, 24).plain
    controller.handle_key("home")
    assert controller._selected == 0


def _assert_a_long_title_keeps_the_state_beneath_the_table(controller: StateController) -> None:
    controller._subscriptions[0] = {
        **controller._subscriptions[0],
        "title": "A very long anime title " * 10 + "Finale",
    }
    lines: list[str] = controller.render(80, 24).plain.splitlines()
    row: int = next(index for index, line in enumerate(lines) if "\u276f A very" in line)
    assert "Finale" not in lines[row]
    assert any(line.strip().startswith("Sprawdzam przeniesioną subskrypcję · ") for line in lines)
    assert not any(line.strip().startswith("A very") for line in lines)
    assert len(lines) <= 24
    assert all(len(line) <= 80 for line in lines)


@pytest.mark.parametrize("show_folder", [False, True])
@pytest.mark.parametrize("name", ["Episode.mkv", "Episode.pl.mkv"])
def test_library_opens_only_the_owner_selected_result_or_selects_it_in_its_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, show_folder: bool, name: str
) -> None:
    video: Path = tmp_path / name
    product: Path = tmp_path / "Episode.eac3"

    def library_result(set_id: str, **kwargs: bool) -> Path:
        assert set_id == "episode"
        assert kwargs == ({"playback": False} if show_folder else {})
        return product if show_folder else video

    session = cast("ResidentSession", SimpleNamespace(library_result=library_result))
    opened: list[tuple[Path, bool]] = []

    def open_path(path: Path, *, show_folder: bool = False) -> None:
        opened.append((path, show_folder))

    monkeypatch.setattr(state_module, "_open_path", open_path)
    state_module._open_episode(session, "episode", show_folder=show_folder)
    assert opened == [(product if show_folder else video, show_folder)]


@pytest.mark.parametrize("change", ["refresh", "dismiss", "missing"])
def test_library_details_refresh_preserves_selection_without_reopening_or_disconnect(
    monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    session: ResidentSession = cast("ResidentSession", SimpleNamespace())
    controller: StateController = StateController(session, lambda: None)
    details: LibrarySet = LibrarySet(
        "set-10",
        "group-10",
        "Episode 10",
        None,
        "ready/10.pl.txt",
        (LibraryFile("ready/10.pl.txt", "product", "TXT", LibraryFileIdentity("ready/10.pl.txt", 123, 1, 1, 1)),),
        True,
    )
    refreshed: LibrarySet = replace(details, files=(replace(details.files[0], identity=None),), available=False)

    def read_details(set_id: str) -> LibrarySet:
        assert set_id == "set-10"
        if change == "dismiss":
            controller.handle_key("escape")
        if change == "missing":
            raise ControlError("Set is missing", reason="library_set_missing", answered=True)
        return refreshed

    def command(kind: str) -> Mapping[str, object]:
        assert kind == "subscriptions_list"
        return {"subscriptions": []}

    client: ResidentSession = cast("ResidentSession", SimpleNamespace(command=command, library_details=read_details))
    controller._tab = state_module._Tab.FILES
    controller._snapshot = {
        "library": [{"set_id": "set-2", "name": "Episode 2"}, {"set_id": "set-10", "name": "Episode 10"}]
    }
    controller._library_title = state_library.UNRECOGNIZED_KEY
    controller._detail_selection = 1
    controller._details = details
    payload: dict[str, object] = {"library": [{"set_id": "set-10", "name": "Episode 10"}]}
    try:
        controller._receive(client, {"event": "state_changed", "payload": payload})
        assert controller._connected
        assert controller._snapshot == payload
        frame: str = controller.render(120, 35).plain
        if change == "refresh":
            assert "brak" in frame
            assert "TXT" in frame
            assert "główny" in frame
            assert controller.handle_key("escape") is StateResult.CONTINUE
        else:
            assert controller._details is None
            assert "Esc wróć do biblioteki" not in frame
        assert controller._selected == 0
        assert any("\u276f" in line and "Episode 10" in line for line in controller.render(120, 35).plain.splitlines())
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("tab", [state_module._Tab.PROGRESS, state_module._Tab.FILES])
def test_deletion_operations_are_not_selectable_materials(monkeypatch: pytest.MonkeyPatch, tab: int) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    calls: list[tuple[str, Mapping[str, object]]] = []
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    monkeypatch.setattr(controller, "_command", lambda kind, payload: calls.append((kind, payload)))
    monkeypatch.setattr(controller, "_cancel_hidden", lambda targets, *_: calls.extend(_sent_cancels(targets)))
    operations: list[dict[str, object]] = [
        {
            "operation_id": f"delete-{name}",
            "set_id": f"set-{name}",
            "name": name,
            "active": False,
            "recycled": 1 if name == "B" else 2,
            "total": 2,
            "remaining": 1 if name == "B" else 0,
            "uncertain": False,
            "retryable": name == "B",
            "can_confirm": False,
        }
        for name in ("A", "B", "C")
    ]
    controller._tab = tab
    controller._connected = True
    controller._notice = ""
    controller._snapshot = {"deletions": operations, "library": [], "library_problems": []}
    try:
        frame: str = controller.render(120, 40).plain
        if tab == state_module._Tab.PROGRESS:
            assert "Brak aktywnego przetwarzania" in frame
            assert "Kosz:" not in frame
            controller.handle_key("text:p")
            assert calls == []
            controller._tab = state_module._Tab.FILES
            frame = controller.render(120, 40).plain
        assert "Kosz:" not in frame
        assert "nierozliczone" not in frame
        assert "P ponów" not in frame
        assert state_library.library_rows(controller._snapshot) == []
        for key in ("text:p", "delete", "enter", "text:d"):
            controller.handle_key(key)
        assert calls == []
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("context", ["empty", "library", "deletion", "uncertain", "healthy"])
def test_library_never_mentions_or_retries_a_relocation_whatever_its_history(
    monkeypatch: pytest.MonkeyPatch, context: str
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    calls: list[tuple[str, Mapping[str, object] | None]] = []

    class Session:
        def new_session(self) -> ResidentSession:
            return cast("ResidentSession", self)

        def command(self, kind: str, payload: Mapping[str, object] | None = None) -> Mapping[str, object]:
            calls.append((kind, payload))
            return {"pending": 1}

        def close(self) -> None:
            pass

    controller: StateController = StateController(cast("ResidentSession", Session()), lambda: None)
    controller._tab = state_module._Tab.FILES
    controller._connected = True
    controller._notice = ""
    controller._snapshot = {
        "relocations": [
            {
                "group_id": "group-episode",
                "name": "Episode.mkv",
                "problem": None if context == "healthy" else "Relocation could not finish",
            }
        ],
        "library": [
            {
                "group_id": "group-ready",
                "set_id": "set-ready",
                "name": "Ready",
                "main_result": "ready/Ready.pl.mkv",
                "target": "video",
            }
        ]
        if context == "library"
        else [],
        "library_problems": [],
        "deletions": [
            {
                "operation_id": "delete-B",
                "set_id": "set-B",
                "name": "B",
                "active": False,
                "recycled": 1,
                "total": 2,
                "remaining": 1,
                "uncertain": context == "uncertain",
                "retryable": context == "deletion",
                "can_confirm": False,
            }
        ]
        if context in {"deletion", "uncertain"}
        else [],
    }
    try:
        for key in ("home", "down", "end", "up"):
            controller.handle_key(key)
        frames: str = "".join(controller.render(*size).plain for size in ((120, 40), (80, 24), (40, 12)))
        assert "P" not in {key for key, _label in controller._actions().listed}
        controller.handle_key("text:P")
        _await_state_action(controller)
        assert calls == []
        assert "przenoszenie" not in frames
        assert "Episode" not in frames
        assert "P ponów pozostałe pliki" not in frames
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def test_merged_library_is_naturally_ordered_and_preserves_missing_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller._tab = state_module._Tab.FILES
    controller._snapshot = {
        "library": [{"set_id": "2", "name": "Episode 2"}, {"set_id": "10", "name": "Episode 10"}],
        "library_problems": [{"set_id": "3", "name": "Episode 3", "available": False}],
    }
    controller._library_title = state_library.UNRECOGNIZED_KEY
    try:
        assert [row["set_id"] for row in state_library.library_rows(controller._snapshot)] == ["2", "3", "10"]
        controller._selected = 1
        payload: dict[str, object] = {
            "library": [{"set_id": "10", "name": "Episode 10"}],
            "library_problems": [{"set_id": "3", "name": "Episode 3", "available": False}],
        }
        controller._preserve_library_selection(payload)
        controller._snapshot = payload
        assert controller._selected == 0
        assert "Episode 3" in controller.render(80, 24).plain
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize(
    "problem",
    ["library_result_changed", "library_result_missing", "library_source_missing"],
)
def test_library_details_keep_provenance_without_missing_result_header(
    monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller._tab = state_module._Tab.FILES
    controller._details = LibrarySet("set", "group", "Episode", None, "ready/01.txt", (), False, problem)
    try:
        frame: str = controller.render(120, 40).plain
        assert state_texts.LIBRARY_PROBLEMS[problem] not in frame
        assert state_texts.LIBRARY_PROBLEMS["library_result_missing"] not in frame
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def test_library_deletion_snapshot_removes_ghost_and_restore_returns_material(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    client: ResidentSession = cast("ResidentSession", SimpleNamespace(command=lambda kind: {"subscriptions": []}))
    controller: StateController = StateController(client, lambda: None)
    controller._tab = state_module._Tab.FILES
    controller._connected = True
    controller._notice = ""
    material: dict[str, object] = {"set_id": "set-B", "name": "[Grp] Episode B - 01"}
    deletion: dict[str, object] = {
        "operation_id": "delete-B",
        "set_id": "set-B",
        "name": "[Grp] Episode B - 01",
        "total": 3,
        "recycled": 3,
    }
    controller._snapshot = {"library": [material]}
    try:
        controller._receive(
            client,
            {
                "event": "state_changed",
                "payload": {
                    "library_problems": [{**material, "available": False, "problem": "library_result_missing"}],
                    "deletions": [deletion],
                },
            },
        )
        assert state_library.library_rows(controller._snapshot) == []
        frame: str = controller.render(80, 24).plain
        assert all(text not in frame for text in ("Episode B", "Kosz", "Brakuje potwierdzonego", "Wstrzymane"))
        controller._receive(
            client,
            {
                "event": "state_changed",
                "payload": {
                    "library_problems": [material],
                    "deletions": [{**deletion, "recycled": 1}],
                },
            },
        )
        assert state_library.library_rows(controller._snapshot) == [material]
        frame = controller.render(80, 24).plain
        assert "Episode B" in frame
        assert "Kosz" not in frame
        controller._receive(
            client,
            {
                "event": "state_changed",
                "payload": {
                    "library": [material],
                    "deletions": [deletion],
                },
            },
        )
        assert state_library.library_rows(controller._snapshot) == [material]
        controller._receive(
            client,
            {
                "event": "state_changed",
                "payload": {
                    "library_problems": [material],
                    "deletions": [{**deletion, "restored": True}],
                },
            },
        )
        assert state_library.library_rows(controller._snapshot) == [material]
        assert "Episode B" in controller.render(80, 24).plain
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def _await_state_action(controller: StateController) -> None:
    deadline: float = time.monotonic() + HANG_GUARD_S
    while controller._busy and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not controller._busy


def test_every_refusal_cause_reaches_the_panel_as_its_own_translated_sentence() -> None:
    assert set(state_texts._REFUSAL_TEXTS) == {reason.value for reason in RefusalReason}
    texts: list[str] = []
    for reason in RefusalReason:
        english: str = automation_module._REFUSALS[reason][1]
        stated: str = refusal_text(
            ControlError(english, code=ControlErrorCode.CONFLICT, reason=reason.value, answered=True)
        )
        assert stated == state_texts._REFUSAL_TEXTS[reason.value]
        assert stated != english
        assert stated
        assert not stated.endswith(".")
        texts.append(stated)

    assert len(set(texts)) == len(RefusalReason)


def test_an_unmapped_or_absent_reason_still_states_something_honest() -> None:
    unmapped: str = refusal_text(
        ControlError(
            "The resident invented a new cause", code=ControlErrorCode.CONFLICT, reason="from_the_future", answered=True
        )
    )
    silent: str = refusal_text(ControlError("", code=ControlErrorCode.REFUSED, reason="from_the_future", answered=True))
    foreign: str = refusal_text(OSError("the pipe is gone"))

    assert unmapped == "Polecenie koliduje z bieżącą pracą"
    assert silent == "Proces w tle odrzucił polecenie"
    assert foreign == "the pipe is gone"


def test_the_panel_never_picks_refusal_text_by_matching_the_message() -> None:
    stated: str = refusal_text(
        ControlError(
            "Another client holds one of the requested groups",
            code=ControlErrorCode.CONFLICT,
            answered=True,
        )
    )

    assert stated == "Polecenie koliduje z bieżącą pracą"
    assert stated != state_texts._REFUSAL_TEXTS[RefusalReason.GROUP_RESERVED.value]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (ControlErrorCode.STALE_INSTANCE, "Proces w tle został uruchomiony ponownie · otwórz panel ponownie"),
        (ControlErrorCode.UNKNOWN_COMMAND, "Proces w tle nie obsługuje tego polecenia"),
        (ControlErrorCode.INVALID_PAYLOAD, "Proces w tle odrzucił niepoprawne dane polecenia"),
        (ControlErrorCode.STALE_PREVIEW, "Podgląd jest nieaktualny · przygotuj go ponownie"),
        (ControlErrorCode.CONFLICT, "Polecenie koliduje z bieżącą pracą"),
        (ControlErrorCode.ALREADY_PROCESSING, "Ten odcinek jest już przetwarzany"),
        (ControlErrorCode.REFUSED, "Proces w tle odrzucił polecenie"),
        (ControlErrorCode.INTERNAL, "Wewnętrzny błąd procesu w tle · sprawdź log"),
    ],
)
def test_every_public_control_code_has_a_polish_fallback_without_transport_prose(
    code: ControlErrorCode, expected: str
) -> None:
    sentence: str = refusal_text(ControlError("private transport prose", code=code, answered=True))

    assert sentence == expected
    assert "private transport prose" not in sentence
    assert "The resident" not in sentence


@pytest.mark.parametrize("code", [ControlErrorCode.REFUSED, ControlErrorCode.INTERNAL])
def test_an_unanswered_command_does_not_claim_refusal_or_logged_failure(code: ControlErrorCode) -> None:
    problem: ControlError = ControlError("private transport prose", code=code)

    assert not problem.answered
    assert refusal_text(problem) == (
        "Brak potwierdzonej odpowiedzi procesu w tle · sprawdź, czy proces działa, "
        "oraz Historię i log przed ponowieniem"
    )


@pytest.mark.parametrize(
    ("reason", "text"),
    [
        ("subscription_missing", "Tej subskrypcji już nie ma"),
        ("nothing_to_restore", "Brak usuniętej subskrypcji do przywrócenia"),
        ("subscription_exists", "Ten sezon jest już subskrybowany"),
    ],
)
def test_subscription_refusals_translate_machine_reasons(reason: str, text: str) -> None:
    assert refusal_text(ControlError("unrelated message", reason=reason, details={"episodes": ["9"]})) == text


def _await(condition: Callable[[], bool], refreshed: threading.Event) -> None:
    deadline: float = time.monotonic() + HANG_GUARD_S
    while not condition() and time.monotonic() < deadline:
        refreshed.wait(0.05)
        refreshed.clear()
    assert condition()


@pytest.mark.integration
def test_a_panel_notice_disappears_once_the_resident_state_moves_on(tmp_path: Path) -> None:
    def handle(request: ControlRequest) -> ControlResponse:
        if request.kind == "status":
            return ControlResponse.succeeded({"auto_enabled": True, "acquisitions": [], "library": []})
        if request.kind == "subscriptions_list":
            return ControlResponse.succeeded({"subscriptions": []})
        return ControlResponse.succeeded({})

    key: bytes = os.urandom(32)
    endpoint: str = control_endpoint(tmp_path)
    server: ControlServer = ControlServer(endpoint, key, handle)
    session: ResidentSession = ResidentSession(tmp_path, lambda: ControlClient(endpoint, key))
    refreshed: threading.Event = threading.Event()
    controller: StateController = StateController(session, refreshed.set)
    try:
        _await(lambda: controller._connected, refreshed)
        _await(lambda: "Automat: brak połączenia" not in controller.render(80, 24).plain, refreshed)
        controller.set_notice("Grupa jest już przetwarzana")
        assert "Grupa jest już przetwarzana" in controller.render(80, 24).plain
        server.broadcast(
            {"event": "state_changed", "payload": {"auto_enabled": False, "acquisitions": [], "library": []}},
            terminal=False,
        )
        _await(lambda: "Grupa jest już przetwarzana" not in controller.render(80, 24).plain, refreshed)
    finally:
        controller.close()
        session.close()
        server.close()
        controller._thread.join(HANG_GUARD_S)


def test_notification_refusal_is_visible_across_unrelated_panel_refreshes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    session: ResidentSession = cast(
        "ResidentSession",
        SimpleNamespace(
            command=lambda kind: {"subscriptions": []},
            new_session=lambda: session,
            library=lambda: (),
            close=lambda: None,
        ),
    )
    controller: StateController = StateController(session, lambda: None)
    notice: str = "Wynik powiadomienia jest niedostępny lub zmieniony w Bibliotece"
    try:
        controller.show_library({"notification_problem": notice})
        controller._receive(session, {"event": "state_changed", "payload": {"notification_problem": notice}})
        controller._receive(
            session, {"event": "state_changed", "payload": {"notification_problem": notice, "auto_enabled": False}}
        )
        assert notice in controller.render(120, 40).plain
    finally:
        controller.close()


def test_wheel_does_not_scroll_a_list_that_fits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    session: ResidentSession = cast(
        "ResidentSession", SimpleNamespace(command=lambda kind: {"subscriptions": []}, library=lambda: ())
    )
    controller: StateController = StateController(session, lambda: None)
    controller._tab = state_module._Tab.FILES
    controller._snapshot = {"library": [{"set_id": f"set-{index}", "name": f"Episode {index}"} for index in range(3)]}
    controller._connected = True
    controller.set_notice("")
    try:
        before: str = controller.render(80, 24).plain
        for _ in range(3):
            controller.scroll(1)
            assert controller.render(80, 24).plain == before
        controller.scroll(-1)
        assert controller._offsets[state_module._Tab.FILES] == 0
    finally:
        controller.close()


def test_library_return_keeps_identity_and_detached_scroll_after_an_inactive_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    session: ResidentSession = cast(
        "ResidentSession", SimpleNamespace(command=lambda kind: {"subscriptions": []}, library=lambda: ())
    )
    controller: StateController = StateController(session, lambda: None)
    controller._tab = state_module._Tab.FILES
    library: list[dict[str, object]] = [
        {"set_id": f"set-{index}", "name": f"[Grp] Episode {index:02} - 01"} for index in range(40)
    ]
    controller._snapshot = {"library": library}
    controller._connected = True
    controller.set_notice("")
    try:
        controller.handle_key("end")
        controller.render(80, 24)
        controller.scroll(-3)
        before: str = controller.render(80, 24).plain
        offset: int = controller._offsets[state_module._Tab.FILES]
        controller.handle_key("left")
        controller.handle_key("end")
        controller._receive(session, {"event": "state_changed", "payload": {"library": library}})
        controller._switch_tab(state_module._Tab.FILES)
        assert controller._selected == 39
        assert controller.render(80, 24).plain == before
        assert controller._offsets[state_module._Tab.FILES] == offset
        controller.handle_key("left")
        controller._receive(session, {"event": "state_changed", "payload": {"library": library[1:]}})
        controller._switch_tab(state_module._Tab.FILES)
        assert controller._selected == 38
        assert controller._titles()[controller._selected].sets[0]["set_id"] == "set-39"
        controller.handle_key("up")
        assert "\u276f Episode 38" in controller.render(80, 24).plain
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def test_history_does_not_address_hidden_processing_rows_or_drop_a_search_during_loading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    commands: list[str] = []
    queries: list[str] = []

    def history(query: str) -> tuple[()]:
        queries.append(query)
        return ()

    session: ResidentSession = cast(
        "ResidentSession",
        SimpleNamespace(
            command=lambda kind, _payload: commands.append(kind),
            history=history,
            close=lambda: None,
        ),
    )
    controller: StateController = StateController(
        cast("ResidentSession", SimpleNamespace(new_session=lambda: session)),
        lambda: None,
    )
    controller.show_processing()
    controller._history_open = True
    controller._snapshot = {"materials": [{"group_id": "running", "run_id": "active-run", "active": True}]}
    try:
        controller.handle_key("text:c")
        _await_state_action(controller)
        assert commands == []
        controller.handle_key("text:s")
        controller.handle_key("paste:Book")
        controller._busy = True
        controller.handle_key("enter")
        assert controller._history_input is not None
        assert controller._history_input.text == "Book"
        assert queries == []
        controller._busy = False
        controller.handle_key("enter")
        _await_state_action(controller)
        assert queries == ["Book"]
        assert controller._history_query == "Book"
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize(
    "tab",
    [state_module._Tab.ANIME, state_module._Tab.SUBSCRIPTIONS, state_module._Tab.PROGRESS, state_module._Tab.FILES],
)
def test_compact_panel_keeps_heading_and_tabs_without_blank_lines(monkeypatch: pytest.MonkeyPatch, tab: int) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller._tab = tab
    controller._connected = True
    try:
        lines: list[str] = controller.render(50, 12).plain.splitlines()
        assert lines[0].strip() == "PANEL"
        assert lines[1].strip()
        assert "PANEL" not in lines[1]
        assert len(lines) <= 12
        assert all(Text(line).cell_len <= 50 for line in lines)
        spaced: list[str] = controller.render(50, 16).plain.splitlines()
        assert spaced[0].strip() == "PANEL"
        assert not spaced[1].strip()
        assert spaced[2].strip() == lines[1].strip()
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("columns", [80, 100, 120])
def test_processing_aligns_bars_and_percentages_of_downloads_and_processing(
    monkeypatch: pytest.MonkeyPatch, columns: int
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    controller._connected = True
    controller._notice = ""
    view: RunProgressSnapshot = _live_snapshot(
        "run",
        {"group": "[Erai-raws] Kusuriya no Hitorigoto - 05 [1080p CR WEB-DL AVC AAC][MultiSub].mkv"},
        (RunEvent("run", 1, RunEventKind.TASK_STARTED, group_id="group", task_id="tts-group"),),
    )
    controller._runs["run"] = (view.preview.preview_id, RichRunProgress.from_snapshot(view, lambda: None))
    downloads: list[dict[str, object]] = [
        {
            "material_id": f"{info_hash}:0",
            "acquisition_id": info_hash,
            "info_hash": info_hash,
            "stage": "download",
            "name": name,
            "state": "downloading",
            "acquisition_state": "accepted",
            "progress": 0.41,
        }
        for info_hash, name in (
            ("a" * 40, "[Erai-raws] Kikansha no Mahou wa Tokubetsu desu - 05 [1080p CR WEB-DL AVC AAC].mkv"),
            ("b" * 40, "b" * 40),
        )
    ]
    controller._snapshot = {
        "auto_enabled": True,
        "requests": [{"request_id": "run", "state": "running"}],
        "materials": [*downloads, _live_material("group")],
    }
    try:
        lines: list[str] = [line for line in controller.render(columns, 30).plain.splitlines() if "%" in line]
        assert len(lines) == 3
        assert "Materiał" in lines[1]
        assert "Nagrywanie" in lines[2]
        assert len({next(index for index, char in enumerate(line) if char in "█░") for line in lines}) == 1
        assert len({line.index(" | ") for line in lines}) == 1
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def _processing_lines(monkeypatch: pytest.MonkeyPatch, columns: int, downloads: tuple[str, ...]) -> list[str]:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    controller._connected = True
    controller._notice = ""
    view: RunProgressSnapshot = _live_snapshot(
        "run",
        {"group": "[Judas] Ao no Hako - S02E02.mkv"},
        (RunEvent("run", 1, RunEventKind.TASK_STARTED, group_id="group", task_id="tts-group"),),
    )
    controller._runs["run"] = (view.preview.preview_id, RichRunProgress.from_snapshot(view, lambda: None))
    materials: list[dict[str, object]] = [
        {
            "material_id": f"{index}:0",
            "acquisition_id": str(index),
            "info_hash": str(index),
            "stage": "download",
            "name": name,
            "state": "downloading",
            "acquisition_state": "accepted",
            "progress": 0.41,
        }
        for index, name in enumerate(downloads)
    ]
    controller._snapshot = {
        "auto_enabled": True,
        "requests": [{"request_id": "run", "state": "running"}],
        "materials": [*materials, _live_material("group")],
    }
    try:
        return [line.rstrip() for line in controller.render(columns, 30).plain.splitlines() if "%" in line]
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("columns", [80, 120, 200])
def test_processing_rows_with_different_state_words_start_names_in_one_column(
    monkeypatch: pytest.MonkeyPatch, columns: int
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller.show_processing()
    controller._connected = True
    controller._notice = ""
    view: RunProgressSnapshot = _live_snapshot(
        "run",
        {"group": "Live S01E03.mkv"},
        (RunEvent("run", 1, RunEventKind.TASK_STARTED, group_id="group", task_id="tts-group"),),
    )
    controller._runs["run"] = (view.preview.preview_id, RichRunProgress.from_snapshot(view, lambda: None))
    waiting: dict[str, object] = {"stage": "waiting", "state": "failed", "active": False, "attention": True}
    controller._snapshot = {
        "auto_enabled": True,
        "requests": [{"request_id": "run", "state": "running"}],
        "materials": [
            {**waiting, "material_id": "failed", "name": "Failed S01E01.mkv", "reason": "processing_failed"},
            {**waiting, "material_id": "subs", "name": "Other S01E02.mkv", "reason": "subtitle_source_missing"},
            _live_material("group"),
        ],
    }
    try:
        lines: list[str] = [line for line in controller.render(columns, 30).plain.splitlines() if "%" in line]
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)

    words: tuple[str, ...] = ("Błąd przetwarzania", "Brak napisów", "Nagrywanie")
    rows: dict[str, str] = {word: next(line for line in lines if word in line) for word in words}
    assert len(lines) == 3
    assert rows["Błąd przetwarzania"].index("Failed") == rows["Brak napisów"].index("Other")
    assert rows["Brak napisów"].index("Other") == rows["Nagrywanie"].index("Live")


def _margins(lines: list[str], columns: int) -> tuple[int, int]:
    return min(len(line) - len(line.lstrip()) for line in lines), columns - max(Text(line).cell_len for line in lines)


def test_processing_centers_a_short_row_without_a_gap_on_a_wide_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[str] = _processing_lines(monkeypatch, 200, ())

    assert len(lines) == 1
    left, right = _margins(lines, 200)
    assert abs(left - right) <= 1
    assert lines[0].index("█" if "█" in lines[0] else "░") - (lines[0].index(".mkv") + len(".mkv")) <= 3


@pytest.mark.parametrize("columns", [80, 120, 200])
def test_processing_rows_with_different_names_share_columns_in_a_centered_block(
    monkeypatch: pytest.MonkeyPatch, columns: int
) -> None:
    lines: list[str] = _processing_lines(
        monkeypatch, columns, ("[SubsPlease] Kusuriya no Hitorigoto - 29 (1080p).mkv", "Dandadan - 14.mkv")
    )

    assert len(lines) == 3
    assert len({next(index for index, char in enumerate(line) if char in "█░") for line in lines}) == 1
    assert len({line.index(" | ") for line in lines}) == 1
    left, right = _margins(lines, columns)
    assert abs(left - right) <= 1


def test_processing_truncates_a_long_name_to_fit_a_narrow_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[str] = _processing_lines(
        monkeypatch, 80, ("[Erai-raws] Kikansha no Mahou wa Tokubetsu desu - 05 [1080p CR WEB-DL AVC AAC].mkv",)
    )

    assert "[Erai-raws] Ki….mkv" in lines[0]
    assert all(Text(line).cell_len <= 80 for line in lines)


@pytest.mark.parametrize("inactive", [False, True])
def test_processing_preserves_selected_identity_when_material_counts_change(
    monkeypatch: pytest.MonkeyPatch, inactive: bool
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    session: ResidentSession = cast("ResidentSession", SimpleNamespace(command=lambda kind: {"subscriptions": []}))
    controller: StateController = StateController(session, lambda: None)
    controller.show_processing()
    calls: list[tuple[str, Mapping[str, object]]] = []
    monkeypatch.setattr(controller, "_command", lambda kind, payload: calls.append((kind, payload)))
    monkeypatch.setattr(controller, "_cancel_hidden", lambda targets, *_: calls.extend(_sent_cancels(targets)))
    materials: list[dict[str, object]] = [_live_material(f"material-{index}", f"run-{index}") for index in range(3)]
    deletions: list[dict[str, object]] = [
        {"operation_id": "delete", "set_id": "set", "name": "Deleted", "total": 2, "recycled": 1}
    ]
    requests: list[dict[str, str]] = [{"request_id": f"run-{index}", "state": "running"} for index in range(3)]
    for index in range(3):
        group_id: str = f"material-{index}"
        run_id: str = f"run-{index}"
        view: RunProgressSnapshot = _live_snapshot(
            run_id,
            {group_id: f"Episode {index}.mkv"},
            (RunEvent(run_id, 1, RunEventKind.TASK_STARTED, group_id=group_id, task_id=f"tts-{group_id}"),),
        )
        controller._runs[run_id] = (view.preview.preview_id, RichRunProgress.from_snapshot(view, lambda: None))
    progress_views: list[dict[str, str]] = [
        {"run_id": run_id, "preview_id": view_id} for run_id, (view_id, _) in controller._runs.items()
    ]
    controller._snapshot = {
        "materials": materials,
        "deletions": deletions,
        "requests": requests,
        "run_progress": progress_views,
    }
    controller._connected = True
    controller._selected = 1
    try:
        if inactive:
            controller.handle_key("left")
        controller._receive(
            session, {"event": "state_changed", "payload": {**controller._snapshot, "materials": materials[1:]}}
        )
        if inactive:
            controller.handle_key("right")
        assert controller._selected == 0
        assert "Kosz:" not in controller.render(120, 40).plain
        controller._receive(
            session,
            {"event": "state_changed", "payload": {**controller._snapshot, "materials": list(reversed(materials))}},
        )
        assert controller._selected == 1
        _cancel_row(controller)
        assert calls == [("cancel", {"run_id": "run-1"})]
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize(("columns", "rows"), [(120, 40), (80, 24), (80, 8)])
@pytest.mark.parametrize("tab", [state_module._Tab.SUBSCRIPTIONS, state_module._Tab.PROGRESS, state_module._Tab.FILES])
def test_each_panel_tab_retains_contextual_actions_and_owner_counts_at_feasible_sizes(
    monkeypatch: pytest.MonkeyPatch, columns: int, rows: int, tab: int
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller._tab = tab
    controller._connected = True
    controller._notice = ""
    controller._snapshot = {
        "auto_enabled": True,
        "material_counts": {"downloading": 2, "processing": 3, "waiting": 4},
        "materials": [
            {
                "material_id": "material",
                "name": "Full original name.mkv",
                "stage": "processing",
                "run_id": "run",
                "group_ids": ["a", "b"],
                "active": True,
            }
        ],
    }
    controller._subscriptions = [encode_view(_row("series", "Title"))]
    try:
        frame: str = interactive_app._fit_frame(
            controller.render(columns, rows), "test", "workspace", columns, rows
        ).plain
        assert "Automat: praca · pobiera 2 · przetwarza 3 · w kolejce 4 · O wyłącz" in frame
        assert "? klawisze · Esc wróć" in frame
        assert ("D dodaj", "H historia", "? klawisze")[tab - state_module._Tab.SUBSCRIPTIONS] in frame
        assert len(frame.splitlines()) <= rows
        assert all(len(line) <= columns for line in frame.splitlines())
        if tab == 1:
            assert "Title" in frame
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def _rendered_transfers(tmp_path: Path, snapshot: dict[str, object]) -> str:
    def handle(request: ControlRequest) -> ControlResponse:
        return ControlResponse.succeeded(snapshot if request.kind == "status" else {})

    key: bytes = os.urandom(32)
    endpoint: str = control_endpoint(tmp_path)
    server: ControlServer = ControlServer(endpoint, key, handle)
    session: ResidentSession = ResidentSession(tmp_path, lambda: ControlClient(endpoint, key))
    refreshed: threading.Event = threading.Event()
    controller: StateController = StateController(session, refreshed.set)
    controller.show_processing()
    try:
        deadline: float = time.monotonic() + HANG_GUARD_S
        while not controller._connected and time.monotonic() < deadline:
            refreshed.wait(0.05)
            refreshed.clear()
        assert controller._connected
        return controller.render(80, 24).plain
    finally:
        controller.close()
        session.close()
        server.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("problem", ["The download destination could not be read", "Something took a name", "Refused"])
def test_processing_excludes_download_errors_reported_by_the_client(
    tmp_path: Path,
    problem: str,
) -> None:
    frame: str = _rendered_transfers(
        tmp_path,
        {
            "auto_enabled": False,
            "materials": [
                {
                    "material_id": "episode",
                    "stage": "download",
                    "info_hash": "episode",
                    "name": "Episode.mkv",
                    "progress": 0.0,
                    "state": "stoppedDL",
                    "problem": problem,
                }
            ],
            "transfers_problem": None,
        },
    )

    assert "Episode.mkv" not in frame
    assert "Brak aktywnego przetwarzania" in frame
    assert "wstrzymane" not in frame
    assert problem not in frame


def test_processing_excludes_an_order_the_client_never_reported(tmp_path: Path) -> None:
    frame: str = _rendered_transfers(
        tmp_path,
        {
            "auto_enabled": False,
            "materials": [
                {
                    "material_id": "episode",
                    "stage": "download",
                    "info_hash": "episode",
                    "name": "Episode 22",
                    "state": None,
                    "progress": None,
                },
            ],
            "transfers_problem": None,
        },
    )

    assert "Brak aktywnego przetwarzania" in frame
    assert "Episode 22" not in frame
    assert "do sprawdzenia" not in frame
    assert "%" not in frame


class _PanelRenderer:
    def __init__(
        self,
        frame_provider: Callable[[int, int], object],
        key_handler: Callable[[str], None],
        idle_handler: Callable[[], None] | None = None,
        scroll_handler: Callable[[int], None] | None = None,
    ) -> None:
        del frame_provider, key_handler, scroll_handler
        self.idle_handler: Callable[[], None] | None = idle_handler
        self.native_mascot_size: tuple[int, int] | None = None
        self.exits: int = 0
        self.finished: threading.Event = threading.Event()

    def run(self) -> None:
        while not self.finished.wait(timeout=0.01):
            if self.idle_handler is not None:
                self.idle_handler()

    def invalidate(self) -> None:
        return None

    def exit(self) -> None:
        self.exits += 1
        self.finished.set()


@pytest.mark.integration
def test_a_real_panel_closes_itself_when_the_resident_announces_its_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attached: threading.Event = threading.Event()
    snapshot: dict[str, object] = {"auto_enabled": True, "shutting_down": False}

    def handle(request: ControlRequest) -> ControlResponse:
        if request.kind == "panel_attach":
            attached.set()
        if request.kind == "status":
            return ControlResponse.succeeded(snapshot)
        if request.kind == "subscriptions_list":
            return ControlResponse.succeeded({"subscriptions": []})
        if request.kind == "discover":
            return ControlResponse.succeeded({"groups": [], "warnings": [], "next_offset": None, "revision": ""})
        return ControlResponse.succeeded({})

    renderers: list[_PanelRenderer] = []
    monkeypatch.setattr(interactive_app, "TerminalRenderer", _recording_renderer(renderers))
    key: bytes = os.urandom(32)
    endpoint: str = control_endpoint(tmp_path)
    server: ControlServer = ControlServer(endpoint, key, handle)
    session: ResidentSession = ResidentSession(tmp_path, lambda: ControlClient(endpoint, key))
    application: interactive_app._InteractiveApplication = interactive_app._InteractiveApplication(
        cast("AppService", SimpleNamespace(discover=lambda: None, default_preset_id=lambda: "default")),
        resident=session,
        show_state=True,
    )
    codes: list[int] = []
    panel: threading.Thread = threading.Thread(target=lambda: codes.append(application.run()), daemon=True)
    panel.start()
    closed: bool = False
    exits: int = 0
    try:
        assert attached.wait(HANG_GUARD_S)
        assert renderers[0].exits == 0
        deadline: float = monotonic() + HANG_GUARD_S
        while panel.is_alive() and monotonic() < deadline:
            server.broadcast({"event": "state_changed", "payload": {**snapshot, "shutting_down": True}}, False)
            panel.join(0.2)
        closed = not panel.is_alive()
        exits = renderers[0].exits
    finally:
        renderers[0].exit()
        panel.join(HANG_GUARD_S)
        session.close()
        server.close()

    assert closed
    assert exits == 1
    assert codes == [EXIT_SUCCESS]


def _recording_renderer(renderers: list[_PanelRenderer]) -> Callable[..., _PanelRenderer]:
    def build(
        frame_provider: Callable[[int, int], object],
        key_handler: Callable[[str], None],
        idle_handler: Callable[[], None] | None = None,
        scroll_handler: Callable[[int], None] | None = None,
        **handlers: object,
    ) -> _PanelRenderer:
        del handlers
        renderer: _PanelRenderer = _PanelRenderer(frame_provider, key_handler, idle_handler, scroll_handler)
        renderers.append(renderer)
        return renderer

    return build


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        (RefusalReason.PAUSED, "AniShift jest wstrzymany · wybierz Wznów, aby podjąć pracę"),
        (RefusalReason.SHUTTING_DOWN, "AniShift się kończy · nie przyjmuje już nowej pracy"),
    ],
)
def test_the_panel_names_a_pause_and_an_end_in_polish_chosen_by_the_refusal_code(
    tmp_path: Path, reason: RefusalReason, expected: str
) -> None:
    english: str = "AniShift is paused; choose Resume before starting new work"

    def handle(request: ControlRequest) -> ControlResponse:
        del request
        return ControlResponse.refused(ControlErrorCode.REFUSED, english, reason.value)

    key: bytes = os.urandom(32)
    endpoint: str = control_endpoint(tmp_path)
    server: ControlServer = ControlServer(endpoint, key, handle)
    session: ResidentSession = ResidentSession(tmp_path, lambda: ControlClient(endpoint, key))
    try:
        with pytest.raises(ControlError) as refusal:
            session.command("start")
    finally:
        session.close()
        server.close()

    assert refusal.value.reason == reason.value
    assert refusal_text(refusal.value) == expected
    assert english not in refusal_text(refusal.value)


class _Settings:
    def __init__(self, calls: list[str], *, failing: bool) -> None:
        self.calls: list[str] = calls
        self.failing: bool = failing

    def close(self) -> None:
        self.calls.append("settings.close")
        if self.failing:
            raise OSError(_SETTINGS_FAILURE)


class _Session:
    def __init__(self, calls: list[str]) -> None:
        self.calls: list[str] = calls
        self.closed: bool = False

    def command(self, kind: str, payload: dict[str, object] | None = None) -> dict[str, object]:
        del payload
        self.calls.append(kind)
        if self.closed:
            raise OSError(_SESSION_CLOSED)
        return {}

    def close(self) -> None:
        self.calls.append("resident.close")
        self.closed = True


class _Mascot:
    def __init__(self, calls: list[str]) -> None:
        self.calls: list[str] = calls

    def close(self) -> None:
        self.calls.append("mascot.close")


@pytest.mark.parametrize(
    ("failing", "expected"),
    [
        (False, ["settings.close", "reload_settings", "resident.close", "mascot.close"]),
        (True, ["settings.close", "resident.close", "mascot.close"]),
    ],
)
def test_an_end_with_settings_open_persists_them_first_and_finishes_every_other_step(
    monkeypatch: pytest.MonkeyPatch, failing: bool, expected: list[str]
) -> None:
    renderers: list[_PanelRenderer] = []
    monkeypatch.setattr(interactive_app, "TerminalRenderer", _recording_renderer(renderers))
    calls: list[str] = []
    session = _Session(calls)
    application: interactive_app._InteractiveApplication = interactive_app._InteractiveApplication(
        cast("AppService", SimpleNamespace(discover=lambda: None, default_preset_id=lambda: "default")),
        resident=cast("ResidentSession", session),
        show_state=True,
    )
    application._settings = cast("SettingsController", _Settings(calls, failing=failing))
    application._mascot = cast("MascotController", _Mascot(calls))

    application._finish_session()

    assert calls == expected


@pytest.mark.parametrize(("columns", "rows"), [(80, 24), (120, 30)])
@pytest.mark.parametrize("tab", [state_module._Tab.SUBSCRIPTIONS, state_module._Tab.PROGRESS, state_module._Tab.FILES])
def test_every_list_tab_pins_heading_and_keys_and_centers_its_content(
    monkeypatch: pytest.MonkeyPatch, tab: int, columns: int, rows: int
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    try:
        controller._tab = tab
        controller._connected = True
        controller._snapshot = {"auto_enabled": True}
        controller._subscriptions = [encode_view(_row("slime", "Slime Season 4"))]
        lines: list[str] = controller.render(columns, rows).plain.splitlines()
        occupied: list[int] = [index for index, line in enumerate(lines) if line.strip()]
        keys: int = occupied[-1] + 1
        while keys - 1 in occupied:
            keys -= 1
        content: list[int] = [index for index in occupied if 3 < index < keys]
        crumb: int = content[0] - (2 if tab == state_module._Tab.SUBSCRIPTIONS else 1)
        left: int = min(len(lines[index]) - len(lines[index].lstrip()) for index in content)
        right: int = columns - max(len(lines[index].rstrip()) for index in content)
        assert len(lines) == rows - 1
        assert occupied[-1] == len(lines) - 1
        assert lines[-1].strip() == "Automat: bezczynny · O wyłącz"
        assert lines[0].strip() == "PANEL"
        assert "Subskrypcje" in lines[2]
        assert not lines[crumb].strip()
        assert abs((crumb - 4) - (keys - content[-1] - 1)) <= 1
        assert abs(left - right) <= 1
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize(
    ("ending", "lost"),
    [
        ("stream_end", True),
        ("unanswered", True),
        ("answered", False),
        ("invalid", False),
    ],
)
def test_lost_observation_drops_the_panel_connections_before_reconnecting(
    monkeypatch: pytest.MonkeyPatch, ending: str, *, lost: bool
) -> None:
    monkeypatch.setattr(state_module, "_RECONNECT_S", 0.01)
    observed: list[int] = []
    disconnects: list[int] = []

    class Session:
        def new_session(self) -> ResidentSession:
            return cast("ResidentSession", self)

        def observe(self, *, panel: bool = False) -> Iterator[Mapping[str, object]]:
            assert panel
            observed.append(len(disconnects))
            if ending == "unanswered":
                raise ControlError("lost", code=ControlErrorCode.REFUSED)
            if ending == "answered":
                raise ControlError("refused", code=ControlErrorCode.REFUSED, answered=True)
            if ending == "invalid":
                raise ValueError(ending)
            return iter(())

        def disconnect(self) -> None:
            disconnects.append(len(observed))

        def close(self) -> None:
            pass

    controller: StateController = StateController(cast("ResidentSession", Session()), lambda: None)
    try:
        deadline: float = monotonic() + HANG_GUARD_S
        while len(observed) < 3 and monotonic() < deadline:
            time.sleep(0.01)
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)
    assert len(observed) >= 3
    assert observed[1:3] == ([1, 2] if lost else [0, 0])
