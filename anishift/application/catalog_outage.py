"""Know which subscriptions and Library series were last read from saved AniList answers."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Final

from anishift.utils.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable

    from anishift.application.acquisition import ListingRead
    from anishift.application.episode_selection import LibraryGraph
    from anishift.application.subscription_targets import SubscriptionRecord

__all__ = ["RECHECK_AFTER", "CatalogOutage"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

RECHECK_AFTER: Final[timedelta] = timedelta(minutes=15)
"""Time after a read of saved answers when a subscription or a Library series is read again."""


# ── Outages ───────────────────────────────────────────────────────────────────


class CatalogOutage:
    """Last reads from saved AniList answers that wait for a live one, kept in memory only."""

    def __init__(self) -> None:
        """Start without any read of saved answers."""
        self._moments: dict[str, datetime] = {}
        self._series: frozenset[int] = frozenset()

    @property
    def series(self) -> frozenset[int]:
        """Library entries whose series wait for a live answer."""
        return self._series

    def record_series(self, anilist_ids: Collection[int], graph: LibraryGraph | None) -> None:
        """Remember whether one Library read used saved answers; a failed read changes nothing."""
        if graph is None:
            return
        self._series = self._series - set(anilist_ids) if graph.as_of is None else self._series | set(anilist_ids)

    def record(self, subscription_id: str, read: ListingRead | None) -> None:
        """Remember whether one check used saved answers; a check without a listing changes nothing."""
        if read is None:
            return
        if read.listing.catalog_as_of is None:
            self._moments.pop(subscription_id, None)
        else:
            self._moments[subscription_id] = read.listing.catalog_as_of

    def oldest(self, records: Iterable[SubscriptionRecord]) -> datetime | None:
        """Return the oldest saved answer among the active subscriptions, None when AniList answered all of them."""
        return min(
            (
                self._moments[item.subscription_id]
                for item in records
                if not item.paused and item.subscription_id in self._moments
            ),
            default=None,
        )

    def next_check(self, record: SubscriptionRecord, planned: datetime | None) -> datetime | None:
        """Return *planned*, or the earlier read that finds AniList answering again after a check on saved answers."""
        if planned is None or record.checked_at is None or record.subscription_id not in self._moments:
            return planned
        return min(planned, datetime.fromisoformat(record.checked_at) + RECHECK_AFTER)

    def report(self, subscription_ids: Collection[str]) -> None:
        """Log one warning about a finished round in which some subscriptions used saved answers."""
        moments: list[datetime] = [self._moments[item] for item in subscription_ids if item in self._moments]
        if moments:
            logger.warning(
                "Subscriptions checked on saved AniList data",
                provider="anilist",
                subscriptions=len(moments),
                checked=len(subscription_ids),
                saved_at=min(moments).isoformat(),
            )
