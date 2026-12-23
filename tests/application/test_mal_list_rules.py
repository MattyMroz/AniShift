from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Final

import pytest

from anishift.application.mal_list.merge import ARRIVAL_LIMIT, Comparison, compared, rebased, rows
from anishift.application.mal_list.rules import added, edited, has_exactly, holds, matches, target, with_edit
from anishift.application.mal_list.types import (
    Attempt,
    Edit,
    EntryEdit,
    ListRefusal,
    ListRow,
    MalListError,
    NoticeCode,
    Pending,
    PendingAction,
)
from anishift.services.mal import MalChange, MalEntry, MalKind, MalListed, MalStatus, MalTitle, connection

pytestmark = pytest.mark.unit

_ANIME: Final[MalTitle] = MalTitle(MalKind.ANIME, 11, "Kuroi Tokei", other_names=("Black Clock", "黒い時計"), parts=13)
_AIRING: Final[MalTitle] = MalTitle(MalKind.ANIME, 12, "Shiroi Kage")
_MANGA: Final[MalTitle] = MalTitle(MalKind.MANGA, 11, "Kami no Hon", parts=80, volumes=9)
_THEN: Final[datetime] = datetime(2026, 12, 20, 18, tzinfo=UTC)
_NOON: Final[datetime] = datetime(2026, 12, 21, 12, tzinfo=UTC)
_NO_ERROR: Final[timedelta] = timedelta()


def _entry(
    title: MalTitle = _ANIME,
    status: MalStatus = MalStatus.CURRENT,
    progress: int = 5,
    *,
    score: int = 0,
    at: datetime = _THEN,
) -> MalEntry:
    return MalEntry(title, MalListed(status=status, score=score, progress=progress, updated_at=at))


def _pending(change: MalChange | None, before: MalEntry | None = None, attempt: Attempt | None = None) -> Pending:
    return Pending(1, (Edit(change, _NOON),), before or _entry(), attempt)


@pytest.mark.parametrize(
    ("entry", "edit", "change"),
    [
        (_entry(), EntryEdit(step=1), MalChange(progress=6)),
        (_entry(), EntryEdit(step=-1), MalChange(progress=4)),
        (_entry(progress=0), EntryEdit(step=-1), MalChange()),
        (_entry(progress=12), EntryEdit(step=1), MalChange(status=MalStatus.COMPLETED, progress=13)),
        (_entry(progress=12), EntryEdit(step=9), MalChange(status=MalStatus.COMPLETED, progress=13)),
        (_entry(status=MalStatus.COMPLETED, progress=13), EntryEdit(step=1), MalChange()),
        (
            _entry(status=MalStatus.COMPLETED, progress=13),
            EntryEdit(step=-1),
            MalChange(status=MalStatus.CURRENT, progress=12),
        ),
        (_entry(), EntryEdit(progress=13), MalChange(status=MalStatus.COMPLETED, progress=13)),
        (
            _entry(),
            EntryEdit(status=MalStatus.ON_HOLD, progress=13),
            MalChange(status=MalStatus.ON_HOLD, progress=13),
        ),
        (_entry(), EntryEdit(status=MalStatus.COMPLETED), MalChange(status=MalStatus.COMPLETED, progress=13)),
        (_entry(_AIRING), EntryEdit(status=MalStatus.COMPLETED), MalChange(status=MalStatus.COMPLETED)),
        (_entry(_AIRING, progress=40), EntryEdit(step=1), MalChange(progress=41)),
        (_entry(), EntryEdit(score=0), MalChange(score=0)),
        (_entry(_MANGA), EntryEdit(volumes=2), MalChange(volumes=2)),
        (
            _entry(_MANGA, progress=79),
            EntryEdit(step=1),
            MalChange(status=MalStatus.COMPLETED, progress=80, volumes=9),
        ),
        *(
            (_entry(status=status), EntryEdit(step=1), MalChange(status=MalStatus.CURRENT, progress=6))
            for status in (MalStatus.PLANNED, MalStatus.ON_HOLD, MalStatus.DROPPED)
        ),
        (
            _entry(status=MalStatus.PLANNED, progress=12),
            EntryEdit(step=1),
            MalChange(status=MalStatus.COMPLETED, progress=13),
        ),
        (_entry(status=MalStatus.ON_HOLD), EntryEdit(step=-1), MalChange(progress=4)),
        (_entry(status=MalStatus.ON_HOLD), EntryEdit(progress=6), MalChange(progress=6)),
        (_entry(status=MalStatus.ON_HOLD, progress=13), EntryEdit(step=1), MalChange()),
        (
            _entry(_AIRING, MalStatus.COMPLETED, 40),
            EntryEdit(step=-1),
            MalChange(status=MalStatus.CURRENT, progress=39),
        ),
        (_entry(_AIRING, MalStatus.COMPLETED, 40), EntryEdit(step=1), MalChange(progress=41)),
        (_entry(), EntryEdit(watched=8), MalChange(progress=8)),
        (_entry(), EntryEdit(watched=5), MalChange()),
        (_entry(), EntryEdit(watched=3), MalChange()),
        (_entry(), EntryEdit(watched=13), MalChange(status=MalStatus.COMPLETED, progress=13)),
        (_entry(status=MalStatus.ON_HOLD), EntryEdit(watched=5), MalChange()),
        (_entry(status=MalStatus.ON_HOLD), EntryEdit(watched=6), MalChange(MalStatus.CURRENT, progress=6)),
    ],
)
def test_edited_writes_the_fields_of_the_rule(entry: MalEntry, edit: EntryEdit, change: MalChange) -> None:
    assert edited(entry, edit) == change


@pytest.mark.parametrize(
    ("title", "edit", "reason"),
    [
        (_ANIME, EntryEdit(score=11), ListRefusal.INVALID_SCORE),
        (_ANIME, EntryEdit(progress=-1), ListRefusal.INVALID_PROGRESS),
        (_ANIME, EntryEdit(progress=14), ListRefusal.PROGRESS_ABOVE),
        (_ANIME, EntryEdit(watched=14), ListRefusal.PROGRESS_ABOVE),
        (_MANGA, EntryEdit(volumes=10), ListRefusal.PROGRESS_ABOVE),
        (_ANIME, EntryEdit(volumes=1), ListRefusal.NO_VOLUMES),
        (_ANIME, EntryEdit(status=MalStatus.COMPLETED, progress=5), ListRefusal.COMPLETED_PARTIAL),
    ],
)
def test_edited_refuses_impossible_values(title: MalTitle, edit: EntryEdit, reason: ListRefusal) -> None:
    with pytest.raises(MalListError) as refusal:
        edited(_entry(title), edit)
    assert refusal.value.reason is reason


def test_added_writes_every_field_over_old_values() -> None:
    assert added(_ANIME, EntryEdit()) == MalChange(status=MalStatus.PLANNED, score=0, progress=0)
    assert added(_MANGA, EntryEdit(status=MalStatus.CURRENT, score=8, progress=3)) == MalChange(
        status=MalStatus.CURRENT, score=8, progress=3, volumes=0
    )


def test_added_by_a_step_starts_watching_and_completes_a_single_episode() -> None:
    movie: MalTitle = MalTitle(MalKind.ANIME, 14, "Hoshi no Uta", parts=1)
    assert added(_ANIME, EntryEdit(step=1)) == MalChange(status=MalStatus.CURRENT, score=0, progress=1)
    assert added(movie, EntryEdit(step=1)) == MalChange(status=MalStatus.COMPLETED, score=0, progress=1)


def test_with_edit_moves_a_field_to_its_newest_edit() -> None:
    first: Edit = Edit(MalChange(status=MalStatus.COMPLETED, progress=13), _THEN)
    second: Edit = Edit(MalChange(score=8), _THEN + timedelta(hours=1))
    zero: Edit = Edit(MalChange(score=0), _NOON)
    step: Edit = Edit(MalChange(progress=12), _NOON)
    assert with_edit((first, second), zero) == (first, zero)
    assert with_edit((first,), step) == (Edit(MalChange(status=MalStatus.COMPLETED), _THEN), step)


def test_with_edit_forgets_everything_older_than_a_removal() -> None:
    removal: Edit = Edit(None, _THEN)
    addition: Edit = Edit(MalChange(status=MalStatus.PLANNED, score=0, progress=0), _NOON)
    assert with_edit((addition,), removal) == (removal,)
    assert with_edit((removal,), addition) == (addition,)


@pytest.mark.parametrize("text", ["kuroi", "BLACK", " 時計 "])
def test_matches_knows_every_name(text: str) -> None:
    assert matches(_ANIME, text)
    assert not matches(_AIRING, text)


def test_holds_accepts_what_mal_cuts_and_completes() -> None:
    assert holds(MalChange(progress=20), _entry(progress=13))
    assert not has_exactly(MalChange(progress=20), _entry(progress=13))
    assert holds(MalChange(status=MalStatus.COMPLETED, progress=5), _entry(status=MalStatus.COMPLETED, progress=13))
    assert not holds(MalChange(progress=6), _entry())
    assert not holds(MalChange(status=MalStatus.CURRENT), MalEntry(_ANIME, None))
    assert holds(None, MalEntry(_ANIME, None))


def test_compared_same_update_time_keeps_the_change() -> None:
    item: Pending = _pending(MalChange(progress=6), attempt=Attempt(MalChange(progress=6), _NOON))
    assert compared(item, _entry(), _NO_ERROR) == Comparison(rebased(item, _entry()))


def test_compared_values_already_on_mal_close_the_change() -> None:
    late: datetime = _NOON + timedelta(hours=1)
    assert compared(_pending(MalChange(progress=6)), _entry(progress=6, at=late), _NO_ERROR) == Comparison(None)


@pytest.mark.parametrize("clock_error", [timedelta(hours=3), timedelta(), timedelta(hours=-3)])
@pytest.mark.parametrize(
    ("after_s", "score", "own"), [(0, 0, True), (170, 0, True), (-60, 0, False), (400, 0, False), (10, 7, False)]
)
def test_compared_knows_its_own_attempt_by_values_time_and_untouched_fields(
    clock_error: timedelta, after_s: int, score: int, *, own: bool
) -> None:
    sent_at: datetime = _NOON - timedelta(seconds=100)
    current: MalEntry = _entry(progress=6, score=score, at=sent_at + clock_error + timedelta(seconds=after_s))
    attempt: Attempt = Attempt(MalChange(progress=6), sent_at)
    edits: tuple[Edit, ...] = (Edit(MalChange(progress=7), _NOON - timedelta(days=1)),)
    item: Pending = Pending(2, edits, _entry(), attempt)
    result: Comparison = compared(item, current, clock_error)
    assert result == (Comparison(rebased(item, current)) if own else Comparison(None, NoticeCode.MAL_WON))


_RAISE: Final[Edit] = Edit(MalChange(progress=6), _NOON, at_least=6)
_BEGUN: Final[Edit] = Edit(MalChange(MalStatus.CURRENT), _NOON, at_least=1)
_LOWER: Final[Edit] = Edit(MalChange(progress=4), _NOON, guarded=True)
_ADDITION: Final[Edit] = Edit(MalChange(MalStatus.PLANNED, 0, 0), _NOON, guarded=True)
_WATCHED: Final[Edit] = Edit(MalChange(MalStatus.CURRENT, 0, 6), _NOON, at_least=6)
_OUTSIDE: Final[MalEntry] = MalEntry(_ANIME, None)


@pytest.mark.parametrize(
    ("edits", "before", "current", "sent", "notice"),
    [
        ((_RAISE,), _entry(), _entry(progress=9), None, NoticeCode.AHEAD),
        ((_RAISE,), _entry(), _entry(status=MalStatus.ON_HOLD, progress=6), None, None),
        (
            (_RAISE,),
            _entry(),
            _entry(status=MalStatus.ON_HOLD, progress=5),
            MalChange(MalStatus.CURRENT, progress=6),
            None,
        ),
        ((_LOWER,), _entry(), _entry(progress=9), None, NoticeCode.CHANGED_ON_MAL),
        ((_LOWER,), _entry(), _entry(score=8), MalChange(progress=4), None),
        ((_ADDITION,), _OUTSIDE, _entry(progress=0, score=9), None, NoticeCode.CHANGED_ON_MAL),
        ((_WATCHED,), _OUTSIDE, _entry(progress=2, score=9), MalChange(progress=6), None),
        ((Edit(MalChange(score=7), _NOON), _RAISE), _entry(), _entry(progress=9), MalChange(score=7), NoticeCode.AHEAD),
        ((_BEGUN, _RAISE), _entry(progress=0), _entry(progress=2), MalChange(progress=6), None),
        ((_BEGUN, _RAISE), _entry(progress=0), _entry(progress=9), None, NoticeCode.AHEAD),
    ],
)
def test_compared_checks_the_condition_of_an_edit_on_the_current_entry(
    edits: tuple[Edit, ...], before: MalEntry, current: MalEntry, sent: MalChange | None, notice: NoticeCode | None
) -> None:
    phone: MalListed | None = current.listed
    assert phone is not None
    current = MalEntry(current.title, replace(phone, updated_at=_NOON - timedelta(hours=1)))
    result: Comparison = compared(Pending(1, edits, before), current, _NO_ERROR)
    assert (None if result.item is None else target(result.item), result.notice) == (sent, notice)


def test_with_edit_ties_a_step_up_to_the_waiting_number_under_it() -> None:
    typed: Edit = Edit(MalChange(progress=3), _THEN)
    assert with_edit((typed,), _RAISE) == (replace(_RAISE, at_least=None, guarded=True),)
    assert with_edit((replace(_RAISE, at=_THEN),), _RAISE) == (_RAISE,)
    assert with_edit((replace(_RAISE, at=_THEN),), _LOWER) == (_LOWER,)


def test_arrival_limit_covers_every_phase_of_one_request() -> None:
    assert timedelta(seconds=3 * connection._TIMEOUT_S) == ARRIVAL_LIMIT


def test_compared_sends_only_the_edits_newer_than_the_phone() -> None:
    older: Edit = Edit(MalChange(status=MalStatus.COMPLETED, progress=13), _NOON - timedelta(hours=2))
    newer: Edit = Edit(MalChange(score=7), _NOON)
    current: MalEntry = _entry(progress=8, at=_NOON - timedelta(hours=1))
    item: Pending = Pending(2, (older, newer), _entry())
    kept: Pending = rebased(Pending(2, (newer,), _entry()), current)
    assert compared(item, current, _NO_ERROR) == Comparison(kept, NoticeCode.PARTLY_LOST)


def test_compared_older_edit_with_the_value_of_the_phone_is_not_lost() -> None:
    older: Edit = Edit(MalChange(progress=8), _NOON - timedelta(hours=2))
    newer: Edit = Edit(MalChange(score=7), _NOON)
    current: MalEntry = _entry(progress=8, at=_NOON - timedelta(hours=1))
    kept: Pending = Pending(2, (newer,), current)
    assert compared(Pending(2, (older, newer), _entry()), current, _NO_ERROR) == Comparison(kept)


def test_compared_removal_goes_to_the_later_change_too() -> None:
    late: MalEntry = _entry(progress=8, at=_NOON + timedelta(hours=1))
    early: MalEntry = _entry(progress=8, at=_NOON - timedelta(hours=1))
    removal: Pending = _pending(None)
    assert compared(removal, late, _NO_ERROR) == Comparison(None, NoticeCode.MAL_WON)
    assert compared(removal, early, _NO_ERROR) == Comparison(rebased(removal, early), NoticeCode.YOURS_WON)


@pytest.mark.parametrize("clock_error", [timedelta(hours=3), timedelta(), timedelta(hours=-3)])
@pytest.mark.parametrize(("later", "notice"), [(True, NoticeCode.MAL_WON), (False, NoticeCode.YOURS_WON)])
def test_compared_conflict_goes_to_the_later_change_by_the_clock_of_mal(
    clock_error: timedelta, notice: NoticeCode, *, later: bool
) -> None:
    at: datetime = _NOON + clock_error + timedelta(seconds=10 if later else -10)
    current: MalEntry = _entry(progress=8, at=at)
    item: Pending = _pending(MalChange(progress=6))
    assert compared(item, current, clock_error) == Comparison(None if later else rebased(item, current), notice)


def test_compared_removal_on_mal_wins_over_a_change_but_not_over_an_addition() -> None:
    gone: MalEntry = MalEntry(_ANIME, None)
    assert compared(_pending(MalChange(progress=6)), gone, _NO_ERROR) == Comparison(None, NoticeCode.REMOVED_ON_MAL)
    addition: Pending = _pending(MalChange(status=MalStatus.PLANNED), before=gone)
    assert addition.action is PendingAction.ADD
    assert compared(addition, gone, _NO_ERROR) == Comparison(addition)


def test_compared_own_removal_before_a_new_addition_is_not_a_removal_on_mal() -> None:
    gone: MalEntry = MalEntry(_ANIME, None)
    item: Pending = _pending(MalChange(status=MalStatus.PLANNED, progress=0), attempt=Attempt(None, _NOON))
    assert item.action is PendingAction.CHANGE
    result: Pending | None = compared(item, gone, _NO_ERROR).item
    assert result is not None
    assert result.action is PendingAction.ADD


def test_rows_show_waiting_changes_and_hide_removals_of_one_kind() -> None:
    entries: dict[int, MalEntry] = {11: _entry(), 12: _entry(_AIRING)}
    items: tuple[Pending, ...] = (
        _pending(MalChange(progress=6)),
        _pending(None, before=_entry(_AIRING)),
        _pending(MalChange(progress=1), before=_entry(_MANGA)),
    )
    assert rows(entries, items, MalKind.ANIME) == (
        ListRow(_ANIME, MalListed(status=MalStatus.CURRENT, score=0, progress=6, updated_at=_NOON), waiting=True),
    )
