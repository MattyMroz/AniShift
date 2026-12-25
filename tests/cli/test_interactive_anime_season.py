from __future__ import annotations

import re
import threading
import webbrowser
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Final, cast

import pytest
import test_subscription_draft as drafts
from PIL import Image
from prompt_toolkit.data_structures import Point
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from rich.text import Text
from test_interactive_mal_list import _Covers, _entry, _frame, _header, _now
from test_interactive_mal_list_edit import _edits, _end_resident, _Jobs
from test_interactive_mal_list_links import _build as _built
from test_interactive_mal_list_links import _Owner as _ListOwner

from anishift.application import (
    BroadcastSeason,
    ListRow,
    MalStatus,
    SeasonName,
    SeasonTitle,
    TitleCandidate,
    TitleStatus,
)
from anishift.application.mal_list.types import ListConnection
from anishift.cli.interactive import anime_season as module
from anishift.cli.interactive.anime import AnimeController, _Screen
from anishift.cli.interactive.anime_season import SeasonCovers, SeasonView, opening_season
from anishift.cli.interactive.covers import CoverImages
from anishift.cli.interactive.mal_list import CoverStore
from anishift.cli.interactive.native_image import NATIVE_IMAGE_ANCHOR
from anishift.cli.interactive.pointer import POINTER, Click, ClickKind, TextPoint, click_at
from anishift.cli.interactive.state import StateController, StateResult, _Tab, tab_key
from anishift.errors import ErrorCode
from anishift.platform.local_control import ControlError, ControlErrorCode
from anishift.services.catalog.types import EpisodeAiring

pytestmark = pytest.mark.unit

_FALL: Final[BroadcastSeason] = BroadcastSeason(2026, SeasonName.FALL)
_WINTER: Final[BroadcastSeason] = _FALL.following()
_SUMMER: Final[BroadcastSeason] = _FALL.previous()
_SIZES: Final[tuple[tuple[int, int], ...]] = ((120, 32), (80, 24), (60, 16), (80, 8))
_DOWN: Final[str] = "AniList nie odpowiada · R spróbuj ponownie"


def _title(  # noqa: PLR0913
    identifier: int,
    name: str,
    *,
    romaji: str | None = None,
    mal_id: int | None = None,
    start: date | None = date(2026, 10, 4),
    month: int | None = 10,
    year: int | None = 2026,
    kind: str | None = "TV",
    status: TitleStatus = TitleStatus.RELEASING,
    studios: tuple[str, ...] = ("Aoi Works",),
    genres: tuple[str, ...] = ("Action",),
    airing: EpisodeAiring | None = None,
    trailer: str | None = None,
    cover: bool = True,
) -> SeasonTitle:
    candidate: TitleCandidate = TitleCandidate(
        identifier,
        romaji or name,
        name if romaji else None,
        None,
        (),
        year,
        "FALL",
        kind,
        12,
        status,
        (),
        start=start,
        cover_url=f"https://s4.anilist.co/{identifier}.jpg" if cover else None,
        mal_id=mal_id,
    )
    return SeasonTitle(candidate, genres, studios, airing, trailer, month)


_SHOWN: Final[tuple[SeasonTitle, ...]] = (
    _title(
        1,
        "Alpha",
        romaji="Aoi Umi",
        mal_id=11,
        genres=("Drama", "Thriller"),
        airing=EpisodeAiring(3, datetime(2026, 10, 18, 15, 30, tzinfo=UTC)),
        trailer="dQw4w9WgXcQ",
    ),
    _title(7, "Kuroi Tokei", mal_id=21, start=date(2026, 10, 2), status=TitleStatus.NOT_YET_RELEASED),
    _title(3, "Bravo Shorts", kind="TV_SHORT", start=None, month=11, studios=("Kiri", "Sora Pictures")),
    _title(4, "Lost Umi", kind=None, start=None, month=None, studios=(), genres=(), cover=False),
    _title(5, "Shiroi Film", kind="MOVIE", start=date(2027, 1, 8), status=TitleStatus.NOT_YET_RELEASED),
)


def _many(count: int) -> tuple[SeasonTitle, ...]:
    return tuple(
        _title(
            number,
            f"Kuroi Tokei no Monogatari {number:03}" + " to Shiroi Kage" * (number % 4),
            romaji=None if number % 3 else f"Black Clock {number:03}",
            mal_id=number,
            start=date(2026, 10, 1) + timedelta(days=number % 60) if number % 7 else None,
            month=number % 12 + 1 if number % 14 else None,
            kind=("TV", "TV_SHORT", "TV", "MOVIE", "ONA")[number % 5],
            studios=(f"Studio {number % 9}", "Aoi Umi Pictures")[: number % 3],
            genres=("Adventure", "Slice of Life", "Mystery", "Romance", "Sci-Fi")[: number % 6],
            airing=EpisodeAiring(number % 12 + 1, datetime(2026, 10, 18, 15, 30, tzinfo=UTC)),
            trailer="dQw4w9WgXcQ" if number % 2 else None,
        )
        for number in range(1, count + 1)
    )


class _Owner(_ListOwner):
    def __init__(self) -> None:
        super().__init__()
        self.seasons: dict[BroadcastSeason, tuple[SeasonTitle, ...]] = {
            _FALL: _SHOWN,
            _WINTER: (_title(9, "Haru no Kage", start=date(2027, 1, 9), year=2027),),
            _SUMMER: (_title(8, "Natsu no Tokei", start=date(2026, 7, 9)),),
        }
        self.outside: tuple[ListRow, ...] = ()
        self.failure: Exception | None = None
        self.asked: list[tuple[BroadcastSeason, bool]] = []
        self.mal.outside = (replace(_entry(21, "Kuroi Tokei", parts=12), listed=None),)

    def season_titles(self, season: BroadcastSeason, *, refresh: bool = False) -> tuple[SeasonTitle, ...]:
        self.asked.append((season, refresh))
        if self.failure is not None:
            raise self.failure
        return self.seasons.get(season, ())


def _down() -> ControlError:
    reason: str = ErrorCode.TITLE_CATALOG_FAILED.value
    return ControlError(reason, code=ControlErrorCode.REFUSED, reason=reason, answered=True)


@pytest.fixture
def owner() -> _Owner:
    return _Owner()


@pytest.fixture
def opened() -> list[str]:
    return []


@pytest.fixture
def moments(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    clock: list[float] = [100.0]
    monkeypatch.setattr("anishift.cli.interactive.anime_season.time.monotonic", lambda: clock[0])
    return clock


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch, owner: _Owner, opened: list[str]) -> Iterator[StateController]:
    controller: StateController = _build(monkeypatch, owner, opened)
    try:
        yield controller
    finally:
        controller.close()


def _build(
    monkeypatch: pytest.MonkeyPatch,
    owner: _Owner,
    opened: list[str],
    run: Callable[[Callable[[], None]], None] = _now,
) -> StateController:
    monkeypatch.setattr(module, "_SETTLE_S", 0.0)
    controller: StateController = _built(monkeypatch, owner)
    season: SeasonView = _anime(controller)._season
    season._run = run

    def open_browser(address: str) -> bool:
        opened.append(address)
        return True

    season._open_browser = open_browser
    controller._switch_tab(_Tab.ANIME)
    _anime(controller).start_search()
    return controller


def _anime(controller: StateController) -> AnimeController:
    return drafts._anime(controller)


def _press(controller: StateController, *keys: str) -> None:
    for key in keys:
        controller._mal._pressed = ("", 0.0)
        drafts._keys(controller, key)


def _names(controller: StateController) -> list[str]:
    controller.render(120, 32)
    return [item.title for item in _anime(controller)._view.items]


def _chosen(controller: StateController) -> str:
    frame: list[str] = _frame(controller).splitlines()
    return re.split(r" {2,}", next(line for line in frame if POINTER in line).partition(POINTER)[2])[1]


def _line(controller: StateController, text: str, columns: int = 120, rows: int = 32) -> str:
    return next(line for line in _frame(controller, columns, rows).splitlines() if text in line)


def _under(controller: StateController, columns: int = 120, rows: int = 32) -> list[str]:
    lines: list[str] = _frame(controller, columns, rows).splitlines()
    keys: int = next(index for index, line in enumerate(lines) if "klawisze" in line)
    while "·" in lines[keys - 1] and any(part in lines[keys - 1] for part in ("F formaty", "T zwiastun", "Enter ")):
        keys -= 1
    return [line.strip() for line in lines[keys - 4 : keys]]


def _click(controller: StateController, text: str, columns: int = 120, rows: int = 32) -> Click:
    frame: Text = controller.render(columns, rows)
    lines: list[str] = frame.plain.splitlines()
    row: int = next(index for index, line in enumerate(lines) if text in line)
    column: int = Text(lines[row][: lines[row].index(text)]).cell_len
    named: Click = click_at(frame, TextPoint(row, column))
    point: Point = Point(column, row)
    controller.mouse(MouseEvent(point, MouseEventType.MOUSE_DOWN, MouseButton.LEFT, frozenset()))
    taken: Click | None = controller.mouse(MouseEvent(point, MouseEventType.MOUSE_UP, MouseButton.LEFT, frozenset()))
    assert taken == named
    if named.kind is ClickKind.KEY:
        _press(controller, named.key)
    return named


def test_down_in_the_empty_field_opens_the_season_and_esc_or_slash_returns(panel: StateController) -> None:
    anime: AnimeController = _anime(panel)
    assert "Enter szukaj · ↓ sezon · Esc wróć" in _frame(panel)
    _press(panel, "down")
    assert anime._screen is _Screen.SEASON
    assert "Lato 2026 · Jesień 2026 · Zima 2027" in _frame(panel)
    _press(panel, "escape")
    assert (anime._screen, anime.input_focused) == (_Screen.QUERY, False)
    _press(panel, "down")
    assert anime._screen is _Screen.SEASON
    _press(panel, "text:/")
    assert (anime._screen, anime.input_focused) == (_Screen.QUERY, True)
    _press(panel, "text:f")
    assert anime._query == "f"


def test_the_footer_names_the_keys_in_two_lines_at_80_columns(panel: StateController) -> None:
    _press(panel, "down")
    lines: list[str] = [line.strip() for line in _frame(panel, 80, 24).splitlines()]

    assert lines[-3:-1] == [
        "Enter odcinki · T zwiastun · S subskrybuj · N na listę · ←→ sezon",
        "F formaty · G sortowanie · W kolumny · ? klawisze · Esc wróć",
    ]


def test_a_click_on_the_footer_opens_the_season(panel: StateController) -> None:
    assert _click(panel, "↓ sezon").key == "down"
    assert _anime(panel)._screen is _Screen.SEASON


def test_the_empty_field_names_the_season_a_click_opens_and_later_the_one_seen_last(panel: StateController) -> None:
    assert _click(panel, "↓ Sezony: Jesień 2026").key == "down"
    assert _anime(panel)._screen is _Screen.SEASON
    _press(panel, "right", "escape")

    assert "↓ Sezony: Zima 2027" in _frame(panel)


def test_down_over_a_typed_text_does_what_it_did(panel: StateController, owner: _Owner) -> None:
    _press(panel, "text:kuroi", "down")

    assert "↓ Sezony" not in _frame(panel)
    assert _anime(panel)._screen is _Screen.QUERY
    assert _anime(panel)._query == "kuroi"
    assert "↓ sezon" not in _frame(panel)
    assert owner.asked == []


@pytest.mark.parametrize(
    ("today", "season"),
    [
        (date(2026, 10, 1), _FALL),
        (date(2026, 12, 10), _FALL),
        (date(2026, 12, 11), _WINTER),
        (date(2026, 12, 31), _WINTER),
        (date(2027, 1, 1), _WINTER),
        (date(2027, 3, 11), _WINTER.following()),
    ],
)
def test_the_first_visit_opens_the_running_season_or_the_next_one_in_its_last_three_weeks(
    today: date, season: BroadcastSeason
) -> None:
    assert opening_season(today) == season


def test_a_later_visit_opens_the_season_seen_last_on_the_same_title(panel: StateController, owner: _Owner) -> None:
    _press(panel, "down", "down", "right", "left", "left", "escape")
    _press(panel, "down")
    assert "Wiosna 2026 · Lato 2026 · Jesień 2026" in _frame(panel)
    _press(panel, "right")
    assert _chosen(panel) == "Kuroi Tokei"
    panel._switch_tab(_Tab.PROGRESS)
    panel._switch_tab(_Tab.ANIME)
    assert _chosen(panel) == "Kuroi Tokei"
    assert owner.asked == [(_FALL, False), (_WINTER, False), (_SUMMER, False)]


def test_the_arrows_and_a_click_on_a_neighbour_change_the_season(panel: StateController) -> None:
    _press(panel, "down")
    frame: Text = panel.render(120, 32)
    chosen: set[str] = {frame.plain[span.start : span.end] for span in frame.spans if str(span.style) == "brand_accent"}
    assert "Jesień 2026" in chosen
    assert not {"Lato 2026", "Zima 2027"} & chosen
    assert _click(panel, "Zima 2027").key == "right"
    assert _names(panel) == ["Haru no Kage"]
    assert _click(panel, "Jesień 2026").key == "left"
    _press(panel, "left")
    assert _names(panel) == ["Natsu no Tokei"]
    assert panel._tab == _Tab.ANIME


def test_the_tab_key_still_switches_the_panel_tab(panel: StateController) -> None:
    _press(panel, "down", "tab")
    assert panel._tab == _Tab.LIST


def test_the_seasons_end_at_the_first_one_anilist_has_nothing_for(panel: StateController) -> None:
    _press(panel, "down", "right", "right")
    assert "Zima 2027 · Wiosna 2027 · Lato 2027" in _frame(panel)
    assert "Brak zapowiedzi" in _frame(panel)
    assert _click(panel, "Lato 2027").kind is ClickKind.NONE
    _press(panel, "right")
    assert "Zima 2027 · Wiosna 2027 · Lato 2027" in _frame(panel)


def test_an_empty_season_of_the_past_lets_the_owner_go_both_ways(panel: StateController, owner: _Owner) -> None:
    owner.seasons[_SUMMER] = ()
    _press(panel, "down", "left")
    assert "Brak zapowiedzi" in _frame(panel)
    _press(panel, "left")
    assert "Zima 2026 · Wiosna 2026 · Lato 2026" in _frame(panel)
    _press(panel, "right", "right")
    assert _names(panel)[0] == "Alpha"


def test_the_table_gives_the_start_the_owner_values_the_studio_and_the_kind(panel: StateController) -> None:
    _press(panel, "down", "text:f")
    frame: str = _frame(panel)

    assert _header(frame).split() == ["Start", "Tytuł", "Ocena", "Odcinki", "Studio", "Typ"]
    assert _line(panel, " Alpha ").split()[-7:] == ["04.10", "Alpha", "–", "0/4", "Aoi", "Works", "TV"]
    assert _line(panel, "Kuroi Tokei").split() == ["02.10", "Kuroi", "Tokei", "–", "–", "Aoi", "Works", "TV"]
    assert _line(panel, "Bravo Shorts").split()[:3] == ["lis", "Bravo", "Shorts"]
    assert "Kiri, Sora Pictur…  TV krótkie" in _line(panel, "Bravo Shorts")
    assert _line(panel, "Lost Umi").split() == ["–", "Lost", "Umi", "–", "–", "–", "–"]
    assert _line(panel, "Shiroi Film").split()[0] == "08.01.2027"
    assert _line(panel, "Shiroi Film").split()[-1] == "Film"


def test_without_a_known_list_the_owner_columns_and_n_are_left_out(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, opened: list[str]
) -> None:
    owner.mal.connection, owner.mal.read_at, owner.mal.entries = ListConnection.SIGNED_OUT, None, ()
    panel: StateController = _build(monkeypatch, owner, opened)
    _press(panel, "down")

    assert _header(_frame(panel)).split() == ["Start", "Tytuł", "Studio", "Typ"]
    assert "N na listę" not in _frame(panel)
    panel.close()


def _headers(controller: StateController, columns: int) -> list[str]:
    return _header(_frame(controller, columns, 24)).split()


def test_columns_leave_in_order_and_their_values_stand_in_the_description(
    panel: StateController, owner: _Owner
) -> None:
    owner.seasons[_FALL] = tuple(replace(title, candidate=replace(title.candidate, mal_id=11)) for title in _many(40))
    _press(panel, "down")
    seen: list[list[str]] = []
    for columns in range(130, 49, -1):
        shown: list[str] = _headers(panel, columns)
        if not seen or seen[-1] != shown:
            seen.append(shown)

    assert seen == [
        ["Start", "Tytuł", "Ocena", "Odcinki", "Studio", "Typ"],
        ["Start", "Tytuł", "Ocena", "Odcinki", "Typ"],
        ["Start", "Tytuł", "Ocena", "Typ"],
        ["Start", "Tytuł", "Typ"],
        ["Start", "Tytuł"],
    ]
    assert "ocena – · odcinki 0/4 · studio " in " ".join(_under(panel, 50, 24))


def test_every_format_keeps_the_columns_of_the_whole_season(panel: StateController, owner: _Owner) -> None:
    owner.seasons[_FALL] = _many(120)
    _press(panel, "down")
    places: set[str] = set()
    for keys in (("down",), ("end",), ("text:f",), ("pagedown",), ("text:f",), ("text:g", "down", "enter")):
        _press(panel, *keys)
        places.add(_header(_frame(panel)))

    assert len(places) == 1


def test_the_description_gives_the_other_name_the_next_episode_and_the_genres(panel: StateController) -> None:
    _press(panel, "down")
    local: str = datetime(2026, 10, 18, 15, 30, tzinfo=UTC).astimezone().strftime("%d.%m %H:%M")

    assert _under(panel) == ["", f"Aoi Umi · następny odcinek E3 {local} · 💢 Drama · ⏳ Thriller", "", ""]
    _press(panel, "down")
    assert _under(panel) == ["", "⚔️ Action", "", ""]


def test_a_subscribed_title_says_so(panel: StateController) -> None:
    _anime(panel).refresh_subscriptions([{"anilist_id": 7, "subscription_id": "a"}], paused=False)
    _press(panel, "down", "down")

    assert _under(panel)[1] == "subskrybujesz · ⚔️ Action"
    _press(panel, "up")
    assert "subskrybujesz" not in _frame(panel)


def test_t_opens_the_trailer_address_once_for_a_held_key(
    panel: StateController, opened: list[str], moments: list[float]
) -> None:
    _press(panel, "down")
    assert opened == []
    for _ in range(20):
        _press(panel, "text:t")
        moments[0] += 0.03
    assert opened == ["https://www.youtube.com/watch?v=dQw4w9WgXcQ"]
    assert "Otwieram zwiastun w przeglądarce…" in _frame(panel)
    moments[0] += 1
    assert _click(panel, "T zwiastun").key == "text:t"
    assert len(opened) == 2


def test_t_without_a_trailer_says_so(panel: StateController, opened: list[str]) -> None:
    _press(panel, "down", "down")
    assert "T zwiastun" not in _frame(panel)
    _press(panel, "text:t")

    assert _under(panel)[0] == "Brak zwiastuna"
    assert opened == []


@pytest.mark.parametrize("failure", [webbrowser.Error("none"), OSError("none"), None])
def test_a_browser_that_does_not_open_is_told(panel: StateController, failure: Exception | None) -> None:
    def refuse(_address: str) -> bool:
        if failure is not None:
            raise failure
        return False

    _anime(panel)._season._open_browser = refuse
    _press(panel, "down")
    _anime(panel)._season.watch_trailer()

    assert "Nie udało się otworzyć przeglądarki" in _frame(panel)


def test_s_opens_the_choice_of_episodes_and_changes_nothing_on_mal(panel: StateController, owner: _Owner) -> None:
    _press(panel, "down", "text:s")
    assert _anime(panel)._screen is _Screen.DRAFT
    _press(panel, "escape")
    assert (_anime(panel)._screen, _chosen(panel)) == (_Screen.SEASON, "Alpha")
    _press(panel, "down", "text:s", "enter")

    assert owner.sent("subscription_add") == [7]
    assert panel._tab == _Tab.SUBSCRIPTIONS
    assert owner.mal.sent() == []
    panel._switch_tab(_Tab.ANIME)
    assert _chosen(panel) == "Kuroi Tokei"


def test_n_adds_the_title_as_planned_and_comes_back_to_the_same_place(panel: StateController, owner: _Owner) -> None:
    _press(panel, "down", "down", "text:n")
    assert "Planowane" in _frame(panel)
    assert panel._mal.editing
    _press(panel, "enter")

    assert owner.mal.listed("Kuroi Tokei") == (MalStatus.PLANNED, 0, 0)
    assert "Dodano Kuroi Tokei · Planowane · Ctrl+Z cofnij" in _frame(panel)
    assert (_anime(panel)._screen, _chosen(panel)) == (_Screen.SEASON, "Kuroi Tokei")
    assert _line(panel, "02.10").split()[-5:] == ["–", "0/12", "Aoi", "Works", "TV"]
    _press(panel, "undo")
    assert "Cofnięto dodanie: Kuroi Tokei" in _frame(panel)


def test_n_on_a_listed_title_shows_the_saved_values_in_the_season(panel: StateController, owner: _Owner) -> None:
    _press(panel, "down", "text:n", "down", "text:9", "escape")

    assert _edits(owner.mal) == [{"score": 9}]
    assert _line(panel, " Alpha ").split()[-5:] == ["9", "0/4", "Aoi", "Works", "TV"]


def test_n_on_a_title_without_a_mal_number_says_so(panel: StateController) -> None:
    _press(panel, "down", "text:f", "down", "down", "down", "text:n")

    assert "Lost Umi · Ten tytuł nie ma wspólnego numeru w MyAnimeList i AniList" in _frame(panel)
    assert not panel._mal.editing


def test_enter_opens_the_episodes_and_esc_returns_to_the_same_title(panel: StateController, owner: _Owner) -> None:
    owner.extras = (replace(drafts._entry(50), relation="PREQUEL"),)
    _press(panel, "down", "text:f", "text:g", "up", "enter")
    _press(panel, "home")
    assert _chosen(panel) == "Alpha"
    _press(panel, "enter")
    assert _anime(panel)._screen is _Screen.EPISODES
    assert "Odcinek 1" in _frame(panel)
    _press(panel, "escape")
    assert (_anime(panel)._screen, _chosen(panel)) == (_Screen.SEASON, "Alpha")
    assert "Sortowanie: tytuł" in _frame(panel)


def test_enter_on_an_announced_title_names_the_subscription(panel: StateController) -> None:
    _press(panel, "down", "down", "enter")

    assert "Zapowiedź · odcinków jeszcze nie ma · S subskrybuj" in _frame(panel)
    assert "Enter odcinki" not in _frame(panel)


def test_episodes_that_cannot_be_read_lead_back_to_the_season(panel: StateController, owner: _Owner) -> None:
    owner.listings.clear()
    _press(panel, "down", "enter")
    assert _anime(panel)._screen is _Screen.PROBLEM
    _press(panel, "escape")

    assert (_anime(panel)._screen, _chosen(panel)) == (_Screen.SEASON, "Alpha")


def test_a_search_after_the_season_goes_back_to_its_own_results(panel: StateController) -> None:
    _press(panel, "down", "enter", "escape", "text:/", "text:slime", "enter")
    assert _anime(panel)._screen is _Screen.TITLES
    _press(panel, *["down"] * _names(panel).index("Slime 1"), "enter")
    assert _anime(panel)._screen is _Screen.EPISODES
    _press(panel, "escape")

    assert _anime(panel)._screen is _Screen.TITLES


def test_f_steps_through_tv_everything_and_films_with_their_counts(panel: StateController) -> None:
    _press(panel, "down")
    line: str = "TV i krótkie TV 3 · Wszystkie 5 · Filmy 1 · Sortowanie: popularność"
    assert line in _frame(panel)
    assert _names(panel) == ["Alpha", "Kuroi Tokei", "Bravo Shorts"]
    _press(panel, "text:F")
    assert _names(panel) == ["Alpha", "Kuroi Tokei", "Bravo Shorts", "Lost Umi", "Shiroi Film"]
    _press(panel, "text:f")
    assert _names(panel) == ["Shiroi Film"]
    _press(panel, "text:f")
    assert len(_names(panel)) == 3
    assert _click(panel, "Filmy 1").key == "season_format:films"
    assert _names(panel) == ["Shiroi Film"]


def test_a_season_without_films_says_so(panel: StateController) -> None:
    _press(panel, "down", "right", "text:f", "text:f")
    assert "Brak tytułów w tym formacie · F następny" in _frame(panel)


def test_g_and_a_click_open_every_order_of_the_season_and_the_cursor_keeps_its_title(panel: StateController) -> None:
    _press(panel, "down", "text:f", "down", "down")
    assert _click(panel, "Sortowanie: popularność").key == "text:g"
    window: str = _frame(panel)
    assert "Sezon \u203a Sortowanie" in window
    assert [line.strip() for line in window.splitlines() if "●" in line] == [f"{POINTER} ● popularność"]
    _press(panel, "down", "enter")
    assert "Sortowanie: data startu" in _frame(panel)
    assert _names(panel) == ["Kuroi Tokei", "Alpha", "Bravo Shorts", "Shiroi Film", "Lost Umi"]
    assert _chosen(panel) == "Bravo Shorts"
    _press(panel, "text:g", "down", "enter")
    assert _names(panel) == ["Alpha", "Bravo Shorts", "Kuroi Tokei", "Lost Umi", "Shiroi Film"]


def test_leaving_the_orders_of_the_season_changes_nothing(panel: StateController) -> None:
    _press(panel, "down")
    before: list[str] = _names(panel)
    _press(panel, "text:g", "down", "escape")

    assert "Sortowanie: popularność" in _frame(panel)
    assert _names(panel) == before
    assert _anime(panel)._screen is _Screen.SEASON


def test_the_second_click_on_an_order_of_the_season_changes_nothing_under_it(
    monkeypatch: pytest.MonkeyPatch, panel: StateController
) -> None:
    clock: list[float] = [100.0]
    monkeypatch.setattr("anishift.cli.interactive.state.time.monotonic", lambda: clock[0])
    _press(panel, "down", "text:g", "order:2")
    clock[0] += 0.2
    panel.handle_key("season_format:films")
    assert not panel.select(1)
    assert "Sortowanie: tytuł" in _frame(panel)
    assert len(_names(panel)) == 3
    clock[0] += 0.5
    panel.handle_key("season_format:films")
    assert _names(panel) == ["Shiroi Film"]


def test_an_anilist_outage_is_told_and_r_reads_again(panel: StateController, owner: _Owner) -> None:
    owner.failure = _down()
    _press(panel, "down")
    assert _DOWN in _frame(panel)
    assert "R odśwież" in _frame(panel)
    _press(panel, "right", "left")
    assert owner.asked == [(_FALL, False), (_WINTER, False)]
    owner.failure = None
    _press(panel, "text:r")

    assert _names(panel)[0] == "Alpha"
    assert owner.asked[-1] == (_FALL, True)


def test_a_failed_refresh_keeps_the_titles_and_the_cursor(panel: StateController, owner: _Owner) -> None:
    _press(panel, "down", "down")
    owner.failure = _down()
    _press(panel, "text:r")
    assert _under(panel)[0] == _DOWN
    assert _chosen(panel) == "Kuroi Tokei"
    owner.failure = None
    owner.seasons[_FALL] = tuple(reversed(_SHOWN))
    _press(panel, "text:r")

    assert _chosen(panel) == "Kuroi Tokei"
    assert _under(panel)[0] == ""


def test_an_unexpected_failure_is_told_instead_of_loading_for_ever(panel: StateController, owner: _Owner) -> None:
    owner.failure = TypeError("broken")
    _press(panel, "down")

    assert "AniShift w tle nie wykonał polecenia" in _frame(panel)


def test_the_season_changes_while_another_is_read_and_a_late_answer_stays_out(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, opened: list[str]
) -> None:
    jobs: _Jobs = _Jobs()
    panel: StateController = _build(monkeypatch, owner, opened, jobs)
    _press(panel, "down")
    assert "Wczytuję sezon…" in _frame(panel)
    _press(panel, "right")
    assert "Jesień 2026 · Zima 2027 · Wiosna 2027" in _frame(panel)
    fall, winter = jobs.waiting
    jobs.waiting.clear()
    fall()
    assert "Alpha" not in _frame(panel)
    assert "Wczytuję sezon…" in _frame(panel)
    winter()
    assert _names(panel) == ["Haru no Kage"]
    _press(panel, "left")
    assert jobs.waiting == []
    assert _names(panel)[0] == "Alpha"
    panel.close()


@pytest.mark.parametrize("state", ["loading", "nothing", "outage", "format"])
def test_the_search_and_help_keys_work_in_a_season_without_a_title(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, opened: list[str], state: str
) -> None:
    owner.seasons[_FALL] = () if state == "nothing" else _SHOWN[:1]
    owner.failure = _down() if state == "outage" else None
    jobs: _Jobs = _Jobs()
    panel: StateController = _build(monkeypatch, owner, opened, jobs)
    _press(panel, "down")
    if state != "loading":
        jobs.finish()
    if state == "format":
        _press(panel, "text:f", "text:f")
    _frame(panel)
    assert not any(item.navigable for item in _anime(panel)._view.items)

    _press(panel, "text:?")
    assert "Ten ekran" in _frame(panel)
    _press(panel, "escape", "text:/")
    assert _anime(panel).input_focused
    panel.close()


def test_a_right_press_does_not_keep_the_sentence_of_a_finished_reading(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, opened: list[str]
) -> None:
    jobs: _Jobs = _Jobs()
    panel: StateController = _build(monkeypatch, owner, opened, jobs)
    _press(panel, "down")
    jobs.finish()
    _press(panel, "text:r")
    assert "Wczytuję sezon…" in _frame(panel)
    panel.mouse(MouseEvent(Point(40, 12), MouseEventType.MOUSE_DOWN, MouseButton.RIGHT, frozenset()))
    jobs.finish()

    assert "Wczytuję sezon…" not in _frame(panel)
    panel.close()


def test_a_held_arrow_stops_a_year_ahead_until_the_season_is_read(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, opened: list[str]
) -> None:
    jobs: _Jobs = _Jobs()
    panel: StateController = _build(monkeypatch, owner, opened, jobs)
    _press(panel, "down", *["right"] * 40)
    assert _anime(panel)._season.season == BroadcastSeason(2027, SeasonName.FALL)
    owner.seasons[BroadcastSeason(2027, SeasonName.FALL)] = _SHOWN[:1]
    jobs.finish()
    _press(panel, "right")
    assert _anime(panel)._season.season == BroadcastSeason(2028, SeasonName.WINTER)
    panel.close()


def test_r_does_not_ask_twice_while_the_season_is_read(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, opened: list[str]
) -> None:
    jobs: _Jobs = _Jobs()
    panel: StateController = _build(monkeypatch, owner, opened, jobs)
    _press(panel, "down", "text:r", "text:r")
    jobs.finish()

    assert owner.asked == [(_FALL, False)]
    panel.close()


def test_a_season_passed_by_is_not_asked_for(monkeypatch: pytest.MonkeyPatch, owner: _Owner, opened: list[str]) -> None:
    jobs: _Jobs = _Jobs()
    panel: StateController = _build(monkeypatch, owner, opened, jobs)
    monkeypatch.setattr(module, "_SETTLE_S", 0.2)
    monkeypatch.setattr("anishift.cli.interactive.anime_season.time.sleep", lambda _: None)
    _press(panel, "down")
    jobs.finish()
    _press(panel, *["left"] * 10, *["right"] * 9)
    jobs.finish()

    assert owner.asked == [(_FALL, False), (_SUMMER, False)]
    _press(panel, "left")
    jobs.finish()
    assert owner.asked[-1] == (_SUMMER.previous(), False)
    panel.close()


def test_a_season_is_asked_for_once_an_hour_unless_r_is_pressed(panel: StateController, owner: _Owner) -> None:
    anime: AnimeController = _anime(panel)
    moment: list[float] = [drafts._NOW.timestamp()]
    anime._clock = lambda: moment[0]
    _press(panel, "down", "right", "left", "escape", "down")
    assert owner.asked == [(_FALL, False), (_WINTER, False)]
    _press(panel, "text:r")
    assert owner.asked[-1] == (_FALL, True)
    moment[0] += 3599
    _press(panel, "escape", "down")
    assert len(owner.asked) == 3
    moment[0] += 1
    _press(panel, "escape", "down")
    assert owner.asked[-1] == (_FALL, False)
    assert len(owner.asked) == 4


@pytest.mark.parametrize(("columns", "rows"), _SIZES)
def test_the_cursor_its_title_and_the_footer_stay_in_every_window(
    panel: StateController, owner: _Owner, columns: int, rows: int
) -> None:
    owner.seasons[_FALL] = _many(130)
    _press(panel, "down")
    for key in ["down"] * 25 + ["pagedown", "end", "home", "up", "text:t", "text:f"]:
        _press(panel, key)
        frame: str = _frame(panel, columns, rows)
        lines: list[str] = frame.splitlines()
        title: str = _anime(panel)._view.items[_anime(panel)._view.cursor].title
        assert len(lines) <= rows
        assert all(Text(line).cell_len <= columns for line in lines)
        assert any(POINTER in line and title[:20] in line for line in lines), (key, frame)
        assert "Esc wróć" in frame
        assert "? klawisze" in frame


@pytest.mark.parametrize(("columns", "rows"), _SIZES)
def test_an_empty_or_failed_season_says_why_in_every_window(
    panel: StateController, owner: _Owner, columns: int, rows: int
) -> None:
    owner.failure = _down()
    _press(panel, "down")

    assert _DOWN in _frame(panel, columns, rows)
    assert "Esc wróć" in _frame(panel, columns, rows)


def test_the_seasons_stay_in_their_line_while_one_is_read(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, opened: list[str]
) -> None:
    jobs: _Jobs = _Jobs()
    owner.seasons = {_FALL: _many(60), _WINTER: _many(60)}
    panel: StateController = _build(monkeypatch, owner, opened, jobs)
    rows: set[int] = set()
    _press(panel, "down")
    for _ in range(2):
        rows.add(next(index for index, line in enumerate(_frame(panel).splitlines()) if "Zima 2027" in line))
        jobs.finish()
        rows.add(next(index for index, line in enumerate(_frame(panel).splitlines()) if "Zima 2027" in line))
        _press(panel, "right")

    assert len(rows) == 1
    panel.close()


def test_a_click_points_at_a_title_and_the_wheel_leaves_the_cursor(panel: StateController, owner: _Owner) -> None:
    owner.seasons[_FALL] = _many(130)
    _press(panel, "down")
    before: list[str] = [name[:29] for name in _names(panel)]
    panel.scroll(1)
    assert before[0] not in _frame(panel)
    assert before[4] in _frame(panel)
    assert _click(panel, before[6]).kind is ClickKind.ROW
    assert _anime(panel)._view.cursor == 6
    assert panel.select(6)
    _press(panel, "enter", "escape")
    assert before[6] in _chosen(panel)


def test_c_copies_the_row_and_the_help_lists_every_key(panel: StateController) -> None:
    copied: list[str] = []

    def copy(text: str) -> bool:
        copied.append(text)
        return True

    _anime(panel)._panel._clipboard = copy
    _press(panel, "down", "text:c")
    assert copied == ["Alpha · 04.10 · Aoi Works · TV · 0/4"]
    _press(panel, "text:?")
    help_text: str = " ".join(line.strip() for size in (60,) for line in _frame(panel, 120, size).splitlines())
    for hint in (
        "T zwiastun Otwiera zwiastun z YouTube",
        "←→ sezon Pokazuje poprzedni albo następny sezon",
        "F formaty",
        "G sortowanie",
        "R odśwież Pyta AniList",
        "Tab zakładki",
    ):
        assert hint in " ".join(help_text.split())
    assert "←→ Tab" not in help_text
    assert "Jesień 2026" not in help_text
    _press(panel, "right")
    assert _anime(panel)._season.season == _FALL
    _press(panel, "escape")
    assert _chosen(panel) == "Alpha"


def test_the_window_closes_when_the_resident_ends_and_nothing_starts_it_again(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, opened: list[str]
) -> None:
    jobs: _Jobs = _Jobs()
    panel: StateController = _build(monkeypatch, owner, opened, jobs)
    _press(panel, "down")
    _end_resident(panel)
    jobs.finish()

    assert panel.finished()
    assert owner.asked == []
    panel.close()


def test_the_end_of_the_resident_keeps_an_unsaved_form_over_the_season(panel: StateController, owner: _Owner) -> None:
    _press(panel, "down", "text:n", "down", "text:9")
    _end_resident(panel)
    assert not panel.finished()
    _press(panel, "enter")

    assert panel.finished()
    assert owner.mal.listed("Alpha")[1] == 9


def test_leaving_the_panel_from_the_field_after_the_season_works_as_before(panel: StateController) -> None:
    _press(panel, "down", "escape")
    assert panel.handle_key("escape") is StateResult.HOME
    panel.handle_key(tab_key(_Tab.LIST))
    assert panel._tab == _Tab.LIST


def _picture() -> bytes:
    output: BytesIO = BytesIO()
    Image.new("RGB", (100, 140), (20, 40, 60)).save(output, "PNG")
    return output.getvalue()


def _with_covers(
    controller: StateController,
    directory: Path,
    fetched: list[int],
    run: Callable[[Callable[[], None]], None] = _now,
) -> _Covers:
    images: _Covers = _Covers()

    def download(address: str) -> bytes | None:
        fetched.append(int(address.rpartition("/")[2].removesuffix(".jpg")))
        return _picture()

    _anime(controller)._season.covers = SeasonCovers(
        CoverStore(cast("CoverImages", images), lambda: directory), lambda: None, download=download, run=run
    )
    return images


def test_covers_are_fetched_from_the_cursor_outwards_then_for_the_whole_season(
    panel: StateController, owner: _Owner, tmp_path: Path
) -> None:
    owner.seasons[_FALL] = _many(60)
    fetched: list[int] = []
    _with_covers(panel, tmp_path, fetched)
    _press(panel, "down")
    assert fetched == []
    _frame(panel)
    shown: list[int] = [int(item.key) for item in _anime(panel)._view.items]
    visible: int = _anime(panel)._visible_count

    assert fetched[:visible] == shown[:visible]
    assert fetched[: len(shown)] == shown
    assert sorted(fetched) == list(range(1, 61))
    _press(panel, "down")
    _frame(panel)
    assert len(fetched) == 60


@pytest.mark.parametrize(
    ("columns", "rows", "placed"), [(120, 32, True), (200, 40, True), (80, 24, True), (60, 16, False), (80, 8, False)]
)
def test_the_cover_stands_beside_the_table_where_the_lista_tab_has_it(  # noqa: PLR0913, PLR0917
    panel: StateController, owner: _Owner, tmp_path: Path, columns: int, rows: int, placed: bool
) -> None:
    owner.seasons[_FALL] = _many(60)
    images: _Covers = _with_covers(panel, tmp_path, [])
    _press(panel, "down")
    _frame(panel, columns, rows)
    frame: str = _frame(panel, columns, rows)

    assert (NATIVE_IMAGE_ANCHOR in frame) is placed
    if placed:
        assert panel._cover_id == int(_anime(panel)._view.items[0].key)
        assert panel._cover_images is cast("CoverImages", images)


@pytest.mark.parametrize("columns", [70, 80, 110, 120, 143])
def test_the_cursor_never_changes_the_size_or_the_place_of_the_cover(
    panel: StateController, owner: _Owner, tmp_path: Path, columns: int
) -> None:
    owner.seasons[_FALL] = _many(60)
    images: _Covers = _with_covers(panel, tmp_path, [])
    _press(panel, "down")
    sizes: set[int | None] = set()
    for rows in range(20, 32):
        seen: set[tuple[int | None, int, int]] = set()
        for _ in range(8):
            images.rows = None
            lines: list[str] = _frame(panel, columns, rows).splitlines()
            left: int = next((line.index(NATIVE_IMAGE_ANCHOR) for line in lines if NATIVE_IMAGE_ANCHOR in line), -1)
            seen.add((images.rows, left, next(index for index, line in enumerate(lines) if "Tytuł" in line)))
            _press(panel, "down")
        assert len(seen) == 1, (rows, seen)
        sizes |= {size for size, _left, _top in seen}
    assert sizes >= {13, 11, 9}


def test_a_cover_that_failed_is_asked_for_again_after_r_and_on_the_next_visit(
    panel: StateController, owner: _Owner, tmp_path: Path
) -> None:
    owner.seasons[_FALL] = _SHOWN[:1]
    asked: list[str] = []

    def refuse(address: str) -> bytes | None:
        asked.append(address)
        return None

    _anime(panel)._season.covers = SeasonCovers(
        CoverStore(cast("CoverImages", _Covers()), lambda: tmp_path), lambda: None, download=refuse, run=_now
    )
    _press(panel, "down")
    _frame(panel)
    _frame(panel)
    assert len(asked) == 1
    _press(panel, "text:r")
    _frame(panel)
    assert len(asked) == 2
    _press(panel, "escape", "down")
    _frame(panel)
    assert len(asked) == 3


def test_a_missing_cover_keeps_the_table_in_place(panel: StateController, owner: _Owner, tmp_path: Path) -> None:
    owner.seasons[_FALL] = (*_SHOWN[:3], _title(6, "Umi", cover=False))
    jobs: _Jobs = _Jobs()
    _with_covers(panel, tmp_path, [], jobs)
    _press(panel, "down")
    before: str = _header(_frame(panel))
    assert panel._cover_id is None
    jobs.finish()
    assert _header(_frame(panel)) == before
    assert panel._cover_id == 1
    _press(panel, "end")
    assert _header(_frame(panel)) == before
    assert panel._cover_id is None


def test_the_episodes_opened_from_the_season_keep_its_cover(panel: StateController, tmp_path: Path) -> None:
    _with_covers(panel, tmp_path, [])
    _press(panel, "down")
    _frame(panel)
    _press(panel, "enter")

    assert NATIVE_IMAGE_ANCHOR in _frame(panel)
    assert panel._cover_id == 1


@pytest.mark.parametrize("address", ["https://example.com/1.jpg", "http://s4.anilist.co/1.jpg"])
def test_a_cover_outside_the_anilist_host_is_never_asked_for(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    monkeypatch.setattr("anishift.cli.interactive.mal_list.httpx.Client", lambda: pytest.fail("asked"))

    assert module._download(address) is None


def test_covers_turned_off_are_not_fetched(
    monkeypatch: pytest.MonkeyPatch, panel: StateController, tmp_path: Path
) -> None:
    fetched: list[int] = []
    images: _Covers = _with_covers(panel, tmp_path, fetched)
    monkeypatch.setattr(images, "boxes", tuple)
    _press(panel, "down")

    assert NATIVE_IMAGE_ANCHOR not in _frame(panel)
    assert fetched == []


def test_reads_run_on_their_own_connection_outside_the_interface_thread(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner
) -> None:
    controller: StateController = _built(monkeypatch, owner)
    readers: list[threading.Thread] = []
    read: Callable[..., tuple[SeasonTitle, ...]] = owner.season_titles

    def season_titles(season: BroadcastSeason, *, refresh: bool = False) -> tuple[SeasonTitle, ...]:
        readers.append(threading.current_thread())
        return read(season, refresh=refresh)

    monkeypatch.setattr(owner, "season_titles", season_titles)
    controller._switch_tab(_Tab.ANIME)
    _press(controller, "down")

    assert readers
    assert threading.main_thread() not in readers
    assert _names(controller)[0] == "Alpha"
    controller.close()


def test_known_values_follow_the_list_while_the_season_is_open(panel: StateController, owner: _Owner) -> None:
    _press(panel, "down")
    owner.mal.phone("Alpha", score=6, progress=2)
    panel._mal.changed(owner.mal.revision)

    known: Mapping[int, ListRow] | None = panel._mal.known()
    assert known is not None
    assert _line(panel, " Alpha ").split()[-5:] == ["6", "2/4", "Aoi", "Works", "TV"]
