"""Pure rules of one entry: what an edit writes, how it looks before MAL accepts it and whether MAL already has it."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import fields, replace
from datetime import datetime
from typing import Any, Final

from anishift.application.mal_list.types import Edit, EntryEdit, ListRefusal, ListRow, MalListError, Pending
from anishift.services.mal import MalChange, MalEntry, MalKind, MalListed, MalStatus, MalTitle

__all__ = [
    "added",
    "applied",
    "changed",
    "edited",
    "has_exactly",
    "holds",
    "matches",
    "queued",
    "raised",
    "same_fields",
    "target",
    "with_edit",
    "written",
]

# ── Constants ─────────────────────────────────────────────────────────────────

_MAX_SCORE: Final[int] = 10
"""Highest rating on MAL."""


# ── Edits ─────────────────────────────────────────────────────────────────────


def edited(entry: MalEntry, edit: EntryEdit) -> MalChange:
    """Return the fields *edit* writes to *entry*, none when a step ends where it started."""
    title: MalTitle = entry.title
    listed: MalListed = entry.listed or MalListed()
    _check(title, edit)
    progress: int | None = edit.progress
    if edit.step:
        progress = _stepped(listed.progress or 0, edit.step, title.parts)
    if edit.watched is not None:
        progress = edit.watched if edit.watched > (listed.progress or 0) else None
    change: MalChange = MalChange(edit.status, edit.score, progress, edit.volumes)
    finished: bool = progress is not None and progress == title.parts
    if change.status is MalStatus.COMPLETED or (change.status is None and finished):
        return _completed(title, change)
    if change.status is None and (_goes_on(listed, edit, change) or _goes_back(title, listed, edit, change)):
        return replace(change, status=MalStatus.CURRENT)
    return change


def added(title: MalTitle, edit: EntryEdit) -> MalChange:
    """Return every field of a new entry, because MAL may still keep old values of a title removed a moment ago."""
    change: MalChange = edited(MalEntry(title, None), edit)
    return MalChange(
        status=change.status or MalStatus.PLANNED,
        score=change.score or 0,
        progress=change.progress or 0,
        volumes=None if title.kind is MalKind.ANIME else change.volumes or 0,
    )


def queued(asked: EntryEdit, change: MalChange, at: datetime, *, adding: bool = False, undoing: bool = False) -> Edit:
    """Return *change* with the condition under which MAL may still get it.

    A step up and a watched episode only raise the progress. A step down, a new entry and a change taken back stand on
    what the owner saw. Values given outright have no condition.
    """
    raises: bool = asked.watched is not None or (asked.step > 0 and not adding)
    return Edit(
        change,
        at,
        at_least=change.progress if raises else None,
        guarded=not raises and (adding or undoing or asked.step < 0),
    )


def raised(edit: Edit, current: MalEntry) -> Edit:
    """Return an edit that only raises the progress, counted again from the *current* entry of MAL."""
    if edit.at_least is None or edit.change is None or edit.change.progress is None:
        return edit
    try:
        return replace(edit, change=edited(current, EntryEdit(watched=edit.at_least)))
    except MalListError:
        # MAL shortened the title since, and it cuts the progress to its new length by itself.
        return edit


def with_edit(edits: tuple[Edit, ...], newest: Edit) -> tuple[Edit, ...]:
    """Return *edits* with the *newest* one, which takes over its fields; nothing older outlives a removal."""
    change: MalChange | None = newest.change
    if change is None:
        return (newest,)
    if newest.at_least is not None and any(edit.change is None or _sets_progress(edit) for edit in edits):
        # The number stands on a waiting one or on a removal that MAL does not have, so it is not compared with MAL.
        newest = replace(newest, at_least=None, guarded=True)
    taken: dict[str, None] = dict.fromkeys(written(change))
    older: list[Edit] = []
    for edit in edits:
        if edit.change is None:
            continue
        rest: MalChange = replace(edit.change, **taken)
        if rest != MalChange():
            older.append(replace(edit, change=rest))
    return (*older, newest)


def target(item: Pending) -> MalChange | None:
    """Return the values all edits of *item* give the entry, ``None`` when it is to be removed."""
    values: dict[str, Any] = {}
    for edit in item.edits:
        if edit.change is None:
            return None
        values |= written(edit.change)
    return MalChange(**values)


def _sets_progress(edit: Edit) -> bool:
    return edit.at_least is None and edit.change is not None and edit.change.progress is not None


def _check(title: MalTitle, edit: EntryEdit) -> None:
    if edit.score is not None and not 0 <= edit.score <= _MAX_SCORE:
        raise MalListError(ListRefusal.INVALID_SCORE)
    if edit.volumes is not None and title.kind is MalKind.ANIME:
        raise MalListError(ListRefusal.NO_VOLUMES)
    for value, limit in ((edit.progress, title.parts), (edit.watched, title.parts), (edit.volumes, title.volumes)):
        if value is not None and value < 0:
            raise MalListError(ListRefusal.INVALID_PROGRESS)
        if value is not None and limit is not None and value > limit:
            raise MalListError(ListRefusal.PROGRESS_ABOVE, limit=limit)


def _stepped(progress: int, step: int, parts: int | None) -> int | None:
    moved: int = max(0, progress + step)
    if step > 0 and parts is not None:
        moved = max(progress, min(moved, parts))
    return None if moved == progress else moved


def _goes_on(listed: MalListed, edit: EntryEdit, change: MalChange) -> bool:
    resumed: bool = listed.status not in {MalStatus.CURRENT, MalStatus.COMPLETED}
    return resumed and (edit.step > 0 or edit.watched is not None) and change.progress is not None


def _goes_back(title: MalTitle, listed: MalListed, edit: EntryEdit, change: MalChange) -> bool:
    # MAL raises the progress of a completed entry to its full number, so a lower one has to leave that status.
    lowered: bool = edit.step < 0 and change.progress is not None
    return listed.status is MalStatus.COMPLETED and (lowered or _partial(title, change))


def _completed(title: MalTitle, change: MalChange) -> MalChange:
    if _partial(title, change):
        raise MalListError(ListRefusal.COMPLETED_PARTIAL)
    return replace(
        change,
        status=MalStatus.COMPLETED,
        progress=change.progress if title.parts is None else title.parts,
        volumes=change.volumes if title.volumes is None else title.volumes,
    )


def _partial(title: MalTitle, change: MalChange) -> bool:
    return any(
        value is not None and limit is not None and value < limit
        for value, limit in ((change.progress, title.parts), (change.volumes, title.volumes))
    )


# ── Views ─────────────────────────────────────────────────────────────────────


def applied(item: Pending) -> MalListed | None:
    """Return the list state of a waiting entry as the owner sees it, ``None`` for a removed one."""
    change: MalChange | None = target(item)
    if change is None:
        return None
    return _with_change(item.before.listed, change, item.edits[-1].at)


def changed(row: ListRow, change: MalChange, at: datetime) -> ListRow:
    """Return *row* as the owner sees it with *change* made at the moment *at*, before MAL accepted it."""
    return replace(row, listed=_with_change(row.listed, change, at), waiting=True)


def _with_change(listed: MalListed | None, change: MalChange, at: datetime) -> MalListed:
    return replace(listed or MalListed(), updated_at=at, **written(change))


def matches(title: MalTitle, text: str) -> bool:
    """Return whether any name of *title* contains *text* in any letter case."""
    wanted: str = text.strip().casefold()
    return any(wanted in name.casefold() for name in (title.name, *title.other_names))


# ── Comparison ────────────────────────────────────────────────────────────────


def holds(change: MalChange | None, entry: MalEntry) -> bool:
    """Return whether MAL already keeps *change*, as far as the known length of the title lets it."""
    if change is None:
        return entry.listed is None
    completed: bool = change.status is MalStatus.COMPLETED
    kept: MalChange = replace(
        change,
        progress=_kept(change.progress, entry.title.parts, completed=completed),
        volumes=_kept(change.volumes, entry.title.volumes, completed=completed),
    )
    return has_exactly(kept, entry)


def has_exactly(change: MalChange, entry: MalEntry) -> bool:
    """Return whether every field that *change* writes has that value in *entry*, where a missing number is 0."""
    listed: MalListed | None = entry.listed
    return listed is not None and all((getattr(listed, name) or 0) == value for name, value in written(change).items())


def same_fields(change: MalChange | None, first: MalListed | None, second: MalListed | None) -> bool:
    """Return whether both states agree in the fields that *change* writes, or in all of them for a removal."""
    if first is None or second is None:
        return first is second
    every: tuple[str, ...] = tuple(item.name for item in fields(MalChange))
    names: Iterable[str] = every if change is None else written(change)
    return all((getattr(first, name) or 0) == (getattr(second, name) or 0) for name in names)


def written(change: MalChange) -> dict[str, Any]:
    """Return the fields that *change* writes, by name."""
    values: dict[str, Any] = {item.name: getattr(change, item.name) for item in fields(change)}
    return {name: value for name, value in values.items() if value is not None}


def _kept(value: int | None, limit: int | None, *, completed: bool) -> int | None:
    if value is None or limit is None:
        return value
    return limit if completed else min(value, limit)
