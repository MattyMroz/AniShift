from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from conftest import HANG_GUARD_S
from test_automation import _await, _real_service, _request, _serving
from test_subscription_scenarios import _published

from anishift.application.acquisition_staging import file_stamp
from anishift.application.artifacts import create_group_id
from anishift.application.automation import AutomationOwner
from anishift.application.control import (
    DELETION_BATCH,
    AcquisitionConfirmation,
    AcquisitionState,
    AutomationPolicy,
    DeletionStatus,
    FileStamp,
    PendingDeletion,
    WatchState,
)
from anishift.application.control_views import DeletionPreview, decode_view
from anishift.application.deletions import recycle_staging
from anishift.application.intents import RequestOrigin
from anishift.application.service import AppService
from anishift.application.watch_state import WatchStateStore
from anishift.platform.directory_watch import DirectoryChange, DirectoryWatch
from anishift.platform.local_control import ControlResponse
from anishift.platform.recycle_worker import RECYCLE_HELD, RecycleResult

_MOMENT: str = "2026-12-23T00:00:00+00:00"

type _Identity = tuple[int, int, int, int]
type _After = Callable[[Path], None]


def _episode(directory: Path, stem: str) -> tuple[Path, ...]:
    directory.mkdir(parents=True, exist_ok=True)
    files: tuple[Path, ...] = tuple(
        directory / f"{stem}{suffix}" for suffix in (".txt", ".pl.txt", ".displayed.pl.ass")
    )
    for file in files:
        file.write_text(file.name, encoding="utf-8")
    return files


def _bin(root: Path, after: _After = lambda _path: None, delay_s: float = 0.0) -> Callable[..., RecycleResult]:
    trash: Path = root / ".bin"
    trash.mkdir(exist_ok=True)

    def recycle(path: Path, identity: _Identity) -> RecycleResult:
        status = path.stat()
        assert identity == (status.st_size, status.st_mtime_ns, status.st_dev, status.st_ino)
        time.sleep(delay_s)
        target: Path = trash / f"{path.parent.name}-{path.name}"
        try:
            path.rename(target)
        except PermissionError:
            return RecycleResult("refused", RECYCLE_HELD)
        after(path)
        return RecycleResult("recycled", "recycle_completed", str(target))

    return recycle


@contextmanager
def _owned(
    root: Path, recycle: Callable[..., RecycleResult], state: WatchState | None = None
) -> Iterator[AutomationOwner]:
    (root / "ready").mkdir(exist_ok=True)
    service: AppService = _real_service(root)
    store: WatchStateStore = WatchStateStore(root / "state.json")
    store.save(state or WatchState(policy=AutomationPolicy(auto_enabled=False)))
    owner: AutomationOwner = AutomationOwner(service, store, instance_id="first", recycler=lambda: nullcontext(recycle))
    thread: threading.Thread = _serving(owner)
    try:
        yield owner
    finally:
        owner.request_shutdown()
        thread.join(HANG_GUARD_S)
        service.close()


def _transfer(name: str, state: AcquisitionState, *files: str) -> AcquisitionConfirmation:
    return AcquisitionConfirmation(name, name, "", files, state, RequestOrigin.USER, None, None, _MOMENT)


def _record(owner: AutomationOwner, transfer: AcquisitionConfirmation) -> None:
    assert owner._on_owner(lambda: owner._save(replace(owner.state, acquisitions=(transfer,))))


def _start(owner: AutomationOwner, set_id: str, session: str = "panel", batch: str = "batch") -> ControlResponse:
    previewed: ControlResponse = owner.handle(
        _request("deletion_preview", {"set_id": set_id}, session_id=session, command_id=f"preview-{set_id}")
    )
    if not previewed.ok:
        return previewed
    preview: DeletionPreview = decode_view(DeletionPreview, previewed.result)
    return owner.handle(
        _request(
            "deletion_start",
            {"set_id": set_id, "preview_id": preview.preview_id, DELETION_BATCH: batch},
            session_id=session,
            command_id=f"start-{set_id}",
            instance_id="first",
        )
    )


def _entries(owner: AutomationOwner) -> list[Mapping[str, object]]:
    result: Mapping[str, object] = owner.handle(_request("status", command_id="status")).result
    return cast("list[Mapping[str, object]]", result["deletions"])


def _folder_events(owners: list[AutomationOwner]) -> _After:
    def report(path: Path) -> None:
        owners[0].files_changed(DirectoryChange(paths=(path,)))
        owners[0].files_changed(DirectoryChange(paths=(path.parent,), modified_paths=(path.parent,)))

    return report


def test_del_in_a_series_folder_recycles_every_file_though_each_one_changes_the_folder(tmp_path: Path) -> None:
    files: tuple[Path, ...] = _episode(tmp_path / "ready/Series", "01")
    owners: list[AutomationOwner] = []
    with _owned(tmp_path, _bin(tmp_path, _folder_events(owners))) as owner:
        owners.append(owner)
        assert _start(owner, create_group_id(Path("ready/Series"), "01")).ok
        assert _await(lambda: not owner._deleting)
        assert not any(file.exists() for file in files)
        assert len(owner.state.pending_deletions[-1].recycled) == 3


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Native directory notifications need Windows")
def test_del_in_a_series_folder_recycles_every_file_under_the_real_folder_watch(tmp_path: Path) -> None:
    files: tuple[Path, ...] = _episode(tmp_path / "ready/Series", "01")
    with _owned(tmp_path, _bin(tmp_path, lambda _path: time.sleep(0.2))) as owner:
        watch: DirectoryWatch = DirectoryWatch(tmp_path, owner.files_changed)
        try:
            assert _start(owner, create_group_id(Path("ready/Series"), "01")).ok
            assert _await(lambda: not owner._deleting)
            assert not any(file.exists() for file in files)
        finally:
            watch.close()


def test_a_full_folder_review_during_a_deletion_does_not_stop_it(tmp_path: Path) -> None:
    files: tuple[Path, ...] = _episode(tmp_path / "ready", "01")
    owners: list[AutomationOwner] = []

    def review(_path: Path) -> None:
        owners[0].files_changed(DirectoryChange(reconcile=True, reason="overflow"))

    with _owned(tmp_path, _bin(tmp_path, review)) as owner:
        owners.append(owner)
        assert _start(owner, create_group_id(Path("ready"), "01")).ok
        assert _await(lambda: not owner._deleting)
        assert not any(file.exists() for file in files)


def test_a_full_folder_review_between_preview_and_start_keeps_an_unchanged_scope_accepted(tmp_path: Path) -> None:
    _episode(tmp_path / "ready", "01")
    set_id: str = create_group_id(Path("ready"), "01")
    with _owned(tmp_path, _bin(tmp_path)) as owner:
        preview: DeletionPreview = decode_view(
            DeletionPreview, owner.handle(_request("deletion_preview", {"set_id": set_id})).result
        )
        owner.files_changed(DirectoryChange(reconcile=True, reason="overflow"))
        started: ControlResponse = owner.handle(
            _request(
                "deletion_start",
                {"set_id": set_id, "preview_id": preview.preview_id},
                command_id="start",
                instance_id="first",
            )
        )
        assert started.ok, started.reason


def test_another_download_moving_on_during_a_deletion_does_not_stop_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files: tuple[Path, ...] = _episode(tmp_path / "ready", "01")
    with _owned(tmp_path, _bin(tmp_path)) as owner:
        reads: list[int] = []

        def moving(acquisitions: tuple[AcquisitionConfirmation, ...]) -> frozenset[str]:
            del acquisitions
            reads.append(len(reads))
            other: AcquisitionConfirmation = _transfer(
                f"other-{len(reads)}", AcquisitionState.UNCERTAIN, "ready/other.mkv"
            )
            _record(owner, other)
            return frozenset()

        monkeypatch.setattr(owner, "_read_released", moving)
        started: ControlResponse = _start(owner, create_group_id(Path("ready"), "01"))
        assert started.ok, started.reason
        assert _await(lambda: not owner._deleting)
        assert not any(file.exists() for file in files)
        assert len(reads) >= 5


def test_commands_are_answered_while_a_slow_bin_holds_every_running_deletion(tmp_path: Path) -> None:
    release: threading.Event = threading.Event()
    stems: tuple[str, ...] = tuple(f"{index:02}" for index in range(1, 11))
    for stem in stems:
        _episode(tmp_path / "ready", stem)
    answers: list[ControlResponse] = []
    recycle: Callable[..., RecycleResult] = _bin(tmp_path)

    def held(path: Path, identity: _Identity) -> RecycleResult:
        assert release.wait(HANG_GUARD_S)
        return recycle(path, identity)

    with _owned(tmp_path, held) as owner:

        def press() -> None:
            answers.extend(_start(owner, create_group_id(Path("ready"), stem), stem) for stem in stems)

        pressing: threading.Thread = threading.Thread(target=press)
        pressing.start()
        try:
            pressing.join(HANG_GUARD_S)
            assert [answer.ok for answer in answers] == [True] * len(stems)
        finally:
            release.set()
            pressing.join(HANG_GUARD_S)
        assert _await(lambda: not owner._deleting)
        assert not list((tmp_path / "ready").iterdir())


@pytest.mark.parametrize("folder", ["ready", "ready/Series"])
def test_fast_repeated_del_recycles_every_set_while_downloads_and_the_folder_keep_changing(
    tmp_path: Path, folder: str
) -> None:
    stems: tuple[str, ...] = tuple(f"{index:02}" for index in range(1, 13))
    for stem in stems:
        _episode(tmp_path / folder, stem)
    stopped: threading.Event = threading.Event()
    owners: list[AutomationOwner] = []
    with _owned(tmp_path, _bin(tmp_path, _folder_events(owners), 0.01)) as owner:
        owners.append(owner)

        def churn() -> None:
            turn: int = 0
            while not stopped.wait(0.002):
                turn += 1
                other: AcquisitionConfirmation = _transfer(
                    f"other-{turn}", AcquisitionState.UNCERTAIN, "ready/other.mkv"
                )
                _record(owner, other)
                if turn % 5 == 0:
                    owner.files_changed(DirectoryChange(reconcile=True, reason="overflow"))

        background: threading.Thread = threading.Thread(target=churn)
        background.start()
        answers: dict[str, ControlResponse] = {}

        def press(stem: str) -> None:
            answers[stem] = _start(owner, create_group_id(Path(folder), stem), stem, stem)

        presses: list[threading.Thread] = [threading.Thread(target=press, args=(stem,)) for stem in stems]
        try:
            for thread in presses:
                thread.start()
            for thread in presses:
                thread.join(HANG_GUARD_S)
            assert {stem: answer.reason for stem, answer in answers.items()} == dict.fromkeys(stems, "")
            assert _await(lambda: not owner._deleting)
        finally:
            stopped.set()
            background.join(HANG_GUARD_S)
        assert [(item["problem"], item["remaining"]) for item in _entries(owner)] == [(None, 0)] * len(stems)
        assert not list((tmp_path / folder).iterdir())


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("member", "library_scope_changed"),
        ("content", "library_scope_changed"),
        ("moved", "library_scope_changed"),
        ("torrent", "library_source_held"),
        ("writer", "library_source_busy"),
    ],
)
def test_a_change_of_the_deleted_set_stops_it_with_a_logged_reason_and_the_files_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str, reason: str
) -> None:
    _displayed, _product, source = sorted(_episode(tmp_path / "ready", "01"))
    owners: list[AutomationOwner] = []
    logged: list[tuple[str, dict[str, object]]] = []

    def interfere(path: Path) -> None:
        if path == source:
            return
        owner: AutomationOwner = owners[0]
        if change == "member":
            (tmp_path / "ready/01.spoken.pl.srt").write_text("new", encoding="utf-8")
        elif change == "content":
            source.write_text("another content", encoding="utf-8")
        elif change == "moved":
            source.rename(tmp_path / ".parked")
            (tmp_path / ".parked").rename(source)
            owner.files_changed(DirectoryChange(paths=(source,)))
        elif change == "writer":
            monkeypatch.setattr("anishift.application.automation.source_is_available", lambda _path: False)
        else:
            held: AcquisitionConfirmation = _transfer("held", AcquisitionState.UNCERTAIN, "ready/01.txt")
            _record(owner, held)

    monkeypatch.setattr("anishift.application.automation.HELD_RETRY_DELAYS_S", (0.01,))
    monkeypatch.setattr(
        "anishift.application.automation.logger.warning",
        lambda message, **fields: logged.append((message, fields)),
    )
    with _owned(tmp_path, _bin(tmp_path, interfere)) as owner:
        owners.append(owner)
        assert _start(owner, create_group_id(Path("ready"), "01")).ok
        assert _await(lambda: not owner._deleting)
        assert source.exists()
        entry: Mapping[str, object] = _entries(owner)[-1]
        assert (entry["problem"], entry["remaining"], entry["total"]) == (reason, 2, 3)
        assert ("Set recycling stopped", {"reason": reason, "left": 2, "files": 3}) in logged


@pytest.mark.parametrize("outcome", ["refused", "uncertain"])
def test_a_bin_answer_other_than_recycled_is_the_reason_of_the_stop_and_is_never_repeated(
    tmp_path: Path, outcome: str
) -> None:
    _episode(tmp_path / "ready", "01")
    calls: list[str] = []

    def recycle(path: Path, _identity: _Identity) -> RecycleResult:
        calls.append(path.name)
        return RecycleResult("refused" if outcome == "refused" else "uncertain", "recycle_timeout")

    with _owned(tmp_path, recycle) as owner:
        assert _start(owner, create_group_id(Path("ready"), "01")).ok
        assert _await(lambda: not owner._deleting)
        entry: Mapping[str, object] = _entries(owner)[-1]
        assert (entry["problem"], entry["remaining"]) == ("recycle_timeout", 3)
        assert len(calls) == 1
        operation: PendingDeletion = owner.state.pending_deletions[-1]
        assert operation.outcomes[-1].status is DeletionStatus(outcome)


@pytest.mark.parametrize("released", [True, False])
def test_a_file_another_program_holds_is_waited_for_and_named_when_it_stays_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, released: bool
) -> None:
    files: tuple[Path, ...] = _episode(tmp_path / "ready", "01")
    recycle: Callable[..., RecycleResult] = _bin(tmp_path)
    asked: list[str] = []

    def held(path: Path, identity: _Identity) -> RecycleResult:
        asked.append(path.name)
        if path.name == "01.txt" and (not released or asked.count("01.txt") < 3):
            return RecycleResult("refused", RECYCLE_HELD)
        return recycle(path, identity)

    monkeypatch.setattr("anishift.application.automation.HELD_RETRY_DELAYS_S", (0.01, 0.01, 0.01))
    with _owned(tmp_path, held) as owner:
        assert _start(owner, create_group_id(Path("ready"), "01")).ok
        assert _await(lambda: not owner._deleting)
        entry: Mapping[str, object] = _entries(owner)[-1]
        assert asked.count("01.txt") == (3 if released else 4)
        assert [file.exists() for file in files] == ([False] * 3 if released else [True, True, False])
        assert (entry["problem"], entry["remaining"]) == ((None, 0) if released else (RECYCLE_HELD, 2))


@pytest.mark.parametrize(
    ("stems", "panel", "expected"),
    [
        (("01",), False, ["01: nie usunięto 3 z 3 plików"]),
        (("01", "02", "03"), False, ["Nie usunięto wszystkich plików 3 pozycji"]),
        (("01",), True, []),
    ],
    ids=["one", "many", "panel"],
)
def test_deletions_that_stop_without_a_panel_are_told_in_one_notification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stems: tuple[str, ...], panel: bool, expected: list[str]
) -> None:
    messages: list[str] = _published(monkeypatch)
    release: threading.Event = threading.Event()
    for stem in stems:
        _episode(tmp_path / "ready", stem)

    def refuse(_path: Path, _identity: _Identity) -> RecycleResult:
        assert release.wait(HANG_GUARD_S)
        return RecycleResult("refused", "recycle_refused")

    with _owned(tmp_path, refuse) as owner:
        if panel:
            owner._on_owner(lambda: owner._panels.add("panel"))
        for stem in stems:
            assert _start(owner, create_group_id(Path("ready"), stem), stem, stem).ok
        release.set()
        assert _await(lambda: not owner._deleting)
        assert owner._on_owner(lambda: list(messages)) == expected


@pytest.mark.parametrize("swapped", [False, True], ids=["ours", "swapped"])
def test_a_published_name_is_recycled_only_while_it_holds_our_copy_however_long_it_was_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, swapped: bool
) -> None:
    monkeypatch.setattr("anishift.application.deletions.HELD_RETRY_DELAYS_S", (0.0, 0.0))
    target: Path = tmp_path / "episode.mkv"
    target.write_bytes(b"ours")
    stamp: FileStamp | None = file_stamp(target)
    assert stamp is not None
    asked: list[_Identity] = []

    def recycle(path: Path, identity: _Identity) -> RecycleResult:
        asked.append(identity)
        if len(asked) == 1:
            if swapped:
                path.rename(tmp_path / "moved.mkv")
                path.write_bytes(b"the owner's own file")
            return RecycleResult("refused", RECYCLE_HELD)
        path.unlink()
        return RecycleResult("recycled", "recycle_completed")

    left: int = recycle_staging(
        tmp_path, "one", {target.name: stamp}, lambda: nullcontext(recycle), lambda _delay: False
    )
    assert left == 0
    assert asked == ([stamp] if swapped else [stamp, stamp])
    assert [path.read_bytes() for path in tmp_path.glob("episode.mkv")] == (
        [b"the owner's own file"] if swapped else []
    )


def test_a_finished_deletion_reports_no_problem(tmp_path: Path) -> None:
    _episode(tmp_path / "ready", "01")
    with _owned(tmp_path, _bin(tmp_path)) as owner:
        assert _start(owner, create_group_id(Path("ready"), "01")).ok
        assert _await(lambda: not owner._deleting)
        entry: Mapping[str, object] = _entries(owner)[-1]
        assert (entry["problem"], entry["remaining"]) == (None, 0)
