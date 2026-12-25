from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from conftest import HANG_GUARD_S
from test_automation import (
    _INSTANCE,
    _await,
    _completed_library,
    _owner,
    _read_ready_sets,
    _real_service,
    _request,
    _serving,
    _TorrentNetwork,
)
from test_discovery import _junction
from test_selective_lifecycle import _failed_request

from anishift.application.acquisition import AcquisitionService, TorrentClient, TorrentManagement
from anishift.application.artifacts import create_group_id
from anishift.application.automation import AutomationOwner
from anishift.application.control import (
    DELETION_BATCH,
    AcquisitionConfirmation,
    AcquisitionState,
    DeletionOutcome,
    DeletionRestore,
    DeletionStatus,
    PendingDeletion,
    ProcessingRequest,
    ReadyGroup,
    RequestState,
    RestoreOutcome,
    WatchState,
    latest_deletions,
)
from anishift.application.control_views import DeletionPreview, LibraryFileIdentity, decode_view, encode_view
from anishift.application.deletions import DeletionStop
from anishift.application.discovery import discover_groups
from anishift.application.inspection import InspectedSourceGroup, InspectedWorkspace
from anishift.application.intents import RequestOrigin
from anishift.application.library import file_identity, unrecorded_set_id
from anishift.application.watch_state import WatchStateStore
from anishift.errors import ConfigError
from anishift.platform.directory_watch import DirectoryChange
from anishift.platform.local_control import ControlResponse
from anishift.platform.recycle import RestoreRequest
from anishift.platform.recycle_worker import RecycleResult
from anishift.services.torrents import parse_release_name


@pytest.mark.parametrize("state", [AcquisitionState.COMPLETE, AcquisitionState.UNCERTAIN])
@pytest.mark.parametrize("released", [False, True])
def test_library_deletion_needs_complete_and_persisted_release(
    tmp_path: Path, state: AcquisitionState, released: bool
) -> None:
    service, store, original = _completed_library(tmp_path)
    network: _TorrentNetwork = _TorrentNetwork()
    if released:
        network.released.append(frozenset({"hash"}))
    acquisition: AcquisitionService = AcquisitionService(
        source=network,
        client=cast("TorrentClient", network),
        torrent_management=cast("TorrentManagement", network),
        workspace_root=tmp_path,
        parse_name=parse_release_name,
    )
    service.close()
    service = _real_service(tmp_path, acquisition=acquisition)
    owned: AcquisitionConfirmation = AcquisitionConfirmation(
        "download", "HASH", "", ("ready/01.txt",), state, RequestOrigin.USER, None, None, "now"
    )
    store.save(replace(original, acquisitions=(owned,)))
    owner: AutomationOwner = _owner(service, store)
    thread: threading.Thread = _serving(owner)
    try:
        response: ControlResponse = owner.handle(_request("deletion_preview", {"set_id": "set-01"}))
        assert response.ok is (released and state is AcquisitionState.COMPLETE)
        assert owner.state.acquisitions == (owned,)
        assert network.released == ([frozenset({"hash"})] if released else [])
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_latest_undo_uses_append_order_and_keeps_uncertain_barrier(tmp_path: Path) -> None:
    service, store, original = _completed_library(tmp_path)
    recycled: PendingDeletion = PendingDeletion(
        "first",
        "set-01",
        "2099",
        (("ready/01.txt", 1, 2),),
        recycled=("ready/01.txt",),
        identities=(("ready/01.txt", 3, 4),),
        outcomes=(DeletionOutcome("ready/01.txt", DeletionStatus.RECYCLED, "ok", "exact-receipt"),),
    )
    uncertain: PendingDeletion = replace(
        recycled,
        operation_id="second",
        requested_at="1900",
        recycled=(),
        outcomes=(DeletionOutcome("ready/01.txt", DeletionStatus.UNCERTAIN, "unknown"),),
    )
    refused: PendingDeletion = replace(
        uncertain, operation_id="third", outcomes=(DeletionOutcome("ready/01.txt", DeletionStatus.REFUSED, "refused"),)
    )
    store.save(replace(original, pending_deletions=(recycled, uncertain, refused)))
    owner: AutomationOwner = _owner(service, store)
    assert latest_deletions(owner.state) == (uncertain,)
    service.close()


def test_release_read_does_not_block_owner_and_stale_proof_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, store, original = _completed_library(tmp_path)
    owned: AcquisitionConfirmation = AcquisitionConfirmation(
        "download", "hash", "", ("ready/01.txt",), AcquisitionState.COMPLETE, RequestOrigin.USER, None, None, "now"
    )
    store.save(replace(original, acquisitions=(owned,)))
    owner: AutomationOwner = _owner(service, store)
    entered: threading.Event = threading.Event()
    release: threading.Event = threading.Event()
    responses: list[ControlResponse] = []

    def proof(acquisitions: tuple[AcquisitionConfirmation, ...]) -> frozenset[str]:
        assert acquisitions == (owned,)
        entered.set()
        assert release.wait(HANG_GUARD_S)
        return frozenset({"hash"})

    monkeypatch.setattr(owner, "_read_released", proof)
    thread: threading.Thread = _serving(owner)
    caller: threading.Thread = threading.Thread(
        target=lambda: responses.append(owner.handle(_request("deletion_preview", {"set_id": "set-01"})))
    )
    caller.start()
    try:
        assert entered.wait(HANG_GUARD_S)
        assert owner.handle(_request("status")).ok
        owner._on_owner(
            lambda: owner._save(replace(owner.state, acquisitions=(replace(owned, state=AcquisitionState.UNCERTAIN),)))
        )
        release.set()
        caller.join(HANG_GUARD_S)
        assert len(responses) == 1
        assert responses[0].reason == "library_source_held"
    finally:
        release.set()
        caller.join(HANG_GUARD_S)
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_restore_schema_two_roundtrip_and_strict_scope(tmp_path: Path) -> None:
    store: WatchStateStore = WatchStateStore(tmp_path / "state.json")
    operation: PendingDeletion = PendingDeletion(
        "delete", "set", "now", (("ready/01.txt", 1, 2),), identities=(("ready/01.txt", 3, 4),)
    )
    state: WatchState = WatchState(pending_deletions=(operation,))
    store.save(state)
    assert '"restore"' not in (tmp_path / "state.json").read_text()
    restored: DeletionRestore = DeletionRestore(
        "restore", (RestoreOutcome("ready/01.txt", "tmp/.restore-one/0", "inflight", "pending", True),)
    )
    state = replace(state, pending_deletions=(replace(operation, restore=restored),))
    store.save(state)
    assert store.load() == state
    with pytest.raises(ValueError, match="exactly the original"):
        replace(operation, restore=replace(restored, outcomes=(replace(restored.outcomes[0], path="other.txt"),)))
    with pytest.raises(ValueError, match="every file result"):
        replace(restored, completed=True)
    document: str = (tmp_path / "state.json").read_text()
    (tmp_path / "state.json").write_text(document.replace('"started": true', '"started": "yes"'))
    with pytest.raises(ConfigError):
        store.load()


@pytest.mark.parametrize("started", [False, True])
def test_restore_refusal_protects_only_unsettled_native_effects_after_restart(tmp_path: Path, started: bool) -> None:
    service, store, state = _completed_library(tmp_path)
    record: ReadyGroup = state.ready_groups[0]
    operation: PendingDeletion = PendingDeletion(
        "delete",
        record.set_id,
        "now",
        (("ready/01.txt", 1, 2),),
        recycled=("ready/01.txt",),
        identities=(("ready/01.txt", 3, 4),),
        outcomes=(DeletionOutcome("ready/01.txt", DeletionStatus.RECYCLED, "recycle_completed", "receipt"),),
        restore=DeletionRestore(
            "restore",
            (RestoreOutcome("ready/01.txt", "tmp/.restore-one/0", "refused", "restore_destination_occupied", started),),
        ),
    )
    owned: AcquisitionConfirmation = AcquisitionConfirmation(
        "download", "hash", "", ("ready/01.txt",), AcquisitionState.COMPLETE, RequestOrigin.USER, None, None, "now"
    )
    store.save(replace(state, pending_deletions=(operation,), acquisitions=(owned,)))
    owner: AutomationOwner = _owner(service, store)
    try:
        assert (record.group_id in owner._deleting_groups()) is started
        assert owner._protected_acquisition(owned) is started
        owner._deleting[operation.operation_id] = record.set_id
        assert record.group_id in owner._deleting_groups()
        assert owner._protected_acquisition(owned)
    finally:
        service.close()


def test_fresh_exact_bin_proof_settles_previous_noop_before_other_preflight_refusal(tmp_path: Path) -> None:
    service, store, state = _completed_library(tmp_path)
    operation: PendingDeletion = PendingDeletion(
        "delete",
        "set-01",
        "now",
        (("ready/01.txt", 1, 2), ("ready/01.pl.txt", 1, 2)),
        identities=(("ready/01.txt", 3, 4), ("ready/01.pl.txt", 3, 5)),
        restore=DeletionRestore(
            "restore",
            (
                RestoreOutcome("ready/01.txt", "tmp/.restore-one/0", "uncertain", "restore_incomplete", True),
                RestoreOutcome("ready/01.pl.txt", "tmp/.restore-two/1"),
            ),
        ),
    )
    store.save(replace(state, pending_deletions=(operation,)))

    def restore(request: RestoreRequest, check_only: bool) -> RecycleResult:
        assert check_only
        return (
            RecycleResult("ready", "restore_ready_bin")
            if request.path == "ready/01.txt"
            else RecycleResult("refused", "restore_receipt_missing")
        )

    owner: AutomationOwner = AutomationOwner(service, store, instance_id="test", restorer=lambda: nullcontext(restore))
    thread: threading.Thread = _serving(owner)
    try:
        owner._adopted_deletions.add(operation.operation_id)
        owner._restore_files(operation, restore)
        saved: DeletionRestore | None = store.load().pending_deletions[-1].restore
        assert saved is not None
        assert not saved.unsettled
        assert not saved.completed
        assert saved.outcomes[0].status == "prepared"
        assert not saved.outcomes[0].started
        assert saved.outcomes[1].reason == "restore_receipt_missing"
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


@pytest.mark.parametrize("collision", [False, True])
@pytest.mark.parametrize("partial", [False, True])
def test_library_undo_survives_restart_and_never_falls_back(tmp_path: Path, collision: bool, partial: bool) -> None:  # noqa: PLR0915
    service, store, original = _completed_library(tmp_path)
    parked: Path = tmp_path / ".synthetic-bin"
    parked.mkdir()
    calls: list[str] = []

    def recycle(path: Path, identity: tuple[int, int, int, int]) -> RecycleResult:
        del identity
        if partial and path.name == "01.txt":
            return RecycleResult("refused", "recycle_refused")
        target: Path = parked / path.name
        path.rename(target)
        return RecycleResult("recycled", "recycle_completed", str(target))

    def restore(request: RestoreRequest, check_only: bool) -> RecycleResult:
        path: Path = request.workspace / request.path
        current: LibraryFileIdentity | None = file_identity(request.workspace, request.path)
        if path.exists():
            return (
                RecycleResult("restored", "restore_completed")
                if current is not None
                and (current.size, current.modified_ns, current.device, current.inode) == request.identity
                and (request.started or request.receipt is None)
                else RecycleResult("refused", "restore_destination_occupied")
            )
        if check_only:
            return RecycleResult("ready", "restore_ready")
        saved: DeletionRestore | None = store.load().pending_deletions[-1].restore
        assert saved is not None
        assert any(item.path == request.path and item.status == "inflight" for item in saved.outcomes)
        assert request.receipt is not None
        calls.append(request.path)
        Path(request.receipt).rename(path)
        return RecycleResult("restored", "restore_completed")

    owner: AutomationOwner = AutomationOwner(service, store, instance_id="first", recycler=lambda: nullcontext(recycle))
    thread: threading.Thread = _serving(owner)
    try:
        preview: DeletionPreview = decode_view(
            DeletionPreview, owner.handle(_request("deletion_preview", {"set_id": "set-01"})).result
        )
        assert owner.handle(
            _request("deletion_start", {"set_id": "set-01", "preview_id": preview.preview_id}, instance_id="first")
        ).ok
        assert _await(
            lambda: (
                bool(owner.state.pending_deletions)
                and len(owner.state.pending_deletions[-1].outcomes) == 2
                and not owner._deleting
            )
        )
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
    deleted: PendingDeletion = store.load().pending_deletions[-1]
    foreign: Path = tmp_path / "ready/01.pl.txt"
    if collision:
        foreign.write_bytes(b"foreign")
    owner = AutomationOwner(service, store, instance_id="second", restorer=lambda: nullcontext(restore))
    thread = _serving(owner)
    try:
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).ok
        assert _await(lambda: not owner._deleting)
        if collision:
            assert foreign.read_bytes() == b"foreign"
            assert calls == []
            assert owner.handle(_request("deletion_preview", {"set_id": "set-01"})).ok
            owner.request_shutdown()
            thread.join(HANG_GUARD_S)
            owner = AutomationOwner(service, store, instance_id="third", restorer=lambda: nullcontext(restore))
            thread = _serving(owner)
            foreign.rename(tmp_path / "foreign-preserved")
            assert owner.handle(_request("deletion_undo", command_id="undo-2")).ok
            assert _await(lambda: not owner._deleting)
        saved: WatchState = store.load()
        assert saved.pending_deletions[-1].restore is not None
        assert saved.pending_deletions[-1].restore.completed
        assert saved.pending_deletions[-1].outcomes == deleted.outcomes
        assert saved.products == original.products
        assert saved.ready_groups == original.ready_groups
        assert len(calls) == (1 if partial else 2)
        assert owner.handle(_request("deletion_undo", command_id="undo-3")).reason == "restore_nothing"
        assert owner.handle(_request("library_open", {"set_id": "set-01"})).ok
        identity: LibraryFileIdentity | None = file_identity(tmp_path, "ready/01.txt")
        assert identity is not None
        assert owner.handle(_request("library_file_open", {"set_id": "set-01", "file": encode_view(identity)})).ok
        assert not owner.handle(
            _request("library_file_open", {"set_id": "set-01", "file": encode_view(replace(identity, inode=0))})
        ).ok
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_saved_state_keeps_one_resident_run_of_deletions_while_undo_and_retry_keep_working(
    tmp_path: Path,
) -> None:
    service, store, original = _completed_library(tmp_path, ("01", "02"))
    earlier: PendingDeletion = PendingDeletion(
        "earlier",
        "set-earlier",
        "then",
        (("ready/earlier.txt", 1, 2),),
        recycled=("ready/earlier.txt",),
        identities=(("ready/earlier.txt", 3, 4),),
        outcomes=(DeletionOutcome("ready/earlier.txt", DeletionStatus.RECYCLED, "recycle_completed", "receipt"),),
    )
    unsure: PendingDeletion = replace(
        earlier,
        operation_id="unsure",
        set_id="set-unsure",
        files=(("ready/unsure.txt", 1, 2),),
        recycled=(),
        identities=(("ready/unsure.txt", 3, 4),),
        outcomes=(DeletionOutcome("ready/unsure.txt", DeletionStatus.UNCERTAIN, "unknown"),),
    )
    carried: PendingDeletion = replace(
        earlier,
        operation_id="carried",
        set_id="set-carried",
        files=(("ready/carried.txt", 1, 2),),
        recycled=("ready/carried.txt",),
        identities=(("ready/carried.txt", 3, 4),),
        outcomes=(DeletionOutcome("ready/carried.txt", DeletionStatus.RECYCLED, "recycle_completed", "receipt"),),
    )
    store.save(replace(original, pending_deletions=(unsure, earlier, carried)))
    parked: Path = tmp_path / ".bin"
    parked.mkdir()
    calls: list[str] = []

    def recycle(path: Path, identity: tuple[int, int, int, int]) -> RecycleResult:
        del identity
        calls.append(path.name)
        if path.name.startswith("01"):
            return RecycleResult("refused", "recycle_refused")
        target: Path = parked / path.name
        path.rename(target)
        return RecycleResult("recycled", "recycle_completed", str(target))

    owner: AutomationOwner = AutomationOwner(
        service,
        store,
        instance_id="first",
        recycler=lambda: nullcontext(recycle),
        restorer=lambda: nullcontext(_restore_parked),
    )
    thread: threading.Thread = _serving(owner)
    try:
        assert latest_deletions(owner.state) == (carried,)
        _delete(owner, "set-01", "delete-1")
        assert _await(lambda: len(calls) == 1 and not owner._deleting)
        refused: PendingDeletion = owner.state.pending_deletions[-1]
        _delete(owner, "set-02", "delete-2")
        assert _await(lambda: len(calls) == 3 and not owner._deleting)
        assert [item.operation_id for item in store.load().pending_deletions] == [
            "unsure",
            "carried",
            refused.operation_id,
            owner.state.pending_deletions[-1].operation_id,
        ]
        assert owner.handle(
            _request(
                "deletion_retry", {"operation_id": refused.operation_id}, command_id="retry-1", instance_id="first"
            )
        ).ok
        assert _await(lambda: len(calls) == 4 and not owner._deleting)
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
    owner = AutomationOwner(service, store, instance_id="second", restorer=lambda: nullcontext(_restore_parked))
    thread = _serving(owner)
    try:
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).ok
        assert _await(lambda: (tmp_path / "ready/02.txt").is_file() and not owner._deleting)
        saved: WatchState = store.load()
        assert [item.operation_id for item in saved.pending_deletions] == [
            "unsure",
            owner.state.pending_deletions[-1].operation_id,
        ]
        assert saved.pending_deletions[-1].set_id == "set-02"
        restored: DeletionRestore | None = saved.pending_deletions[-1].restore
        assert restored is not None
        assert restored.completed
        assert (tmp_path / "ready/01.txt").is_file()
        assert latest_deletions(saved) == (unsure,)
        assert owner.handle(_request("deletion_undo", command_id="undo-2")).result == {"operation_id": "unsure"}
        assert _await(lambda: not owner._deleting)
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_an_earlier_runs_deletion_ctrl_z_could_not_restore_stays_for_another_ctrl_z(
    tmp_path: Path,
) -> None:
    service, store, _original = _completed_library(tmp_path, ("01", "02"))
    recycled: list[str] = []
    parked: Path = tmp_path / ".bin"
    recycle: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(parked, recycled)
    owner: AutomationOwner = AutomationOwner(service, store, instance_id="first", recycler=lambda: nullcontext(recycle))
    thread: threading.Thread = _serving(owner)
    try:
        _delete(owner, "set-01", "delete-1")
        assert _await(lambda: not owner._deleting and not (tmp_path / "ready/01.txt").exists())
        _delete(owner, "set-02", "delete-2")
        assert _await(lambda: not owner._deleting and not (tmp_path / "ready/02.txt").exists())
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
    saved: WatchState = store.load()
    older: PendingDeletion = saved.pending_deletions[0]
    interrupted: PendingDeletion = replace(
        older,
        restore=DeletionRestore(
            "restore",
            (
                RestoreOutcome(older.files[0][0], "tmp/.restore-older/0", "inflight", "restore_inflight", True),
                RestoreOutcome(older.files[1][0], "tmp/.restore-older/1"),
            ),
        ),
    )
    (parked / Path(older.files[0][0]).name).rename(tmp_path / older.files[0][0])
    store.save(replace(saved, pending_deletions=(interrupted, saved.pending_deletions[1])))
    blocked: list[str] = [older.files[1][0]]

    def restore(request: RestoreRequest, check_only: bool) -> RecycleResult:
        if request.path in blocked:
            return RecycleResult("refused", "restore_destination_occupied")
        return _restore_parked(request, check_only)

    owner = AutomationOwner(service, store, instance_id="second", restorer=lambda: nullcontext(restore))
    thread = _serving(owner)
    try:
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).ok
        assert _await(lambda: (tmp_path / "ready/02.txt").is_file() and not owner._deleting)
        assert owner.handle(_request("deletion_undo", command_id="undo-2")).ok
        assert _await(lambda: not owner._deleting and owner.state.pending_deletions[0].restore != interrupted.restore)
        assert owner._save(owner.state)
        assert latest_deletions(store.load()) == (owner.state.pending_deletions[0],)
        blocked.clear()
        assert owner.handle(_request("deletion_undo", command_id="undo-3")).ok
        assert _await(lambda: (tmp_path / older.files[1][0]).is_file() and not owner._deleting)
        assert owner.handle(_request("deletion_undo", command_id="undo-4")).reason == "restore_nothing"
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_ctrl_z_skips_a_deletion_whose_files_left_the_bin_and_restores_the_previous_one(tmp_path: Path) -> None:
    service, store, _original = _completed_library(tmp_path, ("01", "02"))
    recycled: list[str] = []
    parked: Path = tmp_path / ".bin"
    recycle: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(parked, recycled)

    def restore(request: RestoreRequest, check_only: bool) -> RecycleResult:
        if request.receipt is not None and not Path(request.receipt).exists():
            return RecycleResult("refused", "restore_receipt_missing")
        return _restore_parked(request, check_only)

    owner: AutomationOwner = AutomationOwner(
        service,
        store,
        instance_id="first",
        recycler=lambda: nullcontext(recycle),
        restorer=lambda: nullcontext(restore),
    )
    thread: threading.Thread = _serving(owner)
    try:
        _delete(owner, "set-01", "delete-1")
        assert _await(lambda: not owner._deleting and not (tmp_path / "ready/01.txt").exists())
        _delete(owner, "set-02", "delete-2")
        assert _await(lambda: not owner._deleting and not (tmp_path / "ready/02.txt").exists())
        for emptied in parked.glob("02*"):
            emptied.unlink()
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).ok
        assert _await(lambda: not owner._deleting and owner.state.pending_deletions[-1].restore is not None)
        assert not (tmp_path / "ready/02.txt").exists()
        deletions: list[dict[str, object]] = cast(
            "list[dict[str, object]]", owner.handle(_request("status")).result["deletions"]
        )
        assert [item["gone"] for item in deletions] == [False, True]
        assert owner.handle(_request("deletion_undo", command_id="undo-2")).ok
        assert _await(lambda: (tmp_path / "ready/01.txt").is_file() and not owner._deleting)
        assert owner.handle(_request("deletion_undo", command_id="undo-3")).reason == "restore_nothing"
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_a_newer_deletion_the_bin_refuses_leaves_ctrl_z_restoring_the_previous_one(tmp_path: Path) -> None:
    service, store, _original = _completed_library(tmp_path, ("01", "02"))
    parked: Path = tmp_path / ".bin"
    parked.mkdir()
    calls: list[str] = []

    def recycle(path: Path, identity: tuple[int, int, int, int]) -> RecycleResult:
        del identity
        calls.append(path.name)
        if path.name.startswith("01"):
            return RecycleResult("refused", "recycle_refused")
        target: Path = parked / path.name
        path.rename(target)
        return RecycleResult("recycled", "recycle_completed", str(target))

    owner: AutomationOwner = AutomationOwner(
        service,
        store,
        instance_id="first",
        recycler=lambda: nullcontext(recycle),
        restorer=lambda: nullcontext(_restore_parked),
    )
    thread: threading.Thread = _serving(owner)
    try:
        _delete(owner, "set-02", "delete-2")
        assert _await(lambda: not owner._deleting and not (tmp_path / "ready/02.txt").exists())
        _delete(owner, "set-01", "delete-1")
        assert _await(lambda: any(name.startswith("01") for name in calls) and not owner._deleting)
        assert [item.set_id for item in store.load().pending_deletions] == ["set-02", "set-01"]
        assert [item.set_id for item in latest_deletions(owner.state)] == ["set-02"]
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).ok
        assert _await(lambda: (tmp_path / "ready/02.txt").is_file() and not owner._deleting)
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_each_ctrl_z_restores_the_next_older_deletion_until_none_is_left(tmp_path: Path) -> None:
    service, store, _original = _completed_library(tmp_path, ("01", "02"))
    recycled: list[str] = []
    recycle: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(tmp_path / ".bin", recycled)
    owner: AutomationOwner = AutomationOwner(
        service,
        store,
        instance_id="first",
        recycler=lambda: nullcontext(recycle),
        restorer=lambda: nullcontext(_restore_parked),
    )
    thread: threading.Thread = _serving(owner)
    try:
        _delete(owner, "set-01", "delete-1")
        assert _await(lambda: not owner._deleting and not (tmp_path / "ready/01.txt").exists())
        _delete(owner, "set-02", "delete-2")
        assert _await(lambda: not owner._deleting and not (tmp_path / "ready/02.txt").exists())
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).ok
        assert _await(lambda: (tmp_path / "ready/02.txt").is_file() and not owner._deleting)
        assert not (tmp_path / "ready/01.txt").exists()
        assert owner.handle(_request("deletion_undo", command_id="undo-2")).ok
        assert _await(lambda: (tmp_path / "ready/01.txt").is_file() and not owner._deleting)
        assert owner.handle(_request("deletion_undo", command_id="undo-3")).reason == "restore_nothing"
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_ctrl_z_waits_while_a_newer_deletion_has_not_sent_anything_yet(tmp_path: Path) -> None:
    service, store, _original = _completed_library(tmp_path, ("01", "02"))
    recycled: list[str] = []
    recycle: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(tmp_path / ".bin", recycled)
    gate: threading.Event = threading.Event()
    gated: list[bool] = []

    @contextmanager
    def recycling() -> Iterator[Callable[[Path, tuple[int, int, int, int]], RecycleResult]]:
        if gated:
            gate.wait(HANG_GUARD_S)
        yield recycle

    owner: AutomationOwner = AutomationOwner(
        service, store, instance_id="first", recycler=recycling, restorer=lambda: nullcontext(_restore_parked)
    )
    thread: threading.Thread = _serving(owner)
    try:
        _delete(owner, "set-01", "delete-1")
        assert _await(lambda: not owner._deleting and not (tmp_path / "ready/01.txt").exists())
        gated.append(True)
        _delete(owner, "set-02", "delete-2")
        assert _await(lambda: bool(owner._deleting))
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).reason == "library_deleting"
        gate.set()
        assert _await(lambda: not owner._deleting and not (tmp_path / "ready/02.txt").exists())
        assert not (tmp_path / "ready/01.txt").exists()
    finally:
        gate.set()
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_set_delete_and_undo_each_use_one_native_session_with_per_file_steps(tmp_path: Path) -> None:
    service, store, _state = _completed_library(tmp_path)
    recycled: list[str] = []
    sessions: list[str] = []
    steps: list[tuple[str, bool]] = []
    recycle: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(tmp_path / ".bin", recycled)

    @contextmanager
    def recycling() -> Iterator[Callable[[Path, tuple[int, int, int, int]], RecycleResult]]:
        sessions.append("recycle")
        yield recycle

    def restore(request: RestoreRequest, check_only: bool) -> RecycleResult:
        steps.append((request.path, check_only))
        return _restore_parked(request, check_only)

    @contextmanager
    def restoring() -> Iterator[Callable[[RestoreRequest, bool], RecycleResult]]:
        sessions.append("restore")
        yield restore

    owner: AutomationOwner = AutomationOwner(
        service, store, instance_id="first", recycler=recycling, restorer=restoring
    )
    thread: threading.Thread = _serving(owner)
    try:
        _delete(owner, "set-01", "delete-1")
        assert _await(lambda: len(recycled) == 2 and not owner._deleting)
        assert sessions == ["recycle"]
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).ok
        assert _await(lambda: not owner._deleting)
        assert sessions == ["recycle", "restore"]
        assert sorted(steps) == [
            ("ready/01.pl.txt", False),
            ("ready/01.pl.txt", True),
            ("ready/01.txt", False),
            ("ready/01.txt", True),
        ]
        assert [check for _path, check in steps] == [True, True, False, False]
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_set_delete_and_undo_save_once_per_file_with_each_file_in_flight_before_its_effect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, store, _state = _completed_library(tmp_path)
    parked: Path = tmp_path / ".bin"
    parked.mkdir()
    seen: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = []
    saves: list[WatchState] = []
    saving: Callable[[WatchState], None] = store.save

    def save(state: WatchState) -> None:
        saves.append(state)
        saving(state)

    def recycle(path: Path, identity: tuple[int, int, int, int]) -> RecycleResult:
        del identity
        operation: PendingDeletion = store.load().pending_deletions[-1]
        inflight: tuple[str, ...] = tuple(
            item.path for item in operation.outcomes if item.status is DeletionStatus.INFLIGHT
        )
        seen.append((path.name, inflight, operation.recycled))
        target: Path = parked / path.name
        path.rename(target)
        return RecycleResult("recycled", "recycle_completed", str(target))

    def restore(request: RestoreRequest, check_only: bool) -> RecycleResult:
        restoring: DeletionRestore | None = store.load().pending_deletions[-1].restore
        assert restoring is not None
        if not check_only:
            seen.append(
                (
                    Path(request.path).name,
                    tuple(item.path for item in restoring.outcomes if item.status == "inflight" and item.started),
                    tuple(item.path for item in restoring.outcomes if item.status == "restored"),
                )
            )
        return _restore_parked(request, check_only)

    monkeypatch.setattr(store, "save", save)
    owner: AutomationOwner = AutomationOwner(
        service,
        store,
        instance_id="first",
        recycler=lambda: nullcontext(recycle),
        restorer=lambda: nullcontext(restore),
    )
    thread: threading.Thread = _serving(owner)
    try:
        _delete(owner, "set-01", "delete-1")
        assert _await(lambda: len(seen) == 2 and not owner._deleting)
        assert seen == [
            ("01.pl.txt", ("ready/01.pl.txt",), ()),
            ("01.txt", ("ready/01.txt",), ("ready/01.pl.txt",)),
        ]
        assert len(saves) == 4
        assert set(store.load().pending_deletions[-1].recycled) == {"ready/01.pl.txt", "ready/01.txt"}
        seen.clear()
        saves.clear()
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).ok
        assert _await(lambda: (tmp_path / "ready/01.txt").is_file() and not owner._deleting)
        assert seen == [
            ("01.pl.txt", ("ready/01.pl.txt",), ()),
            ("01.txt", ("ready/01.txt",), ("ready/01.pl.txt",)),
        ]
        assert len(saves) == 5
        restored: DeletionRestore | None = store.load().pending_deletions[-1].restore
        assert restored is not None
        assert restored.completed
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_changes_of_a_set_being_recycled_wait_for_its_settlement_before_an_inventory(tmp_path: Path) -> None:
    service, store, state = _completed_library(tmp_path)
    operation: PendingDeletion = PendingDeletion(
        "delete",
        "set-01",
        "now",
        (("ready/01.txt", 1, 2),),
        identities=(("ready/01.txt", 3, 4),),
        instance_id=_INSTANCE,
    )
    store.save(replace(state, pending_deletions=(operation,)))
    owner: AutomationOwner = _owner(service, store)
    try:
        owner._deleting[operation.operation_id] = operation.set_id
        owner.files_changed(DirectoryChange(paths=(tmp_path / "ready/01.txt",)))
        owner._inspect_changes()
        assert not owner._inspecting
        assert owner._changed_paths == {tmp_path / "ready/01.txt"}
        while not owner._queue.empty():
            owner._queue.get_nowait()
        owner._active_io += 1
        owner._settle_deletion(operation.operation_id, None)
        assert owner._changed_paths == {tmp_path / "ready/01.txt"}
        assert not owner._queue.empty()
        owner.files_changed(DirectoryChange(paths=(tmp_path / "ready/01.pl.txt",)))
        owner._inspect_changes()
        assert owner._inspecting
        assert not owner._changed_paths
    finally:
        owner._pool.shutdown(wait=True)
        service.close()


def test_a_failure_after_a_saved_result_never_counts_a_recycled_file_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, store, _state = _completed_library(tmp_path)
    parked: Path = tmp_path / ".bin"
    parked.mkdir()
    failed: list[bool] = []

    def recycle(path: Path, _identity: tuple[int, int, int, int]) -> RecycleResult:
        target: Path = parked / path.name
        path.rename(target)
        return RecycleResult("recycled", "recycle_completed", str(target))

    owner: AutomationOwner = AutomationOwner(service, store, instance_id="first", recycler=lambda: nullcontext(recycle))
    begin: Callable[..., tuple[LibraryFileIdentity, bool] | DeletionStop] = owner._begin_deletion_file

    def failing_begin(*args: object) -> tuple[LibraryFileIdentity, bool] | DeletionStop:
        admitted: tuple[LibraryFileIdentity, bool] | DeletionStop = begin(*args)
        if args[-1] is not None and not failed:
            failed.append(True)
            raise ValueError
        return admitted

    monkeypatch.setattr(owner, "_begin_deletion_file", failing_begin)
    thread: threading.Thread = _serving(owner)
    try:
        _delete(owner, "set-01", "delete-1")
        assert _await(lambda: not owner._deleting)
        operation: PendingDeletion = store.load().pending_deletions[-1]
        assert failed
        assert len(operation.recycled) == len(set(operation.recycled))
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_a_library_file_reached_through_a_junction_has_no_identity(tmp_path: Path) -> None:
    root: Path = tmp_path / "workspace"
    outside: Path = tmp_path / "outside"
    outside.mkdir()
    root.mkdir()
    (outside / "01.txt").write_text("source", encoding="utf-8")
    _junction(root / "ready", outside)
    assert file_identity(outside.parent, "outside/01.txt") is not None
    assert file_identity(root, "ready/01.txt") is None


def test_a_library_name_with_a_drive_colon_has_no_identity(tmp_path: Path) -> None:
    root: Path = tmp_path / "workspace"
    (root / "ready").mkdir(parents=True)
    (root / "ready" / "01.txt").write_text("source", encoding="utf-8")
    assert file_identity(root, "ready/01.txt") is not None
    assert file_identity(root, f"ready/{tmp_path.drive}01.txt") is None
    assert file_identity(root, f"ready/{tmp_path.drive}{root / 'ready' / '01.txt'}") is None


def test_restored_set_is_listed_in_the_snapshot_that_ends_restoring(tmp_path: Path) -> None:
    service, store, _state = _completed_library(tmp_path)
    recycled: list[str] = []
    frames: list[Mapping[str, object]] = []
    recycle: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(tmp_path / ".bin", recycled)

    def broadcast(frame: Mapping[str, object], terminal: bool) -> None:
        del terminal
        payload: object = frame.get("payload")
        if frame.get("event") == "state_changed" and isinstance(payload, Mapping):
            frames.append(payload)

    owner: AutomationOwner = AutomationOwner(
        service,
        store,
        instance_id="first",
        recycler=lambda: nullcontext(recycle),
        restorer=lambda: nullcontext(_restore_parked),
        broadcast=broadcast,
    )
    thread: threading.Thread = _serving(owner)
    try:
        _delete(owner, "set-01", "delete-1")
        assert _await(lambda: len(recycled) == 2 and not owner._deleting)
        frames.clear()
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).ok
        assert _await(lambda: not owner._deleting)
        deletions: list[Mapping[str, object]] = [
            cast("Mapping[str, object]", item) for frame in frames for item in cast("list[object]", frame["deletions"])
        ]
        assert any(item["restoring"] for item in deletions)
        settled: Mapping[str, object] = next(
            frame
            for frame in frames
            if any(cast("Mapping[str, object]", item)["restored"] for item in cast("list[object]", frame["deletions"]))
        )
        listed: list[object] = [
            cast("Mapping[str, object]", item)["set_id"] for item in cast("list[object]", settled["library"])
        ]
        assert listed == ["set-01"]
        assert not any(
            cast("Mapping[str, object]", item)["restoring"] for item in cast("list[object]", settled["deletions"])
        )
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def _failed_row(owner: AutomationOwner, group_id: str, command_id: str) -> dict[str, object] | None:
    response: ControlResponse = owner.handle(_request("status", command_id=command_id))
    materials: list[dict[str, object]] = cast("list[dict[str, object]]", response.result["materials"])
    return next(
        (item for item in materials if item.get("group_id") == group_id and item.get("reason") == "processing_failed"),
        None,
    )


def _inspected(owner: AutomationOwner, group_id: str) -> InspectedSourceGroup | None:
    library: InspectedWorkspace | None = owner._library
    groups: tuple[InspectedSourceGroup, ...] = () if library is None else library.groups
    return next((group for group in groups if group.group_id == group_id), None)


def _failed_group(owner: AutomationOwner, group_id: str, *changed: Path) -> None:
    owner.files_changed(DirectoryChange(paths=changed))
    assert _await(lambda: owner._on_owner(lambda: _inspected(owner, group_id) is not None))
    group: InspectedSourceGroup | None = owner._on_owner(lambda: _inspected(owner, group_id))
    assert group is not None
    failed: ProcessingRequest = _failed_request(group, RequestState.FAILED)
    assert owner._on_owner(lambda: owner._save(replace(owner.state, requests=(failed,))))


def _parking(parked: Path, recycled: list[str]) -> Callable[[Path, tuple[int, int, int, int]], RecycleResult]:
    parked.mkdir()

    def recycle(path: Path, identity: tuple[int, int, int, int]) -> RecycleResult:
        del identity
        recycled.append(path.name)
        target: Path = parked / path.name
        path.rename(target)
        return RecycleResult("recycled", "recycle_completed", str(target))

    return recycle


def _restore_parked(request: RestoreRequest, check_only: bool) -> RecycleResult:
    path: Path = request.workspace / request.path
    if path.exists():
        return RecycleResult("restored", "restore_completed")
    if check_only:
        return RecycleResult("ready", "restore_ready")
    assert request.receipt is not None
    Path(request.receipt).rename(path)
    return RecycleResult("restored", "restore_completed")


def _delete(owner: AutomationOwner, set_id: str, command_id: str, batch: str | None = None) -> DeletionPreview:
    preview: DeletionPreview = decode_view(
        DeletionPreview, owner.handle(_request("deletion_preview", {"set_id": set_id})).result
    )
    started: ControlResponse = owner.handle(
        _request(
            "deletion_start",
            {"set_id": set_id, "preview_id": preview.preview_id} | ({} if batch is None else {DELETION_BATCH: batch}),
            command_id=command_id,
            instance_id="first",
        )
    )
    assert started.ok
    return preview


def _delete_all(owner: AutomationOwner, root: Path, stems: tuple[str, ...], batch: str | None) -> None:
    for stem in stems:
        _delete(owner, f"set-{stem}", f"delete-{stem}", batch)
        gone: Path = root / f"ready/{stem}.txt"
        assert _await(lambda: not owner._deleting and not gone.exists())  # noqa: B023


def _present(root: Path) -> list[str]:
    return sorted(path.name for path in (root / "ready").glob("*.txt") if ".pl." not in path.name)


def test_one_ctrl_z_restores_every_set_of_the_last_del_and_the_next_one_the_del_before(tmp_path: Path) -> None:
    service, store, _original = _completed_library(tmp_path, ("01", "02", "03"))
    recycle: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(tmp_path / ".bin", [])
    owner: AutomationOwner = AutomationOwner(
        service,
        store,
        instance_id="first",
        recycler=lambda: nullcontext(recycle),
        restorer=lambda: nullcontext(_restore_parked),
    )
    thread: threading.Thread = _serving(owner)
    try:
        _delete_all(owner, tmp_path, ("01",), None)
        _delete_all(owner, tmp_path, ("02", "03"), "season")
        last: str = owner.state.pending_deletions[-1].operation_id
        status: list[dict[str, object]] = cast(
            "list[dict[str, object]]", owner.handle(_request("status")).result["deletions"]
        )
        assert [item["batch"] for item in status] == [status[0]["operation_id"], "season", "season"]
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).result == {"operation_id": last}
        assert _await(lambda: _present(tmp_path) == ["02.txt", "03.txt"] and not owner._deleting)
        assert owner.handle(_request("deletion_undo", command_id="undo-2")).ok
        assert _await(lambda: _present(tmp_path) == ["01.txt", "02.txt", "03.txt"] and not owner._deleting)
        assert owner.handle(_request("deletion_undo", command_id="undo-3")).reason == "restore_nothing"
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_ctrl_z_restores_what_a_partly_failed_del_sent_out_and_retries_only_its_unrestored_set(
    tmp_path: Path,
) -> None:
    service, store, _original = _completed_library(tmp_path, ("01", "02", "03"))
    parking: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(tmp_path / ".bin", [])
    blocked: list[str] = ["ready/03.txt"]

    def recycle(path: Path, identity: tuple[int, int, int, int]) -> RecycleResult:
        if path.name.startswith("02"):
            return RecycleResult("refused", "recycle_refused")
        return parking(path, identity)

    def restore(request: RestoreRequest, check_only: bool) -> RecycleResult:
        if request.path in blocked:
            return RecycleResult("refused", "restore_destination_occupied")
        return _restore_parked(request, check_only)

    owner: AutomationOwner = AutomationOwner(
        service,
        store,
        instance_id="first",
        recycler=lambda: nullcontext(recycle),
        restorer=lambda: nullcontext(restore),
    )
    thread: threading.Thread = _serving(owner)
    try:
        _delete(owner, "set-02", "delete-02", "season")
        assert _await(lambda: not owner._deleting and bool(owner.state.pending_deletions[-1].outcomes))
        _delete_all(owner, tmp_path, ("01", "03"), "season")
        assert _present(tmp_path) == ["02.txt"]
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).ok
        assert _await(lambda: _present(tmp_path) == ["01.txt", "02.txt"] and not owner._deleting)
        blocked.clear()
        assert owner.handle(_request("deletion_undo", command_id="undo-2")).ok
        assert _await(lambda: _present(tmp_path) == ["01.txt", "02.txt", "03.txt"] and not owner._deleting)
        assert owner.handle(_request("deletion_undo", command_id="undo-3")).reason == "restore_nothing"
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_after_a_restart_one_ctrl_z_restores_the_whole_last_del_and_nothing_older(tmp_path: Path) -> None:
    service, store, _original = _completed_library(tmp_path, ("01", "02", "03"))
    recycle: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(tmp_path / ".bin", [])
    owner: AutomationOwner = AutomationOwner(service, store, instance_id="first", recycler=lambda: nullcontext(recycle))
    thread: threading.Thread = _serving(owner)
    try:
        _delete_all(owner, tmp_path, ("01",), None)
        _delete_all(owner, tmp_path, ("02", "03"), "season")
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
    owner = AutomationOwner(service, store, instance_id="second", restorer=lambda: nullcontext(_restore_parked))
    thread = _serving(owner)
    try:
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).ok
        assert _await(lambda: _present(tmp_path) == ["02.txt", "03.txt"] and not owner._deleting)
        assert [item.set_id for item in store.load().pending_deletions] == ["set-02", "set-03"]
        assert owner.handle(_request("deletion_undo", command_id="undo-2")).reason == "restore_nothing"
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_a_deletion_batch_must_be_text(tmp_path: Path) -> None:
    service, store, _original = _completed_library(tmp_path)
    owner: AutomationOwner = AutomationOwner(
        service, store, instance_id="first", recycler=lambda: nullcontext(_parking(tmp_path / ".bin", []))
    )
    thread: threading.Thread = _serving(owner)
    try:
        preview: DeletionPreview = decode_view(
            DeletionPreview, owner.handle(_request("deletion_preview", {"set_id": "set-01"})).result
        )
        refused: ControlResponse = owner.handle(
            _request(
                "deletion_start",
                {"set_id": "set-01", "preview_id": preview.preview_id, DELETION_BATCH: ""},
                instance_id="first",
            )
        )
        assert not refused.ok
        assert owner.state.pending_deletions == ()
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_a_failed_workspace_episode_is_recycled_and_restored_like_a_library_set(tmp_path: Path) -> None:
    service, store, _state = _completed_library(tmp_path)
    source: Path = tmp_path / "02.txt"
    source.write_text("source", encoding="utf-8")
    group_id: str = create_group_id(Path(), "02")
    recycled: list[str] = []
    recycle: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(tmp_path / ".bin", recycled)
    owner: AutomationOwner = AutomationOwner(
        service,
        store,
        instance_id="first",
        recycler=lambda: nullcontext(recycle),
        restorer=lambda: nullcontext(_restore_parked),
    )
    thread: threading.Thread = _serving(owner)
    try:
        _failed_group(owner, group_id, source)
        row: dict[str, object] | None = _failed_row(owner, group_id, "status-1")
        assert row is not None
        assert row["set_id"] == unrecorded_set_id(group_id)
        preview: DeletionPreview = _delete(owner, str(row["set_id"]), "delete-1")
        assert [item.path for item in preview.files] == ["02.txt"]
        assert _await(lambda: not source.exists() and not owner._deleting)
        assert recycled == ["02.txt"]
        assert _await(lambda: _failed_row(owner, group_id, "status-2") is None)
        assert owner.handle(_request("deletion_undo", command_id="undo-library")).reason == "restore_nothing"
        assert owner.handle(_request("deletion_undo", {"processing": True}, command_id="undo-1")).ok
        assert _await(lambda: source.is_file() and not owner._deleting)
        assert source.read_text(encoding="utf-8") == "source"
        assert _await(lambda: _failed_row(owner, group_id, "status-3") is not None)
        again: ControlResponse = owner.handle(_request("deletion_undo", {"processing": True}, command_id="undo-2"))
        assert again.reason == "undo_nothing"
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_del_on_a_failed_return_of_a_ready_episode_recycles_only_the_returned_file(tmp_path: Path) -> None:
    service, store, state = _completed_library(tmp_path)
    root_id: str = create_group_id(Path(), "01")
    record: ReadyGroup = replace(state.ready_groups[0], set_id=root_id)
    store.save(replace(state, ready_groups=(record,)))
    again: Path = tmp_path / "01.txt"
    again.write_text("again", encoding="utf-8")
    recycled: list[str] = []
    recycle: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(tmp_path / ".bin", recycled)
    owner: AutomationOwner = AutomationOwner(service, store, instance_id="first", recycler=lambda: nullcontext(recycle))
    thread: threading.Thread = _serving(owner)
    try:
        _failed_group(owner, root_id, tmp_path / "ready/01.txt", again)
        row: dict[str, object] | None = _failed_row(owner, root_id, "status-1")
        assert row is not None
        assert row["set_id"] == unrecorded_set_id(root_id)
        preview: DeletionPreview = _delete(owner, str(row["set_id"]), "delete-1")
        assert [item.path for item in preview.files] == ["01.txt"]
        assert _await(lambda: not again.exists() and not owner._deleting)
        assert recycled == ["01.txt"]
        assert (tmp_path / "ready/01.txt").is_file()
        assert (tmp_path / "ready/01.pl.txt").is_file()
        assert owner.handle(_request("library_open", {"set_id": root_id})).ok
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_a_failed_episode_inside_the_library_offers_no_unrecorded_scope(tmp_path: Path) -> None:
    service, store, state = _completed_library(tmp_path)
    record: ReadyGroup = state.ready_groups[0]
    other: Path = tmp_path / "02.txt"
    other.write_text("source", encoding="utf-8")
    owner: AutomationOwner = AutomationOwner(service, store, instance_id="first")
    thread: threading.Thread = _serving(owner)
    try:
        _failed_group(owner, record.group_id, tmp_path / "ready/01.txt", other)
        row: dict[str, object] | None = _failed_row(owner, record.group_id, "status-1")
        assert row is not None
        assert "set_id" not in row
        refused: ControlResponse = owner.handle(
            _request("deletion_preview", {"set_id": unrecorded_set_id(record.group_id)})
        )
        assert refused.reason == "library_set_missing"
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_a_failed_workspace_episode_held_by_its_torrent_is_refused(tmp_path: Path) -> None:
    service, store, state = _completed_library(tmp_path)
    source: Path = tmp_path / "02.txt"
    source.write_text("source", encoding="utf-8")
    group_id: str = create_group_id(Path(), "02")
    owned: AcquisitionConfirmation = AcquisitionConfirmation(
        "download", "hash", "", ("02.txt",), AcquisitionState.COMPLETE, RequestOrigin.USER, None, None, "now"
    )
    store.save(replace(state, acquisitions=(owned,)))
    owner: AutomationOwner = AutomationOwner(service, store, instance_id="first")
    thread: threading.Thread = _serving(owner)
    try:
        _failed_group(owner, group_id, source)
        refused: ControlResponse = owner.handle(_request("deletion_preview", {"set_id": unrecorded_set_id(group_id)}))
        assert refused.reason == "library_source_held"
        assert source.is_file()
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


@pytest.mark.parametrize("again", [False, True])
def test_a_recycled_deletion_reports_a_set_whose_files_came_back_changed(tmp_path: Path, again: bool) -> None:
    service, store, state = _completed_library(tmp_path)
    identity: LibraryFileIdentity | None = file_identity(tmp_path, "ready/01.txt")
    assert identity is not None
    old: PendingDeletion = PendingDeletion(
        "old",
        "set-01",
        "then",
        (("ready/01.txt", identity.size, identity.modified_ns - int(again)),),
        recycled=("ready/01.txt",),
        identities=(("ready/01.txt", identity.device, identity.inode),),
        outcomes=(DeletionOutcome("ready/01.txt", DeletionStatus.RECYCLED, "recycle_completed", "receipt"),),
    )
    (tmp_path / "ready/01.pl.txt").unlink()
    store.save(replace(state, pending_deletions=(old,)))
    owner: AutomationOwner = AutomationOwner(service, store, instance_id="first")
    thread: threading.Thread = _serving(owner)
    try:
        owner.handle(_request("library_refresh"))
        status: ControlResponse = owner.handle(_request("status", command_id="status-1"))
        deletion: Mapping[str, object] = cast("list[Mapping[str, object]]", status.result["deletions"])[0]
        assert deletion["returned"] is again
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_a_ready_set_without_a_record_opens_deletes_and_comes_back_with_ctrl_z(tmp_path: Path) -> None:
    service, store, _state = _completed_library(tmp_path)
    (tmp_path / "ready/02.mkv").write_text("video", encoding="utf-8")
    (tmp_path / "ready/02.eac3").write_text("narration", encoding="utf-8")
    set_id: str = create_group_id(Path("ready"), "02")
    recycled: list[str] = []
    recycle: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(tmp_path / ".bin", recycled)
    owner: AutomationOwner = AutomationOwner(
        service,
        store,
        instance_id="first",
        recycler=lambda: nullcontext(recycle),
        restorer=lambda: nullcontext(_restore_parked),
    )
    thread: threading.Thread = _serving(owner)
    try:
        assert set_id in {item.set_id for item in _read_ready_sets(owner)}
        assert owner.handle(_request("library_open", {"set_id": set_id})).result == {"path": "ready/02.mkv"}
        assert owner.handle(_request("library_open", {"set_id": set_id, "playback": False})).result == {
            "path": "ready/02.eac3"
        }
        _delete(owner, set_id, "delete-1")
        assert _await(lambda: not (tmp_path / "ready/02.mkv").exists() and not owner._deleting)
        assert sorted(recycled) == ["02.eac3", "02.mkv"]
        assert set_id not in {item.set_id for item in _read_ready_sets(owner)}
        status: ControlResponse = owner.handle(_request("status", command_id="status-1"))
        deletion: Mapping[str, object] = cast("list[Mapping[str, object]]", status.result["deletions"])[-1]
        assert (deletion["name"], deletion["unrecorded"]) == ("02", False)
        assert owner.handle(_request("deletion_undo", command_id="undo-1")).ok
        assert _await(lambda: (tmp_path / "ready/02.mkv").is_file() and not owner._deleting)
        assert set_id in {item.set_id for item in _read_ready_sets(owner)}
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def test_a_recorded_set_moved_into_a_ready_subfolder_opens_and_deletes_at_its_new_place(tmp_path: Path) -> None:
    service, store, _state = _completed_library(tmp_path)
    moved: Path = tmp_path / "ready/Nowy folder"
    moved.mkdir()
    for name in ("01.txt", "01.pl.txt"):
        (tmp_path / "ready" / name).rename(moved / name)
    recycled: list[str] = []
    recycle: Callable[[Path, tuple[int, int, int, int]], RecycleResult] = _parking(tmp_path / ".bin", recycled)
    owner: AutomationOwner = AutomationOwner(service, store, instance_id="first", recycler=lambda: nullcontext(recycle))
    thread: threading.Thread = _serving(owner)
    try:
        assert [(item.set_id, item.main_result, item.available) for item in _read_ready_sets(owner)] == [
            ("set-01", "ready/Nowy folder/01.pl.txt", True)
        ]
        assert owner.handle(_request("library_open", {"set_id": "set-01"})).result == {
            "path": "ready/Nowy folder/01.pl.txt"
        }
        preview: DeletionPreview = _delete(owner, "set-01", "delete-1")
        assert sorted(item.path for item in preview.files) == [
            "ready/Nowy folder/01.pl.txt",
            "ready/Nowy folder/01.txt",
        ]
        assert _await(lambda: not (moved / "01.txt").exists() and not owner._deleting)
        assert sorted(recycled) == ["01.pl.txt", "01.txt"]
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


@pytest.mark.integration
def test_a_moved_set_being_deleted_protects_the_group_at_its_new_place(tmp_path: Path) -> None:
    service, store, state = _completed_library(tmp_path)
    moved: Path = tmp_path / "ready/Nowy folder"
    moved.mkdir()
    for name in ("01.txt", "01.pl.txt"):
        (tmp_path / "ready" / name).rename(moved / name)
    owner: AutomationOwner = _owner(service, store)
    try:
        owner._project_ready(discover_groups(tmp_path).groups)
        owner._deleting["delete-1"] = "set-01"
        deleting: set[str] = owner._deleting_groups()
    finally:
        service.close()
    assert [(item.set_id, item.group_id) for item in owner._ready_library] == [
        ("set-01", create_group_id(Path("ready/Nowy folder"), "01"))
    ]
    assert {state.ready_groups[0].group_id, create_group_id(Path("ready/Nowy folder"), "01")} <= deleting
