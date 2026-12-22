"""Tell a change of the set being deleted from a change beside it, and name what stopped its deletion."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from enum import StrEnum
from pathlib import Path
from typing import Final

from anishift.application.control import DeletionStatus, PendingDeletion

__all__ = [
    "DELETION_WORKERS",
    "HELD_RETRY_DELAYS_S",
    "RECYCLE_WORKERS",
    "DeletionStop",
    "changed_files",
    "deletion_problem",
]

# ── Constants ─────────────────────────────────────────────────────────────────

RECYCLE_WORKERS: Final[int] = 4
"""Sets recycled or restored beside each other, each through its own helper process."""

DELETION_WORKERS: Final[int] = 2
"""Deletion commands answered beside each other, however long the Recycle Bin or a download takes."""

HELD_RETRY_DELAYS_S: Final[tuple[float, ...]] = (0.5, 1.0, 2.0, 4.0)
"""Waits before looking again at a file a scanner, a player or our own inspection holds open."""

# ── Types ─────────────────────────────────────────────────────────────────────


class DeletionStop(StrEnum):
    """Reason a deletion ended with files left, beside the reasons the Recycle Bin itself answers with."""

    MISSING = "library_set_missing"
    CHANGED = "library_scope_changed"
    HELD = "library_source_held"
    BUSY = "library_source_busy"
    SHUTTING_DOWN = "shutting_down"
    UNSAVED = "deletion_state_unsaved"
    INTERRUPTED = "recycle_interrupted"


# ── Rules ─────────────────────────────────────────────────────────────────────


def changed_files(scope: Collection[Path], paths: Collection[Path], modified: Collection[Path]) -> frozenset[Path]:
    """Return the files of *scope* a notification names or whose folder it moves.

    A folder in *modified* only reports that its listing changed, as it does after every recycled file.
    """
    moved: frozenset[Path] = frozenset(paths) - frozenset(modified)
    return frozenset(item for item in scope if item in paths or any(item.is_relative_to(path) for path in moved))


def deletion_problem(operation: PendingDeletion, stops: Mapping[str, DeletionStop]) -> str | None:
    """Return why the settled deletion *operation* left files behind, or None once every file is recycled."""
    if len(operation.recycled) == len(operation.files):
        return None
    stop: DeletionStop | None = stops.get(operation.operation_id)
    if stop is not None:
        return stop
    return next(
        (
            item.reason
            for item in reversed(operation.outcomes)
            if item.status in {DeletionStatus.REFUSED, DeletionStatus.UNCERTAIN}
        ),
        DeletionStop.INTERRUPTED,
    )
