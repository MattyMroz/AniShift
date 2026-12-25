from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from time import time
from types import SimpleNamespace
from typing import Final, cast

import pytest
import test_anime_episodes as episodes
import test_subscription_draft as drafts
from conftest import HANG_GUARD_S
from prompt_toolkit.data_structures import Point
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from rich.text import Text
from test_interactive_mouse import _application, _click, _drag, _reversed, _row_at, _row_of

from anishift.application import (
    AppService,
    EntryGroup,
    EpisodeKey,
    EpisodeOfferView,
    EpisodeStatus,
    FranchiseEntry,
    HistoryEvent,
    HistoryKind,
    ListedEpisode,
    SeasonTitle,
    TitleCandidate,
    TitleStatus,
)
from anishift.application import automation as automation_module
from anishift.application.control_views import (
    LibraryFile,
    LibraryFileIdentity,
    LibrarySet,
    RetryProposal,
    encode_view,
)
from anishift.application.intents import GroupIntent, ProductIntent, ProductKind, RunMode
from anishift.application.transfers import INSPECTION_FAILED
from anishift.cli.interactive import actions as actions_module
from anishift.cli.interactive import app as interactive_app
from anishift.cli.interactive import state as state_module
from anishift.cli.interactive import state_processing as processing_module
from anishift.cli.interactive.actions import (
    ACTION_NOTICES,
    EVERYWHERE,
    Action,
    ScreenActions,
    footer_segments,
    help_lines,
    pack_footer,
)
from anishift.cli.interactive.anime import AnimeController, _Screen
from anishift.cli.interactive.anime_panel import AnimePanel
from anishift.cli.interactive.anime_state import AnimeRow, AnimeScreen, AnimeViewState
from anishift.cli.interactive.pointer import (
    CRUMB_SEPARATOR,
    POINTER,
    Click,
    ClickKind,
    FrameSelection,
    Gesture,
    PointerGesture,
    TextPoint,
    click_at,
    mark_keys,
)
from anishift.cli.interactive.state import StateController, StateResult, _Tab
from anishift.cli.interactive.state_library import UNRECOGNIZED_KEY, detail_actions
from anishift.cli.interactive.state_processing import download_progress, history_actions
from anishift.cli.interactive.state_subscriptions import subscription_actions
from anishift.cli.interactive.state_texts import Removal, clock_time
from anishift.cli.interactive.text_input import TextInput
from anishift.cli.resident import ResidentSession, UndoneRemoval
from anishift.platform.local_control import ControlError, ControlErrorCode

pytestmark = pytest.mark.unit

_KEYS: Final[tuple[str, ...]] = (
    *(f"text:{letter}" for letter in "abcdefghijklmnopqrstuvwxyz"),
    "space",
    "enter",
    "delete",
    "text:/",
    "text:?",
)

_EVERYWHERE: Final[frozenset[str]] = frozenset({"text:o", "text:k", "text:l", "text:?"})

_PANEL: Final[tuple[Action, ...]] = (("M", "ręczny"), ("U", "ustawienia"))

_PROCESSING: Final[tuple[Action, ...]] = (
    ("Space", "zaznacz"),
    ("H", "historia"),
    ("A", "wszystkie"),
    ("Ctrl+Z", "cofnij"),
    *_PANEL,
)

_FRESH_MORE: Final[tuple[Action, ...]] = (("I", "wydania"), ("Z", "zakres"), ("A", "wszystkie"))

_EPISODE_MORE: Final[tuple[Action, ...]] = (*_FRESH_MORE, ("P", "ponownie"))

_LISTED: Final[tuple[Action, ...]] = (("/", "szukaj"), ("C", "kopiuj"))

_U08: Final[tuple[Action, ...]] = (
    ("Space", "zaznacz"),
    ("D", "pobierz"),
    ("B", "Blu-ray"),
    ("W", "wstrzymaj"),
    ("E", "obejrzane"),
    ("R", "sprawdź teraz"),
    ("Del", "usuń"),
    *_EPISODE_MORE,
    ("S", "subskrybuj"),
    *_LISTED,
)

_U08_FRESH: Final[tuple[Action, ...]] = tuple(action for action in _U08 if action != ("P", "ponownie"))

_HASH: Final[str] = "a" * 40

_FILE: Final[LibraryFileIdentity] = LibraryFileIdentity("ready/Slime.pl.mkv", 10, 1, 2, 3)


@dataclass
class _Probe:
    panel: StateController
    owner: object
    work: list[object]
    copied: list[str]

    @property
    def anime(self) -> AnimeController:
        anime: AnimeController | None = self.panel._anime
        assert anime is not None
        return anime


class _Library:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def new_session(self) -> _Library:
        return self

    def close(self) -> None:
        return

    def interrupt_reads(self) -> None:
        return

    def command(self, kind: str, payload: Mapping[str, object] | None = None) -> Mapping[str, object]:
        self.calls.append((kind, payload))
        return {"subscriptions": []}

    def library_details(self, set_id: str) -> LibrarySet:
        self.calls.append(("details", set_id))
        return _details_view()

    def library_file(self, set_id: str, identity: LibraryFileIdentity) -> Path:
        self.calls.append(("file", identity))
        return Path(identity.path)

    def library_result(self, set_id: str) -> Path:
        self.calls.append(("result", set_id))
        return Path(set_id)


class _SubscriptionOwner(drafts._Owner):
    def __init__(self) -> None:
        super().__init__()
        self.offer_view: EpisodeOfferView | None = None

    def episode_offer_start(self, key: EpisodeKey, *, repeat: bool = False, command_id: str) -> Mapping[str, object]:
        del command_id
        self.calls.append(("repeat" if repeat else "offer", key.number))
        self.offer_view = EpisodeOfferView("offer", "fixture", episodes._offer(key))
        return {"offer_id": "offer", "instance_id": "fixture"}

    def episode_offer_get(self, offer_id: str) -> Mapping[str, object]:
        assert offer_id == "offer"
        assert self.offer_view is not None
        return {
            "state": "ready",
            "revision": self.offer_view.revision,
            "final": True,
            "view": encode_view(self.offer_view),
        }


def _details_view() -> LibrarySet:
    return LibrarySet(
        "set",
        "group",
        "Slime",
        None,
        _FILE.path,
        (
            LibraryFile(_FILE.path, "product", "MKV", _FILE),
            LibraryFile("ready/Slime.mkv", "source", "MKV", LibraryFileIdentity("ready/Slime.mkv", 9, 1, 2, 4)),
        ),
        True,
    )


def _probe(
    monkeypatch: pytest.MonkeyPatch,
    owner: object,
    anime: AnimeController | None = None,
    subscriptions: tuple[Mapping[str, object], ...] = (),
) -> _Probe:
    panel: StateController = StateController(cast("ResidentSession", owner), lambda: None)
    panel._connected = True
    panel._notice = ""
    panel._snapshot = {"auto_enabled": True}
    panel._subscriptions = list(subscriptions)
    work: list[object] = []
    copied: list[str] = []
    monkeypatch.setattr(panel, "_work", lambda action, **options: work.append(action))
    monkeypatch.setattr(panel, "_delete_hidden", lambda *_: None)
    monkeypatch.setattr(panel, "_cancel_hidden", lambda *_: None)

    def copy(text: str) -> bool:
        copied.append(text)
        return True

    if anime is not None:
        panel.attach_anime(anime)
        anime._panel._clipboard = copy
    return _Probe(panel, owner, work, copied)


def _catalogue(owner: episodes._ChoiceOwner) -> AnimeController:
    owner.release.set()
    return AnimeController(
        cast("AppService", SimpleNamespace(acquisition=None)), lambda: None, resident=cast("ResidentSession", owner)
    )


def _anime_probe(monkeypatch: pytest.MonkeyPatch, owner: episodes._ChoiceOwner, *keys: str) -> _Probe:
    anime: AnimeController = _catalogue(owner)
    probe: _Probe = _probe(monkeypatch, owner, anime)
    probe.panel._tab = _Tab.ANIME
    for key in keys:
        probe.panel.handle_key(key)
        episodes._settle(anime)
    return probe


def _query(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _anime_probe(monkeypatch, episodes._ChoiceOwner())


def _titles(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    owner: episodes._ChoiceOwner = episodes._ChoiceOwner()
    other: TitleCandidate = TitleCandidate(
        99, "Other Show", "Other Show", None, (), 2020, None, "TV", 12, TitleStatus.FINISHED, ()
    )
    owner.titles = (episodes._title(), other)
    probe: _Probe = _anime_probe(monkeypatch, owner, "text:/", "text:slime", "enter")
    assert probe.anime._screen is _Screen.TITLES
    return probe


def _season(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    owner: episodes._ChoiceOwner = episodes._ChoiceOwner()
    title: SeasonTitle = SeasonTitle(
        replace(episodes._title(), status=TitleStatus.RELEASING), (), (), None, "dQw4w9WgXcQ"
    )

    def season_titles(*_: object, refresh: bool) -> tuple[SeasonTitle, ...]:
        owner.calls.append(("season", int(refresh)))
        return (title,)

    monkeypatch.setattr(owner, "season_titles", season_titles, raising=False)
    monkeypatch.setattr(owner, "new_session", lambda: owner, raising=False)
    monkeypatch.setattr(owner, "close", lambda: None, raising=False)
    probe: _Probe = _listed_results(monkeypatch, _anime_probe(monkeypatch, owner))
    probe.anime._season._run = lambda job: job()

    def open_browser(address: str) -> bool:
        probe.work.append(address)
        return True

    probe.anime._season._open_browser = open_browser
    probe.panel.handle_key("down")
    assert probe.anime._screen is _Screen.SEASON
    return probe


def _entries(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe: _Probe = _anime_probe(monkeypatch, episodes._ChoiceOwner(), "text:/", "text:slime", "enter")
    assert probe.anime._screen is _Screen.ENTRIES
    return probe


def _listed_results(monkeypatch: pytest.MonkeyPatch, probe: _Probe) -> _Probe:
    def handle_found(key: str, *_: object) -> bool:
        if key == "text:n":
            probe.work.append(key)
        return key == "text:n"

    probe.anime._known_list = dict
    monkeypatch.setattr(probe.panel._mal, "handle_found", handle_found)
    return probe


def _titles_listed(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _listed_results(monkeypatch, _titles(monkeypatch))


def _entries_listed(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _listed_results(monkeypatch, _entries(monkeypatch))


def _episodes_at(monkeypatch: pytest.MonkeyPatch, row: int, owner: episodes._ChoiceOwner | None = None) -> _Probe:
    probe: _Probe = _anime_probe(
        monkeypatch, owner or episodes._ChoiceOwner(), "text:/", "text:slime", "enter", "enter"
    )
    assert probe.anime._screen is _Screen.EPISODES
    probe.anime._positions[_Screen.EPISODES] = row
    return probe


def _episodes(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _episodes_at(monkeypatch, 2)


def _episodes_file(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _episodes_at(monkeypatch, 1)


def _episodes_ordered(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _episodes_at(monkeypatch, 0)


def _episodes_failed(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    owner: episodes._ChoiceOwner = episodes._ChoiceOwner()
    owner.statuses[3] = EpisodeStatus(EpisodeKey(1, 3), "processing_failed", admission_id="3", retry_group="group-3")
    return _episodes_at(monkeypatch, 2, owner)


def _episodes_airing(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    owner: episodes._ChoiceOwner = episodes._ChoiceOwner()
    now: datetime = datetime.now(UTC)
    owner.listing = replace(
        episodes._listing(),
        status="RELEASING",
        episodes=tuple(
            ListedEpisode(
                number, title_en=f"Episode {number}", aired=number <= 3, airs_at=now + timedelta(days=7 * (number - 3))
            )
            for number in range(1, 7)
        ),
    )
    return _episodes_at(monkeypatch, 2, owner)


def _candidates(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe: _Probe = _episodes(monkeypatch)
    probe.panel.handle_key("text:i")
    episodes._settle(probe.anime)
    assert probe.anime._screen is _Screen.CANDIDATES
    return probe


def _episodes_listed(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _listed_results(monkeypatch, _episodes(monkeypatch))


def _u08_listed(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _listed_results(monkeypatch, _u08(monkeypatch))


def _files(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe: _Probe = _episodes_file(monkeypatch)
    probe.panel.handle_key("enter")
    episodes._settle(probe.anime)
    assert probe.anime._files is not None
    return probe


def _draft(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe: _Probe = _episodes_airing(monkeypatch)
    probe.panel.handle_key("text:s")
    episodes._settle(probe.anime)
    assert probe.anime._screen is _Screen.DRAFT
    return probe


def _busy(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe: _Probe = _episodes(monkeypatch)
    probe.anime._busy = "Wczytuję odcinki…"
    probe.anime._busy_return = _Screen.ENTRIES
    probe.anime._screen = _Screen.BUSY
    return probe


def _problem(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe: _Probe = _episodes(monkeypatch)
    probe.anime._problem = "Źródło wydań nie odpowiada"
    probe.anime._problem_return = _Screen.EPISODES
    probe.anime._screen = _Screen.PROBLEM
    return probe


def _subscription(monkeypatch: pytest.MonkeyPatch, owner: drafts._Owner | None = None) -> _Probe:
    owner = owner or _SubscriptionOwner()
    drafts._details(owner)
    anime: AnimeController = AnimeController(
        cast("AppService", SimpleNamespace(acquisition=None)), lambda: None, resident=cast("ResidentSession", owner)
    )
    probe: _Probe = _probe(monkeypatch, owner, anime, (drafts._row("a", "Alpha"),))
    probe.panel._tab = _Tab.SUBSCRIPTIONS
    drafts._keys(probe.panel, "enter")
    assert anime._screen is _Screen.EPISODES
    assert anime._subscription is not None
    return probe


def _u08(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _subscription(monkeypatch)


def _u08_ordered(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe: _Probe = _subscription(monkeypatch)
    probe.anime._episode_states[EpisodeKey(1, 1)] = EpisodeStatus(EpisodeKey(1, 1), "ordered")
    return probe


def _u08_waiting(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe: _Probe = _subscription(monkeypatch)
    probe.anime._episode_states[EpisodeKey(1, 1)] = drafts._due(1, polish_wait_until=drafts._WAITS)
    return probe


def _u08_ready(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe: _Probe = _subscription(monkeypatch)
    probe.anime._episode_states[EpisodeKey(1, 1)] = EpisodeStatus(EpisodeKey(1, 1), "ready", set_id="set-1")
    return probe


def _u08_extra(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    owner: drafts._Owner = _SubscriptionOwner()
    owner.extras = (
        FranchiseEntry(
            9, "Slime OVA", "Slime OVA", None, "OVA", "FINISHED", 2025, None, "SIDE_STORY", EntryGroup.EXTRA
        ),
    )
    owner.listings[9] = replace(drafts._listing("FINISHED", episodes=drafts._weekly(1, 1), count=1), anilist_id=9)
    probe: _Probe = _subscription(monkeypatch, owner)
    probe.panel.handle_key("end")
    return probe


def _list_probe(
    monkeypatch: pytest.MonkeyPatch, tab: int, snapshot: Mapping[str, object], *rows: Mapping[str, object]
) -> _Probe:
    owner: drafts._Owner = drafts._Owner()
    anime: AnimeController = AnimeController(
        cast("AppService", SimpleNamespace(acquisition=None)), lambda: None, resident=cast("ResidentSession", owner)
    )
    probe: _Probe = _probe(monkeypatch, owner, anime, rows)
    probe.panel._tab = tab
    probe.panel._snapshot = {"auto_enabled": True, **snapshot}
    return probe


def _subscriptions(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _list_probe(monkeypatch, _Tab.SUBSCRIPTIONS, {}, drafts._row("a", "Alpha"))


def _subscriptions_empty(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _list_probe(monkeypatch, _Tab.SUBSCRIPTIONS, {})


def _download(info_hash: str = "hash", material: str = "one") -> dict[str, object]:
    return {
        "material_id": material,
        "acquisition_id": material,
        "info_hash": info_hash,
        "stage": "download",
        "acquisition_state": "accepted",
        "state": "downloading",
        "name": f"{material}.mkv",
        "progress": 0.5,
    }


def _run(run_id: str = "run", group: str = "group") -> dict[str, object]:
    return {
        "material_id": group,
        "group_id": group,
        "name": f"{group}.mkv",
        "stage": "processing",
        "state": "running",
        "run_id": run_id,
        "group_ids": [group],
    }


def _processing_download(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _list_probe(monkeypatch, _Tab.PROGRESS, {"materials": [_download()]})


def _processing_run(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _list_probe(
        monkeypatch, _Tab.PROGRESS, {"materials": [_run()], "requests": [{"request_id": "run", "state": "running"}]}
    )


def _failed() -> dict[str, object]:
    return {
        "material_id": "group",
        "group_id": "group",
        "name": "Slime - 03.mkv",
        "stage": "waiting",
        "state": "failed",
        "reason": "processing_failed",
        "set_id": "group",
        "run_id": "run",
        "group_ids": ["group"],
        "active": False,
        "attention": True,
    }


def _processing_failed(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _list_probe(monkeypatch, _Tab.PROGRESS, {"materials": [_failed()], "material_counts": {"attention": 1}})


def _processing_empty(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _list_probe(monkeypatch, _Tab.PROGRESS, {})


def _history(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe: _Probe = _list_probe(monkeypatch, _Tab.PROGRESS, {})
    probe.panel._history_open = True
    probe.panel._history_items = (
        HistoryEvent("event", "material", "operation", "2026-10-09T20:15:00+00:00", HistoryKind.SUCCESS, "Slime"),
    )
    return probe


def _event(material: str) -> HistoryEvent:
    return HistoryEvent(
        f"event-{material}", material, "operation", "2026-10-09T20:15:00+00:00", HistoryKind.SUCCESS, material
    )


def _library(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _list_probe(monkeypatch, _Tab.FILES, {"library": [{"set_id": "set", "name": "Slime"}]})


def _library_relocation(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _list_probe(
        monkeypatch,
        _Tab.FILES,
        {"library": [{"set_id": "set", "name": "Slime"}], "relocations": [{"name": "Slime", "problem": "busy"}]},
    )


def _library_episodes(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe: _Probe = _library(monkeypatch)
    probe.panel._library_title = UNRECOGNIZED_KEY
    return probe


def _library_numbered(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    numbered: dict[str, object] = {"set_id": "set", "name": "Slime", "anilist_id": 5, "entry_episode": 1}
    probe: _Probe = _list_probe(monkeypatch, _Tab.FILES, {"library": [numbered]})
    probe.panel._library_title = "entry:5"
    return probe


def _library_details(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    probe: _Probe = _library_episodes(monkeypatch)
    probe.panel._details = _details_view()
    probe.panel._detail_selection = 0
    probe.panel._selected = 2
    return probe


def _library_empty(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    return _list_probe(monkeypatch, _Tab.FILES, {})


_FIXTURES: Final[dict[str, Callable[[pytest.MonkeyPatch], _Probe]]] = {
    "query": _query,
    "titles": _titles,
    "season": _season,
    "entries": _entries,
    "titles_listed": _titles_listed,
    "entries_listed": _entries_listed,
    "episodes_listed": _episodes_listed,
    "u08_listed": _u08_listed,
    "episodes": _episodes,
    "episodes_file": _episodes_file,
    "episodes_ordered": _episodes_ordered,
    "episodes_airing": _episodes_airing,
    "episodes_failed": _episodes_failed,
    "candidates": _candidates,
    "files": _files,
    "draft": _draft,
    "busy": _busy,
    "problem": _problem,
    "u08": _u08,
    "u08_ordered": _u08_ordered,
    "u08_waiting": _u08_waiting,
    "u08_ready": _u08_ready,
    "u08_extra": _u08_extra,
    "subscriptions": _subscriptions,
    "subscriptions_empty": _subscriptions_empty,
    "processing_download": _processing_download,
    "processing_run": _processing_run,
    "processing_failed": _processing_failed,
    "processing_empty": _processing_empty,
    "history": _history,
    "library": _library,
    "library_relocation": _library_relocation,
    "library_episodes": _library_episodes,
    "library_numbered": _library_numbered,
    "library_details": _library_details,
    "library_empty": _library_empty,
}

_ACTIONS: Final[dict[str, tuple[Action, ...]]] = {
    "titles": (("Enter", "wybierz"), *_LISTED),
    "season": (
        ("Enter", "odcinki"),
        ("T", "zwiastun"),
        ("S", "subskrybuj"),
        ("N", "na listę"),
        ("←→", "sezon"),
        ("F", "formaty"),
        ("G", "sortowanie"),
        ("W", "kolumny"),
        ("R", "odśwież"),
        ("Ctrl+Z", "cofnij"),
        *_LISTED,
    ),
    "entries": (("Enter", "odcinki"), *_LISTED),
    "titles_listed": (("Enter", "wybierz"), ("N", "na listę"), ("Ctrl+Z", "cofnij"), *_LISTED),
    "entries_listed": (("Enter", "odcinki"), ("N", "na listę"), ("Ctrl+Z", "cofnij"), *_LISTED),
    "episodes": (("Space", "zaznacz"), ("D", "pobierz"), ("B", "Blu-ray"), ("S", "subskrybuj"), *_FRESH_MORE, *_LISTED),
    "episodes_listed": (
        ("Space", "zaznacz"),
        ("D", "pobierz"),
        ("B", "Blu-ray"),
        ("S", "subskrybuj"),
        ("N", "na listę"),
        *_FRESH_MORE,
        ("Ctrl+Z", "cofnij"),
        *_LISTED,
    ),
    "u08_listed": (*_U08_FRESH[:5], ("N", "na listę"), *_U08_FRESH[5:-2], ("Ctrl+Z", "cofnij"), *_LISTED),
    "episodes_file": (
        ("Enter", "wskaż plik"),
        ("B", "Blu-ray"),
        ("S", "subskrybuj"),
        ("Z", "zakres"),
        ("A", "wszystkie"),
        ("P", "ponownie"),
        *_LISTED,
    ),
    "episodes_failed": (
        ("P", "ponów"),
        ("B", "Blu-ray"),
        ("S", "subskrybuj"),
        ("Z", "zakres"),
        ("A", "wszystkie"),
        *_LISTED,
    ),
    "candidates": (("Space", "zaznacz"), ("D", "pobierz"), ("B", "Blu-ray"), *_LISTED),
    "files": (("Enter", "wybierz"), *_LISTED),
    "draft": (("Space", "zaznacz"), ("A", "wszystkie"), *_LISTED),
    "busy": (("C", "kopiuj"),),
    "problem": (("C", "kopiuj"),),
    "u08": _U08_FRESH,
    "u08_waiting": (
        *_U08_FRESH[:3],
        ("T", "pobierz teraz"),
        ("E", "obejrzane"),
        ("W", "wstrzymaj"),
        *_U08_FRESH[5:],
    ),
    "u08_ready": (("Enter", "obejrzyj"), *_U08),
    "u08_extra": (
        ("Enter", "otwórz"),
        ("B", "Blu-ray"),
        ("W", "wstrzymaj"),
        ("R", "sprawdź teraz"),
        ("Del", "usuń"),
        ("Z", "zakres"),
        ("A", "wszystkie"),
        ("S", "subskrybuj"),
        *_LISTED,
    ),
    "subscriptions": (
        ("Enter", "szczegóły"),
        ("D", "dodaj"),
        ("W", "wstrzymaj"),
        ("R", "sprawdź teraz"),
        ("Del", "usuń"),
        ("Ctrl+Z", "cofnij"),
        *_PANEL,
    ),
    "subscriptions_empty": (("D", "dodaj pierwszą"), ("Ctrl+Z", "cofnij"), *_PANEL),
    "processing_download": (("Del", "usuń"), ("W", "wstrzymaj"), *_PROCESSING),
    "processing_run": (("Del", "usuń"), *_PROCESSING),
    "processing_failed": (("P", "ponów"), ("Del", "usuń"), *_PROCESSING),
    "processing_empty": (("H", "historia"), ("Ctrl+Z", "cofnij"), *_PANEL),
    "history": (("Enter", "otwórz"), ("P", "ponów"), ("/", "szukaj"), ("H", "zamknij"), *_PANEL),
    "library": (("Enter", "odcinki"), ("Del", "usuń"), ("/", "szukaj"), ("Ctrl+Z", "cofnij"), *_PANEL),
    "library_relocation": (("Enter", "odcinki"), ("Del", "usuń"), ("/", "szukaj"), ("Ctrl+Z", "cofnij"), *_PANEL),
    "library_episodes": (
        ("Enter", "obejrzyj"),
        ("Space", "zaznacz"),
        ("D", "szczegóły"),
        ("F", "folder"),
        ("Del", "usuń"),
        ("E", "obejrzane"),
        ("A", "wszystkie"),
        ("Ctrl+Z", "cofnij"),
        *_PANEL,
    ),
    "library_details": (("Enter", "otwórz plik"), ("F", "folder"), ("Del", "usuń"), ("Ctrl+Z", "cofnij"), *_PANEL),
    "library_empty": (("/", "szukaj"), ("Ctrl+Z", "cofnij"), *_PANEL),
}

_ALIASES: Final[dict[str, frozenset[str]]] = {
    "titles": frozenset({"text:s"}),
    "entries": frozenset({"text:s"}),
    "titles_listed": frozenset({"text:s"}),
    "entries_listed": frozenset({"text:s"}),
    "draft": frozenset({"enter"}),
    "problem": frozenset({"enter"}),
    "episodes_file": frozenset({"text:i"}),
    "episodes": frozenset({"enter"}),
    "episodes_listed": frozenset({"enter"}),
    "u08_listed": frozenset({"text:f", "text:x", "enter"}),
    "episodes_failed": frozenset({"text:d", "text:i", "enter"}),
    "u08": frozenset({"text:f", "text:x", "enter"}),
    "u08_waiting": frozenset({"text:f", "text:x", "enter"}),
    "u08_ready": frozenset({"text:f", "text:x"}),
    "u08_extra": frozenset({"text:f", "text:x"}),
    "subscriptions": frozenset({"text:f", "space", "text:x", "text:/"}),
    "subscriptions_empty": frozenset({"enter", "text:/"}),
    "history": frozenset({"text:s"}),
}

_APPLIES: Final[dict[tuple[str, str], str]] = {
    ("library_episodes", "text:e"): "library_numbered",
    ("episodes", "text:p"): "episodes_ordered",
    ("episodes", "text:s"): "episodes_airing",
    ("episodes_listed", "text:s"): "episodes_airing",
    ("episodes_failed", "text:s"): "episodes_airing",
    ("episodes_file", "space"): "episodes",
    ("episodes_file", "text:d"): "episodes",
    ("episodes_file", "text:s"): "episodes_airing",
    ("u08", "text:p"): "u08_ordered",
    ("u08_waiting", "text:p"): "u08_ordered",
    ("u08_extra", "space"): "u08",
    ("u08_extra", "text:d"): "u08",
    ("u08_extra", "text:i"): "u08",
    ("u08_extra", "text:p"): "u08_ordered",
}

_FOOTERS: Final[dict[str, tuple[str, tuple[str, ...]]]] = {
    "query": ("Enter szukaj · ↓ sezon · Esc wróć", ()),
    "titles": ("Enter wybierz · ? klawisze · Esc wróć", ()),
    "entries": ("Enter odcinki · ? klawisze · Esc wróć", ()),
    "titles_listed": ("Enter wybierz · N na listę · ? klawisze · Esc wróć", ()),
    "entries_listed": ("Enter odcinki · N na listę · ? klawisze · Esc wróć", ()),
    "episodes": ("Space zaznacz · D pobierz · B Blu-ray · S subskrybuj · ? klawisze · Esc wróć", ()),
    "episodes_failed": ("P ponów · B Blu-ray · S subskrybuj · ? klawisze · Esc wróć", ()),
    "candidates": ("Space zaznacz · D pobierz · B Blu-ray · ? klawisze · Esc wróć", ()),
    "files": ("Enter wybierz · ? klawisze · Esc wróć", ()),
    "draft": ("Space zaznacz · ? klawisze · Esc wróć", ()),
    "u08": ("Space zaznacz · D pobierz · B Blu-ray · W wstrzymaj · E obejrzane · ? klawisze · Esc wróć", ()),
    "u08_waiting": (
        "Space zaznacz · D pobierz · B Blu-ray · T pobierz teraz · E obejrzane · ? klawisze · Esc wróć",
        (),
    ),
    "subscriptions": ("Enter szczegóły · D dodaj · W wstrzymaj · ? klawisze · Esc wróć", ()),
    "subscriptions_empty": ("D dodaj pierwszą · ? klawisze · Esc wróć", ()),
    "processing_download": ("Del usuń · W wstrzymaj · Space zaznacz · H historia · ? klawisze · Esc wróć", ()),
    "processing_run": ("Del usuń · Space zaznacz · H historia · ? klawisze · Esc wróć", ()),
    "processing_failed": ("P ponów · Del usuń · Space zaznacz · H historia · ? klawisze · Esc wróć", ()),
    "history": ("Enter otwórz · P ponów · / szukaj · ? klawisze · Esc wróć", ()),
    "library": ("Enter odcinki · Del usuń · / szukaj · ? klawisze · Esc wróć", ()),
    "library_episodes": (
        "Enter obejrzyj · Space zaznacz · D szczegóły · F folder · Del usuń · E obejrzane · ? klawisze · Esc wróć",
        (),
    ),
    "library_details": ("Enter otwórz plik · F folder · Del usuń · Esc wróć", ()),
    "episodes_details": ("C kopiuj · Esc wróć", ("text:?",)),
    "u08_details": ("C kopiuj · Esc wróć", ("text:?",)),
    "subscriptions_help": ("Esc wróć", ("text:?",)),
    "problem": ("Esc wróć", ()),
}

_HELP_SCREENS: Final[tuple[str, ...]] = (
    "subscriptions",
    "subscriptions_empty",
    "processing_download",
    "processing_run",
    "processing_failed",
    "processing_empty",
    "history",
    "library_empty",
)

_DETAIL_SCREENS: Final[tuple[str, ...]] = (
    "titles",
    "season",
    "entries",
    "episodes",
    "candidates",
    "files",
    "draft",
    "u08",
)


@pytest.fixture
def build(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Callable[[str], _Probe]]:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    monkeypatch.setattr(state_module, "log_path", lambda: tmp_path / "anishift.log.jsonl")
    built: list[StateController] = []

    def make(name: str) -> _Probe:
        base: str = name.removesuffix("_details") if name in {"episodes_details", "u08_details"} else name
        probe: _Probe = _FIXTURES[base.removesuffix("_help")](monkeypatch)
        monkeypatch.setattr(probe.panel._mal, "watch", lambda *arguments: probe.work.append(arguments))
        monkeypatch.setattr(probe.panel._mal, "_run", lambda _: None)
        built.append(probe.panel)
        probe.panel.render(80, 24)
        return probe

    yield make
    for panel in built:
        panel.close()
        panel._thread.join(HANG_GUARD_S)


def _listed(probe: _Probe) -> tuple[Action, ...]:
    if probe.panel._tab == _Tab.ANIME:
        return probe.anime._screen_actions().listed
    return probe.panel._actions().listed


def _probe_keys(action: str) -> tuple[str, ...]:
    named: dict[str, str] = {"Enter": "enter", "Space": "space", "Del": "delete"}
    keys: list[str] = action.split(" lub ")
    return tuple(named.get(key, f"text:{key.lower()}") for key in keys if key in named or len(key) == 1)


def _state(probe: _Probe) -> tuple[object, ...]:
    panel: StateController = probe.panel
    anime: AnimeController | None = panel._anime
    calls: tuple[int, ...] = tuple(
        len(cast("list[object]", getattr(probe.owner, name, [])))
        for name in ("calls", "batches", "choices", "file_choices")
    )
    view: tuple[object, ...] = (
        ()
        if anime is None
        else (
            anime._screen,
            anime._highlighted,
            tuple(sorted(anime._positions.items())),
            frozenset(anime._episode_marks),
            frozenset(anime._view.selected),
            anime._details_open,
            anime._range_input is not None,
            anime._input_focused,
            frozenset(anime._draft_marks),
            anime._from_subscriptions,
            anime._subscription is not None,
            anime._pending_batch is not None,
            frozenset(anime._sending),
            anime._bluray,
            anime._season.season,
            anime._season.format,
            anime._season.order,
        )
    )
    return (
        panel._tab,
        panel._selected,
        panel._details is not None,
        panel._library_title,
        panel._library_input is not None,
        frozenset(panel._marks),
        panel._help,
        panel._log is not None,
        panel._window is not None,
        panel._history_open,
        panel._history_input is not None,
        frozenset(panel._cancelled),
        panel._retry is not None,
        tuple(panel._hidden),
        len(probe.work),
        len(probe.copied),
        calls,
        view,
    )


def _changes(probe: _Probe, key: str) -> bool:
    before: tuple[object, ...] = _state(probe)
    result: StateResult = probe.panel.handle_key(key)
    if probe.panel._anime is not None:
        episodes._settle(probe.panel._anime)
    return result is not StateResult.CONTINUE or _state(probe) != before


def _footer(frame: str, golden: str) -> list[str]:
    lines: list[str] = [line.strip() for line in frame.splitlines()]
    end: int = max(index for index, line in enumerate(lines) if line and golden.endswith(line))
    start: int = end
    while start > 0 and lines[start - 1] and golden.endswith(" · ".join(lines[start - 1 : end + 1])):
        start -= 1
    return lines[start : end + 1]


@pytest.mark.parametrize("name", sorted(_ACTIONS))
def test_screen_actions_match_the_golden_sets(build: Callable[[str], _Probe], name: str) -> None:
    assert _listed(build(name)) == _ACTIONS[name]


@pytest.mark.parametrize("name", sorted(_FOOTERS))
def test_footers_match_the_golden_strings_at_80_columns(build: Callable[[str], _Probe], name: str) -> None:
    golden, keys = _FOOTERS[name]
    probe: _Probe = build(name)
    for key in keys:
        probe.panel.handle_key(key)
    assert " · ".join(_footer(probe.panel.render(80, 24).plain, golden)) == golden


@pytest.mark.parametrize("name", sorted(_FOOTERS))
def test_footers_wrap_only_between_hints_at_50_columns(build: Callable[[str], _Probe], name: str) -> None:
    golden, keys = _FOOTERS[name]
    golden = golden.replace(" · E obejrzane", "")
    probe: _Probe = build(name)
    for key in keys:
        probe.panel.handle_key(key)
    footer: list[str] = _footer(probe.panel.render(50, 24).plain, golden)
    assert " · ".join(footer) == golden
    assert all(Text(line).cell_len <= 46 for line in footer)


def test_subscription_list_without_rows_says_so_once(build: Callable[[str], _Probe]) -> None:
    frame: str = build("subscriptions_empty").panel.render(80, 24).plain
    assert "Brak subskrypcji" in frame
    assert "D dodaj pierwszą" in frame
    assert "D dodaj ·" not in frame


@pytest.mark.parametrize("name", sorted(set(_ACTIONS)))
def test_every_key_that_changes_a_screen_is_listed_or_an_alias(build: Callable[[str], _Probe], name: str) -> None:
    listed: set[str] = {key for action, _label in _ACTIONS[name] for key in _probe_keys(action)}
    allowed: set[str] = listed | _ALIASES.get(name, frozenset()) | _EVERYWHERE
    changed: list[str] = [key for key in _KEYS if _changes(build(name), key)]
    assert [key for key in changed if key not in allowed] == []


@pytest.mark.parametrize("name", sorted(_ACTIONS))
def test_every_listed_action_changes_a_screen_where_it_applies(build: Callable[[str], _Probe], name: str) -> None:
    keys: list[str] = [key for action, _label in _ACTIONS[name] for key in _probe_keys(action)]
    inert: list[str] = [key for key in keys if not _changes(build(_APPLIES.get((name, key), name)), key)]
    assert inert == []


@pytest.mark.parametrize(("name", "keys"), [(name, alias) for name, alias in sorted(_ALIASES.items())])
def test_every_alias_still_changes_its_screen(build: Callable[[str], _Probe], name: str, keys: frozenset[str]) -> None:
    applies: dict[str, str] = {"processing_empty": "processing_download"}
    inert: list[str] = [key for key in sorted(keys) if not _changes(build(applies.get(name, name)), key)]
    assert inert == []


@pytest.mark.parametrize("name", _HELP_SCREENS)
def test_question_mark_opens_and_closes_the_help_block(build: Callable[[str], _Probe], name: str) -> None:
    probe: _Probe = build(name)
    probe.panel.handle_key("text:?")
    assert probe.panel._help
    frame: str = probe.panel.render(80, 24).plain
    assert "Ten ekran" in frame
    assert all(part in " ".join(frame.split()) for part in ("↑↓ wybierz", "←→ Tab zakładki", "O automat", "Esc wróć"))
    probe.panel.handle_key("text:?")
    assert not probe.panel._help


@pytest.mark.parametrize("name", [*_HELP_SCREENS, *_DETAIL_SCREENS, "library_details", "history"])
def test_k_asks_to_flip_the_covers_on_every_panel_screen(build: Callable[[str], _Probe], name: str) -> None:
    assert [build(name).panel.handle_key(key) for key in ("text:k", "text:K")] == [StateResult.COVERS] * 2


@pytest.mark.parametrize("name", ["subscriptions", "episodes"])
def test_k_flips_the_covers_inside_the_help(build: Callable[[str], _Probe], name: str) -> None:
    probe: _Probe = build(name)
    probe.panel.handle_key("text:?")

    assert probe.panel.handle_key("text:k") is StateResult.COVERS


def test_k_typed_in_a_text_field_is_text_not_the_covers_key(build: Callable[[str], _Probe]) -> None:
    query: _Probe = build("query")
    library: _Probe = build("library")
    history: _Probe = build("history")
    library.panel.handle_key("text:/")
    history.panel.handle_key("text:/")

    results: list[StateResult] = [probe.panel.handle_key("text:k") for probe in (query, library, history)]

    assert results == [StateResult.CONTINUE] * 3
    assert query.anime._query.endswith("k")
    assert library.panel._library_input is not None
    assert library.panel._library_input.text.endswith("k")
    assert history.panel._history_input is not None
    assert history.panel._history_input.text.endswith("k")


def test_help_lists_k_for_the_covers(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("library")
    probe.panel.handle_key("text:?")

    assert "K okładki" in " ".join(probe.panel.render(80, 40).plain.split())


@pytest.mark.parametrize("name", _DETAIL_SCREENS)
def test_question_mark_opens_and_closes_anime_details(build: Callable[[str], _Probe], name: str) -> None:
    probe: _Probe = build(name)
    probe.panel.handle_key("text:?")
    assert probe.anime._details_open
    text: str = " ".join(item.title for item in probe.anime._view.items)
    assert "Ten ekran" in text
    assert "Wszędzie" in text
    probe.panel.handle_key("text:?")
    assert not probe.anime._details_open


def test_anime_help_lists_only_this_screen_without_aliases(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("candidates")
    probe.panel.handle_key("text:?")
    text: str = " ".join(item.title for item in probe.anime._view.items)
    assert all(part in " ".join(text.split()) for part in ("Space zaznacz", "D pobierz", "/ szukaj", "C kopiuj"))
    assert "I " not in text.split("Ten ekran")[1]
    assert "Z zakres" not in text


def test_history_help_names_the_retention(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("history")
    probe.panel.handle_key("text:?")
    assert "Historia z ostatnich 30 dni" in probe.panel.render(80, 24).plain
    assert "ostatnie 30 dni" not in build("history").panel.render(80, 24).plain


@pytest.mark.parametrize("name", _HELP_SCREENS)
def test_help_block_ignores_actions_and_clicks(build: Callable[[str], _Probe], name: str) -> None:
    probe: _Probe = build(name)
    probe.panel.handle_key("text:?")
    probe.panel._subscriptions = [drafts._row("a", "Alpha"), drafts._row("b", "Beta")]
    probe.panel._snapshot = {
        **probe.panel._snapshot,
        "materials": [_download(), _download("other", "two")],
        "library": [{"set_id": "one", "name": "[Grp] One - 01"}, {"set_id": "two", "name": "[Grp] Two - 01"}],
    }
    probe.panel._history_items = (_event("one"), _event("two"))
    assert len(probe.panel._entries(120)) >= 2
    selected: int = probe.panel._selected
    for key in _KEYS:
        if key in _EVERYWHERE:
            continue
        assert probe.panel.handle_key(key) is StateResult.CONTINUE
        assert probe.panel._help
    frame: Text = probe.panel.render(80, 24)
    probe.panel.select(1 - selected)
    assert probe.work == []
    assert probe.panel._selected == selected
    assert probe.panel._cancelled == set()
    assert all(_row_at(frame, row) is None for row in range(24))
    assert probe.panel.view_key()[-1] is True


def test_help_block_scrolls_closes_and_switches_tabs(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("subscriptions")
    probe.panel.handle_key("text:?")
    probe.panel.render(50, 12)
    probe.panel.handle_key("pagedown")
    assert probe.panel._help_offset == probe.panel._page
    probe.panel.handle_key("end")
    probe.panel.render(50, 12)
    last: int = probe.panel._help_offset
    assert last > 0
    probe.panel.handle_key("down")
    probe.panel.render(50, 12)
    assert probe.panel._help_offset == last
    probe.panel.handle_key("home")
    assert probe.panel._help_offset == 0
    probe.panel.scroll(1)
    assert probe.panel._help_offset == 3
    probe.panel.handle_key("text:o")
    assert len(probe.work) == 1
    assert probe.panel._help
    for key in ("escape", "backspace", "interrupt"):
        assert probe.panel.handle_key(key) is StateResult.CONTINUE
        assert not probe.panel._help
        probe.panel.handle_key("text:?")
    probe.panel.handle_key("tab")
    assert not probe.panel._help
    assert probe.panel._tab == _Tab.PROGRESS


def test_library_d_opens_details_whose_keys_reach_the_right_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    opened: list[tuple[Path, bool]] = []
    monkeypatch.setattr(state_module, "_open_path", lambda path, *, show_folder: opened.append((path, show_folder)))
    owner: _Library = _Library()
    panel: StateController = StateController(cast("ResidentSession", owner), lambda: None)
    monkeypatch.setattr(panel, "_work", lambda action, **options: panel._perform(action, ""))
    panel._tab = _Tab.FILES
    panel._connected = True
    panel._snapshot = {"library": [{"set_id": "set", "name": "Slime"}]}
    try:
        panel.handle_key("enter")
        panel.handle_key("text:d")
        assert panel._details is not None
        frame: str = panel.render(80, 24).plain
        assert "Ten ekran" not in frame
        for _ in range(5):
            panel.handle_key("down")
            assert panel._selected < 4
        panel._selected = 2
        panel.handle_key("enter")
        panel._selected = 3
        panel.handle_key("text:f")
        assert [call for call in owner.calls if call[0] == "file"] == [
            ("file", _FILE),
            ("file", _details_view().files[1].identity),
        ]
        assert opened == [(Path(_FILE.path), False), (Path("ready/Slime.mkv"), True)]
        panel.handle_key("pagedown")
        assert panel._selected == 3
    finally:
        panel.close()
        panel._thread.join(HANG_GUARD_S)


def test_library_details_keep_their_file_rows_on_a_low_terminal(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("library_details")
    low: str = probe.panel.render(80, 9).plain
    assert "ready/Slime.mkv" in low


def test_arriving_library_details_close_the_help_block(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("library")
    probe.panel._connected = False
    probe.panel.handle_key("text:?")
    assert probe.panel._help
    probe.panel._show_details(cast("ResidentSession", _Library()), "set", probe.panel._view_generation)
    assert probe.panel._details is not None
    assert not probe.panel._help


@pytest.mark.parametrize("busy", [False, True])
def test_library_d_without_a_readable_row_does_nothing(build: Callable[[str], _Probe], *, busy: bool) -> None:
    probe: _Probe = build("library_episodes")
    probe.panel._busy = busy
    probe.panel._connected = busy
    probe.panel.handle_key("text:d")
    assert not probe.panel._help
    assert probe.work == []


def test_library_question_mark_on_a_set_opens_the_help_not_the_files(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("library")
    probe.panel.handle_key("text:?")
    assert probe.panel._help
    assert probe.work == []


@pytest.mark.parametrize(
    ("key", "result"), [("text:m", StateResult.MANUAL), ("text:u", StateResult.SETTINGS), ("text:o", None)]
)
def test_library_details_reach_mode_keys_and_the_automat(
    build: Callable[[str], _Probe], key: str, result: StateResult | None
) -> None:
    probe: _Probe = build("library_details")
    answer: StateResult = probe.panel.handle_key(key)
    assert answer is (result or StateResult.CONTINUE)
    assert len(probe.work) == int(result is None)


def test_library_details_delete_the_set_with_delete(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("library_details")
    probe.panel.handle_key("delete")
    assert probe.panel._details is None
    assert probe.panel._hidden == {"set": ""}


def test_library_details_ignore_x(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("library_details")
    probe.panel.handle_key("text:x")
    assert probe.panel._details is not None
    assert probe.panel._hidden == {}


@pytest.mark.parametrize("key", ["tab", "backtab", "left", "right"])
def test_library_details_close_and_switch_the_tab(build: Callable[[str], _Probe], key: str) -> None:
    probe: _Probe = build("library_details")
    probe.panel.handle_key(key)
    assert probe.panel._details is None
    assert probe.panel._tab == (_Tab.ANIME if key in {"tab", "right"} else _Tab.PROGRESS)
    assert probe.panel._positions[_Tab.FILES] == 0


@pytest.mark.parametrize("key", ["backspace", "text:?", "escape"])
def test_library_details_close_quietly(build: Callable[[str], _Probe], key: str) -> None:
    probe: _Probe = build("library_details")
    assert probe.panel.handle_key(key) is StateResult.CONTINUE
    assert probe.panel._details is None
    assert probe.panel._tab == _Tab.FILES


@pytest.mark.parametrize("name", ["episodes_details", "u08_details"])
def test_backspace_closes_anime_details(build: Callable[[str], _Probe], name: str) -> None:
    probe: _Probe = build(name)
    probe.panel.handle_key("text:?")
    probe.panel.handle_key("backspace")
    assert not probe.anime._details_open
    assert probe.anime._screen is _Screen.EPISODES


@pytest.mark.parametrize(("key", "kind"), [("text:r", "check"), ("text:f", "check"), ("text:w", "pause")])
@pytest.mark.parametrize("name", ["subscriptions", "u08"])
def test_subscription_keys_send_their_command(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, name: str, key: str, kind: str
) -> None:
    probe: _Probe = build(name)
    sent: list[str] = []
    monkeypatch.setattr(probe.panel, "_subscription_command", lambda command, row, number=None: sent.append(command))
    probe.panel.handle_key(key)
    assert sent == [f"subscription_{kind}"]


@pytest.mark.parametrize("key", ["text:x", "delete"])
@pytest.mark.parametrize("name", ["subscriptions", "u08"])
def test_subscription_removal_keys(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, name: str, key: str
) -> None:
    probe: _Probe = build(name)
    sent: list[str] = []
    monkeypatch.setattr(probe.panel, "_subscription_command", lambda command, row, number=None: sent.append(command))
    probe.panel.handle_key(key)
    assert sent == ["subscription_remove"]
    assert probe.panel._tab == _Tab.SUBSCRIPTIONS


@pytest.mark.parametrize(("name", "key"), [("subscriptions", "text:/"), ("subscriptions", "text:d"), ("u08", "text:/")])
def test_d_and_slash_open_the_anime_search_outside_any_subscription(
    build: Callable[[str], _Probe], name: str, key: str
) -> None:
    probe: _Probe = build(name)
    probe.panel.handle_key(key)
    assert probe.panel._tab == _Tab.ANIME
    assert probe.anime._screen is _Screen.QUERY
    assert not probe.anime.in_subscriptions
    assert probe.anime.input_focused
    assert probe.anime._subscription is None


def test_enter_on_an_empty_subscription_list_opens_the_search(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("subscriptions_empty")
    probe.panel.handle_key("enter")
    assert probe.panel._tab == _Tab.ANIME
    assert not probe.anime.in_subscriptions


@pytest.mark.parametrize("key", ["text:/", "text:s"])
def test_history_search_opens_with_slash_or_s(build: Callable[[str], _Probe], key: str) -> None:
    probe: _Probe = build("history")
    probe.panel.handle_key(key)
    assert probe.panel._history_input is not None


@pytest.mark.parametrize(("name", "subscribed"), [("episodes", False), ("u08", True)])
def test_i_opens_the_release_list_at_once_and_escape_returns_to_its_episodes(
    build: Callable[[str], _Probe], name: str, *, subscribed: bool
) -> None:
    probe: _Probe = build(name)
    probe.panel.handle_key("text:i")
    episodes._settle(probe.anime)
    probe.panel.render(80, 24)
    opened: _Screen = probe.anime._screen
    assert opened is _Screen.CANDIDATES
    assert probe.anime._view.items[probe.anime._view.cursor].suggested
    assert "Space zaznacz · D pobierz · B Blu-ray · ? klawisze · Esc wróć" in probe.panel.render(80, 24).plain
    probe.panel.handle_key("escape")
    assert probe.anime._screen is _Screen.EPISODES
    assert probe.anime.in_subscriptions is subscribed
    assert (probe.anime._subscription is not None) is subscribed


@pytest.mark.parametrize("name", ["subscriptions", "library_details"])
def test_page_keys_move_the_list_cursor_by_the_painted_page(build: Callable[[str], _Probe], name: str) -> None:
    probe: _Probe = build(name)
    probe.panel._subscriptions = [drafts._row(f"s{index}", f"Series {index}") for index in range(30)]
    probe.panel._selected = 0
    probe.panel.render(80, 24)
    page: int = probe.panel._page
    count: int = len(probe.panel._entries(120))
    probe.panel.handle_key("pagedown")
    assert probe.panel._selected == min(page, count - 1)
    probe.panel.handle_key("pageup")
    assert probe.panel._selected == 0


@pytest.mark.parametrize(
    ("name", "target"),
    [("processing_download", ("info_hash", "hash")), ("processing_run", ("run_id", "run"))],
)
def test_delete_cancels_a_running_row_at_once_and_hides_it(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, name: str, target: tuple[str, str]
) -> None:
    probe: _Probe = build(name)
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(probe.panel, "_cancel_hidden", lambda targets, *_: sent.extend(targets))
    probe.panel.handle_key("delete")
    assert sent == [target]
    assert probe.panel._cancelled == {target}
    assert probe.panel._processing_rows() == []
    assert "Enter tak" not in probe.panel.render(80, 24).plain


@pytest.mark.parametrize("key", ["text:x", "text:c", "enter"])
def test_x_and_c_no_longer_cancel_a_running_row(build: Callable[[str], _Probe], key: str) -> None:
    probe: _Probe = build("processing_download")
    probe.panel.handle_key(key)
    assert probe.panel._cancelled == set()
    assert len(probe.panel._processing_rows()) == 1


def test_delete_on_a_pack_hides_every_row_of_its_transfer(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_download")
    probe.panel._snapshot = {
        **probe.panel._snapshot,
        "materials": [_download(), _download(material="two"), _download("other", "three")],
    }
    probe.panel.handle_key("delete")
    assert [item["material_id"] for item in probe.panel._processing_rows()] == ["three"]


@pytest.mark.parametrize(
    ("name", "target", "command"),
    [
        (
            "processing_download",
            ("info_hash", "hash"),
            ("transfer", {"info_hash": "hash", "action": "cancel", "deletion_batch": "del"}),
        ),
        ("processing_run", ("run_id", "run"), ("cancel", {"run_id": "run", "deletion_batch": "del"})),
    ],
)
def test_the_hidden_cancel_sends_the_owner_command(
    build: Callable[[str], _Probe], name: str, target: tuple[str, str], command: tuple[str, Mapping[str, object]]
) -> None:
    probe: _Probe = build(name)
    session: _Library = _Library()
    probe.panel._parent = cast("ResidentSession", session)
    probe.panel._cancelled.add(target)
    probe.panel._removals["del"] = Removal(single=True)
    StateController._cancel_hidden(probe.panel, (target,), "del", {target: ("one",)})
    assert session.calls == [command]
    assert probe.panel._cancelled == {target}
    assert probe.panel._notice == "Anulowano · Ctrl+Z cofnij"


class _RefusingOwner(_Library):
    def command(self, kind: str, payload: Mapping[str, object] | None = None) -> Mapping[str, object]:
        self.calls.append((kind, payload))
        raise ControlError("refused", code=ControlErrorCode.REFUSED, reason="transfer_not_started", answered=True)


def test_a_refused_cancel_brings_the_row_back_with_the_refusal(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_download")
    probe.panel._parent = cast("ResidentSession", _RefusingOwner())
    probe.panel._cancelled.add(("info_hash", "hash"))
    probe.panel._removals["del"] = Removal(single=True)
    StateController._cancel_hidden(probe.panel, (("info_hash", "hash"),), "del", {("info_hash", "hash"): ("one",)})
    assert probe.panel._cancelled == set()
    assert len(probe.panel._processing_rows()) == 1
    assert probe.panel._notice
    assert probe.panel._notice_persistent


def test_a_refused_cancel_stays_named_beside_a_later_one_that_worked(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = build("processing_download")
    _listed_downloads(probe, _download("busy", "one"), _download("busy", "two"), _download("free", "three"))

    class _Half(_Library):
        def command(self, kind: str, payload: Mapping[str, object] | None = None) -> Mapping[str, object]:
            if payload is not None and payload.get("info_hash") == "busy":
                raise ControlError("ended", code=ControlErrorCode.REFUSED, reason="transfer_ended", answered=True)
            return super().command(kind, payload)

    probe.panel._parent = cast("ResidentSession", _Half())
    monkeypatch.setattr(probe.panel, "_cancel_hidden", partial(StateController._cancel_hidden, probe.panel))
    probe.panel.handle_key("delete")
    _join("anishift-processing-cancel")
    assert probe.panel._notice == "Nie usunięto 2 · To pobieranie już się skończyło"
    probe.panel._selected = 2
    probe.panel.handle_key("delete")
    _join("anishift-processing-cancel")
    assert probe.panel._notice == ("Anulowano 1 · Ctrl+Z cofnij · Nie usunięto 2 · To pobieranie już się skończyło")
    probe.panel.handle_key("up")
    assert probe.panel._deletes.standing() == ""


def _join(name: str) -> None:
    for thread in threading.enumerate():
        if thread.name == name:
            thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("early", [False, True], ids=["after-the-answer", "before-the-answer"])
def test_a_cancelled_episode_that_was_already_published_comes_back_with_a_sentence(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, early: bool
) -> None:
    probe: _Probe = build("processing_download")
    session: ResidentSession = cast("ResidentSession", _Library())
    row: dict[str, object] = {**_download(), "admission_id": "a-1", "handed_off": False}
    _listed_downloads(probe, row)
    probe.panel._parent = session
    sent: list[tuple[object, ...]] = []
    monkeypatch.setattr(probe.panel, "_cancel_hidden", lambda *args: sent.append(args))
    probe.panel.handle_key("delete")
    _join("anishift-processing-cancel")

    def answer() -> None:
        StateController._cancel_hidden(probe.panel, *sent[0])  # type: ignore[arg-type]

    def publish() -> None:
        ready: dict[str, object] = {
            **row,
            "stage": "waiting",
            "acquisition_state": "complete",
            "handed_off": True,
            "set_id": "set",
            "reason": "preparing",
        }
        probe.panel._receive(session, {"event": "state_changed", "payload": {"materials": [ready]}})

    for step in (publish, answer) if early else (answer, publish):
        step()
    assert probe.panel._notice == "Odcinek był już gotowy · Del usunie jego pliki"
    assert len(probe.panel._processing_rows()) == 1
    probe.panel.handle_key("delete")
    assert list(probe.panel._hidden) == ["set"]
    assert probe.panel._notice == ""


def test_a_cancelled_run_of_a_downloaded_episode_is_not_called_ready(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = build("processing_run")
    session: ResidentSession = cast("ResidentSession", _Library())
    row: dict[str, object] = {**_run(), "admission_id": "a-1", "handed_off": True, "info_hash": "hash"}
    probe.panel._snapshot = {**probe.panel._snapshot, "materials": [row]}
    monkeypatch.setattr(probe.panel, "_cancel_hidden", lambda *_: None)
    probe.panel.handle_key("delete")
    assert probe.panel._cancelled == {("run_id", "run")}
    ended: dict[str, object] = {**row, "stage": "waiting", "reason": "processing_failed", "state": "cancelled"}
    probe.panel._receive(session, {"event": "state_changed", "payload": {"materials": [ended]}})
    assert "gotowy" not in probe.panel._notice


def test_a_cancel_refused_after_leaving_processing_is_named_in_the_library(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_download")
    target: tuple[str, str] = ("info_hash", "hash")
    probe.panel._parent = cast("ResidentSession", _RefusingOwner())
    probe.panel._cancelled.add(target)
    probe.panel._removals["del"] = Removal(single=True)
    probe.panel._switch_tab(_Tab.FILES)
    StateController._cancel_hidden(probe.panel, (target,), "del", {target: ("one",)})
    assert probe.panel._notice == probe.panel._deletes.refusals["one"]


def test_a_ready_episode_of_a_partly_cancelled_pack_brings_no_sentence(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_download")
    session: ResidentSession = cast("ResidentSession", _Library())
    ready: dict[str, object] = {
        **_download(material="done"),
        "admission_id": "a-1",
        "stage": "waiting",
        "acquisition_state": "complete",
        "handed_off": True,
        "set_id": "set",
        "reason": "preparing",
    }
    _listed_downloads(probe, {**_download(), "admission_id": "a-2"}, ready)
    probe.panel.handle_key("delete")
    probe.panel._receive(session, {"event": "state_changed", "payload": {"materials": [ready]}})
    assert "gotowy" not in probe.panel._notice


def _listed_downloads(probe: _Probe, *rows: Mapping[str, object]) -> None:
    probe.panel._snapshot = {**probe.panel._snapshot, "materials": list(rows)}


def test_marked_processing_rows_are_removed_by_one_del_under_one_batch(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = build("processing_download")
    failed: Mapping[str, object] = {**_failed_row("bad"), "set_id": "set-bad"}
    _listed_downloads(probe, _download(), _download("other", "two"), _download("kept", "three"), failed)
    sent: list[tuple[object, ...]] = []
    monkeypatch.setattr(probe.panel, "_cancel_hidden", lambda *args: sent.append(args))
    monkeypatch.setattr(probe.panel, "_delete_hidden", lambda *args: sent.append(args))
    for key in ("space", "down", "space", "down", "down", "space"):
        probe.panel.handle_key(key)
    frame: str = probe.panel.render(100, 24).plain
    assert "Zaznaczone: 3" in frame
    assert (frame.count("[x]"), frame.count("[ ]")) == (3, 1)
    probe.panel.handle_key("delete")
    sets, targets = sorted(sent, key=lambda args: isinstance(args[0], tuple) and isinstance(args[0][0], tuple))
    assert sets[0] == ("set-bad",)
    assert targets[0] == (("info_hash", "hash"), ("info_hash", "other"))
    assert sets[1] == targets[1]
    assert [item["material_id"] for item in probe.panel._processing_rows()] == ["three"]
    assert probe.panel._marks == set()
    assert "[ ]" not in probe.panel.render(100, 24).plain


def _failed_row(name: str) -> dict[str, object]:
    return {
        "material_id": name,
        "group_id": name,
        "name": f"{name}.mkv",
        "stage": "waiting",
        "reason": "processing_failed",
        "run_id": "run",
        "state": "failed",
        "attention": True,
    }


def test_a_marks_every_processing_row_and_a_second_a_none(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_download")
    _listed_downloads(probe, _download(), _download("other", "two"))
    probe.panel.handle_key("text:a")
    assert len(probe.panel._marks) == 2
    probe.panel.handle_key("text:a")
    assert probe.panel._marks == set()


def test_p_retries_every_marked_row_that_can_be_retried_and_counts_a_refusal(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_download")
    ordered: Mapping[str, object] = {**_download("dead", "dead"), "acquisition_state": "failed", "admission_id": "a-1"}
    _listed_downloads(probe, _failed_row("one"), _download(), ordered, _failed_row("two"))
    probe.panel.handle_key("text:a")
    probe.panel.handle_key("text:p")
    asked: list[object] = []

    def propose(identifier: str) -> RetryProposal:
        asked.append(identifier)
        raise ControlError("busy", reason="group_processing", answered=True)

    session: ResidentSession = cast(
        "ResidentSession",
        SimpleNamespace(retry_proposal=propose, command=lambda kind, payload: asked.append((kind, payload))),
    )
    with pytest.raises(ValueError, match="Ponowiono 1 z 3 · Ten odcinek jest już przetwarzany"):
        cast("Callable[[ResidentSession], object]", probe.work[-1])(session)
    assert asked == [("episode_reorder", {"admission_id": "a-1"}), "one", "two"]
    assert probe.panel._marks == set()


def test_p_with_nothing_to_retry_says_so(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_download")
    probe.panel.handle_key("text:p")
    assert probe.work == []
    assert "Nie ma tu czego ponawiać" in probe.panel.render(100, 24).plain


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (_download("hash", "one"), "Del anuluje całą paczkę · 3 odcinki"),
        ({**_failed_row("one"), "retry_at": "2026-12-21T12:10:00+00:00"}, None),
    ],
)
def test_a_row_of_a_pack_says_how_many_episodes_one_del_takes(row: Mapping[str, object], expected: str | None) -> None:
    line: Text | None = processing_module.shared_removal(row, 3 if expected else 1)
    assert (None if line is None else line.plain) == expected


def test_a_cancelled_pack_is_counted_in_its_notice(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_download")
    _listed_downloads(probe, _download(), _download(material="two"), _download("other", "three"))
    assert "Del anuluje całą paczkę · 2 odcinki" in probe.panel.render(100, 24).plain
    target: tuple[str, str] = ("info_hash", "hash")
    probe.panel._parent = cast("ResidentSession", _Library())
    probe.panel._removals["del"] = Removal(single=False)
    StateController._cancel_hidden(probe.panel, (target,), "del", {target: ("one", "two")})
    assert "Anulowano 2 · Ctrl+Z cofnij" in probe.panel.render(100, 24).plain


@pytest.mark.parametrize(
    ("row", "label", "target"),
    [
        ({**_download(), "acquisition_state": "admitted", "state": None}, "Zlecono", ("info_hash", "hash")),
        ({**_download(), "acquisition_state": "failed", "state": None}, "Błąd pobierania", ("info_hash", "hash")),
        (
            {**_download(), "acquisition_state": "uncertain", "admission_id": "a-1", "state": None},
            "qBittorrent go nie widzi",
            ("info_hash", "hash"),
        ),
        (
            {**_download(), "stage": "waiting", "reason": "publication_failed", "handed_off": False},
            "Błąd zapisu",
            ("info_hash", "hash"),
        ),
        (
            {**_download(), "stage": "waiting", "reason": "episode_name_waiting", "handed_off": False},
            "Czeka na AniList",
            ("info_hash", "hash"),
        ),
        (
            {**_download(), "stage": "waiting", "reason": "preparing", "handed_off": True, "set_id": "set"},
            "Przygotowanie",
            "set",
        ),
        ({**_failed_row("x"), "reason": "subtitle_source_missing", "set_id": "set"}, "Brak napisów", "set"),
        ({**_failed_row("x"), "reason": "cancelled_left", "set_id": "set"}, "Zostało po anulowaniu", "set"),
    ],
)
def test_del_works_in_every_state_of_a_row(
    build: Callable[[str], _Probe], row: Mapping[str, object], label: str, target: tuple[str, str] | str
) -> None:
    probe: _Probe = build("processing_download")
    _listed_downloads(probe, row)
    assert download_progress(row, {}, connected=True)[0] == label
    assert label in probe.panel.render(100, 24).plain
    assert ("Del", "usuń") in probe.panel._actions().footer
    probe.panel.handle_key("delete")
    assert (probe.panel._cancelled, list(probe.panel._hidden)) == (
        (set(), [target]) if isinstance(target, str) else ({target}, [])
    )
    assert probe.panel._processing_rows() == []


def test_del_on_a_row_that_cannot_go_says_why(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_download")
    _listed_downloads(probe, {**_download(), "stage": "waiting", "reason": "preparing", "handed_off": True})
    probe.panel.handle_key("delete")
    assert "Pliki tej pozycji są jeszcze sprawdzane" in probe.panel.render(100, 24).plain
    assert len(probe.panel._processing_rows()) == 1


def _undone(build: Callable[[str], _Probe], answer: UndoneRemoval | ControlError) -> str:
    probe: _Probe = build("processing_download")

    def undo(*, processing: bool) -> UndoneRemoval:
        assert processing
        if isinstance(answer, ControlError):
            raise answer
        return answer

    session: ResidentSession = cast("ResidentSession", SimpleNamespace(undo_removal=undo, close=lambda: None))
    probe.panel._parent = cast("ResidentSession", SimpleNamespace(new_session=lambda: session))
    probe.panel.handle_key("undo")
    for thread in threading.enumerate():
        if thread.name == "anishift-library-undo":
            thread.join(HANG_GUARD_S)
    return probe.panel._notice


@pytest.mark.parametrize(
    ("answer", "notice"),
    [
        (UndoneRemoval(ordered=1), "Zamówiono ponownie · 1 odcinek"),
        (
            UndoneRemoval(ordered=2, problem="episode_admitted"),
            "Zamówiono ponownie · 2 odcinki · Odcinek jest już zlecony",
        ),
        (UndoneRemoval("operation"), ""),
        (UndoneRemoval(problem="episode_ready"), "Odcinek był już gotowy · nie ma czego cofać"),
        (
            UndoneRemoval(problem="order_failed_before"),
            "To pobieranie nie udało się już wcześniej · zamów odcinek ponownie w Anime",
        ),
        (
            ControlError("busy", reason="library_deleting", answered=True),
            "Usuwanie jeszcze trwa · naciśnij Ctrl+Z po jego końcu",
        ),
        (
            ControlError("busy", reason="undo_cancelling", answered=True),
            "Anulowanie jeszcze trwa · naciśnij Ctrl+Z za chwilę",
        ),
        (ControlError("none", reason="undo_nothing", answered=True), "Nie ma czego cofnąć w Przetwarzaniu"),
    ],
)
def test_ctrl_z_in_processing_says_what_it_took_back_or_why_not(
    build: Callable[[str], _Probe], answer: UndoneRemoval | ControlError, notice: str
) -> None:
    assert _undone(build, answer) == notice


@pytest.mark.parametrize("waiting", ["deleting", "cancelling"])
def test_ctrl_z_during_a_removal_is_answered_instead_of_lost(build: Callable[[str], _Probe], waiting: str) -> None:
    probe: _Probe = build("processing_download")
    if waiting == "deleting":
        probe.panel._hidden = {"set": ""}
    else:
        probe.panel.handle_key("delete")
    probe.panel.handle_key("undo")
    assert "Usuwanie jeszcze trwa" in probe.panel.render(100, 24).plain
    assert not probe.panel._undoing


@pytest.mark.parametrize("key", ["space", "text:w"])
@pytest.mark.parametrize(("paused", "word"), [(False, "Wstrzymano"), (True, "Wznowiono")])
def test_pausing_a_subscription_names_it_and_its_new_state(
    monkeypatch: pytest.MonkeyPatch, key: str, *, paused: bool, word: str
) -> None:
    owner: _Library = _Library()
    row: Mapping[str, object] = {"subscription_id": "a", "anilist_id": 1, "title": "Slime", "paused": paused}
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    panel: StateController = StateController(cast("ResidentSession", owner), lambda: None)
    panel._snapshot = {"auto_enabled": True}
    panel._subscriptions = [row]
    try:
        panel.handle_key(key)
        for thread in threading.enumerate():
            if thread.name == "anishift-state-action":
                thread.join(HANG_GUARD_S)
        assert owner.calls == [("subscription_resume" if paused else "subscription_pause", {"subscription_id": "a"})]
        panel._receive(cast("ResidentSession", owner), {"event": "state_changed", "payload": {"auto_enabled": True}})
        assert panel._notice == f"{word} · Slime"
    finally:
        panel.close()
        panel._thread.join(HANG_GUARD_S)


def test_p_on_an_episode_the_owner_cancelled_opens_its_releases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    owner: episodes._ChoiceOwner = episodes._ChoiceOwner()
    owner.statuses[3] = EpisodeStatus(EpisodeKey(1, 3), "not_ordered", "subscription_cancelled")
    probe: _Probe = _episodes_at(monkeypatch, 2, owner)
    assert "Anulowane" in probe.panel.render(100, 30).plain
    assert ("P", "ponownie") in _listed(probe)
    probe.panel.handle_key("text:p")
    episodes._settle(probe.anime)
    assert probe.anime._screen is _Screen.CANDIDATES


def test_a_cancelled_row_stays_hidden_until_the_owner_drops_it(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_download")
    session: ResidentSession = cast("ResidentSession", _Library())
    probe.panel.handle_key("delete")
    probe.panel._receive(session, {"event": "state_changed", "payload": {"materials": [_download()]}})
    assert probe.panel._cancelled == {("info_hash", "hash")}
    assert probe.panel._processing_rows() == []
    probe.panel._receive(session, {"event": "state_changed", "payload": {"materials": []}})
    assert probe.panel._cancelled == set()


def test_entering_the_anime_tab_rereads_the_episode_states(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = build("processing_download")
    reads: list[bool] = []
    monkeypatch.setattr(probe.anime, "reread_episode_states", lambda: reads.append(True))
    probe.panel._switch_tab(_Tab.FILES)
    assert reads == []
    probe.panel._switch_tab(_Tab.ANIME)
    assert reads == [True]


@pytest.mark.parametrize(
    ("count", "form"),
    [(1, "1 materiał"), (2, "2 materiały"), (5, "5 materiałów"), (12, "12 materiałów"), (22, "22 materiały")],
)
def test_processing_texts_count_materials_in_polish(count: int, form: str) -> None:
    groups: list[str] = [f"group-{index}" for index in range(count)]
    proposal: RetryProposal = RetryProposal("retry", "resume", tuple(groups))
    assert processing_module.retry_entry(proposal) == f"Dokończ całe zapisane zlecenie · {form} · podgląd"


def test_every_footer_and_status_hint_is_a_click_on_its_key_and_plain_words_are_not() -> None:
    footer: Text = mark_keys(Text("Enter szczegóły · D dodaj · W wstrzymaj · ? klawisze · Esc wróć · Ctrl+Z cofnij"))
    status: Text = mark_keys(Text("Automat: praca · w kolejce 2 · O wyłącz"))

    def key(line: Text, label: str) -> str:
        return click_at(line, TextPoint(0, line.plain.index(label))).key

    assert [key(footer, label) for label in ("Enter", "D ", "W ", "? ", "Esc", "Ctrl")] == [
        "enter",
        "text:d",
        "text:w",
        "text:?",
        "escape",
        "undo",
    ]
    assert [key(status, label) for label in ("Automat", "w kolejce", "O ")] == ["", "", "text:o"]


@pytest.mark.parametrize("name", ["query", "titles"])
def test_a_click_on_the_status_o_hint_in_anime_toggles_the_automation_even_beside_a_search_field(
    build: Callable[[str], _Probe], name: str
) -> None:
    probe: _Probe = build(name)
    probe.panel.handle_key("text:x")
    typed: str = probe.anime._query
    frame: Text = probe.panel.render(80, 24)
    lines: list[str] = frame.plain.split("\n")
    row: int = next(index for index, line in enumerate(lines) if "O wyłącz" in line)
    column: int = lines[row].index("O wyłącz")

    pressed: Click | None = probe.panel.mouse(
        MouseEvent(Point(column, row), MouseEventType.MOUSE_DOWN, MouseButton.LEFT, frozenset())
    )
    clicked: Click = click_at(frame, TextPoint(row, column))
    probe.panel.handle_key(clicked.key)

    assert pressed is None
    assert clicked == Click(ClickKind.KEY, key="automation")
    assert probe.anime._query == typed
    assert len(probe.work) == 1


def test_a_drag_over_the_search_text_selects_it_in_the_field_so_backspace_clears_it(
    build: Callable[[str], _Probe],
) -> None:
    probe: _Probe = build("query")
    for key in ("text:slime", "escape"):
        probe.panel.handle_key(key)
    frame: Text = probe.panel.render(80, 24)
    lines: list[str] = frame.plain.split("\n")
    row: int = next(index for index, line in enumerate(lines) if f"{POINTER} slime" in line)
    start: int = lines[row].index("slime")
    click: Click | None = None
    for kind, column in (
        (MouseEventType.MOUSE_DOWN, start),
        (MouseEventType.MOUSE_MOVE, start + 4),
        (MouseEventType.MOUSE_UP, start + 5),
    ):
        click = probe.panel.mouse(MouseEvent(Point(column, row), kind, MouseButton.LEFT, frozenset()))

    assert click == Click(ClickKind.FIELD, 5, anchor=0)
    assert probe.anime._view.selection is None
    probe.panel.place(click.value, click.anchor)
    probe.panel.handle_key("backspace")

    assert probe.anime._query == ""


def test_a_drag_in_a_scrolled_field_keeps_its_starting_character_across_redraws() -> None:
    field: TextInput = TextInput("abcdefghijklmnopqrst")
    gesture: PointerGesture = PointerGesture()

    def step(kind: MouseEventType, column: int) -> Click:
        found: Gesture | None = gesture.track(MouseEvent(Point(column, 0), kind, MouseButton.LEFT, frozenset()))
        assert found is not None
        click: Click = gesture.resolve(field.render(10), found)
        if click.kind is ClickKind.FIELD:
            field.place(click.value, click.anchor)
        return click

    step(MouseEventType.MOUSE_DOWN, 9)
    step(MouseEventType.MOUSE_MOVE, 8)
    released: Click = step(MouseEventType.MOUSE_UP, 8)

    assert released.anchor == 20
    assert field.selection_range == (released.value, 20)


def test_the_status_line_tells_the_queue_from_materials_that_wait_for_the_user(
    build: Callable[[str], _Probe],
) -> None:
    probe: _Probe = build("processing_empty")
    probe.panel._snapshot = {
        **probe.panel._snapshot,
        "auto_enabled": True,
        "material_counts": {"downloading": 0, "processing": 0, "waiting": 1, "attention": 2},
    }

    assert "w kolejce 1 · do sprawdzenia 2" in probe.panel._global_status(120)


@pytest.mark.parametrize(
    ("reason", "label"),
    [("subtitle_source_missing", "Brak napisów"), ("video_missing", "Brak wideo"), ("unknown", "Do sprawdzenia")],
)
def test_a_material_waiting_for_the_user_names_its_cause(reason: str, label: str) -> None:
    item: dict[str, object] = {"stage": "waiting", "reason": reason, "attention": True}

    assert download_progress(item, {}, connected=True) == (label, None)


@pytest.mark.parametrize(
    ("problem", "label"),
    [
        ("This download no longer matches its saved file selection or folder", "Pliki się zmieniły"),
        ("Something new and unknown", "Do sprawdzenia"),
    ],
)
def test_a_download_problem_names_its_cause_in_short(problem: str, label: str) -> None:
    item: dict[str, object] = {"stage": "download", "problem": problem}

    assert download_progress(item, {}, connected=True) == (label, None)


def test_work_waiting_for_its_repeat_names_the_time_or_the_pause_and_can_be_cancelled() -> None:
    moment: str = "2026-12-21T12:10:00+00:00"
    item: dict[str, object] = {
        "stage": "waiting",
        "reason": "processing_failed",
        "attention": True,
        "retry_at": moment,
        "run_id": "run",
    }

    assert download_progress(item, {}, connected=True) == (f"Ponowię o {clock_time(moment)}", None)
    assert download_progress(item, {"paused": True}, connected=True) == ("Wstrzymane", None)
    assert processing_module.cancel_target(item) == ("run_id", "run")
    assert processing_module.cancel_target({**item, "set_id": "set"}) is None


def test_every_short_download_problem_matches_an_owner_sentence() -> None:
    owner: set[str] = {
        automation_module._STATE_NOT_SAVED,
        automation_module._UNREADABLE_DESTINATION,
        automation_module._OCCUPIED_DESTINATION,
        automation_module._NO_FILE_LIST,
        automation_module._SELECTION_MISMATCH,
        automation_module._SEND_UNCONFIRMED,
        automation_module._METADATA_STOPPED,
        automation_module._SELECTION_FAILED,
        INSPECTION_FAILED,
    }

    assert set(processing_module._DOWNLOAD_PROBLEMS) == owner


def test_only_files_to_check_leave_the_automation_idle_but_listed(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_empty")
    material: dict[str, object] = {
        "material_id": "a",
        "group_id": "a",
        "name": "Odcinek.mkv",
        "stage": "waiting",
        "reason": "subtitle_source_missing",
        "attention": True,
    }
    probe.panel._snapshot = {
        **probe.panel._snapshot,
        "auto_enabled": True,
        "materials": [material],
        "material_counts": {"downloading": 0, "processing": 0, "waiting": 0, "attention": 1},
    }
    frame: str = probe.panel.render(100, 24).plain

    assert probe.panel._global_status(120).startswith("Automat: bezczynny · do sprawdzenia 1")
    assert "Odcinek.mkv" in frame
    assert "Brak napisów" in frame


@pytest.mark.parametrize("name", sorted(_ACTIONS))
def test_every_action_a_screen_lists_explains_itself_in_the_help(build: Callable[[str], _Probe], name: str) -> None:
    missing: list[Action] = [
        action for action in (*_listed(build(name)), *EVERYWHERE) if action not in actions_module._DESCRIPTIONS
    ]

    assert missing == []


def test_the_help_is_a_table_of_keys_and_what_they_do() -> None:
    lines: tuple[str, ...] = help_lines((("Enter", "szczegóły"), ("Ctrl+Z", "cofnij")), 80)

    assert lines == (
        "Ten ekran",
        "  Enter   szczegóły  Otwiera listę odcinków wybranej subskrypcji",
        "  Ctrl+Z  cofnij     Cofa ostatnie usunięcie albo anulowanie",
        "Wszędzie",
        "  ↑↓      wybierz    Przesuwa kursor po liście",
        "  ←→ Tab  zakładki   Przełącza zakładki panelu",
        "  O       automat    Włącza albo wyłącza cały automat",
        "  K       okładki    Pokazuje albo chowa okładki we wszystkich widokach",
        "  L       log        Pokazuje na żywo ostatnie wpisy logu AniShift",
        "  Esc     wróć       Wraca poziom wyżej",
    )


def test_footers_name_opening_actions_only_where_something_opens() -> None:
    assert [key for key, _label in history_actions(listed=False).footer] == ["/"]
    assert [key for key, _label in history_actions(listed=True).footer] == ["Enter", "P", "/"]
    assert [key for key, _label in detail_actions(openable=False).footer] == ["Del"]
    assert [key for key, _label in detail_actions(openable=True).footer] == ["Enter", "F", "Del"]
    old: dict[str, object] = {"subscription_id": "a", "anilist_id": None, "title": "Old"}
    assert [key for key, _label in subscription_actions(old, loaded=True).footer] == ["D", "W"]
    assert [key for key, _label in subscription_actions({**old, "anilist_id": 7}, loaded=True).footer] == [
        "Enter",
        "D",
        "W",
    ]


def test_a_deletion_notice_offers_its_undo_as_a_click_and_keeps_its_title_plain() -> None:
    notice: Text = mark_keys(Text("Usunięto W toku · Ctrl+Z cofnij"), only=ACTION_NOTICES)

    assert click_at(notice, TextPoint(0, notice.plain.index("W toku"))) == Click()
    assert click_at(notice, TextPoint(0, notice.plain.index("Ctrl+Z"))) == Click(ClickKind.KEY, key="undo")


def test_a_narrow_footer_drops_actions_from_the_end_and_keeps_help_and_back(build: Callable[[str], _Probe]) -> None:
    actions: ScreenActions = ScreenActions((("Del", "usuń"), ("W", "wstrzymaj"), ("H", "historia")))
    assert pack_footer(footer_segments(actions), 21) == ("Del usuń · ? klawisze", "Esc wróć")
    lines: list[str] = [line.strip() for line in build("processing_download").panel.render(30, 24).plain.splitlines()]
    assert "Del usuń · W wstrzymaj" in lines
    assert "? klawisze · Esc wróć" in lines
    assert not any("H historia" in line for line in lines)


def test_an_arriving_retry_proposal_closes_the_help_block(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("history")
    probe.panel.handle_key("text:p")
    load: Callable[[ResidentSession], object] = cast("Callable[[ResidentSession], object]", probe.work[-1])
    probe.panel.handle_key("text:?")
    assert probe.panel._help
    proposal: RetryProposal = RetryProposal("material", "manual", ("group",))
    load(cast("ResidentSession", SimpleNamespace(retry_proposal=lambda identifier: proposal)))
    assert probe.panel._retry == proposal
    assert not probe.panel._help
    assert "Enter przygotuj · Esc wróć" in probe.panel.render(80, 24).plain


@pytest.mark.parametrize(("key", "tab"), [("left", _Tab.LIST), ("right", _Tab.PROGRESS)])
def test_a_new_panel_opens_on_subscriptions_between_the_list_and_processing(
    monkeypatch: pytest.MonkeyPatch, key: str, tab: int
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    panel: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    try:
        assert panel._tab == _Tab.SUBSCRIPTIONS
        panel.handle_key(key)
        assert panel._tab == tab
    finally:
        panel.close()
        panel._thread.join(HANG_GUARD_S)


@pytest.mark.parametrize("name", ["subscriptions", "subscriptions_empty", "u08"])
def test_the_search_opened_from_subscriptions_behaves_like_the_anime_tab_search(
    build: Callable[[str], _Probe], name: str
) -> None:
    probe: _Probe = build(name)
    for key in ("text:/", "text:slime"):
        probe.panel.handle_key(key)
    assert probe.panel.handle_key("escape") is StateResult.CONTINUE
    assert probe.panel._tab == _Tab.ANIME
    assert probe.anime._screen is _Screen.QUERY
    assert not probe.anime.input_focused
    assert probe.anime._query == "slime"
    assert not probe.anime.in_subscriptions
    assert probe.panel.handle_key("escape") is StateResult.HOME


@pytest.mark.parametrize(
    "name",
    [
        "titles",
        "entries",
        "episodes",
        "episodes_file",
        "candidates",
        "files",
        "draft",
        "busy",
        "problem",
        "u08",
        "u08_extra",
    ],
)
def test_backspace_goes_back_like_escape_on_every_anime_screen_but_the_query(
    build: Callable[[str], _Probe], name: str
) -> None:
    escaped: _Probe = build(name)
    expected: StateResult = escaped.panel.handle_key("escape")
    episodes._settle(escaped.anime)
    erased: _Probe = build(name)
    before: tuple[object, ...] = _state(erased)
    assert erased.panel.handle_key("backspace") is expected
    episodes._settle(erased.anime)
    assert _state(erased) == _state(escaped)
    assert _state(erased) != before


@pytest.mark.parametrize(
    ("name", "keys", "text"),
    [
        ("query", (), ""),
        ("query", ("text:/", "text:slime"), "slim"),
        ("titles", ("escape",), "slim"),
        ("subscriptions", ("text:/", "text:slime", "escape"), "slim"),
    ],
)
def test_backspace_on_the_query_types_into_it_instead_of_leaving(
    build: Callable[[str], _Probe], name: str, keys: tuple[str, ...], text: str
) -> None:
    probe: _Probe = build(name)
    for key in keys:
        probe.panel.handle_key(key)
    assert probe.anime._screen is _Screen.QUERY
    assert probe.panel.handle_key("backspace") is StateResult.CONTINUE
    assert probe.panel._tab == _Tab.ANIME
    assert probe.anime._screen is _Screen.QUERY
    assert probe.anime.input_focused
    assert probe.anime._query == text


def test_backspace_edits_the_episode_range(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("episodes")
    for key in ("text:z", "text:1", "text:-", "text:3"):
        probe.panel.handle_key(key)
    assert probe.panel.handle_key("backspace") is StateResult.CONTINUE
    assert probe.anime._range == "1-"
    assert probe.anime._screen is _Screen.EPISODES


def test_backspace_edits_the_history_search(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("history")
    for key in ("text:/", "text:ab"):
        probe.panel.handle_key(key)
    assert probe.panel.handle_key("backspace") is StateResult.CONTINUE
    assert probe.panel._history_input is not None
    assert probe.panel._history_input.text == "a"
    assert probe.panel._history_open


@pytest.mark.parametrize("key", ["escape", "backspace"])
def test_escape_or_backspace_closes_the_retry_proposal(build: Callable[[str], _Probe], key: str) -> None:
    probe: _Probe = build("history")
    probe.panel.handle_key("text:p")
    load: Callable[[ResidentSession], object] = cast("Callable[[ResidentSession], object]", probe.work[-1])
    proposal: RetryProposal = RetryProposal("material", "manual", ("group",))
    load(cast("ResidentSession", SimpleNamespace(retry_proposal=lambda identifier: proposal)))
    assert probe.panel._retry == proposal
    assert probe.panel.handle_key(key) is StateResult.CONTINUE
    assert probe.panel._retry is None
    assert probe.panel._history_open


class _RetrySession:
    def __init__(self, proposal: RetryProposal) -> None:
        self.proposal: RetryProposal = proposal
        self.calls: list[tuple[str, object]] = []

    def retry_proposal(self, identifier: str) -> RetryProposal:
        self.calls.append(("retry_proposal", identifier))
        return self.proposal

    def reserve(self, group_ids: tuple[str, ...]) -> None:
        self.calls.append(("reserve", tuple(group_ids)))

    def plan_resume(self, group_ids: tuple[str, ...]) -> str:
        self.calls.append(("plan_resume", tuple(group_ids)))
        return "resume-plan"

    def plan_manual(self, intents: tuple[GroupIntent, ...]) -> str:
        self.calls.append(("plan_manual", tuple(intents)))
        return "manual-plan"

    def start(self, preview: str) -> str:
        self.calls.append(("start", preview))
        return "run"

    def reacquire(self, operation_id: str) -> str:
        self.calls.append(("reacquire", operation_id))
        return operation_id


def _retried(probe: _Probe, proposal: RetryProposal) -> list[tuple[str, object]]:
    session: _RetrySession = _RetrySession(proposal)
    cast("Callable[[ResidentSession], object]", probe.work[-1])(cast("ResidentSession", session))
    assert probe.panel._retry is None
    assert "Enter przygotuj" not in probe.panel.render(80, 24).plain
    return session.calls


def _resumed(group: str) -> RetryProposal:
    return RetryProposal(group, "resume", (group,))


@pytest.mark.parametrize("key", ["text:d", "text:p"])
def test_d_or_p_on_a_failed_episode_with_its_source_retries_its_processing_at_once_instead_of_a_download(
    build: Callable[[str], _Probe], key: str
) -> None:
    probe: _Probe = build("episodes_failed")
    owner: episodes._ChoiceOwner = cast("episodes._ChoiceOwner", probe.owner)
    calls: int = len(owner.calls)
    probe.panel.handle_key(key)
    _settle(probe)
    assert probe.panel._tab == _Tab.PROGRESS
    assert owner.batches == []
    assert not [call for call in owner.calls[calls:] if call[0] in {"offer", "repeat"}]
    assert _retried(probe, _resumed("group-3")) == [
        ("retry_proposal", "group-3"),
        ("reserve", ("group-3",)),
        ("plan_resume", ("group-3",)),
        ("start", "resume-plan"),
    ]


def test_a_failed_episode_is_left_out_of_a_marked_download(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("episodes_failed")
    owner: episodes._ChoiceOwner = cast("episodes._ChoiceOwner", probe.owner)
    probe.panel.handle_key("text:a")
    assert 3 not in probe.anime._episode_marks
    probe.panel.handle_key("text:d")
    _settle(probe)
    assert owner.batches
    assert all(EpisodeKey(1, 3) not in keys for keys, _command in owner.batches)
    assert probe.panel._tab == _Tab.ANIME
    assert probe.work == []


def test_d_on_a_failed_episode_lands_on_its_processing_row_with_history_closed(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("episodes_failed")
    probe.panel._snapshot = {**probe.panel._snapshot, "materials": [_download(), {**_failed(), "group_id": "group-3"}]}
    probe.panel._history_open = True
    probe.panel.handle_key("text:d")
    assert probe.panel._tab == _Tab.PROGRESS
    assert not probe.panel._history_open
    assert probe.panel._selected == 1
    assert _retried(probe, _resumed("group-3"))[0] == ("retry_proposal", "group-3")


def test_d_downloads_a_failed_episode_again_once_its_retry_group_is_gone(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("episodes_failed")
    owner: episodes._ChoiceOwner = cast("episodes._ChoiceOwner", probe.owner)
    probe.anime._episode_states[EpisodeKey(1, 3)] = EpisodeStatus(EpisodeKey(1, 3), "processing_failed")
    probe.panel.handle_key("text:d")
    _settle(probe)
    assert probe.panel._tab == _Tab.ANIME
    assert probe.work == []
    assert [keys for keys, _command in owner.batches] == [(EpisodeKey(1, 3),)]


def test_space_on_a_failed_episode_names_its_retry(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("episodes_failed")
    probe.panel.handle_key("space")
    assert probe.anime._episode_marks == set()
    assert probe.anime._notice == "Błąd przetwarzania · P ponów"


def test_a_failed_material_stays_in_processing_and_p_resumes_it_at_once(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_failed")
    frame: str = probe.panel.render(80, 24).plain
    assert "Slime - 03.mkv" in frame
    assert "Błąd" in frame
    assert "do sprawdzenia 1" in frame
    probe.panel.handle_key("text:p")
    assert _retried(probe, _resumed("group")) == [
        ("retry_proposal", "group"),
        ("reserve", ("group",)),
        ("plan_resume", ("group",)),
        ("start", "resume-plan"),
    ]


def test_p_on_a_failed_material_without_a_resumable_run_repeats_its_saved_choices(
    build: Callable[[str], _Probe],
) -> None:
    probe: _Probe = build("processing_failed")
    probe.panel.handle_key("text:p")
    intent: GroupIntent = GroupIntent("group", RunMode.MANUAL, ProductIntent(frozenset({ProductKind.FULL_PL})))
    assert _retried(probe, RetryProposal("group", "manual", ("group",), (intent,))) == [
        ("retry_proposal", "group"),
        ("reserve", ("group",)),
        ("plan_manual", (intent,)),
        ("start", "manual-plan"),
    ]


def test_p_on_a_failed_material_without_saved_choices_names_the_manual_route(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_failed")
    probe.panel.handle_key("text:p")
    with pytest.raises(ValueError, match="Ręcznym"):
        _retried(probe, RetryProposal("group", "manual", ("group",)))


@pytest.mark.parametrize("name", ["processing_download", "processing_run"])
def test_del_on_an_active_processing_row_cancels_instead_of_recycling(
    build: Callable[[str], _Probe], name: str
) -> None:
    probe: _Probe = build(name)
    assert ("Del", "usuń") in probe.panel._actions().listed
    probe.panel.handle_key("delete")
    assert probe.panel._hidden == {}
    assert probe.panel._cancelled != set()


def test_ctrl_z_in_processing_asks_the_owner_to_restore_the_latest_deletion(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("processing_failed")
    undone: list[bool] = []

    def undo(*, processing: bool) -> UndoneRemoval:
        undone.append(processing)
        return UndoneRemoval()

    session: ResidentSession = cast("ResidentSession", SimpleNamespace(undo_removal=undo, close=lambda: None))
    probe.panel._parent = cast("ResidentSession", SimpleNamespace(new_session=lambda: session))
    probe.panel.handle_key("undo")
    for thread in threading.enumerate():
        if thread.name == "anishift-library-undo":
            thread.join(HANG_GUARD_S)
    assert undone == [True]
    assert probe.work == []


def _settle(probe: _Probe) -> None:
    if probe.panel._anime is not None:
        episodes._settle(probe.panel._anime)


def _frozen(probe: _Probe) -> _Probe:
    now: float = time()
    probe.anime._clock = lambda: now
    return probe


def _app(monkeypatch: pytest.MonkeyPatch, probe: _Probe) -> interactive_app._InteractiveApplication:
    application, _copied = _application(monkeypatch, interactive_app._ViewMode.STATE)
    application._frame_selection = FrameSelection(clock=lambda: 0.0)
    application._state = probe.panel
    return application


def _cursor_point(frame: Text, probe: _Probe) -> Point:
    cursor: int = probe.anime._view.cursor if probe.panel._tab == _Tab.ANIME else probe.panel._selected
    lines: list[str] = frame.plain.split("\n")
    row: int = next(row for row in range(len(lines)) if _row_at(frame, row) == cursor)
    return Point(len(lines[row]) - len(lines[row].lstrip()), row)


def _label_point(frame: Text, label: str, line_mark: str) -> Point:
    lines: list[str] = frame.plain.split("\n")
    row: int = next(row for row, line in enumerate(lines) if line_mark in line)
    return Point(Text(lines[row][: lines[row].index(label)]).cell_len, row)


def _tab_point(frame: Text, tab: int) -> Point:
    return _label_point(frame, state_module._TABS[tab], " · ".join(state_module._TABS))


def _right_click(application: interactive_app._InteractiveApplication, point: Point) -> None:
    application._handle_mouse(MouseEvent(point, MouseEventType.MOUSE_DOWN, MouseButton.RIGHT, frozenset()))


@pytest.mark.parametrize(
    "name",
    [
        "titles",
        "entries",
        "episodes",
        "episodes_file",
        "candidates",
        "files",
        "draft",
        "u08",
        "u08_ready",
        "u08_extra",
        "subscriptions",
        "processing_download",
        "history",
        "library",
        "library_details",
    ],
)
def test_a_double_click_on_the_cursor_row_does_what_enter_does(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    pressed: _Probe = _frozen(build(name))
    pressed.panel.handle_key("enter")
    _settle(pressed)
    clicked: _Probe = _frozen(build(name))
    application: interactive_app._InteractiveApplication = _app(monkeypatch, clicked)
    point: Point = _cursor_point(application._render_frame(80, 24), clicked)

    _click(application, point)
    _click(application, point)
    _settle(clicked)

    assert _state(clicked) == _state(pressed)


@pytest.mark.parametrize(
    ("name", "keys", "tab"),
    [
        ("library", (), _Tab.ANIME),
        ("library", (), _Tab.SUBSCRIPTIONS),
        ("library", (), _Tab.PROGRESS),
        ("subscriptions", (), _Tab.FILES),
        ("query", ("text:/", "text:slime"), _Tab.FILES),
        ("history", ("text:/",), _Tab.PROGRESS),
    ],
)
def test_a_click_on_a_tab_name_switches_exactly_where_tab_switches(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, name: str, keys: tuple[str, ...], tab: int
) -> None:
    probe: _Probe = build(name)
    for key in keys:
        probe.panel.handle_key(key)
    start: int = probe.panel._shown_tab()
    tabbed: _Probe = build(name)
    for key in (*keys, "tab"):
        tabbed.panel.handle_key(key)
    switches: bool = tabbed.panel._shown_tab() != start
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)

    _click(application, _tab_point(application._render_frame(80, 24), tab))

    assert probe.panel._shown_tab() == (tab if switches else start)
    assert switches == (name != "history")


def test_a_click_on_the_narrow_tab_arrows_moves_to_the_neighbouring_tabs(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = build("library")
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    _click(application, _label_point(application._render_frame(40, 24), "←", "(5/5)"))
    left: int = probe.panel._tab
    _click(application, _label_point(application._render_frame(40, 24), "→", "(4/5)"))

    assert left == _Tab.PROGRESS
    assert probe.panel._tab == _Tab.FILES


@pytest.mark.parametrize(
    ("name", "label", "escapes"),
    [
        ("history", "Przetwarzanie", 1),
        ("library_details", "Biblioteka", 2),
        ("library_episodes", "Biblioteka", 1),
        ("candidates", "Anime", 2),
        ("u08", "Subskrypcje", 1),
        ("draft", "Nowa subskrypcja", 1),
    ],
)
def test_a_click_on_an_earlier_crumb_goes_back_by_escape_until_that_level(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, name: str, label: str, escapes: int
) -> None:
    escaped: _Probe = build(name)
    before: tuple[object, ...] = _state(escaped)
    for _escape in range(escapes):
        escaped.panel.handle_key("escape")
        _settle(escaped)
    probe: _Probe = build(name)
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    current: Point = _label_point(application._render_frame(80, 24), probe.panel.breadcrumb()[-1], CRUMB_SEPARATOR)

    _click(application, current)
    unchanged: tuple[object, ...] = _state(probe)
    _click(application, _label_point(application._render_frame(80, 24), label, f"{label}{CRUMB_SEPARATOR}"))
    _settle(probe)

    assert unchanged == before
    assert _state(probe) == _state(escaped)
    assert _state(probe) != before


@pytest.mark.parametrize(
    ("name", "tab"),
    [
        ("history", _Tab.PROGRESS),
        ("library_details", _Tab.FILES),
        ("candidates", _Tab.ANIME),
        ("u08", _Tab.SUBSCRIPTIONS),
    ],
)
def test_a_click_on_the_shown_tab_below_its_list_goes_back_like_its_first_crumb(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, name: str, tab: int
) -> None:
    crumbed: _Probe = build(name)
    label: str = crumbed.panel.breadcrumb()[0]
    first: interactive_app._InteractiveApplication = _app(monkeypatch, crumbed)
    _click(first, _label_point(first._render_frame(80, 24), label, f"{label}{CRUMB_SEPARATOR}"))
    _settle(crumbed)
    probe: _Probe = build(name)
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    before: tuple[object, ...] = _state(probe)

    _click(application, _tab_point(application._render_frame(80, 24), tab))
    _settle(probe)

    assert _state(probe) == _state(crumbed)
    assert _state(probe) != before


def _copying_app(
    monkeypatch: pytest.MonkeyPatch, probe: _Probe
) -> tuple[interactive_app._InteractiveApplication, list[str]]:
    application, copied = _application(monkeypatch, interactive_app._ViewMode.STATE)
    application._state = probe.panel

    def clipboard(value: str) -> bool:
        copied.append(value)
        return True

    probe.anime._panel._clipboard = clipboard
    return application, copied


@pytest.mark.parametrize(
    ("name", "keys"),
    [
        ("titles", ()),
        ("episodes", ()),
        ("episodes", ("text:z",)),
        ("candidates", ()),
        ("draft", ()),
        ("u08", ()),
        ("query", ("text:/", "text:slime")),
        ("history", ()),
        ("history", ("text:/",)),
        ("library_details", ()),
    ],
)
def test_a_right_click_without_a_selection_changes_nothing_also_in_a_focused_field(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, name: str, keys: tuple[str, ...]
) -> None:
    clicked: _Probe = build(name)
    for key in keys:
        clicked.panel.handle_key(key)
    before: tuple[object, ...] = _state(clicked)
    application, copied = _copying_app(monkeypatch, clicked)
    application._render_frame(80, 24)

    _right_click(application, Point(10, 12))
    _settle(clicked)

    assert _state(clicked) == before
    assert copied == []


def test_a_right_click_on_a_tab_list_keeps_the_panel_open(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    application, copied = _copying_app(monkeypatch, build("subscriptions"))
    application._render_frame(80, 24)

    _right_click(application, Point(0, 0))

    assert application._mode is interactive_app._ViewMode.STATE
    assert copied == []


def _drag_cursor_row(application: interactive_app._InteractiveApplication, probe: _Probe) -> None:
    start: Point = _cursor_point(application._render_frame(80, 24), probe)
    _drag(application, start, Point(79, start.y))
    application._render_frame(80, 24)


@pytest.mark.parametrize("name", ["episodes", "draft", "subscriptions", "history", "library"])
def test_a_right_click_anywhere_copies_the_dragged_text_like_the_copy_key_and_drops_the_selection(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    keyed: _Probe = build(name)
    keyed_application, keyed_copied = _copying_app(monkeypatch, keyed)
    _drag_cursor_row(keyed_application, keyed)
    keyed_application._handle_key("copy")
    clicked: _Probe = build(name)
    application, copied = _copying_app(monkeypatch, clicked)
    _drag_cursor_row(application, clicked)

    _right_click(application, Point(0, 0))
    painted: Text = application._render_frame(80, 24)

    assert keyed_copied
    assert copied == keyed_copied
    assert _reversed(painted) == ""
    assert not any(span.style == "reverse" for span in painted.spans)
    assert "Skopiowano zaznaczenie" in painted.plain
    assert application._mode is interactive_app._ViewMode.STATE


def _field(probe: _Probe) -> TextInput:
    if probe.panel._history_input is not None:
        return probe.panel._history_input
    editor: TextInput | None = probe.anime._range_input
    return probe.anime._query_input if editor is None else editor


@pytest.mark.parametrize(
    ("name", "keys", "shown"),
    [
        ("query", ("text:/", "text:slime", "escape"), (f"{POINTER} ", "slime")),
        ("episodes", ("text:z", "text:1-3"), ("Zakres: ", "1-3")),
        ("history", ("text:/", "text:abc"), ("", "abc ")),
    ],
)
def test_a_click_in_a_text_field_focuses_it_and_puts_the_cursor_there_or_at_its_end(
    build: Callable[[str], _Probe],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    keys: tuple[str, ...],
    shown: tuple[str, str],
) -> None:
    before, value = shown
    probe: _Probe = build(name)
    for key in keys:
        probe.panel.handle_key(key)
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    field: Point = _label_point(application._render_frame(80, 24), f"{before}{value}", f"{before}{value}")
    text: str = _field(probe).text

    _click(application, Point(field.x + len(before) + 1, field.y))
    focused: bool = probe.panel._history_input is not None or probe.anime.input_focused
    probe.panel.handle_key("text:Q")
    inserted: str = _field(probe).text
    application._render_frame(80, 24)
    _click(application, Point(79, field.y))
    probe.panel.handle_key("text:E")

    assert focused
    assert inserted == f"{text[0]}Q{text[1:]}"
    assert _field(probe).text == f"{inserted}E"


def _uncertain_release(probe: _Probe) -> _Probe:
    anime: AnimeController = probe.anime
    anime._confirm_choice = anime._release_candidates[0]
    anime._confirm_view = anime._offer_view
    anime._problem = "Wydanie niepewne"
    anime._problem_return = _Screen.CANDIDATES
    anime._screen = _Screen.PROBLEM
    return probe


def _double_click(application: interactive_app._InteractiveApplication, point: Point) -> None:
    _click(application, point)
    _click(application, point)


def test_a_double_click_on_a_problem_text_never_confirms_the_release(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = _uncertain_release(_frozen(build("candidates")))
    owner: episodes._ChoiceOwner = cast("episodes._ChoiceOwner", probe.owner)
    choices: int = len(owner.choices)
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    frame: Text = application._render_frame(80, 24)

    _double_click(application, _label_point(frame, "Wydanie niepewne", "Wydanie niepewne"))
    _settle(probe)

    assert len(owner.choices) == choices
    assert probe.anime._screen is _Screen.PROBLEM


@pytest.mark.parametrize("name", ["titles", "episodes"])
def test_a_double_click_in_the_details_text_only_points_at_a_line(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    probe: _Probe = _frozen(build(name))
    probe.panel.handle_key("text:?")
    before: tuple[object, ...] = _state(probe)
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    frame: Text = application._render_frame(80, 24)
    lines: list[str] = frame.plain.split("\n")
    row: int = next(row for row in range(len(lines)) if _row_at(frame, row) is not None and lines[row].strip())

    _double_click(application, Point(len(lines[row]) - len(lines[row].lstrip()), row))
    _settle(probe)

    assert probe.anime._details_open
    assert _state(probe) == before


@pytest.mark.parametrize("blocked", ["retry", "help"])
def test_a_double_click_on_a_row_that_takes_no_cursor_runs_nothing(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, blocked: str
) -> None:
    probe: _Probe = build("library")
    if blocked == "retry":
        probe.panel._retry = RetryProposal("material", "reacquire", ("group",), operation_id="operation")
    probe.panel._help = blocked == "help"
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    frame: Text = application._render_frame(80, 24)
    row: int = next((row for row in range(24) if _row_at(frame, row) == 0), 12)

    _double_click(application, Point(4, row))

    assert probe.work == []
    assert (probe.panel._retry is not None) == (blocked == "retry")
    assert probe.panel._help == (blocked == "help")


def test_a_click_on_a_row_that_takes_no_cursor_never_arms_a_double_click(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = build("library")
    probe.panel._retry = RetryProposal("material", "reacquire", ("group",), operation_id="operation")
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    point: Point = Point(4, next(row for row in range(24) if _row_at(application._render_frame(80, 24), row) == 0))

    _click(application, point)
    probe.panel._retry = None
    application._render_frame(80, 24)
    _click(application, point)

    assert probe.panel._selected == 0
    assert probe.work == []


def test_a_click_on_a_placeholder_anime_row_never_arms_a_double_click() -> None:
    panel: AnimePanel = AnimePanel(
        AnimeViewState(screen=AnimeScreen.DRAFT, title="", items=(AnimeRow("busy", "Szukam", navigable=False),)),
        lambda _action, _keys: None,
        lambda: 0.0,
    )
    lines: list[str] = panel.frame(80, 24).plain.split("\n")
    point: Point = Point(4, next(row for row, line in enumerate(lines) if "Szukam" in line))

    def click() -> Click:
        result: Click = Click()
        for kind in (MouseEventType.MOUSE_DOWN, MouseEventType.MOUSE_UP):
            result = panel.mouse(MouseEvent(point, kind, MouseButton.LEFT, frozenset()))
        return result

    first: Click = click()
    panel.state.items = (AnimeRow("alpha", "Szukam dalej"),)
    panel.frame(80, 24)
    second: Click = click()

    assert first == Click()
    assert second == Click(ClickKind.ROW, 0)


def _opened(monkeypatch: pytest.MonkeyPatch, probe: _Probe) -> list[tuple[str, object]]:
    monkeypatch.setattr(state_module, "_open_path", lambda path, *, show_folder: None)
    session: _Library = _Library()
    for action in probe.work:
        cast("Callable[[ResidentSession], None]", action)(cast("ResidentSession", session))
    return session.calls


def _double_click_row(application: interactive_app._InteractiveApplication, size: tuple[int, int], index: int) -> None:
    point: Point = Point(4, _row_of(application._render_frame(*size), index))
    _click(application, point)
    application._render_frame(*size)
    _click(application, point)


@pytest.mark.parametrize("rows", [24, 25])
def test_a_double_click_in_library_details_opens_the_clicked_file_when_its_notice_clears(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, rows: int
) -> None:
    probe: _Probe = build("library_details")
    probe.panel._selected = 0
    probe.panel.handle_key("enter")
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)

    _double_click_row(application, (80, rows), 3)

    assert probe.panel._notice == ""
    assert probe.panel._selected == 3
    assert _opened(monkeypatch, probe) == [("file", _details_view().files[1].identity)]


def test_a_double_click_in_a_narrow_library_opens_the_clicked_set_when_its_notice_clears(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    probe: _Probe = _list_probe(
        monkeypatch,
        _Tab.FILES,
        {"library": [{"set_id": "first", "name": "Alpha"}, {"set_id": "second", "name": "Beta"}]},
    )
    probe.panel._library_title = UNRECOGNIZED_KEY
    probe.panel._notify("Nie udało się otworzyć pliku wideo w odtwarzaczu")
    probe.panel._notice_persistent = True
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)

    _double_click_row(application, (40, 12), 1)

    assert probe.panel._selected == 1
    assert _opened(monkeypatch, probe) == [("result", "second")]


def test_a_double_click_across_a_library_change_opens_the_first_clicked_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    library: list[dict[str, str]] = [
        {"set_id": f"e{number:02d}", "name": f"[Grp] Show - {number:02d} [1080p]"} for number in range(2, 42, 2)
    ]
    probe: _Probe = _list_probe(monkeypatch, _Tab.FILES, {"library": library})
    probe.panel._library_title = "name:show"
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    point: Point = Point(4, _row_of(application._render_frame(80, 24), 1))

    _click(application, point)
    changed: dict[str, object] = {"library": [{"set_id": "e03", "name": "[Grp] Show - 03 [1080p]"}, *library]}
    probe.panel._preserve_library_selection(changed)
    probe.panel._snapshot = changed
    frame: Text = application._render_frame(80, 24)
    _click(application, point)

    assert _row_at(frame, point.y) == 1
    assert probe.panel._selected == 2
    assert _opened(monkeypatch, probe) == [("result", "e04")]


def test_a_wheel_between_two_anime_clicks_cancels_the_double_click(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = _frozen(build("titles"))
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    point: Point = _cursor_point(application._render_frame(80, 24), probe)

    _click(application, point)
    application._handle_scroll(1)
    application._render_frame(80, 24)
    _click(application, point)
    _settle(probe)

    assert probe.anime._screen is _Screen.TITLES


def test_a_second_click_on_a_problem_painted_over_the_clicked_row_confirms_nothing() -> None:
    panel: AnimePanel = AnimePanel(
        AnimeViewState(
            screen=AnimeScreen.RELEASES,
            title="",
            items=tuple(AnimeRow(f"release-{index}", f"Wydanie {index}") for index in range(8)),
        ),
        lambda _action, _keys: None,
        lambda: 0.0,
    )
    lines: list[str] = panel.frame(80, 24).plain.split("\n")
    row: int = next(row for row, line in enumerate(lines) if "Wydanie 6" in line)
    point: Point = Point(lines[row].index("Wydanie 6"), row)

    def click() -> Click:
        result: Click = Click()
        for kind in (MouseEventType.MOUSE_DOWN, MouseEventType.MOUSE_UP):
            result = panel.mouse(MouseEvent(point, kind, MouseButton.LEFT, frozenset()))
        return result

    first: Click = click()
    panel.state.screen = AnimeScreen.PROBLEM
    panel.state.items = (AnimeRow("problem", "Wydanie niepewne", navigable=False),)
    panel.state.cursor = 0
    panel.frame(80, 24)
    second: Click = click()

    assert first == Click(ClickKind.ROW, 6)
    assert second == Click()


def test_a_click_in_the_history_search_reaches_the_scrolled_character(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = build("history")
    value: str = "abcdefghij" * 7
    for key in ("text:/", f"text:{value}"):
        probe.panel.handle_key(key)
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    lines: list[str] = application._render_frame(60, 24).plain.split("\n")
    row: int = next(row for row, line in enumerate(lines) if "abcdefghij" in line)
    shown: str = lines[row].strip()

    _click(application, Point(len(lines[row]) - len(lines[row].lstrip()), row))

    assert sum("abcdefghij" in line for line in lines) == 1
    assert probe.panel._history_input is not None
    assert probe.panel._history_input.cursor == len(value) - len(shown)


def test_a_crumb_level_counts_parts_even_when_a_title_contains_the_separator(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = build("history")
    monkeypatch.setattr(state_module, "_HISTORY_CRUMB", ("Przetwarzanie", f"Hist{CRUMB_SEPARATOR}oria"))
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    mark: str = f"Hist{CRUMB_SEPARATOR}oria"

    _click(application, _label_point(application._render_frame(80, 24), "oria", mark))
    stayed: bool = probe.panel._history_open
    _click(application, _label_point(application._render_frame(80, 24), "Przetwarzanie", mark))

    assert stayed
    assert not probe.panel._history_open


_INTERFACE: Final[tuple[str, ...]] = ("PANEL", *state_module._TABS, "Esc wróć", "Automat", "v0.")


@pytest.mark.parametrize(
    ("name", "title", "content", "interface"),
    [
        ("subscriptions", "", "Alpha  1/4      0       Termin nieznany", ("Tytuł", "Odcinki", "W wstrzymaj", POINTER)),
        ("library", "", "Nie rozpoznano  ", ("Tytuł", "Odcinki", "/ szukaj", POINTER)),
        (
            "library_episodes",
            f"Biblioteka{CRUMB_SEPARATOR}Nie rozpoznano",
            "—   Slime",
            ("Nr", "Emisja", "[ ]", "F folder", POINTER),
        ),
        ("processing_download", "", "Pobieranie      one.mkv", ("H historia", POINTER)),
        (
            "episodes",
            f"Anime{CRUMB_SEPARATOR}Slime (2018)",
            "1   Episode 1  —       Już zlecone?\n2   Episode 2",
            ("Nr", "Emisja", "[ ]", "D pobierz", POINTER),
        ),
        (
            "candidates",
            f"Anime{CRUMB_SEPARATOR}Slime (2018)",
            "[Group] Slime - 04",
            ("Wydanie", "Pewność", "*", "[ ]", POINTER),
        ),
        (
            "draft",
            f"Nowa subskrypcja{CRUMB_SEPARATOR}Slime",
            "E3  Episode 3",
            ("[x]", "Już wyemitowane", "Dodaj subskrypcję", "Anuluj", POINTER),
        ),
        ("history", "", "2026-10-09 20:15:00 · Slime · ukończono", ("Historia", "P ponów", POINTER)),
        ("library_details", "", "ready/Slime.pl.mkv · MKV", ("F folder", POINTER)),
        (
            "u08",
            f"Subskrypcje{CRUMB_SEPARATOR}Alpha",
            "Sprawdzono E3: brak wydań w źródle",
            ("Tytuł", "[ ]", "W wstrzymaj", POINTER),
        ),
        ("problem", f"Anime{CRUMB_SEPARATOR}Slime (2018)", "Źródło wydań nie odpowiada", ()),
        ("subscriptions_empty", "", "", ("Brak subskrypcji",)),
        ("busy", f"Anime{CRUMB_SEPARATOR}Slime (2018)", "", ("Wczytuję",)),
        ("query", "", "", ("ANIME", POINTER)),
    ],
)
def test_a_drag_over_the_whole_panel_copies_its_title_and_content_but_none_of_the_interface(  # noqa: PLR0913, PLR0917
    build: Callable[[str], _Probe],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    title: str,
    content: str,
    interface: tuple[str, ...],
) -> None:
    probe: _Probe = build(name)
    application, copied = _application(monkeypatch, interactive_app._ViewMode.STATE)
    application._state = probe.panel
    frame: Text = application._render_frame(80, 24)

    _drag(application, Point(0, 0), Point(79, 23))
    painted: Text = application._render_frame(80, 24)
    application._handle_key("copy")
    selected: str = _reversed(painted)

    assert all(label in frame.plain for label in (*_INTERFACE, *interface))
    assert copied == ([copied[0]] if title or content else [])
    assert "".join(copied).startswith(title)
    assert content in "".join(copied)
    assert not [
        label
        for label in (*_INTERFACE, *interface)
        if label not in title and (label in "".join(copied) or label in selected)
    ]


def test_a_click_on_an_inert_tab_or_crumb_still_runs_it(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = build("library_details")
    application: interactive_app._InteractiveApplication = _app(monkeypatch, probe)
    frame: Text = application._render_frame(80, 24)

    _click(application, _label_point(frame, "Biblioteka", f"Biblioteka{CRUMB_SEPARATOR}"))
    listed: bool = probe.panel._details is None
    _click(application, _tab_point(application._render_frame(80, 24), _Tab.SUBSCRIPTIONS))

    assert listed
    assert probe.panel._tab == _Tab.SUBSCRIPTIONS


class _RefusedResult(_Library):
    def library_result(self, set_id: str) -> Path:
        self.calls.append(("result", set_id))
        raise ControlError("missing", code=ControlErrorCode.REFUSED, reason="library_result_missing", answered=True)


def _playing(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, bool]]:
    opened: list[tuple[Path, bool]] = []
    monkeypatch.setattr(
        state_module, "_open_path", lambda path, *, show_folder=False: opened.append((path, show_folder))
    )
    return opened


def _run_work(probe: _Probe, session: _Library) -> None:
    for action in cast("list[Callable[[_Library], object]]", probe.work):
        action(session)


def test_a_ready_episode_shows_gotowe_in_the_success_color(build: Callable[[str], _Probe]) -> None:
    lines: list[Text] = list(build("u08_ready").panel.render(100, 30).split("\n", allow_blank=True))
    row: Text = next(line for line in lines if "Odcinek 1 " in line.plain)
    column: int = row.plain.index("Gotowe")

    assert "success" in [str(span.style) for span in row.spans if span.start <= column < span.end]


def test_a_ready_episode_offers_enter_to_watch_in_the_footer_and_help(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("u08_ready")
    footer: list[str] = [line.strip() for line in probe.panel.render(100, 30).plain.splitlines()]
    probe.panel.handle_key("text:?")
    help_frame: str = probe.panel.render(100, 30).plain

    assert "Enter obejrzyj · Space zaznacz · D pobierz · B Blu-ray · W wstrzymaj · E obejrzane · ? klawisze" in footer
    assert "Enter obejrzyj" in " ".join(help_frame.split())


def test_enter_on_a_ready_episode_opens_its_main_result_like_library(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = build("u08_ready")
    opened: list[tuple[Path, bool]] = _playing(monkeypatch)
    session: _Library = _Library()

    probe.panel.handle_key("enter")
    _run_work(probe, session)

    assert session.calls == [("result", "set-1")]
    assert opened == [(Path("set-1"), False)]
    assert probe.anime._screen is _Screen.EPISODES


def test_a_refused_ready_result_names_the_refusal_on_the_episode_list(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe: _Probe = build("u08_ready")
    opened: list[tuple[Path, bool]] = _playing(monkeypatch)

    probe.panel.handle_key("enter")
    _run_work(probe, _RefusedResult())

    assert opened == []
    assert "Brakuje potwierdzonego głównego wyniku" in probe.panel.render(100, 30).plain


@pytest.mark.parametrize("name", ["u08", "u08_ordered", "episodes"])
def test_enter_on_an_episode_that_is_not_ready_opens_its_releases_like_i(
    build: Callable[[str], _Probe], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    probe: _Probe = build(name)
    inspected: _Probe = build(name)
    opened: list[tuple[Path, bool]] = _playing(monkeypatch)

    probe.panel.handle_key("enter")
    inspected.panel.handle_key("text:i")
    _settle(probe)
    _settle(inspected)

    assert opened == []
    assert _state(probe) == _state(inspected)
    assert len(probe.work) == len(inspected.work)


def test_a_click_on_an_episode_box_points_at_its_row_and_asks_for_a_toggle() -> None:
    panel: AnimePanel = AnimePanel(
        AnimeViewState(
            screen=AnimeScreen.EPISODES,
            title="",
            items=tuple(AnimeRow(f"episode-{index}", f"Odcinek {index}", number=str(index)) for index in range(1, 6)),
        ),
        lambda _action, _keys: None,
        lambda: 0.0,
    )
    lines: list[str] = panel.frame(80, 24).plain.split("\n")
    row: int = next(row for row, line in enumerate(lines) if "Odcinek 3" in line)

    def click(column: int) -> Click:
        result: Click = Click()
        for kind in (MouseEventType.MOUSE_DOWN, MouseEventType.MOUSE_UP):
            result = panel.mouse(MouseEvent(Point(column, row), kind, MouseButton.LEFT, frozenset()))
        return result

    toggled: Click = click(lines[row].index("[ ]") + 1)
    cursor: int = panel.state.cursor
    pointed: Click = click(lines[row].index("Odcinek 3"))

    assert toggled == Click(ClickKind.TOGGLE, 2)
    assert cursor == 2
    assert pointed == Click(ClickKind.ROW, 2)
