"""Anime release search and download screen built on the shared terminal renderer."""

from __future__ import annotations

import threading
import webbrowser
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from enum import StrEnum
from functools import partial
from math import ceil
from time import sleep, time
from types import MappingProxyType
from typing import Final, Protocol
from uuid import uuid4

from natsort import natsorted
from prompt_toolkit.mouse_events import MouseEvent
from rich.text import Text

from anishift.application import (
    AcquisitionService,
    AdmissionConflict,
    AppService,
    BroadcastSeason,
    EpisodeBatch,
    EpisodeFile,
    EpisodeFiles,
    EpisodeKey,
    EpisodeListing,
    EpisodeOffer,
    EpisodeOfferView,
    EpisodeReason,
    EpisodeResult,
    EpisodeStatus,
    Franchise,
    FranchiseEntry,
    IdentityVerdict,
    ListedEpisode,
    ListRow,
    RankedCandidate,
    SearchQuery,
    SeasonTitle,
    TitleCandidate,
    TitleStatus,
    decode_view,
    entry_title,
    parse_query,
    premiere_order,
    rank_offer,
    visible,
)
from anishift.application.cancellation import EventCancellationToken
from anishift.application.episode_commands import MAX_EPISODE_KEYS
from anishift.cli.interactive.actions import BLURAY, Action, ScreenActions, footer_segments, help_lines
from anishift.cli.interactive.anime_columns import SEASON_CHOICE, ColumnChoice, table_of
from anishift.cli.interactive.anime_panel import AnimePanel
from anishift.cli.interactive.anime_releases import (
    UNKNOWN_PREVIOUS_WARNING,
    candidate_reason,
    release_rows,
    repeat_warning,
    suggested_position,
)
from anishift.cli.interactive.anime_rows import (
    draft_rows,
    entry_rows,
    episode_row,
    file_rows,
    special_rows,
    text_rows,
    title_rows,
)
from anishift.cli.interactive.anime_season import SeasonCovers, SeasonView
from anishift.cli.interactive.anime_season_view import (
    FORMAT_KEY,
    ORDERS,
    SeasonFormat,
    SeasonOrder,
    longest_actions,
    season_actions,
)
from anishift.cli.interactive.anime_state import AnimeRow, AnimeScreen, AnimeViewState, NoticeKind
from anishift.cli.interactive.anime_texts import (
    COMMAND_FAILED,
    IN_PROGRESS_HINT,
    REPEATABLE_REASONS,
    SAVED_TITLES,
    UNAVAILABLE,
    error_code,
    refused_result,
    safe,
    saved_data,
    stated,
)
from anishift.cli.interactive.anime_view import (
    EMPTY_KEY,
    WIDE_COLUMNS,
    beside_cover,
    cover_room,
    highlighted_row,
    overflows,
    shown_rows,
)
from anishift.cli.interactive.column_form import ChosenColumns
from anishift.cli.interactive.covers import COVER_ROWS
from anishift.cli.interactive.order_form import OrderForm
from anishift.cli.interactive.pointer import Click, ClickKind
from anishift.cli.interactive.state_texts import MARKING_WATCHED, state_word
from anishift.cli.interactive.subscription_texts import (
    SubscriptionDraft,
    SubscriptionState,
    check_text,
    episode_label,
    notice_line,
    polish_line,
    row_state,
    row_summary,
    subscription_draft,
)
from anishift.cli.interactive.text_input import TextInput
from anishift.cli.resident import ResidentSession
from anishift.errors import AniShiftError, ErrorCode
from anishift.platform.local_control import ControlError, ControlErrorCode
from anishift.utils.logger import get_logger

__all__ = ["AnimeController", "AnimeResult"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_WORKER_NAME: Final[str] = "anishift-anime"
"""Name of the thread carrying every search and download of this screen."""

_SEARCHING_TITLE: Final[str] = "Szukam tytułu…"
"""Sentence shown while the anime catalog names the title behind the typed phrase."""

_LOADING_ENTRIES: Final[str] = "Wczytuję wpisy…"
"""Sentence shown while the franchise of a title is fetched."""

_SENDING: Final[str] = "Wysyłam…"
"""Sentence shown while the torrent client takes the chosen releases."""

_OFFER_CLOSED: Final[str] = "Lista wydań wygasła · I otwórz ją ponownie"
"""Notice for a release list whose owner offer ended when the panel left it."""

_RELEASE_ENTER: Final[str] = "Wydanie pobierasz klawiszem D"
"""Notice for Enter on the release list, which orders nothing."""

_MAYBE_ORDERED: Final[str] = "E{number} może być już zlecony · naciśnij P, żeby pobrać jeszcze raz"
"""Question shown when the owner refuses a release of an episode that may already be ordered."""


_NEXT_EPISODES: Final[int] = 3
"""Missing episodes after the watched ones that an entry opened from the Lista tab marks."""

_MISSING_STATES: Final[frozenset[str]] = frozenset({"not_ordered", "processing_failed"})
"""States of an episode the owner does not have and does not wait for; a failed one with its video has a retry group."""

_UNKNOWN_BATCH: Final[str] = "Wynik nieznany · Enter sprawdź wynik"
"""Notice of an order whose answer was lost."""

_UNKNOWN_LIST_BATCH: Final[str] = "Wynik zamówienia nieznany · Enter w Subskrypcjach sprawdza wynik"
"""The same notice on the Lista tab, where Enter opens a form."""

_ADDING: Final[str] = "Dodaję subskrypcję…"
"""Sentence shown while the owner reads the season and saves a new subscription."""

_NOT_AIRING: Final[str] = "Nie można zasubskrybować · seria już wyszła w całości"
"""Notice for S on a finished entry, whose episode list it marks whole instead."""

_ANNOUNCED: Final[str] = "Zapowiedź · odcinków jeszcze nie ma · S subskrybuj"
"""Notice for Enter on an announced entry, which opens nothing."""

_DRAFT_BUTTONS: Final[frozenset[str]] = frozenset({"add", "cancel", "show"})
"""Keys of the subscription draft rows Enter acts on."""


_COPY: Final[tuple[Action, ...]] = (("C", "kopiuj"),)
"""Copy action of every Anime screen showing rows."""

_LISTED: Final[tuple[Action, ...]] = (("/", "szukaj"), *_COPY)
"""Actions every catalogue list lists only under ?."""

_UNDO_ADDED: Final[Action] = ("Ctrl+Z", "cofnij")
"""Action of the search results and the episodes that takes back a change made with N."""

_RESULT_DESCRIPTIONS: Final[Mapping[Action, str]] = MappingProxyType(
    {_UNDO_ADDED: "Cofa ostatnią zmianę listy MyAnimeList zrobioną tutaj klawiszem N"}
)
"""What the keys of the search results and the episodes do, where they mean something else than on other screens."""

_MAX_BATCH: Final[int] = MAX_EPISODE_KEYS
"""Most episodes one D press sends to the owner, matching its batch limit."""

_BATCH_POLL_S: Final[float] = 1.0
"""Pause between reads of one accepted episode batch receipt."""

_BATCH_WAIT_S: Final[float] = 180.0
"""Longest time the panel follows one episode batch before leaving it to the owner."""


class FoundNotice(Protocol):
    """Give the line of the Lista tab for the width of the screen."""

    def __call__(self, width: int, /, *, on_title: bool) -> str:
        """Return the line, which needs no title under the cursor only when the window waits for the owner."""


class AnimeResult(StrEnum):
    """Signal whether the anime controller stays open, returns Home or returns to the tab that opened it."""

    CONTINUE = "continue"
    HOME = "home"
    SUBSCRIPTIONS = "subscriptions"
    LIST = "list"


class _Screen(StrEnum):
    QUERY = "query"
    TITLES = "titles"
    SEASON = "season"
    BUSY = "busy"
    PROBLEM = "problem"
    ENTRIES = "entries"
    EPISODES = "episodes"
    FILES = "files"
    CANDIDATES = "candidates"
    DRAFT = "draft"


_NO_HELP: Final[frozenset[_Screen]] = frozenset({_Screen.QUERY, _Screen.BUSY, _Screen.PROBLEM})
"""Screens whose footer offers no ? help."""


class AnimeController:
    """Own one ephemeral release search while AppService owns the network boundary."""

    def __init__(  # noqa: PLR0913, PLR0915 - one line for each piece of the shown state
        self,
        service: AppService,
        invalidate: Callable[[], None],
        *,
        resident: ResidentSession | None = None,
        season_covers: SeasonCovers | None = None,
        open_browser: Callable[[str], bool] = webbrowser.open,
        columns: ChosenColumns | None = None,
    ) -> None:
        self._service: AppService = service
        self._columns_chosen: ChosenColumns = columns or ChosenColumns()
        self._resident: ResidentSession | None = resident
        self._acquisition: AcquisitionService | ResidentSession | None = resident or service.acquisition
        self._invalidate: Callable[[], None] = invalidate
        self._lock: threading.RLock = threading.RLock()
        self._generation: int = 0
        self._worker: threading.Thread | None = None
        self._current_screen: _Screen = _Screen.QUERY
        self._query_input: TextInput = TextInput()
        self._input_focused: bool = False
        self._candidates: tuple[TitleCandidate, ...] = ()
        self._titles_shown: bool = False
        self._entries_skipped: bool = False
        self._highlighted: int = 0
        self._range_input: TextInput | None = None
        self._busy: str = _SEARCHING_TITLE
        self._work_sending: bool = False
        self._notice: str = ""
        self._problem: str = ""
        self._suggestion: str = ""
        self._problem_return: _Screen = _Screen.QUERY
        self._clock: Callable[[], float] = time
        self._show_list: Callable[[str | None, str], None] | None = None
        self._notify_list: Callable[[str], None] | None = None
        self._show_mal: Callable[[str], None] | None = None
        self._notify_mal: Callable[[str], None] | None = None
        self._known_list: Callable[[], Mapping[int, ListRow] | None] = lambda: None
        self._read_list: Callable[[], None] = lambda: None
        self._found_notice: FoundNotice = lambda _, **__: ""
        self._from_list: int | None = None
        self._draft_to_list: bool = False
        self._draft_closed: bool = False
        self._batch_to_list: bool = False
        self._watched: tuple[int, int] | None = None
        self._list_batch: str | None = None
        self._list_notice: str | None = None
        self._list_hold: bool = False
        self._subscription_command: tuple[str, Mapping[str, object], int | None] | None = None
        self._playback: str | None = None
        self._retry_group: str | None = None
        self._subscribed: dict[int, Mapping[str, object]] = {}
        self._paused: bool = False
        self._from_subscriptions: bool = False
        self._subscription: Mapping[str, object] | None = None
        self._subscription_details: Mapping[str, object] = {}
        self._draft: SubscriptionDraft | None = None
        self._draft_id: int = 0
        self._draft_title: str = ""
        self._draft_return: _Screen = _Screen.QUERY
        self._draft_cursor: str = ""
        self._draft_command: str = ""
        self._draft_listing: EpisodeListing | None = None
        self._draft_marks: set[int] = set()
        self._initialize_episode_state()
        self._view: AnimeViewState = AnimeViewState(query=self._query_input, query_focused=False)
        self._panel: AnimePanel = AnimePanel(self._view, self._panel_action, self._now)
        self._notice_kind: NoticeKind = NoticeKind.INFO
        self._from_season: bool = False
        self._season: SeasonView = SeasonView(
            self._read_season,
            self._lock,
            clock=self._now,
            run=self._run_aside,
            changed=self._season_changed,
            tell=self.tell_season,
            covers=season_covers,
            open_browser=open_browser,
        )
        if self._acquisition is None:
            self._screen = _Screen.PROBLEM
            self._problem = UNAVAILABLE

    def _initialize_episode_state(self) -> None:
        self._franchise: Franchise | None = None
        self._entry: FranchiseEntry | None = None
        self._shown_entry: FranchiseEntry | None = None
        self._listing: EpisodeListing | None = None
        self._episode_marks: set[int] = set()
        self._bluray: bool = False
        self._offer: EpisodeOffer | None = None
        self._offer_source: EpisodeOffer | None = None
        self._offers_running: bool = False
        self._release_candidates: tuple[RankedCandidate, ...] = ()
        self._positions: dict[_Screen, int] = {}
        self._offsets: dict[_Screen, int] = {}
        self._visible_count: int = 1
        self._follow_cursor: bool = True
        self._release_moved: bool = False
        self._busy_return: _Screen = _Screen.QUERY
        self._work_cancel: EventCancellationToken = EventCancellationToken()
        self._provider_locks: dict[str, float] = {}
        self._problem_provider: str = ""
        self._sending: set[EpisodeKey] = set()
        self._episode_states: dict[EpisodeKey, EpisodeStatus] = {}
        self._offer_view: EpisodeOfferView | None = None
        self._offer_id: str | None = None
        self._offer_refreshing: bool = False
        self._offer_refresh_pending: bool = False
        self._choice_generation: int | None = None
        self._confirm_view: EpisodeOfferView | None = None
        self._files: EpisodeFiles | None = None
        self._confirm_choice: RankedCandidate | None = None
        self._pending_batch: EpisodeBatch | None = None
        self._batch_listing: EpisodeListing | None = None
        self._batch_running: bool = False
        self._batch_results: dict[EpisodeKey, EpisodeResult] = {}
        self._stale: bool = False
        self._details_open: bool = False
        self._columns: int = WIDE_COLUMNS

    @property
    def _screen(self) -> _Screen:
        return self._current_screen

    @_screen.setter
    def _screen(self, screen: _Screen) -> None:
        self._current_screen = screen
        if screen in {_Screen.QUERY, _Screen.TITLES, _Screen.SEASON, _Screen.ENTRIES}:
            self._shown_entry = None
            self._from_season = False

    def handle_key(self, key: str) -> AnimeResult:
        """Apply one normalized terminal key without render-time I/O."""
        with self._lock:
            self._sync_view()
            if key in {"interrupt", "copy", "text:c", "text:C"} and self._panel.copy(key):
                self._notice = self._view.notice
                self._notice_kind = self._view.notice_kind
                return AnimeResult.CONTINUE
            if self._handle_input(key):
                return AnimeResult.CONTINUE
            key = "escape" if key == "backspace" else key
            if self._details_open:
                if key in {"escape", "interrupt", "text:?"}:
                    self._details_open = False
                    self._view.selection = None
                else:
                    self._panel.handle(key)
                return AnimeResult.CONTINUE
            self._notice_kind = NoticeKind.INFO
            if self._pending_batch is not None and key == "enter" and not self._batch_running:
                self._resume_batch()
                return AnimeResult.CONTINUE
            stale: bool = self._stale and self._screen is not _Screen.SEASON
            if stale and key.casefold() in {"text:d", "text:p", "enter"}:
                self._notice = "Widok nieaktualny · otwórz odcinki ponownie"
                self._notice_kind = NoticeKind.WARNING
                return AnimeResult.CONTINUE
            if self._screen is _Screen.QUERY:
                result: AnimeResult = self._handle_query(key)
            elif self._screen in {_Screen.TITLES, _Screen.SEASON}:
                result = self._season_key(key) or self._panel_key(key)
            elif self._screen is _Screen.BUSY:
                result = self._handle_busy(key)
            elif self._screen in {_Screen.ENTRIES, _Screen.EPISODES, _Screen.FILES, _Screen.CANDIDATES, _Screen.DRAFT}:
                result = (
                    self._entry_key(key)
                    or self._draft_mark_key(key)
                    or self._bluray_key(key)
                    or self._subscription_key(key)
                    or self._retry_key(key)
                    or self._panel_key(key)
                )
            else:
                result = self._handle_problem(key)
        return result

    def _offers_season(self) -> bool:
        return self._screen is _Screen.QUERY and self._acquisition is not None and not self._query.strip()

    def _open_season(self) -> None:
        self._leave_subscriptions()
        self._read_list()
        self._season.open()
        self._screen = _Screen.SEASON
        self._follow_cursor = True

    def _season_key(self, key: str) -> AnimeResult | None:
        if self._screen is not _Screen.SEASON:
            return None
        folded: str = key.casefold()
        notice: str = ""
        if folded in {"left", "right"}:
            self._season.step(-1 if folded == "left" else 1)
        elif folded == "text:f":
            self._season.next_format()
        elif key.startswith(FORMAT_KEY):
            self._season.choose_format(SeasonFormat(key.removeprefix(FORMAT_KEY)))
        elif folded == "text:r":
            self._season.refresh()
        elif folded == "text:t":
            notice = self._season.watch_trailer()
        else:
            return None
        self._notice = notice
        self._view.selection = None
        self._follow_cursor = True
        return AnimeResult.CONTINUE

    def season_orders(self) -> OrderForm[SeasonOrder] | None:
        """Return the window with every order of the season, or None on another screen."""
        with self._lock:
            if self._screen is not _Screen.SEASON:
                return None
            return OrderForm(SEASON_CHOICE.name, ORDERS, self._season.order)

    def sort_season(self, order: SeasonOrder) -> None:
        """Order the season by *order*."""
        with self._lock:
            self._season.choose_order(order)
            self._notice = ""
            self._view.selection = None
            self._follow_cursor = True

    def _read_season(self, season: BroadcastSeason, /, *, refresh: bool) -> tuple[SeasonTitle, ...]:
        if self._resident is None:
            return () if self._acquisition is None else self._acquisition.season_titles(season, refresh=refresh)
        session: ResidentSession = self._resident.new_session()
        try:
            return session.season_titles(season, refresh=refresh)
        finally:
            session.close()

    def _season_changed(self) -> None:
        with self._lock:
            if self._screen is _Screen.SEASON:
                self._view.selection = None
        self._invalidate()

    def tell_season(self, notice: str) -> None:
        """Say *notice* under the season, unless another screen is shown by now."""
        with self._lock:
            if self._screen is not _Screen.SEASON:
                return
            self._notice = notice
            self._notice_kind = NoticeKind.WARNING
        self._invalidate()

    def end(self) -> None:
        """Take note that the resident ended, so a season still being asked for does not start it again."""
        self._season.end()

    def season_covers(self) -> SeasonCovers | None:
        """Return the covers of the shown season or of the title opened from it, None on every other screen."""
        with self._lock:
            opened: bool = self._screen is _Screen.EPISODES and self._from_season
            return self._season.covers if opened or self._screen is _Screen.SEASON else None

    def _panel_key(self, key: str) -> AnimeResult:
        self._panel.handle(key)
        self._adopt_view_input()
        if not self._draft_closed:
            return AnimeResult.CONTINUE
        self._leave_subscriptions()
        return AnimeResult.LIST

    def _entry_key(self, key: str) -> AnimeResult | None:
        entry: FranchiseEntry | None = self._entry
        opened: bool = entry is not None and entry.anilist_id == self._from_list
        if self._screen is not _Screen.EPISODES or not opened or key not in {"escape", "interrupt"}:
            return None
        self._leave_subscriptions()
        return AnimeResult.LIST

    def link_list(
        self,
        show_list: Callable[[str], None],
        notify_list: Callable[[str], None],
        known_list: Callable[[], Mapping[int, ListRow] | None],
        read_list: Callable[[], None],
        found_notice: FoundNotice,
    ) -> None:
        """Receive the panel callbacks to the Lista tab, its anime entries and its line under the search results."""
        with self._lock:
            self._show_mal = show_list
            self._notify_mal = notify_list
            self._known_list = known_list
            self._read_list = read_list
            self._found_notice = found_notice

    def open_entry(self, anilist_id: int, watched: int) -> None:
        """Show the episodes of one entry of the Lista tab with the next missing ones after *watched* marked."""
        with self._lock:
            self._leave_subscriptions()
            self._from_list = anilist_id
            generation: int = self._start_work("Wczytuję odcinki…", _Screen.QUERY)
            self._spawn(self._load_entry, (anilist_id, {}, generation, self._work_cancel, watched + 1))

    def open_draft(self, anilist_id: int, title: str) -> None:
        """Open the choice of episodes that S opens here for one entry of the Lista tab."""
        with self._lock:
            self._leave_subscriptions()
            self._from_list = anilist_id
            self._prepare_draft(anilist_id, title, _Screen.QUERY)
            self._draft_to_list = True
            generation: int = self._start_work("Wczytuję odcinki…", _Screen.QUERY)
            self._spawn(self._load_draft, (anilist_id, generation))

    def chosen_title(self) -> tuple[int | None, str] | None:
        """Return the MyAnimeList number and name of the result under the cursor or of the shown episodes, else None."""
        with self._lock:
            chosen: TitleCandidate | FranchiseEntry | None = self._chosen()
            if self._screen is _Screen.EPISODES and self._range_input is None:
                chosen = self._entry
            if chosen is None or self._details_open:
                return None
            return chosen.mal_id, entry_title(chosen.english, chosen.romaji)

    def _chosen(self) -> TitleCandidate | FranchiseEntry | None:
        if self._screen is _Screen.TITLES and self._candidates:
            return self._candidates[self._highlighted]
        if self._screen is _Screen.SEASON:
            title: SeasonTitle | None = self._season.chosen()
            return None if title is None else title.candidate
        if self._screen is _Screen.ENTRIES and self._franchise is not None and self._franchise.entries:
            return self._franchise.entries[self._positions.get(_Screen.ENTRIES, 0)]
        return None

    def take_watched(self) -> tuple[int, int] | None:
        """Hand the AniList entry and the episode number that E marked as watched to the panel."""
        with self._lock:
            watched: tuple[int, int] | None = self._watched
            self._watched = None
            return watched

    def note(self, notice: str) -> None:
        """Show the answer to a command the panel sent for this screen."""
        with self._lock:
            self._notice = notice
            self._notice_kind = NoticeKind.INFO
        self._invalidate()

    def link_subscriptions(
        self, show_list: Callable[[str | None, str], None], notify_list: Callable[[str], None]
    ) -> None:
        """Receive the panel callbacks that open the subscription list and later update its notice."""
        with self._lock:
            self._show_list = show_list
            self._notify_list = notify_list

    def replay_list_batch(self) -> bool:
        """Replay the draft's order whose answer was lost, under its command ID, when one waits."""
        with self._lock:
            batch: EpisodeBatch | None = self._pending_batch
            if batch is None or batch.command_id != self._list_batch or self._batch_running:
                return False
            self._resume_batch()
            return True

    def _flush_list_notice(self) -> None:
        with self._lock:
            if self._list_hold:
                return
            notice: str | None = self._list_notice
            self._list_notice = None
            notify: Callable[[str], None] | None = self._notify_mal if self._batch_to_list else self._notify_list
        if notice is not None and notify is not None:
            notify(notice)

    def refresh_subscriptions(self, rows: Sequence[Mapping[str, object]], *, paused: bool) -> None:
        """Project the owner's subscription rows used by drafts and the open subscription header."""
        with self._lock:
            self._subscribed = {key: row for row in rows if isinstance(key := row.get("anilist_id"), int)}
            self._paused = paused
            if self._subscription is not None:
                identifier: object = self._subscription.get("subscription_id")
                self._subscription = next(
                    (row for row in rows if row.get("subscription_id") == identifier), self._subscription
                )

    def take_subscription_command(self) -> tuple[str, Mapping[str, object], int | None] | None:
        """Hand one subscription command chosen in the details, with its target number, to the panel."""
        with self._lock:
            command: tuple[str, Mapping[str, object], int | None] | None = self._subscription_command
            self._subscription_command = None
            return command

    def take_playback(self) -> str | None:
        """Hand the set ID of the ready episode whose result Enter asked to play to the panel."""
        with self._lock:
            set_id: str | None = self._playback
            self._playback = None
            return set_id

    def take_retry(self) -> str | None:
        """Hand the group whose failed processing D or P asked to retry to the panel."""
        with self._lock:
            group: str | None = self._retry_group
            self._retry_group = None
            return group

    def start_search(self) -> None:
        """Open the title search of the Anime tab with its field focused, outside any subscription."""
        with self._lock:
            self._leave_subscriptions()
            self._input_focused = True

    @property
    def in_subscriptions(self) -> bool:
        """Whether the shown screen serves the subscription list: U08 or a search started there."""
        with self._lock:
            return self._from_subscriptions

    @property
    def nested(self) -> bool:
        """Whether another tab opened the shown screen and gets the owner back."""
        with self._lock:
            return self._from_subscriptions or self._from_list is not None

    def leave_subscriptions(self) -> None:
        """Drop the context of the tab that opened this screen so the Anime tab shows its own search."""
        with self._lock:
            self._leave_subscriptions()

    def open_subscription(self, row: Mapping[str, object]) -> None:
        """Show the episodes of one followed season under its subscription header."""
        with self._lock:
            self._open_subscription(row)

    def _open_subscription(self, row: Mapping[str, object]) -> None:
        self._subscription = row
        self._subscription_details = {}
        self._from_subscriptions = True
        self._from_season = False
        self._from_list = None
        self._details_open = False
        self._episode_marks.clear()
        self._positions[_Screen.EPISODES] = 0
        self._offsets[_Screen.EPISODES] = 0
        generation: int = self._start_work("Wczytuję odcinki…", _Screen.QUERY)
        self._spawn(self._load_subscription, (row, generation, self._work_cancel))

    def subscription_checked(self, subscription_id: str, check: Mapping[str, object]) -> None:
        """Show a finished check in the header of the open subscription."""
        with self._lock:
            if self._subscription is None or self._subscription.get("subscription_id") != subscription_id:
                return
            self._subscription_details = {**self._subscription_details, "last_check": check}
            self._notice = ""

    def _subscription_key(self, key: str) -> AnimeResult | None:
        row: Mapping[str, object] | None = self._subscription
        if row is None or self._screen is not _Screen.EPISODES:
            return None
        folded: str = key.casefold()
        if folded == "text:/":
            self._leave_subscriptions()
            self._input_focused = True
            return AnimeResult.CONTINUE
        if folded == "text:e":
            self._mark_watched()
            return AnimeResult.CONTINUE
        kind: str | None = {
            "text:w": "subscription_resume" if row.get("paused") else "subscription_pause",
            "text:r": "subscription_check",
            "text:f": "subscription_check",
            "text:x": "subscription_remove",
            "delete": "subscription_remove",
        }.get(folded)
        number: int | None = self._waiting_number() if folded == "text:t" else None
        if number is not None:
            kind = "subscription_check"
        if kind is not None:
            self._subscription_command = (kind, row, number)
            self._notice = "Sprawdzam…" if kind == "subscription_check" else ""
        if kind == "subscription_remove" or key in {"escape", "interrupt"}:
            self._leave_subscriptions()
            return AnimeResult.SUBSCRIPTIONS
        return None if kind is None else AnimeResult.CONTINUE

    def _mark_watched(self) -> None:
        listing: EpisodeListing | None = self._listing
        shown: tuple[ListedEpisode, ...] = self._shown_episodes()
        position: int = self._positions.get(_Screen.EPISODES, 0)
        chosen: list[ListedEpisode] = [item for item in shown if item.number in self._episode_marks]
        chosen = chosen or list(shown[position : position + 1])
        if listing is None or not chosen:
            return
        episode: ListedEpisode = max(chosen, key=lambda item: item.number)
        if not episode.aired:
            self._notice = f"E{episode.number} jeszcze nie wyemitowano"
            return
        self._watched = (listing.anilist_id, episode.number)
        self._notice = MARKING_WATCHED

    def _waiting_number(self) -> int | None:
        status: EpisodeStatus | None = self._cursor_status()
        return None if status is None or status.polish_wait_until is None else status.key.number

    def _cursor_status(self) -> EpisodeStatus | None:
        listing: EpisodeListing | None = self._listing
        shown: tuple[ListedEpisode, ...] = self._shown_episodes()
        position: int = self._positions.get(_Screen.EPISODES, 0)
        if listing is None or position >= len(shown):
            return None
        return self._episode_states.get(EpisodeKey(listing.anilist_id, shown[position].number))

    def _leave_subscriptions(self) -> None:
        self._generation += 1
        self._subscription = None
        self._subscription_details = {}
        self._from_subscriptions = False
        self._from_list = None
        self._draft_to_list = False
        self._draft_closed = False
        self._range = None
        self._episode_marks.clear()
        self._details_open = False
        self._notice = ""
        self._screen = _Screen.QUERY

    def _load_subscription(self, row: Mapping[str, object], generation: int, cancel: EventCancellationToken) -> None:
        anilist_id: object = row.get("anilist_id")
        if self._resident is None or not isinstance(anilist_id, int):
            self._fail(generation, UNAVAILABLE, "", _Screen.QUERY)
            return
        try:
            details: Mapping[str, object] = self._resident.command(
                "subscription_get", {"subscription_id": row.get("subscription_id")}
            )
        except Exception as problem:  # noqa: BLE001 - the UI worker reports a failed command without a partial view
            self._catalog_failure(generation, problem, _Screen.QUERY, "anilist")
            return
        self._load_entry(anilist_id, details, generation, cancel)

    def _load_entry(  # noqa: PLR0913 - one parameter for each fact of the opened entry
        self,
        anilist_id: int,
        details: Mapping[str, object],
        generation: int,
        cancel: EventCancellationToken,
        first: int | None = None,
        *,
        back: _Screen = _Screen.QUERY,
    ) -> None:
        if self._acquisition is None:
            self._fail(generation, UNAVAILABLE, "", back)
            return
        try:
            franchise: Franchise = self._acquisition.franchise(anilist_id, cancel=cancel)
        except Exception as problem:  # noqa: BLE001 - the UI worker reports a failed command without a partial view
            self._catalog_failure(generation, problem, back, "anilist")
            return
        entry: FranchiseEntry | None = next((item for item in franchise.entries if item.anilist_id == anilist_id), None)
        if entry is None:
            self._fail(generation, "Katalog nie zawiera już tego wpisu", "", back)
            return
        with self._lock:
            if generation != self._generation:
                return
            self._subscription_details = details
            self._adopt_franchise(franchise)
            self._entries_skipped = False
            self._entry = entry
            self._shown_entry = entry
            self._listing = None
        self._load_episodes(entry, generation, first)

    def _prepare_draft(self, anilist_id: int, title: str, back: _Screen) -> None:
        self._draft_return = back
        self._draft_command = uuid4().hex
        self._draft_id = anilist_id
        self._draft_title = title
        self._draft_to_list = False

    def _start_draft(self) -> None:
        anilist_id, title, listing = self._draft_source()
        if anilist_id is None:
            return
        self._prepare_draft(anilist_id, title, self._screen)
        if anilist_id in self._subscribed or listing is not None:
            self._open_draft(listing)
            return
        generation: int = self._start_work("Wczytuję odcinki…", self._screen)
        self._spawn(self._load_draft, (anilist_id, generation))

    def _draft_source(self) -> tuple[int | None, str, EpisodeListing | None]:
        chosen: TitleCandidate | FranchiseEntry | None = self._chosen()
        if chosen is not None:
            return chosen.anilist_id, entry_title(chosen.english, chosen.romaji), None
        if self._screen is _Screen.EPISODES and self._listing is not None and self._entry is not None:
            return self._listing.anilist_id, entry_title(self._entry.english, self._entry.romaji), self._listing
        return None, "", None

    def _load_draft(self, anilist_id: int, generation: int) -> None:
        if self._acquisition is None:
            return
        try:
            listing: EpisodeListing = self._acquisition.episodes(anilist_id)
        except Exception as problem:  # noqa: BLE001 - the UI worker reports a failed command without a partial view
            self._catalog_failure(generation, problem, self._draft_return, "anizip")
            return
        states: dict[EpisodeKey, EpisodeStatus] = self._read_episode_states(listing)
        show_list: Callable[[str], None] | None = None
        with self._lock:
            if generation != self._generation:
                return
            self._worker = None
            self._episode_states.update(states)
            self._open_draft(listing)
            if self._draft_to_list and self._screen is not _Screen.DRAFT:
                self._leave_subscriptions()
                show_list = self._show_mal
        if show_list is not None:
            show_list(_NOT_AIRING)
        self._invalidate()

    def _open_draft(self, listing: EpisodeListing | None) -> None:
        self._screen = self._draft_return
        if self._draft_id not in self._subscribed:
            draft: SubscriptionDraft | None = (
                None if listing is None else subscription_draft(listing, self._moment(), paused=self._paused)
            )
            if draft is None:
                self._notice = _NOT_AIRING
                self._notice_kind = NoticeKind.WARNING
                if self._screen is _Screen.EPISODES:
                    self._episode_marks = {
                        int(item.key)
                        for item in self._episode_rows()
                        if item.eligible and self._unordered(EpisodeKey(self._draft_id, int(item.key)))
                    }
                return
            self._draft = draft
        else:
            self._draft = None
        self._draft_listing = listing
        self._draft_marks = {item.number for item in self._draft_episodes()}
        self._draft_cursor = ""
        self._offsets[_Screen.DRAFT] = 0
        self._follow_cursor = True
        self._screen = _Screen.DRAFT

    def _draft_episodes(self) -> tuple[ListedEpisode, ...]:
        listing: EpisodeListing | None = self._draft_listing
        if self._draft is None or listing is None:
            return ()
        return tuple(item for item in self._draft.aired if self._unordered(EpisodeKey(listing.anilist_id, item.number)))

    def _unordered(self, key: EpisodeKey) -> bool:
        status: EpisodeStatus | None = self._episode_states.get(key)
        return key not in self._sending and (status is None or status.state == "not_ordered")

    def _draft_mark_key(self, key: str) -> AnimeResult | None:
        if self._screen is not _Screen.DRAFT or key.casefold() not in {"space", "text:a"}:
            return None
        self._toggle_draft(every=key.casefold() == "text:a")
        return AnimeResult.CONTINUE

    def _bluray_key(self, key: str) -> AnimeResult | None:
        if self._screen not in {_Screen.EPISODES, _Screen.CANDIDATES} or key.casefold() != "text:b":
            return None
        self._bluray = not self._bluray
        if self._screen is _Screen.CANDIDATES and self._offer is not None and self._offer_source is not None:
            self._show_offer(self._offer_source)
            self._release_moved = False
            self._follow_cursor = True
        return AnimeResult.CONTINUE

    def _show_offer(self, offer: EpisodeOffer, highlighted: str | None = None) -> None:
        self._offer_source = offer
        self._offer = rank_offer(offer, bluray=True) if self._bluray else offer
        self._release_candidates = visible(self._offer.candidates, self._offer.suggestion)
        self._positions[_Screen.CANDIDATES] = next(
            (index for index, item in enumerate(self._release_candidates) if item.stream.info_hash == highlighted),
            suggested_position(self._offer, self._release_candidates),
        )

    def _retry_key(self, key: str) -> AnimeResult | None:
        folded: str = key.casefold()
        if self._screen is not _Screen.EPISODES or folded not in {"text:d", "text:p"}:
            return None
        if folded == "text:d" and self._episode_marks:
            return None
        group: str | None = self._failed_group()
        if group is None:
            return None
        self._retry_group = group
        return AnimeResult.CONTINUE

    def _toggle_draft(self, *, every: bool) -> None:
        numbers: set[int] = {item.number for item in self._draft_episodes()}
        if every:
            self._draft_marks = set() if numbers <= self._draft_marks else numbers
            return
        chosen: str = self._view.items[self._view.cursor].key if self._view.items else ""
        if chosen.startswith("ep:"):
            self._draft_marks ^= {int(chosen.removeprefix("ep:"))}

    def _draft_key(self, key: str) -> None:
        if key in {"escape", "interrupt"}:
            self._close_draft()
            return
        if key != "enter" or not self._view.items:
            return
        chosen: str = self._view.items[self._view.cursor].key
        if chosen.startswith("ep:"):
            self._toggle_draft(every=False)
        elif chosen == "cancel":
            self._close_draft()
        elif chosen == "show" and self._draft_id in self._subscribed:
            self._open_subscription(self._subscribed[self._draft_id])
        elif chosen == "add" and self._resident is not None:
            self._add_draft()

    def _close_draft(self) -> None:
        self._screen = self._draft_return
        self._draft_closed = self._draft_to_list

    def _add_draft(self) -> None:
        keys: tuple[EpisodeKey, ...] = tuple(
            EpisodeKey(self._draft_id, item.number)
            for item in self._draft_episodes()
            if item.number in self._draft_marks
        )
        if keys and self._pending_batch is not None:
            self._notice = "Trwa partia · Enter sprawdź wynik"
            return
        if len(keys) > _MAX_BATCH:
            self._notice = "Limit: 100 odcinków · A odznacz wszystkie"
            return
        generation: int = self._start_work(_ADDING, _Screen.DRAFT, sending=True)
        self._spawn(self._add_subscription, (self._draft_id, self._draft_command, keys, generation))

    def _add_subscription(
        self, anilist_id: int, command_id: str, keys: tuple[EpisodeKey, ...], generation: int
    ) -> None:
        resident: ResidentSession | None = self._resident
        if resident is None:
            return
        try:
            answer: Mapping[str, object] = resident.subscription_add(anilist_id, command_id=command_id)
        except (AniShiftError, OSError, ValueError) as problem:
            with self._lock:
                if generation != self._generation:
                    return
                self._worker = None
                self._screen = _Screen.DRAFT
                self._notice = stated(problem)[0]
                self._notice_kind = NoticeKind.WARNING
            self._invalidate()
            return
        identifier: object = answer.get("subscription_id")
        refusal: str = self._order_aired(resident, keys)
        show_list: Callable[[str | None, str], None] | None = None
        show_mal: Callable[[str], None] | None = None
        title: str = safe(self._draft_title)
        with self._lock:
            if generation == self._generation:
                self._worker = None
                self._from_subscriptions = False
                self._screen = self._draft_return
                if self._draft_to_list:
                    self._leave_subscriptions()
                    show_mal = self._show_mal
                else:
                    show_list = self._show_list
        if show_mal is not None:
            show_mal(" · ".join(part for part in ("Dodano subskrypcję", title, refusal) if part))
        if show_list is not None:
            show_list(
                identifier if isinstance(identifier, str) else None,
                f"Dodano subskrypcję · {refusal}" if refusal else "",
            )
        with self._lock:
            self._list_hold = False
        self._flush_list_notice()
        self._invalidate()

    def _order_aired(self, resident: ResidentSession, keys: tuple[EpisodeKey, ...]) -> str:
        with self._lock:
            listing: EpisodeListing | None = self._draft_listing
            if not keys or listing is None or self._pending_batch is not None:
                return ""
            command_id: str = self._open_batch(listing, keys, bluray=False)
            self._batch_to_list = self._draft_to_list
            self._batch_running = True
            self._list_hold = True
        try:
            batch: EpisodeBatch = resident.episode_download(keys, command_id=command_id)
        except (AniShiftError, OSError) as problem:
            logger.warning("Anime aired episodes order failed", error_class=type(problem).__name__)
            with self._lock:
                notice: str = self._batch_failed(problem, keys)
                if self._pending_batch is not None:
                    self._list_batch = command_id
                return notice
        with self._lock:
            self._batch_running = False
            self._accept_batch(batch)
            if self._pending_batch is None:
                return self._refusals(keys)
            self._list_batch = command_id
            self._resume_batch()
        return ""

    def _sync_subscription_view(self) -> None:
        if self._screen is _Screen.DRAFT:
            self._view.crumbs = ("Nowa subskrypcja", safe(self._draft_title))
            keys: list[str] = [item.key for item in self._view.items]
            wanted: str = self._draft_cursor if self._draft_cursor in keys else self._draft_cursor.split(".")[0] + ".0"
            if wanted not in keys:
                wanted = next((key for key in keys if key.startswith("ep:")), "") or next(
                    (key for key in keys if key in {"add", "cancel", "show"}), ""
                )
            if wanted in keys:
                self._view.cursor = keys.index(wanted)
                self._positions[_Screen.DRAFT] = self._view.cursor
            if self._view.items and not self._view.items[self._view.cursor].navigable:
                self._view.cursor = next(
                    (index for index, item in enumerate(self._view.items) if item.navigable), self._view.cursor
                )
        facts: tuple[str, ...] = self._subscription_facts()
        if not facts or self._subscription is None:
            return
        self._view.crumbs = ("Subskrypcje", facts[0])
        self._view.global_status = facts[1]
        self._view.status_kind = NoticeKind.INFO
        self._view.notice = self._view.notice or " · ".join(note for note in facts[2:] if note)

    def _subscription_facts(self) -> tuple[str, ...]:
        if self._screen is not _Screen.EPISODES or self._subscription is None:
            return ()
        state: SubscriptionState = row_state(self._subscription, self._moment())
        return (
            safe(str(self._subscription.get("title", ""))),
            f"{state.text} · {row_summary(self._subscription)}",
            self._last_check(),
            "" if state.detail == state.text else state.detail,
            self._polish_line(),
            self._notice_line(),
        )

    def _polish_line(self) -> str:
        due: EpisodeStatus | None = self._focused_status(lambda item: item.polish is not None)
        if due is None:
            return ""
        return f"E{due.key.number} {polish_line(due.polish, due.polish_wait_until, skipped=due.polish_skipped)}"

    def _notice_line(self) -> str:
        noted: EpisodeStatus | None = self._focused_status(lambda item: bool(item.notices))
        return "" if noted is None else notice_line(noted.key.number, noted.notices)

    def _focused_status(self, shown: Callable[[EpisodeStatus], bool]) -> EpisodeStatus | None:
        """Return the highlighted episode state when it has the fact, else the lowest episode that has it."""
        listing: EpisodeListing | None = self._listing
        due: EpisodeStatus | None = self._cursor_status()
        if due is not None and shown(due):
            return due
        return min(
            (
                item
                for item in self._episode_states.values()
                if shown(item) and listing is not None and item.key.anilist_id == listing.anilist_id
            ),
            key=lambda item: item.key.number,
            default=None,
        )

    def _moment(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), UTC)

    def _last_check(self) -> str:
        check: object = self._subscription_details.get("last_check")
        if not isinstance(check, Mapping):
            return ""
        moment: object = check.get("checked_at")
        at: str = datetime.fromisoformat(moment).astimezone().strftime("%H:%M") if isinstance(moment, str) else "—"
        return f"Ostatnie sprawdzenie {at}: {check_text(check)}"

    def _now(self) -> float:
        return self._clock()

    def _adopt_view_input(self) -> None:
        if self._details_open:
            return
        self._adopt_cursor()
        if self._screen is _Screen.EPISODES:
            self._episode_marks = {int(key) for key in self._view.selected}
        self._range_input = self._view.range_input
        self._input_focused = (
            self._view.query_focused if self._screen is _Screen.QUERY else self._range_input is not None
        )
        self._notice = self._view.notice
        self._notice_kind = self._view.notice_kind
        self._offsets[self._screen] = self._view.offset
        self._follow_cursor = True

    def refresh_provider_locks(self, locks: Sequence[Mapping[str, object]]) -> None:
        """Project owner retry deadlines without admitting or repeating a request."""
        deadlines: dict[str, float] = {}
        for item in locks:
            provider, until = item.get("provider"), item.get("until")
            if not isinstance(provider, str) or not isinstance(until, str):
                continue
            deadline: float | None = _deadline(until)
            if deadline is not None:
                deadlines[provider] = deadline
        with self._lock:
            self._provider_locks = deadlines

    def scroll(self, direction: int) -> None:
        """Scroll a catalogue view without changing its highlighted identity."""
        with self._lock:
            self._sync_view()
            self._panel.scroll(direction * 3)
            if not self._details_open:
                self._offsets[self._screen] = self._view.offset
            self._notice = ""
            self._follow_cursor = False

    def render(
        self, columns: int, rows: int, *, cover: tuple[int, int] | None = None, hovered: int | None = None
    ) -> Text:
        """Render ``rows`` lines: a table overflowing its centered layout fills them, the cover slot left of it."""
        with self._lock:
            self._columns = min(columns - 4, WIDE_COLUMNS)
            self._sync_view()
            self._view.cover = cover
            told: str = self._found_notice(max(columns - 4, 1), on_title=self.chosen_title() is not None)
            if told:
                self._view.notice, self._view.notice_kind = told, NoticeKind.INFO
            self._view.fill = self._fills(columns, rows)
            self._visible_count = max(shown_rows(self._view.snapshot(columns), columns, rows), 1)
            offset: int = min(
                self._view.offset if self._details_open else self._offsets.get(self._screen, 0),
                max(len(self._view.items) - self._visible_count, 0),
            )
            if self._follow_cursor:
                offset = max(min(offset, self._view.cursor), self._view.cursor - self._visible_count + 1)
            self._view.offset = offset
            if not self._details_open:
                self._offsets[self._screen] = offset
            shown: range = range(offset, min(offset + self._visible_count, len(self._view.items)))
            covers: tuple[int | None, ...] = () if self._details_open else self._cover_ids()
            self._view.highlight = highlighted_row(hovered, self._view.cursor, shown, covers)
            season: SeasonCovers | None = self.season_covers()
            if season is not None:
                table: bool = self._view.screen is AnimeScreen.SEASON
                room: int = cover_room(self._view.snapshot(columns), columns, rows) if table else COVER_ROWS
                self._view.cover = season.slot(covers, room)
                beside: int | None = None if self._view.cover is None else beside_cover(columns, self._view.cover)
                if table and beside is not None:
                    self._view.subheading = self._season.subheading(beside)
            if self._view.screen is AnimeScreen.SEASON:
                self._season.fetch_covers(shown, self._view.highlight or 0)
            return self._panel.frame(columns, rows)

    def _fills(self, columns: int, rows: int) -> bool:
        if self._screen is not _Screen.SEASON or self._details_open:
            return overflows(self._view.screen, len(self._view.items), rows)
        self._view.fill = False
        loaded: bool = self._view.screen is AnimeScreen.SEASON
        return not loaded or len(self._view.items) > shown_rows(self._view.snapshot(columns), columns, rows)

    def cover_ids(self) -> tuple[int | None, ...]:
        """Return the AniList entry of each shown row: its own on the title lists, the opened title on episodes."""
        with self._lock:
            self._sync_view()
            return () if self._details_open else self._cover_ids()

    def _cover_ids(self) -> tuple[int | None, ...]:
        items: tuple[AnimeRow, ...] = self._view.items
        if self._screen in {_Screen.TITLES, _Screen.SEASON, _Screen.ENTRIES}:
            return tuple(int(item.key) if item.key.isdecimal() else None for item in items)
        if self._screen is not _Screen.EPISODES:
            return ()
        opened: object = (
            self._entry.anilist_id if self._entry is not None else (self._subscription or {}).get("anilist_id")
        )
        return (opened if isinstance(opened, int) else None,) * len(items)

    def highlighted(self) -> int | None:
        """Return the row the last frame centered the cover slot on, None when it centered on the whole list."""
        with self._lock:
            return self._view.highlight

    def mouse(self, event: MouseEvent) -> Click:
        """Delegate text selection and row clicks to the shared Anime panel and name what the click asks for."""
        with self._lock:
            self._sync_view()
            painted: str = self._view.notice
            click: Click = self._panel.mouse(event)
            if self._view.notice != painted:
                self._notice, self._notice_kind = self._view.notice, self._view.notice_kind
            if self._details_open:
                return click
            if click.kind is ClickKind.TOGGLE and self._range_input is not None:
                click = Click(ClickKind.ROW, click.value)
            if click.kind in {ClickKind.ROW, ClickKind.LINE, ClickKind.TOGGLE}:
                self._adopt_cursor()
            return click

    def place(self, index: int, anchor: int | None = None) -> None:
        """Focus the shown search or range field and put its cursor before a clicked character, selecting a drag."""
        with self._lock:
            editor: TextInput | None = self._range_input
            if editor is None and self._screen is _Screen.QUERY:
                editor = self._query_input
            if editor is None:
                return
            editor.place(index, anchor)
            self._input_focused = True

    def covers(self, row: int) -> bool:
        """Report whether ``row`` of the panel body falls on the painted Anime frame."""
        with self._lock:
            return self._panel.covers(row)

    def points_at(self, index: int) -> bool:
        """Report whether the cursor of the shown list stands on row ``index``."""
        with self._lock:
            return self._view.cursor == index

    def breadcrumb(self) -> tuple[str, ...]:
        """Return the breadcrumb levels above the shown screen, none on the list levels."""
        with self._lock:
            self._sync_view()
            return self._view.crumbs

    def _adopt_cursor(self) -> None:
        if self._screen is _Screen.TITLES:
            self._highlighted = self._view.cursor
            return
        if self._screen is _Screen.SEASON:
            self._season.point(self._view.cursor)
            return
        if self._screen is _Screen.CANDIDATES and self._view.cursor != self._positions.get(self._screen, 0):
            self._release_moved = True
        if self._screen is _Screen.DRAFT and self._view.items:
            self._draft_cursor = self._view.items[self._view.cursor].key
        self._positions[self._screen] = self._view.cursor

    def _panel_action(self, action: str, keys: tuple[str, ...]) -> None:
        del keys
        self._adopt_view_input()
        key: str = {"back": "escape", "download": "text:d", "enter": "enter"}.get(action, f"text:{action}")
        if action == "?":
            self._details_open = True
            self._view.cursor = 0
            self._view.offset = 0
        elif action == "/":
            self._screen = _Screen.QUERY
            self._input_focused = True
        elif self._screen is _Screen.DRAFT:
            self._draft_key(key)
        elif key == "text:s":
            self._start_draft()
        elif self._screen is _Screen.TITLES:
            self._handle_titles(key)
        elif self._screen is _Screen.SEASON:
            self._handle_season(key)
        else:
            self._handle_episode_screen(key)
        self._sync_view()

    def _sync_view(self) -> None:  # noqa: PLR0915 - one line for each piece of the shown state
        screens: dict[_Screen, AnimeScreen] = {
            _Screen.QUERY: AnimeScreen.QUERY,
            _Screen.TITLES: AnimeScreen.TITLES,
            _Screen.SEASON: AnimeScreen.SEASON if self._season.shown else AnimeScreen.DETAILS,
            _Screen.ENTRIES: AnimeScreen.ENTRIES,
            _Screen.EPISODES: AnimeScreen.EPISODES,
            _Screen.FILES: AnimeScreen.FILES,
            _Screen.CANDIDATES: AnimeScreen.RELEASES,
            _Screen.BUSY: AnimeScreen.QUERY if self._busy_return is _Screen.QUERY else AnimeScreen.BUSY,
            _Screen.PROBLEM: AnimeScreen.PROBLEM,
            _Screen.DRAFT: AnimeScreen.DRAFT,
        }
        screen: AnimeScreen = screens.get(self._screen, AnimeScreen.DETAILS)
        previous_cursor: int = self._view.cursor
        if self._view.screen is not (AnimeScreen.DETAILS if self._details_open else screen):
            self._view.selection = None
            self._view.selected.clear()
        self._view.screen = screen
        self._view.title = ""
        self._view.crumbs = self._entry_heading()
        self._view.cursor = (
            self._highlighted if self._screen is _Screen.TITLES else self._positions.get(self._screen, 0)
        )
        self._view.query_focused = self._input_focused
        self._view.range_input = self._range_input
        self._view.notice = self._notice
        self._view.notice_kind = self._notice_kind
        self._view.global_status = ""
        self._view.status_kind = NoticeKind.WARNING
        self._view.busy = self._busy if self._screen is _Screen.BUSY else ""
        self._view.items = self._display_rows()
        self._sync_season()
        self._view.cursor = min(self._view.cursor, max(len(self._view.items) - 1, 0))
        if screen is AnimeScreen.EPISODES:
            self._view.selected = {str(number) for number in self._episode_marks}
        if screen is AnimeScreen.DRAFT:
            self._view.selected = {f"ep:{number}" for number in self._draft_marks}
        self._view.searching = (
            {
                str(key.number)
                for key in self._sending
                if self._listing is not None and key.anilist_id == self._listing.anilist_id
            }
            if screen is AnimeScreen.EPISODES
            else set()
        )
        if self._choice_generation == self._generation or (
            self._pending_batch is not None and screen in {AnimeScreen.EPISODES, AnimeScreen.RELEASES}
        ):
            self._view.searching.add("pending")
        self._view.controls = footer_segments(self._screen_actions(), more=self._screen not in _NO_HELP)
        self._view.other_controls = self._longest_controls()
        self._view.bluray = self._bluray
        if self._screen is _Screen.PROBLEM:
            self._view.notice_kind = NoticeKind.WARNING
        elif self._screen is _Screen.CANDIDATES:
            self._view.notice = self._notice or " · ".join(repeat_warning(self._offer_view))
            if self._offer_view is not None and self._offer_view.unknown_previous:
                self._view.global_status = UNKNOWN_PREVIOUS_WARNING
        elif self._screen is _Screen.ENTRIES and self._franchise is not None and not self._franchise.complete:
            self._view.notice = self._notice or "Lista niepełna"
        else:
            self._sync_subscription_view()
        if screen is AnimeScreen.RELEASES and self._offer_view is not None and self._offers_running:
            pending: str = ", ".join(self._offer_view.offer.pending) or "uzupełnienia spisów"
            self._view.global_status = f"szukam jeszcze: {pending}"
        if not self._notice:
            self._view.notice = " · ".join(note for note in (self._saved_note(), self._view.notice) if note)
        if self._details_open:
            item: AnimeRow | None = self._view.items[self._view.cursor] if self._view.items else None
            actions: ScreenActions = self._screen_actions()
            self._view.screen = AnimeScreen.DETAILS
            self._view.items = text_rows(
                (
                    *self._subscription_facts(),
                    item.copy_text if item else "Anime",
                    item.detail if item and item.detail != item.title else "",
                    *help_lines(actions.listed, self._columns - 4, descriptions=actions.descriptions),
                ),
                self._columns - 4,
            )
            self._view.cursor = min(previous_cursor, max(len(self._view.items) - 1, 0))
            self._view.controls, self._view.other_controls = footer_segments(ScreenActions(_COPY), more=False), ()

    def _longest_controls(self) -> tuple[tuple[str, ...], ...]:
        if self._view.screen is not AnimeScreen.SEASON:
            return ()
        return (footer_segments(longest_actions(listed=self._known_list() is not None)),)

    def _sync_season(self) -> None:
        shown: bool = self._screen is _Screen.SEASON and not self._details_open
        self._view.heading = self._season.heading() if shown else None
        entry: Text | None = self._season.entry() if self._offers_season() else None
        self._view.subheading = self._season.subheading(self._columns) if shown else entry
        names: tuple[str, ...] = self._columns_chosen.names(SEASON_CHOICE)
        self._view.columns = names if shown else None
        self._view.widths = self._season.widths(table_of(AnimeScreen.SEASON, names)) if shown else ()
        if self._screen is not _Screen.SEASON:
            return
        self._view.cursor = self._season.cursor
        if shown:
            self._view.offset = self._offsets.get(_Screen.SEASON, 0)
        if self._season.shown:
            self._view.notice = self._notice or self._season.status()

    def _saved_note(self) -> str:
        if self._screen is _Screen.TITLES:
            return SAVED_TITLES if any(item.as_of is not None for item in self._candidates) else ""
        if self._screen is _Screen.ENTRIES and self._franchise is not None:
            return saved_data(self._franchise.as_of)
        if self._screen is _Screen.EPISODES and self._listing is not None:
            return saved_data(self._listing.catalog_as_of)
        return ""

    def _screen_actions(self) -> ScreenActions:
        actions: ScreenActions = self._base_actions()
        if self._screen is _Screen.QUERY or self._pending_batch is None or self._batch_running:
            return actions
        others: tuple[Action, ...] = tuple(action for action in actions.footer if action[0] != "Enter")
        return ScreenActions((("Enter", "sprawdź wynik"), *others), actions.more, actions.descriptions)

    def _base_actions(self) -> ScreenActions:  # noqa: PLR0911
        screen: _Screen = self._screen
        if screen is _Screen.QUERY:
            return ScreenActions((("Enter", "szukaj"), *((("↓", "sezon"),) if self._offers_season() else ())))
        if screen is _Screen.SEASON:
            title: SeasonTitle | None = self._season.chosen()
            return season_actions(
                title,
                listed=self._known_list() is not None,
                subscribed=title is not None and title.candidate.anilist_id in self._subscribed,
                failed=self._season.failed,
            )
        if screen is _Screen.BUSY:
            return ScreenActions(more=() if self._busy_return is _Screen.QUERY else _COPY)
        if screen is _Screen.PROBLEM:
            confirm: tuple[Action, ...] = (("Enter", "pobierz mimo to"),) if self._confirm_choice else ()
            return ScreenActions(confirm, _COPY)
        if screen in {_Screen.TITLES, _Screen.ENTRIES}:
            return self._listed_actions()
        if screen is _Screen.FILES:
            return ScreenActions((("Enter", "wybierz"),), _LISTED)
        row: AnimeRow | None = self._cursor_row()
        if screen is _Screen.CANDIDATES:
            free: bool = not self._view.searching
            pick: tuple[Action, ...] = (("Space", "zaznacz"),) if free and row is not None and row.eligible else ()
            target: bool = bool(self._view.selected) or (row is not None and row.eligible)
            take: tuple[Action, ...] = (("D", "pobierz"),) if free and target else ()
            again: tuple[Action, ...] = (
                (("P", "pobierz ponownie"),) if free and self._repeatable_offer() is not None else ()
            )
            return ScreenActions((*pick, *take, BLURAY, *again), _LISTED)
        if screen is _Screen.DRAFT:
            key: str = self._draft_cursor or next(
                (item.key for item in self._view.items if item.key.startswith("ep:") or item.key in _DRAFT_BUTTONS), ""
            )
            enter: tuple[Action, ...] = (("Enter", "wybierz"),) if key in _DRAFT_BUTTONS else ()
            mark: tuple[Action, ...] = (("Space", "zaznacz"),) if key.startswith("ep:") else ()
            every: tuple[Action, ...] = (("A", "wszystkie"),) if self._draft_episodes() else ()
            return ScreenActions((*enter, *mark), (*every, *_LISTED))
        return self._episode_actions()

    def _cursor_row(self) -> AnimeRow | None:
        items: tuple[AnimeRow, ...] = self._view.items
        return items[self._view.cursor] if 0 <= self._view.cursor < len(items) else None

    def _listed_actions(self) -> ScreenActions:
        chosen: TitleCandidate | FranchiseEntry | None = self._chosen()
        status: str = "" if chosen is None else chosen.status
        anilist_id: int | None = None if chosen is None else chosen.anilist_id
        label: str = "wybierz" if self._screen is _Screen.TITLES else "odcinki"
        enter: tuple[Action, ...] = () if status == "NOT_YET_RELEASED" else (("Enter", label),)
        finished: bool = status == "FINISHED" and anilist_id not in self._subscribed
        subscribe: tuple[Action, ...] = () if finished else (("S", "subskrybuj"),)
        if chosen is None or self._known_list() is None:
            return ScreenActions((*enter, *subscribe), _LISTED)
        return ScreenActions((*enter, *subscribe, ("N", "na listę")), (_UNDO_ADDED, *_LISTED), _RESULT_DESCRIPTIONS)

    def _episode_actions(self) -> ScreenActions:
        enter: str = self._episode_enter()
        current: AnimeRow | None = self._cursor_row()
        free: bool = not self._view.searching
        eligible: bool = free and current is not None and current.eligible
        retry: bool = self._failed_group() is not None
        footer: list[Action] = [
            *((("Enter", enter),) if enter else ()),
            *((("Space", "zaznacz"),) if eligible else ()),
            *((("D", "pobierz"),) if eligible or (free and self._episode_marks and self._on_episode()) else ()),
            *((("P", "ponów"),) if retry else ()),
            BLURAY,
        ]
        film: bool = self._entry is not None and self._entry.format == "MOVIE"
        more: list[Action] = [
            *((("I", "wydania"),) if eligible else ()),
            *((("Z", "zakres"),) if free and not film else ()),
            *((("A", "wszystkie"),) if free else ()),
            *((("P", "ponownie"),) if free and not retry and self._repeatable_episode() else ()),
        ]
        known: bool = self._entry is not None and self._known_list() is not None
        listing: tuple[Action, ...] = (("N", "na listę"),) if known else ()
        shared: tuple[Action, ...] = (*((_UNDO_ADDED,) if known else ()), *_LISTED)
        row: Mapping[str, object] | None = self._subscription
        if row is None:
            footer.append(("S", "subskrybuj"))
            return ScreenActions((*footer, *listing), (*more, *shared), _RESULT_DESCRIPTIONS)
        toggle: Action = ("W", "wznów" if row.get("paused") else "wstrzymaj")
        waiting: bool = self._waiting_number() is not None
        footer.append(("T", "pobierz teraz") if waiting else toggle)
        if self._on_episode():
            footer.append(("E", "obejrzane"))
        subscription: tuple[Action, ...] = (*((toggle,) if waiting else ()), ("R", "sprawdź teraz"), ("Del", "usuń"))
        return ScreenActions(
            (*footer, *listing), (*subscription, *more, ("S", "subskrybuj"), *shared), _RESULT_DESCRIPTIONS
        )

    def _on_episode(self) -> bool:
        return self._positions.get(_Screen.EPISODES, 0) < len(self._shown_episodes())

    def _repeatable_episode(self) -> bool:
        return _repeatable(self._cursor_status())

    def _failed_group(self) -> str | None:
        status: EpisodeStatus | None = self._cursor_status()
        return None if status is None else status.retry_group

    def _episode_enter(self) -> str:
        listing: EpisodeListing | None = self._listing
        if listing is None:
            return ""
        shown: tuple[ListedEpisode, ...] = self._shown_episodes()
        position: int = self._positions.get(_Screen.EPISODES, 0)
        if position >= len(shown):
            extras: tuple[AnimeRow, ...] = self._special_rows()[position - len(shown) :]
            return "otwórz" if extras and extras[0].key.startswith("related:") else ""
        status: EpisodeStatus | None = self._episode_states.get(EpisodeKey(listing.anilist_id, shown[position].number))
        if _ready_set(status) is not None:
            return "obejrzyj"
        return "wskaż plik" if _unresolved_admission(status) is not None else ""

    def _display_rows(self) -> tuple[AnimeRow, ...]:  # noqa: PLR0911
        if self._screen is _Screen.TITLES:
            return title_rows(self._candidates, self._known_list())
        if self._screen is _Screen.SEASON:
            season: tuple[AnimeRow, ...] = self._season.rows(self._known_list(), frozenset(self._subscribed))
            return season or (AnimeRow(EMPTY_KEY, self._season.empty(), navigable=False),)
        if self._screen is _Screen.ENTRIES:
            return entry_rows(self._franchise.entries, self._known_list()) if self._franchise else ()
        if self._screen is _Screen.EPISODES:
            return self._episode_rows() + self._special_rows()
        if self._screen is _Screen.DRAFT:
            return draft_rows(self._draft, self._draft_episodes(), self._columns - 4)
        if self._screen is _Screen.FILES and self._files is not None:
            return file_rows(self._files)
        if self._screen is _Screen.CANDIDATES:
            offer: EpisodeOffer | None = self._offer
            self._view.global_status = offer.status or "" if offer is not None else ""
            return release_rows(
                self._release_candidates,
                offer,
                searching=self._offers_running and self._offer_view is None,
                film=self._entry is not None and self._entry.format == "MOVIE",
            )
        if self._screen is _Screen.BUSY:
            return (AnimeRow("busy", self._busy, navigable=False),)
        if self._screen is _Screen.PROBLEM:
            hint: str = self._retry_hint(self._problem_provider) or self._suggestion
            return text_rows((self._problem, hint), self._columns - 4)
        return ()

    def _episode_rows(self) -> tuple[AnimeRow, ...]:
        shown: tuple[ListedEpisode, ...] = self._shown_episodes()
        if self._listing is None or not shown:
            self._view.notice = self._notice or "Nie znam odcinków tego wpisu"
            return ()
        film: bool = self._entry is not None and self._entry.format == "MOVIE"
        rows: tuple[AnimeRow, ...] = tuple(
            episode_row(
                episode,
                self._episode_states.get(EpisodeKey(self._listing.anilist_id, episode.number)),
                film=film,
                eligible=self._episode_available(episode),
            )
            for episode in shown
        )
        if self._listing.schedule_warning and not self._notice:
            deadline: float = self._listing.schedule_retry_at.timestamp() if self._listing.schedule_retry_at else 0.0
            remaining: int = max(ceil(self._provider_locks.get("anilist", deadline) - self._clock()), 0)
            self._view.notice = "Brak terminów emisji (AniList) · " + (
                f"ponów za {remaining} s" if remaining else "wróć i otwórz ponownie"
            )
        return rows

    def _shown_episodes(self) -> tuple[ListedEpisode, ...]:
        if self._listing is None:
            return ()
        first: object = self._subscription_details.get("first_target")
        last: object = self._subscription_details.get("last_target")
        if self._subscription is None or not isinstance(first, int) or not isinstance(last, int):
            return self._listing.episodes
        known: set[int] = {item.number for item in self._listing.episodes}
        return (
            *self._listing.episodes,
            *(
                ListedEpisode(number, aired=self._target_aired(EpisodeKey(self._listing.anilist_id, number)))
                for number in range(first, last + 1)
                if number not in known
            ),
        )

    def _target_aired(self, key: EpisodeKey) -> bool:
        status: EpisodeStatus | None = self._episode_states.get(key)
        return status is None or status.reason != EpisodeReason.SUBSCRIPTION_AWAITING_AIRING

    def _special_rows(self) -> tuple[AnimeRow, ...]:
        if self._subscription is None or self._listing is None:
            return ()
        return special_rows(self._listing, self._franchise)

    def _open_extra(self, anilist_id: int) -> None:
        if self._franchise is None:
            return
        self._positions[_Screen.ENTRIES] = next(
            index for index, item in enumerate(self._franchise.entries) if item.anilist_id == anilist_id
        )
        self._subscription = None
        self._subscription_details = {}
        self._from_subscriptions = False
        self._from_list = None
        self._entries_skipped = False
        self._start_episodes()

    def cancel(self) -> None:
        """Blur retained inputs and discard the result of network work still in flight."""
        with self._lock:
            self._from_subscriptions = self._from_subscriptions and self._subscription is not None
            self._input_focused = False
            self._generation += 1
            self._offers_running = False
            if self._confirm_choice is not None:
                self._screen = self._problem_return
            self._confirm_choice = None
            self._offer_view = None
            self._offer_id = None
            self._confirm_view = None
            if self._screen is _Screen.CANDIDATES:
                self._screen = _Screen.EPISODES
                self._notice = _OFFER_CLOSED
            if self._resident is not None:
                self._resident.interrupt_reads()
            if self._screen is _Screen.BUSY:
                self._stop_work()
                self._screen = self._busy_return
                self._worker = None

    @property
    def column_choice(self) -> ColumnChoice | None:
        """Return the columns to choose from while a season is shown."""
        with self._lock:
            return SEASON_CHOICE if self._screen is _Screen.SEASON and not self._details_open else None

    @property
    def input_focused(self) -> bool:
        """Whether Anime currently owns cursor and selection navigation."""
        with self._lock:
            return self._input_focused

    @property
    def takes_arrows(self) -> bool:
        """Whether the side arrows move a text cursor or the season instead of switching the panel tab."""
        with self._lock:
            return self._input_focused or self._screen is _Screen.SEASON

    @property
    def open_field(self) -> TextInput | None:
        """Return the field a printable key is typed into, or None when such a key acts."""
        with self._lock:
            if self._screen is _Screen.QUERY:
                return self._query_input
            return self._range_input if self._input_focused else None

    def _handle_input(self, key: str) -> bool:  # noqa: PLR0911
        if key == "down" and self._offers_season():
            self._open_season()
            return True
        editor: TextInput | None = None
        if self._screen is _Screen.QUERY:
            editor = self._query_input
        elif self._screen is _Screen.EPISODES:
            editor = self._range_input
        if editor is None:
            return False
        if self._input_focused and key == "interrupt" and editor.handle(key):
            return True
        if self._screen is _Screen.EPISODES and key in {"escape", "interrupt"}:
            self._range = None
            return True
        if key in {"escape", "interrupt"} and self._input_focused:
            self._input_focused = False
            return True
        if not self._input_focused:
            if key == "enter" or (self._screen is _Screen.QUERY and key == "text:/"):
                self._input_focused = True
            elif self._screen is _Screen.QUERY and (
                key.startswith(("text:", "paste:")) or key in {"space", "paste", "backspace"}
            ):
                self._input_focused = True
                editor.handle(key)
            return key not in {"escape", "interrupt"}
        return editor.handle(key)

    def _back_out(self) -> AnimeResult:
        if self._from_list is not None:
            self._leave_subscriptions()
            return AnimeResult.LIST
        if not self._from_subscriptions:
            return AnimeResult.HOME
        self._from_subscriptions = False
        self._subscription = None
        return AnimeResult.SUBSCRIPTIONS

    def _handle_query(self, key: str) -> AnimeResult:
        if key in {"escape", "interrupt"}:
            return self._back_out()
        if key == "enter" and self._query.strip():
            self._start_search(self._query.strip())
        return AnimeResult.CONTINUE

    @property
    def _query(self) -> str:
        return self._query_input.text

    @property
    def _range(self) -> str | None:
        return None if self._range_input is None else self._range_input.text

    @_range.setter
    def _range(self, value: str | None) -> None:
        self._range_input = None if value is None else TextInput(value)
        self._input_focused = value is not None

    def _handle_titles(self, key: str) -> None:
        if key in {"escape", "interrupt"} or not self._candidates:
            self._screen = _Screen.QUERY
        elif key == "enter":
            self._start_franchise()
        elif key == "text:/":
            self._screen = _Screen.QUERY
            self._input_focused = True

    def _handle_season(self, key: str) -> None:
        if key in {"escape", "interrupt"}:
            self._screen = _Screen.QUERY
        elif key == "enter":
            self._open_season_title()

    def _open_season_title(self) -> None:
        title: SeasonTitle | None = self._season.chosen()
        if title is None:
            return
        if title.candidate.status is TitleStatus.NOT_YET_RELEASED:
            self._notice = _ANNOUNCED
            return
        self._episode_marks.clear()
        self._positions[_Screen.EPISODES] = 0
        self._offsets[_Screen.EPISODES] = 0
        self._from_season = True
        generation: int = self._start_work("Wczytuję odcinki…", _Screen.SEASON)
        self._spawn(
            partial(self._load_entry, back=_Screen.SEASON),
            (title.candidate.anilist_id, {}, generation, self._work_cancel),
        )

    def _handle_busy(self, key: str) -> AnimeResult:
        if key not in {"escape", "interrupt"}:
            return AnimeResult.CONTINUE
        self._generation += 1
        self._stop_work()
        self._worker = None
        self._screen = self._busy_return
        if self._from_list is not None and self._screen is _Screen.QUERY:
            return self._back_out()
        return AnimeResult.CONTINUE

    def _stop_work(self) -> None:
        if self._work_sending:
            return
        self._work_cancel.cancel()
        if self._resident is not None:
            self._resident.interrupt_reads()

    def _handle_problem(self, key: str) -> AnimeResult:
        if self._confirm_choice is not None:
            choice: RankedCandidate = self._confirm_choice
            if key in {"escape", "interrupt", "enter"}:
                self._confirm_choice = None
                self._screen = self._problem_return
                if key == "enter":
                    self._choose_release(choice, confirmed=True, shown=self._confirm_view)
                self._confirm_view = None
            return AnimeResult.CONTINUE
        if key in {"escape", "interrupt"}:
            if self._problem_return in {
                _Screen.TITLES,
                _Screen.SEASON,
                _Screen.ENTRIES,
                _Screen.EPISODES,
                _Screen.FILES,
                _Screen.CANDIDATES,
                _Screen.DRAFT,
            }:
                self._screen = self._problem_return
                return AnimeResult.CONTINUE
            return self._back_out()
        if key != "enter":
            return AnimeResult.CONTINUE
        self._screen = self._problem_return
        self._problem = ""
        self._suggestion = ""
        return AnimeResult.CONTINUE

    def _handle_episode_screen(self, key: str) -> None:
        self._notice = ""
        if key in {"escape", "interrupt"}:
            self._back_episode_screen()
            return
        if self._screen is _Screen.CANDIDATES and key.casefold() == "text:p":
            episode: ListedEpisode | None = self._repeatable_offer()
            if episode is not None:
                self._start_owner_offer(episode, repeat=True)
            return
        if self._screen is _Screen.CANDIDATES and key == "enter":
            self._notice = _RELEASE_ENTER
            return
        count: int = self._episode_screen_count()
        if not count:
            return
        if self._screen is _Screen.ENTRIES and key == "enter":
            self._start_episodes()
        elif self._screen is _Screen.EPISODES:
            self._episode_key(key)
        elif self._screen is _Screen.FILES and key == "enter":
            self._choose_file()
        elif self._screen is _Screen.CANDIDATES and key.casefold() == "text:d":
            chosen: RankedCandidate | None = (
                next((item for item in self._release_candidates if item.stream.info_hash in self._view.selected), None)
                if self._view.selected
                else self._release_candidates[self._view.cursor]
            )
            if chosen is not None:
                self._choose_release(chosen)

    def _repeatable_offer(self) -> ListedEpisode | None:
        view: EpisodeOfferView | None = self._offer_view
        listing: EpisodeListing | None = self._listing
        if view is None or listing is None or view.previous_admission_id is not None or view.conflict:
            return None
        status: EpisodeStatus | None = self._episode_states.get(view.offer.key)
        if status is None or (status.state == "not_ordered" and status.admission_id is None):
            return None
        return next((item for item in self._shown_episodes() if item.number == view.offer.key.number), None)

    def _episode_screen_count(self) -> int:
        if self._screen is _Screen.ENTRIES:
            return len(self._franchise.entries) if self._franchise else 0
        if self._screen is _Screen.EPISODES:
            return len(self._shown_episodes())
        if self._screen is _Screen.FILES:
            return len(self._files.files) if self._files is not None else 0
        return len(self._release_candidates)

    def _back_episode_screen(self) -> None:
        if self._screen in {_Screen.CANDIDATES, _Screen.FILES}:
            self._generation += 1
            self._offer_id = None
            self._offer_view = None
            if self._resident is not None:
                self._resident.interrupt_reads()
            self._worker = None
            self._offers_running = False
            self._screen = _Screen.EPISODES
        elif self._screen is _Screen.EPISODES:
            self._generation += 1
            if self._from_season:
                self._screen = _Screen.SEASON
            elif not self._entries_skipped:
                self._screen = _Screen.ENTRIES
            else:
                self._screen = _Screen.TITLES if self._titles_shown else _Screen.QUERY
        else:
            self._screen = _Screen.TITLES if self._titles_shown else _Screen.QUERY

    def _episode_key(self, key: str) -> None:
        listing: EpisodeListing | None = self._listing
        if listing is None:
            return
        shown: tuple[ListedEpisode, ...] = self._shown_episodes()
        position: int = self._positions.get(_Screen.EPISODES, 0)
        if position >= len(shown):
            extra: str = self._special_rows()[position - len(shown)].key
            if key == "enter" and extra.startswith("related:"):
                self._open_extra(int(extra.removeprefix("related:")))
            return
        episode: ListedEpisode = shown[position]
        status: EpisodeStatus | None = self._episode_states.get(EpisodeKey(listing.anilist_id, episode.number))
        ready: str | None = _ready_set(status)
        if key == "enter" and ready is not None:
            self._playback = ready
        elif key == "enter" and (admission := _unresolved_admission(status)) is not None:
            self._start_files(admission)
        elif key.casefold() == "text:p" and status is not None and _repeatable(status):
            self._start_owner_offer(episode, repeat=status.reason != EpisodeReason.SUBSCRIPTION_CANCELLED)
        elif key.casefold() == "text:i" or key == "enter":
            self._inspect_episode(episode)
        elif key.casefold() == "text:d":
            if self._resident is None:
                self._notice = UNAVAILABLE
            else:
                self._start_episode_download(listing, episode)

    def _inspect_episode(self, episode: ListedEpisode) -> None:
        if self._resident is not None and self._listing is not None:
            self._start_owner_offer(episode)
            return
        self._start_offers(episode)

    def _start_episode_download(self, listing: EpisodeListing, highlighted: ListedEpisode) -> None:
        if self._pending_batch is not None:
            self._notice = "Trwa partia · Enter sprawdź wynik"
            return
        selected: set[int] = self._episode_marks or {highlighted.number}
        if len(selected) > _MAX_BATCH:
            self._notice = "Limit: 100 odcinków · Z zmień zakres"
            return
        keys: tuple[EpisodeKey, ...] = tuple(
            EpisodeKey(listing.anilist_id, item.number)
            for item in self._shown_episodes()
            if item.number in selected and self._episode_available(item)
        )
        if not keys:
            self._notice = IN_PROGRESS_HINT if highlighted.aired else f"E{highlighted.number} jeszcze nie wyemitowano"
            return
        self._notice = "Szukam wydań…"
        self._open_batch(listing, keys, bluray=self._bluray)
        self._resume_batch()

    def _open_batch(self, listing: EpisodeListing, keys: tuple[EpisodeKey, ...], *, bluray: bool) -> str:
        self._sending.update(keys)
        command_id: str = uuid4().hex
        self._batch_to_list = False
        self._pending_batch = EpisodeBatch(command_id, "", keys, "accepted", bluray=bluray)
        self._batch_listing = listing
        self._batch_results.clear()
        self._view.batch_results.clear()
        return command_id

    def _batch_failed(self, problem: AniShiftError | OSError, keys: tuple[EpisodeKey, ...]) -> str:
        self._batch_running = False
        listed: bool = self._pending_batch is not None and self._pending_batch.command_id == self._list_batch
        notice: str = _UNKNOWN_LIST_BATCH if self._batch_to_list else _UNKNOWN_BATCH
        if isinstance(problem, ControlError) and problem.answered and problem.code is ControlErrorCode.REFUSED:
            self._pending_batch = None
            self._list_batch = None if listed else self._list_batch
            self._sending.difference_update(keys)
            notice = "Nie zlecono · " + stated(problem)[0]
        if listed:
            self._list_notice = notice
        return notice

    def _refusals(self, keys: tuple[EpisodeKey, ...]) -> str:
        causes: dict[str, list[int]] = {}
        for key in keys:
            result: EpisodeResult | None = self._batch_results.get(key)
            if result is None or result.reason != EpisodeReason.ADMITTED:
                causes.setdefault("przerwano" if result is None else refused_result(result.reason)[1], []).append(
                    key.number
                )
        named: str = " · ".join(
            f"{episode_label(numbers)}: {cause}" if cause else episode_label(numbers)
            for cause, numbers in causes.items()
        )
        return f"Nie zlecono {named}" if named else ""

    def _resume_batch(self) -> None:
        batch: EpisodeBatch | None = self._pending_batch
        if batch is None or self._batch_running or self._batch_listing is None:
            return
        self._batch_running = True
        threading.Thread(
            target=self._send_episodes,
            args=(self._batch_listing, batch.keys, batch.command_id, self._generation, batch.bluray),
            name=_WORKER_NAME,
            daemon=True,
        ).start()

    def receive(self, event: str, payload: Mapping[str, object]) -> None:
        """Correlate owner results independently of navigation and retain unknown intentions."""
        if event == "episode_offer_partial":
            with self._lock:
                if self._offer_id is not None and payload.get("offer_id") == self._offer_id:
                    self.refresh_offer()
            return
        with self._lock:
            if event == "control_problem":
                self._stale = True
                self._notice = "Widok nieaktualny: odpowiedź przekracza limit"
                self._notice_kind = NoticeKind.WARNING
                return
            batch: EpisodeBatch | None = self._pending_batch
            if batch is None or payload.get("command_id") != batch.command_id:
                return
            if event == "episode_result":
                self._accept_result(
                    decode_view(EpisodeResult, {key: value for key, value in payload.items() if key != "command_id"})
                )
            elif event == "episode_batch":
                self._accept_batch(decode_view(EpisodeBatch, payload))
        self._invalidate()
        self._flush_list_notice()

    def _accept_result(self, result: EpisodeResult) -> None:
        batch: EpisodeBatch | None = self._pending_batch
        if batch is None or result.key not in batch.keys or result.key in self._batch_results:
            return
        self._batch_results[result.key] = result
        self._sending.discard(result.key)
        self._episode_states[result.key] = EpisodeStatus(
            result.key,
            "ordered" if result.reason == EpisodeReason.ADMITTED else "not_ordered",
            None if result.reason == EpisodeReason.ADMITTED else result.reason,
            result.admission_id,
            result.operation_id,
        )
        if self._listing is None or self._listing.anilist_id != result.key.anilist_id:
            return
        if result.reason == EpisodeReason.ADMITTED:
            self._episode_marks.discard(result.key.number)
        if self._screen is not _Screen.EPISODES or self._details_open:
            return
        self._sync_view()
        if result.reason == EpisodeReason.ADMITTED:
            self._panel.result(str(result.key.number), admitted=True, status=state_word(EpisodeReason.ADMITTED))
        else:
            status, cause = refused_result(result.reason)
            self._panel.result(str(result.key.number), admitted=False, status=status, cause=cause)
        self._notice = self._view.notice
        self._notice_kind = self._view.notice_kind

    def _accept_batch(self, batch: EpisodeBatch) -> None:
        pending: EpisodeBatch | None = self._pending_batch
        if pending is None or batch.command_id != pending.command_id or batch.keys != pending.keys:
            return
        for result in batch.results:
            self._accept_result(result)
        if batch.state == "accepted":
            return
        self._sending.difference_update(batch.keys)
        self._pending_batch = None
        self._batch_running = False
        if batch.command_id == self._list_batch:
            self._list_batch = None
            self._list_notice = self._refusals(batch.keys)
        if batch.state == "interrupted":
            remaining: str = ", ".join(
                f"E{key.number}"
                for key in batch.keys
                if key not in self._batch_results or self._batch_results[key].reason != EpisodeReason.ADMITTED
            )
            if remaining:
                self._notice = f"Nie zlecono {remaining} · zaznacz je ponownie"
                self._notice_kind = NoticeKind.WARNING

    def _episode_available(self, episode: ListedEpisode) -> bool:
        if self._listing is None or not episode.aired:
            return False
        key: EpisodeKey = EpisodeKey(self._listing.anilist_id, episode.number)
        status: EpisodeStatus | None = self._episode_states.get(key)
        if status is not None and status.retry_group is not None:
            return False
        return key not in self._sending and (status is None or not status.active or status.attempt)

    def _send_episodes(
        self, listing: EpisodeListing, keys: tuple[EpisodeKey, ...], command_id: str, generation: int, bluray: bool
    ) -> None:
        resident: ResidentSession | None = self._resident
        if resident is None:
            return
        batch: EpisodeBatch | None = None
        try:
            batch = resident.episode_download(keys, command_id=command_id, bluray=bluray)
            deadline: float = self._clock() + _BATCH_WAIT_S
            while batch.state == "accepted" and self._clock() < deadline:
                with self._lock:
                    self._accept_batch(batch)
                sleep(_BATCH_POLL_S)
                batch = resident.episode_download(keys, command_id=command_id, bluray=bluray)
        except (AniShiftError, OSError) as problem:
            logger.warning("Anime episode download failed", error_class=type(problem).__name__)
            with self._lock:
                notice: str = self._batch_failed(problem, keys)
                if generation == self._generation:
                    self._notice = notice
                    self._notice_kind = NoticeKind.WARNING
            self._invalidate()
            self._flush_list_notice()
            return
        states: dict[EpisodeKey, EpisodeStatus] = self._read_episode_states(listing)
        with self._lock:
            self._accept_batch(batch)
            self._batch_running = False
            self._episode_states.update(
                {
                    key: state
                    for key, state in states.items()
                    if state.state != "not_ordered" or key not in self._batch_results
                }
            )
            if batch.state == "accepted" and generation == self._generation:
                self._notice = "Partia trwa · Enter sprawdź wynik"
        self._invalidate()
        self._flush_list_notice()

    def _start_franchise(self) -> None:
        candidate: TitleCandidate = self._candidates[self._highlighted]
        if candidate.status is TitleStatus.NOT_YET_RELEASED:
            self._notice = _ANNOUNCED
            return
        if self._franchise is not None and self._franchise.selected_id == candidate.anilist_id:
            self._open_entries(self._franchise)
            return
        self._franchise = None
        self._entry = None
        self._listing = None
        self._episode_marks.clear()
        self._offer = None
        generation: int = self._start_work(_LOADING_ENTRIES, _Screen.TITLES)
        self._spawn(self._load_franchise, (candidate.anilist_id, generation, self._work_cancel))

    def _load_franchise(self, anilist_id: int, generation: int, cancel: EventCancellationToken) -> None:
        if self._acquisition is None:
            return
        try:
            franchise: Franchise = self._acquisition.franchise(anilist_id, cancel=cancel)
        except Exception as problem:  # noqa: BLE001 - the UI worker reports a failed command without a partial view
            self._catalog_failure(generation, problem, _Screen.TITLES, "anilist")
            return
        with self._lock:
            if generation != self._generation:
                return
            self._worker = None
            self._open_entries(franchise)
        self._invalidate()

    def _open_entries(self, franchise: Franchise) -> None:
        self._adopt_franchise(franchise)
        self._entries_skipped = len(franchise.entries) == 1 and franchise.complete
        if self._entries_skipped:
            self._start_episodes(_Screen.TITLES if self._titles_shown else _Screen.QUERY)
            return
        self._screen = _Screen.ENTRIES

    def _adopt_franchise(self, franchise: Franchise) -> None:
        franchise = replace(
            franchise,
            entries=tuple(
                sorted(franchise.entries, key=lambda entry: premiere_order(entry.year, entry.start), reverse=True)
            ),
        )
        self._franchise = franchise
        self._positions[_Screen.ENTRIES] = 0
        self._offsets[_Screen.ENTRIES] = 0
        self._follow_cursor = True

    def _start_episodes(self, back: _Screen = _Screen.ENTRIES) -> None:
        if self._franchise is None:
            return
        entry: FranchiseEntry = self._franchise.entries[self._positions.get(_Screen.ENTRIES, 0)]
        if entry.status == "NOT_YET_RELEASED":
            self._notice = _ANNOUNCED
            return
        same: bool = self._entry == entry and self._listing is not None
        self._entry = entry
        self._shown_entry = entry
        if not same:
            self._listing = None
            self._episode_marks.clear()
            self._positions[_Screen.EPISODES] = 0
            self._offsets[_Screen.EPISODES] = 0
        generation: int = self._start_work("Wczytuję odcinki…", back)
        self._spawn(self._load_episodes, (entry, generation))

    def _read_episode_states(self, listing: EpisodeListing) -> dict[EpisodeKey, EpisodeStatus]:
        numbers: list[int] = [item.number for item in listing.episodes if item.aired]
        first: object = self._subscription_details.get("first_target")
        last: object = self._subscription_details.get("last_target")
        if self._subscription is not None and isinstance(first, int) and isinstance(last, int):
            numbers = sorted({*numbers, *range(first, last + 1)})
        if self._resident is None or not numbers:
            return {}
        try:
            statuses: tuple[EpisodeStatus, ...] = tuple(
                status
                for start in range(0, len(numbers), _MAX_BATCH)
                for status in self._resident.episode_states(listing.anilist_id, numbers[start : start + _MAX_BATCH])
            )
        except (AniShiftError, OSError, TypeError) as problem:
            logger.warning("Anime episode states read failed", error_class=type(problem).__name__)
            return {}
        return {item.key: item for item in statuses}

    def _load_episodes(self, entry: FranchiseEntry, generation: int, first: int | None = None) -> None:
        if self._acquisition is None:
            return
        try:
            listing: EpisodeListing = self._acquisition.episodes(entry.anilist_id)
        except Exception as problem:  # noqa: BLE001 - the UI worker reports a failed command without a partial view
            with self._lock:
                if generation != self._generation:
                    return
                self._entries_skipped = False
                back: _Screen = _Screen.QUERY if self._from_list == entry.anilist_id else _Screen.ENTRIES
                back = _Screen.SEASON if self._from_season else back
            self._catalog_failure(generation, problem, back, "anizip")
            return
        states: dict[EpisodeKey, EpisodeStatus] = self._read_episode_states(listing)
        with self._lock:
            if generation != self._generation:
                return
            self._episode_states.update(states)
            if entry.format == "MOVIE":
                film: ListedEpisode = next((item for item in listing.episodes if item.number == 1), ListedEpisode(1))
                listing = replace(listing, episodes=(film,))
            self._listing = listing
            self._stale = False
            shown: tuple[ListedEpisode, ...] = self._shown_episodes()
            self._episode_marks.intersection_update(item.number for item in shown)
            if first is not None:
                self._positions[_Screen.EPISODES] = sum(item.number < first for item in shown)
                self._mark_missing([item for item in shown if item.number >= first])
            self._positions[_Screen.EPISODES] = min(self._positions.get(_Screen.EPISODES, 0), max(len(shown) - 1, 0))
            self._follow_cursor = True
            self._screen = _Screen.EPISODES
            self._worker = None
        self._invalidate()

    def _mark_missing(self, ahead: Sequence[ListedEpisode]) -> None:
        self._episode_marks = set([item.number for item in ahead if self._missing(item)][:_NEXT_EPISODES])
        if self._episode_marks:
            return
        reasons: list[str] = [] if ahead else ["obejrzane są wszystkie odcinki"]
        if any(item.aired for item in ahead):
            reasons.append("następne odcinki są już pobrane albo zlecone")
        waiting: int | None = next((item.number for item in ahead if not item.aired), None)
        if waiting is not None:
            reasons.append(f"E{waiting} jeszcze nie wyemitowano")
        self._notice = " · ".join(("Nic nie zaznaczono", *reasons))
        self._notice_kind = NoticeKind.INFO

    def _missing(self, episode: ListedEpisode) -> bool:
        if self._listing is None or not self._episode_available(episode):
            return False
        status: EpisodeStatus | None = self._episode_states.get(EpisodeKey(self._listing.anilist_id, episode.number))
        return status is None or (
            status.state in _MISSING_STATES and status.reason != AdmissionConflict.TRANSFER_RECORDED
        )

    def _start_offers(self, highlighted: ListedEpisode) -> None:
        self._files = None
        self._offer_view = None
        if self._listing is None:
            self._notice = "Brak mapowania"
            return
        if not highlighted.aired:
            self._notice = f"E{highlighted.number} jeszcze nie wyemitowano"
            return
        generation: int = self._start_work("Szukam…", _Screen.EPISODES)
        self._open_candidates()
        self._spawn(self._load_offer, (EpisodeKey(self._listing.anilist_id, highlighted.number), generation))

    def _start_owner_offer(self, episode: ListedEpisode, *, repeat: bool = False) -> None:
        if self._resident is None or self._listing is None or not episode.aired:
            return
        self._files = None
        self._offer_view = None
        self._offer_id = None
        self._offer_refreshing = False
        self._offer_refresh_pending = False
        self._resident.interrupt_reads()
        generation: int = self._start_work("Szukam…", _Screen.EPISODES)
        self._open_candidates()
        self._spawn(
            partial(self._load_owner_offer, repeat=repeat),
            (EpisodeKey(self._listing.anilist_id, episode.number), generation),
        )

    def _load_owner_offer(self, key: EpisodeKey, generation: int, *, repeat: bool) -> None:
        if self._resident is None:
            return
        try:
            started: Mapping[str, object] = self._resident.episode_offer_start(
                key, repeat=repeat, command_id=uuid4().hex
            )
        except (AniShiftError, OSError) as problem:
            self._catalog_failure(generation, problem, _Screen.EPISODES, "torrentio")
            return
        with self._lock:
            if generation != self._generation:
                return
            self._offer_id = decode_view(str, started.get("offer_id"))
            self._worker = None
            self.refresh_offer()

    def refresh_offer(self) -> None:
        """Recover the latest offer after a signal or a reconnected observation channel."""
        with self._lock:
            if self._offer_id is None:
                return
            if self._offer_refreshing:
                self._offer_refresh_pending = True
                return
            self._offer_refreshing = True
            self._spawn(self._read_owner_offer, (self._offer_id, self._generation))

    def _read_owner_offer(self, offer_id: str, generation: int) -> None:
        if self._resident is None:
            return
        while True:
            try:
                result: Mapping[str, object] = self._resident.episode_offer_get(offer_id)
            except (AniShiftError, OSError) as problem:
                with self._lock:
                    if generation != self._generation or offer_id != self._offer_id:
                        return
                    self._offer_refreshing = False
                    self._worker = None
                    if (
                        self._choice_generation == generation
                        and isinstance(problem, ControlError)
                        and problem.reason == "offer_expired"
                    ):
                        return
                    self._offer_id = None
                    self._catalog_failure(generation, problem, _Screen.EPISODES, "")
                return
            with self._lock:
                if generation != self._generation or offer_id != self._offer_id:
                    return
                self._accept_offer_state(result, generation)
                if not self._offer_refresh_pending or self._offer_id is None:
                    self._offer_refreshing = False
                    self._worker = None
                    self._invalidate()
                    return
                self._offer_refresh_pending = False

    def _accept_offer_state(self, result: Mapping[str, object], generation: int) -> None:
        if result.get("state") == "failed":
            self._offer_id = None
            self._offer_view = None
            self._confirm_choice = None
            self._confirm_view = None
            reason: str = str(result.get("message"))
            self._catalog_failure(
                generation,
                ControlError(reason, code=ControlErrorCode.INTERNAL, reason=reason, answered=True),
                _Screen.EPISODES,
                "torrentio",
            )
            return
        if result.get("state") != "ready":
            return
        view: EpisodeOfferView = decode_view(EpisodeOfferView, result.get("view"))
        if self._offer_view is not None and view.revision <= self._offer_view.revision:
            return
        highlighted: str | None = (
            self._release_candidates[self._positions.get(_Screen.CANDIDATES, 0)].stream.info_hash
            if self._release_candidates
            and ((self._screen is _Screen.CANDIDATES and self._release_moved) or self._confirm_choice is not None)
            else None
        )
        self._offer_view = view
        self._stale = False
        self._offers_running = result.get("final") is not True
        self._show_offer(view.offer, highlighted)
        self._view.selected.intersection_update(item.stream.info_hash for item in self._release_candidates)
        self._view.selection = None

    def _choose_release(
        self, choice: RankedCandidate, *, confirmed: bool = False, shown: EpisodeOfferView | None = None
    ) -> None:
        if self._choice_generation == self._generation:
            self._notice = _SENDING
            return
        if self._pending_batch is not None:
            self._notice = "Trwa partia · po jej zakończeniu otwórz wydania ponownie"
            return
        view: EpisodeOfferView | None = shown or self._offer_view
        if self._resident is None:
            self._notice = UNAVAILABLE
            return
        if view is None:
            self._notice = _OFFER_CLOSED
            return
        if choice.supported is False:
            self._notice = "Tego wydania nie da się pobrać"
            return
        if choice.identity.verdict is not IdentityVerdict.MATCH and not confirmed:
            self._confirm_choice = choice
            self._confirm_view = view
            self._problem_return = self._screen
            self._problem = "Nie mam pewności, że to właściwy odcinek. Pobrać?"
            self._suggestion = " · ".join(
                (choice.stream.release, f"E{view.offer.key.number}", candidate_reason(choice))
            )
            self._screen = _Screen.PROBLEM
            return
        generation: int = self._generation
        self._choice_generation = generation
        self._notice = _SENDING
        self._spawn(self._send_choice, (view, choice, generation, uuid4().hex))

    def _send_choice(self, view: EpisodeOfferView, choice: RankedCandidate, generation: int, command_id: str) -> None:
        if self._resident is None:
            return
        try:
            self._resident.episode_choose(
                view,
                choice.stream,
                command_id=command_id,
                deviation_confirmed=choice.identity.verdict is not IdentityVerdict.MATCH,
                conflict_confirmed=bool(view.conflict),
            )
        except (AniShiftError, OSError) as problem:
            reason: str | None = problem.reason if isinstance(problem, ControlError) else None
            repeatable: bool = reason in REPEATABLE_REASONS
            with self._lock:
                if generation == self._generation:
                    self._choice_generation = None
                    if repeatable:
                        self._worker = None
                        self._notice = (
                            _MAYBE_ORDERED.format(number=view.offer.key.number)
                            if reason == AdmissionConflict.POSSIBLY_ADMITTED
                            else " · ".join(part for part in stated(problem) if part)
                        )
                        known: EpisodeStatus | None = self._episode_states.get(view.offer.key)
                        if known is None or (known.state == "not_ordered" and known.admission_id is None):
                            self._episode_states[view.offer.key] = EpisodeStatus(
                                view.offer.key, "possibly_admitted", reason
                            )
                    else:
                        self._offer_id = None
            if repeatable:
                self._invalidate()
                return
            self._catalog_failure(generation, problem, _Screen.EPISODES, "")
            return
        self._finish_episode_choice(generation, f"Zlecono E{view.offer.key.number}")

    def _start_files(self, admission_id: str) -> None:
        self._offer_view = None
        self._files = None
        self._offer = None
        self._positions[_Screen.FILES] = 0
        self._offsets[_Screen.FILES] = 0
        generation: int = self._start_work("Wczytuję pliki…", _Screen.EPISODES)
        self._spawn(self._load_files, (admission_id, generation))

    def _load_files(self, admission_id: str, generation: int, notice: str = "") -> None:
        if self._resident is None:
            return
        try:
            files: EpisodeFiles = self._resident.episode_files(admission_id)
        except (AniShiftError, OSError) as problem:
            if not self._admission_changed(generation, problem):
                self._catalog_failure(generation, problem, _Screen.EPISODES, "")
            return
        with self._lock:
            if generation != self._generation:
                return
            self._files = files
            self._notice = notice
            self._positions[_Screen.FILES] = 0
            self._screen = _Screen.FILES
            self._worker = None
        self._invalidate()

    def _choose_file(self) -> None:
        files: EpisodeFiles | None = self._files
        if files is None or not files.files:
            return
        selected: EpisodeFile = files.files[self._positions.get(_Screen.FILES, 0)]
        generation: int = self._start_work(_SENDING, _Screen.EPISODES, sending=True)
        self._spawn(self._send_file, (files, selected, generation, uuid4().hex))

    def _send_file(self, files: EpisodeFiles, selected: EpisodeFile, generation: int, command_id: str) -> None:
        if self._resident is None:
            return
        try:
            self._resident.episode_file_choose(files, selected, command_id=command_id)
        except (AniShiftError, OSError) as problem:
            if isinstance(problem, ControlError) and problem.reason == "file_map_changed":
                self._load_files(files.admission_id, generation, "Lista plików zmieniła się · wybierz ponownie")
                return
            if not self._admission_changed(generation, problem):
                self._catalog_failure(generation, problem, _Screen.EPISODES, "")
            return
        self._finish_episode_choice(generation, "Wybrano plik")

    def _admission_changed(self, generation: int, problem: AniShiftError | OSError) -> bool:
        if not isinstance(problem, ControlError) or problem.reason != EpisodeReason.EPISODE_CHANGED:
            return False
        logger.info("Anime catalogue command refused", reason=problem.reason, code=problem.code.value)
        with self._lock:
            if generation != self._generation:
                return True
            self._files = None
            self._screen = _Screen.EPISODES
            self._worker = None
            self._notice_kind = NoticeKind.WARNING
        self.refused(stated(problem)[0])
        self._invalidate()
        return True

    def _finish_episode_choice(self, generation: int, notice: str) -> None:
        with self._lock:
            listing: EpisodeListing | None = self._listing
        states: dict[EpisodeKey, EpisodeStatus] = self._read_episode_states(listing) if listing is not None else {}
        with self._lock:
            if generation != self._generation:
                return
            self._episode_states.update(states)
            self._notice = notice
            self._notice_kind = NoticeKind.SUCCESS
            self._offer_view = None
            self._offer_id = None
            self._choice_generation = None
            self._offers_running = False
            self._files = None
            self._screen = _Screen.EPISODES
            self._worker = None
        self._invalidate()

    def refused(self, notice: str) -> None:
        """Name why the owner refused a command from the episode list and reread the episode states that offered it."""
        with self._lock:
            self._notice = notice
        self.refresh_episode_states()

    def reread_episode_states(self) -> None:
        """Refresh the visible episode states on a worker, for a tab that was not watching owner changes."""
        threading.Thread(target=self.refresh_episode_states, name=_WORKER_NAME, daemon=True).start()

    def refresh_episode_states(self) -> None:
        """Refresh at most one owner page around the visible episode window."""
        with self._lock:
            listing: EpisodeListing | None = self._listing
            if listing is None or self._screen is not _Screen.EPISODES:
                return
            anchor: int = (
                self._positions.get(_Screen.EPISODES, 0)
                if self._follow_cursor
                else self._offsets.get(_Screen.EPISODES, 0)
            )
            start: int = max(anchor - _MAX_BATCH // 2, 0)
            visible: EpisodeListing = replace(listing, episodes=listing.episodes[start : start + _MAX_BATCH])
        states: dict[EpisodeKey, EpisodeStatus] = self._read_episode_states(visible)
        with self._lock:
            if listing is self._listing:
                self._episode_states.update(states)
                self._episode_marks.difference_update(item.key.number for item in states.values() if item.active)

    def _load_offer(self, key: EpisodeKey, generation: int) -> None:
        if self._acquisition is None:
            return
        try:
            offer: EpisodeOffer = self._acquisition.offer(key)
        except Exception as problem:  # noqa: BLE001 - defects fail the whole offer instead of inventing a verdict
            self._catalog_failure(generation, problem, _Screen.EPISODES, "torrentio")
            return
        with self._lock:
            if generation != self._generation:
                return
            self._show_offer(offer)
            self._worker = None
            self._offers_running = False
        self._invalidate()

    def _catalog_failure(self, generation: int, problem: Exception, back: _Screen, provider: str) -> None:
        if isinstance(problem, ControlError) and problem.code is ControlErrorCode.REFUSED:
            logger.info("Anime catalogue command refused", reason=problem.reason)
        elif isinstance(problem, ControlError):
            logger.warning(
                "Anime catalogue command failed",
                error_class=type(problem).__name__,
                code=problem.code.value,
                reason=problem.reason,
            )
        else:
            logger.warning("Anime catalogue command failed", error_class=type(problem).__name__)
        if isinstance(problem, (AniShiftError, OSError)):
            self._report(generation, problem, back, provider=provider, catalog_command=True)
            return
        self._fail(generation, COMMAND_FAILED, "", back)

    def _open_candidates(self) -> None:
        self._screen = _Screen.CANDIDATES
        self._offers_running = True
        self._offer = None
        self._release_candidates = ()
        self._positions[_Screen.CANDIDATES] = 0
        self._offsets[_Screen.CANDIDATES] = 0
        self._release_moved = False
        self._follow_cursor = True

    def _start_search(self, text: str) -> None:
        self._subscription = None
        self._draft_to_list = False
        self._candidates = ()
        self._titles_shown = False
        self._entries_skipped = False
        self._franchise = None
        self._entry = None
        self._listing = None
        self._offer = None
        self._episode_marks.clear()
        query: SearchQuery = parse_query(text)
        generation: int = self._start_work(_SEARCHING_TITLE, _Screen.QUERY)
        self._spawn(self._find_titles, (query.title, generation, self._work_cancel))

    def _start_work(self, sentence: str, back: _Screen, *, sending: bool = False) -> int:
        self._input_focused = False
        self._generation += 1
        self._problem_provider = ""
        self._offers_running = False
        self._busy_return = back
        self._screen = _Screen.BUSY
        self._busy = sentence
        self._work_sending = sending
        self._work_cancel = EventCancellationToken()
        return self._generation

    @staticmethod
    def _run_aside(job: Callable[[], None]) -> None:
        threading.Thread(target=job, name=_WORKER_NAME, daemon=True).start()

    def _spawn(self, target: Callable[..., None], arguments: tuple[object, ...]) -> None:
        worker = threading.Thread(target=target, args=arguments, name=_WORKER_NAME, daemon=True)
        self._worker = worker
        worker.start()

    def _find_titles(self, title: str, generation: int, cancel: EventCancellationToken) -> None:
        acquisition: AcquisitionService | ResidentSession | None = self._acquisition
        if acquisition is None:
            self._fail(generation, UNAVAILABLE, "", _Screen.QUERY)
            return
        self._read_list()
        try:
            candidates: tuple[TitleCandidate, ...] = acquisition.find_titles(title)
        except (AniShiftError, OSError) as problem:
            logger.warning("Anime title lookup failed", error_class=type(problem).__name__)
            self._report(generation, problem, _Screen.QUERY, provider="anilist")
            return
        if not candidates:
            self._fail(generation, "Nie znaleziono tytułu", "", _Screen.QUERY)
            return
        self._open_first_title(acquisition, candidates, generation, cancel)

    def _open_first_title(
        self,
        acquisition: AcquisitionService | ResidentSession,
        candidates: tuple[TitleCandidate, ...],
        generation: int,
        cancel: EventCancellationToken,
    ) -> None:
        with self._lock:
            if generation != self._generation:
                return
            self._busy = _LOADING_ENTRIES
        self._invalidate()
        try:
            franchise: Franchise = acquisition.franchise(candidates[0].anilist_id, cancel=cancel)
        except Exception as problem:  # noqa: BLE001 - the UI worker reports a failed command without a partial view
            with self._lock:
                if generation != self._generation:
                    return
                self._store_titles(candidates, None)
            self._catalog_failure(generation, problem, _Screen.TITLES, "anilist")
            return
        self._show_titles(generation, candidates, franchise)

    def _show_titles(self, generation: int, candidates: tuple[TitleCandidate, ...], franchise: Franchise) -> None:
        entry: FranchiseEntry | None = None
        with self._lock:
            if generation != self._generation:
                return
            self._store_titles(candidates, franchise)
            if self._titles_shown:
                self._screen = _Screen.TITLES
            else:
                self._highlighted = self._candidates.index(candidates[0])
                self._screen = _Screen.ENTRIES
            if (
                not self._titles_shown
                and len(franchise.entries) == 1
                and franchise.complete
                and franchise.entries[0].status != "NOT_YET_RELEASED"
            ):
                entry = franchise.entries[0]
            if entry is not None:
                self._entries_skipped = True
                self._entry = entry
                self._shown_entry = entry
                self._positions[_Screen.EPISODES] = 0
                self._offsets[_Screen.EPISODES] = 0
                self._screen = _Screen.BUSY
                self._busy = "Wczytuję odcinki…"
                self._busy_return = _Screen.QUERY
            else:
                self._worker = None
        self._invalidate()
        if entry is not None:
            self._load_episodes(entry, generation)

    def _store_titles(self, candidates: tuple[TitleCandidate, ...], franchise: Franchise | None) -> None:
        self._candidates = tuple(
            sorted(
                natsorted(candidates, key=lambda item: entry_title(item.english, item.romaji).casefold()),
                key=lambda item: premiere_order(item.year, item.start),
                reverse=True,
            )
        )
        self._highlighted = 0
        self._franchise = None
        if franchise is not None:
            self._adopt_franchise(franchise)
        members: set[int] = {entry.anilist_id for entry in franchise.entries} if franchise is not None else set()
        self._titles_shown = any(item.anilist_id not in members for item in candidates)

    def _report(
        self,
        generation: int,
        problem: AniShiftError | OSError | ValueError,
        back: _Screen,
        *,
        provider: str = "",
        catalog_command: bool = False,
    ) -> None:
        """State one failure of this screen in Polish and return the user to *back*."""
        sentence, hint = stated(problem)
        code: ErrorCode | None = error_code(problem)
        provider = (
            {
                ErrorCode.TITLE_CATALOG_FAILED: "anilist",
                ErrorCode.EPISODE_CATALOG_FAILED: "anizip",
            }.get(code, provider)
            if code is not None
            else provider
        )
        if (
            catalog_command
            and isinstance(problem, ControlError)
            and (problem.code is ControlErrorCode.INTERNAL and problem.reason == "command_failed")
        ):
            sentence, hint = COMMAND_FAILED, ""
        if code not in {
            ErrorCode.TITLE_CATALOG_FAILED,
            ErrorCode.EPISODE_CATALOG_FAILED,
            ErrorCode.TORRENT_SOURCE_FAILED,
        }:
            provider = ""
        deadline: float = 0.0
        if provider and isinstance(self._acquisition, AcquisitionService):
            deadline = self._acquisition.blocked_until((provider,))
        self._fail(generation, sentence, hint, back, provider=provider, deadline=deadline)

    def _fail(  # noqa: PLR0913
        self,
        generation: int,
        sentence: str,
        suggestion: str,
        back: _Screen,
        *,
        provider: str = "",
        deadline: float = 0.0,
    ) -> None:
        with self._lock:
            if generation != self._generation:
                return
            self._worker = None
            self._offers_running = False
            if back is _Screen.EPISODES:
                self._offer = None
                self._release_candidates = ()
            self._problem_provider = provider
            if deadline:
                self._provider_locks[provider] = deadline
            self._problem = sentence
            self._suggestion = suggestion
            self._problem_return = back
            self._screen = _Screen.PROBLEM
        self._invalidate()

    def _retry_hint(self, provider: str) -> str:
        deadline: float = self._provider_locks.get(provider, 0.0)
        if not deadline:
            return ""
        remaining: int = max(ceil(deadline - self._clock()), 0)
        return f"spróbuj za {remaining} s" if remaining else "Możesz spróbować ponownie"

    def _entry_heading(self) -> tuple[str, ...]:
        entry: FranchiseEntry | None = self._shown_entry
        if entry is None:
            return ()
        return ("Anime", f"{safe(entry_title(entry.english, entry.romaji))} ({entry.year or '—'})")


def _ready_set(status: EpisodeStatus | None) -> str | None:
    return status.set_id if status is not None and status.state == "ready" else None


def _repeatable(status: EpisodeStatus | None) -> bool:
    """Whether P offers releases of this episode: it was ordered before, or the owner cancelled it."""
    return status is not None and (
        status.state != "not_ordered"
        or status.admission_id is not None
        or status.reason == EpisodeReason.SUBSCRIPTION_CANCELLED
    )


def _unresolved_admission(status: EpisodeStatus | None) -> str | None:
    if status is None or status.reason != EpisodeReason.EPISODE_FILE_UNRESOLVED:
        return None
    return status.admission_id


def _deadline(value: str) -> float | None:
    try:
        parsed: datetime = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.timestamp() if parsed.tzinfo is not None else None
