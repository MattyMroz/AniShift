"""Readiness rules deciding which discovered groups a watch loop may hand to an automatic run."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from anishift.application.artifacts import ArtifactKind, ArtifactLifetime, ArtifactState
from anishift.application.intents import ProductKind
from anishift.application.planner import auto_group_products
from anishift.application.selection import group_is_ready
from anishift.platform.directory_watch import source_is_available
from anishift.utils.logger import get_logger

if TYPE_CHECKING:
    import os
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from anishift.application.control import RecipePreferences
    from anishift.application.inspection import InspectedSourceGroup, InspectedWorkspace
    from anishift.application.intents import AutoPreset

logger = get_logger(__name__)

# ── Constants ──────────────────────────────────────────────────────────────

SCAN_INTERVAL_S: Final[float] = 5.0
"""Delay between two consecutive library scans of the watch loop."""

QUIET_S: Final[float] = 10.0
"""Time a source file must stay unchanged before its group may be run."""

PARTIAL_SUFFIXES: Final[frozenset[str]] = frozenset({".!qb", ".part", ".tmp", ".crdownload"})
"""Lowercase name endings marking a transfer that is still in progress."""

_PRODUCT_ARTIFACTS: Final[Mapping[ProductKind, ArtifactKind]] = {
    ProductKind.SOURCE_SUBTITLES: ArtifactKind.SOURCE_SUBTITLES,
    ProductKind.FULL_PL: ArtifactKind.FULL_PL,
    ProductKind.SPOKEN_PL: ArtifactKind.SPOKEN_PL,
    ProductKind.DISPLAYED_PL: ArtifactKind.DISPLAYED_PL,
    ProductKind.TRANSLATED_TEXT: ArtifactKind.TRANSLATED_TEXT,
    ProductKind.NARRATION_AUDIO: ArtifactKind.NARRATION_AUDIO,
    ProductKind.MKV: ArtifactKind.FINAL_MKV,
    ProductKind.MP4: ArtifactKind.FINAL_MP4,
    ProductKind.COVER_MP4: ArtifactKind.COVER_MP4,
}
"""Artifact kind whose presence proves that one requested product already exists."""


@dataclass(frozen=True, slots=True)
class SourceSnapshot:
    """Size, modification time and first sighting of one source file."""

    path: Path
    size: int
    mtime_ns: int
    first_seen: float


def snapshot_sources(
    group: InspectedSourceGroup,
    previous: Mapping[Path, SourceSnapshot],
    now: float,
) -> tuple[SourceSnapshot, ...]:
    """Snapshot every source file of *group*, keeping `first_seen` of unchanged files."""
    snapshots: list[SourceSnapshot] = []
    for artifact in group.artifacts:
        if artifact.lifetime is not ArtifactLifetime.SOURCE or artifact.path is None:
            continue
        snapshot: SourceSnapshot | None = _snapshot_file(artifact.path, previous.get(artifact.path), now)
        if snapshot is not None:
            snapshots.append(snapshot)
    return tuple(snapshots)


def is_stable(snapshot: SourceSnapshot, now: float) -> bool:
    """Whether one source file stopped changing and no other process holds it exclusively."""
    name: str = snapshot.path.name.casefold()
    if any(name.endswith(suffix) for suffix in PARTIAL_SUFFIXES):
        return False
    if now - snapshot.first_seen < QUIET_S:
        return False
    return source_is_available(snapshot.path)


def needs_work(
    group: InspectedSourceGroup,
    preset: AutoPreset,
    recipes: RecipePreferences | None = None,
) -> bool:
    """Whether *group* may be run and still misses a product its own place asks for."""
    return group_is_ready(group) and misses_product(group, preset, recipes, frozenset({ArtifactState.READY}))


def misses_product(
    group: InspectedSourceGroup,
    preset: AutoPreset,
    recipes: RecipePreferences | None,
    present: frozenset[ArtifactState],
) -> bool:
    """Whether a product the place of *group* asks for exists in none of the *present* states."""
    requested: frozenset[ProductKind] = auto_group_products(group, preset.products, recipes).requested_products
    kinds: frozenset[ArtifactKind] = frozenset(
        artifact.kind for artifact in group.artifacts if artifact.state in present
    )
    return any(_PRODUCT_ARTIFACTS[product] not in kinds for product in requested)


def source_fingerprint(snapshots: Sequence[SourceSnapshot]) -> tuple[tuple[str, int, int], ...]:
    """Identity of one group's input: name, size and modification time of every source file."""
    return tuple(sorted((snapshot.path.name, snapshot.size, snapshot.mtime_ns) for snapshot in snapshots))


class WatchLedger:
    """What the current watch process observed and already handed to a batch window."""

    def __init__(self) -> None:
        self._snapshots: dict[str, tuple[SourceSnapshot, ...]] = {}
        self._started: dict[str, tuple[tuple[str, int, int], ...]] = {}
        self._finished: dict[str, tuple[tuple[str, int, int], ...]] = {}
        self.next_check_at: float | None = None

    def candidates(
        self,
        workspace: InspectedWorkspace,
        preset: AutoPreset,
        now: float,
        recipes: RecipePreferences | None = None,
    ) -> tuple[str, ...]:
        """Refresh every group snapshot and return the groups a batch window may take now."""
        ready: list[str] = []
        self.next_check_at = None
        for group in workspace.groups:
            snapshots: tuple[SourceSnapshot, ...] = self._refresh(group, now)
            if self._is_candidate(group, snapshots, preset, now, recipes):
                ready.append(group.group_id)
        return tuple(ready)

    def mark_started(self, group_ids: Sequence[str]) -> None:
        """Bind the groups of one batch window to the input fingerprint it was started for."""
        for group_id in group_ids:
            self._started[group_id] = source_fingerprint(self._snapshots.get(group_id, ()))
            self._finished.pop(group_id, None)

    def mark_finished(self, group_ids: Sequence[str]) -> None:
        """Bind every group of one closed batch window to the input it was run for."""
        for group_id in group_ids:
            fingerprint: tuple[tuple[str, int, int], ...] | None = self._started.pop(group_id, None)
            if fingerprint is None:
                fingerprint = source_fingerprint(self._snapshots.get(group_id, ()))
            self._finished[group_id] = fingerprint

    def _refresh(self, group: InspectedSourceGroup, now: float) -> tuple[SourceSnapshot, ...]:
        previous: dict[Path, SourceSnapshot] = {
            snapshot.path: snapshot for snapshot in self._snapshots.get(group.group_id, ())
        }
        snapshots: tuple[SourceSnapshot, ...] = snapshot_sources(group, previous, now)
        self._snapshots[group.group_id] = snapshots
        return snapshots

    def _is_candidate(
        self,
        group: InspectedSourceGroup,
        snapshots: Sequence[SourceSnapshot],
        preset: AutoPreset,
        now: float,
        recipes: RecipePreferences | None,
    ) -> bool:
        if group.group_id in self._started or not needs_work(group, preset, recipes):
            return False
        if not snapshots:
            return False
        finished: tuple[tuple[str, int, int], ...] | None = self._finished.get(group.group_id)
        if finished == source_fingerprint(snapshots):
            return False
        if not all(is_stable(snapshot, now) for snapshot in snapshots):
            self.next_check_at = now + SCAN_INTERVAL_S
            return False
        return True


def _snapshot_file(path: Path, previous: SourceSnapshot | None, now: float) -> SourceSnapshot | None:
    try:
        stat: os.stat_result = path.stat()
    except OSError:
        logger.debug("Skipped a watched source that disappeared during the scan")
        return None
    first_seen: float = now
    if previous is not None and previous.size == stat.st_size and previous.mtime_ns == stat.st_mtime_ns:
        first_seen = previous.first_seen
    return SourceSnapshot(path=path, size=stat.st_size, mtime_ns=stat.st_mtime_ns, first_seen=first_seen)
