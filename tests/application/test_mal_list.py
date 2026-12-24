from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from mal_list_support import BOOK, NEW, OTHER, SHOW, WAIT_S, Crash, Steps, World

from anishift.application.mal_list.types import (
    EntryChange,
    EntryEdit,
    ListChanged,
    ListConnection,
    ListRefusal,
    ListRow,
    ListStatus,
    MalListError,
    NoticeCode,
)
from anishift.services.mal import MalKind, MalListed, MalStatus

pytestmark = pytest.mark.integration

_NEXT: Final[EntryEdit] = EntryEdit(step=1)
_SIX: Final[EntryEdit] = EntryEdit(progress=6)
_HOUR_S: Final[float] = 3600.0


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    opened: World = World(tmp_path / "mal")
    yield opened
    opened.server.gate.set()
    opened.list.close()


def _refusal(command: Callable[[], object]) -> ListRefusal:
    with pytest.raises(MalListError) as refusal:
        command()
    return refusal.value.reason


def _together(*commands: Callable[[], object]) -> None:
    start: threading.Barrier = threading.Barrier(len(commands))

    def run(command: Callable[[], object]) -> None:
        start.wait(WAIT_S)
        command()

    threads: list[threading.Thread] = [
        threading.Thread(target=run, args=(command,), daemon=True) for command in commands
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT_S)
        assert not thread.is_alive()


def test_change_is_visible_and_on_disk_before_mal_answers(world: World) -> None:
    world.read()
    world.server.gate.clear()
    row = world.list.change(SHOW, _NEXT)
    queued: dict[str, Any] = json.loads((world.directory / "queue.json").read_bytes())
    assert row.waiting
    assert row.listed is not None
    assert (row.listed.progress, world.progress(SHOW)) == (6, 6)
    assert [edit["change"]["progress"] for item in queued["items"] for edit in item["edits"]] == [6]
    assert queued["items"][0]["before"]["listed"]["progress"] == 5
    world.server.gate.set()
    assert world.settled().notices == ()
    assert world.server.progress(SHOW) == 6


def test_two_quick_steps_count_twice(world: World) -> None:
    world.read()
    _together(lambda: world.list.change(SHOW, _NEXT), lambda: world.list.change(SHOW, _NEXT))
    assert world.progress(SHOW) == 7
    assert world.settled().notices == ()
    assert world.server.progress(SHOW) == 7


def test_change_during_a_send_stays_in_the_queue_and_is_sent_next(world: World) -> None:
    world.read()
    world.server.gate.clear()
    world.list.change(SHOW, _NEXT)
    assert world.server.entered.wait(WAIT_S)
    world.list.change(SHOW, _NEXT)
    world.list.change(SHOW, EntryEdit(score=9))
    world.server.gate.set()
    assert world.settled().notices == ()
    assert [form["num_watched_episodes"] for form in world.server.patches] == ["6", "7"]
    assert world.server.listed[SHOW]["score"] == 9


def test_step_back_after_a_mistaken_completion_is_kept_by_mal(world: World) -> None:
    world.read()
    world.list.change(SHOW, EntryEdit(progress=12))
    world.settled()
    world.server.gate.clear()
    world.list.change(OTHER, _NEXT)
    world.list.change(SHOW, _NEXT)
    world.list.change(SHOW, EntryEdit(step=-1))
    world.server.gate.set()
    world.settled()
    assert world.server.progress(SHOW) == 12
    assert world.server.listed[SHOW]["status"] == "watching"


def _step(world: World) -> None:
    world.list.change(SHOW, _NEXT)


def _remove(world: World) -> None:
    world.list.remove(SHOW)


def _add(world: World) -> None:
    world.list.add(NEW, EntryEdit(status=MalStatus.CURRENT, progress=2))


def _crashed_change(
    directory: Path, change: Callable[[World], None], crash_at: int, age_s: float
) -> tuple[World, bool, Steps]:
    world: World = World(directory)
    world.read()
    world.list.find(MalKind.ANIME, "Aoi")
    world.server.now += age_s
    steps: Steps = Steps(crash_at)
    world.arm(steps)
    accepted: bool = False
    try:
        change(world)
        accepted = True
        world.wait(lambda: steps.crashed.is_set() or world.list.waiting == 0)
    except Crash:
        pass
    world.list.close()
    return world, accepted, steps


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
@pytest.mark.parametrize("age_s", [0.0, 120.0])
@pytest.mark.parametrize(
    ("change", "key", "outcomes"),
    [(_step, SHOW, (5, 6)), (_remove, SHOW, (5, None)), (_add, NEW, (None, 2))],
)
def test_process_end_at_any_step_neither_loses_nor_repeats_an_accepted_change(
    tmp_path: Path,
    change: Callable[[World], None],
    key: tuple[MalKind, int],
    outcomes: tuple[int | None, int | None],
    age_s: float,
) -> None:
    before, after = outcomes
    for crash_at in range(100):
        world, accepted, steps = _crashed_change(tmp_path / str(crash_at), change, crash_at, age_s)
        world.open()
        status: ListStatus = world.settled()
        world.list.close()
        assert status.notices == (), crash_at
        assert world.server.progress(key) in ({after} if accepted else {before, after}), crash_at
        assert world.progress(key) == world.server.progress(key), crash_at
        if not steps.crashed.is_set():
            assert {"after queue.json", "after list.json"} <= set(steps.names)
            assert {"after PATCH", "after DELETE"} & set(steps.names)
            return
    pytest.fail("the change never ended")


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_step_right_after_a_process_end_adds_to_the_interrupted_one(tmp_path: Path) -> None:
    for crash_at in range(100):
        world, accepted, steps = _crashed_change(tmp_path / str(crash_at), _step, crash_at, 0.0)
        world.server.down = True
        world.open()
        shown: int | None = world.progress(SHOW)
        world.list.change(SHOW, _NEXT)
        world.server.now += 120
        world.server.down = False
        world.restart()
        status: ListStatus = world.settled()
        world.list.close()
        assert shown is not None
        assert shown == 6 or not accepted, crash_at
        assert status.notices == (), crash_at
        assert world.server.progress(SHOW) == shown + 1, crash_at
        if not steps.crashed.is_set():
            return
    pytest.fail("the change never ended")


@pytest.mark.parametrize("ahead_s", [-_HOUR_S, 0.0, _HOUR_S])
@pytest.mark.parametrize("phone_later", [True, False])
def test_conflict_with_the_phone_goes_to_the_later_change_with_any_clock(
    tmp_path: Path, ahead_s: float, *, phone_later: bool
) -> None:
    world: World = World(tmp_path / "mal")
    world.server.ahead_s = ahead_s
    world.read()
    world.server.down = True
    if not phone_later:
        world.server.phone(SHOW, num_episodes_watched=8, score=7)
        world.server.now += 30
    world.list.change(SHOW, _SIX)
    world.server.now += 30
    if phone_later:
        world.server.phone(SHOW, num_episodes_watched=8, score=7)
    world.server.now += 300
    world.server.down = False
    world.restart()
    status: ListStatus = world.settled()
    world.list.close()
    assert [notice.code for notice in status.notices] == [NoticeCode.MAL_WON if phone_later else NoticeCode.YOURS_WON]
    assert world.server.progress(SHOW) == world.progress(SHOW) == (8 if phone_later else 6)
    assert world.server.listed[SHOW]["score"] == 7
    assert len(world.notifications) == 1


def _offline(world: World) -> None:
    world.server.down = True
    world.list.change(OTHER, EntryEdit(score=1))
    world.wait(lambda: world.list.status().connection is ListConnection.OFFLINE)


def _failed_attempt(world: World) -> None:
    world.server.refuse["PATCH", SHOW[1]] = 500
    world.list.change(SHOW, _NEXT)
    world.wait(lambda: world.list._failures == 1)
    assert len(world.server.patches) == 0
    world.server.refuse.clear()


def test_step_after_a_search_counts_from_the_number_the_search_showed(world: World) -> None:
    world.read()
    world.server.now += 200
    world.server.phone(SHOW, num_episodes_watched=8)
    world.server.now += 1
    found = world.list.find(MalKind.ANIME, "Kuroi")[0]
    assert found.listed is not None
    assert (found.listed.progress, world.progress(SHOW)) == (8, 8)
    world.list.change(SHOW, _NEXT)
    assert world.settled().notices == ()
    assert world.server.progress(SHOW) == 9


def test_step_after_a_search_does_not_put_a_removed_title_back(world: World) -> None:
    world.read()
    del world.server.listed[SHOW]
    assert world.list.find(MalKind.ANIME, "Kuroi")[0].listed is None
    assert _refusal(lambda: world.list.change(SHOW, _NEXT)) is ListRefusal.NOT_ON_LIST
    assert world.server.patches == []


def test_step_seconds_after_a_read_does_not_put_a_removed_title_back(world: World) -> None:
    world.read()
    del world.server.listed[SHOW]
    world.list.change(SHOW, _NEXT)
    assert [notice.code for notice in world.settled().notices] == [NoticeCode.REMOVED_ON_MAL]
    assert (world.row(SHOW), world.server.patches) == (None, [])


def test_number_seconds_after_a_phone_change_tells_what_it_replaced(world: World) -> None:
    world.read()
    world.server.phone(SHOW, num_episodes_watched=8)
    world.server.now += 1
    world.list.change(SHOW, _SIX)
    assert [notice.code for notice in world.settled().notices] == [NoticeCode.YOURS_WON]
    assert world.server.progress(SHOW) == 6


@pytest.mark.parametrize(
    ("steps", "phone", "after", "notices"),
    [
        ((1,), 9, 9, [NoticeCode.AHEAD]),
        ((1,), 6, 6, []),
        ((1, 1, 1), 7, 8, []),
        ((-1,), 9, 9, [NoticeCode.CHANGED_ON_MAL]),
        ((-1, -1, 1), 9, 9, [NoticeCode.CHANGED_ON_MAL]),
        ((-1, -1, 1), 5, 4, []),
        ((1, 1, -1), 9, 9, [NoticeCode.CHANGED_ON_MAL]),
        ((1, 1, -1), 5, 6, []),
    ],
)
def test_steps_never_lower_a_newer_number_from_the_phone(
    world: World, steps: tuple[int, ...], phone: int, after: int, notices: list[NoticeCode]
) -> None:
    world.read()
    _offline(world)
    world.server.phone(SHOW, num_episodes_watched=phone)
    world.server.now += _HOUR_S
    for step in steps:
        world.list.change(SHOW, EntryEdit(step=step))
    world.server.down = False
    world.restart()
    assert [notice.code for notice in world.settled().notices] == notices
    assert world.server.progress(SHOW) == world.progress(SHOW) == after


def test_change_taken_back_is_refused_when_the_list_already_has_another_state(world: World) -> None:
    world.read()
    seen: MalListed = MalListed(status=MalStatus.CURRENT, score=0, progress=6)
    undo: EntryChange = EntryChange(SHOW[1], EntryEdit(status=MalStatus.CURRENT, progress=4), seen)
    assert _refusal(lambda: world.list.change_many(MalKind.ANIME, (undo,))) is ListRefusal.CHANGED_ON_MAL
    removal: dict[int, MalListed] = {SHOW[1]: seen}
    assert (
        _refusal(lambda: world.list.remove_many(MalKind.ANIME, (SHOW[1],), seen=removal)) is ListRefusal.CHANGED_ON_MAL
    )
    assert (world.list.waiting, world.server.patches) == (0, [])


def test_addition_taken_back_leaves_an_entry_changed_on_the_phone(world: World) -> None:
    world.read()
    world.list.find(MalKind.ANIME, "Aoi")
    row: ListRow = world.list.add(NEW, EntryEdit())
    world.settled()
    world.server.phone(NEW, status="watching", num_episodes_watched=2)
    world.server.now += 1
    assert row.listed is not None
    world.list.remove_many(MalKind.ANIME, (NEW[1],), seen={NEW[1]: row.listed})
    assert [notice.code for notice in world.settled().notices] == [NoticeCode.CHANGED_ON_MAL]
    assert world.server.progress(NEW) == world.progress(NEW) == 2


def test_queue_written_before_the_conditions_is_read_and_sent_as_before(world: World) -> None:
    world.read()
    _offline(world)
    world.list.change(SHOW, _NEXT)
    world.list.close()
    path: Path = world.directory / "queue.json"
    queued: dict[str, Any] = json.loads(path.read_bytes())
    for item in queued["items"]:
        for edit in item["edits"]:
            del edit["at_least"], edit["guarded"]
    path.write_text(json.dumps(queued))
    world.server.now += _HOUR_S
    world.server.phone(SHOW, num_episodes_watched=8)
    world.server.down = False
    world.open()
    assert [notice.code for notice in world.settled().notices] == [NoticeCode.MAL_WON]
    assert world.server.listed[OTHER]["score"] == 1
    assert world.server.progress(SHOW) == 8


def test_search_leaves_the_conflict_of_a_waiting_change_to_the_send(world: World) -> None:
    world.read()
    world.server.refuse["GET", SHOW[1]] = 500
    world.list.change(SHOW, _SIX)
    world.wait(lambda: world.list._failures == 1)
    world.server.now += 30
    world.server.phone(SHOW, num_episodes_watched=8)
    shown = world.list.find(MalKind.ANIME, "Kuroi")[0]
    assert shown.waiting
    assert (world.progress(SHOW), world.list.waiting) == (6, 1)
    world.server.refuse.clear()
    world.restart()
    assert [notice.code for notice in world.settled().notices] == [NoticeCode.MAL_WON]
    assert world.server.progress(SHOW) == world.progress(SHOW) == 8


def test_later_score_does_not_make_an_older_number_newer(world: World) -> None:
    world.read()
    _offline(world)
    world.list.change(SHOW, _SIX)
    world.server.now += _HOUR_S
    world.server.phone(SHOW, num_episodes_watched=8)
    world.server.now += _HOUR_S
    world.list.change(SHOW, EntryEdit(score=7))
    world.server.down = False
    world.restart()
    assert [notice.code.value for notice in world.settled().notices] == ["partly_lost"]
    assert (world.server.progress(SHOW), world.server.listed[SHOW]["score"]) == (8, 7)
    assert world.progress(SHOW) == 8


def test_later_step_does_not_make_an_older_score_newer(world: World) -> None:
    world.read()
    _offline(world)
    world.list.change(SHOW, EntryEdit(score=4))
    world.server.now += _HOUR_S
    world.server.phone(SHOW, score=9)
    world.server.now += _HOUR_S
    world.list.change(SHOW, _NEXT)
    world.server.down = False
    world.restart()
    assert [notice.code.value for notice in world.settled().notices] == ["partly_lost"]
    assert (world.server.progress(SHOW), world.server.listed[SHOW]["score"]) == (6, 9)


def test_phone_change_of_another_field_replaces_nothing_and_needs_no_notice(world: World) -> None:
    world.read()
    world.server.phone(SHOW, score=9)
    world.server.now += 30
    world.list.change(SHOW, _NEXT)
    assert world.settled().notices == ()
    assert (world.server.progress(SHOW), world.server.listed[SHOW]["score"]) == (6, 9)


def test_phone_setting_the_values_of_a_failed_attempt_is_not_our_own_write(world: World) -> None:
    world.read()
    _failed_attempt(world)
    world.server.now += 120
    world.server.down = True
    world.list.change(SHOW, EntryEdit(score=9))
    world.wait(lambda: world.list._failures == 2)
    world.server.now += 600
    world.server.phone(SHOW, num_episodes_watched=6, score=7)
    world.server.now += 120
    world.server.down = False
    world.restart()
    assert [notice.code for notice in world.settled().notices] == [NoticeCode.MAL_WON]
    assert (world.server.progress(SHOW), world.server.listed[SHOW]["score"]) == (6, 7)


def test_own_write_that_arrived_after_a_newer_edit_is_known_as_own(world: World) -> None:
    world.read()

    def lose_the_answer(name: str) -> None:
        if name == "before PATCH":
            world.server.now += 20
            world.list.change(SHOW, EntryEdit(score=9))
            world.server.now += 20
        if name == "after PATCH":
            world.server.step = lambda _: None
            message: str = "lost"
            raise httpx.ReadTimeout(message)

    world.server.step = lose_the_answer
    world.list.change(SHOW, _NEXT)
    world.wait(lambda: world.list._failures == 1)
    assert (world.server.progress(SHOW), world.list.waiting) == (6, 1)
    world.server.now += _HOUR_S
    world.restart()
    assert world.settled().notices == ()
    assert (world.server.progress(SHOW), world.server.listed[SHOW]["score"]) == (6, 9)


def test_newer_edit_survives_the_refusal_of_an_older_one(world: World) -> None:
    world.read()

    def edit_and_refuse(name: str) -> None:
        if name == "before PATCH":
            world.list.change(SHOW, EntryEdit(score=9))
            world.server.refuse["PATCH", SHOW[1]] = 400
        if name == "after PATCH":
            world.server.step = lambda _: None
            world.server.refuse.clear()

    world.server.step = edit_and_refuse
    world.list.change(SHOW, _NEXT)
    assert world.settled().notices == ()
    assert (world.server.progress(SHOW), world.server.listed[SHOW]["score"]) == (6, 9)
    assert [method for method, _ in world.server.calls].count("PATCH") == 2


def test_change_after_a_silently_lost_sign_in_asks_once_for_a_new_one(world: World) -> None:
    world.read()
    world.server.answers = [httpx.Response(401), httpx.Response(400)] * 2
    assert _refusal(world.read) is ListRefusal.LOGIN_REQUIRED
    assert world.notifications == []
    world.list.change(SHOW, _NEXT)
    world.list.change(SHOW, _NEXT)
    world.list.change(OTHER, _NEXT)
    assert world.notifications == ["Zaloguj się ponownie do MyAnimeList · czekające zmiany: 1"]


def test_second_loss_of_a_sign_in_that_recovered_by_itself_is_told_again(world: World) -> None:
    lost: list[httpx.Response] = [httpx.Response(401), httpx.Response(400)] * 2
    world.read()
    world.server.answers = [httpx.Response(500)]
    world.list.change(SHOW, _NEXT)
    world.wait(lambda: world.list._failures == 1)
    for _ in range(2):
        world.server.answers = [*lost]
        assert _refusal(world.read) is ListRefusal.LOGIN_REQUIRED
        world.server.answers = [httpx.Response(401), httpx.Response(400), httpx.Response(200, json={"data": []})]
        world.list.find(MalKind.ANIME, "Kuroi")
        assert world.list.status().connection is ListConnection.READY
    assert world.notifications == ["Zaloguj się ponownie do MyAnimeList · czekające zmiany: 1"] * 2


def test_changes_of_another_account_are_told_again_after_a_restart(world: World) -> None:
    world.read()
    _offline(world)
    world.server.down = False
    world.server.account = 78
    for _ in range(2):
        world.notifications.clear()
        world.restart()
        world.wait(lambda: world.list.status().connection is ListConnection.OTHER_ACCOUNT)
        assert _refusal(world.read) is ListRefusal.OTHER_ACCOUNT
        assert world.notifications == ["Czekają zmiany z innego konta MyAnimeList · nic nie jest wysyłane: 1"]


@pytest.mark.parametrize("seconds", ["10000000", "99999999999999"])
def test_very_long_pause_holds_the_change_and_leaves_the_list_working(world: World, seconds: str) -> None:
    world.read()
    world.server.answers = [httpx.Response(429, headers={"Retry-After": seconds})]
    world.list.change(SHOW, _NEXT)
    world.wait(lambda: world.list._failures == 1)
    assert world.list.status().connection is ListConnection.PAUSED
    refused: list[ListRefusal] = []
    _together(lambda: refused.append(_refusal(world.read)))
    assert refused == [ListRefusal.PAUSED]
    sent: int = len(world.server.calls)
    assert world.progress(SHOW) == 6
    assert (len(world.server.calls), world.list.waiting) == (sent, 1)


def test_titles_seen_by_one_account_are_forgotten_with_a_new_sign_in(world: World) -> None:
    assert world.list.find(MalKind.ANIME, "Kuroi")[0].listed is not None
    world.server.account = 78
    world.server.listed.clear()
    world.list.sign_in()
    world.list.add(SHOW, EntryEdit())
    world.settled()
    assert world.server.listed[SHOW]["status"] == "plan_to_watch"


def test_refresh_settles_a_conflict_the_same_way_as_a_send(world: World) -> None:
    world.read()
    world.server.down = True
    world.list.change(SHOW, _SIX)
    world.wait(lambda: world.list.status().connection is ListConnection.OFFLINE)
    world.server.now += 30
    world.server.phone(SHOW, num_episodes_watched=8)
    world.server.down = False
    world.read()
    assert world.notices() == [NoticeCode.MAL_WON]
    assert world.progress(SHOW) == 8
    assert world.server.patches == []


def test_refresh_alone_settles_a_conflict_the_send_cannot_reach(world: World) -> None:
    world.read()
    world.server.refuse["GET", SHOW[1]] = 500
    world.list.change(SHOW, _SIX)
    world.wait(lambda: world.list._failures == 1)
    world.server.now += 30
    world.server.phone(SHOW, num_episodes_watched=8)
    world.read()
    assert (world.notices(), world.list.waiting) == ([NoticeCode.MAL_WON], 0)
    assert world.progress(SHOW) == 8


def test_title_added_on_the_phone_and_found_by_an_addition_can_be_changed(world: World) -> None:
    world.read()
    world.server.phone(NEW, status="watching", num_episodes_watched=3)
    assert _refusal(lambda: world.list.add(NEW, EntryEdit())) is ListRefusal.ALREADY_ON_LIST
    world.list.change(NEW, _NEXT)
    assert world.settled().notices == ()
    assert world.server.progress(NEW) == 4


def test_refresh_never_overrides_a_waiting_change(world: World) -> None:
    world.read()
    world.server.refuse["PATCH", SHOW[1]] = 500
    world.list.change(SHOW, _NEXT)
    world.server.now += 600
    world.read()
    assert world.progress(SHOW) == 6
    del world.server.refuse["PATCH", SHOW[1]]
    world.read()
    assert world.settled().notices == ()
    assert world.server.progress(SHOW) == 6


@pytest.mark.parametrize("by_refresh", [True, False])
def test_entry_removed_on_mal_wins_over_a_waiting_change(world: World, *, by_refresh: bool) -> None:
    world.read()
    world.server.down = True
    world.list.change(SHOW, _NEXT)
    world.wait(lambda: world.list.status().connection is ListConnection.OFFLINE)
    del world.server.listed[SHOW]
    world.server.now += 300
    world.server.down = False
    if by_refresh:
        world.read()
    else:
        world.restart()
    assert [notice.code for notice in world.settled().notices] == [NoticeCode.REMOVED_ON_MAL]
    assert world.row(SHOW) is None
    assert SHOW not in world.server.listed


def test_entry_missing_from_the_read_stays_when_mal_still_has_it(world: World) -> None:
    world.read()
    kept: dict[str, Any] = world.server.listed.pop(SHOW)

    def restore(name: str) -> None:
        if name == "after GET":
            world.server.listed.setdefault(SHOW, kept)

    world.server.step = restore
    world.read()
    assert world.progress(SHOW) == 5


def test_failed_middle_page_changes_nothing(world: World) -> None:
    world.read()
    page: dict[str, Any] = {
        "data": [{"node": {"id": 99, "title": "Only"}, "list_status": {"status": "watching"}}],
        "paging": {"next": "https://api.myanimelist.net/v2/users/@me/animelist?offset=1"},
    }
    world.server.answers = [httpx.Response(200, json=page), httpx.Response(500)]
    before = world.list.show(MalKind.ANIME)
    assert _refusal(world.read) is ListRefusal.UNAVAILABLE
    after = world.list.show(MalKind.ANIME)
    assert (after.entries, after.read_at) == (before.entries, before.read_at)
    assert world.list.status().connection is ListConnection.OFFLINE


def test_remove_then_add_sends_one_change_with_the_new_values(world: World) -> None:
    world.server.listed[SHOW]["score"] = 9
    world.read()
    world.server.down = True
    world.list.remove(SHOW)
    assert world.row(SHOW) is None
    world.list.add(SHOW, EntryEdit(status=MalStatus.PLANNED))
    assert world.list.waiting == 1
    world.server.down = False
    world.restart()
    assert world.settled().notices == ()
    assert ("DELETE", "/v2/anime/11/my_list_status") not in world.server.calls
    assert (world.server.listed[SHOW]["status"], world.server.listed[SHOW]["score"]) == ("plan_to_watch", 0)
    assert world.server.progress(SHOW) == 0


def test_add_during_the_removal_puts_the_title_back(world: World) -> None:
    world.read()
    world.server.gate.clear()
    world.list.remove(SHOW)
    assert world.server.entered.wait(WAIT_S)
    world.list.add(SHOW, EntryEdit(status=MalStatus.CURRENT, progress=4))
    world.server.gate.set()
    assert world.settled().notices == ()
    assert world.server.progress(SHOW) == world.progress(SHOW) == 4


def test_removing_a_title_never_sent_sends_nothing(world: World) -> None:
    world.read()
    world.list.find(MalKind.ANIME, "Aoi")
    world.server.down = True
    world.list.change(OTHER, _NEXT)
    world.wait(lambda: world.list.status().connection is ListConnection.OFFLINE)
    failures: int = world.list._failures
    world.list.add(NEW, EntryEdit())
    world.wait(lambda: world.list._failures > failures)
    world.server.calls.clear()
    world.list.remove(NEW)
    assert (world.row(NEW), world.list.waiting) == (None, 1)
    world.server.down = False
    world.restart()
    world.settled()
    assert not [path for _, path in world.server.calls if path.startswith("/v2/anime/13")]


def test_add_reads_an_unknown_title_and_refuses_a_listed_or_missing_one(world: World) -> None:
    world.read()
    assert world.list.add(NEW, EntryEdit()).title.name == "Aoi Umi"
    world.settled()
    assert world.server.listed[NEW]["status"] == "plan_to_watch"
    assert _refusal(lambda: world.list.add(SHOW, EntryEdit())) is ListRefusal.ALREADY_ON_LIST
    assert _refusal(lambda: world.list.add((MalKind.ANIME, 404), EntryEdit())) is ListRefusal.UNKNOWN_TITLE
    assert _refusal(lambda: world.list.change((MalKind.ANIME, 404), _NEXT)) is ListRefusal.NOT_ON_LIST


def test_title_reads_from_mal_only_what_the_list_does_not_know(world: World) -> None:
    world.read()
    calls: int = len(world.server.calls)
    known: ListRow = world.list.title(*SHOW)
    assert (known.title.name, known.listed is not None) == ("Kuroi Tokei", True)
    assert len(world.server.calls) == calls

    unlisted: ListRow = world.list.title(*NEW)
    assert (unlisted.title.name, unlisted.title.parts, unlisted.listed) == ("Aoi Umi", 12, None)
    world.server.down = True
    assert world.list.title(*NEW) == unlisted
    assert world.list.waiting == 0
    world.server.down = False
    assert _refusal(lambda: world.list.title(MalKind.ANIME, 404)) is ListRefusal.UNKNOWN_TITLE


def test_title_without_an_account_or_a_network_is_refused(world: World) -> None:
    world.read()
    world.server.down = True
    assert _refusal(lambda: world.list.title(*NEW)) is ListRefusal.UNAVAILABLE
    world.server.down = False
    world.list.sign_out(0)
    assert _refusal(lambda: world.list.title(*NEW)) is ListRefusal.SIGNED_OUT


def test_permanent_refusal_brings_the_old_value_back(world: World) -> None:
    world.read()
    world.server.refuse["PATCH", SHOW[1]] = 400
    world.list.change(SHOW, _NEXT)
    assert [notice.code for notice in world.settled().notices] == [NoticeCode.REFUSED]
    assert world.progress(SHOW) == 5
    assert world.notifications == ["Kuroi Tokei · MyAnimeList odrzucił zmianę · wróciła poprzednia wartość"]


def test_accepted_change_with_a_failed_read_back_is_confirmed_by_the_next_read(world: World) -> None:
    world.read()

    def fail_reads(name: str) -> None:
        if name == "after PATCH":
            world.server.refuse["GET", SHOW[1]] = 400

    world.server.step = fail_reads
    world.list.change(SHOW, _NEXT)
    world.wait(lambda: ("GET", "/v2/anime/11") in world.server.calls)
    world.wait(lambda: world.list._failures == 1)
    assert (world.list.waiting, world.progress(SHOW), world.notices()) == (1, 6, [])
    world.server.refuse.clear()
    world.read()
    assert world.settled().notices == ()
    assert len(world.server.patches) == 1


def test_one_entry_failing_for_good_does_not_hold_back_the_others(world: World) -> None:
    world.read()
    world.restart(retry_s=0.01)
    world.server.refuse["PATCH", SHOW[1]] = 500
    world.list.change(SHOW, _NEXT)
    world.list.change(OTHER, _NEXT)
    world.wait(lambda: world.server.progress(OTHER) == 4)
    world.wait(lambda: world.list.waiting == 1)
    assert world.progress(SHOW) == 6


def test_change_without_a_network_is_sent_after_a_restart(world: World) -> None:
    world.read()
    world.server.down = True
    world.list.change(SHOW, _NEXT)
    world.wait(lambda: world.list.status().connection is ListConnection.OFFLINE)
    world.server.now += 5 * 86400
    world.restart()
    assert world.progress(SHOW) == 6
    world.server.down = False
    world.restart()
    assert world.settled().notices == ()
    assert world.server.progress(SHOW) == 6


def test_paused_mal_gets_the_change_after_its_pause(world: World) -> None:
    world.read()
    world.server.answers = [httpx.Response(429, headers={"Retry-After": "1"})]
    world.list.change(SHOW, _NEXT)
    world.wait(lambda: world.list.status().connection is ListConnection.PAUSED)
    assert world.list.status().paused_until is not None
    assert _refusal(world.read) is ListRefusal.PAUSED
    assert world.list.waiting == 1
    world.server.now += 2
    assert world.list.status().connection is ListConnection.READY
    assert world.settled().notices == ()
    assert world.server.progress(SHOW) == 6


def test_one_refused_sign_in_is_asked_again_before_the_list_counts_as_signed_out(world: World) -> None:
    world.read()
    world.server.answers = [httpx.Response(401), httpx.Response(400)]
    world.list.change(SHOW, _NEXT)
    assert world.settled().connection is ListConnection.READY
    assert world.server.progress(SHOW) == 6


def test_lost_sign_in_keeps_the_change_until_a_new_one(world: World) -> None:
    world.read()
    world.server.answers = [httpx.Response(401), httpx.Response(400)] * 2
    world.list.change(SHOW, _NEXT)
    world.wait(lambda: world.list.status().connection is ListConnection.LOGIN_REQUIRED)
    sent: int = len(world.server.calls)
    world.list.change(SHOW, _NEXT)
    assert world.notifications == ["Zaloguj się ponownie do MyAnimeList · czekające zmiany: 1"]
    assert len(world.server.calls) == sent
    world.list.sign_in()
    assert world.settled().notices == ()
    assert world.server.progress(SHOW) == 7


def test_lost_sign_in_file_with_waiting_changes_is_told_at_the_start(world: World) -> None:
    world.read()
    world.server.down = True
    world.list.change(SHOW, _NEXT)
    world.tokens.clear()
    world.restart()
    world.wait(lambda: bool(world.notifications))
    assert world.notifications == ["Zaloguj się ponownie do MyAnimeList · czekające zmiany: 1"]
    assert (world.list.status().connection, world.list.waiting) == (ListConnection.SIGNED_OUT, 1)


def test_weeks_without_a_network_do_not_end_the_sending(world: World) -> None:
    world.read()
    world.server.down = True
    world.list._failures = 5000
    world.list.change(SHOW, _NEXT)
    world.wait(lambda: world.list._failures > 5000)
    world.server.down = False
    world.list.change(SHOW, _NEXT)
    world.settled()
    assert world.server.progress(SHOW) == 7


def test_other_account_sends_nothing_until_its_changes_are_dropped(world: World) -> None:
    world.read()
    world.server.down = True
    world.list.change(SHOW, _NEXT)
    world.wait(lambda: world.list.status().connection is ListConnection.OFFLINE)
    world.server.down = False
    world.server.account = 78
    assert _refusal(world.list.sign_in) is ListRefusal.OTHER_ACCOUNT
    assert _refusal(world.read) is ListRefusal.OTHER_ACCOUNT
    assert _refusal(lambda: world.list.change(OTHER, _NEXT)) is ListRefusal.OTHER_ACCOUNT
    world.restart()
    world.wait(lambda: world.list.status().connection is ListConnection.OTHER_ACCOUNT)
    assert world.server.patches == []
    world.list.sign_out(discard=1)
    world.list.sign_in()
    world.read()
    assert world.progress(SHOW) == 5


def test_other_account_without_waiting_changes_drops_only_the_copy(world: World) -> None:
    world.read()
    world.server.account = 78
    world.list.sign_in()
    assert world.list.show(MalKind.ANIME).entries == ()
    world.read()
    assert world.progress(SHOW) == 5


def test_sign_out_needs_the_number_of_waiting_changes(world: World) -> None:
    world.read()
    world.server.down = True
    world.list.change(SHOW, _NEXT)
    with pytest.raises(MalListError) as refusal:
        world.list.sign_out(discard=0)
    assert (refusal.value.reason, refusal.value.details) == (ListRefusal.CHANGES_WAITING, {"waiting": 1})
    world.list.sign_out(discard=1)
    status: ListStatus = world.list.status()
    assert (status.connection, status.waiting) == (ListConnection.SIGNED_OUT, 0)
    assert world.notifications == []
    assert list(world.directory.iterdir()) == []
    assert world.tokens.token is None
    assert _refusal(world.read) is ListRefusal.SIGNED_OUT
    assert _refusal(lambda: world.list.change(SHOW, _NEXT)) is ListRefusal.SIGNED_OUT


def test_sign_in_waits_for_the_browser_and_can_be_cancelled(world: World) -> None:
    world.session.browser.clear()
    reasons: list[ListRefusal] = []
    signing_in: threading.Thread = threading.Thread(target=lambda: reasons.append(_refusal(world.list.sign_in)))
    signing_in.start()
    assert world.session.opened.wait(WAIT_S)
    assert world.list.status().signing_in
    assert _refusal(world.list.sign_in) is ListRefusal.LOGIN_RUNNING
    assert _refusal(world.read) is ListRefusal.LOGIN_RUNNING
    world.list.cancel_sign_in()
    signing_in.join(WAIT_S)
    assert reasons == [ListRefusal.LOGIN_FAILED]
    assert not world.list.status().signing_in


def test_stop_during_a_sign_in_and_a_waiting_read_ends_both(world: World) -> None:
    world.session.browser.clear()
    reasons: list[ListRefusal] = []
    signing_in: threading.Thread = threading.Thread(target=lambda: reasons.append(_refusal(world.list.sign_in)))
    signing_in.start()
    assert world.session.opened.wait(WAIT_S)
    world.list.close()
    signing_in.join(WAIT_S)
    assert reasons == [ListRefusal.LOGIN_FAILED]
    assert _refusal(world.read) is ListRefusal.STOPPING
    assert _refusal(lambda: world.list.change(SHOW, _NEXT)) is ListRefusal.STOPPING


@pytest.mark.parametrize("started", [True, False])
def test_command_before_the_start_waits_for_it_or_for_the_end(tmp_path: Path, *, started: bool) -> None:
    world: World = World(tmp_path / "mal", started=False)
    reasons: list[ListRefusal | None] = []

    def read() -> None:
        try:
            world.read()
            reasons.append(None)
        except MalListError as refusal:
            reasons.append(refusal.reason)

    early: threading.Thread = threading.Thread(target=read)
    early.start()
    world.wait(lambda: len(world.list._jobs) == 1)
    if started:
        world.start()
        early.join(WAIT_S)
    world.list.close()
    early.join(WAIT_S)
    assert reasons == [None if started else ListRefusal.STOPPING]


@pytest.mark.parametrize("content", [b"", b"{", b'{"schema_version": 2}', b"[]"])
def test_damaged_copy_is_read_again_and_keeps_waiting_changes(world: World, content: bytes) -> None:
    world.read()
    world.server.down = True
    world.list.change(SHOW, _NEXT)
    world.list.close()
    (world.directory / "list.json").write_bytes(content)
    world.open()
    assert world.list.status().lists[0].read_at is None
    assert world.progress(SHOW) == 6
    world.server.down = False
    world.read()
    assert world.progress(OTHER) == 3
    assert world.settled().notices == ()
    assert world.server.progress(SHOW) == 6


def test_a_copy_of_an_older_version_is_read_from_mal_again_and_keeps_waiting_changes(world: World) -> None:
    world.server.titles[SHOW] |= {"alternative_titles": {"en": "Black Clock"}, "status": "currently_airing"}
    world.read()
    world.server.down = True
    world.list.change(SHOW, _NEXT)
    world.list.close()
    path: Path = world.directory / "list.json"
    stored: dict[str, object] = json.loads(path.read_bytes())
    assert stored["schema_version"] == 2
    path.write_text(json.dumps({**stored, "schema_version": 1}))
    world.open()
    assert world.list.status().lists[0].read_at is None
    assert world.progress(SHOW) == 6
    world.server.down = False
    world.read()
    row: ListRow | None = world.row(SHOW)
    assert row is not None
    assert (row.title.english, row.title.airing) == ("Black Clock", True)
    world.settled()
    assert world.server.progress(SHOW) == 6


def test_a_copy_without_studios_is_shown_and_gets_them_with_the_next_reading(world: World) -> None:
    world.server.titles[SHOW] |= {"studios": [{"id": 4, "name": "Bones"}]}
    world.read()
    world.list.close()
    path: Path = world.directory / "list.json"
    stored: dict[str, Any] = json.loads(path.read_bytes())
    for entry in stored["lists"]["anime"]["entries"].values():
        del entry["title"]["studios"]
    path.write_text(json.dumps(stored))
    world.open()
    old: ListRow | None = world.row(SHOW)
    assert world.list.status().lists[0].read_at is not None
    assert old is not None
    assert old.title.studios == ()
    world.read()
    row: ListRow | None = world.row(SHOW)
    assert row is not None
    assert row.title.studios == ("Bones",)


def test_damaged_queue_is_set_aside_with_a_notice(world: World) -> None:
    world.read()
    world.list.close()
    (world.directory / "queue.json").write_bytes(b'{"items": [')
    world.open()
    world.wait(lambda: bool(world.notifications))
    assert world.notices() == [NoticeCode.QUEUE_DAMAGED]
    assert [path.read_bytes() for path in world.directory.glob("queue-damaged-*.json")] == [b'{"items": [']
    world.restart()
    assert world.notices() == [NoticeCode.QUEUE_DAMAGED]
    world.list.change(SHOW, _NEXT)
    world.settled()
    assert world.server.progress(SHOW) == 6


def test_unreadable_queue_refuses_changes_instead_of_replacing_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.read()
    world.server.down = True
    world.list.change(SHOW, _NEXT)
    world.list.close()
    with monkeypatch.context() as patched:
        patched.setattr("anishift.application.mal_list.store.MalListStore.load_queue", _locked)
        world.open(retry_s=0.05)
        assert _refusal(world.list.status) is ListRefusal.STORAGE
        assert _refusal(lambda: world.list.change(SHOW, _NEXT)) is ListRefusal.STORAGE
        world.server.down = False
    world.wait(lambda: world.server.progress(SHOW) == 6)


def _locked(_: object) -> None:
    raise PermissionError


def test_change_that_cannot_be_saved_changes_nothing(world: World) -> None:
    world.read()
    world.store.full = True
    assert _refusal(lambda: world.list.change(SHOW, _NEXT)) is ListRefusal.STORAGE
    assert (world.progress(SHOW), world.list.waiting) == (5, 0)


def _offline_after_a_read(world: World) -> None:
    world.read()
    _offline(world)
    world.list.change(OTHER, EntryEdit(score=0))


def test_change_of_many_entries_is_one_save_and_returns_both_sides(world: World) -> None:
    _offline_after_a_read(world)
    steps: Steps = Steps()
    world.store.step = steps
    changed: ListChanged = world.list.change_many(
        MalKind.ANIME, (EntryChange(SHOW[1], _NEXT), EntryChange(OTHER[1], EntryEdit(score=8)))
    )
    assert steps.names == ["before queue.json", "after queue.json"]
    assert [row.listed.progress for row in (*changed.before, *changed.entries) if row.listed] == [5, 3, 6, 3]
    assert [row.listed.score for row in changed.entries if row.listed] == [0, 8]
    assert (changed.waiting, changed.revision) == (2, world.list.revision)
    world.server.down = False
    world.restart()
    assert world.settled().notices == ()
    assert (world.server.progress(SHOW), world.server.listed[OTHER]["score"]) == (6, 8)


@pytest.mark.parametrize(
    ("wrong", "reason", "mal_id"),
    [
        (EntryChange(OTHER[1], EntryEdit(score=11)), ListRefusal.INVALID_SCORE, OTHER[1]),
        (EntryChange(404, _NEXT), ListRefusal.NOT_ON_LIST, 404),
    ],
)
def test_one_refused_entry_leaves_all_of_them_and_is_named(
    world: World, wrong: EntryChange, reason: ListRefusal, mal_id: int
) -> None:
    world.read()
    with pytest.raises(MalListError) as refusal:
        world.list.change_many(MalKind.ANIME, (EntryChange(SHOW[1], _NEXT), wrong))
    assert (refusal.value.reason, refusal.value.details["mal_id"]) == (reason, mal_id)
    assert (world.progress(SHOW), world.list.waiting) == (5, 0)
    with pytest.raises(MalListError):
        world.list.remove_many(MalKind.ANIME, (SHOW[1], 404))
    assert (world.progress(SHOW), world.list.waiting) == (5, 0)
    with pytest.raises(MalListError):
        world.list.add_many(MalKind.ANIME, (EntryChange(NEW[1], EntryEdit()), EntryChange(SHOW[1], EntryEdit())))
    assert (world.row(NEW), world.list.waiting) == (None, 0)


def test_change_that_gives_the_same_progress_is_not_queued(world: World) -> None:
    world.read()
    changed: ListChanged = world.list.change_many(MalKind.ANIME, (EntryChange(SHOW[1], EntryEdit(step=-9)),))
    again: ListChanged = world.list.change_many(MalKind.ANIME, (EntryChange(SHOW[1], EntryEdit(step=-1)),))
    assert again.before == again.entries == changed.entries
    assert again.revision == changed.revision


@pytest.mark.parametrize("confirmed", [True, False])
def test_removed_entries_come_back_without_a_network(world: World, *, confirmed: bool) -> None:
    world.server.listed[SHOW]["score"] = 9
    world.read()
    world.server.down = not confirmed
    removed: ListChanged = world.list.remove_many(MalKind.ANIME, (SHOW[1], OTHER[1]))
    assert (removed.entries, len(removed.before), world.row(SHOW)) == ((), 2, None)
    if confirmed:
        world.settled()
        world.read()
        assert SHOW not in world.server.listed
        world.server.down = True
    world.list.add_many(
        MalKind.ANIME,
        (
            EntryChange(SHOW[1], EntryEdit(status=MalStatus.CURRENT, score=9, progress=5)),
            EntryChange(OTHER[1], EntryEdit(status=MalStatus.ON_HOLD, score=0, progress=3)),
        ),
    )
    assert (world.progress(SHOW), world.progress(OTHER)) == (5, 3)
    world.server.down = False
    world.restart()
    assert world.settled().notices == ()
    assert (world.server.progress(SHOW), world.server.listed[SHOW]["score"]) == (5, 9)
    assert (world.server.progress(OTHER), world.server.listed[OTHER]["status"]) == (3, "on_hold")


def test_removal_of_many_forgets_what_was_never_sent_and_queues_the_rest(world: World) -> None:
    world.list.find(MalKind.ANIME, "Aoi")
    _offline_after_a_read(world)
    world.list.add(NEW, EntryEdit())
    assert world.list.waiting == 2
    world.list.remove_many(MalKind.ANIME, (NEW[1], SHOW[1]))
    assert [item.key for item in world.list._queue.items] == [OTHER, SHOW]


def test_notices_have_growing_numbers_and_go_once_they_were_seen(world: World) -> None:
    world.read()
    for key in (SHOW, OTHER, SHOW):
        world.server.refuse["PATCH", key[1]] = 400
        world.list.change(key, _NEXT)
        world.settled()
    first, second, third = (notice.number for notice in world.list.status().notices)
    assert 0 < first < second < third
    world.list.notices_seen(second)
    assert [notice.number for notice in world.list.status().notices] == [third]
    world.list.notices_seen(third)
    world.restart()
    assert world.list.status().notices == ()
    world.server.refuse["PATCH", SHOW[1]] = 400
    world.list.change(SHOW, _NEXT)
    assert world.settled().notices[0].number > third


def test_queue_of_an_older_version_keeps_its_changes_and_its_unnumbered_notices(world: World) -> None:
    world.read()
    world.server.refuse["PATCH", OTHER[1]] = 400
    world.list.change(OTHER, _NEXT)
    world.settled()
    world.server.down = True
    world.list.change(SHOW, _NEXT)
    world.list.close()
    path: Path = world.directory / "queue.json"
    stored: dict[str, Any] = json.loads(path.read_bytes())
    del stored["notices"][0]["number"]
    path.write_text(json.dumps(stored))
    world.server.down = False
    world.open()
    status: ListStatus = world.settled()
    assert [(notice.code, notice.number) for notice in status.notices] == [(NoticeCode.REFUSED, 0)]
    assert world.server.progress(SHOW) == 6


def test_two_commands_on_different_entries_both_reach_mal(world: World) -> None:
    world.list.refresh(tuple(MalKind))
    _together(
        lambda: world.list.change(SHOW, _NEXT),
        lambda: world.list.change(OTHER, EntryEdit(status=MalStatus.CURRENT)),
        lambda: world.list.change(BOOK, _NEXT),
    )
    assert world.settled().notices == ()
    assert (world.server.progress(SHOW), world.server.progress(BOOK)) == (6, 31)
    assert world.server.listed[OTHER]["status"] == "watching"


def test_adjusted_value_is_told(world: World) -> None:
    world.read()
    world.server.titles[SHOW]["num_episodes"] = 8
    world.list.change(SHOW, EntryEdit(progress=10))
    assert [notice.code for notice in world.settled().notices] == [NoticeCode.ADJUSTED]
    assert world.progress(SHOW) == 8


def test_idle_list_asks_mal_for_nothing_and_events_carry_growing_revisions(world: World) -> None:
    world.wait(lambda: world.list._loaded)
    assert world.server.calls == []
    assert world.list._send_delay() is None
    world.read()
    world.list.change(SHOW, _NEXT)
    status: ListStatus = world.settled()
    assert world.revisions == sorted(set(world.revisions))
    assert world.revisions[-1] == status.revision
    assert world.list._send_delay() is None


def test_find_shows_the_waiting_value_of_a_listed_title(world: World) -> None:
    world.read()
    world.server.down = True
    world.list.change(SHOW, _NEXT)
    world.wait(lambda: world.list.status().connection is ListConnection.OFFLINE)
    world.server.down = False
    found: Mapping[int, int | None] = {
        row.title.mal_id: None if row.listed is None else row.listed.progress
        for row in world.list.find(MalKind.ANIME, "i")
    }
    assert found == {11: 6, 12: 3, 13: None}
