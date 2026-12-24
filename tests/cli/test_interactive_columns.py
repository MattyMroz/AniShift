from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Final, cast

import pytest
import test_interactive_anime_season as season
import test_interactive_mal_list_manga as manga
from rich.text import Text
from test_interactive_mal_list import _NOW, _Covers, _entry, _frame, _header, _names, _now, _png, _shows
from test_library_covers import _CellRenderer

from anishift.application import AppService, ListRow, MalKind, SeasonTitle
from anishift.cli.interactive import app as interactive_app
from anishift.cli.interactive.actions import footer_segments, pack_footer
from anishift.cli.interactive.anime_columns import (
    MAL_ANIME_CHOICE,
    MAL_MANGA_CHOICE,
    SEASON_CHOICE,
    ColumnChoice,
    table_of,
)
from anishift.cli.interactive.anime_season import SeasonCovers
from anishift.cli.interactive.anime_state import AnimeScreen
from anishift.cli.interactive.column_form import ChosenColumns, ColumnForm, render_columns
from anishift.cli.interactive.covers import CoverImages
from anishift.cli.interactive.mal_list import CoverStore, MalListTab
from anishift.cli.interactive.native_image import NATIVE_IMAGE_ANCHOR
from anishift.cli.interactive.pointer import POINTER, Click, ClickKind, TextPoint, click_at
from anishift.cli.interactive.state import StateController, StateResult, _Tab, tab_key
from anishift.cli.resident import ResidentSession
from anishift.config import user_settings
from anishift.config.field_catalog import SettingSpec, SettingValue, setting_catalog
from anishift.config.user_settings import UserSettings, load_user_settings, update_user_settings

pytestmark = pytest.mark.unit

_CHOICES: Final[tuple[ColumnChoice, ...]] = (MAL_ANIME_CHOICE, MAL_MANGA_CHOICE, SEASON_CHOICE)
_ALL: Final[tuple[str, ...]] = tuple(column.name for column in MAL_ANIME_CHOICE.columns)
_SIZES: Final[tuple[tuple[int, int], ...]] = ((143, 25), (120, 32), (80, 24), (60, 16))


class _Window:
    def __init__(self) -> None:
        self.settings: UserSettings = load_user_settings()
        self.saved: list[tuple[str, SettingValue]] = []
        self.broken: bool = False

    def settings_snapshot(self) -> UserSettings:
        return self.settings

    def reload_preferences(self) -> None:
        self.settings = load_user_settings(self.settings)

    def update_setting(self, setting_id: str, value: SettingValue) -> UserSettings:
        if self.broken:
            raise OSError
        spec: SettingSpec = next(item for item in setting_catalog() if item.setting_id == setting_id)
        spec.validate_value(value)
        self.saved.append((setting_id, value))
        self.settings = update_user_settings(self.settings, lambda stored: setattr(stored, setting_id, value))
        return self.settings


@pytest.fixture(autouse=True)
def config_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path: Path = tmp_path / "settings.json"
    monkeypatch.setattr(user_settings, "config_path", lambda: path)
    return path


@pytest.fixture
def window() -> _Window:
    return _Window()


@pytest.fixture
def owner() -> manga._Both:
    both: manga._Both = manga._Both()
    both.entries = tuple(
        replace(row, title=replace(row.title, studios=("Aoi Works", "Umi Pictures")[: row.title.mal_id % 3]))
        for row in _shows(60)
    )
    return both


def _open(monkeypatch: pytest.MonkeyPatch, owner: manga._Both, window: _Window, covers: Path) -> StateController:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    chosen: ChosenColumns = ChosenColumns(window)
    controller: StateController = StateController(
        cast("ResidentSession", owner), lambda: None, clock=lambda: _NOW, columns=chosen
    )
    controller._mal = MalListTab(
        cast("ResidentSession", owner),
        lambda: None,
        clock=lambda: _NOW,
        covers={kind: CoverStore(cast("CoverImages", _Covers()), lambda: covers) for kind in MalKind},
        download=lambda _: _png(),
        run=_now,
        columns=chosen,
    )
    controller._connected = True
    controller._snapshot = {"auto_enabled": True}
    controller.handle_key("left")
    _frame(controller)
    return controller


@pytest.fixture
def panel(
    monkeypatch: pytest.MonkeyPatch, owner: manga._Both, window: _Window, tmp_path: Path
) -> Iterator[StateController]:
    controller: StateController = _open(monkeypatch, owner, window, tmp_path)
    try:
        yield controller
    finally:
        controller.close()


@pytest.fixture
def seasons(monkeypatch: pytest.MonkeyPatch, window: _Window, tmp_path: Path) -> Iterator[StateController]:
    titles: season._Owner = season._Owner()
    titles.seasons[season._FALL] = season._many(60)
    controller: StateController = season._build(monkeypatch, titles, [])
    controller._columns = season._anime(controller)._columns_chosen = ChosenColumns(window)
    season._anime(controller)._season.covers = SeasonCovers(
        CoverStore(cast("CoverImages", _Covers()), lambda: tmp_path), lambda: None, download=lambda _: _png(), run=_now
    )
    season._press(controller, "down")
    try:
        yield controller
    finally:
        controller.close()


def _press(controller: StateController, *keys: str) -> None:
    for key in keys:
        controller._mal._pressed = controller._columns_closed = ("", 0.0)
        controller.handle_key(key)


def _headings(controller: StateController, columns: int = 200, rows: int = 32) -> list[str]:
    header: str = _header(_frame(controller, columns, rows)).replace(NATIVE_IMAGE_ANCHOR, "")
    return [part.strip() for part in header.split("  ") if part.strip()]


def _offered(controller: StateController) -> list[str]:
    lines: list[str] = _frame(controller).splitlines()
    return [line.strip(f" {POINTER}") for line in lines if "[x]" in line or "[ ]" in line]


def _choose(controller: StateController, choice: ColumnChoice, *names: str) -> None:
    controller._columns.keep(choice, names)


def _row_of(controller: StateController, label: str) -> int:
    return next(index for index, line in enumerate(_offered(controller)) if line.endswith(f"] {label}"))


def _to(controller: StateController, label: str) -> None:
    _press(controller, *["up"] * 12, *["down"] * _row_of(controller, label))


def _described(controller: StateController, columns: int, rows: int = 32) -> str:
    lines: list[str] = _frame(controller, columns, rows).splitlines()
    keys: int = next(index for index, line in enumerate(lines) if line.strip().startswith(("+ ", "Enter ")))
    return " ".join(line.strip() for line in lines[keys - 3 : keys])


def test_w_names_the_table_it_changes_and_the_search_in_mal_uses_the_choice_of_its_list(
    panel: StateController,
) -> None:
    _press(panel, "text:w")
    assert "Lista \u203a Kolumny" in _frame(panel)
    _press(panel, "escape", "text:G", "text:W")
    assert "Mangi \u203a Kolumny" in _frame(panel)
    _press(panel, "escape", "text:n", "text:Kuroi", "enter")
    assert "Wyniki: 1" in _frame(panel)
    _press(panel, "text:w")
    assert "Mangi \u203a Kolumny" in _frame(panel)


def test_w_opens_the_columns_of_the_season(seasons: StateController) -> None:
    _press(seasons, "text:w")

    assert "Sezon \u203a Kolumny" in _frame(seasons)
    assert _offered(seasons) == [
        "[x] Start",
        "[x] Ocena",
        "[x] Odcinki",
        "[x] Studio",
        "[x] Typ",
        "[ ] Gatunki",
    ]


def test_w_is_a_letter_in_a_field_and_does_nothing_in_the_form_the_help_and_other_tabs(
    panel: StateController,
) -> None:
    _press(panel, "text:/", "text:w")
    assert panel._mal.input is not None
    assert panel._mal.input.text == "w"
    _press(panel, "escape", "text:n", "text:w")
    assert panel._mal.input is not None
    assert panel._mal.input.text == "w"
    _press(panel, "escape", "enter", "text:w")
    assert panel._mal.editing
    _press(panel, "escape", "text:?", "text:w")
    assert panel._help
    _press(panel, "text:?", "tab", "text:w")

    assert panel._columns_form is None


def test_w_types_into_the_search_of_the_anime_tab(seasons: StateController) -> None:
    _press(seasons, "text:/", "text:w")

    assert seasons._columns_form is None
    assert season._anime(seasons)._query == "w"


def test_k_still_flips_the_covers_on_a_table_with_columns(panel: StateController) -> None:
    assert panel.handle_key("text:k") is StateResult.COVERS


def test_the_help_names_the_columns_key(panel: StateController, seasons: StateController) -> None:
    for controller in (panel, seasons):
        _press(controller, "text:?")
        assert "W kolumny Wybiera kolumny tabeli" in " ".join(_frame(controller, 160, 60).split()).replace("  ", " ")


@pytest.mark.parametrize("width", range(50, 180, 3))
def test_the_footer_names_the_columns_only_when_no_hint_and_no_line_pays_for_it(
    panel: StateController, width: int
) -> None:
    segments: tuple[str, ...] = footer_segments(panel._mal.actions())
    others: tuple[str, ...] = tuple(segment for segment in segments if segment != "W kolumny")
    without: tuple[str, ...] = pack_footer(others, width)
    lines: tuple[str, ...] = pack_footer(segments, width)

    assert len(lines) == len(without)
    kept: list[str] = [hint for line in lines for hint in line.split(" · ") if hint != "W kolumny"]
    assert kept == [hint for line in without for hint in line.split(" · ")]


def test_the_wide_footer_names_the_columns(panel: StateController) -> None:
    assert "W kolumny" in _frame(panel, 120, 32)


def test_a_window_whose_only_line_of_keys_is_full_keeps_the_row_for_the_table(panel: StateController) -> None:
    hints: list[str] = [hint for hint in footer_segments(panel._mal.actions()) if hint != "W kolumny"]
    full: int = len(" · ".join(hints)) + 4

    assert "W kolumny" not in _frame(panel, full, 25)
    assert "W kolumny" in _frame(panel, full + len(" · W kolumny"), 25)


@pytest.mark.parametrize(
    ("choice", "labels"),
    [
        (
            MAL_ANIME_CHOICE,
            ["MAL", "Ocena", "Odcinki", "Sezon", "Typ", "Studio", "Gatunki", "Emisja", "Zmieniono"],
        ),
        (
            MAL_MANGA_CHOICE,
            ["MAL", "Ocena", "Rozdziały", "Tomy", "Start", "Typ", "Gatunki", "Emisja", "Zmieniono"],
        ),
        (SEASON_CHOICE, ["Start", "Ocena", "Odcinki", "Studio", "Typ", "Gatunki"]),
    ],
)
def test_every_table_offers_its_columns_without_the_title(choice: ColumnChoice, labels: list[str]) -> None:
    form: ColumnForm = ColumnForm(choice, choice.initial)

    assert [label for label, _shown in form.lines()] == labels
    assert [label for label, shown in form.lines() if shown] == labels[: len(choice.initial)]


def test_space_shows_and_hides_and_the_arrows_order_the_columns_of_the_table(
    panel: StateController, window: _Window
) -> None:
    assert _headings(panel) == ["Tytuł", "MAL", "Ocena", "Odcinki", "Sezon", "Typ"]
    _press(panel, "text:w")
    _to(panel, "Studio")
    _press(panel, "space", *["left"] * 5)
    _to(panel, "Sezon")
    _press(panel, "space")
    _to(panel, "MAL")
    _press(panel, "right")
    assert window.saved == []
    _press(panel, "escape")

    assert window.saved == [("mal_anime_columns", ("studio", "score", "mean", "progress", "type"))]
    assert _headings(panel) == ["Tytuł", "Studio", "Ocena", "MAL", "Odcinki", "Typ"]
    _press(panel, "text:w")
    assert _offered(panel)[:5] == ["[x] Studio", "[x] Ocena", "[x] MAL", "[x] Odcinki", "[x] Typ"]


def test_the_arrows_stop_at_the_ends_of_the_window() -> None:
    form: ColumnForm = ColumnForm(SEASON_CHOICE, SEASON_CHOICE.initial)
    for key in ("up", "left"):
        form.handle(key)
    assert (form.row, form.changed) == (0, False)
    for _ in range(9):
        form.handle("right")
    assert form.row == len(SEASON_CHOICE.columns) - 1
    form.handle("down")

    assert form.names == (*SEASON_CHOICE.initial[1:], "start")


@pytest.mark.parametrize("key", ["enter", "escape", "interrupt"])
def test_leaving_saves_and_returns_to_the_same_title(panel: StateController, window: _Window, key: str) -> None:
    _press(panel, *["down"] * 7)
    before: tuple[int, int] = panel._mal._view.cursor, panel._mal._view.offset
    _press(panel, "text:w", "space", key)

    assert len(window.saved) == 1
    assert panel._tab == _Tab.LIST
    assert (panel._mal._view.cursor, panel._mal._view.offset) == before
    assert not panel._mal.editing


def test_leaving_returns_to_the_same_title_of_the_season(seasons: StateController) -> None:
    _press(seasons, *["down"] * 5)
    chosen: SeasonTitle | None = season._anime(seasons)._season.chosen()
    _press(seasons, "text:w", "space", "enter")

    assert chosen is not None
    assert season._anime(seasons)._season.chosen() is chosen
    assert "Start" not in _headings(seasons)


@pytest.mark.parametrize("key", ["enter", "escape"])
def test_a_held_key_that_closes_the_window_does_not_reach_the_table(
    panel: StateController, seasons: StateController, key: str
) -> None:
    for controller, tab in ((panel, _Tab.LIST), (seasons, _Tab.ANIME)):
        _press(controller, "text:w")
        results: list[StateResult] = [controller.handle_key(key) for _ in range(4)]

        assert results == [StateResult.CONTINUE] * 4
        assert controller._tab == tab
        assert not controller._mal.editing
        assert controller._columns_form is None
    assert season._anime(seasons)._screen == "season"


def test_a_click_shows_and_hides_a_column(panel: StateController) -> None:
    _press(panel, "text:w")
    frame: Text = panel.render(120, 32)
    lines: list[str] = frame.plain.splitlines()
    row: int = next(index for index, line in enumerate(lines) if "[ ] Studio" in line)
    click: Click = click_at(frame, TextPoint(row, lines[row].index("Studio")))
    assert click.kind is ClickKind.KEY
    _press(panel, click.key)

    assert "[x] Studio" in _offered(panel)
    assert _row_of(panel, "Studio") == panel._columns_form.row  # type: ignore[union-attr]
    _press(panel, click.key)
    assert "[ ] Studio" in _offered(panel)


def test_a_clicked_tab_saves_and_every_other_panel_key_waits(panel: StateController, window: _Window) -> None:
    _press(panel, "text:w", "space")
    for key in ("tab", "text:o", "text:k", "text:l", "text:m", "text:u", "text:?", "text:w", "delete"):
        assert panel.handle_key(key) is StateResult.CONTINUE
        assert panel._columns_form is not None
    _press(panel, tab_key(_Tab.SUBSCRIPTIONS))

    assert panel._tab == _Tab.SUBSCRIPTIONS
    assert panel._columns_form is None
    assert len(window.saved) == 1


@pytest.mark.parametrize("leave", [StateController.close, StateController.suspend])
def test_closing_and_hiding_the_panel_save_the_open_window(
    panel: StateController, window: _Window, leave: Callable[[StateController], object]
) -> None:
    _press(panel, "text:w", "space")
    leave(panel)

    assert window.saved == [("mal_anime_columns", MAL_ANIME_CHOICE.initial[1:])]


def test_r_brings_the_initial_columns_and_their_order_of_leaving_back(panel: StateController, window: _Window) -> None:
    before: dict[tuple[int, int], str] = {size: _frame(panel, *size) for size in _SIZES}
    _choose(panel, MAL_ANIME_CHOICE, "type", "genres", "score")
    assert _frame(panel, 60, 16) != before[60, 16]
    _press(panel, "text:w", "text:R", "escape")

    assert window.saved[-1] == ("mal_anime_columns", MAL_ANIME_CHOICE.initial)
    assert {size: _frame(panel, *size) for size in _SIZES} == before


@pytest.mark.parametrize(
    ("choice", "screen", "leaving"),
    [
        (MAL_ANIME_CHOICE, AnimeScreen.LIST, ["type", "season", "mean", "score"]),
        (MAL_ANIME_CHOICE, AnimeScreen.FOUND, ["type", "season", "mean", "score"]),
        (MAL_MANGA_CHOICE, AnimeScreen.MANGA_LIST, ["type", "start", "mean", "volumes", "score"]),
        (MAL_MANGA_CHOICE, AnimeScreen.MANGA_FOUND, ["type", "start", "mean", "score"]),
        (SEASON_CHOICE, AnimeScreen.SEASON, ["studio", "progress", "score", "type"]),
    ],
)
def test_the_initial_columns_leave_in_their_own_order_also_after_r(
    choice: ColumnChoice, screen: AnimeScreen, leaving: list[str]
) -> None:
    form: ColumnForm = ColumnForm(choice, ("genres", "score"))
    form.handle("text:r")
    for names in (None, choice.initial, form.names):
        table = table_of(screen, names)
        assert [table.columns[position].name for position in table.leaving] == leaving


@pytest.mark.parametrize(
    ("screen", "names", "leaving"),
    [
        (
            AnimeScreen.LIST,
            ("score", "studio", "progress", "genres", "mean"),
            ["mean", "genres", "studio", "score"],
        ),
        (AnimeScreen.MANGA_LIST, ("volumes", "progress", "score", "type"), ["type", "volumes", "score"]),
        (AnimeScreen.SEASON, ("type", "start", "progress", "score", "genres"), ["genres", "type", "score", "progress"]),
    ],
)
def test_chosen_columns_leave_from_the_end_with_the_score_and_the_episodes_last(
    screen: AnimeScreen, names: tuple[str, ...], leaving: list[str]
) -> None:
    table = table_of(screen, names)

    assert [table.columns[position].name for position in table.leaving] == leaving


@pytest.mark.parametrize("columns", [50, 60, 70, 80, 90, 100, 120, 160])
def test_a_narrow_window_takes_the_columns_from_the_end_and_never_the_episodes(
    panel: StateController, columns: int
) -> None:
    _choose(panel, MAL_ANIME_CHOICE, *_ALL)
    labels: list[str] = [column.label for column in MAL_ANIME_CHOICE.columns]
    shown: list[str] = _headings(panel, columns)
    others: list[str] = [label for label in labels if label not in {"Ocena", "Odcinki"}]
    left: list[str] = [label for label in shown if label in others]

    assert {"Tytuł", "Odcinki"} <= set(shown)
    assert left == others[: len(left)]
    assert "Ocena" in shown or not left


def test_values_without_room_stand_under_the_table_and_columns_turned_off_do_not(
    panel: StateController, owner: manga._Both
) -> None:
    owner.entries = (
        replace(
            _entry(1, "Kuroi Tokei no Monogatari", mean=8.45, genres=("Drama", "Mystery"), start_date="2025-10-04"),
            local=None,
        ),
    )
    owner.entries = tuple(
        replace(row, title=replace(row.title, studios=("Aoi Works", "Umi Pictures"))) for row in owner.entries
    )
    panel._mal.changed()
    _choose(panel, MAL_ANIME_CHOICE, "progress", "score", "mean", "studio", "type", "genres", "aired")
    described: str = _described(panel, 60)

    assert _headings(panel, 60) == ["Tytuł", "Odcinki"]
    hidden: str = "ocena – MAL 8.45 studio Aoi Works, Umi Pictures typ TV"
    assert described.replace(" · ", " ").startswith(hidden)
    assert described.count("Drama") == described.count("2025") == 1
    _choose(panel, MAL_ANIME_CHOICE, "progress")
    alone: str = _described(panel, 60)
    assert not any(word in alone for word in ("8.45", "Aoi", "typ", "ocena", "sezon"))
    assert "emisja od 04.10.2025" in alone
    assert "Drama" in alone


def test_the_title_stands_first_and_only_the_start_of_a_season_may_stand_before_it(
    panel: StateController, seasons: StateController
) -> None:
    _choose(panel, MAL_ANIME_CHOICE, "progress", "season")
    assert _headings(panel) == ["Tytuł", "Odcinki", "Sezon"]
    _choose(panel, MAL_ANIME_CHOICE)
    assert _headings(panel) == ["Tytuł"]

    assert _headings(seasons)[:2] == ["Start", "Tytuł"]
    _choose(seasons, SEASON_CHOICE, "studio", "start")
    assert _headings(seasons) == ["Tytuł", "Studio", "Start"]
    _choose(seasons, SEASON_CHOICE, "start")
    assert _headings(seasons) == ["Start", "Tytuł"]
    _choose(seasons, SEASON_CHOICE)
    assert _headings(seasons) == ["Tytuł"]


def test_opening_and_closing_without_a_change_shows_and_saves_what_was_there(
    panel: StateController, window: _Window, config_file: Path
) -> None:
    before: str = _frame(panel)
    _press(panel, "text:w", "down", "space", "space", "right", "left", "escape")

    assert _frame(panel) == before
    assert window.saved == []
    assert not config_file.exists()


def test_every_table_keeps_its_own_columns_for_the_next_start(
    monkeypatch: pytest.MonkeyPatch, owner: manga._Both, panel: StateController, tmp_path: Path
) -> None:
    _press(panel, "text:w", "space", "escape", "text:g", "text:w", "down", "space", "escape")
    assert _headings(panel) == ["Tytuł", "MAL", "Rozdziały", "Tomy", "Start", "Typ"]
    panel.close()
    again: StateController = _open(monkeypatch, owner, _Window(), tmp_path)

    assert _headings(again) == ["Tytuł", "Ocena", "Odcinki", "Sezon", "Typ"]
    _press(again, "text:g")
    assert _headings(again) == ["Tytuł", "MAL", "Rozdziały", "Tomy", "Start", "Typ"]
    again.close()
    assert load_user_settings().season_columns == SEASON_CHOICE.initial


def test_the_application_gives_the_lists_and_the_season_the_stored_columns(
    monkeypatch: pytest.MonkeyPatch, owner: manga._Both, config_file: Path
) -> None:
    config_file.write_text('{"mal_manga_columns": ["genres"], "season_columns": ["type"]}', encoding="utf-8")
    window: _Window = _Window()
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    monkeypatch.setattr(interactive_app, "TerminalRenderer", _CellRenderer)
    monkeypatch.setattr(owner, "interrupt_reads", lambda: None, raising=False)
    application: interactive_app._InteractiveApplication = interactive_app._InteractiveApplication(
        cast("AppService", window)
    )
    controller: StateController = application._new_state(cast("ResidentSession", owner))
    chosen: ChosenColumns = controller._columns

    assert controller._mal._columns is season._anime(controller)._columns_chosen is chosen
    assert [chosen.names(choice) for choice in _CHOICES] == [MAL_ANIME_CHOICE.initial, ("genres",), ("type",)]
    assert chosen.keep(SEASON_CHOICE, ("start",))
    assert load_user_settings().season_columns == ("start",)
    controller.close()


def test_a_second_window_starts_from_what_the_first_one_stored(panel: StateController, window: _Window) -> None:
    other: _Window = _Window()
    _frame(panel)
    other.update_setting("mal_anime_columns", ("progress", "studio"))
    window.settings.show_covers = False
    _press(panel, "text:w")
    assert _offered(panel)[:2] == ["[x] Odcinki", "[x] Studio"]
    _to(panel, "Gatunki")
    _press(panel, "space", "escape")

    assert load_user_settings().mal_anime_columns == ("progress", "studio", "genres")
    other.update_setting("show_covers", False)
    assert load_user_settings().mal_anime_columns == ("progress", "studio", "genres")


@pytest.mark.parametrize("season_shown", [False, True])
def test_columns_that_cannot_be_saved_stay_until_the_panel_closes_and_the_panel_says_so(
    panel: StateController, seasons: StateController, window: _Window, season_shown: bool
) -> None:
    controller: StateController = seasons if season_shown else panel
    window.broken = True
    _press(controller, "text:w")
    _to(controller, "Gatunki")
    _press(controller, "space", "escape")

    assert "Gatunki" in _headings(controller)
    assert "nie udało się ich zapisać" in _frame(controller)
    _press(controller, "text:w", "escape")
    assert "Gatunki" in _headings(controller)


def test_settings_changed_elsewhere_in_the_panel_show_at_once(panel: StateController, window: _Window) -> None:
    window.update_setting("mal_anime_columns", ("score", "genres"))

    assert _headings(panel) == ["Tytuł", "Ocena", "Gatunki"]


def test_unknown_stored_columns_are_left_out(
    monkeypatch: pytest.MonkeyPatch, owner: manga._Both, config_file: Path, tmp_path: Path
) -> None:
    config_file.write_text(
        '{"mal_anime_columns": ["studio", "votes", 7, "progress", "studio", "volumes"], "mal_manga_columns": "x"}',
        encoding="utf-8",
    )
    controller: StateController = _open(monkeypatch, owner, _Window(), tmp_path)

    assert _headings(controller) == ["Tytuł", "Studio", "Odcinki"]
    _press(controller, "text:g")
    assert _headings(controller) == ["Tytuł", "MAL", "Ocena", "Rozdziały", "Tomy", "Start", "Typ"]
    controller.close()


def test_the_studio_comes_from_mal_and_a_title_without_one_has_a_dash(
    panel: StateController, owner: manga._Both
) -> None:
    known: ListRow = _entry(1, "Alpha", updated=1)
    owner.entries = (
        replace(known, title=replace(known.title, studios=("Aoi Works",))),
        _entry(2, "Bravo", updated=2),
    )
    panel._mal.changed()
    _choose(panel, MAL_ANIME_CHOICE, "progress", "studio")
    rows: list[str] = [line for line in _frame(panel).splitlines() if "0/12" in line]

    assert rows[0].split()[-2:] == ["Aoi", "Works"]
    assert rows[1].split()[-1] == "–"


def test_long_studios_and_genres_are_cut_without_icons_and_the_day_of_the_change_is_whole(
    panel: StateController, owner: manga._Both
) -> None:
    known: ListRow = _entry(
        1, "Alpha", updated=1, genres=("Adventure", "Award Winning", "Drama", "Fantasy"), start_date="2025-10-04"
    )
    owner.entries = (replace(known, title=replace(known.title, studios=("Aoi Works", "Umi no Pictures"))),)
    panel._mal.changed()
    _choose(panel, MAL_ANIME_CHOICE, "progress", "studio", "genres", "aired", "updated")
    row: str = next(line for line in _frame(panel, 200).splitlines() if "0/12" in line)

    changed: str = f"{(_NOW - timedelta(days=1)).astimezone():%d.%m.%Y}"
    assert f"0/12     Aoi Works, Umi no…  Adventure, Award Winning, Dra…  od 04.10.2025  {changed}" in row


@pytest.mark.parametrize("names", [(), ("progress",), _ALL, ("genres", "score"), ("updated", "aired", "studio")])
@pytest.mark.parametrize(("columns", "rows"), [*_SIZES, (100, 28)])
def test_the_cursor_moves_neither_the_table_nor_the_cover_with_any_choice_of_columns(
    panel: StateController, seasons: StateController, names: tuple[str, ...], columns: int, rows: int
) -> None:
    shown: SeasonCovers | None = season._anime(seasons)._season.covers
    assert shown is not None
    for controller, choice, images in (
        (panel, MAL_ANIME_CHOICE, panel._mal._covers[MalKind.ANIME].images),
        (seasons, SEASON_CHOICE, shown.images),
    ):
        _choose(controller, choice, *choice.known(names))
        seen: set[tuple[str, int, int, int]] = set()
        for step in range(24):
            if step == 12:
                _press(controller, "end")
            lines: list[str] = _frame(controller, columns, rows).splitlines()
            header: str = next(line for line in lines if "Tytuł" in line and "·" not in line)
            slot: str = next((line for line in lines if NATIVE_IMAGE_ANCHOR in line), "")
            bare: str = header.replace(NATIVE_IMAGE_ANCHOR, " ")
            seen.add((bare, lines.index(header), slot.find(NATIVE_IMAGE_ANCHOR), cast("_Covers", images).rows or 0))
            _press(controller, "down")
        assert len(seen) == 1, seen


def test_a_low_window_shows_the_row_under_the_cursor() -> None:
    form: ColumnForm = ColumnForm(MAL_ANIME_CHOICE, MAL_ANIME_CHOICE.initial)
    for index, column in enumerate(MAL_ANIME_CHOICE.columns):
        frame: str = render_columns(form, 60, 8).plain
        assert len(frame.splitlines()) <= 8
        assert f"{POINTER} [{'x' if index < 5 else ' '}] {column.label}" in frame
        form.handle("down")


def test_the_marks_and_the_order_do_not_move_the_window() -> None:
    form: ColumnForm = ColumnForm(MAL_ANIME_CHOICE, MAL_ANIME_CHOICE.initial)
    places: set[tuple[int, int]] = set()
    for key in ("down", "space", "right", "right", "space", "text:r"):
        form.handle(key)
        lines: list[str] = render_columns(form, 120, 32).plain.splitlines()
        first: int = next(index for index, line in enumerate(lines) if "[" in line)
        places.add((first, lines[first].index("[")))

    assert len(places) == 1


def test_a_question_is_forgotten_when_the_window_opens(panel: StateController) -> None:
    _press(panel, "delete")
    assert "Usunąć" in _frame(panel)
    names: list[str] = _names(panel)
    _press(panel, "text:w", "escape", "delete")

    assert "Usunąć" in _frame(panel)
    assert _names(panel) == names


def test_the_columns_are_measured_once_for_every_choice(
    panel: StateController, monkeypatch: pytest.MonkeyPatch
) -> None:
    measured: list[int] = []

    def measure(entries: object, table: SimpleNamespace) -> tuple[int, ...]:
        del entries
        measured.append(len(table.columns))
        return (9,) * len(table.columns)

    monkeypatch.setattr("anishift.cli.interactive.mal_list_rows.column_widths", measure)
    _choose(panel, MAL_ANIME_CHOICE, "progress", "studio")
    for key in ("down", "down", "text:f", "text:t", "down", "enter", "text:f"):
        _press(panel, key)
        _frame(panel)

    assert measured == [3]
