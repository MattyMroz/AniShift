"""Seasons the Anime tab shows: their titles read in the background, the place in each one and their covers."""

from __future__ import annotations

import threading
import time
import webbrowser
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from functools import partial
from types import MappingProxyType
from typing import Final, Protocol

from natsort import os_sort_keygen
from rich.text import Text

from anishift.application import COVER_HOST, BroadcastSeason, ListRow, SeasonName, SeasonTitle, entry_title
from anishift.cli.interactive.actions import HELD_KEY_S
from anishift.cli.interactive.anime_columns import Table
from anishift.cli.interactive.anime_season_view import (
    FORMAT_KINDS,
    SeasonFormat,
    SeasonOrder,
    column_widths,
    order_line,
    season_entry,
    season_heading,
    season_rows,
)
from anishift.cli.interactive.anime_state import AnimeRow
from anishift.cli.interactive.anime_texts import COMMAND_FAILED, stated
from anishift.cli.interactive.covers import CoverImages
from anishift.cli.interactive.mal_list import CoverFetcher, CoverStore, download_cover
from anishift.errors import AniShiftError
from anishift.utils.logger import get_logger

__all__ = ["SeasonCovers", "SeasonReader", "SeasonView", "opening_season"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_AHEAD: Final[timedelta] = timedelta(weeks=3)
"""Time before a season in which the first visit opens it instead of the running one."""

_FRESH_S: Final[float] = 3600.0
"""Age of one answer, a failure too, before the panel asks for that season again without R."""

_SETTLE_S: Final[float] = 0.2
"""Stay on a season before it is asked for, so held arrows do not spend the AniList limit on seasons passed by."""

_UNREAD_AHEAD: Final[int] = 4
"""Seasons after the running one a held arrow may reach before any of them is read."""

_LOADING: Final[str] = "Wczytuję sezon…"
"""Sentence of a season that is being read."""

_NOTHING_ANNOUNCED: Final[str] = "Brak zapowiedzi"
"""Sentence of a season without any title."""

_NONE_OF_FORMAT: Final[str] = "Brak tytułów w tym formacie · F następny"
"""Sentence of a season without a title of the chosen format."""

_TRY_AGAIN: Final[str] = "R spróbuj ponownie"
"""End of the sentence about a failed reading."""

_NO_TRAILER: Final[str] = "Brak zwiastuna"
"""Answer to T on a title without a trailer."""

_OPENING_TRAILER: Final[str] = "Otwieram zwiastun w przeglądarce…"
"""Answer to T on a title with a trailer."""

_NO_BROWSER: Final[str] = "Nie udało się otworzyć przeglądarki"
"""Answer when the system refuses to open the trailer."""

_NAME_KEY: Final = os_sort_keygen()
"""Alphanumeric order of titles, with numbers by value."""

_DAY_UNKNOWN: Final[int] = 32
"""Day that sorts a start known only by its month after every day of that month."""


# ── Types ─────────────────────────────────────────────────────────────────────


type Job = Callable[[], None]
"""Work that must not run on the interface thread."""


class SeasonReader(Protocol):
    """Read every title of one season, which takes seconds."""

    def __call__(self, season: BroadcastSeason, /, *, refresh: bool) -> tuple[SeasonTitle, ...]:
        """Return the titles from the most popular one, past every memory with *refresh*."""


@dataclass(slots=True)
class _Reading:
    titles: tuple[SeasonTitle, ...] | None = None
    asked_at: float | None = None
    running: bool = False
    problem: str = ""


@dataclass(frozen=True, slots=True)
class _Rows:
    titles: tuple[SeasonTitle, ...]
    known: Mapping[int, ListRow] | None
    subscribed: Collection[int]
    by_id: Mapping[int, AnimeRow]


# ── Seasons ───────────────────────────────────────────────────────────────────


def opening_season(today: date) -> BroadcastSeason:
    """Return the running season, or the next one in the three weeks before it starts."""
    return BroadcastSeason.of(today + _AHEAD)


def _place(season: BroadcastSeason) -> int:
    return season.year * len(SeasonName) + tuple(SeasonName).index(season.name)


# ── Titles ────────────────────────────────────────────────────────────────────


def _title_name(title: SeasonTitle) -> str:
    return entry_title(title.candidate.english, title.candidate.romaji)


def _start_place(title: SeasonTitle) -> tuple[bool, tuple[int, int, int]]:
    start: date | None = title.candidate.start
    if start is not None:
        return False, (start.year, start.month, start.day)
    if title.start_month is None:
        return True, (0, 0, 0)
    return False, (title.candidate.year or 0, title.start_month, _DAY_UNKNOWN)


def _of_format(titles: Iterable[SeasonTitle], chosen: SeasonFormat) -> list[SeasonTitle]:
    kinds: frozenset[str] | None = FORMAT_KINDS.get(chosen)
    return [title for title in titles if kinds is None or title.candidate.format in kinds]


def _ordered(titles: Sequence[SeasonTitle], order: SeasonOrder) -> tuple[SeasonTitle, ...]:
    match order:
        case SeasonOrder.START:
            return tuple(sorted(titles, key=_start_place))
        case SeasonOrder.TITLE:
            return tuple(sorted(titles, key=lambda title: _NAME_KEY(_title_name(title))))
        case SeasonOrder.POPULARITY:
            return tuple(titles)


# ── Covers ────────────────────────────────────────────────────────────────────


def _background(job: Job) -> None:
    threading.Thread(target=job, name="anishift-season-covers", daemon=True).start()


def _download(address: str) -> bytes | None:
    return download_cover(address, hosts={COVER_HOST})


class SeasonCovers:
    """Fetch the covers of the shown season ahead, the visible ones first, and keep them apart from the resident's."""

    def __init__(
        self,
        store: CoverStore,
        invalidate: Callable[[], None],
        *,
        download: Callable[[str], bytes | None] = _download,
        run: Callable[[Job], None] = _background,
    ) -> None:
        self.images: CoverImages = store.images
        self._fetcher: CoverFetcher = CoverFetcher(store.directory, download, run, invalidate)
        self._addresses: dict[int, str] = {}
        self._filled: tuple[SeasonTitle, ...] | None = None

    def stored(self, anilist_ids: Iterable[int | None]) -> tuple[int | None, ...]:
        """Return the entries whose covers are on the disk, with None in place of the others."""
        stored: frozenset[int] = self._fetcher.stored()
        return tuple(item if item in stored else None for item in anilist_ids)

    def slot(self, anilist_ids: Iterable[int | None], room: int) -> tuple[int, int] | None:
        """Take the largest cover slot of at most *room* rows, or None when no entry has a cover to wait for."""
        box: tuple[int, int] | None = next((item for item in self.images.boxes() if item[1] <= room), None)
        if box is None or not any(item in self._addresses for item in anilist_ids):
            return None
        self.images.resize(box[1])
        return box

    def retry_failed(self) -> None:
        """Let the covers that could not be fetched be asked for again."""
        self._fetcher.retry_failed()

    def learn(self, titles: Iterable[SeasonTitle]) -> None:
        """Remember where the covers of *titles* are."""
        self._addresses |= {
            title.candidate.anilist_id: title.candidate.cover_url for title in titles if title.candidate.cover_url
        }

    def fetch(self, season: Iterable[SeasonTitle], shown: tuple[SeasonTitle, ...], visible: range, centre: int) -> None:
        """Fetch the covers of the *visible* rows from *centre* outwards, then of all *shown* titles and the season."""
        if not self.images.boxes() or not shown:
            return
        near: list[int] = [
            shown[index].candidate.anilist_id for index in sorted(visible, key=lambda index: abs(index - centre))
        ]
        self._fetcher.want(self._known(near))
        if shown is not self._filled:
            self._filled = shown
            outwards: list[int] = sorted(range(len(shown)), key=lambda index: abs(index - centre))
            self._fetcher.fill(
                self._known(
                    [
                        *(shown[index].candidate.anilist_id for index in outwards),
                        *(title.candidate.anilist_id for title in season),
                    ]
                )
            )
        self.images.prepare(item for item in self.stored(near) if item is not None)

    def _known(self, anilist_ids: Iterable[int]) -> list[tuple[int, str]]:
        return [(item, self._addresses[item]) for item in anilist_ids if item in self._addresses]


# ── View ──────────────────────────────────────────────────────────────────────


class SeasonView:
    """Hold the shown season, its format, order and cursor; *lock* guards it, because a reading ends on its thread."""

    def __init__(  # noqa: PLR0913 - one parameter for each thing it borrows from the Anime tab
        self,
        read: SeasonReader,
        lock: threading.RLock,
        *,
        clock: Callable[[], float],
        run: Callable[[Job], None],
        changed: Callable[[], None],
        tell: Callable[[str], None],
        covers: SeasonCovers | None = None,
        open_browser: Callable[[str], bool] = webbrowser.open,
    ) -> None:
        self._read_titles: SeasonReader = read
        self._lock: threading.RLock = lock
        self._clock: Callable[[], float] = clock
        self._run: Callable[[Job], None] = run
        self._changed: Callable[[], None] = changed
        self._tell: Callable[[str], None] = tell
        self._open_browser: Callable[[str], bool] = open_browser
        self.covers: SeasonCovers | None = covers
        self.season: BroadcastSeason | None = None
        self.format: SeasonFormat = SeasonFormat.TV
        self.order: SeasonOrder = SeasonOrder.POPULARITY
        self.shown: tuple[SeasonTitle, ...] = ()
        self.cursor: int = 0
        self._readings: dict[BroadcastSeason, _Reading] = {}
        self._chosen: dict[BroadcastSeason, int] = {}
        self._rows: _Rows | None = None
        self._measured: tuple[_Rows, Table, tuple[int, ...]] | None = None
        self._ended: bool = False
        self._trailer: tuple[str, float] = ("", 0.0)

    # ── Seasons ───────────────────────────────────────────────────────────────

    def open(self) -> None:
        """Show the season seen last, at first the one the owner chooses from now."""
        if self.season is None:
            self.season = opening_season(self._today())
        if self.covers is not None:
            self.covers.retry_failed()
        self._ask()
        self._arrange()

    def step(self, direction: int) -> None:
        """Show the season before or after the shown one at once, whatever is still being read."""
        if self.season is None or (direction > 0 and self.last):
            return
        self.season = self.season.previous() if direction < 0 else self.season.following()
        self.cursor = 0
        self._ask(settle_s=_SETTLE_S)
        self._arrange()

    def refresh(self) -> None:
        """Ask AniList for the shown season again."""
        if self.covers is not None:
            self.covers.retry_failed()
        self._ask(refresh=True)

    def end(self) -> None:
        """Ask for nothing more, because a new connection would start the resident that has just ended."""
        self._ended = True

    @property
    def last(self) -> bool:
        """Whether AniList has nothing after the shown season, or it is too far ahead to go on before it is read."""
        if self.season is None or self._reading.titles:
            return False
        ahead: int = _place(self.season) - _place(BroadcastSeason.of(self._today()))
        return ahead >= (_UNREAD_AHEAD if self._reading.titles is None else 1)

    def _today(self) -> date:
        return date.fromtimestamp(self._clock())

    @property
    def _reading(self) -> _Reading:
        return _Reading() if self.season is None else self._readings.get(self.season) or _Reading()

    def _ask(self, *, refresh: bool = False, settle_s: float = 0.0) -> None:
        if self.season is None or self._ended:
            return
        reading: _Reading = self._readings.setdefault(self.season, _Reading())
        now: float = self._clock()
        fresh: bool = reading.asked_at is not None and now - reading.asked_at < _FRESH_S
        if reading.running or (fresh and not refresh):
            return
        reading.running, reading.asked_at, reading.problem = True, now, ""
        self._run(partial(self._read, self.season, reading, refresh=refresh, settle_s=settle_s))

    def _read(self, season: BroadcastSeason, reading: _Reading, *, refresh: bool, settle_s: float) -> None:
        if settle_s:
            time.sleep(settle_s)
        with self._lock:
            if self._ended or (settle_s and season != self.season):
                reading.running, reading.asked_at = False, None
                return
        titles: tuple[SeasonTitle, ...] | None = None
        problem: str = ""
        try:
            titles = self._read_titles(season, refresh=refresh)
        except Exception as error:  # noqa: BLE001 - the worker shows every failure instead of loading for ever
            logger.warning("A season was not read", error_class=type(error).__name__)
            problem = stated(error)[0] if isinstance(error, (AniShiftError, OSError)) else COMMAND_FAILED
        with self._lock:
            reading.running, reading.problem = False, problem
            if titles is not None:
                reading.titles = titles
                if self.covers is not None:
                    self.covers.learn(titles)
            if season == self.season:
                self._arrange()
        self._changed()

    # ── Titles ────────────────────────────────────────────────────────────────

    def choose_format(self, chosen: SeasonFormat) -> None:
        """Show the titles of another format from the top."""
        if chosen is self.format:
            return
        self.format = chosen
        if self.season is not None:
            self._chosen.pop(self.season, None)
        self.cursor = 0
        self._arrange()

    def next_format(self) -> None:
        """Show the titles of the format that follows."""
        formats: tuple[SeasonFormat, ...] = tuple(SeasonFormat)
        self.choose_format(formats[(formats.index(self.format) + 1) % len(formats)])

    def next_order(self) -> None:
        """Order the titles in the way that follows; the cursor stays on the title it was moved to, else at the top."""
        orders: tuple[SeasonOrder, ...] = tuple(SeasonOrder)
        self.order = orders[(orders.index(self.order) + 1) % len(orders)]
        self._arrange()

    def point(self, index: int) -> None:
        """Put the cursor on the shown row *index*."""
        if self.season is not None and index < len(self.shown):
            self.cursor = index
            self._chosen[self.season] = self.shown[index].candidate.anilist_id

    def chosen(self) -> SeasonTitle | None:
        """Return the title under the cursor."""
        return self.shown[self.cursor] if self.shown else None

    def _arrange(self) -> None:
        if self.season is None:
            return
        self.shown = _ordered(_of_format(self._reading.titles or (), self.format), self.order)
        if not self.shown:
            return
        chosen: int | None = self._chosen.get(self.season)
        found: int | None = next(
            (index for index, title in enumerate(self.shown) if title.candidate.anilist_id == chosen), None
        )
        self.cursor = min(self.cursor, len(self.shown) - 1) if found is None else found

    # ── Trailer ───────────────────────────────────────────────────────────────

    def watch_trailer(self) -> str:
        """Open the trailer of the chosen title once for a held key and return the sentence about it."""
        title: SeasonTitle | None = self.chosen()
        if title is None:
            return ""
        address: str | None = title.trailer_url()
        if address is None:
            return _NO_TRAILER
        last, at = self._trailer
        now: float = time.monotonic()
        self._trailer = (address, now)
        if address != last or now - at >= HELD_KEY_S:
            self._run(partial(self._open_trailer, address))
        return _OPENING_TRAILER

    def _open_trailer(self, address: str) -> None:
        opened: bool = False
        try:
            opened = self._open_browser(address)
        except (webbrowser.Error, OSError) as error:
            logger.warning("A trailer was not opened", error_class=type(error).__name__)
        if not opened:
            self._tell(_NO_BROWSER)

    # ── Frame ─────────────────────────────────────────────────────────────────

    def entry(self) -> Text:
        """Return the line of the search screen that opens the season shown last, at first the one *open* takes."""
        return season_entry(self.season or opening_season(self._today()))

    def heading(self) -> Text | None:
        """Return the line with the shown season between its neighbours."""
        return None if self.season is None else season_heading(self.season, last=self.last)

    def subheading(self, width: int) -> Text:
        """Return the line with the formats and the order."""
        titles: tuple[SeasonTitle, ...] = self._reading.titles or ()
        counts: Mapping[SeasonFormat, int] = (
            {value: len(_of_format(titles, value)) for value in SeasonFormat} if titles else MappingProxyType({})
        )
        return order_line(self.format, counts, self.order, width)

    @property
    def failed(self) -> bool:
        """Whether the last reading of the shown season failed."""
        return bool(self._reading.problem)

    def status(self) -> str:
        """Return the sentence about the reading of the shown season, empty when nothing is wrong or under way."""
        reading: _Reading = self._reading
        if reading.running:
            return _LOADING
        return f"{reading.problem} · {_TRY_AGAIN}" if reading.problem else ""

    def empty(self) -> str:
        """Return why no title is shown."""
        titles: tuple[SeasonTitle, ...] | None = self._reading.titles
        if titles:
            return _NONE_OF_FORMAT
        return self.status() or (_LOADING if titles is None else _NOTHING_ANNOUNCED)

    def rows(self, known: Mapping[int, ListRow] | None, subscribed: Collection[int]) -> tuple[AnimeRow, ...]:
        """Return the rows of the shown titles, built again only after the titles or the owner's lists changed."""
        built: _Rows | None = self._built(known, subscribed)
        return () if built is None else tuple(built.by_id[title.candidate.anilist_id] for title in self.shown)

    def widths(self, table: Table) -> tuple[int, ...]:
        """Return the widths of the columns of *table* over the whole season, the same for every format."""
        rows: _Rows | None = self._rows
        if rows is None or not self.shown:
            return ()
        if self._measured is None or self._measured[0] is not rows or self._measured[1] is not table:
            self._measured = rows, table, column_widths(rows.by_id.values(), table)
        return self._measured[2]

    def _built(self, known: Mapping[int, ListRow] | None, subscribed: Collection[int]) -> _Rows | None:
        titles: tuple[SeasonTitle, ...] | None = self._reading.titles
        if self.season is None or not titles:
            return None
        held: _Rows | None = self._rows
        if held is not None and held.titles is titles and held.known is known and held.subscribed == subscribed:
            return held
        rows: tuple[AnimeRow, ...] = season_rows(titles, self.season, known, subscribed)
        by_id: dict[int, AnimeRow] = {title.candidate.anilist_id: row for title, row in zip(titles, rows, strict=True)}
        self._rows = _Rows(titles, known, subscribed, by_id)
        return self._rows

    def fetch_covers(self, visible: range, centre: int) -> None:
        """Fetch the covers of the *visible* rows from *centre* outwards, then of the rest of the season."""
        if self.covers is not None:
            self.covers.fetch(self._reading.titles or (), self.shown, visible, centre)
