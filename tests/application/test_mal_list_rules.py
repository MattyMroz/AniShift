from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Final

import pytest

from anishift.application.mal_list.merge import Comparison, compared, rebased, rows
from anishift.application.mal_list.rules import added, edited, has_exactly, holds, matches, merged
from anishift.application.mal_list.types import (
    Attempt,
    EntryEdit,
    ListRefusal,
    ListRow,
    MalListError,
    NoticeCode,
    Pending,
    PendingAction,
)
from anishift.services.mal import MalChange, MalEntry, MalKind, MalListed, MalStatus, MalTitle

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


def _pending(target: MalChange | None, before: MalEntry | None = None, attempt: Attempt | None = None) -> Pending:
    return Pending(1, target, before or _entry(), _NOON, attempt)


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


def test_merged_keeps_older_fields_and_takes_a_zero() -> None:
    older: MalChange = MalChange(status=MalStatus.CURRENT, score=8)
    assert merged(older, MalChange(score=0, progress=6)) == MalChange(status=MalStatus.CURRENT, score=0, progress=6)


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
    item: Pending = _pending(MalChange(progress=6), attempt=Attempt(MalChange(progress=6)))
    assert compared(item, _entry(), _NO_ERROR) == Comparison(rebased(item, _entry()))


def test_compared_values_already_on_mal_close_the_change() -> None:
    late: datetime = _NOON + timedelta(hours=1)
    assert compared(_pending(MalChange(progress=6)), _entry(progress=6, at=late), _NO_ERROR) == Comparison(None)


def test_compared_own_older_attempt_is_not_a_conflict() -> None:
    current: MalEntry = _entry(progress=6, at=_NOON + timedelta(hours=1))
    item: Pending = _pending(MalChange(progress=7), attempt=Attempt(MalChange(progress=6)))
    assert compared(item, current, _NO_ERROR) == Comparison(rebased(item, current))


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
    item: Pending = _pending(MalChange(status=MalStatus.PLANNED, progress=0), attempt=Attempt(None))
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
