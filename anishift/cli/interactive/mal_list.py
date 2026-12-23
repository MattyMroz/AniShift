"""Keys, data, covers and sign-in of the Lista tab; the resident owns the list and talks to MyAnimeList."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Literal

import httpx
from natsort import os_sort_keygen
from rich.text import Text

from anishift.application import (
    EntryEdit,
    ListChanged,
    ListConnection,
    ListPage,
    ListRefusal,
    ListRow,
    ListStatus,
    MalKind,
    MalListed,
    MalListError,
    MalSeason,
    MalStatus,
    MalTitle,
    decode_view,
    prune_covers,
    store_cover,
    stored_covers,
    title_matches,
)
from anishift.cli.interactive.actions import ScreenActions
from anishift.cli.interactive.covers import CoverImages
from anishift.cli.interactive.mal_list_edit import (
    CONFIRM_ABOVE,
    RATE_HINT,
    Action,
    EntryForm,
    Message,
    Operation,
    Question,
    Speech,
    addition,
    change,
    entries_text,
    outcome,
    removal,
    render_form,
    same_values,
    undo,
    watched,
)
from anishift.cli.interactive.mal_list_view import (
    FILTER_KEY,
    MINUS,
    ListFilter,
    ListModel,
    ListOrder,
    ListPainted,
    column_widths,
    found_actions,
    list_actions,
    render_list,
    shown_name,
    state_parts,
)
from anishift.cli.interactive.native_image import NativeImage
from anishift.cli.interactive.state_texts import safe_text
from anishift.cli.interactive.text_input import TextInput
from anishift.cli.resident import ResidentSession
from anishift.errors import AniShiftError
from anishift.paths import COVER_PAYLOADS, cover_name
from anishift.platform.local_control import ControlError
from anishift.utils.logger import get_logger

__all__ = [
    "COVER_HOSTS",
    "REREAD_AFTER",
    "AccountRow",
    "MalAccount",
    "MalListTab",
    "Opening",
    "WatchedAnswer",
    "download_cover",
]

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

_SEARCH_TIMEOUT_S: Final[float] = 120.0
"""Longest wait for the titles found in MyAnimeList, which may stand behind one reading of the list."""

_KEY_TIMEOUT_S: Final[float] = 10.0
"""Longest wait for an answer to D, S or E, above the 8 s in which the resident ends its two questions."""

_NOTICE_CELLS: Final[int] = 76
"""Room of a message shown on another tab, which fits the narrowest panel with a table."""

_ASKING_ENTRY: Final[str] = "Szukam tytułu w AniList…"
"""Answer to D or S while the resident asks for the AniList entry."""

_AGAIN: Final[str] = "spróbuj ponownie"
"""End of a refusal that a later press may avoid."""

_PASSING: Final[frozenset[str]] = frozenset({ListRefusal.UNAVAILABLE, ListRefusal.PAUSED, ListRefusal.PAIR_UNAVAILABLE})
"""Refusals that end by themselves."""

_SEARCH_LETTERS: Final[int] = 3
"""Fewest letters MyAnimeList searches for."""

_HELD_DELETE_S: Final[float] = 0.7
"""Longest gap between presses of one held Del, longer than the slowest keyboard repeat delay."""

_MINUS_KEYS: Final[frozenset[str]] = frozenset({"text:-", f"text:{MINUS}"})
"""Keys that take one episode back."""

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

_BACK_KEYS: Final[frozenset[str]] = frozenset({"escape", "interrupt", "backspace"})
"""Keys going one step back."""

_KEY_NAMES: Final[Mapping[str, str]] = MappingProxyType({"enter": "Enter", "text:-": MINUS})
"""Names of the keys a question asks to press again, where the key itself does not show it."""

_END_OF_EPISODES: Final[Mapping[bool, str]] = MappingProxyType(
    {True: "wszystkie odcinki obejrzane", False: "nie ma obejrzanego odcinka do odjęcia"}
)
"""Answers to a step up at the last episode and to a step down at none."""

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

_SEARCHING: Final[str] = "Szukam w MyAnimeList…"
"""Empty table while MyAnimeList looks for a title."""

_NOTHING_TO_UNDO: Final[str] = "Nie ma czego cofnąć na Liście"
"""Answer to Ctrl+Z before any change of this panel."""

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
        ListRefusal.NOT_ON_LIST: "Tytułu nie ma już na liście",
        ListRefusal.ALREADY_ON_LIST: "Tytuł jest już na liście",
        ListRefusal.CHANGED_ON_MAL: "Tytuł zmieniono na MyAnimeList",
        ListRefusal.UNKNOWN_TITLE: "MyAnimeList nie zna tego tytułu",
        ListRefusal.PROGRESS_ABOVE: "Tytuł nie ma tylu odcinków",
        ListRefusal.COMPLETED_PARTIAL: "Obejrzane ma zawsze pełną liczbę odcinków",
        ListRefusal.NO_PAIR: "Ten tytuł nie ma wspólnego numeru w MyAnimeList i AniList",
        ListRefusal.PAIR_UNAVAILABLE: "Nie można teraz sprawdzić numeru tytułu w MyAnimeList i AniList",
    }
)
"""Polish words of the refusals a reading, a change or a sign-in can end with."""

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
class Opening:
    """AniList entry that D or S opens in the Anime tab."""

    anilist_id: int
    title: str
    watched: int
    subscribes: bool


@dataclass(frozen=True, slots=True)
class WatchedAnswer:
    """What became of one episode marked as watched on another tab."""

    sentence: str
    failed: bool = False


@dataclass(slots=True)
class _Found:
    """Titles found in MyAnimeList and the place on the owner's list to return to."""

    text: str
    back: tuple[int, int, int | None]
    titles: tuple[MalTitle, ...] | None = None
    problem: str = ""


@dataclass(frozen=True, slots=True)
class _FoundRows:
    entries: tuple[ListRow, ...]


class _Line:
    """One connection to the resident, opened when the first command needs it."""

    def __init__(self, parent: ResidentSession) -> None:
        self._parent: ResidentSession = parent
        self._session: ResidentSession | None = None

    def open(self) -> ResidentSession:
        if self._session is None:
            self._session = self._parent.new_session()
        return self._session

    def close(self) -> None:
        if self._session is not None:
            self._session.close()
        self._session = None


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


def _passing_refusal(problem: BaseException) -> str:
    reason: str = problem.reason if isinstance(problem, ControlError) else ""
    return f"{_refusal(problem)} · {_AGAIN}" if reason in _PASSING else _refusal(problem)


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

    def __init__(  # noqa: PLR0913 - one line for each piece of the shown state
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
        open_anime: Callable[[Opening], None] = lambda _: None,
    ) -> None:
        self._parent: ResidentSession = session
        self._open_anime: Callable[[Opening], None] = open_anime
        self._opening: object = None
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
        self._base: dict[int, ListRow] = {}
        self._rows: dict[int, ListRow] = {}
        self._held: dict[int, ListRow] = {}
        self._sending: list[Operation] = []
        self._undo: list[Operation] = []
        self._marks: set[int] = set()
        self._form: EntryForm | None = None
        self._found: _Found | None = None
        self._asking: bool = False
        self._speech: Speech = Speech()
        self._seen: int | None = None
        self._deleted_at: float | None = None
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
        self._working: bool = False
        self._dirty: bool = False
        self._revision: int = 0
        self._announced: int = 0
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
            self._held.clear()
            self._arrange()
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
            self.input, self._asking = None, False
            self._speech.question = None

    def changed(self, revision: int | None = None) -> None:
        """Read again after the resident announced a change, unless an answer already brought that *revision*."""
        with self._lock:
            if self._open is None:
                return
            if revision is None:
                self._dirty = True
            else:
                self._announced = max(self._announced, revision)
        self._work_soon()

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
            over: bool = paused and not self._paused()
        if over:
            self._reload()
        elif paused:
            self._invalidate()
        self._reread_old()

    # ── Data ──────────────────────────────────────────────────────────────────

    # Commands go one after another from one worker, so a page read between two of them never lacks an answered change.

    def _reload(self) -> None:
        with self._lock:
            self._dirty = True
        self._work_soon()

    def _work_soon(self) -> None:
        with self._lock:
            if self._working:
                return
            self._working = True
        self._run(self._work)

    def _work(self) -> None:
        line: _Line = _Line(self._parent)
        try:
            while (job := self._next_job()) is not None:
                if isinstance(job, Operation):
                    self._send(line, job)
                elif isinstance(job, int):
                    self._tell_seen(line, job)
                else:
                    self._read(line)
                self._invalidate()
        except Exception:
            # The thread ends here, so nothing may stay on the screen as if it was still on its way.
            with self._lock:
                self._working = self._dirty = False
                self._drop_sending("Polecenie listy nie powiodło się")
            raise
        finally:
            line.close()
        self._reread_old()

    def _next_job(self) -> Operation | int | Literal["read"] | None:
        with self._lock:
            if self._sending:
                return self._sending[0]
            if self._seen is not None:
                number, self._seen = self._seen, None
                return number
            if self._dirty or self._announced > self._revision:
                self._dirty, self._announced = False, 0
                return "read"
            self._working = False
            return None

    def _read(self, line: _Line) -> None:
        try:
            status, page = self._fetch(line)
        except (AniShiftError, OSError, ValueError) as problem:
            line.close()
            logger.warning("The MAL list was not read", error_class=type(problem).__name__)
            with self._lock:
                self._unread = _refusal(problem)
            return
        with self._lock:
            self._take(status, page)

    def _fetch(self, line: _Line) -> tuple[ListStatus, ListPage]:
        session: ResidentSession = line.open()
        status: ListStatus = _status(session.command("list_status"))
        return status, decode_view(ListPage, dict(session.command("list_show", {"kind": _KIND})))

    def _take(self, status: ListStatus, page: ListPage) -> None:
        self._status = status
        self._unread = ""
        self._revision = page.revision
        self._speech.hear(status.notices)
        self._adopt(page)

    def _read_at(self) -> datetime | None:
        return None if self._page is None else self._page.read_at

    def _paused(self) -> bool:
        """Answer whether MyAnimeList still holds the requests; the resident announces no end of a pause."""
        status: ListStatus | None = self._status
        if status is None or status.connection is not ListConnection.PAUSED:
            return False
        return status.paused_until is None or status.paused_until > self._clock()

    def _readable(self) -> bool:
        blocked: frozenset[ListConnection] = frozenset(
            {ListConnection.SIGNED_OUT, ListConnection.LOGIN_REQUIRED, ListConnection.OTHER_ACCOUNT}
        )
        return self._status is not None and self._status.connection not in blocked and not self._paused()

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
        self._page = page
        self._base = {row.title.mal_id: row for row in page.entries}
        self._overlay()

    def _overlay(self) -> None:
        """Show the resident's entries with every change it has not answered yet."""
        rows: dict[int, ListRow] = dict(self._base)
        for operation in self._sending:
            operation.put_on(rows)
        if rows == self._rows:
            return
        self._rows = rows
        names: set[str] = {shown_name(row.title) for row in rows.values()}
        if names != self._places.keys():
            self._places = {name: place for place, name in enumerate(sorted(names, key=_NAME_KEY))}
        self._arrange()

    def _arrange(self) -> None:
        """Filter and sort the list; the cursor stays on its title and screen line, and waits while no row is shown."""
        before: int = self._cursor
        if self._found is None:
            self._arrange_list()
        else:
            titles: tuple[MalTitle, ...] = self._found.titles or ()
            self._shown = [self._rows.get(title.mal_id) or ListRow(title, None) for title in titles]
        self._widths = column_widths(self._shown, found=self._found is not None)
        if not self._shown:
            return
        chosen: int | None = self._chosen_id
        found: int | None = next((index for index, row in enumerate(self._shown) if row.title.mal_id == chosen), None)
        if found is None:
            self._point(min(before, len(self._shown) - 1))
            return
        self._point(found)
        self._offset = max(self._offset + found - before, 0)

    def _arrange_list(self) -> None:
        """Order the list with a changed entry at its old place, so a repeated key never lands on its neighbour."""
        query: str = self._query.strip()
        entries: Iterable[ListRow] = self._rows.values()
        self._matched = [row for row in entries if title_matches(row.title, query)] if query else list(entries)
        self._counts = _counted(self._matched)
        settled: Iterable[ListRow] = (self._held.get(row.title.mal_id, row) for row in self._matched)
        ordered: list[ListRow] = _sorted(
            (row for row in settled if _in_filter(row, self._filter)), self._order, self._places
        )
        self._shown = [self._rows[row.title.mal_id] for row in ordered]
        self._marks &= {row.title.mal_id for row in self._shown}

    def _settle(self) -> None:
        """Let the changed entries move to where the filter and the order put them now."""
        self._held.clear()
        self._follow = True
        self._arrange()

    def _point(self, index: int) -> None:
        self._cursor = index
        self._chosen_id = self._shown[index].title.mal_id

    # ── Sending ───────────────────────────────────────────────────────────────

    def _push(self, operation: Operation) -> None:
        """Show *operation* at once and hand it to the worker; the entries keep their places on the screen."""
        operation.expect(self._rows)
        for mal_id in operation.edits:
            if mal_id in self._rows:
                self._held.setdefault(mal_id, self._rows[mal_id])
        self._sending.append(operation)
        if operation.undoes is None:
            self._undo.append(operation)
        self._speech.say(outcome(operation), operation)
        self._follow = True
        self._overlay()
        self._work_soon()

    def _send(self, line: _Line, operation: Operation) -> None:
        with self._lock:
            operation.rebase()
            payload: dict[str, object] = operation.payload(MalKind(_KIND))
        try:
            session: ResidentSession = line.open()
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("A MAL list change was not sent", error_class=type(problem).__name__)
            with self._lock:
                self._drop_sending(_NO_RESIDENT)
            return
        try:
            timeout_s: float | None = _SEARCH_TIMEOUT_S if operation.action is Action.ADD else None
            answer: ListChanged = decode_view(
                ListChanged, dict(session.command(operation.action.value, payload, timeout_s=timeout_s))
            )
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning(
                "A MAL list change was not accepted",
                command_kind=operation.action.value,
                error_class=type(problem).__name__,
            )
            if isinstance(problem, ControlError) and not problem.connection_lost:
                self._refuse(operation, problem)
                return
            line.close()
            self._check_lost(line, operation)
            return
        with self._lock:
            self._accept(operation, answer)

    def _accept(self, operation: Operation, answer: ListChanged) -> None:
        operation.before = {row.title.mal_id: row for row in answer.before}
        operation.after = {row.title.mal_id: row for row in answer.entries}
        for mal_id in operation.edits:
            if mal_id in operation.after:
                self._base[mal_id] = operation.after[mal_id]
            else:
                self._base.pop(mal_id, None)
        self._revision = answer.revision
        if self._status is not None:
            self._status = replace(self._status, waiting=answer.waiting)
        self._sending.remove(operation)
        self._overlay()
        if operation.changes_anything:
            self._speech.correct(operation, outcome(operation))
            return
        self._speech.correct(operation, Message("Nic się nie zmieniło"))
        self._undo = [item for item in self._undo if item is not operation]

    def _refuse(self, operation: Operation, problem: ControlError) -> None:
        ids: list[int] = list(operation.edits)
        named: object = problem.context.details.get("mal_id")
        refused: int = named if isinstance(named, int) else ids[0] if len(ids) == 1 else 0
        reason: str = _refusal(problem)
        with self._lock:
            sides: tuple[Mapping[int, ListRow], ...] = (self._rows, operation.before, operation.after)
            row: ListRow | None = next((side[refused] for side in sides if refused in side), None)
            lead: str = "Zmiana nie weszła · " if len(ids) == 1 else f"Zmiana nie weszła: {entries_text(len(ids))} · "
            name: str = "" if row is None else safe_text(shown_name(row.title))
            self._fail(operation)
            self._speech.warn(Message(lead, name, f" · {reason}" if name else reason))
            self._dirty = True

    def _check_lost(self, line: _Line, operation: Operation) -> None:
        """Ask the resident what became of a change whose answer was lost, and never send it a second time."""
        try:
            status, page = self._fetch(line)
        except AniShiftError, OSError, ValueError:
            line.close()
            with self._lock:
                self._drop_sending(_NO_RESIDENT, sent=operation)
            return
        with self._lock:
            rows: dict[int, ListRow] = {row.title.mal_id: row for row in page.entries}
            entered, absent = (
                all(same_values(rows.get(mal_id), side.get(mal_id)) for mal_id in operation.edits)
                for side in (operation.after, operation.before)
            )
            if entered:
                self._sending.remove(operation)
            else:
                known: str = "zmiana nie weszła" if absent else "sprawdź, czy ostatnia zmiana weszła"
                self._fail(operation)
                self._speech.warn(Message(f"Połączenie z procesem w tle zerwane · {known}"))
            self._take(status, page)

    def _drop_sending(self, reason: str, *, sent: Operation | None = None) -> None:
        dropped: list[Operation] = list(self._sending)
        if not dropped:
            return
        words: str = "zmiana nie weszła" if len(dropped) == 1 else f"zmiany nie weszły: {len(dropped)}"
        if sent is not None:
            words = "nie wiadomo, czy zmiana weszła" if len(dropped) == 1 else f"{words}, pierwsza niepewna"
        for operation in dropped:
            self._fail(operation)
        self._speech.warn(Message(f"{reason} · {words}"))

    def _fail(self, operation: Operation) -> None:
        """Take a change that did not enter off the screen, with everything that was to take it back."""
        self._sending = [item for item in self._sending if item is not operation and item.undoes is not operation]
        self._undo = [item for item in self._undo if item is not operation]
        operation.failed = True
        if operation.undoes is not None and not operation.undoes.failed:
            self._undo = sorted((*self._undo, operation.undoes), key=lambda item: item.at)
        self._overlay()

    def _tell_seen(self, line: _Line, number: int) -> None:
        try:
            line.open().command("list_notices_seen", {"number": number})
        except (AniShiftError, OSError, ValueError) as problem:
            line.close()
            logger.info("The shown MAL notices were not reported", error_class=type(problem).__name__)

    # ── Keys ──────────────────────────────────────────────────────────────────

    def handle(self, key: str) -> bool:
        """Consume a key of this tab and report whether it was one."""
        with self._lock:
            if key == "delete" and self._holds_delete():
                return True
            question: Question | None = self._speech.begin()
            self._opening = None
            if self.input is not None:
                self._input_key(key)
            elif self._form is not None:
                self._form_key(self._form, key, question)
            elif question is not None and key in _BACK_KEYS:
                return True
            elif self._found is not None:
                return self._entry_key(key, question) or self._found_key(key)
            else:
                return self._entry_key(key, question) or self._list_key(key)
            return True

    def _list_key(self, key: str) -> bool:
        letter: str = key.casefold()
        if key.startswith(FILTER_KEY):
            self._choose(ListFilter(key.removeprefix(FILTER_KEY)))
        elif letter == "text:f":
            order: tuple[ListFilter, ...] = tuple(ListFilter)
            self._choose(order[(order.index(self._filter) + 1) % len(order)])
        elif letter == "text:t":
            self._next_order()
        elif letter in {"space", "text:a"}:
            self._mark(every=letter == "text:a")
        elif letter in {"text:d", "text:s"}:
            self._open_entry(subscribes=letter == "text:s")
        elif letter == "text:/":
            self.input = TextInput(self._query)
        elif letter == "text:r":
            self._settle()
            self.refresh()
        elif key in _BACK_KEYS and self._marks:
            self._marks.clear()
        elif key in _BACK_KEYS and self._query:
            self._search("")
        else:
            return False
        return True

    def _found_key(self, key: str) -> bool:
        if key in _BACK_KEYS and self._found is not None:
            self._cursor, self._offset, self._chosen_id = self._found.back
            self._found = None
            self._follow = True
            self._arrange()
            return True
        return key.startswith(FILTER_KEY) or key.casefold() in {"text:f", "text:t", "text:/", "text:r", "space"}

    def _entry_key(self, key: str, question: Question | None) -> bool:
        letter: str = key.casefold()
        digit: str = key.removeprefix("text:")
        if key in _MOVES:
            self._move(key)
        elif key == "text:+" or key in _MINUS_KEYS:
            self._step(key, 1 if key == "text:+" else -1, question)
        elif len(digit) == 1 and digit in "0123456789":
            self._rate(key, int(digit) or 10, question)
        elif letter == "text:c":
            self._complete(key, question)
        elif key == "enter":
            self._open_form()
        elif key == "delete":
            self._delete(question)
        elif key == "undo":
            self._take_back()
        elif letter == "text:n":
            self._asking = True
            self.input = TextInput("" if self._found is None else self._found.text)
        else:
            return False
        return True

    def _form_key(self, form: EntryForm, key: str, question: Question | None) -> None:
        if key in {"escape", "interrupt"}:
            self._form = None if question is None else form
        elif key == "enter":
            self._save_form(form, question)
        else:
            form.handle(key)

    # ── Changes ───────────────────────────────────────────────────────────────

    def _targets(self) -> list[ListRow]:
        """Return the marked entries in the order of the table, or the one under the cursor."""
        if self._marks and self._found is None:
            return [row for row in self._shown if row.title.mal_id in self._marks]
        return self._shown[self._cursor : self._cursor + 1]

    def _mark(self, *, every: bool) -> None:
        listed: set[int] = {row.title.mal_id for row in self._shown if row.listed is not None}
        if every:
            self._marks = set() if listed <= self._marks else listed
        elif self._shown:
            self._marks ^= {self._shown[self._cursor].title.mal_id} & listed

    def _step(self, key: str, step: int, question: Question | None) -> None:
        targets: list[ListRow] = self._targets()
        if len(targets) == 1 and targets[0].listed is None and step > 0:
            self._push(addition(targets[0], EntryEdit(step=step), self._clock()))
            return
        self._change(key, targets, EntryEdit(step=step), question, _END_OF_EPISODES[step > 0])

    def _rate(self, key: str, score: int, question: Question | None) -> None:
        self._change(key, self._targets(), EntryEdit(score=score), question, f"ma już ocenę {score}")

    def _complete(self, key: str, question: Question | None) -> None:
        targets: list[ListRow] = self._targets()
        rated: bool = all(row.listed is not None and row.listed.score for row in targets)
        idle: str = "ma już Obejrzane" if rated else f"ma już Obejrzane · {RATE_HINT}"
        self._change(key, targets, EntryEdit(status=MalStatus.COMPLETED), question, idle)

    def _change(self, key: str, targets: list[ListRow], edit: EntryEdit, question: Question | None, idle: str) -> None:
        if len(targets) == 1 and targets[0].listed is None:
            self._speech.say(
                Message("", safe_text(shown_name(targets[0].title)), " · najpierw dodaj na listę: + albo Enter")
            )
            return
        self._apply(key, targets, {row.title.mal_id: edit for row in targets}, question, idle)

    def _apply(
        self,
        key: str,
        targets: list[ListRow],
        edits: Mapping[int, EntryEdit],
        question: Question | None,
        idle: str,
    ) -> bool:
        """Push one change of all *targets*, or say why there is none; ask first when it touches many entries."""
        if not targets:
            return True
        name: str = safe_text(shown_name(targets[0].title))
        try:
            operation: Operation | None = change(targets, edits, self._clock())
        except MalListError as refusal:
            self._speech.say(Message("", name, f" · {_REFUSALS.get(refusal.reason, 'tej zmiany nie da się zapisać')}"))
            return False
        if operation is None:
            self._speech.say(
                Message("", name, f" · {idle}") if len(targets) == 1 else Message("Nic do zmiany w zaznaczonych")
            )
            return True
        count: str = entries_text(len(operation.edits))
        asked: Message = Message(
            f"Zmienić {count}? {_KEY_NAMES.get(key, key.removeprefix('text:').upper())} jeszcze raz"
        )
        if len(operation.edits) > CONFIRM_ABOVE and not self._confirmed(key, operation, question, asked):
            return False
        self._push(operation)
        return True

    def _confirmed(self, key: str, operation: Operation, question: Question | None, asked: Message) -> bool:
        wanted: Question = Question(key, frozenset(operation.edits), asked)
        if question is not None and (question.key, question.mal_ids) == (wanted.key, wanted.mal_ids):
            return True
        self._speech.question = wanted
        return False

    def _holds_delete(self) -> bool:
        """Answer whether this Del only repeats the one that removed an entry, so it must not reach the next one."""
        now: float = time.monotonic()
        held: bool = self._deleted_at is not None and now - self._deleted_at < _HELD_DELETE_S
        self._deleted_at = now if held else None
        return held

    def _delete(self, question: Question | None) -> None:
        targets: list[ListRow] = self._targets()
        outside: bool = any(row.listed is None for row in targets)
        if not targets or (outside and self._found is not None):
            return
        operation: Operation = removal(targets, self._clock())
        if outside:
            # Nothing on MyAnimeList is lost, so one press is enough.
            self._deleted_at = time.monotonic()
            self._push(operation)
            return
        warning: str = "? Daty i notatki z MAL przepadną · Del jeszcze raz"
        name: str = safe_text(shown_name(targets[0].title))
        asked: Message = Message("Usunąć ", name, warning)
        if len(targets) > 1:
            asked = Message(f"Usunąć {entries_text(len(targets))}{warning}")
        if not self._confirmed("delete", operation, question, asked):
            return
        self._deleted_at = time.monotonic()
        self._push(operation)

    def _take_back(self) -> None:
        if not self._undo or self._page is None:
            self._speech.say(Message(_NOTHING_TO_UNDO if not self._undo else _CONNECTING))
            return
        done: Operation = self._undo.pop()
        operation: Operation = undo(done, self._rows, self._clock())
        if not operation.edits:
            single: ListRow | None = next(iter({**done.before, **done.after}.values())) if operation.left == 1 else None
            name: str = "" if single is None else safe_text(shown_name(single.title))
            self._speech.say(Message(name or entries_text(operation.left), "", " · zmienione później, nie cofam"))
            return
        self._push(operation)
        restored: int = next(iter(operation.edits))
        shown: int | None = next((i for i, row in enumerate(self._shown) if row.title.mal_id == restored), None)
        if shown is not None:
            self._point(shown)

    # ── Form ──────────────────────────────────────────────────────────────────

    def _open_form(self) -> None:
        targets: list[ListRow] = self._targets()
        status: MalStatus = MalStatus.CURRENT if self._found is None else MalStatus.PLANNED
        if targets:
            self._form = EntryForm(targets, marked=bool(self._marks) and self._found is None, status=status)

    def _save_form(self, form: EntryForm, question: Question | None) -> None:
        if form.adding:
            self._save_addition(form)
            return
        targets: list[ListRow] = [self._rows[row.title.mal_id] for row in form.rows if row.title.mal_id in self._rows]
        if not targets:
            self._form = None
            self._speech.say(Message(_REFUSALS[ListRefusal.NOT_ON_LIST]))
        elif self._apply("enter", targets, form.edits(targets), question, "bez zmian"):
            self._form = None

    def _save_addition(self, form: EntryForm) -> None:
        row: ListRow = form.rows[0]
        current: ListRow | None = self._rows.get(row.title.mal_id)
        self._form = None
        if current is not None and current.listed is not None:
            self._speech.say(Message("", form.title, " · jest już na liście"))
            return
        self._push(addition(row, form.edits((row,))[row.title.mal_id], self._clock()))

    # ── Other tabs ────────────────────────────────────────────────────────────

    def _open_entry(self, *, subscribes: bool) -> None:
        """Open the entry under the cursor in the Anime tab, asking the resident first when its number is unknown."""
        if not self._shown:
            return
        row: ListRow = self._shown[self._cursor]
        seen: int = 0 if row.listed is None else row.listed.progress or 0
        title: str = shown_name(row.title)
        if row.local is not None and row.local.anilist_id is not None:
            self._open_anime(Opening(row.local.anilist_id, title, seen, subscribes))
            return
        self._speech.say(Message("", safe_text(title), f" · {_ASKING_ENTRY}"))
        opening: object = object()
        self._opening = opening
        self._run(lambda: self._ask_entry(opening, row.title.mal_id, Opening(0, title, seen, subscribes)))

    def _ask_entry(self, opening: object, mal_id: int, wanted: Opening) -> None:
        line: _Line = _Line(self._parent)
        found: object = None
        problem_text: str = ""
        try:
            found = line.open().command("list_pair", {"mal_id": mal_id}, timeout_s=_KEY_TIMEOUT_S).get("anilist_id")
        except (AniShiftError, OSError, ValueError) as problem:
            logger.info("The AniList entry of a MAL title was not read", error_class=type(problem).__name__)
            problem_text = _passing_refusal(problem)
        finally:
            line.close()
        with self._lock:
            # Another key was pressed meanwhile, so the owner does not wait for this entry any more.
            if self._opening is not opening:
                return
            self._opening = None
            if not isinstance(found, int):
                self._speech.say(Message("", safe_text(wanted.title), f" · {problem_text or _refusal(ValueError())}"))
        if isinstance(found, int):
            self._open_anime(replace(wanted, anilist_id=found))
        self._invalidate()

    def watch(self, anilist_id: int, episode: int, tell: Callable[[WatchedAnswer], None]) -> None:
        """Mark one *episode* as watched on the list and *tell* what became of it."""
        at: datetime = self._clock()
        self._run(lambda: self._send_watched(anilist_id, episode, at, tell))

    def _send_watched(self, anilist_id: int, episode: int, at: datetime, tell: Callable[[WatchedAnswer], None]) -> None:
        line: _Line = _Line(self._parent)
        payload: dict[str, object] = {"anilist_id": anilist_id, "episode": episode}
        try:
            answer: ListChanged = decode_view(
                ListChanged, dict(line.open().command("list_watched", payload, timeout_s=_KEY_TIMEOUT_S))
            )
            told: WatchedAnswer = WatchedAnswer(self._adopt_watched(answer, at))
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("A watched episode was not marked", error_class=type(problem).__name__)
            told = WatchedAnswer(f"E{episode} nie zaznaczono · {_passing_refusal(problem)}", failed=True)
        finally:
            line.close()
        tell(told)

    def _adopt_watched(self, answer: ListChanged, at: datetime) -> str:
        operation, message = watched(answer, at)
        with self._lock:
            if operation is not None:
                self._undo = sorted((*self._undo, operation), key=lambda item: item.at)
            if self._page is not None:
                self._base |= {row.title.mal_id: row for row in answer.entries}
                self._overlay()
        return message.fitted(_NOTICE_CELLS)

    def tell(self, sentence: str) -> None:
        """Show a *sentence* from another tab under the table, now or at the next visit."""
        with self._lock:
            self._speech.warn(Message(sentence))

    # ── Search in MyAnimeList ─────────────────────────────────────────────────

    def _find(self, text: str) -> None:
        back: tuple[int, int, int | None] = (self._cursor, self._offset, self._chosen_id)
        found: _Found = _Found(text, back if self._found is None else self._found.back)
        self._found = found
        self._to_top()
        self._arrange()
        self._run(lambda: self._ask_mal(found))

    def _ask_mal(self, found: _Found) -> None:
        line: _Line = _Line(self._parent)
        rows: tuple[ListRow, ...] = ()
        try:
            answer: Mapping[str, object] = line.open().command(
                "list_find", {"kind": _KIND, "text": found.text}, timeout_s=_SEARCH_TIMEOUT_S
            )
            rows = decode_view(_FoundRows, dict(answer)).entries
        except (AniShiftError, OSError, ValueError) as problem:
            logger.info("The search in MyAnimeList failed", error_class=type(problem).__name__)
            found.problem = _refusal(problem)
        finally:
            line.close()
        with self._lock:
            found.titles = tuple(row.title for row in rows)
            for row in rows:
                if row.listed is not None:
                    self._base.setdefault(row.title.mal_id, row)
            self._overlay()
            if self._found is found:
                self._to_top()
                self._arrange()
        self._invalidate()

    # ── Fields and place ──────────────────────────────────────────────────────

    def _input_key(self, key: str) -> None:
        field: TextInput | None = self.input
        if field is None:
            return
        if self._asking:
            self._asking_key(field, key)
        elif field.handle(key):
            if field.text.strip() != self._query:
                self._to_top()
                self._search(field.text)
        elif key == "enter":
            self.input = None
        elif key in {"escape", "interrupt"}:
            self.input = None
            self._search("")

    def _asking_key(self, field: TextInput, key: str) -> None:
        if field.handle(key):
            return
        text: str = field.text.strip()
        if key == "enter" and len(text) < _SEARCH_LETTERS:
            self._speech.say(Message(f"Wpisz co najmniej {_SEARCH_LETTERS} litery"))
        elif key in {"enter", "escape", "interrupt"}:
            self.input, self._asking = None, False
            if key == "enter":
                self._find(text)

    def _search(self, query: str) -> None:
        self._query = query.strip()
        self._settle()

    def _to_top(self) -> None:
        self._cursor = self._offset = 0
        self._chosen_id = None

    def _choose(self, chosen: ListFilter) -> None:
        if chosen is self._filter:
            return
        self._filter = chosen
        self._to_top()
        self._settle()

    def _next_order(self) -> None:
        order: tuple[ListOrder, ...] = tuple(ListOrder)
        self._order = order[(order.index(self._order) + 1) % len(order)]
        self._settle()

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
        """Put the cursor on the clicked row *index* of the shown window or of the form."""
        with self._lock:
            if self._form is not None:
                self._form.point(index)
                return True
            position: int = self._offset + index
            if not 0 <= position < len(self._shown):
                return False
            self._point(position)
            self._follow = False
        return True

    def scroll(self, direction: int) -> None:
        """Move the window by three rows without moving the cursor."""
        with self._lock:
            if not self._shown or self._form is not None:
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
        with self._lock:
            if self._found is None:
                return list_actions(listed=bool(self._shown))
            return found_actions(self._shown[self._cursor] if self._shown else None)

    def view_key(self) -> tuple[object, ...]:
        """Identify the shown rows, so a text selection never outlives them."""
        with self._lock:
            found: str | None = None if self._found is None else self._found.text
            return self._filter, self._order, self._query, found, self._form is not None

    # ── Frame ─────────────────────────────────────────────────────────────────

    def body(self, columns: int, rows: int, hovered: int | None, notice: str = "") -> Text:
        """Paint the tab above the global status line, with the panel's *notice*, and fetch the covers it needs."""
        with self._lock:
            sentence: Message | None = self._speech.current()
            shown: str = notice if sentence is None else sentence.fitted(max(columns - 4, 1))
            if self._form is not None:
                self._cover_id = None
                painted_text: Text = render_form(self._form, columns, rows + 1, shown)
            else:
                now: datetime = self._clock()
                model: ListModel = self._model(columns, hovered, now, shown)
                painted: ListPainted = render_list(model, columns, rows, now.timestamp())
                self._offset = painted.offset
                self._visible = max(painted.visible, 1)
                self._cover_id = painted.cover_id
                self._want_covers()
                painted_text = painted.text
            seen: int | None = self._speech.painted()
            if seen is not None:
                self._seen = seen
                self._work_soon()
        return painted_text

    def _model(self, columns: int, hovered: int | None, now: datetime, notice: str) -> ListModel:
        field: TextInput | None = self.input
        stored: frozenset[int] = frozenset() if self._fetcher is None else self._fetcher.stored()
        return ListModel(
            self._filter,
            self._counts,
            self._order,
            self._shown,
            self._widths,
            self.actions(),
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
            marked=frozenset(self._marks) if self._found is None else frozenset(),
            found=None if self._found is None else self._found.text,
            asking=self._asking,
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
        if self._found is not None:
            return self._found.problem or (_SEARCHING if self._found.titles is None else _NOTHING_FOUND)
        if self._status is None:
            return self._unread or _CONNECTING
        if self._page is None or self._page.read_at is None:
            if self._status.reading or self._refreshing:
                return _FIRST_READING
            return "Brak listy"
        if not self._rows:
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
            unpaired=0 if self._page is None else self._page.unpaired,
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
