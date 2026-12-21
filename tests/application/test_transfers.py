from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from loguru import logger as loguru_logger

import anishift.application.transfers as transfers_module
from anishift.application.acquisition import AcquisitionService
from anishift.application.control import AcquisitionConfirmation, AcquisitionState
from anishift.application.intents import RequestOrigin
from anishift.application.transfers import INSPECTION_FAILED, TransferInspector, flat_layout
from anishift.errors import ErrorCode, ErrorContext
from anishift.platform.directory_watch import source_is_available
from anishift.services.torrents import TorrentFile, TorrentInfo
from anishift.services.torrents.errors import TorrentClientError


class _Acquisition(AcquisitionService):
    def __init__(self, root: Path) -> None:
        self.info: TorrentInfo | None = TorrentInfo("Episode", "abc", 1.0, "stoppedUP", str(root), 0, 4)
        self.entries: tuple[TorrentFile, ...] = (TorrentFile(0, "Episode.mkv", 4, 1.0, 1),)
        self.info_calls: int = 0
        self.file_calls: int = 0
        self.resumed: list[frozenset[str]] = []
        self.raises: Exception | None = None

    def resume_unconfirmed(self, hashes: frozenset[str]) -> None:
        self.resumed.append(hashes)

    def transfers(self) -> tuple[TorrentInfo, ...]:
        self.info_calls += 1
        return (self.info,) if self.info is not None else ()

    def transfer_files(self, info_hash: str) -> tuple[TorrentFile, ...]:
        assert info_hash == "abc"
        self.file_calls += 1
        if self.raises is not None:
            raise self.raises
        return self.entries


def _confirmation() -> AcquisitionConfirmation:
    return AcquisitionConfirmation(
        "op-1", "abc", "", (), AcquisitionState.ACCEPTED, RequestOrigin.USER, "sub-1", "9", "old"
    )


@pytest.mark.parametrize("interruption", ["pausedDL", "checkingDL", "resume"])
def test_stall_time_excludes_pauses_checks_and_sleep(tmp_path: Path, interruption: str) -> None:
    now: list[float] = [0.0]
    acquisition: _Acquisition = _Acquisition(tmp_path)
    assert acquisition.info is not None
    acquisition.info = replace(acquisition.info, progress=0.5, completed=2, state="downloading", amount_left=2)
    inspector: TransferInspector = TransferInspector(acquisition, tmp_path, clock=lambda: now[0])
    inspector.inspect((_confirmation(),), stall_after_s=60)
    now[0] = 30
    inspector.inspect((_confirmation(),), stall_after_s=60)
    if interruption == "resume":
        inspector.reset_clock()
    else:
        acquisition.info = replace(acquisition.info, state=interruption)
        inspector.inspect((_confirmation(),), stall_after_s=60)
    now[0] += 3600
    acquisition.info = replace(acquisition.info, state="downloading")
    inspector.inspect((_confirmation(),), stall_after_s=60)
    assert not inspector.stalled
    now[0] += 30
    inspector.inspect((_confirmation(),), stall_after_s=60)
    assert inspector.stalled == frozenset({"abc"})
    acquisition.info = replace(acquisition.info, progress=0.75, completed=3)
    inspector.inspect((_confirmation(),), stall_after_s=60)
    assert not inspector.stalled


class _TwoTransfers(_Acquisition):
    def transfers(self) -> tuple[TorrentInfo, ...]:
        assert self.info is not None
        return (self.info, replace(self.info, info_hash="def", state="downloading"))

    def transfer_files(self, info_hash: str) -> tuple[TorrentFile, ...]:
        return self.entries


@pytest.mark.parametrize("polled", [(), ("def",)])
def test_a_held_transfer_keeps_its_idle_time_through_a_pause_and_stalls_after_the_rest(
    tmp_path: Path, polled: tuple[str, ...]
) -> None:
    now: list[float] = [0.0]
    acquisition: _TwoTransfers = _TwoTransfers(tmp_path)
    assert acquisition.info is not None
    acquisition.info = replace(acquisition.info, progress=0.5, completed=2, state="downloading", amount_left=2)
    inspector: TransferInspector = TransferInspector(acquisition, tmp_path, clock=lambda: now[0])
    manual: tuple[AcquisitionConfirmation, ...] = tuple(
        replace(_confirmation(), operation_id=f"op-{key}", info_hash=key) for key in polled
    )
    inspector.inspect((_confirmation(), *manual), stall_after_s=600)
    now[0] = 540
    inspector.inspect((_confirmation(), *manual), stall_after_s=600)
    for _ in range(3):
        now[0] += 400
        inspector.inspect(manual, stall_after_s=600, held=frozenset({"abc"}))
    inspector.reset_clock()
    inspector.inspect((_confirmation(), *manual), stall_after_s=600)
    now[0] += 59
    inspector.inspect((_confirmation(), *manual), stall_after_s=600)
    assert "abc" not in inspector.stalled
    now[0] += 1
    inspector.inspect((_confirmation(), *manual), stall_after_s=600)
    assert "abc" in inspector.stalled
    assert inspector.idle_s("abc") == 600


@pytest.mark.parametrize("state", ["uploading", "stalledUP", "queuedUP", "pausedUP", "stoppedUP", "forcedUP"])
def test_completed_selected_files_are_ready_without_unselected_pack_files(tmp_path: Path, state: str) -> None:
    (tmp_path / "Episode.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(tmp_path)
    assert acquisition.info is not None
    acquisition.info = replace(acquisition.info, state=state)
    acquisition.entries += (TorrentFile(1, "Skipped.mkv", 100, 0.0, 0),)

    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((_confirmation(),))[0]

    assert result.state is AcquisitionState.COMPLETE
    assert result.directory == ""
    assert result.required_files == ("Episode.mkv",)
    assert result.operation_id == "op-1"
    assert result.updated_at != "old"


@pytest.mark.parametrize(
    "state",
    ["downloading", "metaDL", "forcedMetaDL", "checkingDL", "checkingUP", "checkingResumeData", "moving", "error"],
)
def test_client_work_blocks_full_sized_files(tmp_path: Path, state: str) -> None:
    (tmp_path / "Episode.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(tmp_path)
    assert acquisition.info is not None
    acquisition.info = replace(acquisition.info, state=state)

    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((_confirmation(),))[0]

    assert result.state is AcquisitionState.ACCEPTED
    assert result.required_files == ("Episode.mkv",)


@pytest.mark.parametrize("remaining", [None, 1])
def test_unknown_or_remaining_bytes_prevent_completion(tmp_path: Path, remaining: int | None) -> None:
    (tmp_path / "Episode.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(tmp_path)
    assert acquisition.info is not None
    acquisition.info = replace(acquisition.info, amount_left=remaining)

    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((_confirmation(),))[0]

    assert result.state is AcquisitionState.ACCEPTED


@pytest.mark.parametrize("problem", ["preallocated", "short_file", "missing_file", "unselected"])
def test_client_and_local_file_must_both_prove_completion(tmp_path: Path, problem: str) -> None:
    acquisition: _Acquisition = _Acquisition(tmp_path)
    if problem != "missing_file":
        (tmp_path / "Episode.mkv").write_bytes(b"bad" if problem == "short_file" else b"data")
    if problem == "preallocated":
        acquisition.entries = (replace(acquisition.entries[0], progress=0.4),)
    elif problem == "unselected":
        acquisition.entries = (replace(acquisition.entries[0], priority=0),)

    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((_confirmation(),))[0]

    assert result.state is AcquisitionState.ACCEPTED


@pytest.mark.parametrize("name", ["../Episode.mkv", "C:\\Episode.mkv", "/Episode.mkv", "folder/../../Episode.mkv"])
def test_external_file_paths_are_never_admitted(tmp_path: Path, name: str) -> None:
    acquisition: _Acquisition = _Acquisition(tmp_path)
    acquisition.entries = (replace(acquisition.entries[0], name=name),)

    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((_confirmation(),))[0]

    assert result.state is AcquisitionState.UNCERTAIN
    assert not result.required_files


def test_external_save_directory_is_not_treated_as_a_library_transfer(tmp_path: Path) -> None:
    acquisition: _Acquisition = _Acquisition(tmp_path.parent)

    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((_confirmation(),))[0]

    assert result.state is AcquisitionState.UNCERTAIN
    assert acquisition.file_calls == 0


@pytest.mark.parametrize("directory", ["Mushoku Tensei", "../Outside", "../Sibling/Mushoku Tensei"])
def test_legacy_transfer_preserves_directory_case_and_rejects_escaped_roots(tmp_path: Path, directory: str) -> None:
    root: Path = tmp_path / "Workspace"
    target: Path = root / directory
    target.mkdir(parents=True)
    (target / "Episode.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(target)

    result: AcquisitionConfirmation = TransferInspector(acquisition, root).inspect((_confirmation(),))[0]

    if directory == "Mushoku Tensei":
        assert result.directory == directory
        assert result.state is AcquisitionState.COMPLETE
    else:
        assert result.state is AcquisitionState.UNCERTAIN
        assert acquisition.file_calls == 0


def test_windows_root_comparison_ignores_case_without_lowercasing_the_directory(tmp_path: Path) -> None:
    root: Path = tmp_path / "Workspace"
    target: Path = root / "Mushoku Tensei"
    target.mkdir(parents=True)
    (target / "Episode.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(target)

    result: AcquisitionConfirmation = TransferInspector(acquisition, Path(str(root).swapcase())).inspect(
        (_confirmation(),)
    )[0]

    assert result.state is AcquisitionState.COMPLETE
    assert result.directory == "Mushoku Tensei"


@pytest.mark.parametrize("extended", [False, True])
def test_transfer_paths_ignore_resolve_prefix_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, extended: bool
) -> None:
    directory: Path = tmp_path / "tmp" / ".acquisition" / "operation" / "data"
    directory.mkdir(parents=True)
    (directory / "Episode.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(directory)
    assert acquisition.info is not None
    if extended:
        acquisition.info = replace(acquisition.info, save_path="\\\\?\\" + str(directory))

    def forbidden_resolve(path: Path, *, strict: bool = False) -> Path:
        raise AssertionError("Transfer containment must not resolve filesystem paths")

    monkeypatch.setattr(Path, "resolve", forbidden_resolve)
    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((_confirmation(),))[0]

    assert result.state is AcquisitionState.COMPLETE
    assert result.directory == "tmp/.acquisition/operation/data"
    assert result.complete_files == ("Episode.mkv",)


def test_file_details_follow_progress_and_are_reused_while_it_stands_still(tmp_path: Path) -> None:
    (tmp_path / "Episode.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(tmp_path)
    inspector: TransferInspector = TransferInspector(acquisition, tmp_path)
    for progress in (0.1, 0.4, 0.9):
        assert acquisition.info is not None
        acquisition.info = replace(acquisition.info, progress=progress, amount_left=1, state="downloading")
        assert inspector.inspect((_confirmation(),))[0].state is AcquisitionState.ACCEPTED
    assert (acquisition.info_calls, acquisition.file_calls) == (3, 3)
    for _ in range(3):
        assert inspector.inspect((_confirmation(),))[0].state is AcquisitionState.ACCEPTED
    assert (acquisition.info_calls, acquisition.file_calls) == (6, 3)
    assert acquisition.info is not None
    acquisition.info = replace(acquisition.info, progress=1.0, amount_left=0, state="stoppedUP")

    assert inspector.inspect((_confirmation(),))[0].state is AcquisitionState.COMPLETE
    assert acquisition.info_calls == 7
    assert acquisition.file_calls == 4


def test_a_missing_transfer_keeps_its_identity_as_uncertain(tmp_path: Path) -> None:
    acquisition: _Acquisition = _Acquisition(tmp_path)
    acquisition.info = None

    inspector: TransferInspector = TransferInspector(acquisition, tmp_path)
    for _ in range(2):
        assert inspector.inspect((_confirmation(),)) == (_confirmation(),)
    result: AcquisitionConfirmation = inspector.inspect((_confirmation(),))[0]

    assert result.state is AcquisitionState.UNCERTAIN
    assert result.operation_id == "op-1"
    assert acquisition.file_calls == 0


def test_an_empty_transfer_set_makes_no_client_request(tmp_path: Path) -> None:
    acquisition: _Acquisition = _Acquisition(tmp_path)

    assert TransferInspector(acquisition, tmp_path).inspect(()) == ()
    assert acquisition.info_calls == 0
    assert acquisition.file_calls == 0
    assert acquisition.resumed == []


def test_unconfirmed_transfers_ask_for_their_client_before_it_is_read(tmp_path: Path) -> None:
    acquisition: _Acquisition = _Acquisition(tmp_path)

    TransferInspector(acquisition, tmp_path).inspect((_confirmation(),))

    assert acquisition.resumed == [frozenset({"abc"})]
    assert acquisition.info_calls == 1


def test_a_failed_confirmation_alone_still_names_no_client_to_start(tmp_path: Path) -> None:
    acquisition: _Acquisition = _Acquisition(tmp_path)
    failed: AcquisitionConfirmation = replace(_confirmation(), state=AcquisitionState.FAILED)

    results: tuple[AcquisitionConfirmation, ...] = TransferInspector(acquisition, tmp_path).inspect((failed,))

    assert results == (failed,)
    assert acquisition.resumed == [frozenset({"abc"})]
    assert acquisition.file_calls == 0


def test_repeated_inspection_failures_log_one_line_until_the_cause_changes(tmp_path: Path) -> None:
    acquisition: _Acquisition = _Acquisition(tmp_path)
    acquisition.raises = _unavailable()
    inspector: TransferInspector = TransferInspector(acquisition, tmp_path)
    captured: list[str] = []
    handler_id: int = loguru_logger.add(captured.append, format="{message} {extra}", level="DEBUG")
    try:
        for _ in range(4):
            inspector.inspect((_confirmation(),))
        acquisition.raises = OSError("the file vanished")
        inspector.inspect((_confirmation(),))
        acquisition.raises = None
        inspector.inspect((_confirmation(),))
        inspector.inspect((_confirmation(),))
    finally:
        loguru_logger.remove(handler_id)

    failures: list[str] = [line for line in captured if "Transfer inspection failed" in line]
    recoveries: list[str] = [line for line in captured if "Transfer inspection recovered" in line]
    assert len(failures) == 2
    assert len(recoveries) == 1
    assert f"TorrentClientError:{ErrorCode.TORRENT_CLIENT_UNAVAILABLE.value}" in failures[0]
    assert "The Web UI is closed" in failures[0]
    assert "OSError" in failures[1]
    assert "the file vanished" in failures[1]
    assert all(str(tmp_path) not in line for line in failures)


def _unavailable() -> TorrentClientError:
    return TorrentClientError(
        context=ErrorContext(code=ErrorCode.TORRENT_CLIENT_UNAVAILABLE, message="The Web UI is closed")
    )


def test_a_single_episode_keeps_its_own_name_in_the_flat_library() -> None:
    files: tuple[TorrentFile, ...] = (TorrentFile(0, "Neko to Ryuu - 09.mkv", 4, 0.0, 1),)

    assert flat_layout(files, frozenset()) == ((0, "Neko to Ryuu - 09.mkv", 4),)


def test_a_pack_with_a_parent_directory_and_nested_paths_becomes_flat_names() -> None:
    files: tuple[TorrentFile, ...] = (
        TorrentFile(0, "Neko Pack/Season 1/09.mkv", 4, 0.0, 1),
        TorrentFile(1, "Neko Pack\\Season 1\\10.mkv", 5, 0.0, 1),
        TorrentFile(2, "Neko Pack/extras/notes.txt", 6, 0.0, 0),
    )

    assert flat_layout(files, frozenset()) == ((0, "09.mkv", 4), (1, "10.mkv", 5))


def test_two_titles_with_identical_file_names_get_separate_reservations() -> None:
    files: tuple[TorrentFile, ...] = (TorrentFile(0, "pack/09.mkv", 4, 0.0, 1),)

    assert flat_layout(files, frozenset({"09"})) == ((0, "09 [2].mkv", 4),)
    assert flat_layout(files, frozenset({"09", "09 [2]"})) == ((0, "09 [3].mkv", 4),)


def test_a_video_and_its_sidecar_share_one_reserved_core() -> None:
    files: tuple[TorrentFile, ...] = (
        TorrentFile(0, "pack/09.mkv", 4, 0.0, 1),
        TorrentFile(1, "pack/subs/09.ass", 2, 0.0, 1),
        TorrentFile(2, "pack/other/09.mkv", 7, 0.0, 1),
    )

    assert flat_layout(files, frozenset({"09"})) == (
        (0, "09 [2].mkv", 4),
        (1, "09 [2].ass", 2),
        (2, "09 [3].mkv", 7),
    )


def test_a_finished_file_of_an_unfinished_pack_is_complete_on_its_own(tmp_path: Path) -> None:
    (tmp_path / "09.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(tmp_path)
    assert acquisition.info is not None
    acquisition.info = replace(acquisition.info, progress=0.5, amount_left=100, state="downloading")
    acquisition.entries = (
        TorrentFile(0, "09.mkv", 4, 1.0, 1),
        TorrentFile(1, "10.mkv", 100, 0.2, 1),
    )

    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((_confirmation(),))[0]

    assert result.state is AcquisitionState.ACCEPTED
    assert result.required_files == ("09.mkv", "10.mkv")
    assert result.complete_files == ("09.mkv",)


def test_a_sidecar_still_downloading_holds_back_the_video_of_the_same_episode(tmp_path: Path) -> None:
    (tmp_path / "09.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(tmp_path)
    assert acquisition.info is not None
    acquisition.info = replace(acquisition.info, progress=0.5, amount_left=100, state="downloading")
    acquisition.entries = (
        TorrentFile(0, "09.mkv", 4, 1.0, 1),
        TorrentFile(1, "09.ass", 100, 0.2, 1),
    )

    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((_confirmation(),))[0]

    assert result.complete_files == ()


@pytest.mark.parametrize("interruption", ["checkingDL", "checkingResumeData", "moving", "missingFiles"])
def test_client_work_on_a_transfer_withdraws_readiness_it_had_not_proven(tmp_path: Path, interruption: str) -> None:
    (tmp_path / "09.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(tmp_path)
    assert acquisition.info is not None
    acquisition.entries = (TorrentFile(0, "09.mkv", 4, 1.0, 1),)
    inspector: TransferInspector = TransferInspector(acquisition, tmp_path)
    assert inspector.inspect((_confirmation(),))[0].complete_files == ("09.mkv",)
    acquisition.info = replace(acquisition.info, progress=0.5, amount_left=1, state=interruption)

    result: AcquisitionConfirmation = inspector.inspect((_confirmation(),))[0]

    assert result.state is AcquisitionState.ACCEPTED
    assert result.complete_files == ()


def test_names_that_no_longer_match_the_reservation_make_the_transfer_uncertain(tmp_path: Path) -> None:
    (tmp_path / "09.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(tmp_path)
    acquisition.entries = (TorrentFile(0, "10.mkv", 4, 1.0, 1),)
    reserved: AcquisitionConfirmation = replace(_confirmation(), file_layout=((0, "09.mkv", 4),))

    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((reserved,))[0]

    assert result.state is AcquisitionState.UNCERTAIN


def test_a_reserved_transfer_stays_accepted_while_its_names_still_match(tmp_path: Path) -> None:
    (tmp_path / "09.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(tmp_path)
    acquisition.entries = (TorrentFile(0, "09.mkv", 4, 1.0, 1),)
    reserved: AcquisitionConfirmation = replace(_confirmation(), file_layout=((0, "09.mkv", 4),))

    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((reserved,))[0]

    assert result.state is AcquisitionState.COMPLETE
    assert result.complete_files == ("09.mkv",)


def test_declared_details_are_forgotten_once_the_owner_renames_them(tmp_path: Path) -> None:
    acquisition: _Acquisition = _Acquisition(tmp_path)
    assert acquisition.info is not None
    acquisition.info = replace(acquisition.info, progress=0.0, amount_left=4, state="stoppedDL")
    inspector: TransferInspector = TransferInspector(acquisition, tmp_path)
    inspector.inspect((_confirmation(),))
    assert inspector.declared("ABC") == acquisition.entries

    inspector.forget("abc")

    assert inspector.declared("abc") == ()


def test_a_complete_file_of_an_unfinished_torrent_is_admitted_without_its_unfinished_sibling(tmp_path: Path) -> None:
    (tmp_path / "Neko no Ken - 06.mkv").write_bytes(b"data")
    (tmp_path / "Neko no Ken - 06.ass").write_bytes(b"ab")
    (tmp_path / "Neko no Ken - 07.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(tmp_path)
    acquisition.info = TorrentInfo("Neko no Ken", "abc", 0.667, "stalledDL", str(tmp_path), 4, 6)
    acquisition.entries = (
        TorrentFile(0, "Neko no Ken - 06.mkv", 4, 1.0, 1),
        TorrentFile(1, "Neko no Ken - 06.ass", 2, 1.0, 1),
        TorrentFile(2, "Neko no Ken - 07.mkv", 4, 0.5, 1),
    )

    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((_confirmation(),))[0]

    assert result.state is AcquisitionState.ACCEPTED
    assert result.complete_files == ("Neko no Ken - 06.mkv", "Neko no Ken - 06.ass")
    assert result.required_files == ("Neko no Ken - 06.mkv", "Neko no Ken - 06.ass", "Neko no Ken - 07.mkv")


class _Refusing(AcquisitionService):
    def __init__(self, root: Path) -> None:
        self.root: Path = root
        self.failing: str = "abc"

    def resume_unconfirmed(self, hashes: frozenset[str]) -> None:
        del hashes

    def transfers(self) -> tuple[TorrentInfo, ...]:
        return (
            TorrentInfo("Pack", "abc", 0.5, "downloading", str(self.root), 2, 2),
            TorrentInfo("Other", "def", 0.5, "downloading", str(self.root), 2, 2),
        )

    def transfer_files(self, info_hash: str) -> tuple[TorrentFile, ...]:
        if info_hash == self.failing:
            raise TorrentClientError(
                context=ErrorContext(
                    code=ErrorCode.TORRENT_CLIENT_REFUSED,
                    message="qBittorrent returned unreadable file metadata",
                )
            )
        return (TorrentFile(0, "Other.mkv", 4, 0.0, 1),)


def test_a_transfer_that_keeps_failing_inspection_stops_with_a_problem_of_its_own(tmp_path: Path) -> None:
    acquisition: _Refusing = _Refusing(tmp_path)
    inspector: TransferInspector = TransferInspector(acquisition, tmp_path)
    other: AcquisitionConfirmation = replace(_confirmation(), operation_id="op-2", info_hash="def")
    refused: list[str | None] = []
    for _ in range(3):
        results: tuple[AcquisitionConfirmation, ...] = inspector.inspect((_confirmation(), other))
        refused.append(results[0].problem)
        assert results[1].problem is None
        assert results[1].required_files == ("Other.mkv",)

    assert refused[0] is None
    assert refused[1] is None
    assert refused[2] is not None
    acquisition.failing = ""
    assert inspector.inspect((_confirmation(),))[0].problem is None
    acquisition.failing = "abc"
    assert inspector.inspect((_confirmation(),))[0].problem is None


def test_a_refused_inspection_waits_longer_before_each_repeat_and_then_stops_the_transfer(tmp_path: Path) -> None:
    now: list[float] = [0.0]
    acquisition: _Refusing = _Refusing(tmp_path)
    inspector: TransferInspector = TransferInspector(acquisition, tmp_path, clock=lambda: now[0])
    reads: list[float] = []
    read: Callable[[str], tuple[TorrentFile, ...]] = acquisition.transfer_files

    def transfer_files(info_hash: str) -> tuple[TorrentFile, ...]:
        reads.append(now[0])
        return read(info_hash)

    acquisition.transfer_files = transfer_files  # type: ignore[method-assign]
    problem: str | None = None
    while problem is None:
        problem = inspector.inspect((_confirmation(),), retry_delays=(60.0, 300.0))[0].problem
        now[0] += 10.0

    assert reads == [0.0, 60.0, 360.0]
    assert problem == INSPECTION_FAILED


def test_an_unreachable_client_never_gives_a_listed_transfer_a_problem_of_its_own(tmp_path: Path) -> None:
    acquisition: _Acquisition = _Acquisition(tmp_path)
    acquisition.raises = _unavailable()
    inspector: TransferInspector = TransferInspector(acquisition, tmp_path)

    problems: list[str | None] = [inspector.inspect((_confirmation(),))[0].problem for _ in range(5)]
    acquisition.raises = None
    recovered: AcquisitionConfirmation = inspector.inspect((_confirmation(),))[0]

    assert problems == [None] * 5
    assert recovered.problem is None
    assert recovered.required_files == ("Episode.mkv",)


def test_a_re_ordered_hash_starts_its_refusal_count_again(tmp_path: Path) -> None:
    acquisition: _Refusing = _Refusing(tmp_path)
    inspector: TransferInspector = TransferInspector(acquisition, tmp_path)
    other: AcquisitionConfirmation = replace(_confirmation(), operation_id="op-2", info_hash="def")
    for _ in range(2):
        assert inspector.inspect((_confirmation(),))[0].problem is None

    assert inspector.inspect((other,))[0].problem is None
    assert inspector.inspect((_confirmation(),))[0].problem is None
    assert inspector.inspect((_confirmation(),))[0].problem is None
    assert inspector.inspect((_confirmation(),))[0].problem is not None


def test_a_file_that_vanishes_between_the_checks_is_not_complete_and_leaves_the_rest_inspected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "09.mkv").write_bytes(b"data")
    (tmp_path / "09.ass").write_bytes(b"ab")
    (tmp_path / "10.mkv").write_bytes(b"data")
    acquisition: _Acquisition = _Acquisition(tmp_path)
    acquisition.info = TorrentInfo("Pack", "abc", 0.9, "stalledDL", str(tmp_path), 4, 6)
    acquisition.entries = (
        TorrentFile(0, "09.mkv", 4, 1.0, 1),
        TorrentFile(1, "09.ass", 2, 1.0, 1),
        TorrentFile(2, "10.mkv", 4, 1.0, 1),
    )
    available: Callable[[Path], bool] = source_is_available

    def vanish(path: Path) -> bool:
        outcome: bool = available(path)
        if path.name == "09.mkv":
            path.unlink()
        return outcome

    monkeypatch.setattr(transfers_module, "source_is_available", vanish)

    result: AcquisitionConfirmation = TransferInspector(acquisition, tmp_path).inspect((_confirmation(),))[0]

    assert result.state is AcquisitionState.ACCEPTED
    assert result.required_files == ("09.mkv", "09.ass", "10.mkv")
    assert result.complete_files == ("10.mkv",)
    assert result.problem is None
