"""The MyAnimeList list of one kind as the Lista tab shows it: entries, filter, order, marks and cursor."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Any, Final

from natsort import os_sort_keygen

from anishift.application import ListPage, ListRow, MalKind, MalListed, MalSeason, MalStatus, MalTitle, title_matches
from anishift.cli.interactive.mal_list_edit import Message, Operation
from anishift.cli.interactive.mal_list_view import WORDS, ListFilter, ListOrder, column_widths, shown_name

__all__ = ["Found", "KindView"]

# ── Constants ─────────────────────────────────────────────────────────────────

_NAME_KEY: Final = os_sort_keygen()
"""Alphanumeric order of titles, with numbers by value."""

_SEASON_ORDER: Final[Mapping[str, int]] = MappingProxyType({"winter": 0, "spring": 1, "summer": 2, "fall": 3})
"""Order of the seasons inside one year."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class Found:
    """Titles found in MyAnimeList and the place on the owner's list to return to."""

    text: str
    back: tuple[int, int, int | None]
    titles: tuple[MalTitle, ...] | None = None
    problem: str = ""


# ── Order ─────────────────────────────────────────────────────────────────────


def _sorted(entries: Iterable[ListRow], order: ListOrder, places: Mapping[str, int]) -> list[ListRow]:
    by_name: list[ListRow] = sorted(entries, key=lambda row: places[shown_name(row.title)])
    if order is ListOrder.TITLE:
        return by_name
    known: list[ListRow] = [row for row in by_name if _value(row, order) is not None]
    unknown: list[ListRow] = [row for row in by_name if _value(row, order) is None]
    known.sort(key=lambda row: _value(row, order), reverse=order is not ListOrder.REMAINING)
    ordered: list[ListRow] = [*known, *unknown]
    return sorted(ordered, key=_urgency) if order is ListOrder.DEFAULT else ordered


def _urgency(row: ListRow) -> int:
    if row.listed is None:
        return 0
    if row.local is not None and (row.local.downloaded or 0) > (row.listed.progress or 0):
        return 1
    return 2 if row.title.airing or (row.local is not None and row.local.subscribed) else 3


def _value(row: ListRow, order: ListOrder) -> Any:
    listed: MalListed = row.listed or MalListed()
    match order:
        case ListOrder.SCORE:
            return listed.score or None
        case ListOrder.MEAN:
            return row.title.mean
        case ListOrder.AIRED:
            return row.title.start_date
        case ListOrder.SEASON:
            season: MalSeason | None = row.title.season
            return None if season is None else (season.year, _SEASON_ORDER.get(season.name, -1))
        case ListOrder.REMAINING:
            return None if row.title.parts is None else max(row.title.parts - (listed.progress or 0), 0)
        case _:
            return listed.updated_at


def _in_filter(row: ListRow, chosen: ListFilter) -> bool:
    if chosen is ListFilter.ALL:
        return True
    if row.listed is None:
        return chosen is ListFilter.CURRENT
    return row.listed.status is MalStatus(chosen.value)


def _counted(entries: Sequence[ListRow]) -> dict[ListFilter, int]:
    counts: dict[ListFilter, int] = dict.fromkeys(ListFilter, 0)
    counts[ListFilter.ALL] = len(entries)
    for row in entries:
        if row.listed is None:
            counts[ListFilter.CURRENT] += 1
        elif row.listed.status is not None:
            counts[ListFilter(row.listed.status.value)] += 1
    return counts


# ── View ──────────────────────────────────────────────────────────────────────


class KindView:
    """Hold the list of one *kind* and the place in it, so the other kind can be shown in between."""

    def __init__(self, kind: MalKind) -> None:
        self.kind: MalKind = kind
        self.page: ListPage | None = None
        self.attempted: datetime | None = None
        self.unrefreshed: str = ""
        self.filter: ListFilter = ListFilter.CURRENT
        self.order: ListOrder = ListOrder.DEFAULT
        self.query: str = ""
        self.found: Found | None = None
        self.base: dict[int, ListRow] = {}
        """Entries as the resident last answered them."""
        self.rows: dict[int, ListRow] = {}
        """Entries with every change that still waits for an answer."""
        self.held: dict[int, ListRow] = {}
        """Changed entries as they were before, which keep their old place until the owner looks at the list anew."""
        self.marks: set[int] = set()
        self.lost_marks: Message | None = None
        """What the owner has to know before the next change, when its entries went away without a key."""
        self.lost_told: bool = False
        self.lost_cursor: bool = False
        """Whether only the entry under the cursor went away, so any other choice of a row ends the warning."""
        self.matched: list[ListRow] = []
        self.counts: dict[ListFilter, int] = dict.fromkeys(ListFilter, 0)
        self.shown: list[ListRow] = []
        self.widths: tuple[int, ...] = ()
        self.chosen_id: int | None = None
        self.cursor: int = 0
        self.offset: int = 0
        self.follow: bool = True
        self.visible: int = 1
        self._places: dict[str, int] = {}

    # ── Entries ───────────────────────────────────────────────────────────────

    def adopt(self, page: ListPage) -> None:
        """Take the entries the resident answered with; `overlay` shows them."""
        self.page = page
        self.base = {row.title.mal_id: row for row in page.entries}

    def overlay(self, sending: Iterable[Operation]) -> frozenset[int]:
        """Show the resident's entries with every change it has not answered yet and return the marks lost by it."""
        rows: dict[int, ListRow] = dict(self.base)
        for operation in sending:
            if operation.kind is self.kind:
                operation.put_on(rows)
        if rows == self.rows:
            return frozenset()
        self.rows = rows
        names: set[str] = {shown_name(row.title) for row in rows.values()}
        if names != self._places.keys():
            self._places = {name: place for place, name in enumerate(sorted(names, key=_NAME_KEY))}
        return self.arrange()

    def hold(self, mal_ids: Iterable[int]) -> None:
        """Keep the entries about to change at their places."""
        for mal_id in mal_ids:
            if mal_id in self.rows:
                self.held.setdefault(mal_id, self.rows[mal_id])

    def arrange(self) -> frozenset[int]:
        """Filter and sort the list and return the marks lost by it.

        The cursor stays on its title and screen line, and waits while no row is shown.
        """
        before: int = self.cursor
        lost: frozenset[int] = frozenset()
        if self.found is None:
            lost = self._arrange_list()
        else:
            titles: tuple[MalTitle, ...] = self.found.titles or ()
            self.shown = [self.rows.get(title.mal_id) or ListRow(title, None) for title in titles]
        self.widths = column_widths(self.shown, found=self.found is not None)
        if not self.shown:
            return lost
        found: int | None = self.place(self.chosen_id)
        if found is None:
            self.point(min(before, len(self.shown) - 1))
            return lost
        self.point(found)
        self.offset = max(self.offset + found - before, 0)
        return lost

    def _arrange_list(self) -> frozenset[int]:
        """Order the list with a changed entry at its old place, so a repeated key never lands on its neighbour."""
        entries: Iterable[ListRow] = self.rows.values()
        self.matched = [row for row in entries if title_matches(row.title, self.query)] if self.query else list(entries)
        self.counts = _counted(self.matched)
        settled: Iterable[ListRow] = (self.held.get(row.title.mal_id, row) for row in self.matched)
        ordered: list[ListRow] = _sorted(
            (row for row in settled if _in_filter(row, self.filter)), self.order, self._places
        )
        self.shown = [self.rows[row.title.mal_id] for row in ordered]
        lost: frozenset[int] = frozenset(
            self.marks - {row.title.mal_id for row in self.shown if row.listed is not None}
        )
        self.marks -= lost
        return lost

    def settle(self) -> None:
        """Let the changed entries move to where the filter and the order put them now, as the owner asked."""
        self.held.clear()
        self.follow = True
        self.arrange()
        self.lost_marks = None
        self.lost_cursor = False

    def forget_cursor(self) -> None:
        """End the warning about the entry under the cursor, because the owner chose where to go."""
        if self.lost_cursor:
            self.lost_marks = None
            self.lost_cursor = False

    # ── Choice ────────────────────────────────────────────────────────────────

    def search(self, query: str) -> None:
        """Show only the titles whose names contain *query*."""
        self.query = query.strip()
        self.settle()

    def choose(self, chosen: ListFilter) -> None:
        """Show the entries of another filter from its top."""
        if chosen is self.filter:
            return
        self.filter = chosen
        self.to_top()
        self.settle()

    def next_filter(self) -> None:
        """Show the entries of the filter that follows."""
        filters: tuple[ListFilter, ...] = tuple(ListFilter)
        self.choose(filters[(filters.index(self.filter) + 1) % len(filters)])

    def next_order(self) -> None:
        """Order the entries in the way that follows."""
        orders: tuple[ListOrder, ...] = tuple(WORDS[self.kind].orders)
        self.order = orders[(orders.index(self.order) + 1) % len(orders)]
        self.settle()

    def open_search(self, text: str) -> Found:
        """Replace the list with the titles MyAnimeList finds for *text* and return the place for them."""
        back: tuple[int, int, int | None] = (self.cursor, self.offset, self.chosen_id)
        self.found = Found(text, back if self.found is None else self.found.back)
        self.to_top()
        self.arrange()
        return self.found

    def close_search(self) -> frozenset[int]:
        """Return to the list at its old place and return the marks lost meanwhile."""
        if self.found is not None:
            self.cursor, self.offset, self.chosen_id = self.found.back
        self.found = None
        self.follow = True
        return self.arrange()

    def mark(self, *, every: bool) -> None:
        """Mark the entry under the cursor or *every* shown one, or take the marks off; titles to add have none."""
        listed: set[int] = {row.title.mal_id for row in self.shown if row.listed is not None}
        if every:
            self.marks = set() if listed <= self.marks else listed
        elif self.shown:
            self.marks ^= {self.shown[self.cursor].title.mal_id} & listed

    def pointed(self) -> ListRow | None:
        """Return the list entry a change would reach only because the cursor stands on it."""
        return self.shown[self.cursor] if self.shown and self.found is None and not self.marks else None

    def targets(self) -> list[ListRow]:
        """Return the marked entries in the order of the table, or the one under the cursor."""
        if self.marks and self.found is None:
            return [row for row in self.shown if row.title.mal_id in self.marks]
        return self.shown[self.cursor : self.cursor + 1]

    # ── Cursor ────────────────────────────────────────────────────────────────

    def place(self, mal_id: int | None) -> int | None:
        """Return the index of one shown title."""
        return next((index for index, row in enumerate(self.shown) if row.title.mal_id == mal_id), None)

    def point(self, index: int) -> None:
        """Put the cursor on the shown row *index*."""
        self.cursor = index
        self.chosen_id = self.shown[index].title.mal_id

    def to_top(self) -> None:
        """Forget the place in the list."""
        self.cursor = self.offset = 0
        self.chosen_id = None

    def move(self, key: str) -> None:
        """Move the cursor by one moving *key*."""
        count: int = len(self.shown)
        self.follow = True
        if not count:
            return
        if key in {"home", "end"}:
            self.point(0 if key == "home" else count - 1)
        elif key in {"up", "down"}:
            self.point((self.cursor + (-1 if key == "up" else 1)) % count)
        else:
            step: int = -self.visible if key == "pageup" else self.visible
            self.point(min(max(self.cursor + step, 0), count - 1))
