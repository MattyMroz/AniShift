"""Pure comparison of a waiting change with the entry MAL has now, and the list with every waiting change applied."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields, replace
from datetime import datetime, timedelta
from typing import Final

from anishift.application.mal_list.rules import applied, has_exactly, holds, raised, same_fields, target, written
from anishift.application.mal_list.types import Attempt, Edit, ListRow, NoticeCode, Pending
from anishift.services.mal import MalChange, MalEntry, MalKind, MalListed

__all__ = ["ARRIVAL_LIMIT", "Comparison", "compared", "rebased", "rows"]

# ── Constants ─────────────────────────────────────────────────────────────────

ARRIVAL_LIMIT: Final[timedelta] = timedelta(seconds=180)
"""Longest time from an attempt to its write on MAL: 60 s each to connect, to send and to wait for the answer."""

_CLOCK_SLACK: Final[timedelta] = timedelta(seconds=5)
"""Error of the measured clock difference, because MAL gives whole seconds and the answer travels."""


# ── Comparison ────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Comparison:
    """What stays to be sent after one look at MAL, and what the owner has to know about it."""

    item: Pending | None
    """Change still to be sent, based on the current entry; ``None`` closes it."""
    notice: NoticeCode | None = None


def compared(item: Pending, current: MalEntry, clock_error: timedelta) -> Comparison:
    """Compare *item* with the *current* entry of MAL, whose clock is ahead of this computer by *clock_error*."""
    if holds(target(item), current):
        return Comparison(None)
    if _is_own(item, current, clock_error):
        item = rebased(item, current)
    allowed, notice = _allowed(item, current)
    if not allowed:
        return Comparison(None, notice)
    result: Comparison = _newest(replace(item, edits=allowed), current, clock_error)
    return replace(result, notice=result.notice or notice)


def _allowed(item: Pending, current: MalEntry) -> tuple[tuple[Edit, ...], NoticeCode | None]:
    """Return the edits whose condition the *current* entry meets, and what to say about the dropped ones."""
    if current.listed is None:
        return item.edits, None
    progress: int = current.listed.progress or 0
    kept: list[Edit] = []
    notice: NoticeCode | None = None
    for edit in item.edits:
        if edit.at_least is not None and progress >= edit.at_least:
            notice = NoticeCode.AHEAD if progress > edit.at_least else notice
        elif edit.guarded and not same_fields(edit.change, item.before.listed, current.listed):
            notice = notice or NoticeCode.CHANGED_ON_MAL
        else:
            kept.append(raised(edit, current))
    return tuple(kept), notice


def _newest(item: Pending, current: MalEntry, clock_error: timedelta) -> Comparison:
    if holds(target(item), current):
        return Comparison(None)
    if _unchanged(item.before, current):
        return Comparison(rebased(item, current))
    if current.listed is None:
        return Comparison(None, NoticeCode.REMOVED_ON_MAL)
    theirs: datetime | None = current.listed.updated_at
    newer: tuple[Edit, ...] = tuple(edit for edit in item.edits if theirs is None or edit.at + clock_error >= theirs)
    older: tuple[Edit, ...] = tuple(edit for edit in item.edits if edit not in newer)
    if not newer:
        return Comparison(None, NoticeCode.MAL_WON)
    kept: Pending = rebased(replace(item, edits=newer), current)
    notice: NoticeCode | None = None
    if any(edit.change is not None and not has_exactly(edit.change, current) for edit in older):
        notice = NoticeCode.PARTLY_LOST
    elif _replaces(tuple(edit for edit in newer if edit.at_least is None), item.before, current):
        notice = NoticeCode.YOURS_WON
    return Comparison(None if holds(target(kept), current) else kept, notice)


def rebased(item: Pending, current: MalEntry) -> Pending:
    """Return *item* as a change of the *current* entry, with no send of unknown outcome."""
    return replace(item, before=current, attempt=None)


def _unchanged(before: MalEntry, current: MalEntry) -> bool:
    if before.listed is None or current.listed is None:
        return before.listed is current.listed
    return before.listed.updated_at == current.listed.updated_at


def _is_own(item: Pending, current: MalEntry, clock_error: timedelta) -> bool:
    attempt: Attempt | None = item.attempt
    if attempt is None or not holds(attempt.target, current):
        return False
    if attempt.target is None:
        return True
    if any(name not in written(attempt.target) for name in _changed_fields(item.before, current)):
        return False
    written_at: datetime | None = None if current.listed is None else current.listed.updated_at
    sent_at: datetime = attempt.sent_at + clock_error
    return written_at is not None and sent_at - _CLOCK_SLACK <= written_at <= sent_at + ARRIVAL_LIMIT


def _replaces(edits: tuple[Edit, ...], before: MalEntry, current: MalEntry) -> bool:
    values: dict[str, object] = {}
    for edit in edits:
        if edit.change is None:
            return True
        values |= written(edit.change)
    return any(
        name in values and values[name] != (getattr(current.listed, name) or 0)
        for name in _changed_fields(before, current)
    )


def _changed_fields(before: MalEntry, current: MalEntry) -> tuple[str, ...]:
    old: MalListed = before.listed or MalListed()
    new: MalListed = current.listed or MalListed()
    return tuple(
        item.name for item in fields(MalChange) if (getattr(old, item.name) or 0) != (getattr(new, item.name) or 0)
    )


# ── Rows ──────────────────────────────────────────────────────────────────────


def rows(entries: Mapping[int, MalEntry], items: Iterable[Pending], kind: MalKind) -> tuple[ListRow, ...]:
    """Return the list of *kind* as the owner sees it: a waiting change replaces the entry read from MAL."""
    seen: dict[int, ListRow] = {mal_id: ListRow(entry.title, entry.listed) for mal_id, entry in entries.items()}
    for item in items:
        mal_id: int = item.before.title.mal_id
        if item.before.title.kind is not kind:
            continue
        listed: MalListed | None = applied(item)
        if listed is None:
            seen.pop(mal_id, None)
        else:
            seen[mal_id] = ListRow(item.before.title, listed, waiting=True)
    return tuple(seen.values())
