from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Final

import pytest
from mal_list_support import NEW, OTHER, SHOW, WAIT_S, World
from test_library_series import _downloaded, _followed, _legacy, _ready

from anishift.application.control import LegacyScope, WatchState
from anishift.application.library import LibrarySeries
from anishift.application.mal_list.local import LocalEntry, local_entries
from anishift.application.mal_list.types import (
    EntryChange,
    EntryEdit,
    ListChanged,
    ListConnection,
    ListRefusal,
    ListRow,
    LocalFacts,
    MalListError,
    NoticeCode,
)
from anishift.services.mal import MalKind, MalListed, MalStatus
from anishift.services.mal.tokens import MalToken

pytestmark = pytest.mark.integration

_ENTRY: Final[int] = 501
_SPLIT: Final[int] = 502
_LOST: Final[int] = 503
_WEEK_S: Final[float] = 7 * 86400.0


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    opened: World = World(tmp_path / "mal")
    opened.server.pairs = {_ENTRY: NEW[1], _SPLIT: SHOW[1]}
    yield opened
    opened.server.gate.set()
    opened.list.close()


def _finished(anilist_id: int, downloaded: int | None = 3, *, subscribed: bool = False) -> LocalEntry:
    return LocalEntry(anilist_id, f"Local {anilist_id}", finished=True, downloaded=downloaded, subscribed=subscribed)


def _refusal(command: Callable[[], object]) -> ListRefusal:
    with pytest.raises(MalListError) as refusal:
        command()
    return refusal.value.reason


def _rows(world: World) -> dict[int, ListRow]:
    return {row.title.mal_id: row for row in world.list.show(MalKind.ANIME).entries}


def _known(world: World, *mal_ids: int) -> None:
    world.wait(lambda: all(mal_id in _rows(world) and _rows(world)[mal_id].local for mal_id in mal_ids))


def _named(world: World, name: str) -> None:
    world.wait(lambda: any(row.title.name == name for row in world.list.show(MalKind.ANIME).entries))


def test_local_entries_keep_the_highest_number_after_the_files_are_gone_and_order_by_download() -> None:
    state: WatchState = WatchState(
        acquisitions=(
            _downloaded("a", _ENTRY, 2),
            _downloaded("b", _SPLIT, 1),
            _downloaded("c", _ENTRY, 5),
            _downloaded("d", 504, 1),
            _legacy("Old Show - S01E01", LegacyScope(505, None)),
        ),
        ready_groups=(
            _ready("a", "Kuroi - S01E02"),
            _ready("b", "Shiroi - S01E01"),
            _ready("c", "Kuroi - S01E05"),
            _ready("e", "Old Show - S01E01"),
        ),
        subscriptions=(_followed(_SPLIT, "Followed"), _followed(506, "Announced")),
    )
    entries: tuple[LocalEntry, ...] = local_entries(state, {_ENTRY: LibrarySeries(1, "Series", "Entry Title")})
    assert entries == (
        LocalEntry(504, ""),
        LocalEntry(506, "Announced", subscribed=True),
        LocalEntry(_SPLIT, "Followed", finished=True, downloaded=1, subscribed=True),
        LocalEntry(_ENTRY, "Entry Title", finished=True, downloaded=5),
        LocalEntry(505, "Old Show", finished=True, downloaded=None),
    )


def test_downloads_fill_the_listed_row_and_add_the_title_outside_the_list_with_its_mal_data(world: World) -> None:
    world.read()
    world.list.follow((_finished(_SPLIT, 7, subscribed=True), _finished(_ENTRY)))
    _known(world, SHOW[1])
    _named(world, "Aoi Umi")
    shown: dict[int, ListRow] = _rows(world)
    assert shown[SHOW[1]].local == LocalFacts(downloaded=7, subscribed=True, anilist_id=_SPLIT)
    assert (shown[NEW[1]].listed, shown[NEW[1]].title.parts) == (None, 12)
    assert shown[OTHER[1]].local is None
    assert [kind.count for kind in world.list.status().lists] == [2, 0]
    assert world.server.patches == []
    assert world.list.waiting == 0


def test_title_outside_the_list_has_its_anishift_name_until_mal_is_read(world: World) -> None:
    world.read()
    world.server.refuse["GET", NEW[1]] = 500
    world.list.follow((_finished(_ENTRY),))
    _named(world, f"Local {_ENTRY}")
    world.server.refuse.clear()
    world.restart()
    world.list.follow((_finished(_ENTRY),))
    _named(world, "Aoi Umi")
    world.server.down = True
    world.restart()
    world.list.follow((_finished(_ENTRY),))
    assert _rows(world)[NEW[1]].title.name == "Aoi Umi"
    assert world.server.asked == [("anilist", _ENTRY)]


def test_nothing_is_shown_outside_a_list_that_was_never_read(world: World) -> None:
    world.list.follow((_finished(_ENTRY),))
    world.wait(lambda: bool(world.server.asked))
    assert _rows(world) == {}
    assert [path for _method, path in world.server.calls] == []


def test_two_entries_with_one_number_share_a_row_and_the_newest_download_opens(world: World) -> None:
    world.server.pairs = {_ENTRY: SHOW[1], _SPLIT: SHOW[1]}
    world.read()
    world.list.follow((_finished(_SPLIT, 9), _finished(_ENTRY, 4, subscribed=True)))
    world.wait(lambda: _rows(world)[SHOW[1]].local == LocalFacts(9, subscribed=True, anilist_id=_ENTRY))
    assert len(_rows(world)) == 2
    assert world.list.anilist_id(SHOW[1]) == _ENTRY


def test_title_without_a_pair_has_no_row_and_is_asked_for_again_after_a_week(world: World) -> None:
    world.read()
    world.list.follow((_finished(_LOST),))
    world.wait(lambda: world.list.status().unpaired == (f"Local {_LOST}",))
    assert world.list.show(MalKind.ANIME).unpaired == 1
    assert world.list.show(MalKind.MANGA).unpaired == 0
    assert set(_rows(world)) == {SHOW[1], OTHER[1]}
    assert _refusal(lambda: world.list.watched(_LOST, 1)) is ListRefusal.NO_PAIR
    assert world.server.asked == [("anilist", _LOST)]
    world.server.now += _WEEK_S + 60
    world.server.pairs[_LOST] = OTHER[1]
    assert _progress(world.list.watched(_LOST, 4)) == 4


def test_unreachable_bridge_leaves_the_list_and_is_asked_again_later(world: World) -> None:
    world.server.arm_down = True
    world.read()
    world.list.follow((_finished(_SPLIT),))
    world.wait(lambda: bool(world.server.asked))
    assert _rows(world)[SHOW[1]].local is None
    assert world.list.status().unpaired == ()
    assert _refusal(lambda: world.list.watched(_SPLIT, 6)) is ListRefusal.PAIR_UNAVAILABLE
    assert _refusal(lambda: world.list.anilist_id(SHOW[1])) is ListRefusal.PAIR_UNAVAILABLE
    world.server.arm_down = False
    world.list._facts_at = 0.0
    with world.list._wake:
        world.list._wake.notify_all()
    _known(world, SHOW[1])


def test_pair_of_a_title_never_downloaded_is_asked_once(world: World) -> None:
    world.read()
    world.server.pairs[777] = OTHER[1]
    assert world.list.anilist_id(OTHER[1]) == 777
    assert world.list.anilist_id(OTHER[1]) == 777
    assert _refusal(lambda: world.list.anilist_id(4040)) is ListRefusal.NO_PAIR
    assert _refusal(lambda: world.list.anilist_id(4040)) is ListRefusal.NO_PAIR
    assert world.server.asked == [("myanimelist", OTHER[1]), ("myanimelist", 4040)]


def _progress(answer: ListChanged) -> int | None:
    listed: MalListed | None = answer.entries[0].listed
    return None if listed is None else listed.progress


def test_watched_raises_the_listed_number_and_returns_both_sides(world: World) -> None:
    world.read()
    answer: ListChanged = world.list.watched(_SPLIT, 8)
    assert [row.listed.progress for row in answer.before if row.listed is not None] == [5]
    assert _progress(answer) == 8
    world.settled()
    assert world.server.progress(SHOW) == 8
    again: ListChanged = world.list.watched(_SPLIT, 3)
    assert again.before == again.entries
    assert (world.list.waiting, world.server.progress(SHOW)) == (0, 8)


@pytest.mark.parametrize(("phone", "after", "notices"), [(9, 9, [NoticeCode.AHEAD]), (7, 7, []), (6, 7, [])])
def test_watched_never_lowers_a_number_changed_on_the_phone_nor_its_status(
    world: World, phone: int, after: int, notices: list[NoticeCode]
) -> None:
    world.read()
    world.server.now += 60
    world.server.phone(SHOW, status="on_hold", num_episodes_watched=phone)
    world.server.now += 60
    world.list.watched(_SPLIT, 7)
    status = world.settled()
    assert [notice.code for notice in status.notices] == notices
    assert world.server.progress(SHOW) == world.progress(SHOW) == after
    assert world.server.listed[SHOW]["status"] == ("watching" if phone < after else "on_hold")


def test_watched_adds_a_title_outside_the_list_and_keeps_a_score_from_the_phone(world: World) -> None:
    world.read()
    world.list.follow((_finished(_ENTRY),))
    _named(world, "Aoi Umi")
    world.server.phone(NEW, status="plan_to_watch", score=9, num_episodes_watched=1)
    world.server.now += 60
    answer: ListChanged = world.list.watched(_ENTRY, 2)
    assert [row.listed for row in answer.before] == [None]
    world.settled()
    assert world.server.listed[NEW] | {"updated_at": None} == {
        "status": "watching",
        "score": 9,
        "num_episodes_watched": 2,
        "updated_at": None,
    }


def test_watched_before_the_first_reading_reads_only_the_entry(world: World) -> None:
    answer: ListChanged = world.list.watched(_SPLIT, 6)
    assert _progress(answer) == 6
    world.settled()
    assert world.server.progress(SHOW) == 6
    same: ListChanged = world.list.watched(_SPLIT, 2)
    assert _progress(same) == 6
    assert ("GET", "/v2/users/@me/animelist") not in world.server.calls


@pytest.mark.parametrize("state", ["offline", "paused", "slow"])
def test_watched_before_the_first_reading_ends_soon_without_mal(
    world: World, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    monkeypatch.setattr("anishift.application.mal_list.service._KEY_WAIT_S", 0.3)
    busy: World = world
    if state == "offline":
        busy.server.down = True
    elif state == "paused":
        busy.server.refuse["GET", SHOW[1]] = 403
        with pytest.raises(MalListError):
            busy.list.watched(_SPLIT, 6)
        assert busy.list.connection is ListConnection.PAUSED
    else:
        busy.server.gate.clear()
        busy.list._jobs.append(lambda: _hold(busy))
    started: float = time.monotonic()
    reason: ListRefusal = _refusal(lambda: busy.list.watched(_SPLIT, 6))
    assert time.monotonic() - started < WAIT_S / 3
    assert reason is (ListRefusal.PAUSED if state == "paused" else ListRefusal.UNAVAILABLE)


def _hold(world: World) -> None:
    assert world.server.gate.wait(WAIT_S)


def test_watched_without_a_network_waits_in_the_queue_when_the_list_is_known(world: World) -> None:
    world.read()
    world.list.follow((_finished(_SPLIT),))
    _known(world, SHOW[1])
    world.server.down = True
    world.server.arm_down = True
    assert _progress(world.list.watched(_SPLIT, 9)) == 9
    world.server.down = False
    world.restart()
    world.settled()
    assert world.server.progress(SHOW) == 9


def test_plus_on_a_title_outside_the_list_starts_it_and_taking_it_back_shows_it_outside_again(world: World) -> None:
    world.read()
    world.list.follow((_finished(_ENTRY),))
    _named(world, "Aoi Umi")
    calls: int = len(world.server.calls)
    world.server.down = True
    answer: ListChanged = world.list.add_many(MalKind.ANIME, (EntryChange(NEW[1], EntryEdit(step=1)),))
    assert [row.listed for row in answer.before] == [None]
    after: MalListed | None = answer.entries[0].listed
    assert after is not None
    assert (after.status, after.progress) == (MalStatus.CURRENT, 1)
    assert answer.entries[0].local == LocalFacts(3, anilist_id=_ENTRY)
    undone: ListChanged = world.list.remove_many(MalKind.ANIME, (NEW[1],), seen={NEW[1]: after}, hide=False)
    assert [row.listed for row in undone.entries] == [None]
    assert calls <= len(world.server.calls)
    assert _rows(world)[NEW[1]].listed is None


def test_a_found_title_says_what_anishift_downloaded_of_it(world: World) -> None:
    world.read()
    world.list.follow((_finished(_ENTRY),))
    _named(world, "Aoi Umi")
    assert [row.local for row in world.list.find(MalKind.ANIME, "Aoi")] == [LocalFacts(3, anilist_id=_ENTRY)]


def test_hidden_title_stays_out_of_the_tab_until_it_is_taken_back(world: World) -> None:
    world.read()
    world.list.follow((_finished(_ENTRY),))
    _named(world, "Aoi Umi")
    hidden: ListChanged = world.list.remove_many(MalKind.ANIME, (NEW[1],))
    assert ([row.title.mal_id for row in hidden.before], hidden.entries) == ([NEW[1]], ())
    world.list.follow((_finished(_ENTRY, 4),))
    assert NEW[1] not in _rows(world)
    world.restart()
    world.list.follow((_finished(_ENTRY, 5),))
    assert NEW[1] not in _rows(world)
    back: ListChanged = world.list.remove_many(MalKind.ANIME, (NEW[1],), hide=False)
    assert [row.title.name for row in back.entries] == ["Aoi Umi"]
    assert [method for method, _path in world.server.calls if method != "GET"] == []


@pytest.mark.parametrize("where", ["tab", "phone"])
def test_entry_removed_from_mal_does_not_come_back_as_a_title_outside_the_list(world: World, where: str) -> None:
    world.read()
    world.list.follow((_finished(_SPLIT, 9),))
    _known(world, SHOW[1])
    if where == "tab":
        world.list.remove(SHOW)
        world.settled()
    else:
        del world.server.listed[SHOW]
    world.read()
    assert SHOW[1] not in _rows(world)
    world.list.add(SHOW, EntryEdit())
    world.settled()
    assert _rows(world)[SHOW[1]].local is not None


def test_new_downloads_and_deleted_files_announce_the_list_and_never_change_it(world: World) -> None:
    world.read()
    before: dict[int, MalListed | None] = {mal_id: row.listed for mal_id, row in _rows(world).items()}
    world.list.follow((_finished(_SPLIT, 6),))
    _known(world, SHOW[1])
    revision: int = world.list.revision
    world.list.follow((_finished(_SPLIT, 6),))
    assert world.list.revision == revision
    world.list.follow((replace(_finished(_SPLIT, 7), subscribed=True),))
    assert world.list.revision == revision + 1
    world.list.follow(())
    assert {mal_id: row.listed for mal_id, row in _rows(world).items()} == before
    assert (world.list.waiting, world.server.patches) == (0, [])


def test_waiting_changes_go_before_the_questions_about_downloads(world: World) -> None:
    world.read()
    world.server.gate.clear()
    world.list.change(SHOW, EntryEdit(step=1))
    assert world.server.entered.wait(WAIT_S)
    world.list.follow((_finished(_ENTRY),))
    world.list.change(OTHER, EntryEdit(step=1))
    assert world.server.asked == []
    world.server.gate.set()
    world.settled()
    world.wait(lambda: world.server.asked == [("anilist", _ENTRY)])
    assert len(world.server.patches) == 2


def test_sign_out_forgets_the_hidden_titles_and_asks_nothing_more(world: World) -> None:
    world.read()
    world.list.follow((_finished(_ENTRY),))
    _named(world, "Aoi Umi")
    world.list.remove_many(MalKind.ANIME, (NEW[1],))
    asked: int = len(world.server.asked)
    world.list.sign_out(0)
    assert not (world.directory / "ids.json").exists()
    assert world.list._wanted_fact() is None
    assert len(world.server.asked) == asked


def test_hiding_a_title_that_the_phone_added_meanwhile_never_removes_it(world: World) -> None:
    world.read()
    world.list.follow((_finished(_ENTRY),))
    _named(world, "Aoi Umi")
    world.server.now += 60
    world.server.phone(NEW, status="completed", score=9, num_episodes_watched=12)
    world.server.now += 60
    world.read()

    refusal: ListRefusal = _refusal(
        lambda: world.list.remove_many(MalKind.ANIME, (NEW[1], SHOW[1]), outside={NEW[1]}),
    )
    assert refusal is ListRefusal.ALREADY_ON_LIST
    world.settled()
    assert world.server.listed[NEW]["num_episodes_watched"] == 12
    assert _rows(world)[NEW[1]].listed is not None


@pytest.mark.parametrize("phone", [None, 9])
def test_an_episode_watched_after_a_waiting_removal_adds_the_title_back_unless_the_phone_changed_it(
    world: World, phone: int | None
) -> None:
    world.read()
    world.list.follow((_finished(_SPLIT),))
    _known(world, SHOW[1])
    world.server.down = True
    world.list.remove(SHOW)
    answer: ListChanged = world.list.watched(_SPLIT, 3)
    shown: MalListed | None = answer.entries[0].listed
    assert shown is not None
    assert (shown.status, shown.progress) == (MalStatus.CURRENT, 3)
    world.server.now += 60
    if phone is not None:
        world.server.phone(SHOW, num_episodes_watched=phone)
    world.server.down = False
    world.restart()
    world.settled()

    assert world.server.progress(SHOW) == (3 if phone is None else phone)
    assert world.notices() == ([] if phone is None else [NoticeCode.CHANGED_ON_MAL])


@pytest.mark.parametrize("anilist_id", [_ENTRY, _SPLIT])
def test_an_episode_before_the_first_one_is_refused_and_adds_nothing(world: World, anilist_id: int) -> None:
    world.read()
    world.list.follow((_finished(anilist_id),))
    assert _refusal(lambda: world.list.watched(anilist_id, 0)) is ListRefusal.NOT_COUNTED
    world.settled()
    assert NEW not in world.server.listed
    assert world.server.progress(SHOW) == 5


def test_hidden_titles_belong_to_the_account_that_hid_them(world: World) -> None:
    world.read()
    world.list.follow((_finished(_ENTRY),))
    _named(world, "Aoi Umi")
    world.list.remove_many(MalKind.ANIME, (NEW[1],))
    world.list.sign_in()
    world.read()
    assert NEW[1] not in _rows(world)
    world.server.account += 1
    world.list.sign_in()
    world.read()

    assert _rows(world)[NEW[1]].listed is None
    world.restart()
    world.list.follow((_finished(_ENTRY),))
    assert NEW[1] in _rows(world)


def test_an_entry_the_bridge_keeps_failing_on_does_not_hold_back_the_next_ones(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("anishift.application.mal_list.service._FACTS_RETRY_S", 0.01)
    world.server.arm_broken = {_LOST}
    world.read()
    world.list.follow((_finished(_LOST), _finished(_SPLIT), _finished(_ENTRY)))
    _known(world, SHOW[1], NEW[1])

    assert world.server.asked[0] == ("anilist", _LOST)
    world.server.arm_broken = set()
    world.server.pairs[_LOST] = OTHER[1]
    _known(world, OTHER[1])


def test_a_pair_older_than_30_days_is_asked_for_again_and_holds_until_the_answer(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("anishift.application.mal_list.service._FACTS_RETRY_S", 0.01)
    world.tokens.save(MalToken("access", "refresh", world.server.now + 400 * 86400))
    world.read()
    world.list.follow((_finished(_SPLIT), _finished(_ENTRY)))
    _known(world, SHOW[1], NEW[1])
    _named(world, "Aoi Umi")
    world.server.pairs[_SPLIT] = OTHER[1]
    world.server.now += 29 * 86400
    assert world.list._wanted_fact() is None
    world.server.arm_down = True
    world.server.now += 2 * 86400
    assert world.list._wanted_fact() is not None
    assert world.list.watched(_SPLIT, 6).entries[0].title.mal_id == SHOW[1]
    world.settled()
    world.server.arm_down = False
    world.list.follow((_finished(_SPLIT, 5), _finished(_ENTRY)))
    world.wait(lambda: _rows(world)[OTHER[1]].local == LocalFacts(5, anilist_id=_SPLIT))

    assert _rows(world)[SHOW[1]].local is None
    assert _rows(world)[NEW[1]].local == LocalFacts(3, anilist_id=_ENTRY)


def test_damaged_numbers_are_asked_for_again(world: World) -> None:
    world.read()
    world.list.follow((_finished(_SPLIT),))
    _known(world, SHOW[1])
    world.wait((world.directory / "ids.json").exists)
    world.list.close()
    (world.directory / "ids.json").write_bytes(b"{")
    world.open()
    world.list.follow((_finished(_SPLIT),))
    _known(world, SHOW[1])
    assert world.server.asked == [("anilist", _SPLIT)] * 2
