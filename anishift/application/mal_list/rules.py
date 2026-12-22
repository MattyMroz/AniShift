"""Pure rules of one entry: what an edit writes, how it looks before MAL accepts it and whether MAL already has it."""

from __future__ import annotations

from dataclasses import fields, replace
from typing import Any, Final

from anishift.application.mal_list.types import EntryEdit, ListRefusal, MalListError, Pending
from anishift.services.mal import MalChange, MalEntry, MalKind, MalListed, MalStatus, MalTitle

__all__ = ["added", "applied", "edited", "has_exactly", "holds", "matches", "merged"]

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
    change: MalChange = MalChange(edit.status, edit.score, progress, edit.volumes)
    finished: bool = progress is not None and progress == title.parts
    if change.status is MalStatus.COMPLETED or (change.status is None and finished):
        return _completed(title, change)
    # MAL raises the progress of a completed entry to its full number, so a lower one has to leave that status.
    if change.status is None and listed.status is MalStatus.COMPLETED and _partial(title, change):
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


def merged(older: MalChange | None, newer: MalChange) -> MalChange:
    """Return *older* with every field that *newer* writes."""
    return newer if older is None else replace(older, **_written(newer))


def _check(title: MalTitle, edit: EntryEdit) -> None:
    if edit.score is not None and not 0 <= edit.score <= _MAX_SCORE:
        raise MalListError(ListRefusal.INVALID_SCORE)
    if edit.volumes is not None and title.kind is MalKind.ANIME:
        raise MalListError(ListRefusal.NO_VOLUMES)
    for value, limit in ((edit.progress, title.parts), (edit.volumes, title.volumes)):
        if value is not None and value < 0:
            raise MalListError(ListRefusal.INVALID_PROGRESS)
        if value is not None and limit is not None and value > limit:
            raise MalListError(ListRefusal.PROGRESS_ABOVE, limit=limit)


def _stepped(progress: int, step: int, parts: int | None) -> int | None:
    moved: int = max(0, progress + step)
    if step > 0 and parts is not None:
        moved = max(progress, min(moved, parts))
    return None if moved == progress else moved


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
    if item.target is None:
        return None
    return replace(item.before.listed or MalListed(), updated_at=item.changed_at, **_written(item.target))


def matches(title: MalTitle, text: str) -> bool:
    """Return whether any name of *title* contains *text* in any letter case."""
    wanted: str = text.strip().casefold()
    return any(wanted in name.casefold() for name in (title.name, *title.other_names))


# ── Comparison ────────────────────────────────────────────────────────────────


def holds(target: MalChange | None, entry: MalEntry) -> bool:
    """Return whether MAL already keeps *target*, as far as the known length of the title lets it."""
    if target is None:
        return entry.listed is None
    completed: bool = target.status is MalStatus.COMPLETED
    kept: MalChange = replace(
        target,
        progress=_kept(target.progress, entry.title.parts, completed=completed),
        volumes=_kept(target.volumes, entry.title.volumes, completed=completed),
    )
    return has_exactly(kept, entry)


def has_exactly(target: MalChange, entry: MalEntry) -> bool:
    """Return whether every field that *target* writes has that value in *entry*, where a missing number is 0."""
    listed: MalListed | None = entry.listed
    return listed is not None and all((getattr(listed, name) or 0) == value for name, value in _written(target).items())


def _kept(value: int | None, limit: int | None, *, completed: bool) -> int | None:
    if value is None or limit is None:
        return value
    return limit if completed else min(value, limit)


def _written(change: MalChange) -> dict[str, Any]:
    values: dict[str, Any] = {item.name: getattr(change, item.name) for item in fields(change)}
    return {name: value for name, value in values.items() if value is not None}
