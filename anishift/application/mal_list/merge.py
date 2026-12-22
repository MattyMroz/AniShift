"""Pure comparison of a waiting change with the entry MAL has now, and the list with every waiting change applied."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from anishift.application.mal_list.rules import applied, holds
from anishift.application.mal_list.types import ListRow, NoticeCode, Pending
from anishift.services.mal import MalEntry, MalKind

__all__ = ["Comparison", "compared", "rebased", "rows"]


@dataclass(frozen=True, slots=True)
class Comparison:
    """What stays to be sent after one look at MAL, and what the owner has to know about it."""

    item: Pending | None
    """Change still to be sent, based on the current entry; ``None`` closes it."""
    notice: NoticeCode | None = None


def compared(item: Pending, current: MalEntry, clock_error: timedelta) -> Comparison:
    """Compare *item* with the *current* entry of MAL, whose clock is ahead of this computer by *clock_error*."""
    if holds(item.target, current):
        return Comparison(None)
    sent: bool = item.attempt is not None and holds(item.attempt.target, current)
    if sent or _unchanged(item.before, current):
        return Comparison(rebased(item, current))
    if current.listed is None:
        return Comparison(None, NoticeCode.REMOVED_ON_MAL)
    theirs: datetime | None = current.listed.updated_at
    if theirs is not None and theirs > item.changed_at + clock_error:
        return Comparison(None, NoticeCode.MAL_WON)
    return Comparison(rebased(item, current), NoticeCode.YOURS_WON)


def rebased(item: Pending, current: MalEntry) -> Pending:
    """Return *item* as a change of the *current* entry, with no send of unknown outcome."""
    return replace(item, before=current, attempt=None)


def rows(entries: Mapping[int, MalEntry], items: Iterable[Pending], kind: MalKind) -> tuple[ListRow, ...]:
    """Return the list of *kind* as the owner sees it: a waiting change replaces the entry read from MAL."""
    seen: dict[int, ListRow] = {mal_id: ListRow(entry.title, entry.listed) for mal_id, entry in entries.items()}
    for item in items:
        mal_id: int = item.before.title.mal_id
        if item.before.title.kind is not kind:
            continue
        if item.target is None:
            seen.pop(mal_id, None)
        else:
            seen[mal_id] = ListRow(item.before.title, applied(item), waiting=True)
    return tuple(seen.values())


def _unchanged(before: MalEntry, current: MalEntry) -> bool:
    if before.listed is None or current.listed is None:
        return before.listed is current.listed
    return before.listed.updated_at == current.listed.updated_at
