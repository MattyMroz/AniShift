"""Keys, data, covers and sign-in of the Lista tab; the resident owns the list and talks to MyAnimeList."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

import httpx
from natsort import os_sort_keygen
from rich.text import Text

from anishift.application import decode_view
from anishift.application.mal_list.rules import matches
from anishift.application.mal_list.types import ListConnection, ListPage, ListRefusal, ListRow, ListStatus
from anishift.cli.interactive.actions import ScreenActions
from anishift.cli.interactive.covers import CoverImages
from anishift.cli.interactive.mal_list_view import (
    FILTER_KEY,
    ListFilter,
    ListModel,
    ListOrder,
    ListPainted,
    column_widths,
    list_actions,
    render_list,
    shown_name,
    state_parts,
)
from anishift.cli.interactive.native_image import NativeImage
from anishift.cli.interactive.text_input import TextInput
from anishift.cli.resident import ResidentSession
from anishift.errors import AniShiftError
from anishift.paths import COVER_PAYLOADS, cover_name
from anishift.platform.local_control import ControlError
from anishift.services.catalog.covers import prune_covers, store_cover, stored_covers
from anishift.services.mal import MalKind, MalListed, MalSeason, MalStatus, MalTitle
from anishift.utils.logger import get_logger

__all__ = ["COVER_HOSTS", "REREAD_AFTER", "AccountRow", "MalAccount", "MalListTab", "download_cover"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

REREAD_AFTER: Final[timedelta] = timedelta(minutes=15)
"""Age of the list copy after which the open tab asks the resident to read MyAnimeList again."""

_KIND: Final[str] = MalKind.ANIME.value
"""The only list the tab shows."""

_REFRESH_TIMEOUT_S: Final[float] = 600.0
"""Longest wait for one reading of the list; MyAnimeList gets one request per second."""

_LOGIN_TIMEOUT_S: Final[float] = 330.0
"""Longest wait for a sign-in, a little above the 300 s the resident gives the browser."""

_TICK_S: Final[float] = 1.0
"""Pace of the countdown and of the check for an old copy while the tab is open."""

COVER_HOSTS: Final[frozenset[str]] = frozenset({"cdn.myanimelist.net", "api-cdn.myanimelist.net"})
"""Hosts of the cover addresses the MAL API answers with; any other address is skipped."""

_COVER_NEIGHBOURS: Final[int] = 3
"""Rows above and below the followed one whose covers are fetched ahead."""

_COVER_BYTES: Final[int] = 2 * 1024 * 1024
"""Largest cover file accepted."""

_COVER_STORE_BYTES: Final[int] = 64 * 1024 * 1024
"""Room of the stored covers and their SIXEL payloads; the oldest go first."""

_COVER_TIMEOUT_S: Final[float] = 15.0
"""Longest wait for one cover."""

_MOVES: Final[frozenset[str]] = frozenset({"up", "down", "pageup", "pagedown", "home", "end"})
"""Keys moving the cursor."""

_NAME_KEY: Final = os_sort_keygen()
"""Alphanumeric order of titles, with numbers by value."""

_SEASON_ORDER: Final[Mapping[str, int]] = MappingProxyType({"winter": 0, "spring": 1, "summer": 2, "fall": 3})
"""Order of the seasons inside one year."""

_FIRST_READING: Final[str] = "Pierwsze czytanie listy z MyAnimeList…"
"""Empty table before the first reading ends."""

_CONNECTING: Final[str] = "Wczytuję listę…"
"""Empty table before the resident answered."""

_NO_RESIDENT: Final[str] = "Brak połączenia z procesem w tle"
"""Answer of the panel when the resident cannot be reached."""

_EMPTY_LIST: Final[str] = "Lista jest pusta"
"""Empty table of a list with no entry at all."""

_EMPTY_FILTER: Final[str] = "Brak wpisów w tym filtrze · F następny filtr"
"""Empty table of a filter with no entry."""

_NOTHING_FOUND: Final[str] = "Nic nie znaleziono"
"""Empty table of a search that matches no title."""

_FOUND_ELSEWHERE: Final[str] = "Nic nie znaleziono w tym filtrze · Wszystko: {count} (F)"
"""Empty table of a search that matches only titles of other filters."""

_REFUSALS: Final[Mapping[str, str]] = MappingProxyType(
    {
        ListRefusal.SIGNED_OUT: "Niezalogowany do MyAnimeList",
        ListRefusal.LOGIN_REQUIRED: "Logowanie MyAnimeList wygasło",
        ListRefusal.LOGIN_RUNNING: "Trwa logowanie w przeglądarce",
        ListRefusal.LOGIN_FAILED: "Logowanie do MyAnimeList nie udało się",
        ListRefusal.OTHER_ACCOUNT: "Czekają zmiany z innego konta MyAnimeList",
        ListRefusal.CHANGES_WAITING: "Czekające zmiany przepadłyby",
        ListRefusal.PAUSED: "MyAnimeList wstrzymał zapytania",
        ListRefusal.UNAVAILABLE: "MyAnimeList nie odpowiada",
        ListRefusal.REFUSED_BY_MAL: "MyAnimeList odrzucił zapytanie",
        ListRefusal.STORAGE: "Nie można odczytać albo zapisać plików listy",
        ListRefusal.STOPPING: "Proces w tle się zamyka",
    }
)
"""Polish words of the refusals a reading or a sign-in can end with."""

_SHOWN_BY_STATE: Final[frozenset[str]] = frozenset(
    {
        ListRefusal.SIGNED_OUT,
        ListRefusal.LOGIN_REQUIRED,
        ListRefusal.PAUSED,
        ListRefusal.UNAVAILABLE,
        ListRefusal.OTHER_ACCOUNT,
    }
)
"""Refusals of a reading that the connection state already tells."""


# ── Types ─────────────────────────────────────────────────────────────────────


type Job = Callable[[], None]
"""Work that must not run on the interface thread."""

type Runner = Callable[[Job], None]
"""Start one job."""


@dataclass(frozen=True, slots=True)
class AccountRow:
    """One row of the MyAnimeList sign-in screen; a row without an action only informs."""

    key: str
    label: str
    current: str = ""


# ── Failures ──────────────────────────────────────────────────────────────────


def _background(job: Job) -> None:
    threading.Thread(target=job, name="anishift-mal-tab", daemon=True).start()


def _refusal(problem: BaseException) -> str:
    reason: str = problem.reason if isinstance(problem, ControlError) else ""
    if isinstance(problem, ControlError) and problem.connection_lost:
        return _NO_RESIDENT
    return _REFUSALS.get(reason, "Polecenie listy nie powiodło się")


def _status(answer: Mapping[str, object]) -> ListStatus:
    return decode_view(ListStatus, dict(answer))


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
    seen: int = 0 if row.listed is None else row.listed.progress or 0
    if row.local is not None and (row.local.downloaded or 0) > seen:
        return 0
    return 1 if row.title.airing or (row.local is not None and row.local.subscribed) else 2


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
    return row.listed is not None and row.listed.status is MalStatus(chosen.value)


def _counted(entries: Sequence[ListRow]) -> dict[ListFilter, int]:
    counts: dict[ListFilter, int] = dict.fromkeys(ListFilter, 0)
    counts[ListFilter.ALL] = len(entries)
    for row in entries:
        if row.listed is not None and row.listed.status is not None:
            counts[ListFilter(row.listed.status.value)] += 1
    return counts


# ── Covers ────────────────────────────────────────────────────────────────────


def download_cover(address: str, client: httpx.Client | None = None) -> bytes | None:
    """Download one cover over HTTPS from a MAL host, without redirects, up to two megabytes."""
    try:
        url: httpx.URL = httpx.URL(address)
    except httpx.InvalidURL:
        return None
    if url.scheme != "https" or url.host not in COVER_HOSTS:
        logger.warning("A cover address outside the MAL hosts was skipped")
        return None
    owned: httpx.Client = client or httpx.Client()
    try:
        with owned.stream("GET", url, follow_redirects=False, timeout=_COVER_TIMEOUT_S) as response:
            if response.status_code != httpx.codes.OK:
                return None
            body: bytearray = bytearray()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > _COVER_BYTES:
                    return None
            return bytes(body)
    except httpx.HTTPError as problem:
        logger.info("A MAL cover was not downloaded", error_class=type(problem).__name__)
        return None
    finally:
        if client is None:
            owned.close()


def _sizes(directory: Path) -> dict[int, tuple[float, int]]:
    sizes: dict[int, tuple[float, int]] = {}
    for mal_id in stored_covers(directory):
        try:
            picture = (directory / cover_name(mal_id)).stat()
            extra: int = sum(item.stat().st_size for item in (directory / COVER_PAYLOADS).glob(f"{mal_id}-*"))
        except OSError:
            continue
        sizes[mal_id] = (picture.st_mtime, picture.st_size + extra)
    return sizes


def _trim(directory: Path, room: int) -> frozenset[int]:
    """Delete the oldest covers above *room* bytes and return the numbers of the deleted ones."""
    sizes: dict[int, tuple[float, int]] = _sizes(directory)
    used: int = sum(size for _moment, size in sizes.values())
    if used <= room:
        return frozenset()
    kept: set[int] = set(sizes)
    for mal_id in sorted(sizes, key=lambda item: sizes[item][0]):
        if used <= room:
            break
        kept.discard(mal_id)
        used -= sizes[mal_id][1]
    removed, _failed = prune_covers(directory, frozenset(kept))
    return removed


class _Fetcher:
    """Fetch the wanted covers on one thread, newest wish first, keeping the directory inside its room."""

    def __init__(
        self,
        directory: Callable[[], Path],
        download: Callable[[str], bytes | None],
        run: Runner,
        changed: Callable[[], None],
    ) -> None:
        self._directory: Callable[[], Path] = directory
        self._download: Callable[[str], bytes | None] = download
        self._run_job: Runner = run
        self._changed: Callable[[], None] = changed
        self._lock: threading.Lock = threading.Lock()
        self._wanted: dict[int, str] = {}
        self._failed: set[int] = set()
        self._busy: bool = False
        self._stored: set[int] | None = None

    def stored(self) -> frozenset[int]:
        with self._lock:
            if self._stored is None:
                self._stored = set(stored_covers(self._directory()))
            return frozenset(self._stored)

    def retry_failed(self) -> None:
        with self._lock:
            self._failed.clear()

    def want(self, addresses: Sequence[tuple[int, str]]) -> None:
        stored: frozenset[int] = self.stored()
        with self._lock:
            self._wanted = {
                mal_id: url for mal_id, url in addresses if mal_id not in stored and mal_id not in self._failed
            }
            if not self._wanted or self._busy:
                return
            self._busy = True
        self._run_job(self._work)

    def _work(self) -> None:
        while True:
            with self._lock:
                if not self._wanted:
                    self._busy = False
                    return
                mal_id: int = next(iter(self._wanted))
                url: str = self._wanted.pop(mal_id)
            self._fetch(mal_id, url)

    def _fetch(self, mal_id: int, url: str) -> None:
        data: bytes | None = self._download(url)
        removed: frozenset[int] = frozenset()
        try:
            if data is not None:
                store_cover(data, self._directory(), mal_id)
                removed = _trim(self._directory(), _COVER_STORE_BYTES)
        except (AniShiftError, OSError) as problem:
            logger.warning("A MAL cover was not stored", error_class=type(problem).__name__)
            data = None
        with self._lock:
            if data is None:
                self._failed.add(mal_id)
                return
            if self._stored is not None:
                self._stored.add(mal_id)
                self._stored -= removed
        self._changed()


# ── Tab ───────────────────────────────────────────────────────────────────────


class MalListTab:
    """Hold what the Lista tab shows and ask the resident for it outside the interface thread."""

    def __init__(  # noqa: PLR0913
        self,
        session: ResidentSession,
        invalidate: Callable[[], None],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        covers: CoverImages | None = None,
        covers_directory: Callable[[], Path] | None = None,
        has_client_id: Callable[[], bool] = lambda: True,
        download: Callable[[str], bytes | None] = download_cover,
        run: Runner = _background,
    ) -> None:
        self._parent: ResidentSession = session
        self._invalidate: Callable[[], None] = invalidate
        self._clock: Callable[[], datetime] = clock
        self._covers: CoverImages | None = covers
        self._has_client_id: Callable[[], bool] = has_client_id
        self._run: Runner = run
        self._fetcher: _Fetcher | None = None
        if covers is not None and covers_directory is not None:
            self._fetcher = _Fetcher(covers_directory, download, run, invalidate)
        self._lock: threading.RLock = threading.RLock()
        self._status: ListStatus | None = None
        self._page: ListPage | None = None
        self._unread: str = ""
        self._unrefreshed: str = ""
        self._filter: ListFilter = ListFilter.CURRENT
        self._order: ListOrder = ListOrder.DEFAULT
        self._query: str = ""
        self.input: TextInput | None = None
        self._places: dict[str, int] = {}
        self._matched: list[ListRow] = []
        self._counts: dict[ListFilter, int] = dict.fromkeys(ListFilter, 0)
        self._shown: list[ListRow] = []
        self._widths: tuple[int, ...] = ()
        self._chosen_id: int | None = None
        self._cursor: int = 0
        self._offset: int = 0
        self._follow: bool = True
        self._visible: int = 1
        self._cover_id: int | None = None
        self._loading: bool = False
        self._dirty: bool = False
        self._refreshing: bool = False
        self._attempted: datetime | None = None
        self._open: threading.Event | None = None

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def enter(self) -> None:
        """Read the list from the resident as the tab opens, and watch its age while it stays open."""
        with self._lock:
            if self._open is not None:
                return
            opened: threading.Event = threading.Event()
            self._open = opened
            self._attempted = None
        if self._fetcher is not None:
            self._fetcher.retry_failed()
        self._reload()
        self._run_ticker(opened)

    def leave(self) -> None:
        """Stop watching; the last read list stays for the next visit."""
        with self._lock:
            if self._open is not None:
                self._open.set()
            self._open = None
            self.input = None

    def changed(self) -> None:
        """Read again after the resident announced a change, when the tab is open."""
        if self._open is not None:
            self._reload()

    def _run_ticker(self, opened: threading.Event) -> None:
        if self._run is not _background:
            return

        def tick() -> None:
            while not opened.wait(_TICK_S):
                self.tick()

        threading.Thread(target=tick, name="anishift-mal-tick", daemon=True).start()

    def tick(self) -> None:
        """Redraw a running countdown and read an old copy again."""
        with self._lock:
            paused: bool = self._status is not None and self._status.connection is ListConnection.PAUSED
        if paused:
            self._invalidate()
        self._reread_old()

    # ── Data ──────────────────────────────────────────────────────────────────

    def _reload(self) -> None:
        with self._lock:
            if self._loading:
                self._dirty = True
                return
            self._loading = True
        self._run(self._load)

    def _load(self) -> None:
        reading: bool = True
        while reading:
            try:
                self._read()
            except Exception:
                with self._lock:
                    self._loading = self._dirty = False
                raise
            with self._lock:
                reading, self._dirty = self._dirty, False
                self._loading = reading
        self._invalidate()
        self._reread_old()

    def _read(self) -> None:
        session: ResidentSession | None = None
        try:
            session = self._parent.new_session()
            status: ListStatus = _status(session.command("list_status"))
            page: ListPage = decode_view(ListPage, dict(session.command("list_show", {"kind": _KIND})))
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("The MAL list was not read", error_class=type(problem).__name__)
            with self._lock:
                self._unread = _refusal(problem)
        else:
            with self._lock:
                self._status = status
                self._unread = ""
                self._adopt(page)
        finally:
            if session is not None:
                session.close()

    def _read_at(self) -> datetime | None:
        return None if self._page is None else self._page.read_at

    def _readable(self) -> bool:
        return self._status is not None and self._status.connection not in {
            ListConnection.SIGNED_OUT,
            ListConnection.LOGIN_REQUIRED,
            ListConnection.OTHER_ACCOUNT,
            ListConnection.PAUSED,
        }

    def _reread_old(self) -> None:
        with self._lock:
            now: datetime = self._clock()
            read_at: datetime | None = self._read_at()
            old: bool = read_at is None or now - read_at > REREAD_AFTER
            tried: bool = self._attempted is not None and now - self._attempted <= REREAD_AFTER
            if self._open is None or not old or tried:
                return
        self.refresh()

    def refresh(self) -> None:
        """Ask the resident to read MyAnimeList now, unless it cannot or a reading already runs."""
        with self._lock:
            status: ListStatus | None = self._status
            if self._refreshing or not self._readable() or (status is not None and status.reading):
                return
            self._refreshing = True
            self._attempted = self._clock()
            self._unrefreshed = ""
        self._run(self._refresh)

    def _refresh(self) -> None:
        session: ResidentSession | None = None
        problem_text: str = ""
        try:
            session = self._parent.new_session()
            session.command("list_refresh", {"kinds": [_KIND]}, timeout_s=_REFRESH_TIMEOUT_S)
        except (AniShiftError, OSError, ValueError) as problem:
            logger.info("The MAL list was not refreshed", error_class=type(problem).__name__)
            reason: str = problem.reason if isinstance(problem, ControlError) else ""
            problem_text = "" if reason in _SHOWN_BY_STATE else _refusal(problem)
        finally:
            if session is not None:
                session.close()
            with self._lock:
                self._refreshing = False
        with self._lock:
            self._unrefreshed = problem_text
        self._reload()

    def _adopt(self, page: ListPage) -> None:
        unchanged: bool = self._page is not None and self._page.entries == page.entries
        self._page = page
        if unchanged:
            return
        names: set[str] = {shown_name(row.title) for row in page.entries}
        if names != self._places.keys():
            self._places = {name: place for place, name in enumerate(sorted(names, key=_NAME_KEY))}
        self._arrange()

    def _arrange(self) -> None:
        """Filter and sort the list; the cursor stays on its title and screen line, and waits while no row is shown."""
        before: int = self._cursor
        entries: Sequence[ListRow] = () if self._page is None else self._page.entries
        query: str = self._query.strip()
        self._matched = [row for row in entries if matches(row.title, query)] if query else list(entries)
        self._counts = _counted(self._matched)
        chosen_rows: Iterable[ListRow] = (row for row in self._matched if _in_filter(row, self._filter))
        self._shown = _sorted(chosen_rows, self._order, self._places)
        self._widths = column_widths(self._shown)
        if not self._shown:
            return
        chosen: int | None = self._chosen_id
        found: int | None = next((index for index, row in enumerate(self._shown) if row.title.mal_id == chosen), None)
        if found is None:
            self._point(min(before, len(self._shown) - 1))
            return
        self._point(found)
        self._offset = max(self._offset + found - before, 0)

    def _point(self, index: int) -> None:
        self._cursor = index
        self._chosen_id = self._shown[index].title.mal_id

    # ── Keys ──────────────────────────────────────────────────────────────────

    def handle(self, key: str) -> bool:
        """Consume a key of this tab and report whether it was one."""
        with self._lock:
            if self.input is not None:
                self._input_key(key)
                return True
            letter: str = key.casefold()
            if key in _MOVES:
                self._move(key)
            elif key.startswith(FILTER_KEY):
                self._choose(ListFilter(key.removeprefix(FILTER_KEY)))
            elif letter == "text:f":
                order: tuple[ListFilter, ...] = tuple(ListFilter)
                self._choose(order[(order.index(self._filter) + 1) % len(order)])
            elif letter == "text:t":
                self._next_order()
            elif letter == "text:/":
                self.input = TextInput(self._query)
            elif key in {"escape", "interrupt", "backspace"} and self._query:
                self._search("")
            elif letter != "text:r":
                return False
        if letter == "text:r":
            self.refresh()
        return True

    def _input_key(self, key: str) -> None:
        field: TextInput | None = self.input
        if field is None:
            return
        if field.handle(key):
            if field.text.strip() != self._query:
                self._to_top()
                self._search(field.text)
        elif key == "enter":
            self.input = None
        elif key in {"escape", "interrupt"}:
            self.input = None
            self._search("")

    def _search(self, query: str) -> None:
        self._query = query.strip()
        self._follow = True
        self._arrange()

    def _to_top(self) -> None:
        self._cursor = self._offset = 0
        self._chosen_id = None

    def _choose(self, chosen: ListFilter) -> None:
        if chosen is self._filter:
            return
        self._filter = chosen
        self._to_top()
        self._follow = True
        self._arrange()

    def _next_order(self) -> None:
        order: tuple[ListOrder, ...] = tuple(ListOrder)
        self._order = order[(order.index(self._order) + 1) % len(order)]
        self._follow = True
        self._arrange()

    def _move(self, key: str) -> None:
        count: int = len(self._shown)
        self._follow = True
        if not count:
            return
        if key in {"home", "end"}:
            self._point(0 if key == "home" else count - 1)
        elif key in {"up", "down"}:
            self._point((self._cursor + (-1 if key == "up" else 1)) % count)
        else:
            step: int = -self._visible if key == "pageup" else self._visible
            self._point(min(max(self._cursor + step, 0), count - 1))

    def select(self, index: int) -> bool:
        """Put the cursor on the clicked row *index* of the shown window."""
        with self._lock:
            position: int = self._offset + index
            if not 0 <= position < len(self._shown):
                return False
            self._point(position)
            self._follow = False
        return True

    def scroll(self, direction: int) -> None:
        """Move the window by three rows without moving the cursor."""
        with self._lock:
            if not self._shown:
                return
            last: int = max(len(self._shown) - self._visible, 0)
            self._offset = min(max(self._offset + direction * 3, 0), last)
            self._follow = False

    def place(self, index: int, anchor: int | None = None) -> None:
        """Put the search cursor before a clicked character."""
        with self._lock:
            if self.input is not None:
                self.input.place(index, anchor)

    def actions(self) -> ScreenActions:
        """Return the actions of this tab."""
        return list_actions()

    def view_key(self) -> tuple[object, ...]:
        """Identify the shown rows, so a text selection never outlives them."""
        with self._lock:
            return self._filter, self._order, self._query

    # ── Frame ─────────────────────────────────────────────────────────────────

    def body(self, columns: int, rows: int, hovered: int | None, notice: str = "") -> Text:
        """Paint the tab above the global status line, with the panel's *notice*, and fetch the covers it needs."""
        with self._lock:
            now: datetime = self._clock()
            model: ListModel = self._model(columns, hovered, now, notice)
            painted: ListPainted = render_list(model, columns, rows, now.timestamp())
            self._offset = painted.offset
            self._visible = max(painted.visible, 1)
            self._cover_id = painted.cover_id
            self._want_covers()
        return painted.text

    def _model(self, columns: int, hovered: int | None, now: datetime, notice: str) -> ListModel:
        field: TextInput | None = self.input
        stored: frozenset[int] = frozenset() if self._fetcher is None else self._fetcher.stored()
        return ListModel(
            self._filter,
            self._counts,
            self._order,
            self._shown,
            self._widths,
            cursor=self._cursor,
            offset=self._offset,
            follow=self._follow,
            hovered=hovered,
            query=self._query,
            field=None if field is None else field.render(max(min(columns, 80) - 12, 1)),
            empty=self._empty_text(),
            message=notice,
            state=self._state(now),
            cover=self._cover_box(stored),
            stored=stored,
        )

    def _cover_box(self, stored: frozenset[int]) -> tuple[int, int] | None:
        if self._covers is None or self._fetcher is None:
            return None
        if not any(row.title.picture_url or row.title.mal_id in stored for row in self._shown[:64]):
            return None
        return self._covers.box()

    def _want_covers(self) -> None:
        if self._covers is None or self._fetcher is None or self._covers.box() is None or not self._shown:
            return
        centre: int = self._cursor
        if self._cover_id is not None and self._cover_id != self._shown[centre].title.mal_id:
            window: range = range(self._offset, min(self._offset + self._visible, len(self._shown)))
            centre = next((i for i in window if self._shown[i].title.mal_id == self._cover_id), centre)
        near: list[int] = sorted(
            range(max(centre - _COVER_NEIGHBOURS, 0), min(centre + _COVER_NEIGHBOURS + 1, len(self._shown))),
            key=lambda index: abs(index - centre),
        )
        titles: list[MalTitle] = [self._shown[index].title for index in near]
        self._fetcher.want([(title.mal_id, title.picture_url) for title in titles if title.picture_url])
        stored: frozenset[int] = self._fetcher.stored()
        self._covers.prepare(title.mal_id for title in titles if title.mal_id in stored)

    def cover(self) -> NativeImage | None:
        """Return the cover of the followed row, or ``None`` while it is missing."""
        mal_id: int | None = self._cover_id
        return None if self._covers is None or mal_id is None else self._covers.image(mal_id)

    def _empty_text(self) -> str:
        if self._status is None:
            return self._unread or _CONNECTING
        if self._page is None or self._page.read_at is None:
            if self._status.reading or self._refreshing:
                return _FIRST_READING
            return "Brak listy"
        if not self._page.entries:
            return _EMPTY_LIST
        return self._nothing_text()

    def _nothing_text(self) -> str:
        if not self._query:
            return _EMPTY_FILTER
        return _FOUND_ELSEWHERE.format(count=len(self._matched)) if self._matched else _NOTHING_FOUND

    def _state(self, now: datetime) -> tuple[str, ...]:
        return state_parts(
            self._status,
            self._read_at(),
            has_client_id=self._has_client_id(),
            now=now,
            problem=self._unread or self._unrefreshed,
        )


# ── Account ───────────────────────────────────────────────────────────────────


class MalAccount:
    """Sign the resident in and out of MyAnimeList for the Ustawienia screen."""

    def __init__(
        self,
        session: ResidentSession,
        changed: Callable[[str, str], None],
        *,
        has_client_id: Callable[[], bool],
        run: Runner = _background,
    ) -> None:
        self._parent: ResidentSession = session
        self._changed: Callable[[str, str], None] = changed
        self._has_client_id: Callable[[], bool] = has_client_id
        self._run: Runner = run
        self._status: ListStatus | None = None
        self._armed: bool = False
        self.signing_in: bool = False

    def load(self) -> None:
        """Read the state of the sign-in."""
        self._armed = False
        self._run(self._read)

    def _read(self) -> None:
        self._ask("list_status")

    def label(self) -> str:
        """Return the state in a few words for the menu row."""
        status: ListStatus | None = self._status
        if self.signing_in:
            return "czekam na przeglądarkę"
        if status is None:
            return "…"
        if status.connection is ListConnection.SIGNED_OUT:
            return "niezalogowany" if self._has_client_id() else "brak identyfikatora"
        if status.connection is ListConnection.LOGIN_REQUIRED:
            return "zaloguj ponownie"
        return "zalogowany"

    def rows(self) -> tuple[AccountRow, ...]:
        """Return the rows of the sign-in screen: the state, the sign-in and the sign-out."""
        return (
            AccountRow("mal-state", "Stan", self.label()),
            AccountRow("mal-login", "Zaloguj (otwórz przeglądarkę)"),
            AccountRow("mal-logout", "Wyloguj"),
        )

    def sign_in(self) -> None:
        """Open the MAL page in the browser and wait for the owner outside the interface thread."""
        if self.signing_in:
            return
        if not self._has_client_id():
            self._changed("Dodaj ANISHIFT_MAL_CLIENT_ID do .env i zamknij proces w tle (anishift watch stop)", "error")
            return
        self._armed = False
        self.signing_in = True
        self._changed("Otwieram przeglądarkę · Esc anuluje", "info")
        self._run(self._sign_in)

    def _sign_in(self) -> None:
        answered: bool = self._ask("list_login", timeout_s=_LOGIN_TIMEOUT_S, silent=True)
        self.signing_in = False
        if answered:
            self._changed("✓ Zalogowano do MyAnimeList", "success")

    def cancel(self) -> None:
        """End a sign-in that still waits for the browser."""
        self._run(self._cancel)

    def _cancel(self) -> None:
        self._ask("list_login_cancel")

    def sign_out(self) -> None:
        """Forget the sign-in; with changes waiting, say how many are lost and wait for a second press."""
        status: ListStatus | None = self._status
        waiting: int = 0 if status is None else status.waiting
        if waiting and not self._armed:
            self._armed = True
            self._changed(f"Przepadną czekające zmiany: {waiting} · naciśnij Wyloguj jeszcze raz", "warning")
            return
        discard: int = waiting if self._armed else 0
        self._armed = False
        self._run(lambda: self._sign_out(discard))

    def _sign_out(self, discard: int) -> None:
        if self._ask("list_logout", {"discard": discard}, timeout_s=_REFRESH_TIMEOUT_S):
            self._changed("✓ Wylogowano z MyAnimeList", "success")

    def _ask(
        self,
        kind: str,
        payload: Mapping[str, object] | None = None,
        *,
        timeout_s: float | None = None,
        silent: bool = False,
    ) -> bool:
        session: ResidentSession | None = None
        try:
            session = self._parent.new_session()
            self._status = _status(session.command(kind, payload, timeout_s=timeout_s))
        except (AniShiftError, OSError, ValueError) as problem:
            logger.info("A MAL account command failed", command_kind=kind, error_class=type(problem).__name__)
            self.signing_in = False
            self._changed(f"✗ {_refusal(problem)}", "error")
            return False
        finally:
            if session is not None:
                session.close()
        if not silent:
            self._changed("", "")
        return True
