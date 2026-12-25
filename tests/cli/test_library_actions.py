from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from conftest import HANG_GUARD_S

from anishift.application.control_views import (
    DeletionPreview,
    LibraryFile,
    LibraryFileIdentity,
    LibrarySet,
    RetryProposal,
)
from anishift.application.workflows import WorkflowTarget
from anishift.cli.interactive import state as module
from anishift.cli.interactive import state_library, state_texts
from anishift.cli.interactive.state import StateController
from anishift.cli.interactive.text_input import TextInput
from anishift.cli.resident import ResidentSession, UndoneRemoval
from anishift.platform.local_control import ControlError


@pytest.mark.parametrize("key", ["enter", "text:f"])
@pytest.mark.parametrize("missing", [False, True])
def test_details_open_exact_file_but_not_heading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str, missing: bool
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    identity: LibraryFileIdentity = LibraryFileIdentity("ready/01.txt", 1, 2, 3, 4)
    second: LibraryFileIdentity = replace(identity, path="ready/02.txt", inode=5)
    details: LibrarySet = LibrarySet(
        "set",
        "group",
        "name",
        WorkflowTarget.TRANSLATE,
        identity.path,
        (
            LibraryFile(identity.path, "product", "TXT", None if missing else identity),
            LibraryFile(second.path, "source", "TXT", second),
        ),
        False,
        problem="library_result_missing",
        provisional_timing=True,
    )
    calls: list[tuple[Path, bool]] = []

    def resolve(set_id: str, expected: LibraryFileIdentity) -> Path:
        assert set_id == "set"
        assert expected == identity
        return tmp_path / expected.path

    client: ResidentSession = cast("ResidentSession", SimpleNamespace(library_file=resolve, close=lambda: None))
    parent: ResidentSession = cast("ResidentSession", SimpleNamespace(new_session=lambda: client))
    controller: StateController = StateController(parent, lambda: None)
    monkeypatch.setattr(controller, "_work", lambda action, **kwargs: controller._perform(action, ""))
    monkeypatch.setattr(module, "_open_path", lambda path, *, show_folder: calls.append((path, show_folder)))
    controller._tab = module._Tab.FILES
    controller._details = details
    try:
        controller.handle_key(key)
        assert calls == []
        controller._selected = len(state_library.detail_entries(details)) - len(details.files)
        controller.handle_key(key)
        assert calls == ([] if missing else [(tmp_path / identity.path, key == "text:f")])
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def test_library_refusal_survives_snapshot_but_not_target_navigation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    client: ResidentSession = cast(
        "ResidentSession", SimpleNamespace(command=lambda kind: {"subscriptions": []}, close=lambda: None)
    )
    parent: ResidentSession = cast("ResidentSession", SimpleNamespace(new_session=lambda: client))
    controller: StateController = StateController(parent, lambda: None)
    controller._tab = module._Tab.FILES
    controller._snapshot = {"library": [{"set_id": "one"}, {"set_id": "two"}]}

    def refuse(session: ResidentSession) -> None:
        del session
        raise ControlError("held", reason="library_source_held", answered=True)

    try:
        controller._perform(refuse)
        controller._receive(
            client, {"event": "state_changed", "payload": {**controller._snapshot, "auto_enabled": False}}
        )
        assert "Źródło czeka na zwolnienie przez torrent" in controller.render(120, 35).plain
        controller.handle_key("down")
        assert controller._notice == ""
        controller._perform(refuse, generation=controller._view_generation - 1)
        assert controller._notice == ""
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("details", [False, True])
def test_library_ctrl_z_uses_owner_latest_not_selected_set_and_waits_for_its_answer(
    monkeypatch: pytest.MonkeyPatch, details: bool
) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._snapshot = {
        "library": list(_SETS[1:]),
        "deletions": [{"operation_id": "recycle-Alpha", "set_id": "Alpha", "name": "Alpha", "recycled": 1}],
    }
    if details:
        panel._details = LibrarySet("unrelated", "group", "name", None, None, (), False)
    owner.answer.clear()
    try:
        panel.handle_key("undo")
        panel.handle_key("undo")
        owner.answer.set()
        _until(lambda: owner.undone == ["library"] and all(item.answered for item in panel._restoring.values()))
        assert list(panel._restoring) == ["Alpha"]
        assert panel._notice == ""
    finally:
        _stop(owner, panel)


def test_action_context_capture_holds_lock_and_failure_releases_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller._busy = True

    def context() -> tuple[str, str] | None:
        assert controller._lock.locked()
        raise RuntimeError("context failure")

    monkeypatch.setattr(controller, "_library_context", context)
    try:
        with pytest.raises(RuntimeError, match="context failure"):
            controller._perform(lambda session: None)
        assert not controller._busy
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def test_undo_refusal_is_visible_without_synthetic_operation_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)

    def refuse(*, processing: bool) -> None:
        assert not processing
        raise ControlError("Nothing to undo", reason="restore_nothing", answered=True)

    client: ResidentSession = cast("ResidentSession", SimpleNamespace(undo_removal=refuse, close=lambda: None))
    controller: StateController = StateController(
        cast("ResidentSession", SimpleNamespace(new_session=lambda: client)), lambda: None
    )
    controller._tab = module._Tab.FILES
    try:
        controller.handle_key("undo")
        _until(lambda: "Brak usuniętego zestawu do przywrócenia" in controller.render(120, 35).plain)
        assert controller._library() == []
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


class _DeletingOwner:
    def __init__(self, *, refuse: bool = False) -> None:
        self.refuse: bool = refuse
        self.refused: set[str] = set()
        self.release: threading.Event = threading.Event()
        self.deleted: list[str] = []
        self.batches: list[str] = []
        self.undone: list[str] = []
        self.sessions: int = 0
        self.workers: set[str] = set()
        self.answer: threading.Event = threading.Event()
        self.answer.set()
        self.undo: UndoneRemoval = UndoneRemoval("recycle-Alpha")

    def new_session(self) -> _DeletingOwner:
        self.sessions += 1
        return self

    def close(self) -> None:
        return

    def command(self, kind: str, payload: Mapping[str, object] | None = None) -> Mapping[str, object]:
        return {"subscriptions": []}

    def preview_deletion(self, set_id: str) -> DeletionPreview:
        assert self.release.wait(HANG_GUARD_S)
        return DeletionPreview(f"preview-{set_id}", "instance", set_id, set_id, ())

    def delete_set(self, preview: DeletionPreview, batch: str) -> str:
        self.workers.add(threading.current_thread().name)
        self.batches.append(batch)
        if self.refuse or preview.set_id in self.refused:
            raise ControlError("held", reason="library_source_held", answered=True)
        self.deleted.append(preview.set_id)
        return f"recycle-{preview.set_id}"

    def undo_removal(self, *, processing: bool) -> UndoneRemoval:
        assert self.answer.wait(HANG_GUARD_S)
        if self.refuse:
            raise ControlError("missing", reason="restore_receipt_missing", answered=True)
        self.undone.append("processing" if processing else "library")
        return self.undo


_SETS: tuple[dict[str, str], ...] = tuple({"set_id": name, "name": name} for name in ("Alpha", "Beta", "Gamma"))


def _deleting_panel(monkeypatch: pytest.MonkeyPatch, owner: _DeletingOwner) -> StateController:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    panel: StateController = StateController(cast("ResidentSession", owner), lambda: None)
    panel._tab = module._Tab.FILES
    panel._connected = True
    panel._snapshot = {"library": list(_SETS)}
    panel._library_title = state_library.UNRECOGNIZED_KEY
    return panel


def _shown(panel: StateController) -> list[str]:
    return [state_library.library_row_id(item) for item in panel._library()]


def _until(condition: Callable[[], bool]) -> None:
    deadline: float = time.monotonic() + HANG_GUARD_S
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert condition()


def _stop(owner: _DeletingOwner, panel: StateController) -> None:
    owner.release.set()
    owner.answer.set()
    panel.close()
    panel._thread.join(HANG_GUARD_S)
    for thread in threading.enumerate():
        if thread.name in {"anishift-library-delete", "anishift-library-undo"}:
            thread.join(HANG_GUARD_S)


def test_library_delete_hides_the_row_before_the_owner_answers_without_a_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    try:
        panel.handle_key("delete")
        assert _shown(panel) == ["Beta", "Gamma"]
        assert panel._selected == 0
        assert "Alpha" not in panel.render(80, 24).plain
        assert owner.deleted == []
        owner.release.set()
        _until(lambda: "Usunięto · Ctrl+Z cofnij" in panel.render(80, 24).plain)
        assert owner.deleted == ["Alpha"]
        assert _shown(panel) == ["Beta", "Gamma"]
        panel.handle_key("down")
        assert "Usunięto" not in panel.render(80, 24).plain
    finally:
        _stop(owner, panel)


def test_library_quick_deletes_remove_two_different_sets(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    try:
        panel.handle_key("delete")
        panel.handle_key("delete")
        assert _shown(panel) == ["Gamma"]
        owner.release.set()
        _until(lambda: sorted(owner.deleted) == ["Alpha", "Beta"])
    finally:
        _stop(owner, panel)


def _stopped_deletion(name: str, left: int, problem: str) -> dict[str, object]:
    return {
        "operation_id": f"recycle-{name}",
        "set_id": name,
        "total": 4,
        "recycled": 4 - left,
        "remaining": left,
        "problem": problem,
    }


def test_a_deletion_that_stopped_says_how_many_files_are_left_and_why(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    session: ResidentSession = cast("ResidentSession", owner)
    try:
        panel.handle_key("delete")
        owner.release.set()
        _until(lambda: "Usunięto · Ctrl+Z cofnij" in panel.render(120, 24).plain)
        active: dict[str, object] = {**_stopped_deletion("Alpha", 4, ""), "active": True, "problem": None}
        panel._receive(session, {"event": "state_changed", "payload": {"library": list(_SETS), "deletions": [active]}})
        assert _shown(panel) == ["Beta", "Gamma"]
        assert "Nie usunięto" not in panel.render(120, 24).plain
        stopped: dict[str, object] = _stopped_deletion("Alpha", 2, "library_scope_changed")
        panel._receive(session, {"event": "state_changed", "payload": {"library": list(_SETS), "deletions": [stopped]}})
        assert _shown(panel) == ["Alpha", "Beta", "Gamma"]
        frame: str = panel.render(120, 24).plain
        assert "Nie usunięto wszystkiego · zostały 2 z 4 plików · Zestaw zmienił się" in frame
        panel.handle_key("delete")
        assert "zostały 2 z 4 plików" in panel.render(120, 24).plain
        panel.handle_key("down")
        assert "Nie usunięto" not in panel.render(120, 24).plain
    finally:
        _stop(owner, panel)


def test_a_deletion_that_stopped_behind_another_tab_is_named_on_return(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    session: ResidentSession = cast("ResidentSession", owner)
    owner.release.set()
    try:
        panel.handle_key("delete")
        _until(lambda: "Usunięto · Ctrl+Z cofnij" in panel.render(120, 24).plain)
        panel._switch_tab(module._Tab.SUBSCRIPTIONS)
        stopped: dict[str, object] = _stopped_deletion("Alpha", 1, "library_source_held")
        panel._receive(session, {"event": "state_changed", "payload": {"library": list(_SETS), "deletions": [stopped]}})
        panel.handle_key("down")
        assert "Nie usunięto" not in panel.render(120, 24).plain
        panel.handle_key("tab")
        assert "został 1 z 4 plików · Źródło czeka na zwolnienie" in panel.render(120, 24).plain
    finally:
        _stop(owner, panel)


def test_a_set_refused_as_changed_is_deleted_when_every_file_stayed_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    owner.release.set()
    delete: Callable[[DeletionPreview, str], str] = owner.delete_set
    asked: list[str] = []

    def changed(preview: DeletionPreview, batch: str) -> str:
        asked.append(preview.set_id)
        if len(asked) == 1:
            raise ControlError("changed", reason="library_scope_changed", answered=True)
        return delete(preview, batch)

    monkeypatch.setattr(owner, "delete_set", changed)
    try:
        panel.handle_key("delete")
        _until(lambda: owner.deleted == ["Alpha"])
        assert asked == ["Alpha", "Alpha"]
    finally:
        _stop(owner, panel)


def test_a_set_whose_files_changed_before_the_start_is_never_deleted_on_a_second_look(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    looks: list[str] = []

    def preview(set_id: str) -> DeletionPreview:
        looks.append(set_id)
        file: LibraryFileIdentity = LibraryFileIdentity("ready/01.txt", len(looks), 2, 3, 4)
        return DeletionPreview("preview", "instance", set_id, set_id, (file,))

    def changed(preview: DeletionPreview, batch: str) -> str:
        raise ControlError("changed", reason="library_scope_changed", answered=True)

    monkeypatch.setattr(owner, "preview_deletion", preview)
    monkeypatch.setattr(owner, "delete_set", changed)
    try:
        panel.handle_key("delete")
        _until(lambda: "Zestaw zmienił się" in panel.render(120, 24).plain)
        assert looks == ["Alpha", "Alpha"]
        assert _shown(panel) == ["Alpha", "Beta", "Gamma"]
    finally:
        _stop(owner, panel)


def test_del_misses_a_row_the_owner_took_from_under_the_cursor_before_the_next_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    session: ResidentSession = cast("ResidentSession", owner)
    owner.release.set()
    try:
        panel.render(80, 24)
        panel._receive(session, {"event": "state_changed", "payload": {"library": list(_SETS[1:])}})
        panel.handle_key("delete")
        assert panel._hidden == {}
        panel.render(80, 24)
        panel.handle_key("delete")
        assert list(panel._hidden) == ["Beta"]
    finally:
        _stop(owner, panel)


def test_a_held_del_ends_with_the_open_title_and_never_reaches_another_title(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._snapshot = {"library": [*_SETS, {"set_id": "show", "name": "[Grp] Show - 01"}]}
    try:
        for _press in range(6):
            panel.handle_key("delete")
            panel.render(80, 24)
        assert panel._library_title is None
        assert list(panel._hidden) == ["Alpha", "Beta", "Gamma"]
        assert "Lista się zmieniła" in panel.render(80, 24).plain
        monkeypatch.setattr(module, "HELD_KEY_S", 0.0)
        panel.handle_key("delete")
        assert list(panel._hidden) == ["Alpha", "Beta", "Gamma", "show"]
    finally:
        _stop(owner, panel)


def test_library_refused_delete_returns_the_row_with_the_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner(refuse=True)
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._selected = 1
    try:
        panel.handle_key("delete")
        assert _shown(panel) == ["Alpha", "Gamma"]
        owner.release.set()
        _until(lambda: "Źródło czeka na zwolnienie przez torrent" in panel.render(80, 24).plain)
        assert _shown(panel) == ["Alpha", "Beta", "Gamma"]
        assert owner.deleted == []
    finally:
        _stop(owner, panel)


def test_library_accepted_delete_stays_hidden_until_reported_and_undo_restores_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    session: ResidentSession = cast("ResidentSession", owner)
    deletion: dict[str, object] = {"operation_id": "recycle-Alpha", "set_id": "Alpha", "total": 1}
    try:
        panel.handle_key("delete")
        owner.release.set()
        _until(lambda: owner.deleted == ["Alpha"] and panel._hidden == {"Alpha": "recycle-Alpha"})
        panel._receive(session, {"event": "state_changed", "payload": {"library": list(_SETS)}})
        assert _shown(panel) == ["Beta", "Gamma"]
        active: dict[str, object] = {"library": list(_SETS), "deletions": [{**deletion, "active": True}]}
        panel._receive(session, {"event": "state_changed", "payload": active})
        assert panel._hidden == {}
        assert _shown(panel) == ["Beta", "Gamma"]
        done: dict[str, object] = {"library": list(_SETS[1:]), "deletions": [{**deletion, "recycled": 1}]}
        panel._receive(session, {"event": "state_changed", "payload": done})
        assert _shown(panel) == ["Beta", "Gamma"]
        panel.handle_key("undo")
        _until(lambda: owner.undone == ["library"])
        restored: dict[str, object] = {
            "library": list(_SETS),
            "deletions": [{**deletion, "recycled": 1, "restored": True}],
        }
        panel._receive(session, {"event": "state_changed", "payload": restored})
        assert _shown(panel) == ["Alpha", "Beta", "Gamma"]
    finally:
        _stop(owner, panel)


def _failed_material(name: str) -> dict[str, object]:
    return {
        "material_id": name,
        "group_id": name,
        "set_id": name,
        "name": f"{name}.mkv",
        "stage": "waiting",
        "state": "failed",
        "reason": "processing_failed",
        "run_id": "run",
        "active": False,
        "attention": True,
    }


def _processing_names(panel: StateController) -> list[str]:
    return [str(item["group_id"]) for item in panel._processing_rows()]


def test_del_on_a_failed_processing_row_deletes_it_like_the_library_and_ctrl_z_brings_it_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    session: ResidentSession = cast("ResidentSession", owner)
    failed: list[dict[str, object]] = [_failed_material("Alpha"), _failed_material("Beta")]
    deletion: dict[str, object] = {"operation_id": "recycle-Alpha", "set_id": "Alpha", "total": 1, "unrecorded": True}
    panel._tab = module._Tab.PROGRESS
    panel._library_title = None
    panel._snapshot = {"materials": failed}
    try:
        panel.handle_key("delete")
        assert _processing_names(panel) == ["Beta"]
        assert panel._selected == 0
        assert panel._cancelled == set()
        assert "Alpha.mkv" not in panel.render(80, 24).plain
        owner.release.set()
        _until(lambda: "Usunięto · Ctrl+Z cofnij" in panel.render(80, 24).plain)
        assert owner.deleted == ["Alpha"]
        panel._receive(session, {"event": "state_changed", "payload": {"materials": failed}})
        assert _processing_names(panel) == ["Beta"]
        active: dict[str, object] = {"materials": failed, "deletions": [{**deletion, "active": True}]}
        panel._receive(session, {"event": "state_changed", "payload": active})
        assert panel._hidden == {}
        assert _processing_names(panel) == ["Beta"]
        done: dict[str, object] = {"materials": failed[1:], "deletions": [{**deletion, "recycled": 1}]}
        panel._receive(session, {"event": "state_changed", "payload": done})
        assert _processing_names(panel) == ["Beta"]
        panel.handle_key("undo")
        _until(lambda: owner.undone == ["processing"])
        restored: dict[str, object] = {
            "materials": failed,
            "deletions": [{**deletion, "recycled": 1, "restored": True}],
        }
        panel._receive(session, {"event": "state_changed", "payload": restored})
        assert _processing_names(panel) == ["Alpha", "Beta"]
    finally:
        _stop(owner, panel)


_RECYCLED: dict[str, object] = {
    "operation_id": "recycle-Alpha",
    "batch": "recycle-Alpha",
    "set_id": "Alpha",
    "name": "Alpha",
    "total": 1,
}


def _deleted(set_id: str, batch: str | None = None, **flags: object) -> dict[str, object]:
    return {
        "operation_id": f"recycle-{set_id}",
        "batch": batch or f"recycle-{set_id}",
        "set_id": set_id,
        "name": set_id,
        "total": 1,
        **flags,
    }


def _answered(panel: StateController) -> bool:
    pending: state_texts.PendingRestore | None = panel._restoring.get("Alpha")
    return pending is not None and pending.answered


def _restore_frame(panel: StateController, owner: _DeletingOwner, payload: Mapping[str, object]) -> str:
    panel._receive(cast("ResidentSession", owner), {"event": "state_changed", "payload": payload})
    return panel.render(80, 24).plain


def _restoring_alpha(frame: str) -> bool:
    return any("Alpha" in line and "Przywracam…" in line for line in frame.splitlines())


def test_library_ctrl_z_shows_the_set_restoring_at_once_and_normal_when_the_owner_lists_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._snapshot = {"library": list(_SETS[1:]), "deletions": [{**_RECYCLED, "recycled": 1}]}
    owner.answer.clear()
    try:
        panel.handle_key("undo")
        assert _shown(panel) == ["Alpha", "Beta", "Gamma"]
        assert _restoring_alpha(panel.render(80, 24).plain)
        owner.answer.set()
        _until(lambda: owner.undone == ["library"] and _answered(panel))
        assert _restoring_alpha(panel.render(80, 24).plain)
        working: dict[str, object] = {
            "library": list(_SETS[1:]),
            "deletions": [{**_RECYCLED, "recycled": 1, "active": True, "restoring": True}],
        }
        assert _restoring_alpha(_restore_frame(panel, owner, working))
        done: dict[str, object] = {
            "library": list(_SETS),
            "deletions": [{**_RECYCLED, "recycled": 1, "restored": True}],
        }
        frame: str = _restore_frame(panel, owner, done)
        assert "Przywracam" not in frame
        assert _shown(panel) == ["Alpha", "Beta", "Gamma"]
        assert panel._restoring == {}
    finally:
        _stop(owner, panel)


def test_failed_restore_drops_the_restoring_row_and_names_the_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._snapshot = {"library": list(_SETS[1:]), "deletions": [{**_RECYCLED, "recycled": 1}]}
    try:
        panel.handle_key("undo")
        _until(lambda: owner.undone == ["library"] and _answered(panel))
        working: dict[str, object] = {
            "library": list(_SETS[1:]),
            "deletions": [{**_RECYCLED, "recycled": 1, "active": True, "restoring": True}],
        }
        assert _restoring_alpha(_restore_frame(panel, owner, working))
        failed: dict[str, object] = {
            "library": list(_SETS[1:]),
            "deletions": [{**_RECYCLED, "recycled": 1, "restore_problem": "restore_receipt_missing"}],
        }
        frame: str = _restore_frame(panel, owner, failed)
        assert "Brak dokładnego elementu w Koszu" in frame
        assert "Przywracam" not in frame
        assert _shown(panel) == ["Beta", "Gamma"]
    finally:
        _stop(owner, panel)


def test_restore_ending_unrestored_without_a_reason_before_any_restoring_frame_is_still_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._snapshot = {"library": list(_SETS[1:]), "deletions": [{**_RECYCLED, "recycled": 1}]}
    try:
        panel.handle_key("undo")
        _until(lambda: owner.undone == ["library"] and _answered(panel))
        frame: str = _restore_frame(
            panel, owner, {"library": list(_SETS[1:]), "deletions": [{**_RECYCLED, "recycled": 1}]}
        )
        assert "System nie potwierdził pełnego przywrócenia" in frame
        assert "Przywracam" not in frame
        assert _shown(panel) == ["Beta", "Gamma"]
        assert panel._restoring == {}
    finally:
        _stop(owner, panel)


def test_refused_ctrl_z_drops_the_restoring_row_with_the_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner(refuse=True)
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._snapshot = {"library": list(_SETS[1:]), "deletions": [{**_RECYCLED, "recycled": 1}]}
    owner.answer.clear()
    try:
        panel.handle_key("undo")
        assert _shown(panel) == ["Alpha", "Beta", "Gamma"]
        owner.answer.set()
        _until(lambda: "Brak dokładnego elementu w Koszu" in panel.render(80, 24).plain)
        assert _shown(panel) == ["Beta", "Gamma"]
        assert panel._restoring == {}
    finally:
        _stop(owner, panel)


def test_processing_ctrl_z_shows_a_failed_set_restoring_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._tab = module._Tab.PROGRESS
    panel._library_title = None
    deletion: dict[str, object] = {**_RECYCLED, "name": "Alpha", "unrecorded": True, "recycled": 1}
    panel._snapshot = {"materials": [_failed_material("Beta")], "deletions": [deletion]}
    owner.answer.clear()
    try:
        panel.handle_key("undo")
        assert [item.get("set_id") for item in panel._processing_rows()] == ["Beta", "Alpha"]
        assert "Przywracanie" in panel.render(80, 24).plain
        assert "Alpha" not in _shown(panel)
    finally:
        _stop(owner, panel)


def test_deleted_sets_leave_a_set_gone_from_the_bin_to_the_owner_library() -> None:
    deletions: list[dict[str, object]] = [
        {**_RECYCLED, "recycled": 1},
        {**_RECYCLED, "set_id": "Beta", "recycled": 1, "gone": True},
    ]
    assert state_texts.deleted_sets({"deletions": deletions}) == {"Alpha"}


def test_a_downloaded_again_set_with_an_old_recycled_deletion_is_listed_again() -> None:
    problem: dict[str, object] = {"set_id": "Alpha", "name": "Alpha", "available": False, "problem": "x"}
    deletion: dict[str, object] = {**_RECYCLED, "recycled": 1, "returned": True}

    listed: list[Mapping[str, object]] = state_library.library_rows(
        {"library_problems": [problem], "deletions": [deletion]}
    )

    assert [state_library.library_row_id(item) for item in listed] == ["Alpha"]


@pytest.mark.parametrize(
    ("deletions", "expected"),
    [
        ([_deleted("Alpha", recycled=1), _deleted("Beta")], ["Alpha"]),
        ([_deleted("Alpha", recycled=1), _deleted("Beta", uncertain=True)], ["Beta"]),
        ([_deleted("Alpha", recycled=1, restored=True)], []),
        ([_deleted("Alpha", recycled=1), _deleted("Beta", recycled=1, restored=True)], ["Alpha"]),
        ([_deleted("Alpha", recycled=1), _deleted("Beta", recycled=1, gone=True)], ["Alpha"]),
        ([_deleted("Alpha", recycled=1), _deleted("Beta", recycled=1, gone=True, active=True)], []),
        ([_deleted("Alpha", recycled=1, active=True)], []),
        ([], []),
        (
            [
                _deleted("Alpha", recycled=1),
                _deleted("Beta", "del", recycled=1),
                _deleted("Gamma", "del"),
                _deleted("Delta", "del", uncertain=True),
                _deleted("Omega", "del", recycled=1, gone=True),
            ],
            ["Beta", "Delta"],
        ),
        (
            [
                _deleted("Beta", "del", recycled=1),
                _deleted("Alpha", recycled=1),
                _deleted("Gamma", "del", recycled=1, restored=True),
            ],
            ["Alpha"],
        ),
        ([_deleted("Beta", "del", recycled=1), _deleted("Gamma", "del", recycled=1, active=True)], []),
    ],
)
def test_undo_targets_follow_the_owner_latest_restorable_batch(
    deletions: list[dict[str, object]], expected: list[str]
) -> None:
    targets: list[Mapping[str, object]] = state_texts.undo_targets({"deletions": deletions}, processing=False)
    assert [item["set_id"] for item in targets] == expected


class _RetryingOwner(_DeletingOwner):
    def __init__(self) -> None:
        super().__init__()
        self.started: list[str] = []

    def retry_proposal(self, identifier: str) -> RetryProposal:
        return RetryProposal(identifier, "resume", (identifier,))

    def reserve(self, group_ids: tuple[str, ...]) -> None:
        return

    def plan_resume(self, group_ids: tuple[str, ...]) -> str:
        return f"plan-{group_ids[0]}"

    def start(self, preview: str) -> str:
        self.started.append(preview)
        return "run"


def test_p_on_a_failed_processing_row_retries_at_once_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _RetryingOwner = _RetryingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._tab = module._Tab.PROGRESS
    panel._library_title = None
    panel._snapshot = {"materials": [_failed_material("Alpha"), _failed_material("Beta")]}
    panel._selected = 1
    try:
        panel.handle_key("text:p")
        _until(lambda: "Ponawiam · Beta.mkv" in panel.render(80, 24).plain)
        assert owner.started == ["plan-Beta"]
        assert panel._selected == 1
        assert "Enter przygotuj" not in panel.render(80, 24).plain
    finally:
        _stop(owner, panel)


def test_a_failed_row_shows_again_after_an_old_finished_deletion_of_its_set(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    finished: dict[str, object] = {"operation_id": "old", "set_id": "Alpha", "total": 1, "recycled": 1}
    panel._tab = module._Tab.PROGRESS
    panel._library_title = None
    panel._snapshot = {"materials": [_failed_material("Alpha")], "deletions": [finished]}
    try:
        assert _processing_names(panel) == ["Alpha"]
        panel._snapshot = {**panel._snapshot, "deletions": [{**finished, "active": True}]}
        assert _processing_names(panel) == []
    finally:
        _stop(owner, panel)


def test_a_refused_processing_delete_returns_the_row_with_the_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner(refuse=True)
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._tab = module._Tab.PROGRESS
    panel._library_title = None
    panel._snapshot = {"materials": [_failed_material("Alpha")]}
    try:
        panel.handle_key("delete")
        assert _processing_names(panel) == []
        owner.release.set()
        _until(lambda: "Źródło czeka na zwolnienie przez torrent" in panel.render(80, 24).plain)
        assert _processing_names(panel) == ["Alpha"]
        assert owner.deleted == []
    finally:
        _stop(owner, panel)


def test_ctrl_z_in_history_restores_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._tab = module._Tab.PROGRESS
    panel._library_title = None
    panel._history_open = True
    monkeypatch.setattr(panel, "_work", lambda action, **kwargs: action(cast("ResidentSession", owner)))
    try:
        panel.handle_key("undo")
        assert owner.undone == []
    finally:
        _stop(owner, panel)


def test_ctrl_z_while_a_delete_is_still_sending_restores_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._snapshot = {"library": list(_SETS[1:]), "deletions": [{**_RECYCLED, "recycled": 1}]}
    panel._hidden = {"beta": ""}
    try:
        panel.handle_key("undo")
        assert panel._restoring == {}
        assert owner.undone == []
    finally:
        _stop(owner, panel)


def test_delete_in_a_panel_text_field_removes_a_character_not_a_set(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._history_input = TextInput("ab")
    try:
        panel.handle_key("home")
        panel.handle_key("delete")
        assert panel._history_input.text == "b"
        assert panel._hidden == {}
        assert _shown(panel) == ["Alpha", "Beta", "Gamma"]
    finally:
        _stop(owner, panel)


def test_space_marks_and_a_marks_every_episode(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    try:
        panel.handle_key("space")
        panel.handle_key("down")
        panel.handle_key("space")
        two: set[str] = set(panel._marks)
        frame: str = panel.render(80, 24).plain
        panel.handle_key("space")
        one: set[str] = set(panel._marks)
        panel.handle_key("text:a")
        every: set[str] = set(panel._marks)
        panel.handle_key("text:a")

        assert two == {"Alpha", "Beta"}
        assert "Zaznaczone: 2" in frame
        assert frame.count("[x]") == 2
        assert one == {"Alpha"}
        assert every == {"Alpha", "Beta", "Gamma"}
        assert panel._marks == set()
    finally:
        _stop(owner, panel)


def test_delete_acts_on_marks_else_on_the_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    try:
        panel.handle_key("down")
        panel.handle_key("space")
        panel.handle_key("down")
        panel.handle_key("space")
        panel.handle_key("delete")

        assert list(panel._hidden) == ["Beta", "Gamma"]
        assert panel._marks == set()
    finally:
        _stop(owner, panel)


def test_title_delete_hides_every_set_of_the_title_without_asking(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._snapshot = {"library": [*_SETS, {"set_id": "show", "name": "[Grp] Show - 01"}]}
    panel._library_title = None
    try:
        panel.handle_key("down")
        panel.handle_key("delete")

        assert list(panel._hidden) == ["Alpha", "Beta", "Gamma"]
        assert "Enter tak" not in panel.render(80, 24).plain
    finally:
        _stop(owner, panel)


def test_deleting_one_on_the_cursor_hides_it_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    try:
        panel.handle_key("delete")

        assert list(panel._hidden) == ["Alpha"]
    finally:
        _stop(owner, panel)


def test_several_deletes_run_in_one_worker_one_session_and_one_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    try:
        panel.handle_key("text:a")
        panel.handle_key("delete")
        hidden: list[str] = _shown(panel)
        owner.release.set()
        _until(lambda: len(owner.deleted) == 3)
        panel._hidden.clear()
        panel.handle_key("home")
        panel.handle_key("delete")
        _until(lambda: len(owner.deleted) == 4)

        assert hidden == []
        assert owner.deleted == ["Alpha", "Beta", "Gamma", "Alpha"]
        assert len(set(owner.batches[:3])) == 1
        assert owner.batches[3] != owner.batches[0]
        assert owner.sessions == 2
        assert owner.workers == {"anishift-library-delete"}
        assert panel._marks == set()
    finally:
        _stop(owner, panel)


def test_refused_set_returns_while_the_rest_go_on(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    owner.refused = {"Beta"}
    panel: StateController = _deleting_panel(monkeypatch, owner)
    try:
        panel.handle_key("text:a")
        panel.handle_key("delete")
        owner.release.set()
        _until(lambda: "Źródło czeka na zwolnienie przez torrent" in " ".join(panel.render(80, 24).plain.split()))

        assert owner.deleted == ["Alpha", "Gamma"]
        assert _shown(panel) == ["Beta"]
        assert "Usunięto 2 · Ctrl+Z cofnij" in " ".join(panel.render(80, 24).plain.split())
    finally:
        _stop(owner, panel)


def test_a_refusal_stays_beside_the_later_deletions_until_another_key(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    owner.refused = {"Alpha"}
    panel: StateController = _deleting_panel(monkeypatch, owner)
    session: ResidentSession = cast("ResidentSession", owner)
    owner.release.set()
    held: str = "Źródło czeka na zwolnienie przez torrent"
    try:
        panel.handle_key("delete")
        _until(lambda: panel._notice == held)
        panel._selected = 0
        panel.handle_key("delete")
        _until(lambda: len(owner.batches) == 2 and "" not in panel._hidden.values())
        _until(lambda: panel._notice == held)
        assert owner.deleted == []
        panel._selected = 1
        panel.handle_key("delete")
        _until(lambda: panel._notice == f"Usunięto 1 · Ctrl+Z cofnij · Nie usunięto 1 · {held}")
        payload: dict[str, object] = {"library": list(_SETS), "deletions": []}
        panel._receive(session, {"event": "state_changed", "payload": payload})
        assert "Nie usunięto 1" in panel.render(120, 24).plain
        panel.handle_key("down")
        assert panel._notice == ""
        owner.refused = set()
        panel._selected = 0
        panel.handle_key("delete")
        _until(lambda: panel._notice == "Usunięto · Ctrl+Z cofnij")
    finally:
        _stop(owner, panel)


def test_many_refusals_are_all_counted_with_the_most_frequent_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    reasons: dict[str, str] = {
        "Alpha": "library_source_busy",
        "Beta": "library_source_held",
        "Gamma": "library_source_held",
    }

    def refuse(preview: DeletionPreview, batch: str) -> str:
        del batch
        raise ControlError("refused", reason=reasons[preview.set_id], answered=True)

    monkeypatch.setattr(owner, "delete_set", refuse)
    panel: StateController = _deleting_panel(monkeypatch, owner)
    owner.release.set()
    try:
        panel.handle_key("text:a")
        panel.handle_key("delete")
        _until(lambda: panel._notice == "Nie usunięto 3 · Źródło czeka na zwolnienie przez torrent")
        assert _shown(panel) == ["Alpha", "Beta", "Gamma"]
    finally:
        _stop(owner, panel)


def test_several_deleted_notice_offers_one_undo(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    panel._snapshot = {"library": [*_SETS, {"set_id": "show", "name": "[Grp] Show - 01"}]}
    try:
        panel.handle_key("text:a")
        panel.handle_key("delete")
        owner.release.set()
        _until(lambda: "Usunięto 3 · Ctrl+Z cofnij" in panel.render(80, 24).plain)
        panel.handle_key("undo")
        _until(lambda: owner.undone == ["library"])

        assert panel._library_title is None
        assert owner.undone == ["library"]
    finally:
        _stop(owner, panel)


def test_ctrl_z_shows_every_set_of_the_last_del_restoring_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _DeletingOwner = _DeletingOwner()
    panel: StateController = _deleting_panel(monkeypatch, owner)
    deletions: list[dict[str, object]] = [
        _deleted("Gamma", recycled=1),
        _deleted("Alpha", "del", recycled=1),
        _deleted("Beta", "del", recycled=1),
    ]
    panel._snapshot = {"library": [], "deletions": deletions}
    owner.answer.clear()
    try:
        panel.handle_key("undo")
        frame: str = panel.render(80, 24).plain
        asked: dict[str, state_texts.PendingRestore] = dict(panel._restoring)
        owner.answer.set()
        _until(lambda: owner.undone == ["library"] and _answered(panel))

        assert asked == {
            "Alpha": state_texts.PendingRestore("recycle-Alpha"),
            "Beta": state_texts.PendingRestore("recycle-Beta"),
        }
        assert _shown(panel) == ["Alpha", "Beta"]
        assert "Gamma" not in frame
        assert panel._restoring == {
            "Alpha": state_texts.PendingRestore("recycle-Alpha", answered=True),
            "Beta": state_texts.PendingRestore("recycle-Beta", answered=True),
        }
    finally:
        _stop(owner, panel)
