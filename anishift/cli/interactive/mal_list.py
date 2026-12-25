"""Keys, data, covers and sign-in of the Lista tab; the resident owns the list and talks to MyAnimeList."""

from __future__ import annotations

import threading
import time
import webbrowser
from collections.abc import Callable, Collection, Iterable, Mapping, Set
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Final, Literal

import httpx
from rich.text import Text

from anishift.application import (
    MAL_CALLBACK_URL,
    EntryEdit,
    ListChanged,
    ListConnection,
    ListPage,
    ListRefusal,
    ListRow,
    ListStatus,
    MalKind,
    MalListError,
    MalStatus,
    MalTitle,
    decode_view,
    prune_covers,
    store_cover,
    stored_covers,
)
from anishift.cli.interactive.actions import HELD_KEY_S, ScreenActions
from anishift.cli.interactive.anime_clipboard import copy_text
from anishift.cli.interactive.anime_columns import ColumnChoice
from anishift.cli.interactive.column_form import ChosenColumns
from anishift.cli.interactive.covers import CoverImages
from anishift.cli.interactive.mal_list_edit import (
    CONFIRM_ABOVE,
    RATE_HINT,
    Action,
    EntryForm,
    FormPainted,
    Message,
    Operation,
    Question,
    Speech,
    addition,
    change,
    entries_text,
    outcome,
    raised_to_full,
    removal,
    render_form,
    same_values,
    skipped_text,
    undo,
    watched,
)
from anishift.cli.interactive.mal_list_rows import Found, KindView
from anishift.cli.interactive.mal_list_view import (
    COLUMN_CHOICES,
    FILTER_KEY,
    KIND_KEY,
    LOGIN_PATH,
    MINUS,
    WORDS,
    KindWords,
    ListFilter,
    ListModel,
    ListOrder,
    ListPainted,
    found_actions,
    list_actions,
    list_table,
    render_list,
    shown_name,
    state_parts,
)
from anishift.cli.interactive.native_image import NativeImage
from anishift.cli.interactive.order_form import OrderForm, render_orders
from anishift.cli.interactive.state_texts import TOO_MANY_WINDOWS, safe_text
from anishift.cli.interactive.text_input import TextInput
from anishift.cli.resident import ResidentSession
from anishift.errors import AniShiftError
from anishift.paths import COVER_PAYLOADS, cover_name
from anishift.platform.local_control import TOO_MANY_CONNECTIONS, ControlError, ControlErrorCode
from anishift.text.plural import plural
from anishift.utils.logger import get_logger

__all__ = [
    "COVER_HOSTS",
    "REREAD_AFTER",
    "AccountRow",
    "CoverFetcher",
    "CoverStore",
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


_REFRESH_TIMEOUT_S: Final[float] = 600.0
"""Longest wait for one reading of the list; MyAnimeList gets one request per second."""

_LOGIN_TIMEOUT_S: Final[float] = 330.0
"""Longest wait for a sign-in, a little above the 300 s the resident gives the browser."""

_SEARCH_TIMEOUT_S: Final[float] = 120.0
"""Longest wait for the titles found in MyAnimeList, which may stand behind one reading of the list."""

_KEY_TIMEOUT_S: Final[float] = 10.0
"""Longest wait for an answer to D, S or E, above the 8 s in which the resident ends its two questions."""

_CLOSE_TIMEOUT_S: Final[float] = 10.0
"""Longest wait of a closing panel until the resident takes its last changes, which the panel would lose with itself."""

_NOTICE_CELLS: Final[int] = 76
"""Room of a message shown on another tab, which fits the narrowest panel with a table."""

_ASKING_ENTRY: Final[str] = "Szukam tytułu w AniList…"
"""Answer to D or S while the resident asks for the AniList entry."""

_READING_TITLE: Final[str] = "Wczytuję tytuł z MyAnimeList…"
"""Answer to N on a search result while the resident reads a title that is not on the list."""

_NEEDS_SIGN_IN: Final[frozenset[str]] = frozenset({ListRefusal.SIGNED_OUT, ListRefusal.LOGIN_REQUIRED})
"""Refusals that only a sign-in ends."""

_AGAIN: Final[str] = "spróbuj ponownie"
"""End of a refusal that a later press may avoid."""

_PASSING: Final[frozenset[str]] = frozenset({ListRefusal.UNAVAILABLE, ListRefusal.PAUSED, ListRefusal.PAIR_UNAVAILABLE})
"""Refusals that end by themselves."""

_SEARCH_LETTERS: Final[int] = 3
"""Fewest letters MyAnimeList searches for."""

_DIGITS: Final[str] = "0123456789"
"""Keys that rate an entry."""

_MINUS_KEYS: Final[frozenset[str]] = frozenset({"text:-", f"text:{MINUS}"})
"""Keys that take one episode or chapter back."""

_CHANGE_KEYS: Final[frozenset[str]] = frozenset(
    {"text:+", "text:c", "enter", "delete", *_MINUS_KEYS, *(f"text:{digit}" for digit in _DIGITS)}
)
"""Keys that change the marked entries or the one under the cursor."""

_CLIENT_PAGE: Final[str] = "https://myanimelist.net/apiconfig"
"""Page on which the owner creates the MyAnimeList application and finds its Client ID."""

_TICK_S: Final[float] = 1.0
"""Pace of the countdown and of the check for an old copy while the tab is open."""

COVER_HOSTS: Final[frozenset[str]] = frozenset({"cdn.myanimelist.net", "api-cdn.myanimelist.net"})
"""Hosts of the cover addresses the MAL API answers with; any other address is skipped."""

_COVER_NEIGHBOURS: Final[int] = 3
"""Rows above and below the followed one whose covers are fetched ahead."""

_COVER_BYTES: Final[int] = 2 * 1024 * 1024
"""Largest cover file accepted."""

_COVER_STORE_BYTES: Final[int] = 320 * 1024 * 1024
"""Room of the stored covers and their SIXEL payloads; the oldest go first."""

_COVER_TIMEOUT_S: Final[float] = 15.0
"""Longest wait for one cover."""

_MOVES: Final[frozenset[str]] = frozenset({"up", "down", "pageup", "pagedown", "home", "end"})
"""Keys moving the cursor."""

_BACK_KEYS: Final[frozenset[str]] = frozenset({"escape", "interrupt", "backspace"})
"""Keys going one step back."""

_LEAVE_KEYS: Final[frozenset[str]] = frozenset({"escape", "interrupt"})
"""Keys leaving a form or a field."""

_CLOSING_KEYS: Final[frozenset[str]] = _LEAVE_KEYS | {"enter"}
"""Keys that close a form, whose repeats must not reach the search results under it."""

_CONFLICT: Final[str] = " · zmieniono na MAL, nic nie zapisano · zapisać to, co widać?"
"""Question of a form whose entry changed on MyAnimeList while choices of the owner still stand in it."""

_OVERRULED: Final[str] = " · zmieniono na MAL · twoja zmiana nie weszła, widać wartości z MAL"
"""Sentence of a form in which the change from MyAnimeList replaced every choice of the owner."""

_ENDED: Final[str] = "Proces w tle się zakończył · zmiana nie poszła · zapis uruchomi go ponownie"
"""Question of a form that was open when the resident ended."""

_OTHER_ACCOUNT: Final[str] = "Zmieniono konto MyAnimeList · formularz zamknięty, nic nie zapisano"
"""News of a form closed because its entries belong to the account signed in before."""

_ALL_LEFT: Final[str] = "Zaznaczonych wpisów nie ma już na liście"
"""Answer to a form of marked entries that all left the list."""

_ONE_UNDO: Final[str] = "Przytrzymane Ctrl+Z cofa jedną zmianę · puść i naciśnij jeszcze raz"
"""Answer to an undo that came too fast after the one before it."""

_LOST_ROW: Final[str] = "Zniknął wpis: "
"""Beginning of the sentence about the entry under the cursor that went away without a key."""

_LOST_MARKS: Final[str] = "Zniknęło zaznaczenie: "
"""Beginning of the sentence about marks that went away without a key."""

_FIRST_READING: Final[str] = "Pierwsze czytanie listy z MyAnimeList…"
"""Empty table before the first reading ends."""

_CONNECTING: Final[str] = "Wczytuję listę…"
"""Empty table before the resident answered."""

_NO_RESIDENT: Final[str] = "Brak połączenia z procesem w tle"
"""Answer of the panel when the resident cannot be reached."""

_EMPTY_LIST: Final[str] = "Lista jest pusta · N dodaj tytuł"
"""Empty table of a list with no entry at all."""

_EMPTY_FILTER: Final[str] = "Brak wpisów w tym filtrze · N dodaj tytuł · F następny filtr"
"""Empty table of a filter with no entry."""

_NOTHING_FOUND: Final[str] = "Nic nie znaleziono"
"""Empty table of a search that matches no title."""

_FOUND_ELSEWHERE: Final[str] = "Nic nie znaleziono w tym filtrze · Wszystko: {count} (F)"
"""Empty table of a search that matches only titles of other filters."""

_SEARCHING: Final[str] = "Szukam w MyAnimeList…"
"""Empty table while MyAnimeList looks for a title."""

_NOTHING_TO_UNDO: Final[str] = "Nie ma czego cofnąć na Liście"
"""Answer to Ctrl+Z before any change of this panel."""

_NOTHING_TO_UNDO_HERE: Final[str] = "Nie ma tu czego cofnąć"
"""Answer to Ctrl+Z on the search results or the episodes when the last change was made elsewhere."""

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
        ListRefusal.PROGRESS_ABOVE: "Tytuł nie ma tylu odcinków, rozdziałów albo tomów",
        ListRefusal.COMPLETED_PARTIAL: "Obejrzane i Przeczytane mają zawsze pełną liczbę",
        ListRefusal.NO_PAIR: "Ten tytuł nie ma wspólnego numeru w MyAnimeList i AniList",
        ListRefusal.PAIR_UNAVAILABLE: "Nie można teraz sprawdzić numeru tytułu w MyAnimeList i AniList",
        ListRefusal.NOT_COUNTED: "MyAnimeList nie liczy tego odcinka",
        TOO_MANY_CONNECTIONS: TOO_MANY_WINDOWS,
        ControlErrorCode.UNKNOWN_COMMAND: "Proces w tle jest starszy niż panel · uruchom go ponownie",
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


@dataclass(frozen=True, slots=True)
class CoverStore:
    """Pictures of one kind and the directory they are kept in, because the numbers of both kinds overlap."""

    images: CoverImages
    directory: Callable[[], Path]


@dataclass(frozen=True, slots=True)
class _FoundRows:
    entries: tuple[ListRow, ...]


class _Line:
    """One connection to the resident, opened when the first command needs it, but never to start one that ended."""

    def __init__(self, parent: ResidentSession, ended: Callable[[], bool]) -> None:
        self._parent: ResidentSession = parent
        self._ended: Callable[[], bool] = ended
        self._session: ResidentSession | None = None

    def open(self) -> ResidentSession:
        if self._session is None and self._ended():
            message: str = "The resident ended"
            raise ControlError(message, code=ControlErrorCode.REFUSED)
        if self._session is None:
            self._session = self._parent.new_session()
        return self._session

    def close(self) -> None:
        if self._session is not None:
            self._session.close()
        self._session = None


@dataclass(frozen=True, slots=True)
class AccountRow:
    """One step of the MyAnimeList sign-in screen with the *help* shown while the cursor stands on it."""

    key: str
    label: str
    current: str
    help: str


# ── Failures ──────────────────────────────────────────────────────────────────


def _background(job: Job) -> None:
    threading.Thread(target=job, name="anishift-mal-tab", daemon=True).start()


def _refusal(problem: BaseException) -> str:
    reason: str = problem.reason or problem.code if isinstance(problem, ControlError) else ""
    if isinstance(problem, ControlError) and problem.connection_lost and reason not in _REFUSALS:
        return _NO_RESIDENT
    return _REFUSALS.get(reason, "Polecenie listy nie powiodło się")


def _passing_refusal(problem: BaseException) -> str:
    reason: str = problem.reason if isinstance(problem, ControlError) else ""
    return f"{_refusal(problem)} · {_AGAIN}" if reason in _PASSING else _refusal(problem)


def _status(answer: Mapping[str, object]) -> ListStatus:
    return decode_view(ListStatus, dict(answer))


# ── Covers ────────────────────────────────────────────────────────────────────


def download_cover(
    address: str, client: httpx.Client | None = None, *, hosts: Collection[str] = COVER_HOSTS
) -> bytes | None:
    """Download one cover over HTTPS from one of *hosts*, without redirects, up to two megabytes."""
    try:
        url: httpx.URL = httpx.URL(address)
    except httpx.InvalidURL:
        return None
    if url.scheme != "https" or url.host not in hosts:
        logger.warning("A cover address outside its hosts was skipped")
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
        logger.info("A cover was not downloaded", error_class=type(problem).__name__)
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


class CoverFetcher:
    """Fetch covers on one thread, the ones by the cursor first and the rest of the list after them."""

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
        self._later: dict[int, str] = {}
        self._failed: set[int] = set()
        self._busy: bool = False
        self._stored: set[int] | None = None

    def stored(self) -> frozenset[int]:
        """Return the numbers of the covers on the disk."""
        with self._lock:
            if self._stored is None:
                self._stored = set(stored_covers(self._directory()))
            return frozenset(self._stored)

    def retry_failed(self) -> None:
        """Let the covers that could not be fetched be asked for again."""
        with self._lock:
            self._failed.clear()

    def want(self, addresses: Iterable[tuple[int, str]]) -> None:
        """Fetch these covers before any other."""
        missing: dict[int, str] = self._missing(addresses)
        with self._lock:
            self._wanted = missing
        self._start()

    def fill(self, addresses: Iterable[tuple[int, str]]) -> None:
        """Fetch the covers of the whole list in this order whenever none is wanted by the cursor."""
        missing: dict[int, str] = self._missing(addresses)
        with self._lock:
            self._later = missing
        self._start()

    def _missing(self, addresses: Iterable[tuple[int, str]]) -> dict[int, str]:
        stored: frozenset[int] = self.stored()
        with self._lock:
            return {mal_id: url for mal_id, url in addresses if mal_id not in stored and mal_id not in self._failed}

    def _start(self) -> None:
        with self._lock:
            if self._busy or not (self._wanted or self._later):
                return
            self._busy = True
        self._run_job(self._work)

    def _work(self) -> None:
        while True:
            with self._lock:
                source: dict[int, str] = self._wanted or self._later
                if not source:
                    self._busy = False
                    return
                mal_id: int = next(iter(source))
                url: str = source[mal_id]
                self._wanted.pop(mal_id, None)
                self._later.pop(mal_id, None)
            self._fetch(mal_id, url)

    def _fetch(self, mal_id: int, url: str) -> None:
        data: bytes | None = self._download(url)
        removed: frozenset[int] = frozenset()
        try:
            if data is not None:
                store_cover(data, self._directory(), mal_id)
                removed = _trim(self._directory(), _COVER_STORE_BYTES)
        except (AniShiftError, OSError) as problem:
            logger.warning("A cover was not stored", error_class=type(problem).__name__)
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


def _addresses(titles: Iterable[MalTitle]) -> list[tuple[int, str]]:
    return [(title.mal_id, title.picture_url) for title in titles if title.picture_url]


def _gone(view: KindView, lost: Set[int]) -> str:
    if any(view.rows[mal_id].listed is not None for mal_id in lost if mal_id in view.rows):
        return f" · nie {plural(len(lost), 'należy', 'należą', 'należy')} już do tego widoku"
    return f" · nie ma {plural(len(lost), 'go', 'ich', 'ich')} już na liście"


class MalListTab:
    """Hold what the Lista tab shows and ask the resident for it outside the interface thread."""

    def __init__(  # noqa: PLR0913 - one line for each piece of the shown state
        self,
        session: ResidentSession,
        invalidate: Callable[[], None],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        covers: Mapping[MalKind, CoverStore] = MappingProxyType({}),
        has_client_id: Callable[[], bool] = lambda: True,
        download: Callable[[str], bytes | None] = download_cover,
        run: Runner = _background,
        open_anime: Callable[[Opening], None] = lambda _: None,
        columns: ChosenColumns | None = None,
    ) -> None:
        self._parent: ResidentSession = session
        self._columns: ChosenColumns = columns or ChosenColumns()
        self._open_anime: Callable[[Opening], None] = open_anime
        self._opening: object = None
        self._visiting: bool = False
        self._invalidate: Callable[[], None] = invalidate
        self._clock: Callable[[], datetime] = clock
        self._covers: Mapping[MalKind, CoverStore] = covers
        self._has_client_id: Callable[[], bool] = has_client_id
        self._run: Runner = run
        self._fetchers: dict[MalKind, CoverFetcher] = {
            kind: CoverFetcher(store.directory, download, run, invalidate) for kind, store in covers.items()
        }
        self._lock: threading.RLock = threading.RLock()
        self._sent: threading.Condition = threading.Condition(self._lock)
        self._views: Mapping[MalKind, KindView] = {kind: KindView(kind) for kind in MalKind}
        self._view: KindView = self._views[MalKind.ANIME]
        self._status: ListStatus | None = None
        self._account: int | None = None
        self._unread: str = ""
        self.input: TextInput | None = None
        self._sending: list[Operation] = []
        self._undo: list[Operation] = []
        self._form: EntryForm | None = None
        self._orders: OrderForm[ListOrder] | None = None
        self._orders_closed: bool = False

        self._asking: bool = False
        self._speech: Speech = Speech()
        self._ended: bool = False
        self._failed: bool = False
        self._seen: int | None = None
        self._pressed: tuple[str, float] = ("", 0.0)
        self._cover_id: int | None = None
        self._cover_kind: MalKind = MalKind.ANIME
        self._filled_filter: ListFilter | None = None
        self._filled_rows: Mapping[int, ListRow] | None = None
        self._working: bool = False
        self._dirty: bool = False
        self._followed: bool = False
        self._known_old: bool = False
        self._revision: int = 0
        self._announced: int = 0
        self._refreshing: bool = False
        self._open: threading.Event | None = None

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def enter(self) -> None:
        """Read the list from the resident as the tab opens, and watch its age while it stays open."""
        with self._lock:
            if self._open is not None:
                return
            opened: threading.Event = threading.Event()
            self._open = opened
            for view in self._views.values():
                view.attempted = None
            self._look_anew()
        for fetcher in self._fetchers.values():
            fetcher.retry_failed()
        self._reload()
        self._run_ticker(opened)

    def leave(self) -> None:
        """Stop watching; the last read list stays for the next visit."""
        with self._lock:
            if self._open is not None:
                self._open.set()
            self._open = None
            self._visiting = False
            self.call_off()
            self.input, self._asking = None, False
            self._orders = None
            if self._form is None:
                self._speech.question = None

    def leave_form(self) -> bool:
        """Save an open form and answer whether the owner may leave the tab, or has to read what stopped the change."""
        with self._lock:
            if self._form is None:
                return True
            return self._speech.question is None and self._save_form(self._form, None, leaving=True)

    def end(self) -> None:
        """Take note that the resident ended, and ask what to do with the changes of an open form."""
        with self._lock:
            self._ended = True
            if self._form is not None and self._form.touched:
                self._ask_form(self._form, Message(_ENDED))

    @property
    def holding(self) -> bool:
        """Whether the shown tab has a change that did not reach the resident, which the owner has to see first."""
        with self._lock:
            touched: bool = self._form is not None and self._form.touched
            return self._open is not None and (touched or bool(self._sending) or self._failed)

    def close(self) -> None:
        """Leave the tab as the panel closes and wait a bounded time until the resident has its last changes."""
        with self._sent:
            if not self._ended:
                self.leave_form()
                self._sent.wait_for(lambda: not self._sending, _CLOSE_TIMEOUT_S)
            self.leave()
            unsaved: bool = self._form is not None and self._form.touched
            if self._sending or unsaved:
                logger.warning(
                    "The panel closed with changes of the MAL list left out",
                    waiting=len(self._sending),
                    unsaved_form=unsaved,
                )

    @property
    def editing(self) -> bool:
        """Whether a form is open."""
        return self._form is not None

    @property
    def column_choice(self) -> ColumnChoice | None:
        """Return the columns to choose from for the shown table, none while a field or a form takes the letters."""
        busy: bool = self.input is not None or self._form is not None or self._orders is not None
        return None if busy else COLUMN_CHOICES[self._view.kind]

    @property
    def choosing_order(self) -> bool:
        """Whether the window with the orders is open."""
        return self._orders is not None

    def close_orders(self) -> None:
        """Close the window with the orders and keep the present one."""
        with self._lock:
            self._orders = None

    def known(self) -> Mapping[int, ListRow] | None:
        """Return the anime entries by their MyAnimeList number and keep them fresh from the first call on."""
        if not self._followed:
            self.read_known()
        view: KindView = self._views[MalKind.ANIME]
        return None if view.page is None or view.page.read_at is None else view.rows

    def read_known(self) -> None:
        """Read the anime entries for the search results."""
        with self._lock:
            self._followed = self._known_old = True
        self._work_soon()

    def changed(self, revision: int | None = None) -> None:
        """Read again after the resident announced a change, unless an answer already brought that *revision*."""
        with self._lock:
            opened: bool = self._open is not None
            if not opened and not self._followed:
                return
            if self._followed and (not opened or self._view.kind is not MalKind.ANIME):
                self._known_old = True
            if opened and revision is None:
                self._dirty = True
            elif opened and revision is not None:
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
        line: _Line = _Line(self._parent, lambda: self._ended)
        try:
            while (job := self._next_job()) is not None:
                if isinstance(job, Operation):
                    self._send(line, job)
                elif isinstance(job, int):
                    self._tell_seen(line, job)
                elif job == "known":
                    self._read_known(line)
                else:
                    self._read(line)
                self._invalidate()
        except Exception:
            with self._lock:
                self._working = self._dirty = self._known_old = False
                self._drop_sending("Polecenie listy nie powiodło się")
                self._sent.notify_all()
            raise
        finally:
            line.close()
        self._reread_old()

    def _next_job(self) -> Operation | int | Literal["read", "known"] | None:
        with self._lock:
            if self._sending:
                return self._sending[0]
            self._sent.notify_all()
            if self._seen is not None:
                number, self._seen = self._seen, None
                return number
            if self._dirty or self._announced > self._revision:
                self._dirty, self._announced = False, 0
                return "read"
            if self._known_old:
                self._known_old = False
                return "known"
            self._working = False
            return None

    def _read(self, line: _Line) -> None:
        try:
            status, page = self._fetch(line, self._view.kind)
        except (AniShiftError, OSError, ValueError) as problem:
            line.close()
            logger.warning("The MAL list was not read", error_class=type(problem).__name__)
            with self._lock:
                self._unread = _refusal(problem)
            return
        with self._lock:
            self._take(status, page)

    def _read_known(self, line: _Line) -> None:
        try:
            page: ListPage = self._page(line.open(), MalKind.ANIME)
        except (AniShiftError, OSError, ValueError) as problem:
            line.close()
            logger.warning("The MAL list was not read for the search", error_class=type(problem).__name__)
            return
        with self._lock:
            self._views[MalKind.ANIME].adopt(page)
            self._overlay(MalKind.ANIME)

    def _fetch(self, line: _Line, kind: MalKind) -> tuple[ListStatus, ListPage]:
        session: ResidentSession = line.open()
        status: ListStatus = _status(session.command("list_status"))
        return status, self._page(session, kind)

    def _page(self, session: ResidentSession, kind: MalKind) -> ListPage:
        return decode_view(ListPage, dict(session.command("list_show", {"kind": kind.value})))

    def _take(self, status: ListStatus, page: ListPage) -> None:
        self._status = status
        self._unread = ""
        self._revision = page.revision
        self._speech.hear(status.notices)
        self._follow_account(status)
        self._views[page.kind].adopt(page)
        self._overlay(page.kind)

    def _follow_account(self, status: ListStatus) -> None:
        if self._account is not None and status.account != self._account:
            self._undo.clear()
            self._sending.clear()
            if self._form is not None:
                self._form = self._speech.question = None
                self._speech.warn(Message(_OTHER_ACCOUNT))
        self._account = status.account

    def _overlay(self, kind: MalKind) -> None:
        view: KindView = self._views[kind]
        pointed: ListRow | None = view.pointed()
        self._tell_lost(view, view.overlay(self._sending))
        if pointed is None or not view.shown or view.place(pointed.title.mal_id) is not None:
            return
        if any(pointed.title.mal_id in operation.edits for operation in self._sending):
            return
        self._warn_lost(
            view, Message(_LOST_ROW, safe_text(shown_name(pointed.title)), _gone(view, {pointed.title.mal_id}))
        )
        view.lost_cursor = True

    def _look_anew(self) -> None:
        self._view.held.clear()
        self._tell_lost(self._view, self._view.arrange())

    def _tell_lost(self, view: KindView, lost: frozenset[int]) -> None:
        if not lost:
            return
        rows: list[ListRow] = [view.rows[mal_id] for mal_id in lost if mal_id in view.rows]
        told: Message = Message(f"{_LOST_MARKS}{entries_text(len(lost))}{_gone(view, lost)}")
        if len(lost) == 1 and rows:
            told = Message(_LOST_MARKS, safe_text(shown_name(rows[0].title)), _gone(view, lost))
        self._warn_lost(view, told)

    def _warn_lost(self, view: KindView, told: Message) -> None:
        view.lost_marks = told
        view.lost_told = view.lost_cursor = False
        self._speech.add(told)

    def _switch_kind(self) -> None:
        self._view = self._views[MalKind.MANGA if self._view.kind is MalKind.ANIME else MalKind.ANIME]
        self._view.follow = True
        self._cover_id = None
        self._look_anew()
        self._reload()

    def _read_at(self) -> datetime | None:
        return None if self._view.page is None else self._view.page.read_at

    def _paused(self) -> bool:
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
            tried: bool = self._view.attempted is not None and now - self._view.attempted <= REREAD_AFTER
            if self._open is None or not old or tried:
                return
        self.refresh()

    def refresh(self) -> None:
        """Ask the resident to read MyAnimeList now, unless it cannot or a reading already runs."""
        with self._lock:
            status: ListStatus | None = self._status
            if self._ended or self._refreshing or not self._readable() or (status is not None and status.reading):
                return
            self._refreshing = True
            view: KindView = self._view
            view.attempted = self._clock()
            view.unrefreshed = ""
        self._run(lambda: self._refresh(view))

    def _refresh(self, view: KindView) -> None:
        session: ResidentSession | None = None
        problem_text: str = ""
        try:
            session = self._parent.new_session()
            session.command("list_refresh", {"kinds": [view.kind.value]}, timeout_s=_REFRESH_TIMEOUT_S)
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
            view.unrefreshed = problem_text
        self._reload()

    # ── Sending ───────────────────────────────────────────────────────────────

    def _push(self, operation: Operation) -> None:
        view: KindView = self._views[operation.kind]
        operation.expect(view.rows)
        operation.searched = self._visiting
        view.hold(operation.edits)
        if operation.action is Action.REMOVE:
            view.marks -= operation.edits.keys()
        self._sending.append(operation)
        if operation.undoes is None:
            self._undo.append(operation)
        self._speech.say(outcome(operation), operation)
        view.follow = True
        self._overlay(operation.kind)
        self._work_soon()

    def _send(self, line: _Line, operation: Operation) -> None:
        with self._lock:
            operation.rebase()
            payload: dict[str, object] = operation.payload()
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
            if isinstance(problem, ControlError) and (problem.answered or not problem.connection_lost):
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
        base: dict[int, ListRow] = self._views[operation.kind].base
        for mal_id in operation.edits:
            if mal_id in operation.after:
                base[mal_id] = operation.after[mal_id]
            else:
                base.pop(mal_id, None)
        self._dirty |= answer.revision != self._revision + 1
        self._revision = answer.revision
        if self._status is not None:
            self._status = replace(self._status, waiting=answer.waiting)
        self._sending.remove(operation)
        self._overlay(operation.kind)
        if operation.changes_anything:
            self._speech.correct(operation, outcome(operation))
            return
        told: Message = outcome(operation) if raised_to_full(operation) else Message("Nic się nie zmieniło")
        self._speech.correct(operation, told)
        self._undo = [item for item in self._undo if item is not operation]

    def _refuse(self, operation: Operation, problem: ControlError) -> None:
        ids: list[int] = list(operation.edits)
        named: object = problem.context.details.get("mal_id")
        refused: int = named if isinstance(named, int) else ids[0] if len(ids) == 1 else 0
        reason: str = _refusal(problem)
        with self._lock:
            rows: Mapping[int, ListRow] = self._views[operation.kind].rows
            sides: tuple[Mapping[int, ListRow], ...] = (rows, operation.before, operation.after)
            row: ListRow | None = next((side[refused] for side in sides if refused in side), None)
            lead: str = "Zmiana nie weszła · " if len(ids) == 1 else f"Zmiana nie weszła: {entries_text(len(ids))} · "
            name: str = "" if row is None else safe_text(shown_name(row.title))
            self._fail(operation)
            self._speech.warn(Message(lead, name, f" · {reason}" if name else reason))
            self._dirty = True

    def _check_lost(self, line: _Line, operation: Operation) -> None:
        try:
            status, page = self._fetch(line, operation.kind)
        except (AniShiftError, OSError, ValueError) as problem:
            line.close()
            with self._lock:
                self._drop_sending(
                    _refusal(problem) if isinstance(problem, ControlError) else _NO_RESIDENT, sent=operation
                )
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
        self._sending = [item for item in self._sending if item is not operation and item.undoes is not operation]
        self._undo = [item for item in self._undo if item is not operation]
        operation.failed = self._failed = True
        if operation.undoes is not None and not operation.undoes.failed:
            self._undo = sorted((*self._undo, operation.undoes), key=lambda item: item.at)
        self._overlay(operation.kind)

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
            self._opening = None
            self._failed = False
            if key.casefold() not in _CHANGE_KEYS:
                self._view.forget_cursor()
            repeated: bool = self._repeats(key)
            if self._taken_by_orders(key, repeated=repeated):
                return True
            if self.input is None and (self._holds(key, repeated=repeated) or self._misses(key, repeated=repeated)):
                return True
            question: Question | None = self._speech.begin()
            if self.input is not None:
                self._input_key(key)
            elif self._form is not None:
                self._form_key(self._form, key, question)
            elif question is not None and key in _BACK_KEYS:
                return True
            elif self._view.found is not None:
                return self._entry_key(key, question) or self._found_key(key)
            else:
                return self._entry_key(key, question) or self._list_key(key)
            return True

    def handle_found(self, key: str, mal_id: int | None, title: str) -> bool:
        """Consume a key pressed on *title* in the results or episodes of Anime and report whether the list took it."""
        with self._lock:
            repeated: bool = self._repeats(key)
            adding: bool = key.casefold() == "text:n"
            if repeated and (adding or key in _CLOSING_KEYS):
                return True
            if repeated and key == "undo" and self._visiting:
                return self._holds(key, repeated=True)
            if key in _CLOSING_KEYS:
                self._pressed = ("", 0.0)
            if self._visiting:
                self.hush()
            if adding:
                self._visit(mal_id, title)
            elif key == "undo" and self._undo and self._undo[-1].searched:
                self._start_visit()
                self._take_back(None)
            elif key == "undo" and self._visiting:
                self._speech.say(Message(_NOTHING_TO_UNDO_HERE))
            else:
                return False
            return True

    def hush(self) -> None:
        """Drop the answer the owner has read and call off a form that is still being opened."""
        with self._lock:
            self._opening = None
            self._failed = False
            self._speech.begin()

    def call_off(self) -> None:
        """Forget a title that is still being read, so its late answer opens nothing."""
        with self._lock:
            if self._opening is not None:
                self._opening = None
                self._speech.begin()

    def _repeats(self, key: str) -> bool:
        last, at = self._pressed
        now: float = time.monotonic()
        self._pressed = (key, now)
        return key == last and now - at < HELD_KEY_S

    def _holds(self, key: str, *, repeated: bool) -> bool:
        if not repeated:
            return False
        if key == "undo" and self._speech.question is None:
            self._speech.say(Message(_ONE_UNDO))
            return True
        leaves: bool = self._form is not None and (key == "enter" or key in _LEAVE_KEYS)
        if self._speech.question is not None or key == "delete" or leaves:
            return True
        many: bool = len(self._view.marks) > CONFIRM_ABOVE and self._form is None and self._view.found is None
        return many and key.casefold() in _CHANGE_KEYS

    def _misses(self, key: str, *, repeated: bool) -> bool:
        view: KindView = self._view
        elsewhere: bool = self._form is not None or view.found is not None
        if view.lost_marks is None or elsewhere or key.casefold() not in _CHANGE_KEYS:
            return False
        if view.lost_told and not repeated:
            view.lost_marks = None
            return False
        view.lost_told = True
        self._speech.begin()
        self._speech.say(replace(view.lost_marks, tail=f"{view.lost_marks.tail} · nic nie zmieniono"))
        return True

    def _taken_by_orders(self, key: str, *, repeated: bool) -> bool:
        if self._orders is None:
            self._orders_closed = self._orders_closed and repeated
            return self._orders_closed
        order: ListOrder | None = self._orders.handle(key)
        if order is not None:
            self._view.sort(order)
        if key == "enter" or key in _BACK_KEYS:
            self._orders = None
            self._orders_closed = True
        return True

    def _list_key(self, key: str) -> bool:
        letter: str = key.casefold()
        view: KindView = self._view
        if key.startswith(FILTER_KEY):
            view.choose(ListFilter(key.removeprefix(FILTER_KEY)))
        elif letter == "text:f":
            view.next_filter()
        elif letter == "text:t":
            self._orders = OrderForm(COLUMN_CHOICES[view.kind].name, WORDS[view.kind].orders, view.order)
        elif letter == KIND_KEY:
            self._switch_kind()
        elif letter in {"space", "text:a"}:
            view.mark(every=letter == "text:a")
        elif letter in {"text:d", "text:s"}:
            if view.kind is MalKind.ANIME:
                self._open_entry(subscribes=letter == "text:s")
        elif letter == "text:/":
            self.input = TextInput(view.query)
        elif letter == "text:r":
            view.settle()
            self.refresh()
        elif key in _BACK_KEYS and view.marks:
            view.marks.clear()
        elif key in _BACK_KEYS and view.query:
            view.search("")
        else:
            return False
        return True

    def _found_key(self, key: str) -> bool:
        if key in _BACK_KEYS:
            self._tell_lost(self._view, self._view.close_search())
            return True
        return key.startswith(FILTER_KEY) or key.casefold() in {
            "text:f",
            "text:t",
            KIND_KEY,
            "text:/",
            "text:r",
            "space",
        }

    def _entry_key(self, key: str, question: Question | None) -> bool:
        letter: str = key.casefold()
        digit: str = key.removeprefix("text:")
        if key in _MOVES:
            self._view.move(key)
        elif key == "text:+" or key in _MINUS_KEYS:
            self._step(key, 1 if key == "text:+" else -1, question)
        elif len(digit) == 1 and digit in _DIGITS:
            self._rate(key, int(digit) or 10, question)
        elif letter == "text:c":
            self._complete(key, question)
        elif key == "enter":
            self._open_form()
        elif key == "delete":
            self._delete(question)
        elif key == "undo":
            self._take_back(question)
        elif letter == "text:n":
            self._asking = True
            self.input = TextInput("" if self._view.found is None else self._view.found.text)
        else:
            return False
        return True

    def _form_key(self, form: EntryForm, key: str, question: Question | None) -> None:
        leaving: bool = key in _LEAVE_KEYS
        if leaving and question is not None:
            self._form = None
            kept: Message = Message("", form.title, " · nic nie zapisano")
            if form.marked:
                kept = Message(f"Nic nie zapisano · {entries_text(len(question.mal_ids))} bez zmian")
            self._speech.say(kept)
        elif leaving or key == "enter":
            self._save_form(form, question, leaving=leaving)
        else:
            form.handle(key)

    # ── Changes ───────────────────────────────────────────────────────────────

    def _step(self, key: str, step: int, question: Question | None) -> None:
        targets: list[ListRow] = self._view.targets()
        if len(targets) == 1 and targets[0].listed is None and step > 0 and self._view.found is None:
            self._push(addition(targets[0], EntryEdit(step=step), self._clock()))
            return
        words: KindWords = WORDS[self._view.kind]
        self._change(key, targets, EntryEdit(step=step), question, words.all_seen if step > 0 else words.none_seen)

    def _rate(self, key: str, score: int, question: Question | None) -> None:
        self._change(key, self._view.targets(), EntryEdit(score=score), question, f"ma już ocenę {score}")

    def _complete(self, key: str, question: Question | None) -> None:
        targets: list[ListRow] = self._view.targets()
        idle: str = f"ma już {WORDS[self._view.kind].filters[ListFilter.COMPLETED]}"
        if any(row.listed is None or not row.listed.score for row in targets):
            idle = f"{idle} · {RATE_HINT}"
        self._change(key, targets, EntryEdit(status=MalStatus.COMPLETED), question, idle)

    def _change(self, key: str, targets: list[ListRow], edit: EntryEdit, question: Question | None, idle: str) -> None:
        if len(targets) == 1 and targets[0].listed is None:
            keys: str = "+ albo Enter" if self._view.found is None else "Enter"
            self._speech.say(
                Message("", safe_text(shown_name(targets[0].title)), f" · najpierw dodaj na listę: {keys}")
            )
            return
        self._apply(key, targets, {row.title.mal_id: edit for row in targets}, question, idle)

    def _apply(  # noqa: PLR0913 - one parameter for each fact of the change
        self,
        key: str,
        targets: list[ListRow],
        edits: Mapping[int, EntryEdit],
        question: Question | None,
        idle: str,
        *,
        skipped: int = 0,
    ) -> bool:
        if not targets:
            return True
        name: str = safe_text(shown_name(targets[0].title))
        try:
            operation: Operation | None = change(targets, edits, self._clock())
        except MalListError as refusal:
            told: Message = Message("", name, f" · {_REFUSALS.get(refusal.reason, 'tej zmiany nie da się zapisać')}")
            if self._form is None:
                self._speech.say(told)
            else:
                self._ask_form(self._form, told)
            return False
        left_out: str = skipped_text(skipped)
        if operation is None:
            self._speech.say(
                Message("", name, f" · {idle}{left_out}")
                if len(targets) == 1
                else Message(f"Nic do zmiany w zaznaczonych{left_out}")
            )
            return True
        operation.skipped = skipped
        pressed: str = MINUS if key == "text:-" else key.removeprefix("text:").upper()
        again: str = "" if self._form is not None else f" {pressed} jeszcze raz"
        asked: Message = Message(f"Zmienić {entries_text(len(operation.edits))}?{again}{left_out}")
        agreed: bool = self._form is not None and question is not None
        many: bool = len(operation.edits) > CONFIRM_ABOVE
        if many and not agreed and not self._confirmed(key, operation, question, asked):
            return False
        self._push(operation)
        return True

    def _confirmed(self, key: str, operation: Operation, question: Question | None, asked: Message) -> bool:
        wanted: Question = Question(key, frozenset(operation.edits), asked)
        if question is not None and (question.key, question.mal_ids) == (wanted.key, wanted.mal_ids):
            return True
        self._speech.question = wanted
        return False

    def _delete(self, question: Question | None) -> None:
        targets: list[ListRow] = self._view.targets()
        outside: bool = all(row.listed is None for row in targets)
        if not targets or (outside and self._view.found is not None):
            return
        operation: Operation = removal(targets, self._clock())
        if outside:
            self._push(operation)
            return
        warning: str = "? Daty i notatki z MAL przepadną · Del jeszcze raz"
        name: str = safe_text(shown_name(targets[0].title))
        asked: Message = Message("Usunąć ", name, warning)
        if len(targets) > 1:
            asked = Message(f"Usunąć {entries_text(len(targets))}{warning}")
        if self._confirmed("delete", operation, question, asked):
            self._push(operation)

    def _take_back(self, question: Question | None) -> None:
        view: KindView | None = self._views[self._undo[-1].kind] if self._undo else None
        if view is None or view.page is None:
            self._speech.say(Message(_NOTHING_TO_UNDO if view is None else _CONNECTING))
            return
        done: Operation = self._undo[-1]
        operation: Operation = undo(done, view.rows, self._clock())
        asked: Message = Message(f"Cofnąć zmianę w {len(operation.edits)} wpisach? Ctrl+Z jeszcze raz")
        if len(operation.edits) > CONFIRM_ABOVE and not self._confirmed("undo", operation, question, asked):
            return
        self._undo.pop()
        if not operation.edits:
            single: ListRow | None = next(iter({**done.before, **done.after}.values())) if operation.left == 1 else None
            name: str = "" if single is None else safe_text(shown_name(single.title))
            self._speech.say(Message(name or entries_text(operation.left), "", " · zmienione później, nie cofam"))
            return
        self._push(operation)
        shown: int | None = view.place(next(iter(operation.edits)))
        if shown is not None:
            view.point(shown)

    # ── Form ──────────────────────────────────────────────────────────────────

    def _open_form(self) -> None:
        targets: list[ListRow] = self._view.targets()
        if targets:
            marked: bool = bool(self._view.marks) and self._view.found is None
            self._form = EntryForm(targets, marked=marked, status=self._first_status(targets[0]))

    def _start_visit(self) -> None:
        self._visiting = True
        self.enter()

    def _visit(self, mal_id: int | None, title: str) -> None:
        self._start_visit()
        if mal_id is None:
            self._speech.say(Message("", safe_text(title), f" · {_REFUSALS[ListRefusal.NO_PAIR]}"))
            return
        row: ListRow | None = self._views[MalKind.ANIME].rows.get(mal_id)
        if row is not None and row.listed is not None:
            self._form = EntryForm((row,))
            return
        self._speech.say(Message("", safe_text(title), f" · {_READING_TITLE}"))
        opening: object = object()
        self._opening = opening
        self._run(lambda: self._ask_title(opening, mal_id, title))

    def _ask_title(self, opening: object, mal_id: int, title: str) -> None:
        payload: dict[str, object] = {"kind": MalKind.ANIME.value, "mal_id": mal_id}
        row: ListRow | Exception = self._answer(
            "list_title", payload, lambda answer: decode_view(ListRow, dict(answer)), _SEARCH_TIMEOUT_S
        )
        with self._lock:
            if self._opening is not opening or not self._visiting:
                return
            self._opening = None
            if isinstance(row, Exception):
                reason: str = row.reason if isinstance(row, ControlError) else ""
                hint: str = f" · zaloguj: {LOGIN_PATH}" if reason in _NEEDS_SIGN_IN else ""
                self._speech.say(Message("", safe_text(title), f" · {_passing_refusal(row)}{hint}"))
            else:
                self._speech.begin()
                self._form = EntryForm((self._learned(row),), status=self._first_status(row))
        self._invalidate()

    def _first_status(self, row: ListRow) -> MalStatus:
        shown: bool = row.title.mal_id in self._views[row.title.kind].rows
        downloaded: bool = row.local is not None and row.local.downloaded is not None
        return MalStatus.CURRENT if shown or downloaded else MalStatus.PLANNED

    def _learned(self, row: ListRow) -> ListRow:
        if row.listed is None:
            return row
        view: KindView = self._views[row.title.kind]
        view.base[row.title.mal_id] = row
        self._overlay(view.kind)
        return view.rows.get(row.title.mal_id, row)

    def _ask_form(self, form: EntryForm, message: Message) -> None:
        if len(form.rows) > CONFIRM_ABOVE:
            message = replace(message, tail=f"{message.tail} · {entries_text(len(form.rows))}")
        self._speech.question = Question("enter", frozenset(row.title.mal_id for row in form.rows), message)

    def _show_newer(self, form: EntryForm, newer: list[ListRow]) -> None:
        self._form = form
        name: str = safe_text(shown_name(newer[0].title)) if len(newer) == 1 else entries_text(len(newer))
        if form.touched:
            self._ask_form(form, Message("", name, _CONFLICT))
        else:
            self._speech.say(Message("", name, _OVERRULED))

    def _save_form(self, form: EntryForm, question: Question | None, *, leaving: bool) -> bool:
        if self._ended and form.touched and question is None:
            self._ask_form(form, Message(_ENDED))
            return False
        self._ended = self._ended and not form.touched
        if form.adding:
            return self._save_addition(form, wanted=form.touched or not leaving)
        rows: Mapping[int, ListRow] = self._views[form.kind].rows
        opened: dict[int, ListRow] = {row.title.mal_id: row for row in form.rows if row.title.mal_id in rows}
        targets: list[ListRow] = [rows[mal_id] for mal_id in opened]
        skipped: int = form.skipped + len(form.rows) - len(targets)
        newer: list[ListRow] = [
            row for row in targets if form.touched and not same_values(row, opened[row.title.mal_id])
        ]
        if not targets:
            self._form = None
            self._speech.say(Message(_ALL_LEFT if form.marked else _REFUSALS[ListRefusal.NOT_ON_LIST]))
            return not form.touched
        if newer:
            self._show_newer(form.renewed(targets), newer)
            return False
        saved: bool = self._apply("enter", targets, form.edits(targets), question, "bez zmian", skipped=skipped)
        if saved:
            self._form = None
        return saved

    def _save_addition(self, form: EntryForm, *, wanted: bool) -> bool:
        row: ListRow = form.rows[0]
        current: ListRow | None = self._views[form.kind].rows.get(row.title.mal_id)
        present: bool = current is not None and current.listed is not None
        if current is not None and present and form.touched:
            self._show_newer(form.renewed([current]), [current])
            return False
        self._form = None
        if present or not wanted:
            self._speech.say(Message("", form.title, " · jest już na liście" if present else " · nie dodano na listę"))
            return True
        self._push(addition(row, form.edits((row,))[row.title.mal_id], self._clock()))
        return True

    # ── Other tabs ────────────────────────────────────────────────────────────

    def _open_entry(self, *, subscribes: bool) -> None:
        if not self._view.shown:
            return
        row: ListRow = self._view.shown[self._view.cursor]
        seen: int = 0 if row.listed is None else row.listed.progress or 0
        title: str = shown_name(row.title)
        if row.local is not None and row.local.anilist_id is not None:
            self._open_anime(Opening(row.local.anilist_id, title, seen, subscribes))
            return
        self._speech.say(Message("", safe_text(title), f" · {_ASKING_ENTRY}"))
        opening: object = object()
        self._opening = opening
        self._run(lambda: self._ask_entry(opening, row.title.mal_id, Opening(0, title, seen, subscribes)))

    def _answer[T](
        self, kind: str, payload: Mapping[str, object], read: Callable[[Mapping[str, object]], T], timeout_s: float
    ) -> T | Exception:
        line: _Line = _Line(self._parent, lambda: self._ended)
        try:
            return read(line.open().command(kind, payload, timeout_s=timeout_s))
        except (AniShiftError, OSError, ValueError) as problem:
            logger.info(
                "A question about a MAL title was not answered",
                command_kind=kind,
                error_class=type(problem).__name__,
            )
            return problem
        finally:
            line.close()

    def _ask_entry(self, opening: object, mal_id: int, wanted: Opening) -> None:
        found: object = self._answer(
            "list_pair", {"mal_id": mal_id}, lambda answer: answer.get("anilist_id"), _KEY_TIMEOUT_S
        )
        with self._lock:
            if self._opening is not opening:
                return
            self._opening = None
            if not isinstance(found, int):
                problem: Exception = found if isinstance(found, Exception) else ValueError()
                self._speech.say(Message("", safe_text(wanted.title), f" · {_passing_refusal(problem)}"))
        if isinstance(found, int):
            self._open_anime(replace(wanted, anilist_id=found))
        self._invalidate()

    def watch(self, anilist_id: int, episode: int, tell: Callable[[WatchedAnswer], None]) -> None:
        """Mark one *episode* as watched on the list and *tell* what became of it."""
        at: datetime = self._clock()
        self._run(lambda: self._send_watched(anilist_id, episode, at, tell))

    def _send_watched(self, anilist_id: int, episode: int, at: datetime, tell: Callable[[WatchedAnswer], None]) -> None:
        line: _Line = _Line(self._parent, lambda: self._ended)
        payload: dict[str, object] = {"anilist_id": anilist_id, "episode": episode}
        try:
            if self._account is None:
                status: ListStatus = _status(line.open().command("list_status"))
                with self._lock:
                    self._follow_account(status)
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
            anime: KindView = self._views[MalKind.ANIME]
            if anime.page is not None:
                anime.base |= {row.title.mal_id: row for row in answer.entries}
                self._overlay(anime.kind)
        return message.fitted(_NOTICE_CELLS)

    def tell(self, sentence: str) -> None:
        """Show a *sentence* from another tab under the table, now or at the next visit."""
        with self._lock:
            self._speech.warn(Message(sentence))

    # ── Search in MyAnimeList ─────────────────────────────────────────────────

    def _find(self, text: str) -> None:
        view: KindView = self._view
        found: Found = view.open_search(text)
        self._run(lambda: self._ask_mal(view, found))

    def _ask_mal(self, view: KindView, found: Found) -> None:
        line: _Line = _Line(self._parent, lambda: self._ended)
        rows: tuple[ListRow, ...] = ()
        try:
            answer: Mapping[str, object] = line.open().command(
                "list_find", {"kind": view.kind.value, "text": found.text}, timeout_s=_SEARCH_TIMEOUT_S
            )
            rows = decode_view(_FoundRows, dict(answer)).entries
        except (AniShiftError, OSError, ValueError) as problem:
            logger.info("The search in MyAnimeList failed", error_class=type(problem).__name__)
            found.problem = _refusal(problem)
        finally:
            line.close()
        with self._lock:
            found.rows = rows
            for row in rows:
                if row.listed is not None:
                    view.base.setdefault(row.title.mal_id, row)
            self._overlay(view.kind)
            if view.found is found:
                view.to_top()
                view.arrange()
        self._invalidate()

    # ── Fields and place ──────────────────────────────────────────────────────

    def _input_key(self, key: str) -> None:
        field: TextInput | None = self.input
        if field is None:
            return
        if self._asking:
            self._asking_key(field, key)
        elif field.handle(key):
            if field.text.strip() != self._view.query:
                self._view.to_top()
                self._view.search(field.text)
        elif key == "enter":
            self.input = None
        elif key in _LEAVE_KEYS:
            self.input = None
            self._view.search("")

    def _asking_key(self, field: TextInput, key: str) -> None:
        if field.handle(key):
            return
        text: str = field.text.strip()
        if key == "enter" and len(text) < _SEARCH_LETTERS:
            self._speech.say(Message(f"Wpisz co najmniej {_SEARCH_LETTERS} litery"))
        elif key == "enter" or key in _LEAVE_KEYS:
            self.input, self._asking = None, False
            if key == "enter":
                self._find(text)

    def select(self, index: int) -> bool:
        """Put the cursor on the clicked row *index* of the shown window."""
        with self._lock:
            position: int = self._view.offset + index
            covered: bool = self._form is not None or self._orders is not None
            if covered or not 0 <= position < len(self._view.shown):
                return False
            self._view.point(position)
            self._view.forget_cursor()
            self._view.follow = False
        return True

    def scroll(self, direction: int) -> None:
        """Move the window by three rows without moving the cursor."""
        with self._lock:
            if not self._view.shown or self._form is not None or self._orders is not None:
                return
            last: int = max(len(self._view.shown) - self._view.visible, 0)
            self._view.offset = min(max(self._view.offset + direction * 3, 0), last)
            self._view.follow = False

    def place(self, index: int, anchor: int | None = None) -> None:
        """Put the search cursor before a clicked character."""
        with self._lock:
            if self.input is not None:
                self.input.place(index, anchor)

    def actions(self) -> ScreenActions:
        """Return the actions of this tab."""
        with self._lock:
            view: KindView = self._view
            if view.found is None:
                return list_actions(view.kind, listed=bool(view.shown))
            return found_actions(view.kind, view.shown[view.cursor] if view.shown else None)

    def view_key(self) -> tuple[object, ...]:
        """Identify the shown rows, so a text selection never outlives them."""
        with self._lock:
            view: KindView = self._view
            found: str | None = None if view.found is None else view.found.text
            window: tuple[bool, bool] = (self._form is not None, self._orders is not None)
            return view.kind, view.filter, view.order, view.query, found, *window

    # ── Frame ─────────────────────────────────────────────────────────────────

    def body(self, columns: int, rows: int, hovered: int | None, notice: str = "") -> Text:
        """Paint the tab above the global status line, with the panel's *notice*, and fetch the covers it needs."""
        with self._lock:
            sentence: Message | None = self._speech.current()
            shown: str = notice if sentence is None else sentence.fitted(max(columns - 4, 1))
            if self._form is not None:
                painted_text: Text = self._form_body(self._form, columns, rows + 1, shown)
            elif self._orders is not None:
                self._cover_id = None
                painted_text = render_orders(self._orders, columns, rows + 1)
            else:
                now: datetime = self._clock()
                model: ListModel = self._model(columns, hovered, now, shown)
                painted: ListPainted = render_list(model, columns, rows, now.timestamp())
                self._view.offset = painted.offset
                self._view.visible = max(painted.visible, 1)
                self._cover_id, self._cover_kind = painted.cover_id, self._view.kind
                store: CoverStore | None = self._covers.get(self._view.kind)
                if store is not None and painted.cover_rows:
                    store.images.resize(painted.cover_rows)
                self._want_covers()
                painted_text = painted.text
            self._note_painted()
        return painted_text

    def _form_body(self, form: EntryForm, columns: int, rows: int, message: str) -> Text:
        title: MalTitle = form.rows[0].title
        store: CoverStore | None = self._covers.get(title.kind) if len(form.rows) == 1 else None
        stored: bool = store is not None and title.mal_id in self._fetchers[title.kind].stored()
        boxes: tuple[tuple[int, int], ...] = ()
        if store is not None and (stored or title.picture_url):
            boxes = store.images.boxes()
        asking: bool = self._speech.question is not None
        painted: FormPainted = render_form(form, columns, rows, message, boxes, asking=asking)
        self._cover_id, self._cover_kind = title.mal_id if stored and painted.cover_rows else None, title.kind
        if store is not None and painted.cover_rows:
            store.images.resize(painted.cover_rows)
            self._fetchers[title.kind].want(_addresses([title]))
            store.images.prepare([title.mal_id] if stored else [])
        return painted.text

    def _note_painted(self) -> None:
        seen: int | None = self._speech.painted()
        if seen is not None:
            self._seen = seen
            self._work_soon()

    def found_notice(self, width: int, *, on_title: bool) -> str:
        """Return the line about the last key handled for the list in Anime, off a title only after the resident's end.

        A change that missed the ended resident keeps the window open, so every screen has to say why.
        """
        with self._lock:
            shown: bool = self._visiting and (on_title or self._ended)
            sentence: Message | None = self._speech.current() if shown else None
            if sentence is None:
                return ""
            self._note_painted()
            return sentence.fitted(width)

    def _model(self, columns: int, hovered: int | None, now: datetime, notice: str) -> ListModel:
        field: TextInput | None = self.input
        view: KindView = self._view
        fetcher: CoverFetcher | None = self._fetchers.get(view.kind)
        stored: frozenset[int] = frozenset() if fetcher is None else fetcher.stored()
        columns_shown: tuple[str, ...] = self._columns.names(COLUMN_CHOICES[view.kind])
        return ListModel(
            view.kind,
            view.filter,
            view.counts,
            view.order,
            view.shown,
            view.widths(list_table(view.kind, columns_shown, found=view.found is not None)),
            columns_shown,
            self.actions(),
            cursor=view.cursor,
            offset=view.offset,
            follow=view.follow,
            hovered=hovered,
            query=view.query,
            field=None if field is None else field.render(max(min(columns, 80) - 12, 1)),
            empty=self._empty_text(),
            message=notice,
            state=self._state(now),
            covers=self._cover_boxes(stored),
            stored=stored,
            marked=frozenset(view.marks) if view.found is None else frozenset(),
            found=None if view.found is None else view.found.text,
            asking=self._asking,
        )

    def _cover_boxes(self, stored: frozenset[int]) -> tuple[tuple[int, int], ...]:
        store: CoverStore | None = self._covers.get(self._view.kind)
        if store is None:
            return ()
        if not any(row.title.picture_url or row.title.mal_id in stored for row in self._view.shown[:64]):
            return ()
        return store.images.boxes()

    def _want_covers(self) -> None:
        view: KindView = self._view
        store: CoverStore | None = self._covers.get(view.kind)
        if store is None or not store.images.boxes() or not view.shown:
            return
        centre: int = view.cursor
        if self._cover_id is not None and self._cover_id != view.shown[centre].title.mal_id:
            window: range = range(view.offset, min(view.offset + view.visible, len(view.shown)))
            centre = next((i for i in window if view.shown[i].title.mal_id == self._cover_id), centre)
        near: list[int] = sorted(
            range(max(centre - _COVER_NEIGHBOURS, 0), min(centre + _COVER_NEIGHBOURS + 1, len(view.shown))),
            key=lambda index: abs(index - centre),
        )
        titles: list[MalTitle] = [view.shown[index].title for index in near]
        fetcher: CoverFetcher = self._fetchers[view.kind]
        fetcher.want(_addresses(titles))
        if self._filled_filter is not view.filter or self._filled_rows is not view.rows:
            self._filled_filter, self._filled_rows = view.filter, view.rows
            fetcher.fill(_addresses([*(row.title for row in view.shown), *(row.title for row in view.rows.values())]))
        stored: frozenset[int] = fetcher.stored()
        store.images.prepare(title.mal_id for title in titles if title.mal_id in stored)

    def cover(self) -> NativeImage | None:
        """Return the cover of the followed row or of the edited title, or ``None`` while it is missing."""
        with self._lock:
            mal_id: int | None = self._cover_id
            store: CoverStore | None = self._covers.get(self._cover_kind)
        return None if store is None or mal_id is None else store.images.image(mal_id)

    def _empty_text(self) -> str:
        if self._view.found is not None:
            return self._view.found.problem or (_SEARCHING if self._view.found.rows is None else _NOTHING_FOUND)
        if self._status is None or self._view.page is None:
            return self._unread or _CONNECTING
        if self._view.page.read_at is None:
            if self._status.reading or self._refreshing:
                return _FIRST_READING
            return "Brak listy"
        if not self._view.rows:
            return _EMPTY_LIST
        return self._nothing_text()

    def _nothing_text(self) -> str:
        if not self._view.query:
            return _EMPTY_FILTER
        return _FOUND_ELSEWHERE.format(count=len(self._view.matched)) if self._view.matched else _NOTHING_FOUND

    def _state(self, now: datetime) -> tuple[str, ...]:
        return state_parts(
            self._status,
            self._read_at(),
            has_client_id=self._has_client_id(),
            now=now,
            problem=self._unread or self._view.unrefreshed,
            unpaired=0 if self._view.page is None else self._view.page.unpaired,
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
        """Return the steps from the page of MyAnimeList to a signed-in resident, then the sign-out."""
        return (
            AccountRow(
                "mal-page",
                "1. Otwórz stronę MyAnimeList",
                _CLIENT_PAGE.removeprefix("https://"),
                "Kliknij Create ID · App Type: other · resztę pól wypełnij dowolnie",
            ),
            AccountRow(
                "mal-callback",
                "2. Skopiuj adres powrotu",
                MAL_CALLBACK_URL,
                "Wklej go na stronie w pole App Redirect URL i zapisz formularz",
            ),
            AccountRow(
                "mal-client",
                "3. Wklej Client ID",
                "ustawiony" if self._has_client_id() else "brak",
                "Skopiuj Client ID ze strony · Enter otwiera pole, prawy przycisk wkleja",
            ),
            AccountRow(
                "mal-login",
                "4. Zaloguj się",
                self.label(),
                "Otwiera przeglądarkę · zezwól na dostęp, a strona sama wróci do AniShift",
            ),
            AccountRow("mal-logout", "Wyloguj", "", "Zapomina logowanie na tym komputerze"),
        )

    @property
    def signed_in(self) -> bool:
        """Whether the resident holds a sign-in made with the present Client ID or an older one."""
        return self._status is not None and self._status.connection is not ListConnection.SIGNED_OUT

    def open_page(self) -> None:
        """Open the page of MyAnimeList on which the owner creates an application."""
        try:
            opened: bool = webbrowser.open(_CLIENT_PAGE)
        except (webbrowser.Error, OSError) as problem:
            logger.warning("The MyAnimeList page was not opened", error_class=type(problem).__name__)
            opened = False
        self._changed(*(("✓ Otwarto w przeglądarce", "success") if opened else (f"✗ Otwórz {_CLIENT_PAGE}", "error")))

    def copy_callback(self) -> None:
        """Copy the address MyAnimeList sends the owner back to."""
        copied: bool = copy_text(MAL_CALLBACK_URL)
        self._changed(*(("✓ Skopiowano", "success") if copied else ("✗ Nie udało się skopiować", "error")))

    def sign_in(self) -> None:
        """Open the MAL page in the browser and wait for the owner outside the interface thread."""
        if self.signing_in:
            return
        if not self._has_client_id():
            self._changed("✗ Najpierw wklej Client ID, krok 3", "error")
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
