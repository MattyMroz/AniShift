from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from conftest import HANG_GUARD_S
from test_automation import _MOMENT, _await, _request
from test_library_undo import _parking, _restore_parked
from test_notification import _attention, _Narration, narration  # noqa: F401
from test_selective_lifecycle import _ENTRY, _until
from test_subscription_scenarios import (
    _FIRST,
    _FOURTH,
    _SECOND,
    _check,
    _command,
    _download,
    _failed,
    _following,
    _idle,
    _order,
    _published,
    _reaches,
    _record,
    _root_files,
    _running,
    _stage,
    _started,
    _status,
    _stream,
    _target,
    _transfer,
    _World,
    world,  # noqa: F401
)

from anishift.application import automation as automation_module
from anishift.application.acquisition_staging import SetPublication, publish_set
from anishift.application.artifacts import create_group_id
from anishift.application.automation import AutomationOwner
from anishift.application.control import (
    DELETION_BATCH,
    AcquisitionState,
    CommandReceipt,
    DeletionOutcome,
    DeletionStatus,
    EpisodePublication,
    PendingDeletion,
    ProcessingRequest,
    PublishedFile,
    RequestState,
    WatchState,
    planned_retry,
)
from anishift.application.control_views import DeletionPreview, decode_view
from anishift.application.episode_commands import EpisodeReason
from anishift.application.episode_selection import EpisodeKey
from anishift.application.inspection import InspectedSourceGroup
from anishift.application.intents import RequestOrigin
from anishift.application.library import unrecorded_set_id
from anishift.application.owner_actions import OwnerAction, latest_action
from anishift.application.selection import GroupReadiness, ReadinessReason
from anishift.application.subscription_targets import OWNER_CANCELLED, TargetState
from anishift.errors import ErrorCode
from anishift.platform.directory_watch import DirectoryChange
from anishift.platform.local_control import ControlResponse
from anishift.platform.recycle_worker import RECYCLE_HELD, RecycleResult
from anishift.services.torrents import TorrentFile


def _binned(owner: AutomationOwner, root: Path) -> list[str]:
    recycled: list[str] = []
    recycle = _parking(root / ".bin", recycled)
    owner._recycler = lambda: nullcontext(recycle)
    owner._restorer = lambda: nullcontext(_restore_parked)
    return recycled


def _materials(owner: AutomationOwner) -> list[Mapping[str, object]]:
    result: Mapping[str, object] = owner.handle(_request("status", command_id="status")).result
    return cast("list[Mapping[str, object]]", result["materials"])


def _cancel(owner: AutomationOwner, info_hash: str, batch: str) -> None:
    _command(owner, "transfer", f"command-{batch}", info_hash=info_hash, action="cancel", deletion_batch=batch)


def _undo(owner: AutomationOwner, command_id: str, *, processing: bool = True) -> ControlResponse:
    return owner.handle(_request("deletion_undo", {"processing": processing}, command_id=command_id))


def _delete(owner: AutomationOwner, set_id: str, batch: str) -> None:
    preview: DeletionPreview = decode_view(
        DeletionPreview,
        owner.handle(_request("deletion_preview", {"set_id": set_id}, command_id=f"preview-{batch}")).result,
    )
    payload: dict[str, object] = {"set_id": set_id, "preview_id": preview.preview_id, DELETION_BATCH: batch}
    assert owner.handle(_request("deletion_start", payload, command_id=f"start-{batch}")).ok


@pytest.mark.parametrize("restart", [False, True], ids=["running", "restarted"])
def test_an_episode_the_owner_cancelled_waits_for_an_explicit_order_while_others_go_on(
    world: _World,  # noqa: F811
    restart: bool,
) -> None:
    world.season.offered = {3: (_stream(_FIRST), _stream(_SECOND, seeders=5)), 4: (_stream(_FOURTH, 4),)}
    with _running(world, _following()) as owner:
        _reaches(owner, TargetState.ATTEMPTING)
        _stage(world, owner, _FIRST)
        _cancel(owner, _FIRST, "del")
        _until(lambda: _target(owner).reason == OWNER_CANCELLED)
        assert not [key for key in owner.state.notified if key[0].startswith("subscription:")]
        if not restart:
            _held(world, owner)
    if restart:
        with _running(world) as owner:
            _held(world, owner)


def _held(world: _World, owner: AutomationOwner) -> None:  # noqa: F811
    _check(owner, "asked")
    world.clock.now += timedelta(days=8).total_seconds()
    _check(owner, "later")
    _reaches(owner, TargetState.ATTEMPTING, 4)
    assert (_target(owner).state, _target(owner).reason) == (TargetState.DUE, OWNER_CANCELLED)
    assert [item.info_hash for item in owner.state.acquisitions] == [_FIRST, _FOURTH]
    status: dict[str, object] = _status(owner, 3)
    assert (status["state"], status["reason"]) == ("not_ordered", EpisodeReason.SUBSCRIPTION_CANCELLED)
    _order(owner, 3, "again")
    _reaches(owner, TargetState.MANUAL)
    assert _target(owner).reason is None


def test_a_followed_episode_ordered_by_hand_and_cancelled_is_not_taken_by_its_subscription(
    world: _World,  # noqa: F811
) -> None:
    world.season.offered[3] = ()
    with _running(world, _following()) as owner:
        _until(lambda: bool(owner.state.subscriptions[0].targets))
        _idle(owner)
        world.season.offered[3] = (_stream(_FIRST), _stream(_SECOND, seeders=5))
        _order(owner, 3, "by-hand")
        _reaches(owner, TargetState.MANUAL)
        _started(world, _FIRST)
        _cancel(owner, _FIRST, "del")
        _until(lambda: _target(owner).reason == OWNER_CANCELLED)
        _check(owner, "asked")
        assert _target(owner).state is TargetState.DUE
        assert [item.info_hash for item in owner.state.acquisitions] == [_FIRST]


def test_a_cancelled_download_sends_only_its_own_staged_files_to_the_bin(
    world: _World,  # noqa: F811
) -> None:
    world.season.offered[1] = (_stream(_FOURTH, 1, name="Neko to Ryuu - 01.mkv"),)
    with _running(world, _following()) as owner:
        recycled: list[str] = _binned(owner, world.root)
        _reaches(owner, TargetState.ATTEMPTING)
        _stage(world, owner, _FIRST)
        operation: Path = world.root / "tmp/.acquisition" / _transfer(owner, _FIRST).operation_id
        (operation / "data/extra.!qB").write_bytes(b"part")
        other: Path = world.root / "tmp/.acquisition/other/data/kept.mkv"
        other.parent.mkdir(parents=True)
        other.write_bytes(b"other")
        _cancel(owner, _FIRST, "del")
        _until(lambda: not operation.exists())
        assert "extra.!qB" in recycled
        assert len(recycled) == len(set(recycled)) > 1
        assert other.read_bytes() == b"other"


def test_an_ordered_episode_not_sent_yet_has_a_row_and_one_del_ends_it(
    world: _World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(AutomationOwner, "_send_selective", lambda self, service, item: None)
    with _running(world, _following()) as owner:
        _reaches(owner, TargetState.ATTEMPTING)
        row: Mapping[str, object] = _materials(owner)[0]
        assert (row["stage"], row["acquisition_state"], row["info_hash"]) == ("download", "admitted", _FIRST)
        _cancel(owner, _FIRST, "del")
        assert _target(owner).reason == OWNER_CANCELLED
        assert _materials(owner) == []


def test_a_failed_order_keeps_its_row_until_it_is_ordered_again_or_dismissed(
    world: _World,  # noqa: F811
) -> None:
    world.season.offered[1] = (_stream(_FOURTH, 1, name="Neko to Ryuu - 01.mkv"),)
    world.season.offered[3] = ()
    with _running(world, _following(_record(targets=()))) as owner:
        recycled: list[str] = _binned(owner, world.root)
        _order(owner, 1, "d-1")
        _started(world, _FOURTH, 1, listing=(TorrentFile(0, "Neko to Ryuu - 01.mkv", 400, 0.0, 1),))
        _idle(owner)
        _fail_transfer(world, owner, _FOURTH)
        row: Mapping[str, object] = _materials(owner)[0]
        assert (row["acquisition_state"], row["reason"]) == ("failed", EpisodeReason.TRANSFER_FAILED)
        _command(owner, "episode_reorder", "p-1", admission_id=row["admission_id"])
        _until(lambda: [item["acquisition_state"] for item in _materials(owner)] == ["accepted"])
        _idle(owner)
        _fail_transfer(world, owner, _FOURTH)
        left: Path = world.root / "tmp/.acquisition" / _transfer(owner, _FOURTH).operation_id / "data/left.mkv"
        left.parent.mkdir(parents=True, exist_ok=True)
        left.write_bytes(b"left")
        _cancel(owner, _FOURTH, "del")
        assert _materials(owner) == []
        _until(lambda: recycled == ["left.mkv"])
        assert _status(owner, 1)["state"] == "not_ordered"


def _fail_transfer(world: _World, owner: AutomationOwner, info_hash: str) -> None:  # noqa: F811
    def fail() -> bool:
        world.network.tracked.pop(info_hash)
        return owner._replace_acquisition(replace(_transfer(owner, info_hash), state=AcquisitionState.FAILED))

    assert owner._on_owner(fail)


def test_a_published_episode_waiting_for_auto_is_deleted_and_comes_back_without_a_new_download(
    world: _World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(AutomationOwner, "_start_automatic", lambda self, group, preset: None)
    with _running(world, _following()) as owner:
        _binned(owner, world.root)
        _reaches(owner, TargetState.ATTEMPTING)
        _download(world, owner, _FIRST)
        _reaches(owner, TargetState.SATISFIED)
        _until(lambda: any(item.get("set_id") for item in _materials(owner)))
        row: Mapping[str, object] = next(item for item in _materials(owner) if item.get("set_id"))
        files: set[Path] = {item for item in world.root.iterdir() if item.suffix in {".mkv", ".ass"}}
        assert (row["stage"], row["handed_off"], bool(files)) == ("waiting", True, True)
        _delete(owner, str(row["set_id"]), "del")
        _until(lambda: not owner._deleting and not any(file.exists() for file in files))
        assert not any(item.get("set_id") for item in _materials(owner))
        _check(owner, "asked")
        assert _target(owner).state is TargetState.SATISFIED
        assert _undo(owner, "undo").ok
        _until(lambda: not owner._deleting and all(file.exists() for file in files))
        assert [item.info_hash for item in owner.state.acquisitions] == [_FIRST]


def test_an_episode_whose_files_cannot_be_saved_is_cancelled_with_its_staged_files(
    world: _World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def full(*_args: object) -> None:
        raise OSError(28, "No space left")

    monkeypatch.setattr(automation_module, "publish_set", full)
    monkeypatch.setattr(AutomationOwner, "_step_delays", lambda self: ())
    with _running(world, _following()) as owner:
        recycled: list[str] = _binned(owner, world.root)
        _reaches(owner, TargetState.ATTEMPTING)
        _download(world, owner, _FIRST)
        _until(lambda: [item["reason"] for item in _materials(owner)] == [EpisodeReason.PUBLICATION_FAILED])
        assert _materials(owner)[0]["handed_off"] is False
        _cancel(owner, _FIRST, "del")
        _until(lambda: _target(owner).reason == OWNER_CANCELLED)
        _until(lambda: not (world.root / "tmp/.acquisition" / _transfer(owner, _FIRST).operation_id).exists())
        assert _materials(owner) == []
        assert recycled


@pytest.mark.parametrize("panel", [False, True], ids=["alone", "panel"])
def test_a_cancellation_that_comes_while_the_whole_set_is_published_leaves_a_ready_episode_del_can_remove(
    world: _World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    panel: bool,
) -> None:
    messages: list[str] = _published(monkeypatch)
    monkeypatch.setattr(AutomationOwner, "_start_automatic", lambda self, group, preset: None)
    world.season.offered[1] = (_stream(_FOURTH, 1, name="Neko to Ryuu - 01.mkv"),)
    pressed: list[bool] = []
    with _running(world, _following()) as owner:
        recycled: list[str] = _binned(owner, world.root)

        def publish(root: Path, private: Path, files: Sequence[PublishedFile]) -> SetPublication:
            outcome: SetPublication = publish_set(root, private, files)
            if not pressed:
                pressed.append(True)
                _cancel(owner, _FIRST, "del")
            return outcome

        monkeypatch.setattr(automation_module, "publish_set", publish)
        if panel:
            owner._on_owner(lambda: owner._panels.add("panel"))
        _reaches(owner, TargetState.ATTEMPTING)
        _download(world, owner, _FIRST)
        _until(_failed(owner, _FIRST))
        _reaches(owner, TargetState.SATISFIED)
        files: set[str] = _root_files(world)
        assert files
        assert not files & set(recycled)
        assert _transfer(owner, _FIRST).assignments[0].handed_off
        _until(lambda: any(item.get("set_id") for item in _materials(owner)))
        row: Mapping[str, object] = next(item for item in _materials(owner) if item.get("set_id"))
        assert (row["stage"], row["handed_off"], row["reason"]) == ("waiting", True, "preparing")
        assert _status(owner, 3)["state"] == "downloaded"
        key: EpisodeKey = EpisodeKey(_ENTRY, 3)
        assert owner._on_owner(lambda: owner._attempt_previous("a", key)) == (False, None)
        assert [item for item in messages if "już gotowy" in item] == ([] if panel else [messages[-1]])
        answer: ControlResponse = _undo(owner, "undo")
        assert (answer.ok, answer.result["ordered"], answer.result["problem"]) == (True, 0, "episode_ready")
        _delete(owner, str(row["set_id"]), "file")
        _until(lambda: not owner._deleting and not _root_files(world))


def _half_published(root: Path, private: Path, files: Sequence[PublishedFile]) -> SetPublication:
    if not (root / files[0].name).exists():
        os.link(private / str(files[0].index), root / files[0].name)
    raise OSError(5, "The disk failed")


@pytest.mark.parametrize("held", [False, True], ids=["free", "held"])
def test_a_half_published_set_of_a_cancelled_episode_goes_to_the_bin_or_keeps_a_row_and_never_starts(
    world: _World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    held: bool,
) -> None:
    messages: list[str] = _published(monkeypatch)
    monkeypatch.setattr("anishift.application.deletions.HELD_RETRY_DELAYS_S", (0.01,))
    world.season.offered[1] = (_stream(_FOURTH, 1, name="Neko to Ryuu - 01.mkv"),)
    monkeypatch.setattr(automation_module, "publish_set", _half_published)
    with _running(world, _following()) as owner:
        recycled: list[str] = _binned(owner, world.root)
        recycle = _parking(world.root / ".parked", recycled)

        def selective(path: Path, identity: tuple[int, int, int, int]) -> RecycleResult:
            if held and path.parent == world.root:
                return RecycleResult("refused", RECYCLE_HELD)
            return recycle(path, identity)

        owner._recycler = lambda: nullcontext(selective)
        _reaches(owner, TargetState.ATTEMPTING)
        _download(world, owner, _FIRST)
        _until(lambda: len(_root_files(world)) == 1)
        _cancel(owner, _FIRST, "del")
        _until(_failed(owner, _FIRST))
        _until(lambda: not (world.root / "tmp/.acquisition" / _transfer(owner, _FIRST).operation_id).exists())
        _idle(owner)
        owner.files_changed(DirectoryChange(reconcile=True, reason="overflow"))
        if not held:
            _until(lambda: not _root_files(world))
            assert _materials(owner) == []
            assert not [item for item in messages if "po anulowaniu" in item]
            return
        _until(lambda: [item["reason"] for item in _materials(owner)] == [EpisodeReason.CANCELLED_LEFT])
        assert len([item for item in messages if "po anulowaniu" in item]) == 1
        assert owner.state.requests == ()
        assert _origin(owner, world.root / next(iter(_root_files(world)))) is None
        owner._recycler = lambda: nullcontext(recycle)
        _delete(owner, str(_materials(owner)[0]["set_id"]), "file")
        _until(lambda: not owner._deleting and not _root_files(world))
        _until(lambda: _materials(owner) == [])


def _origin(owner: AutomationOwner, path: Path) -> RequestOrigin | None:
    def found() -> InspectedSourceGroup | None:
        groups: tuple[InspectedSourceGroup, ...] = () if owner._library is None else owner._library.groups
        return next((group for group in groups if group.source.stem == path.stem), None)

    _until(lambda: owner._on_owner(found) is not None)
    group: InspectedSourceGroup | None = owner._on_owner(found)
    assert group is not None
    return owner._on_owner(lambda: owner._file_origin(group))


def test_the_owners_own_file_under_the_name_of_a_cancelled_publication_is_theirs(
    world: _World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world.season.offered[1] = (_stream(_FOURTH, 1, name="Neko to Ryuu - 01.mkv"),)
    monkeypatch.setattr(automation_module, "publish_set", _half_published)
    with _running(world, _following()) as owner:
        _binned(owner, world.root)
        _reaches(owner, TargetState.ATTEMPTING)
        _download(world, owner, _FIRST)
        _until(lambda: len(_root_files(world)) == 1)
        own: Path = world.root / next(iter(_root_files(world)))
        _cancel(owner, _FIRST, "del")
        _until(_failed(owner, _FIRST))
        _until(lambda: not owner._recycling and not _root_files(world))
        own.write_bytes(b"the owner's own file")
        owner.files_changed(DirectoryChange(paths=(own,)))
        assert _origin(owner, own) is not None
        assert EpisodeReason.CANCELLED_LEFT not in [item["reason"] for item in _materials(owner)]
        assert own.read_bytes() == b"the owner's own file"


def test_a_whole_set_left_by_a_resident_that_died_before_recording_it_is_recycled_with_its_cancellation(
    world: _World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(AutomationOwner, "_settle_publication", lambda self, *_: None)
    with _running(world, _following()) as owner:
        _binned(owner, world.root)
        _reaches(owner, TargetState.ATTEMPTING)
        _download(world, owner, _FIRST)
        _until(lambda: bool(_root_files(world)))
        publication: EpisodePublication | None = _transfer(owner, _FIRST).assignments[0].publication
        assert publication is not None
        assert not publication.handed_off
        _cancel(owner, _FIRST, "del")
        _until(_failed(owner, _FIRST))
        _until(lambda: not _root_files(world))
        assert _materials(owner) == []


def test_ctrl_z_orders_only_what_the_cancellation_ended_and_never_an_older_failure_of_the_same_pack(
    world: _World,  # noqa: F811
) -> None:
    world.season.offered[1] = (_stream(_FOURTH, 1, name="Neko to Ryuu - 01.mkv"),)
    world.season.offered[3] = ()
    with _running(world, _following(_record(targets=()))) as owner:
        _binned(owner, world.root)
        _order(owner, 1, "d-1")
        _started(world, _FOURTH, 1, listing=(TorrentFile(0, "Neko to Ryuu - 01.mkv", 400, 0.0, 1),))
        _idle(owner)
        _fail_transfer(world, owner, _FOURTH)
        failed: str = _transfer(owner, _FOURTH).operation_id
        _add_live_twin(owner, _FOURTH)
        _cancel(owner, _FOURTH, "del")
        _until(lambda: _undo_ended(owner, _FOURTH))
        answer: ControlResponse = _undo(owner, "undo")
        assert (answer.ok, answer.result["ordered"], answer.result["problem"]) == (True, 1, "")
        ordered = owner.state.acquisitions[-1].assignments
        assert [item.choice.number for item in ordered] == [2]
        assert owner.state.acquisitions[0].operation_id == failed


def _add_live_twin(owner: AutomationOwner, info_hash: str) -> None:
    item = _transfer(owner, info_hash)
    row = item.assignments[0]
    live = replace(
        item,
        operation_id="live-twin",
        state=AcquisitionState.ADMITTED,
        assignments=(replace(row, admission_id="live-2", choice=replace(row.choice, number=2)),),
    )
    state: WatchState = owner.state
    assert owner._on_owner(lambda: owner._save(replace(state, acquisitions=(*state.acquisitions, live))))


def _undo_ended(owner: AutomationOwner, info_hash: str) -> bool:
    return all(
        item.requested_action == "cancel" and item.state is AcquisitionState.FAILED
        for item in owner.state.acquisitions
        if item.info_hash == info_hash
    )


def test_ctrl_z_after_a_dismissed_failure_says_it_had_failed_before(
    world: _World,  # noqa: F811
) -> None:
    world.season.offered[1] = (_stream(_FOURTH, 1, name="Neko to Ryuu - 01.mkv"),)
    world.season.offered[3] = ()
    with _running(world, _following(_record(targets=()))) as owner:
        _order(owner, 1, "d-1")
        _started(world, _FOURTH, 1, listing=(TorrentFile(0, "Neko to Ryuu - 01.mkv", 400, 0.0, 1),))
        _idle(owner)
        _fail_transfer(world, owner, _FOURTH)
        _cancel(owner, _FOURTH, "del")
        answer: ControlResponse = _undo(owner, "undo")
        assert (answer.ok, answer.result["ordered"], answer.result["problem"]) == (True, 0, "order_failed_before")
        assert len(owner.state.acquisitions) == 1


@pytest.mark.parametrize(
    ("changes", "shown"),
    [
        ({"requested_action": "cancel", "action_id": "long-ago"}, False),
        ({"problem": automation_module._SEND_UNCONFIRMED}, True),
        ({}, True),
    ],
    ids=["closed", "never-received", "failed"],
)
def test_only_a_manual_failure_nobody_closed_has_a_row(
    world: _World,  # noqa: F811
    changes: dict[str, str],
    shown: bool,
) -> None:
    world.season.offered[1] = (_stream(_FOURTH, 1, name="Neko to Ryuu - 01.mkv"),)
    world.season.offered[3] = ()
    with _running(world, _following(_record(targets=()))) as owner:
        _order(owner, 1, "d-1")
        _started(world, _FOURTH, 1, listing=(TorrentFile(0, "Neko to Ryuu - 01.mkv", 400, 0.0, 1),))
        _idle(owner)

        def end() -> bool:
            world.network.tracked.pop(_FOURTH)
            ended = replace(_transfer(owner, _FOURTH), state=AcquisitionState.FAILED, **changes)  # type: ignore[arg-type]
            return owner._replace_acquisition(ended)

        assert owner._on_owner(end)
        assert [item["acquisition_state"] for item in _materials(owner)] == (["failed"] if shown else [])


def test_ctrl_z_orders_the_cancelled_release_again_once_the_cancellation_has_ended(
    world: _World,  # noqa: F811
) -> None:
    with _running(world, _following()) as owner:
        _reaches(owner, TargetState.ATTEMPTING)
        _started(world, _FIRST)
        world.network.blocked = (_FIRST, "cancel")
        _cancel(owner, _FIRST, "del")
        assert world.network.entered.wait(HANG_GUARD_S)
        assert _undo(owner, "early").reason == "undo_cancelling"
        world.network.release.set()
        _until(_failed(owner, _FIRST))
        world.network.tracked.pop(_FIRST)
        answer: ControlResponse = _undo(owner, "undo")
        assert (answer.ok, answer.result["ordered"], answer.result["problem"]) == (True, 1, "")
        _until(lambda: _transfer(owner, _FIRST).state is AcquisitionState.ACCEPTED)
        assert _target(owner).state is TargetState.MANUAL
        assert _undo(owner, "nothing-left").reason == "undo_nothing"


def test_ctrl_z_names_why_a_cancellation_stays_and_only_the_next_one_goes_further_back(
    world: _World,  # noqa: F811
) -> None:
    world.season.offered[3] = (_stream(_FIRST), _stream(_SECOND, seeders=5))
    with _running(world, _following()) as owner:
        _reaches(owner, TargetState.ATTEMPTING)
        _started(world, _FIRST)
        _cancel(owner, _FIRST, "del")
        _until(_failed(owner, _FIRST))
        _order(owner, 3, "again")
        _reaches(owner, TargetState.MANUAL)
        answer: ControlResponse = _undo(owner, "undo")
        assert (answer.ok, answer.result["ordered"], answer.result["problem"]) == (True, 0, "episode_admitted")
        assert _undo(owner, "next").reason == "undo_nothing"


def test_ctrl_z_takes_back_the_newest_of_a_deletion_and_a_cancellation_then_the_older_one(
    world: _World,  # noqa: F811
) -> None:
    loose: Path = world.root / "Loose.txt"
    loose.write_text("text", encoding="utf-8")
    set_id: str = unrecorded_set_id(create_group_id(Path(), "Loose"))
    with _running(world, _following()) as owner:
        _binned(owner, world.root)
        owner.files_changed(DirectoryChange(paths=(loose,)))
        _until(lambda: owner._library is not None and len(owner._library.groups) == 1)
        _reaches(owner, TargetState.ATTEMPTING)
        _started(world, _FIRST)
        _delete(owner, set_id, "first")
        _until(lambda: not owner._deleting and not loose.exists())
        _cancel(owner, _FIRST, "second")
        _until(_failed(owner, _FIRST))
        assert _undo(owner, "undo-1").result["ordered"] == 1
        assert not loose.exists()
        assert _undo(owner, "undo-2").ok
        _until(lambda: not owner._deleting and loose.exists())


def test_ctrl_z_waits_for_a_newer_deletion_instead_of_taking_back_an_older_cancellation(
    world: _World,  # noqa: F811
) -> None:
    loose: Path = world.root / "Loose.txt"
    loose.write_text("text", encoding="utf-8")
    with _running(world, _following()) as owner:
        _binned(owner, world.root)
        owner.files_changed(DirectoryChange(paths=(loose,)))
        _until(lambda: owner._library is not None and len(owner._library.groups) == 1)
        _reaches(owner, TargetState.ATTEMPTING)
        _started(world, _FIRST)
        _cancel(owner, _FIRST, "first")
        _until(_failed(owner, _FIRST))
        running: PendingDeletion = PendingDeletion(
            "recycle-running",
            unrecorded_set_id(create_group_id(Path(), "Loose")),
            "now",
            (("Loose.txt", 1, 2),),
            identities=(("Loose.txt", 3, 4),),
            instance_id=owner.instance_id,
        )

        def start() -> None:
            owner._deleting[running.operation_id] = running.set_id
            receipt: CommandReceipt = CommandReceipt("start", _MOMENT.isoformat(), {"operation_id": "recycle-running"})
            assert owner._save(
                replace(
                    owner.state,
                    pending_deletions=(running,),
                    command_receipts=(*owner.state.command_receipts, receipt),
                )
            )

        owner._on_owner(start)
        assert _undo(owner, "undo").reason == "library_deleting"
        owner._on_owner(owner._deleting.clear)


def test_a_mixed_del_is_one_ctrl_z_for_its_files_and_its_cancelled_downloads(
    world: _World,  # noqa: F811
) -> None:
    loose: Path = world.root / "Loose.txt"
    loose.write_text("text", encoding="utf-8")
    with _running(world, _following()) as owner:
        _binned(owner, world.root)
        owner.files_changed(DirectoryChange(paths=(loose,)))
        _until(lambda: owner._library is not None and len(owner._library.groups) == 1)
        _reaches(owner, TargetState.ATTEMPTING)
        _started(world, _FIRST)
        _delete(owner, unrecorded_set_id(create_group_id(Path(), "Loose")), "one")
        _cancel(owner, _FIRST, "one")
        _until(lambda: not owner._deleting and not loose.exists() and _failed(owner, _FIRST)())
        answer: ControlResponse = _undo(owner, "undo")
        assert (answer.ok, answer.result["ordered"]) == (True, 1)
        _until(lambda: not owner._deleting and loose.exists())
        assert _undo(owner, "again").reason == "undo_nothing"


def _receipt(command_id: str, moment: datetime, **outcome: str | int | bool | None) -> CommandReceipt:
    return CommandReceipt(command_id, moment.isoformat(), outcome)


def test_only_the_last_cancellation_before_the_start_of_the_resident_is_taken_back() -> None:
    early: datetime = _MOMENT - timedelta(days=1)
    state: WatchState = WatchState(
        command_receipts=(
            _receipt("old", early, action="cancel", deletion_batch="old"),
            _receipt("last", early, action="cancel", deletion_batch="last"),
            _receipt("auto", early, action="cancel"),
        )
    )
    action: OwnerAction | None = latest_action(state, processing=True, since=_MOMENT, kept="last")
    assert action is not None
    assert (action.batch, [item.command_id for item in action.cancels]) == ("last", ["last"])
    undone: WatchState = replace(
        state, command_receipts=(*state.command_receipts, _receipt("undo", _MOMENT, undone_batch="last"))
    )
    assert latest_action(undone, processing=True, since=_MOMENT, kept="last") is None
    assert latest_action(state, processing=False, since=_MOMENT, kept="last") is None


def test_each_tab_takes_back_only_its_own_deletions() -> None:
    def sent(operation_id: str, set_id: str) -> PendingDeletion:
        return PendingDeletion(
            operation_id,
            set_id,
            "now",
            (("01.txt", 1, 2),),
            recycled=("01.txt",),
            identities=(("01.txt", 3, 4),),
            outcomes=(DeletionOutcome("01.txt", DeletionStatus.RECYCLED, "ok", "receipt"),),
        )

    library: PendingDeletion = sent("library", "set-01")
    loose: PendingDeletion = sent("loose", unrecorded_set_id("group"))
    state: WatchState = WatchState(pending_deletions=(library, loose))
    actions: list[OwnerAction | None] = [
        latest_action(state, processing=processing, since=_MOMENT, kept=None) for processing in (False, True)
    ]
    assert [item.deletions for item in actions if item is not None] == [(library,), (loose,)]


def test_ctrl_z_after_a_cancelled_run_names_the_groups_to_retry(
    narration: Callable[..., _Narration],  # noqa: F811
) -> None:
    work: _Narration = narration(ErrorCode.TTS_RATE_LIMITED)
    with work.running() as (owner, _frames):
        request: ProcessingRequest = work.failed(owner, 1)
        _command(owner, "cancel", "cancel", run_id=request.request_id, deletion_batch="del")
        assert owner.state.requests[0].state is RequestState.CANCELLED
        answer: ControlResponse = _undo(owner, "undo")
        assert answer.ok
        assert json.loads(str(answer.result["retry_groups"])) == list(request.group_ids)


def test_a_planned_repeat_of_a_deleted_material_brings_nothing_back_and_reports_nothing(
    narration: Callable[..., _Narration],  # noqa: F811
) -> None:
    work: _Narration = narration(ErrorCode.TTS_RATE_LIMITED)
    with work.running() as (owner, frames):
        request: ProcessingRequest = work.failed(owner, 1)
        _binned(owner, work.root)
        _delete(owner, unrecorded_set_id(request.group_ids[0]), "del")
        assert _await(lambda: not owner._deleting and not work.book.exists())
        told: int = len(_attention(frames))
        work.pass_time(owner, 10)
        assert _await(lambda: planned_retry(owner.state.requests[0]) is None)
        assert (work.spoken, len(_attention(frames)), list(work.book.parent.iterdir())) == (1, told, [])


def test_a_material_the_panel_shows_for_a_check_can_be_deleted(
    world: _World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    missing: GroupReadiness = GroupReadiness(False, ReadinessReason.SUBTITLE_SOURCE_MISSING)
    monkeypatch.setattr(automation_module, "resolve_readiness", lambda group: missing)
    book: Path = world.root / "translate/Book.txt"
    book.parent.mkdir()
    book.write_text("text", encoding="utf-8")
    with _running(world, WatchState()) as owner:
        recycled: list[str] = _binned(owner, world.root)
        owner.files_changed(DirectoryChange(reconcile=True, reason="startup"))
        _until(lambda: any(item.get("attention") for item in _materials(owner)))
        row: Mapping[str, object] = _materials(owner)[0]
        assert row["reason"] == "subtitle_source_missing"
        _delete(owner, str(row["set_id"]), "del")
        _until(lambda: not owner._deleting)
        assert recycled == ["Book.txt"]
        assert _materials(owner) == []
