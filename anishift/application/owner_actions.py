"""Find the newest removal the owner made in one tab, deleted files and cancelled work alike, for one Ctrl+Z."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Final

from anishift.application.control import (
    DELETION_BATCH,
    AcquisitionConfirmation,
    AcquisitionState,
    CommandReceipt,
    PendingDeletion,
    WatchState,
    latest_deletions,
)
from anishift.application.library import unrecorded_group

__all__ = [
    "FAILED_BEFORE",
    "UNDONE_BATCH",
    "OwnerAction",
    "action_place",
    "cancelled_transfers",
    "deletion_place",
    "latest_action",
    "of_processing",
]

# ── Constants ─────────────────────────────────────────────────────────────────

UNDONE_BATCH: Final[str] = "undone_batch"
"""Receipt outcome key naming the Del whose cancellations one Ctrl+Z took back or proved impossible to take back."""

FAILED_BEFORE: Final[str] = "failed_before"
"""Receipt outcome key listing in JSON the transfers one cancellation only dismissed, because they had failed before."""

type ActionPlace = tuple[int, int]
"""Order of one removal: the place of its command receipt, then of its deletion."""

# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class OwnerAction:
    """Everything one Del removed that Ctrl+Z can still bring back."""

    batch: str
    deletions: tuple[PendingDeletion, ...] = ()
    cancels: tuple[CommandReceipt, ...] = ()


# ── Actions ───────────────────────────────────────────────────────────────────


def latest_action(state: WatchState, *, processing: bool, since: datetime, kept: str | None) -> OwnerAction | None:
    """Return what the next Ctrl+Z of Processing, or of the Library, takes back.

    Cancellations count from *since*, the start of this resident, and from the *kept* Del made just before it.
    """
    scoped: WatchState = replace(
        state,
        pending_deletions=tuple(item for item in state.pending_deletions if of_processing(item) is processing),
    )
    deletions: tuple[PendingDeletion, ...] = latest_deletions(scoped)
    cancels: tuple[CommandReceipt, ...] = _open_cancels(state, since, kept) if processing else ()
    if not cancels:
        return OwnerAction(_batch(state, deletions[-1]), deletions) if deletions else None
    batch: str = str(cancels[-1].outcome[DELETION_BATCH])
    if deletions and deletion_place(state, deletions[-1]) > _cancel_place(state, cancels[-1]):
        batch = _batch(state, deletions[-1])
    return OwnerAction(
        batch,
        tuple(item for item in deletions if _batch(state, item) == batch),
        tuple(item for item in cancels if item.outcome[DELETION_BATCH] == batch),
    )


def action_place(state: WatchState, action: OwnerAction) -> ActionPlace:
    """Return the place of the oldest removal in *action*."""
    return min(
        [
            *(deletion_place(state, item) for item in action.deletions),
            *(_cancel_place(state, item) for item in action.cancels),
        ]
    )


def deletion_place(state: WatchState, deletion: PendingDeletion) -> ActionPlace:
    """Return the place of *deletion* among all removals, before every receipt when none names it."""
    receipts: Mapping[object, int] = {
        item.outcome.get("operation_id"): index for index, item in reversed(tuple(enumerate(state.command_receipts)))
    }
    return receipts.get(deletion.operation_id, -1), state.pending_deletions.index(deletion)


def of_processing(deletion: PendingDeletion) -> bool:
    """Whether *deletion* was made in Processing, on files outside the Library."""
    return unrecorded_group(deletion.set_id) is not None


def cancelled_transfers(state: WatchState) -> frozenset[str]:
    """Return the transfers the owner cancelled, never those automation closed by itself."""
    ended: tuple[AcquisitionConfirmation, ...] = tuple(
        item
        for item in state.acquisitions
        if item.state is AcquisitionState.FAILED and item.requested_action == "cancel"
    )
    if not ended:
        return frozenset()
    commands: frozenset[str] = frozenset(
        item.command_id for item in state.command_receipts if item.outcome.get("action") == "cancel"
    )
    return frozenset(item.operation_id for item in ended if item.action_id in commands)


def _open_cancels(state: WatchState, since: datetime, kept: str | None) -> tuple[CommandReceipt, ...]:
    undone: frozenset[object] = frozenset(item.outcome.get(UNDONE_BATCH) for item in state.command_receipts)
    return tuple(
        item
        for item in state.command_receipts
        if DELETION_BATCH in item.outcome
        and (item.outcome.get("action") == "cancel" or item.outcome.get("cancelled") is True)
        and item.outcome[DELETION_BATCH] not in undone
        and (item.outcome[DELETION_BATCH] == kept or datetime.fromisoformat(item.accepted_at) >= since)
    )


def _batch(state: WatchState, deletion: PendingDeletion) -> str:
    return next(
        (
            str(item.outcome[DELETION_BATCH])
            for item in state.command_receipts
            if item.outcome.get("operation_id") == deletion.operation_id and DELETION_BATCH in item.outcome
        ),
        deletion.operation_id,
    )


def _cancel_place(state: WatchState, receipt: CommandReceipt) -> ActionPlace:
    return state.command_receipts.index(receipt), -1
