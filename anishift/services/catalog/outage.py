"""AniList catalog that answers from the last saved AniList answers while AniList fails."""

from __future__ import annotations

import time
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Final

from anishift.services.catalog.anilist import (
    DEFAULT_SEARCH_LIMIT,
    DEFAULT_TIMEOUT_S,
    FRANCHISE_QUERY,
    SCHEDULE_QUERY,
    AniListCatalog,
    candidate_from_node,
    franchise_nodes,
    graph_prequels,
    read_franchise,
    read_library,
    read_schedule,
)
from anishift.services.catalog.errors import TitleCatalogError, TitleNotFoundError
from anishift.services.catalog.saved import SavedAnswers
from anishift.utils.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence
    from datetime import datetime
    from pathlib import Path

    import httpx

    from anishift.application.cancellation import CancellationToken
    from anishift.application.episode_selection import FranchiseGraph, LibraryGraph
    from anishift.services.catalog.anilist import _CatalogFailure
    from anishift.services.catalog.saved import SavedAnswer
    from anishift.services.catalog.types import PrequelEntry, SeasonAiring, TitleCandidate

__all__ = ["OUTAGE_PAUSE_S", "SavedAniListCatalog"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

OUTAGE_PAUSE_S: Final[float] = 60.0
"""Time after a failed request during which a saved answer is used without asking AniList again."""


# ── Types ─────────────────────────────────────────────────────────────────────


class _NotSavedError(Exception):
    """A page needs an answer that was never saved."""


# ── Catalogs ──────────────────────────────────────────────────────────────────


class SavedAniListCatalog(AniListCatalog):
    """Save every franchise node and schedule AniList answers, and use them only when AniList fails."""

    def __init__(
        self,
        http: httpx.Client,
        directory: Path,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Bind the catalog to the caller-owned HTTP client and the directory of saved answers."""
        super().__init__(http, timeout_s=timeout_s)
        self._nodes: SavedAnswers = SavedAnswers(directory, "franchise", FRANCHISE_QUERY, clock=clock)
        self._schedules: SavedAnswers = SavedAnswers(directory, "schedule", SCHEDULE_QUERY, clock=clock)
        self._clock: Callable[[], float] = clock
        self._paused_until: float = 0.0

    def search(self, text: str, *, limit: int = DEFAULT_SEARCH_LIMIT) -> tuple[TitleCandidate, ...]:
        """Return the candidates AniList proposes, or the saved titles containing *text* when it fails."""
        try:
            return super().search(text, limit=limit)
        except TitleCatalogError:
            found: tuple[TitleCandidate, ...] = self._saved_titles(text, limit)
            if not found:
                raise
        logger.info("Saved AniList answers used", provider="anilist", kind="search", count=len(found))
        return found

    def prequel_episodes(self, candidate: TitleCandidate) -> tuple[PrequelEntry, ...]:
        """Return every entry airing before *candidate*, from its saved graph when AniList fails."""
        try:
            return super().prequel_episodes(candidate)
        except TitleNotFoundError:
            raise
        except TitleCatalogError:
            graph: FranchiseGraph | None = self._saved_franchise(candidate.anilist_id)
            if graph is None:
                raise
        return graph_prequels(graph, candidate)

    def franchise(self, anilist_id: int, *, cancel: CancellationToken | None = None) -> FranchiseGraph:
        """Fetch the franchise graph, or return the saved one while AniList fails."""
        saved: FranchiseGraph | None = self._saved_franchise(anilist_id) if self._paused() else None
        if saved is not None:
            return saved
        try:
            return super().franchise(anilist_id, cancel=cancel)
        except TitleCatalogError:
            if not self._paused() and self._removed(anilist_id):
                raise
            saved = self._saved_franchise(anilist_id)
            if saved is None:
                raise
        return saved

    def library_graph(self, anilist_ids: Collection[int]) -> LibraryGraph:
        """Fetch the shared graph of many entries, or join the saved answers of those it can when AniList fails."""
        try:
            return super().library_graph(anilist_ids)
        except TitleCatalogError:
            graph: LibraryGraph | None = self._saved_library(anilist_ids)
            if graph is None:
                raise
        return graph

    def airing_schedule(self, anilist_id: int) -> SeasonAiring:
        """Read the episode dates of one season, or return the saved ones while AniList fails."""
        saved: SeasonAiring | None = self.saved_schedule(anilist_id) if self._paused() else None
        if saved is not None:
            return saved
        pages: list[Mapping[str, Any]] = []

        def read(page: int) -> Mapping[str, Any]:
            pages.append(self._schedule_answer(anilist_id, page))
            return pages[-1]

        try:
            schedule: SeasonAiring = read_schedule(anilist_id, read)
        except TitleNotFoundError:
            raise
        except TitleCatalogError:
            saved = self.saved_schedule(anilist_id)
            if saved is None:
                raise
            return saved
        if schedule.episodes or not self._keeps_dates(anilist_id):
            self._schedules.save({anilist_id: pages})
        return schedule

    def saved_schedule(self, anilist_id: int) -> SeasonAiring | None:
        """Return the saved episode dates of one season without asking AniList."""
        schedule: SeasonAiring | None = self._replayed_schedule(anilist_id)
        if schedule is not None and schedule.as_of is not None:
            self._log_used("schedule", anilist_id, schedule.as_of)
        return schedule

    def _replayed_schedule(self, anilist_id: int) -> SeasonAiring | None:
        answer: SavedAnswer | None = self._schedules.read(anilist_id)
        if answer is None or not isinstance(answer.value, list):
            return None
        pages: list[Any] = answer.value

        def read(page: int) -> Mapping[str, Any]:
            if page > len(pages) or not isinstance(pages[page - 1], dict):
                raise _NotSavedError
            data: Mapping[str, Any] = pages[page - 1]
            return data

        try:
            schedule: SeasonAiring = read_schedule(anilist_id, read)
        except _NotSavedError, TitleCatalogError:
            return None
        return replace(schedule, as_of=answer.saved_at)

    def _keeps_dates(self, anilist_id: int) -> bool:
        saved: SeasonAiring | None = self._replayed_schedule(anilist_id)
        return not self._schedules.absent(anilist_id) if saved is None else bool(saved.episodes)

    def _paused(self) -> bool:
        return self._clock() < self._paused_until

    def _post(self, query: str, variables: Mapping[str, object]) -> Mapping[str, Any]:
        data: Mapping[str, Any] = super()._post(query, variables)
        self._paused_until = 0.0
        return data

    def _request_failed(self, failure: _CatalogFailure, status: int | None) -> TitleCatalogError:
        self._paused_until = self._clock() + OUTAGE_PAUSE_S
        return super()._request_failed(failure, status)

    def _entry_missing(self) -> TitleNotFoundError:
        self._paused_until = 0.0
        return super()._entry_missing()

    def _removed(self, anilist_id: int) -> bool:
        # A franchise page answers 200 without a removed entry, just like a faulty page; only a single read names it.
        try:
            self._media(anilist_id)
        except TitleNotFoundError:
            return True
        except TitleCatalogError:
            return False
        return False

    def _media_page(self, anilist_ids: Sequence[int]) -> Mapping[str, Any]:
        data: Mapping[str, Any] = super()._media_page(anilist_ids)
        franchise_nodes(data)
        listed: dict[int, object] = {
            node["id"]: node for node in data["Page"]["media"] if node["type"] == "ANIME" and "relations" in node
        }
        answers: dict[int, object] = {
            item: listed.get(item) for item in anilist_ids if item in listed or self._nodes.absent(item)
        }
        self._nodes.save(answers)
        return data

    def _saved_franchise(self, anilist_id: int) -> FranchiseGraph | None:
        graph: FranchiseGraph | None = self._replayed(anilist_id, anilist_id)
        if graph is None:
            graph = next(
                (
                    held
                    for start in self._nodes.ids(mentioning=anilist_id)
                    if start != anilist_id and (held := self._replayed(anilist_id, start)) is not None and held.complete
                ),
                None,
            )
        if graph is not None and graph.as_of is not None:
            self._log_used("franchise", anilist_id, graph.as_of)
        return graph

    def _replayed(self, anilist_id: int, start: int) -> FranchiseGraph | None:
        moments: list[datetime] = []

        def read(anilist_ids: Sequence[int]) -> Mapping[str, Any]:
            answers: list[SavedAnswer | None] = [self._nodes.read(item) for item in anilist_ids]
            known: list[SavedAnswer] = [item for item in answers if item is not None]
            if len(known) < len(answers):
                raise _NotSavedError
            moments.extend(item.saved_at for item in known)
            return _page(known)

        try:
            graph: FranchiseGraph = read_franchise(anilist_id, read, start=start)
        except _NotSavedError, TitleCatalogError:
            return None
        return replace(graph, as_of=min(moments))

    def _saved_library(self, anilist_ids: Collection[int]) -> LibraryGraph | None:
        moments: list[datetime] = []

        def read(page: Sequence[int]) -> Mapping[str, Any]:
            known: list[SavedAnswer] = [answer for item in page if (answer := self._nodes.read(item)) is not None]
            moments.extend(item.saved_at for item in known)
            return _page(known)

        try:
            graph: LibraryGraph = read_library(anilist_ids, read)
        except TitleCatalogError:
            return None
        found: int = sum(item in graph.nodes for item in anilist_ids)
        if not found:
            return None
        logger.info(
            "Saved AniList answers used",
            provider="anilist",
            kind="library",
            count=found,
            missing=len(anilist_ids) - found,
            age_s=round(self._age(min(moments))),
        )
        return replace(graph, as_of=min(moments))

    def _saved_titles(self, text: str, limit: int) -> tuple[TitleCandidate, ...]:
        from anishift.application.acquisition import normalize_series  # noqa: PLC0415 - acquisition imports catalogs

        wanted: str = normalize_series(text)
        if not wanted:
            return ()
        ranks: dict[int, tuple[bool, int, int]] = {}
        for saved_id in self._nodes.ids():
            for candidate in self._saved_candidates(saved_id):
                names: list[str] = [normalize_series(name) for name in (*candidate.aliases(), candidate.native or "")]
                matching: list[str] = [name for name in names if wanted in name]
                if matching:
                    ranks[candidate.anilist_id] = (
                        wanted not in matching,
                        min(len(name) for name in matching),
                        candidate.anilist_id,
                    )
        found: list[TitleCandidate] = []
        for anilist_id in sorted(ranks, key=ranks.__getitem__):
            graph: FranchiseGraph | None = self._saved_franchise(anilist_id)
            opened: TitleCandidate | None = None if graph is None else candidate_from_node(graph.nodes[anilist_id])
            if graph is not None and opened is not None:
                found.append(replace(opened, as_of=graph.as_of))
            if len(found) == limit:
                break
        return tuple(found)

    def _saved_candidates(self, saved_id: int) -> tuple[TitleCandidate, ...]:
        answer: SavedAnswer | None = self._nodes.read(saved_id)
        if answer is None:
            return ()
        try:
            nodes: Mapping[int, Mapping[str, Any]] = franchise_nodes(_page([answer]))
        except TitleCatalogError:
            return ()
        return tuple(found for node in nodes.values() if (found := candidate_from_node(node)) is not None)

    def _age(self, moment: datetime) -> float:
        return self._clock() - moment.timestamp()

    def _log_used(self, kind: str, anilist_id: int, as_of: datetime) -> None:
        logger.info(
            "Saved AniList answer used",
            provider="anilist",
            kind=kind,
            anilist_id=anilist_id,
            age_s=round(self._age(as_of)),
        )


def _page(answers: Sequence[SavedAnswer]) -> Mapping[str, Any]:
    return {"Page": {"media": [answer.value for answer in answers if answer.value is not None]}}
