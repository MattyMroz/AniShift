"""Tell a change of the set being deleted from a change beside it, and name what stopped its deletion."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final

from anishift.application.acquisition_staging import drop_empty_staging, file_stamp, staged_names
from anishift.application.control import DeletionStatus, PendingDeletion
from anishift.application.library import file_identity
from anishift.platform.directory_watch import source_is_available
from anishift.platform.recycle_worker import RECYCLE_HELD
from anishift.text.plural import plural

if TYPE_CHECKING:
    from anishift.application.control import FileStamp
    from anishift.application.control_views import LibraryFileIdentity
    from anishift.platform.recycle import RecycleStep
    from anishift.platform.recycle_worker import RecycleResult

__all__ = [
    "DELETION_WORKERS",
    "HELD_RETRY_DELAYS_S",
    "RECYCLE_WORKERS",
    "DeletionStop",
    "changed_files",
    "deletion_problem",
    "left_after_cancel",
    "left_after_deletion",
    "left_notice",
    "recycle_staging",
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


# ── Notices ───────────────────────────────────────────────────────────────────


def left_after_deletion(name: str, left: int, total: int) -> str:
    """Name in Polish the set whose deletion stopped and how many of its files stay."""
    return f"{name}: nie usunięto {left} z {total} {plural(total, 'pliku', 'plików', 'plików')}"


def left_after_cancel(name: str) -> str:
    """Name in Polish the episode whose cancelled download left files behind."""
    return f"{name}: po anulowaniu zostały pliki pobierania"


def left_notice(left: Sequence[str]) -> str:
    """Return the only message, or one that counts them all."""
    return left[0] if len(left) == 1 else f"Nie usunięto wszystkich plików {len(left)} pozycji"


# ── Staging ───────────────────────────────────────────────────────────────────


def recycle_staging(
    root: Path,
    operation_id: str,
    published: Mapping[str, FileStamp],
    recycler: Callable[[], AbstractContextManager[RecycleStep]],
    stopped: Callable[[float], bool],
) -> int:
    """Recycle what one cancelled download left in its staging and *published* of its unfinished set, counting the rest.

    A published name goes first and only while it still holds the copy of this download, checked before every attempt.
    """
    names: tuple[tuple[str, FileStamp | None], ...] = (
        *((name, stamp) for name, stamp in published.items() if file_stamp(root / name) == stamp),
        *((name, None) for name in staged_names(root, operation_id)),
    )
    left: int = 0
    if names:
        with recycler() as recycle:
            left = sum(not _recycled(root, name, stamp, recycle, stopped) for name, stamp in names)
    drop_empty_staging(root, operation_id)
    return left


def _recycled(
    root: Path, name: str, stamp: FileStamp | None, recycle: RecycleStep, stopped: Callable[[float], bool]
) -> bool:
    for delay in (0.0, *HELD_RETRY_DELAYS_S):
        if stopped(delay):
            return False
        identity: LibraryFileIdentity | None = file_identity(root, name)
        found: FileStamp | None = (
            None if identity is None else (identity.size, identity.modified_ns, identity.device, identity.inode)
        )
        if stamp is not None and found != stamp:
            return True
        if found is None:
            return False
        if not source_is_available(root / name):
            continue
        result: RecycleResult = recycle(root / name, found)
        if result.outcome != "refused" or result.reason != RECYCLE_HELD:
            return result.outcome == "recycled"
    return False
