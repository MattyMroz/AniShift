from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast

import pytest
from conftest import HANG_GUARD_S
from prompt_toolkit.data_structures import Point
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from rich.text import Text

from anishift.application import (
    AppService,
    EntryGroup,
    EpisodeBatch,
    EpisodeKey,
    EpisodeListing,
    EpisodeReason,
    EpisodeResult,
    EpisodeStatus,
    Franchise,
    FranchiseEntry,
    FranchiseRelation,
    ListedEpisode,
    ListedSpecial,
    TargetNotice,
    TitleCandidate,
    TitleStatus,
    encode_view,
)
from anishift.application.subscription_targets import SubscriptionRow
from anishift.cli.interactive.anime import _WORKER_NAME, AnimeController, _Screen
from anishift.cli.interactive.anime_view import AnimeFrame
from anishift.cli.interactive.pointer import Click, ClickKind
from anishift.cli.interactive.state import StateController, _Tab
from anishift.cli.interactive.state_texts import clock_time
from anishift.cli.interactive.subscription_texts import (
    SubscriptionDraft,
    SubscriptionState,
    check_state,
    check_text,
    episode_label,
    notice_line,
    polish_line,
    row_columns,
    row_state,
    subscription_draft,
)
from anishift.cli.resident import ResidentSession
from anishift.platform.local_control import ControlError, ControlErrorCode

pytestmark = pytest.mark.unit

_NOW: datetime = datetime(2026, 10, 3, 12, 0, tzinfo=UTC)


def _listing(
    status: str = "RELEASING",
    episodes: tuple[ListedEpisode, ...] = (),
    count: int | None = 12,
    schedule_warning: str | None = None,
) -> EpisodeListing:
    return EpisodeListing(7, None, "TV", status, count, episodes, (), None, schedule_warning, None)


def _weekly(aired: int, total: int) -> tuple[ListedEpisode, ...]:
    return tuple(
        ListedEpisode(
            number,
            title_en=f"Odcinek {number}",
            airs_at=_NOW + timedelta(days=7 * (number - aired) - 1),
            aired=number <= aired,
        )
        for number in range(1, total + 1)
    )


def _title(identifier: int, status: TitleStatus) -> TitleCandidate:
    return TitleCandidate(
        identifier, f"Slime {identifier}", f"Slime {identifier}", None, (), 2026, None, "TV", 3, status, ()
    )


def _entry(identifier: int) -> FranchiseEntry:
    return FranchiseEntry(identifier, "Slime", "Slime", None, "TV", "RELEASING", 2026, None, "SELF", EntryGroup.SEASON)


def _row(subscription_id: str, title: str, **changes: object) -> dict[str, object]:
    row: SubscriptionRow = SubscriptionRow(
        subscription_id=subscription_id,
        anilist_id=1,
        title=title,
        due_at=None,
        paused=False,
        pause_reason=None,
        problem=None,
        review_pending=False,
        episode_count=4,
        aired=1,
    )
    return {**encode_view(row), **changes}


class _Owner:
    def __init__(self) -> None:
        self.titles: tuple[TitleCandidate, ...] = (
            _title(1, TitleStatus.RELEASING),
            _title(7, TitleStatus.NOT_YET_RELEASED),
        )
        self.listings: dict[int, EpisodeListing] = {
            1: replace(_listing(episodes=_weekly(2, 4), count=4), anilist_id=1),
            7: _listing("NOT_YET_RELEASED", count=None),
        }
        self.details: dict[str, object] = {}
        self.extras: tuple[FranchiseEntry, ...] = ()
        self.calls: list[tuple[str, object]] = []
        self.numbers: list[tuple[int, ...]] = []
        self.refusal: str = ""
        self.order_error: ControlError | None = None
        self.reasons: dict[int, str] = {}
        self.pending: int = 0
        self.commands: list[str] = []

    def new_session(self) -> _Owner:
        return self

    def find_titles(self, query: str) -> tuple[TitleCandidate, ...]:
        del query
        return self.titles

    def franchise(self, identifier: int, *, cancel: object = None) -> Franchise:
        del cancel
        return Franchise(
            identifier,
            (_entry(identifier), *self.extras),
            tuple(FranchiseRelation(identifier, item.anilist_id, item.relation) for item in self.extras),
            True,
        )

    def episodes(self, identifier: int) -> EpisodeListing:
        self.calls.append(("episodes", identifier))
        return self.listings[identifier]

    def episode_states(self, identifier: int, numbers: tuple[int, ...]) -> tuple[EpisodeStatus, ...]:
        del identifier
        self.numbers.append(tuple(numbers))
        return ()

    def subscription_add(self, anilist_id: int, *, command_id: str) -> Mapping[str, object]:
        self.calls.append(("subscription_add", anilist_id))
        assert command_id
        if self.refusal:
            raise ControlError("refused", code=ControlErrorCode.REFUSED, reason=self.refusal, answered=True)
        return {"subscription_id": "new"}

    def episode_download(self, keys: tuple[EpisodeKey, ...], *, command_id: str, bluray: bool = False) -> EpisodeBatch:
        self.calls.append(("episode_download", tuple(key.number for key in keys)))
        self.commands.append(command_id)
        if self.order_error is not None:
            raise self.order_error
        if self.pending:
            self.pending -= 1
            return EpisodeBatch(command_id, "", tuple(keys), "accepted")
        results: tuple[EpisodeResult, ...] = tuple(
            EpisodeResult(key, self.reasons.get(key.number, EpisodeReason.ADMITTED), "a", "o") for key in keys
        )
        return EpisodeBatch(command_id, "", tuple(keys), "completed", results)

    def command(self, kind: str, payload: Mapping[str, object] | None = None) -> Mapping[str, object]:
        self.calls.append((kind, payload))
        return self.details if kind == "subscription_get" else {}

    def interrupt_reads(self) -> None:
        return

    def close(self) -> None:
        return


class _Clock:
    def __init__(self) -> None:
        self.now: datetime = _NOW

    def __call__(self) -> datetime:
        return self.now

    def timestamp(self) -> float:
        return self.now.timestamp()


@pytest.fixture
def owner() -> _Owner:
    return _Owner()


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch, owner: _Owner, clock: _Clock) -> Iterator[StateController]:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", owner), lambda: None, clock=clock)
    anime: AnimeController = AnimeController(
        cast("AppService", SimpleNamespace(acquisition=None)), lambda: None, resident=cast("ResidentSession", owner)
    )
    anime._clock = clock.timestamp
    controller._tab = _Tab.SUBSCRIPTIONS
    controller._connected = True
    controller._notice = ""
    controller._snapshot = {"auto_enabled": True}
    controller._subscriptions = [_row("a", "Alpha")]
    controller.attach_anime(anime)
    try:
        yield controller
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def _anime(panel: StateController) -> AnimeController:
    anime: AnimeController | None = panel._anime
    assert anime is not None
    return anime


def _settle(panel: StateController, known: set[threading.Thread]) -> None:
    deadline: float = time.monotonic() + HANG_GUARD_S
    while time.monotonic() < deadline:
        started: list[threading.Thread] = [
            thread for thread in threading.enumerate() if thread.name == _WORKER_NAME and thread not in known
        ]
        for worker in started:
            worker.join(HANG_GUARD_S)
        if not started and not panel._busy:
            return
        threading.Event().wait(0.005)
    raise AssertionError


def _keys(panel: StateController, *keys: str) -> None:
    for key in keys:
        known: set[threading.Thread] = set(threading.enumerate())
        panel.handle_key(key)
        _settle(panel, known)


def _frame(panel: StateController, columns: int = 120, rows: int = 30) -> str:
    return panel.render(columns, rows).plain


def _titles(panel: StateController) -> None:
    _keys(panel, "text:d", "text:slime", "enter")
    assert panel._tab == _Tab.ANIME
    assert _anime(panel)._screen is _Screen.TITLES


def test_a_draft_follows_the_next_episodes_without_a_start_number_and_lists_the_aired_ones() -> None:
    draft: SubscriptionDraft | None = subscription_draft(_listing(episodes=_weekly(2, 12)), _NOW, paused=False)

    assert draft is not None
    assert draft.addable
    assert draft.lines == (
        f"Kolejne odcinki pobiorę po emisji · najbliższy E3 {(_NOW + timedelta(days=6)).astimezone():%d.%m %H:%M}",
    )
    assert [item.number for item in draft.aired] == [1, 2]


@pytest.mark.parametrize(
    ("airs_at", "when"),
    [
        (_NOW + timedelta(minutes=30), "dziś"),
        (_NOW + timedelta(days=1), "jutro"),
    ],
)
def test_a_draft_names_a_near_airing_by_day(airs_at: datetime, when: str) -> None:
    listing: EpisodeListing = _listing(
        episodes=(ListedEpisode(1, aired=True, airs_at=_NOW - timedelta(days=7)), ListedEpisode(2, airs_at=airs_at)),
        count=2,
    )
    local: datetime = airs_at.astimezone()
    if (local.date() - _NOW.astimezone().date()).days != (0 if when == "dziś" else 1):
        pytest.skip("local midnight between the fixture clock and the airing")

    draft: SubscriptionDraft | None = subscription_draft(listing, _NOW, paused=False)

    assert draft is not None
    assert draft.lines == (f"Kolejne odcinki pobiorę po emisji · najbliższy E2 {when} {local:%H:%M}",)
    assert [item.number for item in draft.aired] == [1]


def test_an_announcement_without_dates_or_count_follows_every_episode_from_the_first() -> None:
    draft: SubscriptionDraft | None = subscription_draft(_listing("NOT_YET_RELEASED", count=None), _NOW, paused=False)

    assert draft is not None
    assert draft.addable
    assert draft.lines == ("Kolejne odcinki pobiorę po emisji · terminy jeszcze nieznane",)
    assert draft.aired == ()


def test_a_draft_under_the_global_pause_says_when_it_starts_working() -> None:
    draft: SubscriptionDraft | None = subscription_draft(_listing(episodes=_weekly(0, 2)), _NOW, paused=True)

    assert draft is not None
    assert draft.lines[-1] == "Automat wyłączony · zacznę po włączeniu"


@pytest.mark.parametrize(
    ("numbers", "text"),
    [
        ((), ""),
        ((2,), "E2"),
        ((1, 2, 3), "E1–E3"),
        ((3, 1), "E1, E3"),
    ],
)
def test_episode_numbers_are_named_as_a_range_or_a_list(numbers: tuple[int, ...], text: str) -> None:
    assert episode_label(numbers) == text


@pytest.mark.parametrize(
    ("changes", "columns"),
    [
        ({}, ("1/4", "0")),
        ({"episode_count": 12, "ready": 1}, ("1/12", "1")),
        ({"episode_count": None, "aired": 0}, ("0/?", "0")),
        ({"episode_count": 12, "aired": 3}, ("3/12", "0")),
    ],
)
def test_a_row_shows_its_aired_episodes_out_of_the_season_and_its_ready_count(
    changes: Mapping[str, object], columns: tuple[str, str]
) -> None:
    assert row_columns(_row("a", "Alpha", **changes)) == columns


@pytest.mark.parametrize(
    "listing",
    [
        _listing(episodes=(ListedEpisode(1, aired=True),)),
        _listing("HIATUS"),
        _listing(episodes=_weekly(2, 4), schedule_warning="anilist"),
        _listing(episodes=tuple(replace(item, airs_at_fallback=True) for item in _weekly(2, 4))),
    ],
)
def test_an_unknown_cut_point_offers_no_add_button(listing: EpisodeListing) -> None:
    draft: SubscriptionDraft | None = subscription_draft(listing, _NOW, paused=False)

    assert draft is not None
    assert not draft.addable
    assert draft.lines == ("Nie wiadomo, ile odcinków już wyemitowano · spróbuj później",)


def test_a_finished_entry_has_no_draft() -> None:
    assert subscription_draft(_listing("FINISHED", episodes=_weekly(4, 4)), _NOW, paused=False) is None


def _plain(text: str) -> SubscriptionState:
    return SubscriptionState(text, text)


def _waiting(reason: str) -> dict[str, object]:
    return {"due_state": "not_ordered", "due_reason": reason}


@pytest.mark.parametrize(
    ("changes", "state"),
    [
        (
            {
                "due_at": (_NOW + timedelta(minutes=30)).isoformat(),
                "due_number": 8,
                **_waiting("subscription_awaiting_airing"),
            },
            _plain(f"E8 · dziś {clock_time((_NOW + timedelta(minutes=30)).isoformat())}"),
        ),
        (
            {"due_at": (_NOW + timedelta(days=2)).isoformat(), **_waiting("subscription_awaiting_airing")},
            _plain(f"Odcinek · {(_NOW + timedelta(days=2)).astimezone():%d.%m %H:%M}"),
        ),
        (
            {
                "due_at": (_NOW - timedelta(minutes=5)).isoformat(),
                "due_number": 8,
                **_waiting("subscription_awaiting_release"),
            },
            _plain("E8 · Czeka na wydanie"),
        ),
        (
            {
                "due_at": (_NOW - timedelta(minutes=5)).isoformat(),
                "due_number": 8,
                **_waiting("subscription_awaiting_airing"),
            },
            _plain("E8 · Czeka na emisję"),
        ),
        (
            {"due_at": _NOW.isoformat(), "due_number": 8, **_waiting("subscription_awaiting_polish")},
            _plain("E8 · Czeka na PL"),
        ),
        ({"due_at": _NOW.isoformat(), "due_number": 8, "due_state": "downloading"}, _plain("E8 · Pobieranie")),
        (
            {"due_at": _NOW.isoformat(), "due_number": 8, **_waiting("subscription_no_certain_release")},
            _plain("E8 · Brak pewnego wydania"),
        ),
        ({"due_at": _NOW.isoformat(), "due_number": 8, **_waiting("subscription_paused")}, _plain("E8 · Wstrzymane")),
        (
            {"due_at": _NOW.isoformat(), "due_number": 8, **_waiting("subscription_exhausted")},
            SubscriptionState("E8 · Próby wyczerpane", "E8 · Próby wyczerpane · pobierz ręcznie w szczegółach"),
        ),
        (
            {
                "due_at": (_NOW - timedelta(hours=72, seconds=-1)).isoformat(),
                "due_number": 8,
                **_waiting("subscription_awaiting_release"),
            },
            _plain("E8 · Czeka na wydanie"),
        ),
        (
            {
                "due_at": (_NOW - timedelta(hours=72)).isoformat(),
                "due_number": 8,
                **_waiting("subscription_awaiting_release"),
            },
            SubscriptionState("E8 · Czeka na wydanie", "E8 · Czeka na wydanie · sprawdzam raz dziennie"),
        ),
        (
            {
                "due_at": (_NOW - timedelta(hours=96)).isoformat(),
                "due_number": 8,
                "due_pending": True,
                **_waiting("subscription_awaiting_release"),
            },
            _plain("E8 · Czeka na wydanie"),
        ),
        ({"due_at": _NOW.isoformat(), "due_number": 8}, _plain("E8 · Do pobrania")),
        ({"due_at": _NOW.isoformat(), "due_number": 8, "due_state": "not_ordered"}, _plain("E8 · Do pobrania")),
        (
            {"due_at": (_NOW + timedelta(hours=1)).isoformat(), "due_number": 8, "due_state": "not_ordered"},
            _plain("E8 · Przed emisją"),
        ),
        ({"catalog_status": "HIATUS"}, _plain("Przerwa w emisji")),
        ({"catalog_status": "RELEASING"}, _plain("Termin nieznany")),
        (
            {"review_pending": True, "due_at": _NOW.isoformat()},
            SubscriptionState("Weryfikacja", "Sprawdzam przeniesioną subskrypcję"),
        ),
        (
            {"paused": True, "pause_reason": "migrated_due", "review_pending": True},
            SubscriptionState("Wstrzymane", "Wstrzymane — przeniesiona; zaległe odcinki · W wznów"),
        ),
        (
            {"paused": True, "pause_reason": "migrated_missing"},
            SubscriptionState("Wstrzymane", "Wstrzymane — zakończona przez starą wersję · W wznów"),
        ),
        (
            {"problem": "catalog_conflict", "paused": True, "pause_reason": "user"},
            SubscriptionState(
                "Zmienił się sezon",
                "Lista odcinków przypisała ten tytuł do innego sezonu · usuń subskrypcję i dodaj ponownie",
            ),
        ),
        (
            {"problem": "season_unrecognized"},
            SubscriptionState("Nie rozpoznano sezonu", "Nie rozpoznano sezonu — usuń i dodaj ponownie"),
        ),
        ({"problem": "unknown_problem"}, _plain("Do sprawdzenia")),
        ({"episode_count": 4}, _plain("Termin nieznany")),
        (
            {"due_at": (_NOW - timedelta(hours=1)).isoformat(), "due_number": 3, "checking_number": 3},
            _plain("E3 · Sprawdzanie pliku"),
        ),
        (
            {"checking_number": 3, "paused": True, "pause_reason": "user"},
            SubscriptionState("Wstrzymane", "Wstrzymane · W wznów"),
        ),
    ],
)
def test_a_row_shows_its_strongest_state(changes: Mapping[str, object], state: SubscriptionState) -> None:
    assert row_state(_row("a", "Alpha", **changes), _NOW) == state


@pytest.mark.parametrize(
    ("check", "text"),
    [
        (
            {"number": 6, "matching": 0, "uncertain": 8, "mismatched": 4, "outcome": "no_match"},
            "Sprawdzono E6: 12 kandydatów, 0 zgodnych (8 niepewnych, 4 niezgodnych)",
        ),
        (
            {"number": 6, "matching": 1, "uncertain": 0, "mismatched": 0, "outcome": "proposed"},
            "Sprawdzono E6: 1 kandydat, 1 zgodnych · tryb próbny",
        ),
        ({"number": 6, "outcome": "no_candidates"}, "Sprawdzono E6: brak wydań w źródle"),
        ({"number": 6, "outcome": "source_failed"}, "E6: źródło wydań nie odpowiada · ponowię później"),
        ({"number": 6, "outcome": "rate_limited"}, "E6: źródło wydań ogranicza zapytania · ponowię później"),
        ({"number": None, "outcome": "refreshed"}, "Sprawdzono listę odcinków"),
        ({"number": None, "outcome": "source_failed"}, "Katalog odcinków nie odpowiada · ponowię później"),
        ({"number": None, "outcome": "rate_limited"}, "Katalog odcinków ogranicza zapytania · ponowię później"),
    ],
)
def test_a_check_is_summarized_with_its_candidate_counts(check: Mapping[str, object], text: str) -> None:
    assert check_text(check) == text


@pytest.mark.parametrize(
    ("check", "text"),
    [
        ({"number": 6, "matching": 0, "uncertain": 8, "outcome": "no_match"}, "Sprawdzono E6"),
        ({"number": 6, "outcome": "source_failed"}, "Sprawdzenie nieudane"),
        ({"number": None, "outcome": "rate_limited"}, "Sprawdzenie nieudane"),
        ({"number": None, "outcome": "refreshed"}, "Sprawdzono listę odcinków"),
    ],
)
def test_a_check_has_a_short_state_for_the_list(check: Mapping[str, object], text: str) -> None:
    assert check_state(check) == text


@pytest.mark.parametrize(
    ("snapshot", "paused"),
    [
        ({"auto_enabled": True}, False),
        ({"auto_enabled": True, "pausing": True}, True),
        ({"auto_enabled": True, "pause_incomplete": True}, True),
        ({"auto_enabled": False}, True),
    ],
)
@pytest.mark.parametrize("route", ["attach", "listing"])
def test_a_draft_names_the_pause_whenever_the_status_line_does(
    panel: StateController, snapshot: dict[str, object], route: str, *, paused: bool
) -> None:
    panel._snapshot = snapshot
    if route == "attach":
        panel.attach_anime(_anime(panel))
    else:
        panel._adopt_subscriptions({}, panel._subscriptions)
    _titles(panel)
    _keys(panel, "down", "enter", "text:s")

    assert ("Automat wyłączony · zacznę po włączeniu" in _frame(panel)) is paused


def test_d_on_the_list_searches_and_s_on_an_announced_title_adds_and_highlights_it(
    panel: StateController, owner: _Owner
) -> None:
    _titles(panel)
    _keys(panel, "down", "enter")
    assert "odcinków jeszcze nie ma" in _frame(panel)
    assert _anime(panel)._screen is _Screen.TITLES

    _keys(panel, "text:s")
    frame: str = _frame(panel)
    assert _anime(panel)._screen is _Screen.DRAFT
    assert "Nowa subskrypcja \u203a Slime 7" in frame
    assert "Kolejne odcinki pobiorę po emisji" in frame
    assert "\u276f Dodaj subskrypcję" in frame
    assert "wyemitowane" not in frame

    _keys(panel, "enter")
    assert ("subscription_add", 7) in owner.calls
    assert not any(kind == "episode_download" for kind, _payload in owner.calls)
    assert panel._tab == _Tab.SUBSCRIPTIONS
    with panel._lock:
        panel._adopt_subscriptions({}, [_row("a", "Alpha"), _row("new", "Slime 7", anilist_id=7)])
    assert panel._selected == 1
    assert "\u276f Slime 7" in _frame(panel)


def test_esc_leaves_the_draft_for_its_source_screen_and_the_search_for_the_list(panel: StateController) -> None:
    _titles(panel)
    _keys(panel, "text:s")
    assert _anime(panel)._screen is _Screen.DRAFT

    _keys(panel, "escape")
    assert _anime(panel)._screen is _Screen.TITLES

    _keys(panel, "escape", "escape")
    assert panel._tab == _Tab.ANIME
    assert _anime(panel)._screen is _Screen.QUERY


def test_s_on_an_episode_list_drafts_from_the_loaded_list_without_reading_it_again(
    panel: StateController, owner: _Owner
) -> None:
    owner.titles = (_title(1, TitleStatus.RELEASING),)
    with panel._lock:
        panel._adopt_subscriptions({}, [])
    _keys(panel, "text:d", "text:slime", "enter")
    assert _anime(panel)._screen is _Screen.EPISODES
    reads: int = owner.calls.count(("episodes", 1))

    _keys(panel, "text:s")

    assert _anime(panel)._screen is _Screen.DRAFT
    assert owner.calls.count(("episodes", 1)) == reads
    assert "Kolejne odcinki pobiorę po emisji" in _frame(panel)


def _episode_draft(panel: StateController, owner: _Owner) -> None:
    owner.titles = (_title(1, TitleStatus.RELEASING),)
    with panel._lock:
        panel._adopt_subscriptions({}, [])
    _keys(panel, "left", "left", "text:slime", "enter", "text:s")
    assert _anime(panel)._screen is _Screen.DRAFT


def _orders(owner: _Owner, within_s: float = HANG_GUARD_S) -> list[object]:
    deadline: float = time.monotonic() + within_s
    while time.monotonic() < deadline and not any(kind == "episode_download" for kind, _ in owner.calls):
        threading.Event().wait(0.005)
    return [payload for kind, payload in owner.calls if kind == "episode_download"]


def test_the_draft_marks_the_aired_episodes_and_add_orders_them_after_the_subscription(
    panel: StateController, owner: _Owner
) -> None:
    _episode_draft(panel, owner)
    frame: str = _frame(panel)
    assert "Już wyemitowane · zaznaczone pobiorę od razu" in frame
    assert "[x] E1  Odcinek 1" in frame
    assert "[x] E2  Odcinek 2" in frame
    assert "E3  Odcinek 3" not in frame
    assert "od E" not in frame
    assert "Space zaznacz" in frame

    _keys(panel, "down", "down", "enter")

    assert _orders(owner) == [(1, 2)]
    kinds: list[str] = [kind for kind, _ in owner.calls]
    assert kinds.index("subscription_add") < kinds.index("episode_download")
    assert panel._tab == _Tab.SUBSCRIPTIONS


def _styles(panel: StateController) -> dict[str, str]:
    rendered: Text = panel.render(120, 30)
    return {
        rendered.plain[span.start : span.end]: str(span.style) for span in rendered.spans if str(span.style) != "none"
    }


def test_the_draft_highlights_the_row_under_the_cursor_and_centers_its_sentence(
    panel: StateController, owner: _Owner
) -> None:
    _episode_draft(panel, owner)
    styles: dict[str, str] = _styles(panel)
    sentence: str = next(line for line in _frame(panel).splitlines() if "Kolejne odcinki" in line)

    assert styles["E1  Odcinek 1"] == "brand_accent"
    assert styles["E2  Odcinek 2"] == "white_bold"
    assert styles["Dodaj subskrypcję"] == "white_bold"
    assert styles["Już wyemitowane · zaznaczone pobiorę od razu"] == "gray"
    lead: int = len(sentence) - len(sentence.lstrip())
    assert abs(lead - (120 - lead - len(sentence.strip()))) <= 1
    assert "[ " not in _frame(panel)

    _keys(panel, "down", "down")
    styles = _styles(panel)

    assert styles["Dodaj subskrypcję"] == "brand_accent"
    assert styles["E1  Odcinek 1"] == "white_bold"
    assert styles["[x]"] == "brand_accent"


def test_space_unmarks_an_aired_episode_so_add_orders_only_the_marked_ones(
    panel: StateController, owner: _Owner
) -> None:
    _episode_draft(panel, owner)

    _keys(panel, "down", "space")
    assert "[ ] E2  Odcinek 2" in _frame(panel)
    _keys(panel, "down", "enter")

    assert _orders(owner) == [(1,)]


def test_a_long_draft_fills_the_screen_under_one_blank_line_below_the_tabs(
    panel: StateController, owner: _Owner
) -> None:
    owner.listings[1] = replace(_listing(episodes=_weekly(15, 16), count=16), anilist_id=1)
    _episode_draft(panel, owner)
    lines: list[str] = _frame(panel, 120, 24).split("\n")
    tabs: int = next(index for index, line in enumerate(lines) if "Subskrypcje" in line)
    crumb: int = next(index for index, line in enumerate(lines) if "Nowa subskrypcja" in line)
    shown: list[str] = [line for line in lines if "] E" in line]

    assert crumb == tabs + 2
    assert len(shown) >= 12


def test_a_click_on_a_draft_box_toggles_its_own_row_and_not_the_cursor_row(
    panel: StateController, owner: _Owner
) -> None:
    _episode_draft(panel, owner)
    lines: list[str] = _frame(panel).split("\n")
    row: int = next(index for index, line in enumerate(lines) if "E2  Odcinek 2" in line)
    point: Point = Point(lines[row].index("[x]") + 1, row)
    click: Click | None = None
    for kind in (MouseEventType.MOUSE_DOWN, MouseEventType.MOUSE_UP):
        click = panel.mouse(MouseEvent(point, kind, MouseButton.LEFT, frozenset()))

    assert click is not None
    assert click.kind is ClickKind.TOGGLE
    assert panel.select(click.value)
    _keys(panel, "space")
    frame: str = _frame(panel)

    assert "[x] E1  Odcinek 1" in frame
    assert "[ ] E2  Odcinek 2" in frame


def test_a_draft_with_every_aired_episode_unmarked_adds_only_the_subscription(
    panel: StateController, owner: _Owner
) -> None:
    _episode_draft(panel, owner)

    _keys(panel, "text:a")
    assert "[ ] E1  Odcinek 1" in _frame(panel)
    _keys(panel, "down", "down", "enter")

    assert ("subscription_add", 1) in owner.calls
    assert _orders(owner, within_s=5.0) == []


@pytest.mark.parametrize("state", ["ordered", "downloaded", "ready"])
def test_the_draft_leaves_out_aired_episodes_already_ordered_or_downloaded(
    panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    def statuses(identifier: int, numbers: tuple[int, ...]) -> tuple[EpisodeStatus, ...]:
        del numbers
        return (EpisodeStatus(EpisodeKey(identifier, 1), state),)

    monkeypatch.setattr(owner, "episode_states", statuses)
    _episode_draft(panel, owner)

    frame: str = _frame(panel)
    assert "E1  Odcinek 1" not in frame
    assert "[x] E2  Odcinek 2" in frame


def test_a_draft_opened_from_the_titles_reads_the_owner_states_of_the_aired_episodes(
    panel: StateController, owner: _Owner
) -> None:
    owner.titles = (_title(1, TitleStatus.RELEASING), _title(7, TitleStatus.NOT_YET_RELEASED))
    with panel._lock:
        panel._adopt_subscriptions({}, [])
    _titles(panel)
    _keys(panel, "text:s")

    assert owner.numbers[-1] == (1, 2)
    assert "[x] E1  Odcinek 1" in _frame(panel)


def test_a_refused_episode_order_keeps_the_added_subscription_and_names_the_reason(
    panel: StateController, owner: _Owner
) -> None:
    owner.order_error = ControlError("refused", code=ControlErrorCode.REFUSED, reason="shutting_down", answered=True)
    _episode_draft(panel, owner)

    _keys(panel, "down", "down", "enter")

    assert _orders(owner) == [(1, 2)]
    assert ("subscription_add", 1) in owner.calls
    assert panel._tab == _Tab.SUBSCRIPTIONS
    assert panel._notice.startswith("Dodano subskrypcję · Nie zlecono · ")
    assert _anime(panel)._pending_batch is None
    assert not _anime(panel)._sending


def test_an_unknown_episode_order_answer_keeps_its_command_for_enter_replay(
    panel: StateController, owner: _Owner
) -> None:
    owner.order_error = ControlError("lost")
    _episode_draft(panel, owner)

    _keys(panel, "down", "down", "enter")

    assert _orders(owner) == [(1, 2)]
    assert panel._notice == "Dodano subskrypcję · Wynik nieznany · Enter sprawdź wynik"
    batch: EpisodeBatch | None = _anime(panel)._pending_batch
    assert batch is not None
    assert batch.keys == (EpisodeKey(1, 1), EpisodeKey(1, 2))
    assert not _anime(panel)._batch_running


def _until(condition: Callable[[], bool]) -> None:
    deadline: float = time.monotonic() + HANG_GUARD_S
    while time.monotonic() < deadline and not condition():
        threading.Event().wait(0.005)
    assert condition()


@pytest.mark.parametrize("pending", [0, 1])
def test_episodes_the_owner_refuses_after_add_are_named_on_the_subscription_list(
    panel: StateController, owner: _Owner, pending: int
) -> None:
    owner.reasons = {1: EpisodeReason.NO_SUGGESTION, 2: EpisodeReason.NO_SUGGESTION}
    owner.pending = pending
    _episode_draft(panel, owner)

    _keys(panel, "down", "down", "enter")

    _until(lambda: "Nie zlecono" in panel._notice)
    assert panel._tab == _Tab.SUBSCRIPTIONS
    assert panel._notice.endswith("Nie zlecono E1\u2013E2: Brak pewnego wydania")
    assert _anime(panel)._pending_batch is None


@pytest.mark.parametrize("listed", [True, False])
def test_enter_on_the_list_replays_a_lost_order_under_its_command_and_resolves_it(
    panel: StateController, owner: _Owner, *, listed: bool
) -> None:
    owner.order_error = ControlError("lost")
    _episode_draft(panel, owner)
    _keys(panel, "down", "down", "enter")
    assert panel._notice == "Dodano subskrypcję · Wynik nieznany · Enter sprawdź wynik"
    if listed:
        with panel._lock:
            panel._adopt_subscriptions({}, [_row("new", "Slime", anilist_id=1)])
    owner.order_error = None

    _keys(panel, "enter")

    _until(lambda: _anime(panel)._pending_batch is None)
    assert _orders(owner) == [(1, 2), (1, 2)]
    assert owner.commands[0] == owner.commands[1]
    assert panel._tab == _Tab.SUBSCRIPTIONS
    assert ("subscription_get", {"subscription_id": "new"}) not in owner.calls
    _until(lambda: not panel._notice)


def test_a_subscribed_entry_offers_its_subscription_instead_of_a_second_one(
    panel: StateController, owner: _Owner
) -> None:
    with panel._lock:
        panel._adopt_subscriptions({}, [_row("a", "Alpha", anilist_id=7)])
    _titles(panel)
    _keys(panel, "down", "text:s")
    assert "Ten sezon jest już subskrybowany · Enter pokaż" in _frame(panel)
    assert ("episodes", 7) not in owner.calls

    _keys(panel, "enter")

    assert ("subscription_get", {"subscription_id": "a"}) in owner.calls
    assert "Subskrypcje \u203a Alpha" in _frame(panel)


@pytest.mark.parametrize(
    ("refusal", "text"),
    [
        ("subscription_limit", "Osiągnięto limit subskrypcji; usuń jedną, aby dodać lub przywrócić"),
        ("subscription_catalog_saved", "AniList nie odpowiada · nową subskrypcję dodasz po powrocie AniList"),
    ],
)
def test_a_refused_add_keeps_the_draft_and_names_the_reason(
    panel: StateController, owner: _Owner, refusal: str, text: str
) -> None:
    owner.refusal = refusal
    _titles(panel)
    _keys(panel, "down", "text:s", "enter")

    assert _anime(panel)._screen is _Screen.DRAFT
    assert panel._tab == _Tab.ANIME
    assert text in _frame(panel)


def test_a_finished_entry_explains_that_it_cannot_be_subscribed(panel: StateController, owner: _Owner) -> None:
    owner.listings[7] = _listing("FINISHED", episodes=_weekly(4, 4))
    _titles(panel)
    _keys(panel, "down", "text:s")

    assert _anime(panel)._screen is _Screen.TITLES
    assert "Nie można zasubskrybować · seria już wyszła w całości" in _frame(panel)


def test_s_on_the_episodes_of_a_finished_entry_marks_every_episode(panel: StateController, owner: _Owner) -> None:
    owner.titles = (owner.titles[0], _title(7, TitleStatus.FINISHED))
    owner.listings[7] = _listing("FINISHED", episodes=_weekly(4, 4), count=4)
    _titles(panel)
    _keys(panel, "down", "enter")
    assert _anime(panel)._screen is _Screen.EPISODES

    _keys(panel, "text:s")

    assert _anime(panel)._screen is _Screen.EPISODES
    assert _anime(panel)._episode_marks == {1, 2, 3, 4}
    assert "Nie można zasubskrybować · seria już wyszła w całości" in _frame(panel)


def test_s_on_a_finished_entry_marks_only_episodes_without_an_order_while_a_marks_all_it_may_repeat(
    panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    held: dict[int, str] = {1: "ready", 2: "downloaded", 3: "ordered", 4: "processing_failed"}

    def statuses(identifier: int, numbers: tuple[int, ...]) -> tuple[EpisodeStatus, ...]:
        return tuple(EpisodeStatus(EpisodeKey(identifier, item), held[item]) for item in numbers if item in held)

    monkeypatch.setattr(owner, "episode_states", statuses)
    owner.titles = (owner.titles[0], _title(7, TitleStatus.FINISHED))
    owner.listings[7] = _listing("FINISHED", episodes=_weekly(6, 6), count=6)
    _titles(panel)
    _keys(panel, "down", "enter")

    _keys(panel, "text:s")
    marked: set[int] = set(_anime(panel)._episode_marks)
    _keys(panel, "text:a")

    assert marked == {5, 6}
    assert _anime(panel)._episode_marks == {1, 2, 4, 5, 6}


def test_an_unknown_cut_point_shows_the_refusal_without_an_add_button(panel: StateController, owner: _Owner) -> None:
    owner.listings[7] = _listing("HIATUS")
    _titles(panel)
    _keys(panel, "down", "text:s")

    frame: str = _frame(panel)
    assert "Nie wiadomo, ile odcinków już wyemitowano" in frame
    assert "Dodaj subskrypcję" not in frame
    assert "\u276f Anuluj" in frame


def test_the_list_drops_the_airing_time_once_the_renderer_clock_passes_it(
    panel: StateController, clock: _Clock
) -> None:
    due: datetime = _NOW + timedelta(minutes=1)
    panel._subscriptions = [
        _row("a", "Alpha", due_at=due.isoformat(), due_number=8, **_waiting("subscription_awaiting_airing"))
    ]
    assert f"E8 · dziś {clock_time(due.isoformat())}" in _frame(panel)

    clock.now += timedelta(minutes=2)

    assert "E8 · Czeka na emisję" in _frame(panel)
    assert "dziś" not in _frame(panel)


def test_f_shows_the_check_result_in_the_row_for_ten_seconds(
    panel: StateController, owner: _Owner, clock: _Clock
) -> None:
    panel._selected = 0
    _keys(panel, "text:f")
    assert ("subscription_check", {"subscription_id": "a"}) in owner.calls
    assert "Sprawdzam…" in _frame(panel)

    panel._receive_check(
        {
            "subscription_id": "a",
            "last_check": {"number": 6, "matching": 0, "uncertain": 8, "mismatched": 4, "outcome": "no_match"},
        }
    )
    frame: str = _frame(panel)
    row: str = next(line for line in frame.splitlines() if "Alpha" in line and "1/4" in line)
    assert "Sprawdzono E6" in row
    assert "Sprawdzono E6: 12 kandydatów, 0 zgodnych (8 niepewnych, 4 niezgodnych)" in frame

    clock.now += timedelta(seconds=11)

    assert "Sprawdzono E6" not in _frame(panel)
    assert "Termin nieznany" in _frame(panel)


@pytest.mark.parametrize(
    ("problem", "auto_enabled", "warning"),
    [
        ("", True, "Tryb próbny · subskrypcje niczego nie pobierają"),
        ("", False, "Tryb próbny · subskrypcje niczego nie pobierają"),
        ("save_failed", True, "Monitoring nie działa: nie można zapisać stanu"),
        ("save_failed", False, "Monitoring nie działa: nie można zapisać stanu"),
    ],
)
def test_the_status_row_ranks_a_monitoring_problem_over_the_shadow_mode_whatever_the_pause(
    panel: StateController, problem: str, auto_enabled: bool, warning: str
) -> None:
    panel._subscriptions_shadow = True
    panel._subscriptions_problem = problem
    panel._snapshot = {"auto_enabled": auto_enabled}

    lines: list[str] = _frame(panel).splitlines()

    labels: int = next(index for index, line in enumerate(lines) if line.strip().startswith("Tytuł"))
    assert lines[labels - 1].strip() == warning
    assert ("Automat wyłączony · O włącz" in lines[-1]) is not auto_enabled
    assert "subskrypcje czekają" not in "\n".join(lines)


def _details(owner: _Owner) -> None:
    owner.listings[1] = replace(
        _listing(episodes=_weekly(2, 4), count=4),
        anilist_id=1,
        specials=(ListedSpecial("S1", "OVA", None),),
    )
    owner.details = {
        "first_target": 3,
        "last_target": 6,
        "last_check": {
            "checked_at": _NOW.isoformat(),
            "number": 3,
            "matching": 0,
            "uncertain": 0,
            "mismatched": 0,
            "outcome": "no_candidates",
        },
    }


def test_enter_opens_the_subscription_details_with_header_targets_and_specials(
    panel: StateController, owner: _Owner
) -> None:
    _details(owner)
    panel._selected = 0
    _keys(panel, "enter")

    frame: str = _frame(panel)
    assert panel._tab == _Tab.ANIME
    assert "Subskrypcje \u203a Alpha" in frame
    assert "Termin nieznany · odcinki 1/4 · gotowe 0" in frame
    assert "Ostatnie sprawdzenie" in frame
    assert "Sprawdzono E3: brak wydań w źródle" in " ".join(frame.split())
    specials: list[str] = [line for line in frame.splitlines() if "Dodatki tego sezonu" in line or "OVA" in line]
    assert len(specials) == 2
    assert all("[ ]" not in line for line in specials)
    assert "Space zaznacz · D pobierz · B Blu-ray · W wstrzymaj · E obejrzane · ? klawisze · Esc wróć" in frame
    assert owner.numbers[-1] == (1, 2, 3, 4, 5, 6)


@pytest.mark.parametrize("changes", [{}, {"problem": "season_unrecognized"}, {"episode_count": 2}])
def test_the_details_status_row_stays_gray_for_every_state(
    panel: StateController, owner: _Owner, changes: Mapping[str, object]
) -> None:
    _details(owner)
    panel._subscriptions = [_row("a", "Alpha", **changes)]
    _keys(panel, "enter")

    rendered: Text = panel.render(120, 30)
    index: int = rendered.plain.index("· odcinki ")

    assert {str(span.style) for span in rendered.spans if span.start <= index < span.end} - {"none"} == {"gray"}


def _highlighted(panel: StateController) -> str:
    rendered: Text = panel.render(120, 30)
    tabs: int = rendered.plain.index("Anime · Lista")
    return next(
        rendered.plain[span.start : span.end]
        for span in rendered.spans
        if span.start >= tabs and str(span.style) == "brand_accent"
    )


def test_details_opened_from_the_list_highlight_the_subscriptions_tab(panel: StateController, owner: _Owner) -> None:
    _details(owner)
    _keys(panel, "enter")

    assert _anime(panel)._screen is _Screen.EPISODES
    assert _highlighted(panel) == "Subskrypcje"


@pytest.mark.parametrize(
    ("opening", "tab"),
    [
        (("text:d", "text:slime", "enter", "text:s"), "Anime"),
        (("left", "left", "text:slime", "enter", "text:s"), "Anime"),
    ],
)
def test_a_draft_highlights_the_tab_it_was_opened_from(
    panel: StateController, opening: tuple[str, ...], tab: str
) -> None:
    _keys(panel, *opening)

    assert _anime(panel)._screen is _Screen.DRAFT
    assert _highlighted(panel) == tab


@pytest.mark.parametrize(
    ("key", "tab", "highlighted"),
    [
        ("tab", _Tab.PROGRESS, "Przetwarzanie"),
        ("right", _Tab.PROGRESS, "Przetwarzanie"),
        ("backtab", _Tab.LIST, "Lista"),
        ("left", _Tab.LIST, "Lista"),
        ("escape", _Tab.SUBSCRIPTIONS, "Subskrypcje"),
    ],
)
def test_tab_keys_in_the_details_move_from_the_subscriptions_tab(
    panel: StateController, owner: _Owner, key: str, tab: int, highlighted: str
) -> None:
    _details(owner)
    _keys(panel, "enter", key)

    assert panel._tab == tab
    assert _highlighted(panel) == highlighted
    assert "Subskrypcje \u203a Alpha" not in _frame(panel)


@pytest.mark.parametrize(
    ("key", "kind"),
    [("text:w", "subscription_pause"), ("text:f", "subscription_check")],
)
def test_details_keys_send_the_subscription_command_and_stay(
    panel: StateController, owner: _Owner, key: str, kind: str
) -> None:
    _details(owner)
    panel._selected = 0
    _keys(panel, "enter", key)

    assert (kind, {"subscription_id": "a"}) in owner.calls
    assert panel._tab == _Tab.ANIME
    assert _anime(panel)._screen is _Screen.EPISODES


@pytest.mark.parametrize("key", ["text:x", "delete"])
def test_removing_from_the_details_returns_to_the_list_with_undo(
    panel: StateController, owner: _Owner, key: str
) -> None:
    _details(owner)
    panel._selected = 0
    _keys(panel, "enter", key)

    assert ("subscription_remove", {"subscription_id": "a"}) in owner.calls
    assert panel._tab == _Tab.SUBSCRIPTIONS
    assert "Usunięto Alpha · Ctrl+Z cofnij" in _frame(panel)


@pytest.mark.parametrize("key", ["text:x", "delete", "text:w", "text:f"])
@pytest.mark.parametrize("opening", ["details", "failed_details"])
def test_a_search_from_the_details_leaves_the_old_subscription_out_of_another_entry(
    panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch, opening: str, key: str
) -> None:
    _details(owner)
    owner.titles = (_title(2, TitleStatus.RELEASING),)
    owner.listings[2] = replace(_listing(episodes=_weekly(2, 4), count=4), anilist_id=2)
    franchise: Callable[..., Franchise] = owner.franchise
    failures: list[int] = [1] if opening == "failed_details" else []

    def flaky(identifier: int, *, cancel: object = None) -> Franchise:
        if failures:
            failures.pop()
            raise OSError
        return franchise(identifier, cancel=cancel)

    monkeypatch.setattr(owner, "franchise", flaky)
    panel._selected = 0
    _keys(panel, "enter")
    if opening == "failed_details":
        assert _anime(panel)._screen is _Screen.PROBLEM
        _keys(panel, "enter", "text:slime", "enter")
    else:
        _keys(panel, "text:/", "text:slime", "enter")
    listing: EpisodeListing | None = _anime(panel)._listing
    assert _anime(panel)._screen is _Screen.EPISODES
    assert listing is not None
    assert listing.anilist_id == 2
    opened: int = len(owner.calls)

    _keys(panel, key)

    assert not [call for call in owner.calls[opened:] if call[0].startswith("subscription_")]


def test_esc_from_the_details_returns_to_the_list(panel: StateController, owner: _Owner) -> None:
    _details(owner)
    panel._selected = 0
    _keys(panel, "enter", "escape")

    assert panel._tab == _Tab.SUBSCRIPTIONS
    assert panel._selected == 0


def test_a_check_finished_while_the_details_are_open_updates_their_header(
    panel: StateController, owner: _Owner
) -> None:
    _details(owner)
    panel._selected = 0
    _keys(panel, "enter")

    panel._receive_check(
        {
            "subscription_id": "a",
            "last_check": {"checked_at": _NOW.isoformat(), "number": 3, "matching": 1, "outcome": "proposed"},
        }
    )

    assert "Sprawdzono E3: 1 kandydat, 1 zgodnych · tryb próbny" in " ".join(_frame(panel).split())


@pytest.mark.parametrize("screen", ["list", "draft", "details"])
def test_the_list_the_draft_and_the_details_fit_every_terminal_size_and_recover_after_a_too_small_one(
    panel: StateController, owner: _Owner, screen: str
) -> None:
    _details(owner)
    if screen == "draft":
        _titles(panel)
        _keys(panel, "down", "text:s")
    elif screen == "details":
        panel._selected = 0
        _keys(panel, "enter")
    sizes: list[tuple[int, int]] = [(120, 30), (50, 24), (50, 12), (49, 12), (50, 12), (49, 24), (120, 11), (30, 8)]

    frames: list[str] = [_frame(panel, columns, rows) for columns, rows in sizes]

    for (columns, rows), frame in zip(sizes, frames, strict=True):
        lines: list[str] = frame.splitlines()
        assert len(lines) <= rows
        assert all(Text(line).cell_len <= columns for line in lines)
    assert frames[2] == frames[4]
    assert "Powiększ terminal do 50 x 12" in frames[3]
    assert "Powiększ terminal do 50 x 12" in frames[7]


def test_targets_beyond_the_catalogue_count_stay_listed_without_a_conflict_in_the_list_and_details(
    panel: StateController, owner: _Owner
) -> None:
    _details(owner)
    panel._subscriptions = [_row("a", "Alpha", episode_count=4)]
    assert "Konflikt" not in _frame(panel)

    panel._selected = 0
    _keys(panel, "enter")
    frame: str = _frame(panel)

    assert "Konflikt" not in frame
    assert "Odcinek 5" in frame
    assert "Odcinek 6" in frame


def _beyond_target(
    panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch, state: str, reason: str
) -> threading.Event:
    reached: threading.Event = threading.Event()

    def statuses(identifier: int, numbers: tuple[int, ...]) -> tuple[EpisodeStatus, ...]:
        del numbers
        return (EpisodeStatus(EpisodeKey(identifier, 6), state, reason, "previous"),)

    def boundary(*args: object, **kwargs: object) -> None:
        del args, kwargs
        reached.set()
        raise OSError

    monkeypatch.setattr(owner, "episode_states", statuses)
    monkeypatch.setattr(owner, "episode_download", boundary, raising=False)
    monkeypatch.setattr(owner, "episode_offer_start", boundary, raising=False)
    panel._selected = 0
    _keys(panel, "enter")
    _frame(panel)
    _keys(panel, "end")
    _frame(panel)
    anime: AnimeController = _anime(panel)
    assert anime._view.items[anime._view.cursor].key == "6"
    return reached


@pytest.mark.parametrize("key", ["text:d", "text:i", "text:p"])
@pytest.mark.parametrize("empty", [False, True])
def test_d_i_and_p_on_a_target_beyond_the_catalogue_reach_the_owner(
    panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch, key: str, empty: bool
) -> None:
    _details(owner)
    if empty:
        owner.listings[1] = replace(owner.listings[1], episodes=())
    reached: threading.Event = _beyond_target(panel, owner, monkeypatch, "failed", "source_failed")
    assert {"3", "4", "5", "6"} <= {item.key for item in _anime(panel)._view.items}

    _keys(panel, key)

    assert reached.wait(HANG_GUARD_S)


def test_a_target_the_owner_reports_as_not_aired_is_not_sent(
    panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    _details(owner)
    reached: threading.Event = _beyond_target(panel, owner, monkeypatch, "not_ordered", "subscription_awaiting_airing")

    _keys(panel, "text:d")

    assert not reached.is_set()
    assert "E6 jeszcze nie wyemitowano" in _frame(panel)


def test_a_related_ova_is_listed_in_the_details_and_enter_opens_its_episodes(
    panel: StateController, owner: _Owner
) -> None:
    _details(owner)
    owner.extras = (
        FranchiseEntry(
            9, "Slime OVA", "Slime OVA", None, "OVA", "FINISHED", 2025, None, "SIDE_STORY", EntryGroup.EXTRA
        ),
    )
    owner.listings[9] = replace(_listing("FINISHED", episodes=_weekly(1, 1), count=1), anilist_id=9)
    panel._selected = 0
    _keys(panel, "enter")
    assert "Slime OVA" in _frame(panel)

    _keys(panel, "end", "enter")

    assert ("episodes", 9) in owner.calls
    assert _anime(panel)._screen is _Screen.EPISODES
    assert "Subskrypcje \u203a" not in _frame(panel)


def test_a_draft_with_aired_episodes_starts_on_the_first_marked_one_and_reaches_add_by_arrow_at_50x12(
    panel: StateController, owner: _Owner
) -> None:
    _episode_draft(panel, owner)

    assert "\u276f [x] E1  Odcinek 1" in _frame(panel, 50, 12)
    _keys(panel, "down", "down")
    assert "\u276f Dodaj subskrypcję" in _frame(panel, 50, 12)


def test_the_draft_description_is_reachable_by_keyboard_in_a_short_terminal(panel: StateController) -> None:
    _titles(panel)
    _keys(panel, "down", "text:s")
    assert "\u276f Dodaj subskrypcję" in _frame(panel)
    _keys(panel, "down", "up")
    assert "\u276f Dodaj subskrypcję" in _frame(panel)
    frames: list[str] = [_frame(panel, 50, 12)]
    assert "\u276f Dodaj subskrypcję" in frames[0]

    for _ in range(12):
        _keys(panel, "up")
        frames.append(_frame(panel, 50, 12))

    assert "Nowa subskrypcja \u203a Slime 7" in frames[0]
    assert any("Kolejne odcinki pobiorę po emisji" in frame for frame in frames)
    assert any("jeszcze nieznane" in frame for frame in frames)


@pytest.mark.parametrize(("key", "back"), [("backtab", ("backtab",)), ("tab", ("backtab", "backtab", "backtab"))])
def test_switching_tabs_from_an_open_range_closes_it_with_the_subscription_context(
    panel: StateController, owner: _Owner, key: str, back: tuple[str, ...]
) -> None:
    _details(owner)
    _keys(panel, "enter", "text:z", "text:1", "text:-", "text:2")
    assert "Zakres:" in _frame(panel)

    _keys(panel, key, *back)
    anime: AnimeController = _anime(panel)
    frame: str = _frame(panel)

    assert panel._tab == _Tab.ANIME
    assert anime._range_input is None
    assert not anime.input_focused
    assert "Zakres:" not in frame
    assert "Enter zastosuj" not in frame
    _keys(panel, "text:k")
    assert anime._query == "k"


def _detail_rows(panel: StateController, columns: int, rows: int) -> list[str]:
    anime: AnimeController = _anime(panel)
    seen: list[str] = []
    while True:
        lines: list[str] = _frame(panel, columns, rows).splitlines()
        frame: AnimeFrame | None = anime._panel._frame
        assert frame is not None
        seen.append(lines[panel._anime_top + frame.first_row + anime._view.cursor - anime._view.offset].strip())
        if anime._view.cursor >= len(anime._view.items) - 1:
            return seen
        _keys(panel, "down")


@pytest.mark.parametrize("rows", [24, 12])
def test_every_subscription_fact_is_reachable_in_the_details_of_a_narrow_terminal(
    panel: StateController, owner: _Owner, rows: int
) -> None:
    _details(owner)
    title: str = "That Time I Got Reincarnated as a Slime " * 10 + "Finale"
    check: str = "Sprawdzono E3: 13 kandydatów, 1 zgodnych (8 niepewnych, 4 niezgodnych) · tryb próbny"
    owner.details["last_check"] = {
        "checked_at": _NOW.isoformat(),
        "number": 3,
        "matching": 1,
        "uncertain": 8,
        "mismatched": 4,
        "outcome": "proposed",
    }
    panel._subscriptions = [_row("a", title, episode_count=12, ready=2)]
    _keys(panel, "enter")

    lines: list[str] = _frame(panel, 50, rows).splitlines()
    assert lines[_line(lines, "Ostatnie sprawdzenie")].strip().startswith("Ostatnie sprawdzenie")
    assert "? klawisze" in "\n".join(lines)
    _keys(panel, "text:?")
    shown: str = " ".join(_detail_rows(panel, 50, rows))

    assert title in shown
    assert "Termin nieznany · odcinki 1/12 · gotowe 2" in shown
    assert check in shown


def _line(lines: list[str], needle: str) -> int:
    return next(index for index, line in enumerate(lines) if needle in line)


def test_the_details_keep_every_subscription_key_visible_in_a_narrow_terminal(
    panel: StateController, owner: _Owner
) -> None:
    _details(owner)
    panel._selected = 0
    _keys(panel, "enter")

    frame: str = _frame(panel, 50, 24)
    for hint in ("D pobierz", "W wstrzymaj", "? klawisze", "Esc wróć"):
        assert hint in frame
    _keys(panel, "text:?")
    shown: str = " ".join(_detail_rows(panel, 50, 24))
    for hint in ("R sprawdź teraz", "Del usuń"):
        assert hint in " ".join(shown.split())


_WAITS: str = (_NOW + timedelta(hours=1)).isoformat()


def _polish(owner: _Owner, monkeypatch: pytest.MonkeyPatch, states: dict[int, EpisodeStatus]) -> None:
    _details(owner)

    def statuses(identifier: int, numbers: tuple[int, ...]) -> tuple[EpisodeStatus, ...]:
        owner.numbers.append(tuple(numbers))
        return tuple(states[number] for number in numbers if number in states and identifier == 1)

    monkeypatch.setattr(owner, "episode_states", statuses)


def _due(number: int, **changes: object) -> EpisodeStatus:
    reason: EpisodeReason = (
        EpisodeReason.SUBSCRIPTION_AWAITING_POLISH
        if "polish_wait_until" in changes
        else EpisodeReason.SUBSCRIPTION_AWAITING_RELEASE
    )
    status: EpisodeStatus = EpisodeStatus(EpisodeKey(1, number), "not_ordered", reason, polish="unknown")
    return replace(status, **changes)  # type: ignore[arg-type]


def _row_of(frame: str, number: int) -> str:
    return next(line for line in frame.splitlines() if f" {number} " in line and "Odcinek" in line)


def test_download_now_key(panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch) -> None:
    _polish(owner, monkeypatch, {3: _due(3, polish_wait_until=_WAITS)})
    _keys(panel, "enter", "text:t")
    sent_on_first: list[tuple[str, object]] = [item for item in owner.calls if item[0] == "subscription_check"]
    first: str = _frame(panel, 50, 24)
    _keys(panel, "down", "down")
    narrow: str = _frame(panel, 50, 24)
    _keys(panel, "text:t")

    assert sent_on_first == []
    assert "T pobierz teraz" not in first
    assert ("subscription_check", {"subscription_id": "a", "number": 3}) in owner.calls
    for hint in ("T pobierz teraz", "? klawisze", "Esc wróć"):
        assert hint in narrow
    assert _anime(panel)._screen is _Screen.EPISODES


def test_polish_state_per_target(panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch) -> None:
    _polish(owner, monkeypatch, {3: _due(3, polish_wait_until=_WAITS), 4: _due(4, polish_skipped=True)})
    _keys(panel, "enter", "down", "down")
    frame: str = _frame(panel)
    joined: str = " ".join(frame.split())

    assert "Czeka na PL" in _row_of(frame, 3)
    assert "Czeka na wydanie" in _row_of(frame, 4)
    assert f"PL: nieznane · czekam do {clock_time(_WAITS)}" in joined


def test_polish_line_follows_the_highlighted_target(
    panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    later: str = (_NOW + timedelta(hours=5)).isoformat()
    _polish(owner, monkeypatch, {3: _due(3, polish_wait_until=_WAITS), 4: _due(4, polish_wait_until=later)})
    _keys(panel, "enter")
    first: str = " ".join(_frame(panel).split())
    _keys(panel, "down", "down", "down")
    highlighted: str = " ".join(_frame(panel).split())
    _keys(panel, "text:?")
    details: str = " ".join(_frame(panel, 50, 24).split())

    assert f"E3 PL: nieznane · czekam do {clock_time(_WAITS)}" in first
    assert f"E4 PL: nieznane · czekam do {clock_time(later)}" in highlighted
    assert clock_time(_WAITS) not in highlighted
    assert f"czekam do {clock_time(later)}" in details


@pytest.mark.parametrize(
    ("history", "wait", "skipped", "text"),
    [
        ("present", _WAITS, False, f"PL: zwykle jest · czekam do {clock_time(_WAITS)}"),
        ("absent", None, False, "PL: brak w poprzednim odcinku · pobieram od razu"),
        ("unknown", _WAITS, False, f"PL: nieznane · czekam do {clock_time(_WAITS)}"),
        ("present", None, True, "PL: zwykle jest · bez czekania na PL"),
    ],
)
def test_polish_line_names_the_history_and_the_wait(
    history: str, wait: str | None, *, skipped: bool, text: str
) -> None:
    assert polish_line(history, wait, skipped=skipped) == text


def test_polish_state_refreshes_on_revision(
    panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    states: dict[int, EpisodeStatus] = {3: _due(3, polish_wait_until=_WAITS)}
    _polish(owner, monkeypatch, states)
    _keys(panel, "enter")
    states[3] = _due(3, polish_skipped=True)
    session: ResidentSession = cast(
        "ResidentSession",
        SimpleNamespace(command=lambda *args: {}, library=lambda: (), acquisition_states=lambda hashes: []),
    )
    panel._snapshot = {"auto_enabled": True, "subscriptions_revision": 1}
    panel._receive(session, {"event": "state_changed", "payload": dict(panel._snapshot)})
    unchanged: str = _row_of(_frame(panel), 3)
    panel._receive(session, {"event": "state_changed", "payload": {**panel._snapshot, "subscriptions_revision": 2}})

    assert "Czeka na PL" in unchanged
    assert "Czeka na wydanie" in _row_of(_frame(panel), 3)


def test_download_now_refusal_refreshes(panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch) -> None:
    states: dict[int, EpisodeStatus] = {3: _due(3, polish_wait_until=_WAITS)}
    _polish(owner, monkeypatch, states)
    answer: Callable[[str, Mapping[str, object] | None], Mapping[str, object]] = owner.command

    def command(kind: str, payload: Mapping[str, object] | None = None) -> Mapping[str, object]:
        if kind == "subscription_check" and payload is not None and "number" in payload:
            states[3] = _due(3)
            raise ControlError("refused", code=ControlErrorCode.REFUSED, reason="target_not_waiting", answered=True)
        return answer(kind, payload)

    monkeypatch.setattr(owner, "command", command)
    _keys(panel, "enter", "down", "down", "text:t")
    frame: str = _frame(panel)

    assert "Ten odcinek już nie czeka na polskie napisy" in " ".join(frame.split())
    assert "Czeka na PL" not in _row_of(frame, 3)
    assert "T pobierz teraz" not in frame


@pytest.mark.parametrize(
    ("notices", "text"),
    [
        ((TargetNotice("stalled"),), "E6: wydanie stoi"),
        ((TargetNotice("metadata_timeout"),), "E6: wydanie stoi"),
        ((TargetNotice("rejected", "no_video_stream"),), "E6: wydanie odrzucone (brak obrazu)"),
        ((TargetNotice("rejected", "fragment_duration"),), "E6: wydanie odrzucone (za krótki plik)"),
        (
            (TargetNotice("rejected", "no_dialogue_subtitles"),),
            "E6: wydanie odrzucone (brak napisów dialogowych)",
        ),
        ((TargetNotice("pack"),), "E6: wydanie okazało się paczką"),
        ((TargetNotice("ambiguous"),), "E6: wydanie ma niejednoznaczny plik"),
        ((TargetNotice("no_match"),), "E6: plik to nie ten odcinek"),
        ((TargetNotice("recheck"),), "E6: plik nie przeszedł ponownej kontroli"),
        ((TargetNotice("taken"),), "E6: plik należy już do innego odcinka"),
        ((TargetNotice("failed"),), "E6: pobieranie nie powiodło się"),
        ((TargetNotice("no_admissible", "12/0/0"),), "E6: brak pewnego wydania (12 wydań, 0 zgodnych)"),
        ((TargetNotice("no_admissible", "1/1/0"),), "E6: brak pewnego wydania (1 wydanie, 1 zgodne)"),
        (
            (TargetNotice("no_admissible", "3/0/1"),),
            "E6: brak pewnego wydania (3 wydania, 0 zgodnych, 1 już próbowane)",
        ),
        (
            (TargetNotice("no_admissible", "22/3/5"),),
            "E6: brak pewnego wydania (22 wydania, 3 zgodne, 5 już próbowanych)",
        ),
        ((TargetNotice("no_admissible"),), "E6: brak pewnego wydania"),
        ((TargetNotice("no_admissible", "12/0"),), "E6: brak pewnego wydania"),
        ((TargetNotice("no_admissible", "x/y/z"),), "E6: brak pewnego wydania"),
        ((TargetNotice("threshold", "0/720"),), "E6: czekam na 1080p (dostępne 720p)"),
        ((TargetNotice("threshold", "0"),), "E6: czekam na 1080p"),
        ((TargetNotice("threshold", "1/720"),), "E6: czekam na 1080p lub 2160p (dostępne 720p)"),
        ((TargetNotice("threshold", "2/480"),), "E6: czekam na 1080p, 2160p lub 720p (dostępne 480p)"),
        ((TargetNotice("threshold", "3"),), "E6: czekam na znaną rozdzielczość"),
        ((TargetNotice("threshold", "9/720"),), "E6: czekam na lepszą rozdzielczość"),
        ((TargetNotice("threshold", "0/?"),), "E6: czekam na lepszą rozdzielczość"),
        ((TargetNotice("pending", "1080"),), "E6: czekam na sprawdzenie wydań 1080p"),
        ((TargetNotice("pending", ""),), "E6: czekam na sprawdzenie wydań"),
        ((TargetNotice("sources_down", "3"),), "E6: źródła wydań nie odpowiadają od 3 h"),
        ((TargetNotice("sources_down", "-1"),), "E6: źródła wydań nie odpowiadają"),
        ((TargetNotice("sources_down"),), "E6: źródła wydań nie odpowiadają"),
        ((TargetNotice("no_polish_after_wait", "120"),), "E6: brak PL po 2 h"),
        ((TargetNotice("no_polish_after_wait", "90"),), "E6: brak PL po 1 h 30 min"),
        ((TargetNotice("no_polish_after_wait", "30"),), "E6: brak PL po 30 min"),
        ((TargetNotice("no_polish_after_wait", "2h"),), "E6: brak PL"),
        ((TargetNotice("stalled"), TargetNotice("threshold", "0")), "E6: wydanie stoi · czekam na 1080p"),
        ((), ""),
    ],
)
def test_notice_line_names_each_reason(notices: tuple[TargetNotice, ...], text: str) -> None:
    assert notice_line(6, notices) == text


def test_notice_line_follows_the_highlighted_target(
    panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    _polish(
        owner,
        monkeypatch,
        {
            3: _due(3, notices=(TargetNotice("stalled"), TargetNotice("threshold", "0"))),
            4: _due(4, notices=(TargetNotice("pack"),)),
        },
    )
    _keys(panel, "enter")
    first: str = " ".join(_frame(panel).split())
    _keys(panel, "down", "down", "down")
    highlighted: str = " ".join(_frame(panel).split())
    _keys(panel, "text:?")
    details: str = " ".join(_frame(panel, 50, 24).split())

    assert "E3: wydanie stoi · czekam na 1080p" in first
    assert "E4: wydanie okazało się paczką" in highlighted
    assert "E3: wydanie stoi" not in highlighted
    assert "E4: wydanie okazało się paczką" in details
