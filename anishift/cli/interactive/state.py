"""Resident state and actions in the existing terminal renderer."""

from __future__ import annotations

import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from enum import IntEnum, StrEnum
from functools import partial
from pathlib import Path
from types import MappingProxyType
from typing import Final
from uuid import uuid4

from prompt_toolkit.data_structures import Point
from prompt_toolkit.mouse_events import MouseEvent, MouseEventType
from rich.console import Console
from rich.text import Text

from anishift.application import (
    DeletionPreview,
    EpisodeListing,
    HistoryEvent,
    LibraryFile,
    LibraryFileIdentity,
    LibraryLabel,
    LibrarySet,
    MalKind,
    PlanPreview,
    RetryProposal,
    RunProgressSnapshot,
    decode_view,
)
from anishift.application.events import RunEvent
from anishift.cli.interactive.actions import (
    ACTION_NOTICES,
    COLUMNS,
    HELD_KEY_S,
    ScreenActions,
    footer_segments,
    help_lines,
    pack_footer,
)
from anishift.cli.interactive.anime import AnimeController, AnimeResult
from anishift.cli.interactive.anime_columns import ColumnChoice
from anishift.cli.interactive.anime_season import SeasonCovers
from anishift.cli.interactive.anime_season_view import ORDER_KEY, SeasonOrder
from anishift.cli.interactive.anime_state import AnimeRow, AnimeScreen, AnimeSnapshot
from anishift.cli.interactive.anime_view import (
    MIN_COLUMNS,
    MIN_ROWS,
    AnimeFrame,
    beside_cover,
    cover_block,
    cover_columns,
    fit,
    highlighted_row,
    overflows,
    place_cover,
    render_anime,
    shown_rows,
)
from anishift.cli.interactive.column_form import ChosenColumns, ColumnForm, render_columns
from anishift.cli.interactive.covers import CoverImages
from anishift.cli.interactive.mal_list import CoverStore, MalListTab, Opening, WatchedAnswer
from anishift.cli.interactive.menu import (
    append_wrapped_row,
    pack_keys,
    visible_window,
    wrap_entries,
)
from anishift.cli.interactive.native_image import NATIVE_IMAGE_ANCHOR, NativeImage
from anishift.cli.interactive.order_form import ORDER_CLICK, OrderForm, render_orders
from anishift.cli.interactive.pointer import (
    CRUMB_SEPARATOR,
    DOUBLE_CLICK_SECONDS,
    Click,
    ClickKind,
    is_right_press,
    mark_crumbs,
    mark_inert,
    mark_keys,
    mark_target,
)
from anishift.cli.interactive.progress import ObservedProgressTimer, RichRunProgress, render_material_progress
from anishift.cli.interactive.state_library import (
    EMPTY_LIBRARY,
    NO_MATCHING_TITLES,
    LibraryTitle,
    detail_actions,
    detail_entries,
    detail_file,
    details_label,
    episode_name,
    episode_row,
    episodes_actions,
    library_row_id,
    library_rows,
    library_titles,
    moved_notice,
    set_entry,
    title_entry,
    title_row,
    titles_actions,
    unsettled_deletions,
    watched_episode,
)
from anishift.cli.interactive.state_log import LOG_EMPTY, LogTail
from anishift.cli.interactive.state_processing import (
    HISTORY_PROBLEMS,
    HISTORY_SPAN,
    HISTORY_UNAVAILABLE,
    NO_HISTORY,
    NO_PROCESSING,
    cancel_command,
    cancel_target,
    deletable_set,
    delete_refusal,
    download_progress,
    failed_group,
    failed_order,
    failure_reason,
    held,
    history_actions,
    history_entry,
    material_name,
    pause_toggle,
    processing_actions,
    processing_rows,
    removal_id,
    retry_entry,
    row_ids,
    shared_removal,
)
from anishift.cli.interactive.state_subscriptions import (
    NO_SUBSCRIPTIONS,
    command_kind,
    shown_check,
    subscription_actions,
    subscription_rows,
    subscription_warning,
)
from anishift.cli.interactive.state_texts import (
    ALREADY_READY,
    MARKING_WATCHED,
    REMOVAL_BROKEN,
    UNDO_WAITS,
    DeleteRun,
    PendingRestore,
    Removal,
    batch_deletions,
    joined,
    refusal_text,
    restoring_rows,
    rows,
    safe_text,
    settled_restores,
    state_word,
    stopped_deletions,
    undo_targets,
)
from anishift.cli.interactive.text_input import TextInput
from anishift.cli.resident import ResidentSession, UndoneRemoval
from anishift.errors import AniShiftError
from anishift.paths import log_path
from anishift.platform.local_control import ControlError
from anishift.platform.tray import open_path as _open_path
from anishift.text.plural import plural

__all__ = ["StateController", "StateResult", "refusal_text"]

# ── Constants ─────────────────────────────────────────────────────────────────

_TABS: Final[tuple[str, ...]] = ("Anime", "Lista", "Subskrypcje", "Przetwarzanie", "Biblioteka")
"""Views of the same resident snapshot, switched without network requests."""

_MINIMUM_HEADER_ROWS: Final[int] = 16
"""Minimum height retaining blank lines around the PANEL heading and tabs."""

_MINIMUM_TITLE_ROWS: Final[int] = 12
"""Minimum height retaining the PANEL heading above the tabs."""

_RECONNECT_S: Final[float] = 2.0
"""Delay before reconnecting a lost panel event stream."""

_PAUSED: Final[str] = state_word("automation_off")
"""Status line of disabled automation, which alone drops the material counters."""

_ENABLE_HINT: Final[str] = "O włącz"
"""Key the status line names beside a paused automation."""

_DISABLE_HINT: Final[str] = "O wyłącz"
"""Key the status line names beside a working or idle automation."""

_LOADING: Final[str] = "Wczytuję…"
"""Only line of a connected list whose rows the owner has not produced yet."""

_CONNECTING: Final[str] = "Łączenie…"
"""Only line of an empty tab list before the owner's first snapshot."""

_AUTOMATION_KEY: Final[str] = "automation"
"""Key a click on the status line O hint presses: it toggles automation wherever the keyboard focus stands."""

_PAUSED_NOTICES: Final[dict[str, str]] = {"subscription_pause": "Wstrzymano", "subscription_resume": "Wznowiono"}
"""What Space or W did to the subscription the notice then names."""

_NO_CONNECTION: Final[str] = "Automat: brak połączenia"
"""Status line without a live owner snapshot."""

_STATUS_COUNTS: Final[tuple[tuple[str, str], ...]] = (
    ("downloading", "pobiera"),
    ("processing", "przetwarza"),
    ("waiting", "w kolejce"),
    ("attention", "do sprawdzenia"),
)
"""Owner material counters in the order the status line names them."""

_WORK_COUNTS: Final[tuple[str, ...]] = ("downloading", "processing", "waiting")
"""Owner counters of work that runs or will start by itself, which make the automation read as working."""

_HISTORY_CRUMB: Final[tuple[str, ...]] = ("Przetwarzanie", "Historia")
"""Breadcrumb levels above the History list."""

_LOG_CRUMB: Final[str] = "Log"
"""Only breadcrumb level of the log view, which shows the whole application whatever tab it opened over."""

_TOP: Final[Click] = Click(ClickKind.CRUMB, 0)
"""Click target of the shown tab below its list level, which leaves for the tab's list like its first crumb."""

_CLOSE_LOG: Final[Click] = Click(ClickKind.KEY, key="escape")
"""Click target of the shown tab under the log view, which closes the log like Esc."""

_COLUMNS_KEY: Final[str] = f"text:{COLUMNS[0].lower()}"
"""Key opening the choice of columns on a table that has one."""

_CLOSING_KEYS: Final[frozenset[str]] = frozenset({"enter", "escape", "interrupt"})
"""Keys closing the choice of columns, whose repeats must not reach the table under it."""

_COLUMNS_UNSAVED: Final[str] = "Kolumny zostaną tylko do zamknięcia panelu · nie udało się ich zapisać"
"""Sentence about a choice of columns that the settings file did not take."""

_CLICKED_TAB: Final[str] = "tab:"
"""Prefix of the key a click on a tab name sends, followed by the tab index."""

_TAB_KEYS: Final[frozenset[str]] = frozenset(
    {"tab", "backtab", "left", "right", *(f"{_CLICKED_TAB}{index}" for index in range(len(_TABS)))}
)
"""Keys switching the panel tab, a clicked tab name included."""

_MOVE_KEYS: Final[frozenset[str]] = frozenset({"up", "down", "pageup", "pagedown", "home", "end"})
"""Keys moving a list cursor or scrolling a help block."""

_MARK_COLUMNS: Final[int] = 4
"""Cells the mark takes before a processing row while any row is marked."""


_ALREADY_SUBSCRIBED: Final[str] = "subskrypcja już jest"
"""Answer to S on a title of the Lista tab that is followed already."""

_NO_ENTRY_EPISODE: Final[str] = "Nie znam numeru odcinka tego pliku · zaznacz go na Liście"
"""Answer to E on a set added by hand, whose name does not prove its number inside the entry."""


_UNDO_RUNS: Final[str] = "Cofanie jeszcze trwa"
"""Notice of a Ctrl+Z pressed before the owner answered the previous one."""

_LIST_REPLACED: Final[str] = "Lista się zmieniła · puść Del i naciśnij ponownie, aby usuwać dalej"
"""Notice of a Del still pressed after its last row closed the list, so it never reaches the list under it."""

_PREVIEW_ATTEMPTS: Final[int] = 3
"""Looks at one set whose deletion the owner refused as changed though every file of it stayed the same."""


def tab_key(index: int) -> str:
    """Return the key a click on tab ``index`` sends, so it switches exactly like Tab."""
    return f"{_CLICKED_TAB}{index}"


def _tab_target(current: int, key: str) -> int:
    if key.startswith(_CLICKED_TAB):
        return int(key.removeprefix(_CLICKED_TAB))
    return (current + (-1 if key in {"left", "backtab"} else 1)) % len(_TABS)


class _Tab(IntEnum):
    ANIME = 0
    LIST = 1
    SUBSCRIPTIONS = 2
    PROGRESS = 3
    FILES = 4


class StateResult(StrEnum):
    """Navigation requested from the state screen."""

    CONTINUE = "continue"
    HOME = "home"
    SETTINGS = "settings"
    MANUAL = "manual"
    COVERS = "covers"


class StateController:
    """Present resident work through the shared selectable-list interface."""

    def __init__(  # noqa: PLR0913, PLR0915
        self,
        session: ResidentSession,
        invalidate: Callable[[], None],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        covers: CoverImages | None = None,
        list_covers: Mapping[MalKind, CoverStore] = MappingProxyType({}),
        has_client_id: Callable[[], bool] = lambda: True,
        columns: ChosenColumns | None = None,
    ) -> None:
        self._parent: ResidentSession = session
        self._columns: ChosenColumns = columns or ChosenColumns()
        self._window: ColumnForm | OrderForm[SeasonOrder] | None = None
        self._window_closed: tuple[str, float] = ("", 0.0)
        self._order_clicked: float = float("-inf")
        self._covers: CoverImages | None = covers
        self._mal: MalListTab = MalListTab(
            session,
            invalidate,
            clock=clock,
            covers=list_covers,
            has_client_id=has_client_id,
            open_anime=self._open_from_list,
            columns=self._columns,
        )
        self._cover_id: int | None = None
        self._cover_images: CoverImages | None = covers
        self._hovered: int | None = None
        self._clock: Callable[[], datetime] = clock
        self._session: ResidentSession | None = None
        self._invalidate: Callable[[], None] = invalidate
        self._lock: threading.RLock = threading.RLock()
        self._stop: threading.Event = threading.Event()
        self._finished: bool = False
        self._open_requested: Mapping[str, object] | None = None
        self._library_target: str | None = None
        self._library_notice: str = ""
        self._library_title: str | None = None
        self._library_query: str = ""
        self._library_input: TextInput | None = None
        self._marks: set[str] = set()
        self._removals: dict[str, Removal] = {}
        self._cancelling: int = 0
        self._undoing: bool = False
        self._deletion_notice: bool = False
        self._episode_info: dict[int, dict[int, tuple[str | None, datetime | None]]] = {}
        self._episodes_asked: set[int] = set()
        self._known_sets: dict[str, Mapping[str, object]] = {}
        self._hidden: dict[str, str] = {}
        self._deletions: set[str] = set()
        self._deletes: DeleteRun = DeleteRun()
        self._ended: dict[str, tuple[str, str]] = {}
        self._row_replaced: bool = False
        self._delete_pressed: tuple[int, float] = (0, 0.0)
        self._restoring: dict[str, PendingRestore] = {}
        self._snapshot: Mapping[str, object] = {}
        self._subscriptions: list[Mapping[str, object]] = []
        self._subscriptions_problem: str = ""
        self._subscriptions_shadow: bool = False
        self._subscriptions_as_of: datetime | None = None
        self._subscription_checks: dict[str, tuple[str, str, datetime]] = {}
        self._subscription_target: str | None = None
        self._runs: dict[str, tuple[str, RichRunProgress]] = {}
        self._download_timers: dict[str, ObservedProgressTimer] = {}
        self._tab: int = _Tab.SUBSCRIPTIONS
        self._selected: int = 0
        self._positions: dict[int, int] = {}
        self._offsets: dict[int, int] = {}
        self._follow_cursor: dict[int, bool] = {}
        self._anime: AnimeController | None = None
        self._anime_top: int = 0
        self._frame_press: bool = False
        self._connected: bool = False
        self._busy: bool = False
        self._notice: str = ""
        self._state_version: int = 0
        self._notice_version: int = -1
        self._notice_persistent: bool = False
        self._details: LibrarySet | None = None
        self._detail_selection: int = 0
        self._view_generation: int = 0
        self._history_open: bool = False
        self._history_items: tuple[HistoryEvent, ...] = ()
        self._history_query: str = ""
        self._history_problem: str = ""
        self._history_input: TextInput | None = None
        self._active_position: int = 0
        self._retry: RetryProposal | None = None
        self._manual_retry: RetryProposal | None = None
        self._cancelled: set[tuple[str, str]] = set()
        self._help: bool = False
        self._help_offset: int = 0
        self._log: LogTail | None = None
        self._log_shown: tuple[Text, ...] = ()
        self._log_lines: tuple[int, tuple[Text, ...], tuple[Text, ...]] = (0, (), ())
        self._log_top: int | None = None
        self._log_last: int = 0
        self._page: int = 1
        self._thread: threading.Thread = threading.Thread(target=self._watch, name="anishift-state", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Detach this panel without stopping resident work."""
        self._stop.set()
        with self._lock:
            self._close_window()
        self._mal.close()
        if self._anime is not None:
            self._anime.cancel()
        with self._lock:
            self._view_generation += 1
            self._close_log()
        session: ResidentSession | None = self._session
        if session is not None:
            session.close()

    def finished(self) -> bool:
        """Answer whether the resident announced its end and nothing on Lista still waits for the owner's eyes."""
        return self._finished and not self._mal.holding

    def take_open_request(self) -> Mapping[str, object] | None:
        """Consume a tray request on the panel's event loop."""
        with self._lock:
            requested: Mapping[str, object] | None = self._open_requested
            self._open_requested = None
            return requested

    def take_manual_retry(self) -> RetryProposal | None:
        """Transfer a confirmed local proposal to the existing Manual controller."""
        with self._lock:
            proposal: RetryProposal | None = self._manual_retry
            self._manual_retry = None
            return proposal

    def show_library(self, navigation: Mapping[str, object]) -> None:
        """Open Library and select an owner-validated set once its snapshot arrives."""
        with self._lock:
            if self._kept_by_form():
                return
            self._details = None
            self._history_open = False
            self._history_input = None
            self._retry = None
            self._switch_tab(_Tab.FILES)
            target: object = navigation.get("set_id")
            self._library_target = target if isinstance(target, str) else None
            self._library_notice = safe_text(navigation.get("notification_problem") or "")
            self._select_library_target(self._snapshot)
            self._follow_cursor[_Tab.FILES] = True
            self._work(lambda session: session.library(), success="")
        self._invalidate()

    def _select_library_target(self, payload: Mapping[str, object]) -> None:
        if self._library_target is None:
            return
        for title in self._all_titles(payload):
            ids: list[str] = [library_row_id(item) for item in title.sets]
            if self._library_target not in ids:
                continue
            self._library_title = title.key
            self._selected = ids.index(self._library_target)
            self._positions[_Tab.FILES] = self._selected
            self._follow_cursor[self._viewport()] = True
            self._library_target = None
            self._load_episodes((item.get("anilist_id") for item in title.sets), title.key)
            return

    def show_processing(self) -> None:
        """Select current processing after the user starts a run."""
        with self._lock:
            if self._kept_by_form():
                return
            self._view_generation += 1
            self._details = None
            self._history_open = False
            self._switch_tab(_Tab.PROGRESS)
        self._invalidate()

    def set_notice(self, message: str) -> None:
        """Show preparation or submission feedback without changing the selected view."""
        with self._lock:
            self._notify(message)
        self._invalidate()

    def _open_from_list(self, opening: Opening) -> None:
        with self._lock:
            anime: AnimeController | None = self._anime
            if self._stop.is_set() or self._tab != _Tab.LIST or anime is None:
                return
            subscribed: bool = any(item.get("anilist_id") == opening.anilist_id for item in self._subscriptions)
            if opening.subscribes and subscribed:
                self._mal.tell(f"{safe_text(opening.title)} · {_ALREADY_SUBSCRIBED}")
                return
            self._switch_tab(_Tab.ANIME)
            if opening.subscribes:
                anime.open_draft(opening.anilist_id, opening.title)
            else:
                anime.open_entry(opening.anilist_id, opening.watched)
        self._invalidate()

    def _return_to_list(self, notice: str) -> None:
        with self._lock:
            if self._stop.is_set() or self._tab != _Tab.ANIME:
                return
            self._switch_tab(_Tab.LIST)
            self._notify("")
            self._mal.tell(notice)
        self._invalidate()

    def _list_notice(self, notice: str) -> None:
        if notice:
            self._mal.tell(notice)
            self._invalidate()

    def _watch_episode(self, anilist_id: int, episode: int) -> None:
        self._mal.watch(anilist_id, episode, partial(self._tell_watched, self._tab))

    def _tell_watched(self, tab: int, answer: WatchedAnswer) -> None:
        with self._lock:
            shown: bool = self._tab == tab and not self._stop.is_set()
            if shown and tab == _Tab.FILES:
                self._notify(answer.sentence)
                self._notice_persistent = True
            elif shown and self._anime is not None:
                self._anime.note(answer.sentence)
            elif answer.failed:
                self._mal.tell(answer.sentence)
        self._invalidate()

    def _notify(self, message: str) -> None:
        self._notice = safe_text(message).rstrip(".")
        self._notice_version = self._state_version
        self._notice_persistent = False
        self._deletion_notice = False

    def _library_context(self) -> tuple[str, str] | None:
        if self._tab != _Tab.FILES:
            return None
        details: LibrarySet | None = self._details
        if details is not None:
            return details.set_id, str(self._selected)
        listed: list[str] = self._library_ids()
        return self._library_title or "", listed[self._selected] if self._selected < len(listed) else ""

    def handle_key(self, key: str) -> StateResult:  # noqa: PLR0911, PLR0912
        """Navigate the shared list or submit one explicit action."""
        with self._lock:
            if self._taken_by_window(key):
                return StateResult.CONTINUE
            if self._finished or key == _AUTOMATION_KEY:
                return self._key_after_end(key) if self._finished else self._action_key("o")
            logged: StateResult | None = None if self._log is None else self._log_key(key)
            if logged is not None:
                return logged
            self._forget_deletes(key)
            self._library_target = None
            if self._tab in {_Tab.FILES, _Tab.SUBSCRIPTIONS} and key in {
                *_MOVE_KEYS,
                *_TAB_KEYS,
                "escape",
                "backspace",
            }:
                self._view_generation += 1
                self._notify("")
            if self._history_input is not None:
                self._history_input_key(key)
                return StateResult.CONTINUE
            if self._library_input is not None:
                self._library_input_key(key)
                return StateResult.CONTINUE
            if self._retry is not None:
                return self._retry_key(key)
            if self._tab == _Tab.ANIME and self._anime is not None and not self._mal.editing:
                return self._anime_key(key)
            if self._help:
                return self._help_key(key)
            if self._shows_list and self._taken_by_list(key):
                self._invalidate()
                return StateResult.CONTINUE
            if key == "undo" and self._acts_on_rows():
                self._undo_now()
                self._invalidate()
                return StateResult.CONTINUE
            if self._details is not None:
                return self._details_key(key)
            if self._history_navigation(key):
                return StateResult.CONTINUE
            return self._list_key(key)

    def _taken_by_window(self, key: str) -> bool:
        form: ColumnForm | OrderForm[SeasonOrder] | None = self._window
        if key == _AUTOMATION_KEY:
            return False
        if form is None:
            return self._still_closes_window(key) or self._doubles_order_click() or self._opens_window(key.casefold())
        if key.startswith(_CLICKED_TAB):
            self._close_window()
            return False
        order: SeasonOrder | None = form.handle(key) if isinstance(form, OrderForm) else None
        if order is not None and self._anime is not None:
            self._anime.sort_season(order)
        if order is not None or key in _CLOSING_KEYS:
            self._close_window()
            self._window_closed = (key, time.monotonic())
            if key.startswith(ORDER_CLICK):
                self._order_clicked = time.monotonic()
        elif isinstance(form, ColumnForm):
            form.handle(key)
        self._invalidate()
        return True

    def _doubles_order_click(self) -> bool:
        return time.monotonic() - self._order_clicked < DOUBLE_CLICK_SECONDS

    def _opens_window(self, key: str) -> bool:
        if key == _COLUMNS_KEY:
            return self._open_columns()
        choice: ColumnChoice | None = self._column_choice() if key == ORDER_KEY and self._tab == _Tab.ANIME else None
        if choice is None or self._anime is None:
            return False
        self._window = self._anime.season_orders()
        self._invalidate()
        return self._window is not None

    def _column_choice(self) -> ColumnChoice | None:
        if self._finished or self._log is not None or self._help or self._mal.editing:
            return None
        if self._tab == _Tab.LIST:
            return self._mal.column_choice
        return self._anime.column_choice if self._tab == _Tab.ANIME and self._anime is not None else None

    def _open_columns(self) -> bool:
        choice: ColumnChoice | None = self._column_choice()
        if choice is None:
            return False
        self._mal.hush()
        if self._tab == _Tab.ANIME and self._anime is not None:
            self._anime.tell_season("")
        self._columns.reread()
        self._window = ColumnForm(choice, self._columns.names(choice))
        self._invalidate()
        return True

    def _still_closes_window(self, key: str) -> bool:
        closing, at = self._window_closed
        now: float = time.monotonic()
        held: bool = key == closing and now - at < HELD_KEY_S
        self._window_closed = (key, now) if held else ("", 0.0)
        return held

    def _close_window(self) -> None:
        form, self._window = self._window, None
        if not isinstance(form, ColumnForm) or not form.changed or self._columns.keep(form.choice, form.names):
            return
        if self._tab == _Tab.ANIME and self._anime is not None:
            self._anime.tell_season(_COLUMNS_UNSAVED)
        else:
            self._mal.tell(_COLUMNS_UNSAVED)

    def _forget_deletes(self, key: str) -> None:
        """End the run of Del presses at any other key, which also reads the notice of what stayed."""
        if key == "delete":
            return
        self._row_replaced = False
        self._delete_pressed = (0, 0.0)
        if self._tab in {_Tab.FILES, _Tab.PROGRESS}:
            self._deletes = DeleteRun()

    def _delete_misses(self) -> bool:
        """Answer whether this Del aimed at a row that has just left the list or the title from under the cursor."""
        view, pressed_at = self._delete_pressed
        now: float = time.monotonic()
        level: int = self._viewport()
        if self._tab == _Tab.FILES and now - pressed_at < HELD_KEY_S and view != level:
            self._delete_pressed = (view, now)
            self._notify(_LIST_REPLACED)
            self._notice_persistent = True
            self._show_standing(_LIST_REPLACED)
            return True
        self._delete_pressed = (level, now)
        replaced: bool = self._row_replaced
        self._row_replaced = False
        return replaced

    def _help_key(self, key: str) -> StateResult:
        if key in {"text:?", "escape", "backspace", "interrupt"}:
            self._help = False
        elif key in _TAB_KEYS:
            self._help = False
            return self._list_key(key)
        elif key.casefold() in {"text:o", "text:k", "text:l"}:
            return self._action_key(key.casefold().removeprefix("text:"))
        elif key in _MOVE_KEYS:
            self._help_offset = max(_shifted(self._help_offset, key, self._page), 0)
        self._invalidate()
        return StateResult.CONTINUE

    def _open_help(self) -> None:
        self._help = True
        self._help_offset = 0

    def _open_log(self) -> None:
        self._help = False
        self._log_top = None
        self._log_shown = ()
        self._log = LogTail(log_path(), self._invalidate)

    def _close_log(self) -> None:
        if self._log is not None:
            self._log.close()
        self._log = None

    def _log_key(self, key: str) -> StateResult | None:
        letter: str = key.casefold()
        if key in _TAB_KEYS:
            self._close_log()
            return None
        if letter in {"text:o", "text:k"}:
            return self._action_key(letter.removeprefix("text:"))
        if key in {"escape", "interrupt", "backspace"} or letter == "text:l":
            self._close_log()
        elif key in _MOVE_KEYS:
            self._scroll_log(_shifted(self._log_position(), key, self._page))
        self._invalidate()
        return StateResult.CONTINUE

    def _log_position(self) -> int:
        return self._log_last if self._log_top is None else self._log_top

    def _scroll_log(self, top: int) -> None:
        self._log_top = None if top >= self._log_last else max(top, 0)

    def _history_navigation(self, key: str) -> bool:
        if self._tab != _Tab.PROGRESS or not self._history_open:
            return False
        if key in {"escape", "interrupt", "backspace", "text:h", "text:H"}:
            self._history_open = False
            self._selected = self._active_position
            self._view_generation += 1
            self._invalidate()
            return True
        if key == "enter" or key.casefold() in {"text:p", "text:s", "text:/"}:
            self._history_key(key)
            return True
        return False

    def _list_key(self, key: str) -> StateResult:
        if key in {"escape", "interrupt", "backspace"} and self._library_title is not None:
            self._close_title()
        elif key in {"escape", "interrupt", "backspace"}:
            self._view_generation += 1
            return StateResult.HOME
        elif key in _TAB_KEYS:
            self._view_generation += 1
            self._details = None
            self._notify("")
            self._switch_tab(_tab_target(self._tab, key))
            if self._tab == _Tab.FILES:
                self._work(lambda session: session.library())
        elif key in _MOVE_KEYS:
            self._follow_cursor[self._viewport()] = True
            self._selected = _moved(self._selected, key, max(len(self._entries(120)), 1), self._page)
        elif key in {"space", "enter", "delete", "undo"} and self._tab == _Tab.SUBSCRIPTIONS:
            self._subscription_key(key)
        elif key == "enter" and self._tab == _Tab.FILES and self._library_title is None:
            self._open_title()
        elif key == "enter" and self._tab == _Tab.FILES:
            self._file_action("open")
        elif key in {"delete", "space"} and self._acts_on_rows():
            self._row_key(key)
        elif key.startswith("text:"):
            return self._action_key(key.removeprefix("text:").casefold())
        self._invalidate()
        return StateResult.CONTINUE

    def _acts_on_rows(self) -> bool:
        return self._tab == _Tab.FILES or (self._tab == _Tab.PROGRESS and not self._history_open)

    def _row_key(self, key: str) -> None:
        if key == "delete" and self._delete_misses():
            return
        if self._tab == _Tab.PROGRESS:
            self._processing_action(key)
        elif self._library_title is not None:
            self._file_action(key)
        elif key == "delete":
            self._delete_title()

    def _subscription_key(self, key: str) -> None:
        if key == "undo":
            self._work(lambda session: session.command("subscription_restore"), success="")
            return
        if key == "enter" and self._anime is not None and self._anime.replay_list_batch():
            self._notify("Sprawdzam wynik…")
            self._notice_persistent = True
            return
        row: Mapping[str, object] | None = self._selected_subscription()
        if key in {"text:/", "text:d"} or (key == "enter" and row is None):
            if self._anime is not None:
                self._switch_tab(_Tab.ANIME)
                self._anime.start_search()
            return
        if row is None:
            return
        if key == "enter":
            if not isinstance(row.get("anilist_id"), int):
                self._notify("Ta subskrypcja nie ma wpisu AniList · usuń ją i dodaj ponownie")
            elif self._anime is not None:
                self._switch_tab(_Tab.ANIME)
                self._anime.open_subscription(row)
            return
        self._subscription_command(command_kind(key, row), row)

    def _selected_subscription(self) -> Mapping[str, object] | None:
        if self._selected < len(self._subscriptions):
            return self._subscriptions[self._selected]
        return None

    def _subscription_command(self, kind: str, row: Mapping[str, object], number: int | None = None) -> None:
        identifier: str = str(row["subscription_id"])
        payload: dict[str, object] = {"subscription_id": identifier}
        if number is not None:
            self._work(lambda session: self._download_now(session, {**payload, "number": number}), success="")
            return
        if kind == "subscription_remove":
            removed: str = f"Usunięto {safe_text(row.get('title', ''))} · Ctrl+Z cofnij"
            self._work(lambda session: session.command(kind, payload), success=removed, persistent=True)
            return
        if kind == "subscription_check":
            self._subscription_checks[identifier] = shown_check(None, self._clock())
        done: str = _PAUSED_NOTICES.get(kind, "")
        success: str = f"{done} · {safe_text(row.get('title', ''))}" if done else ""
        self._work(
            lambda session: self._change_subscription(session, kind, payload, success),
            success=success,
            persistent=bool(success),
        )

    def _change_subscription(
        self, session: ResidentSession, kind: str, payload: Mapping[str, object], success: str
    ) -> None:
        session.command(kind, payload)
        if success and self._tab == _Tab.ANIME and self._anime is not None:
            self._anime.refused(success)

    def _download_now(self, session: ResidentSession, payload: Mapping[str, object]) -> None:
        try:
            session.command("subscription_check", payload)
        except ControlError as error:
            if error.reason != "target_not_waiting" or self._anime is None:
                raise
            self._anime.refused(refusal_text(error))

    def _play(self, session: ResidentSession, anime: AnimeController, set_id: str) -> None:
        try:
            _open_episode(session, set_id)
        except (AniShiftError, ControlError, OSError, ValueError) as error:
            anime.refused(refusal_text(error))

    def _show_subscription_list(self, subscription_id: str | None, notice: str) -> None:
        with self._lock:
            if self._stop.is_set() or self._kept_by_form():
                return
            self._switch_tab(_Tab.SUBSCRIPTIONS)
            self._subscription_target = subscription_id
            self._select_subscription_target()
            if notice:
                self._notify(notice)
                self._notice_persistent = True
        self._invalidate()

    def _subscription_notice(self, notice: str) -> None:
        with self._lock:
            if self._stop.is_set() or self._tab != _Tab.SUBSCRIPTIONS:
                return
            self._notify(notice)
            self._notice_persistent = bool(notice)
        self._invalidate()

    def _select_subscription_target(self) -> None:
        position: int | None = next(
            (
                index
                for index, item in enumerate(self._subscriptions)
                if item.get("subscription_id") == self._subscription_target
            ),
            None,
        )
        if position is None:
            return
        self._subscription_target = None
        self._positions[_Tab.SUBSCRIPTIONS] = position
        if self._tab == _Tab.SUBSCRIPTIONS:
            self._selected = position

    def _details_key(self, key: str) -> StateResult:
        details: LibrarySet | None = self._details
        letter: str = key.removeprefix("text:").casefold() if key.startswith("text:") else ""
        if key in {"escape", "interrupt", "backspace", "text:?", *_TAB_KEYS}:
            self._view_generation += 1
            self._details = None
            self._selected = self._detail_selection
            if key in _TAB_KEYS:
                return self._list_key(key)
        elif letter in {"o", "m", "u", "k", "l"}:
            return self._action_key(letter)
        elif key == "delete" and details is not None and not self._delete_misses():
            self._details = None
            self._selected = self._detail_selection
            self._delete_sets((details.set_id,))
        elif key == "enter" or letter == "f":
            self._open_detail_file(reveal=key != "enter")
        elif key in _MOVE_KEYS:
            self._follow_cursor[self._viewport()] = True
            self._selected = _moved(self._selected, key, max(len(self._entries(120)), 1), self._page)
        self._invalidate()
        return StateResult.CONTINUE

    def _open_detail_file(self, *, reveal: bool) -> None:
        details: LibrarySet | None = self._details
        chosen: LibraryFile | None = None if details is None else detail_file(details, self._selected)
        if details is None or chosen is None:
            self._notify("Wybierz wiersz pliku")
            self._notice_persistent = True
            return
        identity: LibraryFileIdentity | None = chosen.identity
        if identity is None:
            self._notify("Wybrany plik jest niedostępny")
            self._notice_persistent = True
            return
        generation: int = self._view_generation

        def action(session: ResidentSession) -> None:
            path: Path = session.library_file(details.set_id, identity)
            with self._lock:
                if generation != self._view_generation or self._stop.is_set():
                    return
            _open_path(path, show_folder=reveal)

        self._work(action, success="")

    def attach_anime(self, controller: AnimeController) -> None:
        """Reuse the session's one search controller inside the Anime tab."""
        with self._lock:
            self._anime = controller
            controller.refresh_provider_locks(rows(self._snapshot.get("provider_locks")))
            controller.link_subscriptions(self._show_subscription_list, self._subscription_notice)
            controller.link_list(
                self._return_to_list,
                self._list_notice,
                self._mal.known,
                self._mal.read_known,
                self._mal.found_notice,
            )

            controller.refresh_subscriptions(self._subscriptions, paused=self._automation_paused())

    def _key_after_end(self, key: str) -> StateResult:
        if self._shows_list:
            self._taken_by_list(key)
        else:
            self._mal.hush()
        self._invalidate()
        return StateResult.CONTINUE

    @property
    def _shows_list(self) -> bool:
        return self._tab == _Tab.LIST or self._mal.editing

    def _taken_by_list(self, key: str) -> bool:
        if self._mal.editing and key.startswith(_CLICKED_TAB):
            return self._kept_by_form()
        if self._mal.choosing_order and key.startswith(_CLICKED_TAB):
            self._mal.close_orders()
            return False
        return self._mal.handle(key)

    def _kept_by_form(self) -> bool:
        kept: bool = not self._mal.leave_form()
        if kept:
            self._invalidate()
        return kept

    def suspend(self) -> bool:
        """Hide the panel without its pending navigation and answer whether no unsaved change on Lista keeps it."""
        with self._lock:
            if self._kept_by_form():
                return False
            self._close_window()
            self._library_target = None
            self._close_log()
            self._mal.leave()
            if self._anime is not None:
                self._anime.cancel()
            return True

    def _switch_tab(self, tab: int) -> None:
        self._close_window()
        self._library_target = None
        self._library_title = None
        self._library_input = None
        self._marks.clear()
        self._help = False
        self._close_log()
        self._view_generation += 1
        if self._tab == _Tab.ANIME and self._anime is not None:
            if self._anime.nested:
                self._anime.leave_subscriptions()
            self._anime.cancel()
        self._mal.leave()
        self._positions[self._tab] = self._selected
        self._tab = tab
        if tab == _Tab.LIST:
            self._mal.enter()
        self._selected = self._positions.get(tab, 0)
        if tab == _Tab.ANIME and self._anime is not None:
            self._anime.reread_episode_states()
        if tab == _Tab.PROGRESS:
            self._load_processing_episodes()
        self._show_standing()

    def _viewport(self) -> int:
        if self._details is not None:
            return len(_TABS) + 1
        if self._tab == _Tab.FILES and self._library_title is not None:
            return len(_TABS) + 2
        return self._tab

    def mouse(self, event: MouseEvent) -> Click | None:
        """Forward Anime body cells and a right press after an Anime press; ``None`` leaves the event to the frame."""
        with self._lock:
            if event.event_type is MouseEventType.MOUSE_DOWN and not is_right_press(event):
                self._frame_press = self._anime is None or not self._anime.covers(event.position.y - self._anime_top)
            over: bool = self._frame_press or self._log is not None or self._mal.editing or self._window is not None
            if self._tab != _Tab.ANIME or self._anime is None or over:
                return None
            click: Click = self._anime.mouse(
                MouseEvent(
                    Point(event.position.x, event.position.y - self._anime_top),
                    event.event_type,
                    event.button,
                    event.modifiers,
                )
            )
            if click.kind is not ClickKind.NONE:
                self._mal.call_off()
        self._invalidate()
        return click

    def view_key(self) -> tuple[object, ...]:
        """Identify the painted tab and list, so a selection never outlives them."""
        with self._lock:
            return (
                self._shown_tab(),
                self._viewport(),
                self._history_open,
                self._retry is not None,
                self._log is not None,
                self._window is not None,
                self._help,
                *(self._mal.view_key() if self._shows_list else ()),
            )

    @property
    def open_field(self) -> TextInput | None:
        """Return the field the owner types into in the shown view."""
        with self._lock:
            if self._finished or self._log is not None or self._help or self._window is not None:
                return None
            searched: TextInput | None = self._history_input or self._library_input
            if searched is not None:
                return searched
            if self._shows_list:
                return self._mal.input
            return self._anime.open_field if self._tab == _Tab.ANIME and self._anime is not None else None

    def place(self, index: int, anchor: int | None = None) -> None:
        """Focus the clicked text field and put its cursor before a clicked character, selecting from ``anchor``."""
        with self._lock:
            if self._tab == _Tab.ANIME and self._anime is not None:
                self._anime.place(index, anchor)
            elif self._history_input is not None:
                self._history_input.place(index, anchor)
            elif self._library_input is not None:
                self._library_input.place(index, anchor)
            elif self._tab == _Tab.LIST:
                self._mal.place(index, anchor)
        self._invalidate()

    def select(self, index: int) -> bool:
        """Move the cursor to a clicked row without running its action and report whether it stands there."""
        with self._lock:
            if self._log is not None or self._window is not None or self._doubles_order_click():
                return False
            if self._shows_list:
                if self._help or not self._mal.select(index):
                    return False
                self._invalidate()
                return True
            if self._tab == _Tab.ANIME:
                self._mal.call_off()
                return self._anime is not None and self._anime.points_at(index)
            if self._retry is not None or self._help or not 0 <= index < len(self._entries(120)):
                return False
            if index != self._selected and self._tab in {_Tab.FILES, _Tab.SUBSCRIPTIONS}:
                self._view_generation += 1
                self._notify("")
            self._library_target = None
            self._selected = index
            self._follow_cursor[self._viewport()] = False
        self._invalidate()
        return True

    def scroll(self, direction: int) -> None:
        """Move the visible list without changing its selected identity."""
        with self._lock:
            if self._window is not None:
                return
            viewport: int = self._viewport()
            if self._log is not None:
                self._scroll_log(self._log_position() + direction * 3)
                self._invalidate()
                return
            if self._tab == _Tab.ANIME and not self._mal.editing:
                if self._anime is not None:
                    self._anime.scroll(direction)
                self._invalidate()
                return
            if self._help:
                self._help_offset = max(self._help_offset + direction * 3, 0)
                self._invalidate()
                return
            if self._shows_list:
                self._mal.scroll(direction)
                self._invalidate()
                return
            self._offsets[viewport] = max(self._offsets.get(viewport, 0) + direction * 3, 0)
            self._follow_cursor[viewport] = False
        self._invalidate()

    def _anime_key(self, key: str) -> StateResult:
        anime: AnimeController | None = self._anime
        if anime is None:
            return StateResult.CONTINUE
        if key in _TAB_KEYS and (key not in {"left", "right"} or not anime.takes_arrows):
            self._switch_tab(_tab_target(self._shown_tab(), key))
            self._invalidate()
            return StateResult.CONTINUE
        if key.casefold() in {"text:o", "text:k", "text:l"} and anime.open_field is None:
            self._mal.call_off()
            return self._action_key(key.casefold().removeprefix("text:"))
        found: tuple[int | None, str] | None = anime.chosen_title()
        if found is not None and self._mal.handle_found(key, *found):
            self._invalidate()
            return StateResult.CONTINUE
        result: AnimeResult = anime.handle_key(key)
        command: tuple[str, Mapping[str, object], int | None] | None = anime.take_subscription_command()
        playback: str | None = anime.take_playback()
        watched: tuple[int, int] | None = anime.take_watched()
        retry: str | None = anime.take_retry()
        if retry is not None:
            self.show_processing()
            materials: list[Mapping[str, object]] = self._processing_rows()
            row: int | None = next((index for index, item in enumerate(materials) if failed_group(item) == retry), None)
            self._selected = self._selected if row is None else row
            self._follow_cursor[_Tab.PROGRESS] = True
            self._retry_now(retry, "Materiał" if row is None else self._material_label(materials[row]))
        if result is AnimeResult.HOME:
            return StateResult.HOME
        if result is AnimeResult.SUBSCRIPTIONS:
            self._switch_tab(_Tab.SUBSCRIPTIONS)
            self._notify("")
        if result is AnimeResult.LIST:
            self._switch_tab(_Tab.LIST)
            self._notify("")
        if watched is not None:
            self._watch_episode(*watched)
        if command is not None:
            self._subscription_command(*command)
        if playback is not None:
            self._work(lambda session: self._play(session, anime, playback), success="")
        self._invalidate()
        return StateResult.CONTINUE

    def _action_key(self, key: str) -> StateResult:
        navigation: dict[str, StateResult] = {
            "u": StateResult.SETTINGS,
            "m": StateResult.MANUAL,
        }
        if key in navigation:
            self._view_generation += 1
            return navigation[key]
        if key == "k":
            return StateResult.COVERS
        if key == "h" and self._tab == _Tab.PROGRESS:
            self._active_position = self._selected
            self._selected = 0
            self._history_open = True
            self._load_history()
        elif key == "o":
            self._command("set_auto", {"enabled": not self._snapshot.get("auto_enabled", False)})
        elif key == "?":
            self._open_help()
        elif key == "l":
            self._open_log()
        elif self._tab == _Tab.SUBSCRIPTIONS and key in {"/", "d", "f", "r", "w", "x"}:
            self._subscription_key(f"text:{key}")
        elif self._tab == _Tab.PROGRESS and not self._history_open:
            self._processing_action(key)
        elif self._tab == _Tab.FILES and key == "/" and self._library_title is None:
            self._library_input = TextInput(self._library_query)
        elif self._tab == _Tab.FILES:
            self._file_action(key)
        self._invalidate()
        return StateResult.CONTINUE

    def _processing_action(self, key: str) -> None:
        item: Mapping[str, object] | None = self._selected_material()
        if item is None:
            return
        if key in {"space", "a"}:
            self._mark(self._processing_row_ids(), every=key == "a")
        elif key == "delete":
            self._remove_materials(self._chosen_materials())
        elif key == "p":
            self._retry_materials(self._chosen_materials())
        elif key == "w" and (toggle := pause_toggle(item)) is not None:
            self._command("transfer", {"info_hash": str(item["info_hash"]), "action": toggle[0]})

    def _mark(self, listed: list[str], *, every: bool) -> None:
        if every:
            self._marks = set() if self._marks.issuperset(listed) else set(listed)
        else:
            self._marks.symmetric_difference_update({listed[self._selected]})

    def _chosen_materials(self) -> list[Mapping[str, object]]:
        """Return the marked processing rows, or the row under the cursor without a marked one."""
        materials: list[Mapping[str, object]] = self._processing_rows()
        marked: list[Mapping[str, object]] = [
            item for item, identity in zip(materials, row_ids(materials), strict=True) if identity in self._marks
        ]
        return marked or materials[self._selected : self._selected + 1]

    def _remove_materials(self, chosen: list[Mapping[str, object]]) -> None:
        set_ids: tuple[str, ...] = tuple(
            dict.fromkeys(set_id for item in chosen if (set_id := deletable_set(item)) is not None)
        )
        targets: tuple[tuple[str, str], ...] = tuple(
            dict.fromkeys(
                target for item in chosen if deletable_set(item) is None and (target := cancel_target(item)) is not None
            )
        )
        self._deletes.again(removal_id(item) for item in chosen)
        for item in chosen:
            if deletable_set(item) is None and cancel_target(item) is None:
                self._deletes.refuse((removal_id(item),), delete_refusal(item))
        if not set_ids and not targets:
            self._show_standing()
            return
        listed: list[Mapping[str, object]] = self._processing_rows()
        cancelled: dict[tuple[str, str], tuple[str, ...]] = {
            target: tuple(removal_id(item) for item in listed if cancel_target(item) == target) for target in targets
        }
        batch: str = uuid4().hex
        self._removals[batch] = Removal(single=len(set_ids) + sum(map(len, cancelled.values())) == 1)
        if set_ids:
            self._delete_now(set_ids, batch)
        if targets:
            self._cancel_now(targets, batch, cancelled)

    def _retry_materials(self, chosen: list[Mapping[str, object]]) -> None:
        jobs: list[tuple[str, Callable[[ResidentSession], object]]] = []
        for item in chosen:
            group: str | None = failed_group(item)
            admission: str | None = failed_order(item)
            if group is not None:
                jobs.append((self._material_label(item), partial(_retry_group, group_id=group)))
            elif admission is not None:
                jobs.append((self._material_label(item), partial(_order_again, admission_id=admission)))
        self._marks.clear()
        if not jobs:
            self._notify("Nie ma tu czego ponawiać")
            self._notice_persistent = True
            return
        name: str = (
            jobs[0][0] if len(jobs) == 1 else f"{len(jobs)} {plural(len(jobs), 'pozycję', 'pozycje', 'pozycji')}"
        )
        self._work(
            lambda session: _perform_all(session, [job for _name, job in jobs]),
            success=f"Ponawiam · {name}",
            persistent=True,
        )

    def _selected_material(self) -> Mapping[str, object] | None:
        materials: list[Mapping[str, object]] = self._processing_rows()
        return materials[self._selected] if self._selected < len(materials) else None

    def _load_history(self) -> None:
        generation: int = self._view_generation
        query: str = self._history_query

        def load(session: ResidentSession) -> None:
            items: tuple[HistoryEvent, ...] | None = None
            problem: str = ""
            try:
                items = session.history(query)
            except ControlError as error:
                if error.reason not in HISTORY_PROBLEMS:
                    raise
                problem = HISTORY_PROBLEMS[error.reason]
            with self._lock:
                if generation != self._view_generation or not self._history_open or self._stop.is_set():
                    return
                self._history_problem = problem
                if items is None:
                    return
                selected: str | None = (
                    self._history_items[self._selected].material_id
                    if self._selected < len(self._history_items)
                    else None
                )
                self._history_items = items
                self._selected = next((index for index, item in enumerate(items) if item.material_id == selected), 0)

        self._work(load, success="")

    def _history_key(self, key: str) -> None:
        if key.casefold() in {"text:s", "text:/"}:
            self._history_input = TextInput(self._history_query)
        elif self._selected < len(self._history_items):
            identifier: str = self._history_items[self._selected].material_id
            if key == "enter":
                self._work(lambda session: _open_episode(session, identifier), success="")
            else:
                self._prepare_retry(lambda session: session.retry_proposal(identifier))
        self._invalidate()

    def _history_input_key(self, key: str) -> None:
        editor: TextInput | None = self._history_input
        if editor is None:
            return
        if editor.handle(key):
            self._invalidate()
            return
        if key == "enter":
            if self._busy:
                self._notify("Poprzednia czynność jeszcze trwa; zatwierdź wyszukiwanie po jej zakończeniu")
                self._invalidate()
                return
            self._history_query = editor.text
            self._history_input = None
            self._load_history()
        elif key in {"escape", "interrupt"}:
            self._history_input = None
        self._invalidate()

    def _retry_now(self, group_id: str, name: str) -> None:
        self._work(partial(_retry_group, group_id=group_id), success=f"Ponawiam · {name}", persistent=True)

    def _prepare_retry(self, prepare: Callable[[ResidentSession], RetryProposal]) -> None:
        generation: int = self._view_generation

        def load(session: ResidentSession) -> None:
            proposal: RetryProposal = prepare(session)
            with self._lock:
                if generation == self._view_generation and not self._stop.is_set():
                    self._retry = proposal
                    self._help = False

        self._work(load, success="")

    def _retry_key(self, key: str) -> StateResult:
        proposal: RetryProposal | None = self._retry
        if proposal is None:
            return StateResult.CONTINUE
        if key in {"escape", "interrupt", "backspace"}:
            self._retry = None
        elif key == "enter" and proposal.action in {"manual", "resume"}:
            self._manual_retry = proposal
            self._retry = None
            return StateResult.MANUAL
        elif key == "enter":
            self._retry = None
            self._work(lambda session: _execute_retry(session, proposal))
        self._invalidate()
        return StateResult.CONTINUE

    def _file_action(self, key: str) -> None:
        episodes: list[Mapping[str, object]] = self._episodes()
        if key not in {"open", "e", "f", "d", "delete", "space", "a"} or self._selected >= len(episodes):
            return
        if key == "e":
            self._mark_watched(episodes)
            return
        set_id: str = library_row_id(episodes[self._selected])
        listed: list[str] = [library_row_id(item) for item in episodes]
        if key == "delete":
            self._delete_sets(tuple(item for item in listed if item in self._marks) or (set_id,))
        elif key in {"space", "a"}:
            self._mark(listed, every=key == "a")
        if key in {"delete", "space", "a"}:
            return
        if key == "d":
            generation: int = self._view_generation
            if self._connected and not self._busy:
                self._work(lambda session: self._show_details(session, set_id, generation))
            return
        self._work(lambda session: _open_episode(session, set_id, show_folder=key == "f"))

    def _mark_watched(self, episodes: list[Mapping[str, object]]) -> None:
        marked: list[Mapping[str, object]] = [item for item in episodes if library_row_id(item) in self._marks]
        watched: tuple[int, int] | None = watched_episode(marked or [episodes[self._selected]])
        self._notify(_NO_ENTRY_EPISODE if watched is None else MARKING_WATCHED)
        self._notice_persistent = True
        if watched is not None:
            self._watch_episode(*watched)

    def _library(self, snapshot: Mapping[str, object] | None = None) -> list[Mapping[str, object]]:
        current: Mapping[str, object] = self._snapshot if snapshot is None else snapshot
        return library_rows(current, self._hidden, self._restoring_sets(current))

    def _restoring_sets(self, snapshot: Mapping[str, object]) -> list[Mapping[str, object]]:
        return [
            {**self._known_sets.get(library_row_id(item), {}), **item}
            for item in restoring_rows(snapshot, self._restoring, unrecorded=False)
        ]

    def _all_titles(self, snapshot: Mapping[str, object] | None = None) -> list[LibraryTitle]:
        current: Mapping[str, object] = self._snapshot if snapshot is None else snapshot
        return library_titles(current, self._hidden, self._restoring_sets(current))

    def _titles(self, snapshot: Mapping[str, object] | None = None) -> list[LibraryTitle]:
        current: Mapping[str, object] = self._snapshot if snapshot is None else snapshot
        query: str = self._library_query if self._library_input is None else self._library_input.text
        return library_titles(current, self._hidden, self._restoring_sets(current), query)

    def _open_title_view(self, snapshot: Mapping[str, object] | None = None) -> LibraryTitle | None:
        if self._library_title is None:
            return None
        return next((item for item in self._all_titles(snapshot) if item.key == self._library_title), None)

    def _episodes(self, snapshot: Mapping[str, object] | None = None) -> list[Mapping[str, object]]:
        title: LibraryTitle | None = self._open_title_view(snapshot)
        return [] if title is None else list(title.sets)

    def _library_ids(self, snapshot: Mapping[str, object] | None = None) -> list[str]:
        if self._library_title is not None:
            return [library_row_id(item) for item in self._episodes(snapshot)]
        return [item.key for item in self._titles(snapshot)]

    def _open_title(self) -> None:
        titles: list[LibraryTitle] = self._titles()
        if self._selected >= len(titles):
            return
        title: LibraryTitle = titles[self._selected]
        self._view_generation += 1
        self._marks.clear()
        self._library_title = title.key
        self._selected = 0
        self._offsets[self._viewport()] = 0
        self._follow_cursor[self._viewport()] = True
        self._load_episodes((item.get("anilist_id") for item in title.sets), title.key)

    def _close_title(self) -> None:
        key: str | None = self._library_title
        self._view_generation += 1
        self._marks.clear()
        self._library_title = None
        keys: list[str] = [item.key for item in self._titles()]
        self._selected = keys.index(key) if key in keys else min(self._selected, max(len(keys) - 1, 0))
        self._follow_cursor[self._viewport()] = True

    def _settle_title(self) -> None:
        if self._library_title is not None and self._details is None and self._open_title_view() is None:
            self._close_title()

    def _load_episodes(self, anilist_ids: Iterable[object], key: str | None = None) -> None:
        wanted: list[int] = sorted(
            {item for item in anilist_ids if isinstance(item, int) and item not in self._episode_info}
        )
        if not wanted:
            return
        threading.Thread(
            target=self._read_episodes, args=(key, wanted), name="anishift-library-episodes", daemon=True
        ).start()

    def _read_episodes(self, key: str | None, anilist_ids: list[int]) -> None:
        session: ResidentSession | None = None
        found: dict[int, dict[int, tuple[str | None, datetime | None]]] = {}
        try:
            session = self._parent.new_session()
            for anilist_id in anilist_ids:
                listed: dict[int, tuple[str | None, datetime | None]] | None = _listed_episodes(session, anilist_id)
                if listed is not None:
                    found[anilist_id] = listed
        except AniShiftError, ControlError, OSError, ValueError, TypeError:
            found = {}
        finally:
            if session is not None:
                session.close()
        with self._lock:
            if (key is not None and self._library_title != key) or self._stop.is_set():
                return
            self._episode_info.update(found)
        self._invalidate()

    def _library_input_key(self, key: str) -> None:
        editor: TextInput | None = self._library_input
        if editor is None:
            return
        if editor.handle(key):
            self._selected = 0
        elif key == "enter":
            self._library_query = editor.text
            self._library_input = None
        elif key in {"escape", "interrupt"}:
            self._library_query = ""
            self._library_input = None
            self._selected = 0
        self._invalidate()

    def _deletable_ids(self) -> list[str]:
        if self._tab == _Tab.PROGRESS:
            return self._processing_row_ids()
        return self._library_ids()

    def _delete_title(self) -> None:
        titles: list[LibraryTitle] = self._titles()
        if self._selected >= len(titles):
            return
        set_ids: tuple[str, ...] = tuple(
            library_row_id(item) for item in titles[self._selected].sets if not item.get("restoring")
        )
        if set_ids:
            self._delete_sets(set_ids)

    def _delete_sets(self, set_ids: tuple[str, ...]) -> None:
        batch: str = uuid4().hex
        self._removals[batch] = Removal(single=len(set_ids) == 1)
        self._delete_now(set_ids, batch)

    def _delete_now(self, set_ids: tuple[str, ...], batch: str) -> None:
        self._hidden.update(dict.fromkeys(set_ids, ""))
        self._deletes.again(set_ids)
        self._marks.clear()
        self._selected = min(self._selected, max(len(self._deletable_ids()) - 1, 0))
        self._settle_title()
        self._notify("")
        self._show_standing()
        threading.Thread(
            target=self._delete_hidden, args=(set_ids, batch), name="anishift-library-delete", daemon=True
        ).start()

    def _show_standing(self, before: str = "") -> None:
        """Name what Del left since the last other key, after the notice it would otherwise replace."""
        standing: str = self._deletes.standing()
        if standing and self._tab in {_Tab.FILES, _Tab.PROGRESS}:
            self._notify(joined(before, standing))
            self._notice_persistent = True
            self._deletion_notice = True

    def _delete_hidden(self, set_ids: tuple[str, ...], batch: str) -> None:
        session: ResidentSession | None = None
        pending: list[str] = list(set_ids)
        deleted: int = 0
        broken: str = REMOVAL_BROKEN
        try:
            session = self._parent.new_session()
            while pending:
                operation, problem = _recycle(session, pending[0], batch)
                self._settle_deletion(pending.pop(0), operation, problem)
                deleted += bool(operation)
        except (AniShiftError, ControlError, OSError, ValueError, TypeError) as error:
            broken = refusal_text(error)
        finally:
            if session is not None:
                session.close()
            for set_id in pending:
                self._settle_deletion(set_id, "", broken)
        with self._lock:
            self._removals[batch].deleted += deleted
            self._show_removal(batch, (_Tab.FILES, _Tab.PROGRESS))
        self._invalidate()

    def _show_removal(self, batch: str, tabs: tuple[int, ...]) -> None:
        removal: Removal = self._removals[batch]
        if self._stop.is_set():
            return
        if self._tab not in tabs:
            self._show_standing()
            return
        self._notify(self._deletes.notice(removal))
        self._notice_persistent = True
        self._deletion_notice = removal.deleted > 0 or bool(self._deletes.standing())

    def _settle_deletion(self, set_id: str, operation: str, problem: str) -> None:
        with self._lock:
            if operation:
                self._deletes.delete(set_id)
            else:
                self._deletes.refuse((set_id,), problem)
            listing: bool = (
                self._tab in {_Tab.FILES, _Tab.PROGRESS} and self._details is None and not self._history_open
            )
            old: list[str] = self._deletable_ids()
            if operation:
                self._hidden[set_id] = operation
                self._deletions.add(operation)
                self._note_stopped(self._snapshot)
            else:
                self._hidden.pop(set_id, None)
            self._hidden = unsettled_deletions(self._snapshot, self._hidden)
            if listing:
                self._selected = _kept(old, self._deletable_ids(), self._selected)
                self._settle_title()
        self._invalidate()

    def _note_stopped(self, snapshot: Mapping[str, object]) -> bool:
        self._deletions, stopped = stopped_deletions(snapshot, self._deletions)
        self._deletes.stopped.extend(stopped)
        return bool(stopped)

    def _note_ready(self, snapshot: Mapping[str, object]) -> bool:
        """Take back the cancellations of episodes whose files had already reached the workspace."""
        listed: dict[str, bool] = {
            str(item["admission_id"]): bool(item.get("handed_off"))
            for item in rows(snapshot.get("materials"))
            if item.get("admission_id") in self._ended
        }
        ready: list[str] = [row for row, handed_off in listed.items() if handed_off]
        self._ended = {row: target for row, target in self._ended.items() if listed.get(row) is False}
        self._deletes.refuse(ready, ALREADY_READY)
        return bool(ready)

    def _cancel_now(
        self,
        targets: tuple[tuple[str, str], ...],
        batch: str,
        rows: Mapping[tuple[str, str], tuple[str, ...]],
    ) -> None:
        self._cancelled.update(targets)
        self._ended.update(
            (row, target) for target, covered in rows.items() if target[0] == "info_hash" for row in covered
        )
        self._marks.clear()
        self._selected = min(self._selected, max(len(self._processing_rows()) - 1, 0))
        self._notify("")
        self._show_standing()
        self._cancelling += 1
        threading.Thread(
            target=self._cancel_hidden, args=(targets, batch, rows), name="anishift-processing-cancel", daemon=True
        ).start()

    def _cancel_hidden(
        self,
        targets: tuple[tuple[str, str], ...],
        batch: str,
        rows: Mapping[tuple[str, str], tuple[str, ...]],
    ) -> None:
        session: ResidentSession | None = None
        pending: list[tuple[str, str]] = list(targets)
        broken: str = REMOVAL_BROKEN
        try:
            session = self._parent.new_session()
            while pending:
                problem: str = _cancelled_problem(session, pending[0], batch)
                self._settle_cancel(pending.pop(0), problem, batch, rows)
        except (AniShiftError, ControlError, OSError, ValueError, TypeError) as error:
            broken = refusal_text(error)
        finally:
            if session is not None:
                session.close()
            for target in pending:
                self._settle_cancel(target, broken, batch, rows)
        with self._lock:
            self._cancelling -= 1
            self._show_removal(batch, (_Tab.PROGRESS,))
        self._invalidate()

    def _settle_cancel(
        self,
        target: tuple[str, str],
        problem: str,
        batch: str,
        rows: Mapping[tuple[str, str], tuple[str, ...]],
    ) -> None:
        with self._lock:
            if not problem:
                self._removals[batch].cancelled += len(rows[target])
                self._deletes.cancel(rows[target])
                return
            self._deletes.refuse(rows[target], problem)
            self._ended = {row: ended for row, ended in self._ended.items() if ended != target}
            old: list[str] = self._processing_row_ids()
            self._cancelled.discard(target)
            if self._tab == _Tab.PROGRESS and not self._history_open:
                self._selected = _kept(old, self._processing_row_ids(), self._selected)
        self._invalidate()

    def _unsettled_cancels(self, snapshot: Mapping[str, object]) -> set[tuple[str, str]]:
        listed: set[tuple[str, str] | None] = {
            cancel_target(item)
            for item in processing_rows(
                snapshot, self._runs, self._hidden, restoring_rows(snapshot, self._restoring, unrecorded=True)
            )
        }
        return {target for target in self._cancelled if target in listed}

    def _undo_now(self) -> None:
        waits: str = UNDO_WAITS if self._cancelling or "" in self._hidden.values() else ""
        if self._undoing:
            waits = _UNDO_RUNS
        if waits:
            self._notify(waits)
            self._notice_persistent = True
            return
        processing: bool = self._tab == _Tab.PROGRESS
        set_ids: tuple[str, ...] = ()
        for target in undo_targets(self._snapshot, processing=processing):
            set_ids = (*set_ids, str(target["set_id"]))
            self._restoring[str(target["set_id"])] = PendingRestore(str(target["operation_id"]))
        self._undoing = True
        self._notify("")
        threading.Thread(
            target=self._undo_shown, args=(set_ids, processing), name="anishift-library-undo", daemon=True
        ).start()

    def _undo_shown(self, set_ids: tuple[str, ...], processing: bool) -> None:
        session: ResidentSession | None = None
        undone: UndoneRemoval = UndoneRemoval()
        notice: str = ""
        try:
            session = self._parent.new_session()
            undone = session.undo_removal(processing=processing)
            _perform_all(session, [partial(_retry_group, group_id=item) for item in undone.retry_groups])
            notice = _undone_notice(undone)
        except (AniShiftError, ControlError, OSError, ValueError, TypeError) as error:
            running: bool = isinstance(error, ControlError) and error.reason == "library_deleting"
            notice = UNDO_WAITS if running else refusal_text(error)
        finally:
            if session is not None:
                session.close()
        with self._lock:
            self._undoing = False
            for set_id in set_ids:
                self._restoring.pop(set_id, None)
            for item in batch_deletions(self._snapshot, undone.operation_id) if undone.operation_id else ():
                self._restoring[str(item["set_id"])] = PendingRestore(str(item["operation_id"]), answered=True)
            if self._tab in {_Tab.FILES, _Tab.PROGRESS} and not self._stop.is_set():
                self._notify(notice)
                self._notice_persistent = bool(notice)
        self._invalidate()

    def _show_details(self, session: ResidentSession, set_id: str, generation: int) -> None:
        details: LibrarySet = session.library_details(set_id)
        with self._lock:
            if self._tab != _Tab.FILES or generation != self._view_generation or self._stop.is_set():
                return
            self._detail_selection = self._selected
            self._selected = 0
            self._follow_cursor[len(_TABS) + 1] = True
            self._details = details
            self._help = False

    def _command(self, kind: str, payload: Mapping[str, object] | None = None) -> None:
        self._work(lambda session: session.command(kind, payload))

    def _work(
        self,
        action: Callable[[ResidentSession], object],
        *,
        success: str = "Polecenie przyjęte",
        persistent: bool = False,
    ) -> None:
        if self._busy:
            if self._tab != _Tab.FILES:
                self._notify("Poprzednia czynność jeszcze trwa; możesz przejść do ustawień")
            return
        self._busy = True
        self._notify("" if self._tab == _Tab.FILES else "Wykonywanie polecenia…")
        threading.Thread(
            target=self._perform,
            args=(action, success, self._view_generation),
            kwargs={"persistent": persistent},
            name="anishift-state-action",
            daemon=True,
        ).start()

    def _perform(
        self,
        action: Callable[[ResidentSession], object],
        success: str = "Polecenie przyjęte",
        generation: int | None = None,
        *,
        persistent: bool = False,
    ) -> None:
        session: ResidentSession | None = None
        context: tuple[str, str] | None = None
        try:
            with self._lock:
                if generation is None:
                    generation = self._view_generation
                context = self._library_context()
            session = self._parent.new_session()
            action(session)
            with self._lock:
                if (
                    generation == self._view_generation
                    and context == self._library_context()
                    and not self._deletion_notice
                ):
                    self._notify("" if self._tab == _Tab.FILES else success)
                    self._notice_persistent = persistent
        except (AniShiftError, ControlError, OSError, ValueError) as error:
            with self._lock:
                if generation == self._view_generation and context == self._library_context():
                    self._notify(refusal_text(error))
                    self._notice_persistent = self._tab == _Tab.FILES
        finally:
            if session is not None:
                session.close()
            with self._lock:
                self._busy = False
            self._invalidate()

    def _watch(self) -> None:
        while not self._stop.is_set():
            lost: bool = True
            try:
                session: ResidentSession = self._parent.new_session()
                self._session = session
                for frame in session.observe(panel=True):
                    if self._stop.is_set():
                        break
                    self._receive(session, frame)
            except (AniShiftError, ControlError, OSError, ValueError, TypeError) as error:
                lost = isinstance(error, OSError) or (isinstance(error, ControlError) and error.connection_lost)
                with self._lock:
                    self._notify(refusal_text(error))
                    self._notice_persistent = self._tab == _Tab.FILES
            finally:
                if lost and not self._stop.is_set():
                    self._parent.disconnect()
                if self._session is not None:
                    self._session.close()
                with self._lock:
                    self._connected = False
                    self._observe_downloads()
                self._invalidate()
            if self._stop.wait(_RECONNECT_S):
                break

    def _receive(self, session: ResidentSession, frame: Mapping[str, object]) -> None:  # noqa: C901, PLR0912, PLR0915
        payload: object = frame.get("payload")
        event: str = str(frame.get("event", ""))
        if event == "panel_open":
            with self._lock:
                self._open_requested = payload if isinstance(payload, Mapping) else {}
            self._invalidate()
            return
        if not isinstance(payload, Mapping):
            return
        if event == "list_changed":
            revision: object = payload.get("revision")
            self._mal.changed(revision if isinstance(revision, int) else None)
            return
        self._forward_anime(event, payload)
        if event == "control_problem":
            with self._lock:
                self._notify("Widok nieaktualny: odpowiedź przekracza limit.")
            self._invalidate()
            return
        if event == "subscription_checked":
            self._receive_check(payload)
            return
        if event == "state_changed" and payload.get("shutting_down"):
            self._stop.set()
            self._mal.end()
            if self._anime is not None:
                self._anime.end()
            self._finished = True
            self._invalidate()
            return
        if event == "state_changed":
            if not self._connected:
                self._mal.changed()
            if not self._connected and self._anime is not None:
                self._anime.refresh_offer()
            listing: Mapping[str, object] = session.command("subscriptions_list")
            subscriptions: list[Mapping[str, object]] = rows(listing.get("subscriptions"))
            with self._lock:
                previous_processing: list[str] = self._processing_row_ids()
            self._restore_progress(session, payload)
            with self._lock:
                previous_details: LibrarySet | None = self._details
            details: LibrarySet | None = self._refresh_details(session, previous_details)
            anime: AnimeController | None = self._anime
            with self._lock:
                refresh_episodes: bool = self._tab == _Tab.ANIME and payload != self._snapshot
            if anime is not None and refresh_episodes:
                anime.refresh_episode_states()
            with self._lock:
                context: tuple[str, str] | None = self._library_context()
                if payload != self._snapshot:
                    self._state_version += 1
                self._preserve_subscription_selection(subscriptions)
                self._preserve_processing_selection(previous_processing, self._processing_row_ids(payload))
                self._known_sets.update((library_row_id(item), item) for item in rows(payload.get("library")))
                moved: LibraryTitle | None = self._preserve_library_selection(payload)
                self._hidden = unsettled_deletions(payload, self._hidden)
                self._restoring, restore_problem = settled_restores(payload, self._restoring)
                self._snapshot = payload
                cached: object = payload.get("covers")
                if self._covers is not None and isinstance(cached, list):
                    self._covers.prepare(item for item in cached if isinstance(item, int))
                self._select_library_target(payload)
                self._settle_title()
                if self._anime is not None and self._anime is anime:
                    self._anime.refresh_provider_locks(rows(payload.get("provider_locks")))
                if self._details is previous_details:
                    self._details = details
                    if previous_details is not None and details is None:
                        self._selected = self._detail_selection
                self._adopt_subscriptions(listing, subscriptions)
                self._connected = True
                self._observe_downloads()
                if self._tab == _Tab.PROGRESS:
                    self._load_processing_episodes()
                if self._notice_version < self._state_version and not self._notice_persistent:
                    self._notice = ""
                if context != self._library_context() and self._notice_persistent and not self._deletion_notice:
                    self._notify("")
                if moved is not None:
                    self._notify(moved_notice(moved))
                    self._notice_persistent = True
                    self._show_standing(moved_notice(moved))
                if restore_problem and self._tab in {_Tab.FILES, _Tab.PROGRESS}:
                    self._notify(restore_problem)
                    self._notice_persistent = True
                    self._show_standing(restore_problem)
                if self._note_stopped(payload) | self._note_ready(payload):
                    self._show_standing()
                self._cancelled = self._unsettled_cancels(payload)
        elif event == "run_event":
            self._receive_progress(session, decode_view(RunEvent, payload))
        self._invalidate()

    def _forward_anime(self, event: str, payload: Mapping[str, object]) -> None:
        if self._anime is not None and event in {
            "episode_searching",
            "episode_result",
            "episode_batch",
            "episode_offer_partial",
            "control_problem",
        }:
            self._anime.receive(event, payload)

    def _adopt_subscriptions(self, listing: Mapping[str, object], subscriptions: list[Mapping[str, object]]) -> None:
        self._subscriptions = subscriptions
        self._subscriptions_problem = str(listing.get("problem") or "")
        self._subscriptions_shadow = listing.get("shadow") is True
        as_of: object = listing.get("catalog_as_of")
        self._subscriptions_as_of = datetime.fromisoformat(as_of) if isinstance(as_of, str) else None
        if self._subscription_target is not None:
            self._select_subscription_target()
        if self._anime is not None:
            self._anime.refresh_subscriptions(subscriptions, paused=self._automation_paused())

    def _receive_check(self, payload: Mapping[str, object]) -> None:
        check: object = payload.get("last_check")
        identifier: object = payload.get("subscription_id")
        if not isinstance(check, Mapping) or not isinstance(identifier, str):
            return
        with self._lock:
            self._subscription_checks[identifier] = shown_check(check, self._clock())
            if self._anime is not None:
                self._anime.subscription_checked(identifier, check)
        self._invalidate()

    def _receive_progress(self, session: ResidentSession, event: RunEvent) -> None:
        with self._lock:
            progress: tuple[str, RichRunProgress] | None = self._runs.get(event.run_id)
        if progress is None:
            self._restore_progress(session, session.command("status"))
        with self._lock:
            progress = self._runs.get(event.run_id)
            if progress is None:
                return
            previous: list[str] = self._processing_row_ids()
            progress[1].emit(event)
            self._preserve_processing_selection(previous, self._processing_row_ids())
            self._observe_downloads()

    def _preserve_subscription_selection(self, new: list[Mapping[str, object]]) -> None:
        old: list[Mapping[str, object]] = self._subscriptions
        shown: bool = self._tab == _Tab.SUBSCRIPTIONS
        position: int = self._selected if shown else self._positions.get(_Tab.SUBSCRIPTIONS, 0)
        if position >= len(old):
            return
        position = _kept(
            [item.get("subscription_id") for item in old], [item.get("subscription_id") for item in new], position
        )
        self._positions[_Tab.SUBSCRIPTIONS] = position
        if shown:
            self._selected = position

    @staticmethod
    def _refresh_details(session: ResidentSession, previous: LibrarySet | None) -> LibrarySet | None:
        if previous is None:
            return None
        try:
            return session.library_details(previous.set_id)
        except ControlError as error:
            if error.reason != "library_set_missing":
                raise
            return None

    def _preserve_processing_selection(self, old: list[str], new: list[str]) -> None:
        position: int = self._selected
        if self._tab != _Tab.PROGRESS:
            position = self._positions.get(_Tab.PROGRESS, 0)
        if self._history_open:
            position = self._active_position
        self._row_replaced |= self._tab == _Tab.PROGRESS and position < len(old) and old[position] not in new
        position = _kept(old, new, position)
        if self._history_open:
            self._active_position = position
            return
        self._positions[_Tab.PROGRESS] = position
        if self._tab != _Tab.PROGRESS:
            return
        self._selected = position

    def _preserve_library_selection(self, payload: Mapping[str, object]) -> LibraryTitle | None:
        old: list[str] = self._library_ids()
        position: int = self._selected if self._details is None else self._detail_selection
        if self._tab != _Tab.FILES:
            position = self._positions.get(_Tab.FILES, 0)
        moved: tuple[str, LibraryTitle] | None = self._follow_title(
            payload, old[position] if position < len(old) else None
        )
        if moved is not None and self._library_title is None:
            old = [moved[1].key if key == moved[0] else key for key in old]
        new: list[str] = self._library_ids(payload)
        self._row_replaced |= self._tab == _Tab.FILES and position < len(old) and old[position] not in new
        position = _kept(old, new, position)
        self._positions[_Tab.FILES] = position
        if self._tab != _Tab.FILES:
            return None
        if self._details is None:
            self._selected = position
        else:
            self._detail_selection = position
        return None if moved is None else moved[1]

    def _follow_title(self, payload: Mapping[str, object], selected: str | None) -> tuple[str, LibraryTitle] | None:
        current: LibraryTitle | None
        titles: list[LibraryTitle]
        if self._library_title is not None:
            current, titles = self._open_title_view(), self._all_titles(payload)
        elif self._details is None:
            current = next((item for item in self._titles() if item.key == selected), None)
            titles = self._titles(payload)
        else:
            return None
        if current is None or any(item.key == current.key for item in titles):
            return None
        shown: set[str] = {library_row_id(item) for item in current.sets}
        successor: LibraryTitle | None = next(
            (item for item in titles if shown & {library_row_id(entry) for entry in item.sets}), None
        )
        if successor is None:
            return None
        if self._library_title is not None:
            self._library_title = successor.key
            self._load_episodes((item.get("anilist_id") for item in successor.sets), successor.key)
        return current.key, successor

    def _restore_progress(self, session: ResidentSession, payload: Mapping[str, object]) -> None:
        entries: list[Mapping[str, object]] = rows(payload.get("run_progress"))
        identifiers: set[str] = {str(item["run_id"]) for item in entries}
        with self._lock:
            self._runs = {key: value for key, value in self._runs.items() if key in identifiers}
        for item in entries:
            run_id: str = str(item["run_id"])
            with self._lock:
                existing: tuple[str, RichRunProgress] | None = self._runs.get(run_id)
            if existing is not None and existing[0] == item.get("preview_id") and self._connected:
                continue
            snapshot: RunProgressSnapshot = decode_view(
                RunProgressSnapshot, session.command("run_progress", {"run_id": run_id})
            )
            if existing is not None and existing[0] == snapshot.preview.preview_id:
                for event in snapshot.events:
                    existing[1].emit(event)
                continue
            restored: RichRunProgress = RichRunProgress.from_snapshot(snapshot, self._invalidate)
            with self._lock:
                self._runs[run_id] = (snapshot.preview.preview_id, restored)

    def cover(self) -> NativeImage | None:
        """Return the cover of the row the last frame placed beside its table, or None without a slot."""
        if self._shows_list:
            covered: bool = self._help or self._log is not None or self._window is not None
            return None if covered else self._mal.cover()
        anilist_id: int | None = self._cover_id
        if self._cover_images is None or anilist_id is None:
            return None
        return self._cover_images.image(anilist_id)

    def render(self, columns: int, rows: int, *, hovered: int | None = None) -> Text:
        """Pin heading and tabs to the top and the body's keys; the cover follows the hovered row, else the cursor."""
        with self._lock:
            self._row_replaced = False
            self._cover_id = None
            self._cover_images = self._covers
            self._hovered = hovered
            budget: int = max(rows - 1, 1)
            spaced: bool = rows >= _MINIMUM_HEADER_ROWS
            heading: list[Text] = []
            if rows >= _MINIMUM_TITLE_ROWS:
                heading.append(mark_inert(_centered(Text("PANEL", style="white_bold"), columns)))
            if spaced:
                heading.append(Text())
            heading.append(mark_inert(_centered(self._tabs(columns), columns)))
            heading.extend(Text() for _ in range(int(spaced)))
            area: int = max(budget - len(heading), 1)
            log: LogTail | None = self._log
            overlay: bool = self._help or self._retry is not None or log is not None
            table: Text | None = None if overlay or self._window is not None else self._table(columns, area)
            if self._window is not None:
                body: Text = self._pin_status(_paint_window(self._window, columns, area), columns, area)
            elif table is not None:
                body = table
            elif log is not None:
                body = self._log_body(log, columns, area)
            elif self._tab == _Tab.ANIME and self._anime is not None:
                body = self._anime_body(self._anime, columns, area)
            else:
                body = self._help_body(columns, area) if self._help else self._list_body(columns, area)
            self._anime_top = len(heading)
            return Text("\n").join([*heading, *body.split("\n", allow_blank=True)])

    def _table(self, columns: int, rows: int) -> Text | None:
        if self._shows_list:
            self._mal.enter()
            notice: str = self._notice.rstrip(".") if self._tab == _Tab.LIST else ""
            body: Text = self._mal.body(columns, max(rows - 1, 1), self._hovered, notice)
            return self._pin_status(body, columns, rows)
        if self._tab == _Tab.SUBSCRIPTIONS:
            return self._subscription_body(columns, rows)
        return self._library_body(columns, rows) if self._tab == _Tab.FILES and self._details is None else None

    def _anime_body(self, anime: AnimeController, columns: int, rows: int) -> Text:
        listed: tuple[int | None, ...] = anime.cover_ids()
        season: SeasonCovers | None = anime.season_covers()
        shown: tuple[int | None, ...] = self._cached_covers(listed) if season is None else season.stored(listed)
        cover: tuple[int, int] | None = self._cover_box(shown) if season is None else None
        self._cover_images = self._covers if season is None else season.images
        pinned: bool = rows > MIN_ROWS
        body: Text = anime.render(columns, rows - 1 if pinned else rows, cover=cover, hovered=self._hovered)
        self._place_cover(body, shown, anime.highlighted())
        return self._pin_status(body, columns, rows) if pinned else body

    def _cached_covers(self, anilist_ids: Iterable[object]) -> tuple[int | None, ...]:
        listed: object = self._snapshot.get("covers")
        cached: frozenset[object] = frozenset(listed) if isinstance(listed, list) else frozenset()
        return tuple(item if isinstance(item, int) and item in cached else None for item in anilist_ids)

    def _cover_box(self, shown: tuple[int | None, ...]) -> tuple[int, int] | None:
        box: tuple[int, int] | None = self._covers.box() if self._covers is not None else None
        if self._covers is None or box is None or all(item is None for item in shown):
            return None
        self._covers.prepare(item for item in shown if item is not None)
        return box

    def _place_cover(self, frame: Text, shown: tuple[int | None, ...], highlight: int | None) -> None:
        row: int = 0 if highlight is None else highlight
        if NATIVE_IMAGE_ANCHOR in frame.plain and row < len(shown):
            self._cover_id = shown[row]

    def _list_body(self, columns: int, rows: int) -> Text:
        covers: tuple[int | None, ...] = self._listed_covers()
        cover: tuple[int, int] | None = self._cover_box(covers)
        room: int | None = None if cover is None else beside_cover(columns, cover)
        width: int = columns if room is None else room + 6
        entries: Sequence[str | Text] = self._entries(max(width - 8, 1))
        selected: int = min(self._selected, max(len(entries) - 1, 0))
        if self._retry is None:
            self._selected = selected
        console: Console = Console(width=max(columns - 2, 1))
        footer: list[Text] = [
            line
            for hint in self._view_footer(max(columns - 4, 1))
            if isinstance(hint, Text) or hint
            for line in (
                hint if isinstance(hint, Text) else mark_keys(Text(hint, style="gray"), only=ACTION_NOTICES)
            ).wrap(console, max(columns - 2, 1))
        ]
        status: Text = _status_keys(Text(self._global_status(max(columns - 4, 1)), style="gray"))
        footer = [*footer[: max(rows - 4, 0)], status]
        wrapped: tuple[tuple[str | Text, ...], ...] = wrap_entries(entries, width)
        remaining: int = max(rows - 2 - len(footer), 1)
        heights: tuple[int, ...] = tuple(map(len, wrapped))
        start, end = visible_window(len(entries), selected, remaining + 7, heights=heights)
        viewport: int = self._viewport()
        if self._follow_cursor.get(viewport, True):
            self._offsets[viewport] = start
        else:
            last: int = visible_window(len(entries), len(entries) - 1, remaining + 7, heights=heights)[0]
            start = min(self._offsets.get(viewport, 0), last)
            self._offsets[viewport] = start
            end = len(entries)
        widths: list[int] = [
            line.cell_len if isinstance(line, Text) else Text(line).cell_len for lines in wrapped for line in lines
        ]
        block: int = max(widths, default=0) + 2
        shown: range = range(start, end)
        if cover is not None and room is not None and entries:
            margin, left = cover_columns(columns, cover, block)
            lines, firsts, listed, band = self._list_lines(columns, rows, wrapped, shown, selected, footer, left, cover)
            if band is not None:
                highlight: int | None = highlighted_row(self._hovered, selected, shown, covers)
                place_cover(lines, cover, margin, band, listed, firsts, highlight)
                frame: Text = Text("\n").join(lines)
                self._place_cover(frame, covers, highlight)
                return frame
        centered: int = max((columns - block) // 2, 0)
        return Text("\n").join(self._list_lines(columns, rows, wrapped, shown, selected, footer, centered, None)[0])

    def _list_lines(  # noqa: PLR0913, PLR0917
        self,
        columns: int,
        rows: int,
        wrapped: tuple[tuple[str | Text, ...], ...],
        shown: range,
        selected: int,
        footer: list[Text],
        left: int,
        cover: tuple[int, int] | None,
    ) -> tuple[list[Text], dict[int, int], range, range | None]:
        content: Text = Text()
        remaining: int = max(rows - 2 - len(footer), 1)
        firsts: dict[int, int] = {}
        drawn: int = 0
        for index in shown:
            if remaining <= 0:
                break
            lines: tuple[str | Text, ...] = wrapped[index][:remaining]
            firsts[index] = sum(len(item) for item in wrapped[shown.start : index])
            append_wrapped_row(content, left, lines, index == selected, "", index=index)
            remaining -= len(lines)
            drawn += len(lines)
            self._page = max(index - shown.start + 1, 1)
        if not wrapped:
            content.append("\n")
            content.append_text(self._empty_line(columns))
        body: list[Text] = [self._breadcrumb(columns), *content.split("\n")]
        area: int = rows - len(footer)
        top, band = cover_block(area, len(body), cover, bottom=area, empty=1)
        padding: list[Text] = [Text() for _ in range(max(area - top - len(body), 0))]
        lines_shown: list[Text] = [
            *(Text() for _ in range(top)),
            *body,
            *padding,
            *(_centered(line, columns) for line in footer),
        ]
        listed: range = range(top + 1, top + 1 + drawn)
        return lines_shown, {index: top + 1 + line for index, line in firsts.items()}, listed, band

    def _listed_covers(self) -> tuple[int | None, ...]:
        if self._tab != _Tab.PROGRESS or self._history_open or self._retry is not None:
            return ()
        return self._cached_covers(item.get("anilist_id") for item in self._processing_rows())

    def _shown_tab(self) -> int:
        if self._tab == _Tab.ANIME and self._anime is not None and self._anime.in_subscriptions:
            return _Tab.SUBSCRIPTIONS
        return self._tab

    def _tabs(self, columns: int) -> Text:
        shown: int = self._shown_tab()
        nested: bool = len(self.breadcrumb()) > 1
        tabs: Text = Text()
        for index, name in enumerate(_TABS):
            if index:
                tabs.append(" · ", style="gray")
            tabs.append(name, style="brand_accent" if shown == index else "gray")
            target: Click | None = Click(ClickKind.TAB, index) if index != shown else self._shown_tab_click(nested)
            if target is not None:
                mark_target(tabs, len(tabs) - len(name), len(tabs), target)
        if tabs.cell_len <= max(columns - 2, 1):
            return tabs
        compact: Text = Text(f"← {_TABS[shown]} ({shown + 1}/{len(_TABS)}) →", style="brand_accent")
        mark_target(compact, 0, 1, Click(ClickKind.TAB, (shown - 1) % len(_TABS)))
        mark_target(compact, len(compact) - 1, len(compact), Click(ClickKind.TAB, (shown + 1) % len(_TABS)))
        return compact

    def _shown_tab_click(self, nested: bool) -> Click | None:
        if self._log is not None:
            return _CLOSE_LOG
        return _TOP if nested else None

    def _view_footer(self, width: int) -> list[str | Text]:
        if self._retry is not None:
            return [*_keys(["Enter przygotuj · Esc wróć"]), self._notice]
        if self._tab == _Tab.PROGRESS and self._history_open:
            if self._history_input is not None:
                return [self._history_input.render(width), *_keys(["Enter szukaj · Esc anuluj"]), self._history_problem]
            return [*_keys(pack_footer(footer_segments(self._actions()), width)), self._history_problem, self._notice]
        if self._library_input is not None:
            return [self._library_input.render(width), *_keys(["Enter zastosuj · Esc anuluj"])]
        return self._footer(width)

    def _footer(self, width: int) -> list[str | Text]:
        result: list[str | Text] = []
        if self._notice and (self._tab != _Tab.FILES or self._notice_persistent):
            result.append(self._notice.rstrip("."))
        if self._tab == _Tab.FILES and self._library_notice:
            result.append(self._library_notice)
        result.extend(self._failure_lines(width))
        result.extend(_keys(pack_footer(footer_segments(self._actions(), more=self._details is None), width)))
        return result

    def _failure_lines(self, width: int) -> list[Text]:
        if self._tab != _Tab.PROGRESS:
            return []
        materials: list[Mapping[str, object]] = self._processing_rows()
        covered: Counter[tuple[str, str] | None] = Counter(cancel_target(item) for item in materials)
        console: Console = Console(width=width)
        reasons: list[list[Text]] = [
            []
            if (reason := failure_reason(item) or shared_removal(item, covered[cancel_target(item)])) is None
            else list(reason.wrap(console, width))
            for item in materials
        ]
        hovered: int | None = self._hovered
        shown: int = hovered if hovered is not None and hovered < len(materials) else self._selected
        lines: list[Text] = reasons[shown] if shown < len(reasons) else []
        height: int = max(map(len, reasons), default=0)
        marked: int = len(self._marks.intersection(row_ids(materials)))
        counted: list[Text] = [Text(f"Zaznaczone: {marked}", style="gray")] if marked else []
        return [*counted, *lines, *(Text() for _ in range(height - len(lines)))]

    def _help_body(self, columns: int, rows: int) -> Text:
        width: int = max(columns - 4, 1)
        intro: tuple[str, ...] = (HISTORY_SPAN,) if self._tab == _Tab.PROGRESS and self._history_open else ()
        actions: ScreenActions = self._actions()
        lines: tuple[str, ...] = help_lines(actions.listed, width, intro=intro, descriptions=actions.descriptions)
        footer: list[Text] = _keys(["Esc wróć", self._global_status(width)])
        area: int = rows - len(footer)
        visible: int = max(area - 2, 1)
        self._page = visible
        self._help_offset = min(self._help_offset, max(len(lines) - visible, 0))
        shown: tuple[str, ...] = lines[self._help_offset : self._help_offset + visible]
        left: int = max((columns - max((Text(line).cell_len for line in shown), default=0)) // 2, 0)
        top: int = max((area - len(shown) - 1) // 2, 0)
        return Text("\n").join(
            [
                *(Text() for _ in range(top)),
                self._breadcrumb(columns),
                *(Text(f"{' ' * left}{line}", style="gray") for line in shown),
                *(Text() for _ in range(max(area - top - len(shown) - 1, 0))),
                *(_centered(line, columns) for line in footer),
            ]
        )

    def _log_body(self, log: LogTail, columns: int, rows: int) -> Text:
        width: int = max(columns - 4, 1)
        footer: list[Text] = _keys(["Esc wróć", self._global_status(width)])
        area: int = rows - len(footer)
        visible: int = max(area - 1, 1)
        entries: tuple[Text, ...] | None = log.entries()
        if self._log_top is None and entries is not None:
            self._log_shown = entries
        wrapped_width, source, lines = self._log_lines
        if wrapped_width != width or source is not self._log_shown:
            console: Console = Console(width=width)
            lines = tuple(line for entry in self._log_shown for line in entry.wrap(console, width))
            self._log_lines = (width, self._log_shown, lines)
        self._page = visible
        self._log_last = max(len(lines) - visible, 0)
        top: int = min(self._log_position(), self._log_last)
        shown: list[Text] = [Text("  ").append_text(line) for line in lines[top : top + visible]]
        if not lines:
            empty: str = _LOADING if entries is None else log.problem() or LOG_EMPTY
            shown = [mark_inert(_centered(Text(empty, style="gray"), columns))]
        return Text("\n").join(
            [
                self._breadcrumb(columns),
                *shown,
                *(Text() for _ in range(max(area - 1 - len(shown), 0))),
                *(_centered(line, columns) for line in footer),
            ]
        )

    def _actions(self) -> ScreenActions:  # noqa: PLR0911 - one answer for each screen
        if self._details is not None:
            chosen: LibraryFile | None = detail_file(self._details, self._selected)
            return detail_actions(openable=chosen is not None and chosen.identity is not None)
        if self._tab == _Tab.LIST:
            return self._mal.actions()
        if self._tab == _Tab.SUBSCRIPTIONS:
            return subscription_actions(self._selected_subscription(), loaded=bool(self._snapshot))
        if self._tab == _Tab.PROGRESS and self._history_open:
            return history_actions(listed=self._selected < len(self._history_items))
        if self._tab == _Tab.PROGRESS:
            return processing_actions(self._selected_material())
        if self._library_title is not None:
            return episodes_actions(listed=self._selected < len(self._episodes()))
        return titles_actions(listed=self._selected < len(self._titles()))

    def _subscription_body(self, columns: int, rows: int) -> Text | None:
        return self._table_body(
            columns,
            rows,
            AnimeScreen.SUBSCRIPTIONS,
            subscription_rows(self._subscriptions, self._subscription_checks, self._clock()),
            self._notice.rstrip("."),
            subscription_warning(
                problem=bool(self._subscriptions_problem),
                catalog_as_of=self._subscriptions_as_of,
                shadow=self._subscriptions_shadow,
            ),
            covers=tuple(item.get("anilist_id") for item in self._subscriptions),
        )

    def _library_body(self, columns: int, rows: int) -> Text | None:
        notice: str = self._notice.rstrip(".") if self._notice_persistent else ""
        shown: str = " · ".join(text for text in (notice, self._library_notice) if text)
        title: LibraryTitle | None = self._open_title_view()
        if title is not None:
            info: Mapping[int, Mapping[int, tuple[str | None, datetime | None]]] = self._episode_info
            return self._table_body(
                columns,
                rows,
                AnimeScreen.EPISODES,
                tuple(episode_row(item, info) for item in title.sets),
                shown,
                "",
                crumbs=("Biblioteka", safe_text(title.title)),
                marked=frozenset(self._marks),
                covers=(title.cover_id,) * len(title.sets),
            )
        field: TextInput | None = self._library_input
        titles: list[LibraryTitle] = self._titles()
        return self._table_body(
            columns,
            rows,
            AnimeScreen.LIBRARY,
            tuple(title_row(item) for item in titles),
            shown,
            f"Filtr: {safe_text(self._library_query)}" if self._library_query and field is None else "",
            field=None if field is None else field.render(max(min(columns, 80) - 12, 1)),
            covers=tuple(item.cover_id for item in titles),
        )

    def _table_body(  # noqa: PLR0913, PLR0917
        self,
        columns: int,
        rows: int,
        screen: AnimeScreen,
        items: tuple[AnimeRow, ...],
        notice: str,
        status: str,
        *,
        crumbs: tuple[str, ...] = (),
        field: Text | None = None,
        marked: frozenset[str] = frozenset(),
        covers: tuple[object, ...] = (),
    ) -> Text | None:
        self._selected = min(self._selected, max(len(items) - 1, 0))
        fill: bool = overflows(screen, len(items), max(rows - 1, 1))
        tight: bool = not fill and rows == MIN_ROWS and columns >= MIN_COLUMNS
        area: int = rows if tight else max(rows - 1, 1)
        shown: tuple[int | None, ...] = self._cached_covers(covers)
        snapshot: AnimeSnapshot = AnimeSnapshot(
            screen if items else AnimeScreen.DETAILS,
            "",
            items or (AnimeRow("empty", self._empty_text(), navigable=False),),
            cursor=self._selected,
            selected=marked,
            notice=notice,
            controls=footer_segments(self._actions()),
            global_status=status,
            fill=fill,
            crumbs=crumbs,
            editing_range=field is not None,
            field_label="Filtr",
            rendered_field=field,
            cover=self._cover_box(shown),
        )
        visible: int = shown_rows(snapshot, columns, area)
        if not visible and self._tab == _Tab.FILES:
            return None
        visible = max(visible, 1)
        self._page = visible
        viewport: int = self._viewport()
        offset: int = min(self._offsets.get(viewport, 0), max(len(items) - visible, 0))
        if self._follow_cursor.get(viewport, True):
            offset = max(min(offset, self._selected), self._selected - visible + 1)
        self._offsets[viewport] = offset
        listed: range = range(offset, min(offset + visible, len(items)))
        highlight: int | None = highlighted_row(self._hovered, self._selected, listed, covers)
        frame: AnimeFrame = render_anime(
            replace(snapshot, offset=offset, highlight=highlight), columns, area, self._clock().timestamp()
        )
        self._place_cover(frame.text, shown, highlight)
        lines: list[Text] = list(frame.text.split("\n"))
        if not items and frame.visible:
            lines[frame.first_row] = self._empty_line(columns)
        if tight:
            del lines[next(index for index in range(frame.first_row, rows) if not lines[index].plain.strip())]
        return self._pin_status(Text("\n").join(lines), columns, rows)

    def _empty_text(self) -> str:
        if not self._snapshot:
            return _CONNECTING
        if self._tab == _Tab.SUBSCRIPTIONS:
            return NO_SUBSCRIPTIONS
        if self._tab == _Tab.FILES:
            return self._library_empty_text()
        if not self._history_open:
            return NO_PROCESSING
        if self._history_problem:
            return HISTORY_UNAVAILABLE
        return _LOADING if self._busy else NO_HISTORY

    def _library_empty_text(self) -> str:
        if self._library():
            return NO_MATCHING_TITLES
        return _LOADING if self._snapshot.get("library_loading") else EMPTY_LIBRARY

    def _empty_line(self, columns: int) -> Text:
        return mark_inert(_centered(Text(self._empty_text(), style="gray"), columns))

    def _pin_status(self, body: Text, columns: int, rows: int) -> Text:
        lines: list[Text] = list(body.split("\n", allow_blank=True))[: max(rows - 1, 0)]
        padding: list[Text] = [Text() for _ in range(max(rows - 1 - len(lines), 0))]
        status: Text = _status_keys(_centered(Text(self._global_status(max(columns - 4, 1)), style="gray"), columns))
        return Text("\n").join([*lines, *padding, status])

    def breadcrumb(self) -> tuple[str, ...]:
        """Return the breadcrumb levels above the shown content: only the log's own level over the whole-app log."""
        with self._lock:
            if self._log is not None:
                return (_LOG_CRUMB,)
            return () if self._mal.editing or self._window is not None else self._view_crumbs()

    def _view_crumbs(self) -> tuple[str, ...]:
        if self._tab == _Tab.ANIME and self._anime is not None:
            return self._anime.breadcrumb()
        if self._tab == _Tab.PROGRESS and self._history_open:
            return _HISTORY_CRUMB
        title: LibraryTitle | None = self._open_title_view() if self._tab == _Tab.FILES else None
        if self._details is not None:
            label: LibraryLabel = details_label(self._details)
            if title is None:
                return ("Biblioteka", safe_text(label.text))
            shown: str = label.episode_text if label.episode is not None else self._details.name
            return ("Biblioteka", safe_text(title.title), safe_text(shown))
        if title is not None:
            return ("Biblioteka", safe_text(title.title))
        return ()

    def _breadcrumb(self, columns: int) -> Text:
        parts: tuple[str, ...] = self.breadcrumb()
        line: Text = _centered(Text(fit(CRUMB_SEPARATOR.join(parts), max(columns - 2, 1)), style="white_bold"), columns)
        mark_crumbs(line, parts)
        return mark_inert(line)

    def _automation_paused(self) -> bool:
        return bool(self._pause_state())

    def _pause_state(self) -> str:
        if not self._connected or not self._snapshot:
            return ""
        if self._snapshot.get("pause_incomplete"):
            return "Automat: pauza niepełna"
        if self._snapshot.get("pausing"):
            return "Automat: zatrzymywanie"
        return "" if self._snapshot.get("auto_enabled") else _PAUSED

    def _global_status(self, width: int) -> str:
        if not self._connected or not self._snapshot:
            return fit(_NO_CONNECTION, width)
        counts: object = self._snapshot.get("material_counts", {})
        values: Mapping[str, object] = counts if isinstance(counts, Mapping) else {}
        counted: tuple[str, ...] = tuple(f"{label} {values[key]}" for key, label in _STATUS_COUNTS if values.get(key))
        paused: str = self._pause_state()
        working: bool = any(values.get(key) for key in _WORK_COUNTS)
        state: str = paused or ("Automat: praca" if working else "Automat: bezczynny")
        hint: str = _ENABLE_HINT if paused else _DISABLE_HINT
        shown: tuple[str, ...] = () if state == _PAUSED else counted
        return pack_keys((state, *shown, hint), width, optional=(*reversed(shown), hint), limit=1)[0]

    def _entries(self, columns: int) -> Sequence[str | Text]:
        if self._retry is not None:
            return [retry_entry(self._retry)]
        if self._tab == _Tab.PROGRESS and self._history_open:
            return [history_entry(item) for item in self._history_items]
        if self._details is not None:
            return detail_entries(self._details)
        if self._tab == _Tab.PROGRESS:
            return self._processing_entries(columns)
        if self._tab == _Tab.SUBSCRIPTIONS:
            return [safe_text(item.get("title", "")) for item in self._subscriptions]
        return self._library_entries() if self._tab == _Tab.FILES else []

    def _library_entries(self) -> list[str]:
        if self._library_title is not None:
            return [set_entry(item) for item in self._episodes()]
        return [title_entry(item) for item in self._titles()]

    def _processing_entries(self, columns: int) -> list[Text]:
        entries: list[Text] = []
        items: list[Mapping[str, object]] = self._processing_rows()
        names: tuple[str, ...] = tuple(self._material_label(item) for item in items)
        measured: list[tuple[str, float | None]] = [self._processing_phase(item) for item in items]
        phases: tuple[str, ...] = tuple(phase for phase, _ in measured)
        identities: list[str] = row_ids(items)
        marking: bool = not self._marks.isdisjoint(identities)
        columns -= _MARK_COLUMNS if marking else 0
        for item, name, identity, (phase, fraction) in zip(items, names, identities, measured, strict=True):
            if item.get("stage") == "processing":
                line: Text = self._runs[str(item["run_id"])][1].render_group(
                    str(item["group_id"]), columns, status=phase, label=name, names=names, phases=phases
                )
            else:
                timer: ObservedProgressTimer | None = self._download_timers.get(str(item.get("material_id")))
                line = render_material_progress(
                    name,
                    phase,
                    fraction if fraction is not None or timer is None else timer.fraction,
                    columns,
                    elapsed_seconds=None if timer is None else timer.elapsed(),
                    names=names,
                    phases=phases,
                )
            entries.append(_marked(line, identity in self._marks) if marking else line)
        return entries

    def _processing_phase(self, item: Mapping[str, object]) -> tuple[str, float | None]:
        if item.get("stage") != "processing":
            return download_progress(item, self._snapshot, connected=self._connected)
        if not self._connected:
            return "Brak połączenia", None
        if held(self._snapshot, item):
            return state_word("paused"), None
        return self._runs[str(item["run_id"])][1].phase(str(item["group_id"])), None

    def _material_label(self, item: Mapping[str, object]) -> str:
        named: str | None = episode_name(item, self._episode_info)
        if named is not None:
            return named
        run: tuple[str, RichRunProgress] | None = self._runs.get(str(item.get("run_id")))
        if item.get("stage") == "processing" and run is not None:
            return run[1].label(str(item.get("group_id")))
        return material_name(item)

    def _load_processing_episodes(self) -> None:
        fresh: set[int] = {
            identifier
            for item in self._processing_rows()
            if isinstance(identifier := item.get("anilist_id"), int) and identifier not in self._episodes_asked
        }
        self._episodes_asked |= fresh
        self._load_episodes(fresh)

    def _observe_downloads(self) -> None:
        manual: set[str] = {
            str(item.get("run_id")) for item in self._processing_rows() if item.get("automatic") is False
        }
        for run_id, (_preview, progress) in self._runs.items():
            progress.observe_activity(active=self._connected and (not self._snapshot.get("paused") or run_id in manual))
        current: dict[str, ObservedProgressTimer] = {}
        for item in self._processing_rows():
            if item.get("stage") == "processing":
                continue
            identifier: str = str(item.get("material_id"))
            timer: ObservedProgressTimer = self._download_timers.get(identifier) or ObservedProgressTimer()
            generation: str = str(item.get("acquisition_id"))
            if item.get("stage") == "waiting" or timer.generation != generation:
                timer = ObservedProgressTimer(generation=generation)
            _label, fraction = download_progress(item, self._snapshot, connected=self._connected)
            timer.observe(
                active=self._connected
                and not self._snapshot.get("transfers_problem")
                and not item.get("problem")
                and item.get("acquisition_state") == "accepted"
                and item.get("stage") == "download"
                and item.get("state") in {"downloading", "forcedDL"}
                and fraction is not None,
                fraction=fraction,
            )
            current[identifier] = timer
        self._download_timers = current

    def _processing_rows(self, snapshot: Mapping[str, object] | None = None) -> list[Mapping[str, object]]:
        current: Mapping[str, object] = self._snapshot if snapshot is None else snapshot
        return processing_rows(
            current,
            self._runs,
            self._hidden,
            restoring_rows(current, self._restoring, unrecorded=True),
            self._cancelled,
        )

    def _processing_row_ids(self, snapshot: Mapping[str, object] | None = None) -> list[str]:
        return row_ids(self._processing_rows(snapshot))


def _marked(line: Text, marked: bool) -> Text:
    return Text("[x] " if marked else "[ ] ", style="brand_accent" if marked else "gray").append_text(line)


def _status_keys(status: Text) -> Text:
    return mark_keys(mark_inert(status), {"O": _AUTOMATION_KEY})


def _keys(lines: Iterable[str]) -> list[Text]:
    return [mark_keys(mark_inert(Text(line, style="gray"))) for line in lines]


def _paint_window(window: ColumnForm | OrderForm[SeasonOrder], columns: int, rows: int) -> Text:
    if isinstance(window, OrderForm):
        return render_orders(window, columns, rows)
    return render_columns(window, columns, rows)


def _centered(line: Text, columns: int) -> Text:
    result: Text = Text(" " * max((columns - line.cell_len) // 2, 0))
    result.append_text(line)
    return result


def _shifted(offset: int, key: str, page: int) -> int:
    moves: dict[str, int] = {
        "up": offset - 1,
        "down": offset + 1,
        "pageup": offset - page,
        "pagedown": offset + page,
        "home": 0,
        "end": sys.maxsize,
    }
    return moves[key]


def _moved(selected: int, key: str, count: int, page: int) -> int:
    if key in {"home", "end"}:
        return 0 if key == "home" else count - 1
    if key in {"up", "down"}:
        return (selected + (-1 if key == "up" else 1)) % count
    return min(max(selected + (-page if key == "pageup" else page), 0), count - 1)


def _kept(old: Sequence[object], new: Sequence[object], position: int) -> int:
    identifier: object = old[position] if position < len(old) else None
    return new.index(identifier) if identifier in new else min(position, max(len(new) - 1, 0))


def _undone_notice(undone: UndoneRemoval) -> str:
    """Return what one Ctrl+Z ordered again and what it could not take back, or nothing for restored files alone."""
    count: int = undone.ordered + len(undone.retry_groups)
    ordered: str = f"Zamówiono ponownie · {count} {plural(count, 'odcinek', 'odcinki', 'odcinków')}" if count else ""
    problem: str = (
        refusal_text(ControlError(undone.problem, reason=undone.problem, answered=True)) if undone.problem else ""
    )
    return joined(ordered, problem)


def _cancelled_problem(session: ResidentSession, target: tuple[str, str], batch: str) -> str:
    try:
        session.command(*cancel_command(target, batch))
    except (AniShiftError, ControlError, OSError, ValueError, TypeError) as error:
        return refusal_text(error)
    return ""


def _retry_group(session: ResidentSession, *, group_id: str) -> None:
    _execute_retry(session, session.retry_proposal(group_id))


def _order_again(session: ResidentSession, *, admission_id: str) -> None:
    session.command("episode_reorder", {"admission_id": admission_id})


def _perform_all(session: ResidentSession, jobs: Sequence[Callable[[ResidentSession], object]]) -> None:
    """Perform every job, then name how many were refused and why the first one was."""
    refusals: list[str] = []
    for job in jobs:
        try:
            job(session)
        except (AniShiftError, ControlError, OSError, ValueError) as error:
            refusals.append(refusal_text(error))
    if refusals:
        done: str = f"Ponowiono {len(jobs) - len(refusals)} z {len(jobs)} · " if len(jobs) > 1 else ""
        raise ValueError(f"{done}{refusals[0]}")


def _execute_retry(session: ResidentSession, proposal: RetryProposal) -> None:
    if proposal.action == "reacquire" and proposal.operation_id is not None:
        session.reacquire(proposal.operation_id)
        return
    if proposal.action == "manual" and not proposal.intents:
        msg = "Brak zapisanych ustawień tego materiału; przetwórz go w Ręcznym (M)"
        raise ValueError(msg)
    if proposal.action not in {"resume", "manual"}:
        msg = "Nieaktualne ponowienie; wybierz materiał jeszcze raz"
        raise ValueError(msg)
    session.reserve(proposal.group_ids)
    plan: PlanPreview = (
        session.plan_resume(proposal.group_ids)
        if proposal.action == "resume"
        else session.plan_manual(proposal.intents)
    )
    session.start(plan)


def _recycle(session: ResidentSession, set_id: str, batch: str) -> tuple[str, str]:
    try:
        return _accepted_deletion(session, session.preview_deletion(set_id), batch), ""
    except (AniShiftError, ControlError, OSError, ValueError, TypeError) as error:
        return "", refusal_text(error)


def _accepted_deletion(session: ResidentSession, preview: DeletionPreview, batch: str) -> str:
    """Start the shown scope, previewing it again while the owner calls exactly the same files changed."""
    for _attempt in range(_PREVIEW_ATTEMPTS - 1):
        try:
            return session.delete_set(preview, batch)
        except ControlError as error:
            if error.reason != "library_scope_changed":
                raise
            again: DeletionPreview = session.preview_deletion(preview.set_id)
            if again.files != preview.files:
                raise
            preview = again
    return session.delete_set(preview, batch)


def _listed_episodes(session: ResidentSession, anilist_id: int) -> dict[int, tuple[str | None, datetime | None]] | None:
    try:
        listing: EpisodeListing = session.episodes(anilist_id)
    except AniShiftError, ControlError, OSError, ValueError, TypeError:
        return None
    return {item.number: (item.title, item.airs_at) for item in listing.episodes}


def _open_episode(session: ResidentSession, set_id: str, *, show_folder: bool = False) -> None:
    path: Path = session.library_result(set_id, playback=False) if show_folder else session.library_result(set_id)
    _open_path(path, show_folder=show_folder)
