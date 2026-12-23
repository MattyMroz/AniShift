"""MyAnimeList numbers of AniList entries, and what is remembered about downloaded titles outside the owner's list."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Final, Literal

from anishift.services.mal import MalTitle

__all__ = ["Ids", "Pair"]

# ── Constants ─────────────────────────────────────────────────────────────────

_MISSING_KEPT: Final[timedelta] = timedelta(days=7)
"""Time a missing pair is remembered before it is asked for again."""

_PAIR_KEPT: Final[timedelta] = timedelta(days=30)
"""Time a known pair is used before the bridge is asked whether it still holds."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Pair:
    """MyAnimeList number of one AniList entry, ``None`` when the bridge knows none."""

    mal_id: int | None
    asked_at: datetime


@dataclass(frozen=True, slots=True)
class Ids:
    """Known pairs of numbers, the data of downloaded titles outside the list and the titles hidden from the tab."""

    entries: Mapping[int, Pair] = field(default_factory=dict)
    """Pair of each AniList entry by its number."""
    unpaired: Mapping[int, datetime] = field(default_factory=dict)
    """MyAnimeList numbers without an AniList entry, with the moment of the answer."""
    titles: Mapping[int, MalTitle] = field(default_factory=dict, repr=False)
    """Data read once from MyAnimeList for a downloaded title outside the list."""
    hidden: frozenset[int] = frozenset()
    """MyAnimeList numbers the owner removed, so a download does not bring them back to the tab."""
    schema_version: Literal[1] = 1

    # ── Pairs ─────────────────────────────────────────────────────────────────

    def mal_id(self, anilist_id: int) -> int | None:
        """Return the known MyAnimeList number of one AniList entry."""
        pair: Pair | None = self.entries.get(anilist_id)
        return None if pair is None else pair.mal_id

    def anilist_id(self, mal_id: int) -> int | None:
        """Return the known AniList entry of one MyAnimeList title, the last paired one when there are more."""
        return next((number for number in reversed(tuple(self.entries)) if self.mal_id(number) == mal_id), None)

    def asks_entry(self, anilist_id: int, now: datetime) -> bool:
        """Return whether the pair of one AniList entry has to be asked for, or asked for again."""
        pair: Pair | None = self.entries.get(anilist_id)
        return pair is None or _expired(pair.asked_at, now, _MISSING_KEPT if pair.mal_id is None else _PAIR_KEPT)

    def old_pairs(self, now: datetime) -> tuple[int, ...]:
        """Return the AniList entries whose known number has to be checked again."""
        return tuple(
            number for number, pair in self.entries.items() if pair.mal_id is not None and self.asks_entry(number, now)
        )

    def asks_title(self, mal_id: int, now: datetime) -> bool:
        """Return whether the AniList entry of one MyAnimeList title still has to be asked for."""
        asked_at: datetime | None = self.unpaired.get(mal_id)
        return asked_at is None or _expired(asked_at, now, _MISSING_KEPT)

    def with_pair(self, anilist_id: int, mal_id: int | None, now: datetime) -> Ids:
        """Return the numbers with the answer about one AniList entry, which stays in its place when nothing changed."""
        entries: dict[int, Pair] = dict(self.entries)
        if self.mal_id(anilist_id) != mal_id:
            entries.pop(anilist_id, None)
        return replace(self, entries={**entries, anilist_id: Pair(mal_id, now)})

    def without_entry(self, mal_id: int, now: datetime) -> Ids:
        """Return the numbers with the answer that one MyAnimeList title has no AniList entry."""
        return replace(self, unpaired={**self.unpaired, mal_id: now})

    def without_title(self, mal_id: int, now: datetime) -> Ids:
        """Return the numbers after MyAnimeList said that it does not have the title *mal_id*."""
        entries: dict[int, Pair] = {
            number: Pair(None, now) if pair.mal_id == mal_id else pair for number, pair in self.entries.items()
        }
        return replace(self, entries=entries)

    # ── Titles ────────────────────────────────────────────────────────────────

    def with_title(self, title: MalTitle) -> Ids:
        """Return the numbers with the data of one title."""
        return replace(self, titles={**self.titles, title.mal_id: title})

    def with_hidden(self, mal_ids: Iterable[int]) -> Ids:
        """Return the numbers with *mal_ids* kept out of the tab."""
        return replace(self, hidden=self.hidden.union(mal_ids))

    def with_shown(self, mal_ids: Iterable[int]) -> Ids:
        """Return the numbers with *mal_ids* allowed in the tab again."""
        return replace(self, hidden=self.hidden.difference(mal_ids))


def _expired(asked_at: datetime, now: datetime, kept: timedelta) -> bool:
    return not timedelta() <= now - asked_at <= kept
