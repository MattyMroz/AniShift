from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Final, cast

import httpx
import pytest
from conftest import HANG_GUARD_S
from PIL import Image
from rich.text import Text

from anishift.application import AppService, EntryGroup, FranchiseEntry, encode_view
from anishift.application.mal_list import ListCommands, MalList
from anishift.application.mal_list.types import (
    KindStatus,
    ListConnection,
    ListPage,
    ListRow,
    ListStatus,
    LocalFacts,
)
from anishift.cli.interactive import mal_list as module
from anishift.cli.interactive import state as state_module
from anishift.cli.interactive.anime_rows import entry_rows
from anishift.cli.interactive.anime_state import AnimeRow, AnimeScreen, AnimeSnapshot
from anishift.cli.interactive.anime_view import render_anime
from anishift.cli.interactive.covers import CoverImages, cover_box
from anishift.cli.interactive.mal_list import CoverStore, MalAccount, MalListTab, download_cover
from anishift.cli.interactive.mal_list_rows import KindView
from anishift.cli.interactive.mal_list_view import WORDS, ListFilter, ListModel, ListOrder, ListPainted, render_list
from anishift.cli.interactive.native_image import NATIVE_IMAGE_ANCHOR, NativeImage
from anishift.cli.interactive.pointer import POINTER, Click, ClickKind, TextPoint, click_at
from anishift.cli.interactive.settings import SettingsController
from anishift.cli.interactive.state import StateController, StateResult
from anishift.cli.resident import ResidentSession
from anishift.config.field_access import assign_setting_value
from anishift.config.field_catalog import SettingCatalogContext, SettingSpec, SettingValue, setting_catalog
from anishift.config.user_settings import UserSettings
from anishift.platform.local_control import ControlError, ControlErrorCode, ControlRequest, ControlResponse
from anishift.services.mal import MalKind, MalListed, MalSeason, MalStatus, MalTitle

pytestmark = pytest.mark.unit

_NOW: Final[datetime] = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
_COLUMNS: Final[tuple[str, ...]] = ("Tytuł", "MAL", "Ocena", "Odcinki", "Sezon", "Typ")
_FIRST_KEYS: Final[tuple[str, ...]] = ("+ ", "F filtr", "Enter ", "N szukaj")
_QUESTION: Final[str] = "Usunąć z listy MAL? Daty i notatki przepadną · Del jeszcze raz usuwa"


def _entry(  # noqa: PLR0913
    mal_id: int,
    name: str,
    *,
    status: MalStatus | None = MalStatus.CURRENT,
    score: int | None = None,
    progress: int = 0,
    parts: int | None = 12,
    season: MalSeason | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    airing: bool = False,
    mean: float | None = None,
    updated: int = 0,
    media_type: str | None = "tv",
    english: str | None = None,
    other_names: tuple[str, ...] = (),
    genres: tuple[str, ...] = (),
    picture_url: str | None = None,
    local: LocalFacts | None = None,
) -> ListRow:
    title: MalTitle = MalTitle(
        MalKind.ANIME,
        mal_id,
        name,
        other_names=(*((english,) if english else ()), *other_names),
        english=english,
        media_type=media_type,
        parts=parts,
        mean=mean,
        genres=genres,
        season=season,
        start_date=start_date,
        end_date=end_date,
        airing=airing,
        picture_url=picture_url,
    )
    listed: MalListed = MalListed(
        status, score, progress, updated_at=None if not updated else _NOW - timedelta(days=updated)
    )
    return ListRow(title, listed, local=local)


_ENTRIES: Final[tuple[ListRow, ...]] = (
    _entry(
        1,
        "Delta",
        score=7,
        progress=5,
        mean=6.54,
        updated=3,
        season=MalSeason(2025, "winter"),
        start_date="2025-01-10",
        genres=("Mystery", "Romance"),
        other_names=("青い海", "Blue Sea"),
    ),
    _entry(
        2,
        "Alpha",
        score=8,
        progress=2,
        parts=13,
        updated=1,
        season=MalSeason(2025, "summer"),
        start_date="2025-07-01",
    ),
    _entry(3, "Charlie", progress=1, parts=None, media_type=None, updated=2),
    _entry(4, "Bravo", status=MalStatus.COMPLETED, score=10, progress=12, updated=9),
    _entry(5, "Echo", status=MalStatus.ON_HOLD, updated=8),
    _entry(6, "Foxtrot", status=MalStatus.DROPPED, updated=7),
    _entry(7, "Golf", status=MalStatus.PLANNED, updated=6),
)


class _Owner:
    def __init__(self, entries: Sequence[ListRow] = _ENTRIES, *, read_at: datetime | None = _NOW) -> None:
        self.entries: tuple[ListRow, ...] = tuple(entries)
        self.read_at: datetime | None = read_at
        self.connection: ListConnection = ListConnection.READY
        self.paused_until: datetime | None = None
        self.waiting: int = 0
        self.reading: bool = False
        self.revision: int = 1
        self.account: int | None = None
        self.calls: list[tuple[str, Mapping[str, object] | None, float | None]] = []
        self.failures: dict[str, ControlError] = {}

    def new_session(self) -> _Owner:
        return self

    def close(self) -> None:
        pass

    def command(
        self, kind: str, payload: Mapping[str, object] | None = None, *, timeout_s: float | None = None
    ) -> Mapping[str, object]:
        self.calls.append((kind, payload, timeout_s))
        if kind in self.failures:
            raise self.failures[kind]
        if kind == "list_show":
            asked: MalKind = MalKind(str((payload or {})["kind"]))
            page: ListPage = ListPage(asked, self.revision, self.read_at, False, self.entries)
            return encode_view(page)
        if kind == "list_logout":
            self.connection, self.waiting = ListConnection.SIGNED_OUT, 0
        if kind == "list_login":
            self.connection = ListConnection.READY
        return encode_view(
            ListStatus(
                self.connection,
                self.paused_until,
                self.waiting,
                self.revision,
                self.reading,
                False,
                (KindStatus(MalKind.ANIME, self.read_at, False, len(self.entries)),),
                (),
                account=self.account,
            )
        )

    def kinds(self) -> list[str]:
        return [kind for kind, _payload, _timeout in self.calls]


def _now(job: Callable[[], None]) -> None:
    job()


def _tab(owner: _Owner, *, client_id: bool = True, clock: Callable[[], datetime] = lambda: _NOW) -> MalListTab:
    return MalListTab(
        cast("ResidentSession", owner),
        lambda: None,
        clock=clock,
        has_client_id=lambda: client_id,
        run=_now,
    )


@pytest.fixture
def owner() -> _Owner:
    return _Owner()


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch, owner: _Owner) -> Iterator[StateController]:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", owner), lambda: None, clock=lambda: _NOW)
    controller._mal = _tab(owner)
    controller._connected = True
    controller._snapshot = {"auto_enabled": True}
    controller.handle_key("left")
    try:
        yield controller
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def _frame(controller: StateController, columns: int = 120, rows: int = 32) -> str:
    return controller.render(columns, rows).plain


def _header(frame: str) -> str:
    return next(line for line in frame.splitlines() if "Tytuł" in line and "·" not in line)


def _title_cells(frame: str) -> int:
    header: str = _header(frame)
    after: str = "MAL" if "MAL" in header else "Ocena" if "Ocena" in header else "Odcinki"
    return Text(header[header.index("Tytuł") : header.index(after)]).cell_len - 2


def _under_the_table(frame: str) -> list[str]:
    lines: list[str] = frame.splitlines()
    keys: int = _first_keys(lines)
    return [line.strip() for line in lines[keys - 4 : keys]]


def _first_keys(lines: Sequence[str]) -> int:
    return next(index for index, line in enumerate(lines) if line.strip().startswith(_FIRST_KEYS))


def _with_covers(controller: StateController, owner: _Owner, directory: Path) -> None:
    controller._mal = MalListTab(
        cast("ResidentSession", owner),
        lambda: None,
        clock=lambda: _NOW,
        covers={MalKind.ANIME: CoverStore(cast("CoverImages", _Covers()), lambda: directory)},
        download=lambda address: None if address.endswith("missing.jpg") else _png(),
        run=_now,
    )


def _shows(count: int) -> tuple[ListRow, ...]:
    return tuple(
        _entry(
            number,
            f"Kuroi Tokei no Monogatari {number:03}" + " to Shiroi Kage" * (number % 4),
            english=None if number % 3 else f"The Black Clock {number:03}" + " and the White Shadow" * (number % 5),
            score=number % 11,
            progress=number % 13,
            parts=13,
            mean=6 + number % 3,
            season=MalSeason(2020 + number % 6, "fall"),
            start_date="2025-10-04",
            end_date="2025-12-20" if number % 2 else None,
            media_type="tv_special" if number % 5 == 0 else "tv",
            genres=("Adventure", "Award Winning", "Drama", "Fantasy")[: number % 5],
            updated=number,
            picture_url=f"https://cdn.myanimelist.net/{'missing' if number % 2 else number}.jpg",
            local=LocalFacts(downloaded=number % 13) if number % 7 == 0 else None,
        )
        for number in range(1, count + 1)
    )


def _names(controller: StateController) -> list[str]:
    return [row.title.name for row in controller._mal._view.shown]


def _keys(controller: StateController, *keys: str) -> None:
    for key in keys:
        controller._mal._pressed = ("", 0.0)
        controller.handle_key(key)


def _sort(controller: StateController, order: ListOrder) -> None:
    orders: list[ListOrder] = list(WORDS[controller._mal._view.kind].orders)
    _keys(controller, "text:t", f"order:{orders.index(order)}", "enter")


def test_the_tab_stands_between_anime_and_subscriptions_and_opens_on_watching(panel: StateController) -> None:
    frame: str = _frame(panel)

    assert "Anime · Lista · Subskrypcje · Przetwarzanie · Biblioteka" in frame
    assert "Wszystko 7 · Oglądam 3 · Obejrzane 1 · Odłożone 1 · Porzucone 1 · Planowane 1" in frame
    assert "Sortowanie: domyślne" in frame
    assert _names(panel) == ["Alpha", "Charlie", "Delta"]


@pytest.mark.parametrize(
    ("chosen", "names"),
    [
        (ListFilter.ALL, ["Alpha", "Charlie", "Delta", "Golf", "Foxtrot", "Echo", "Bravo"]),
        (ListFilter.CURRENT, ["Alpha", "Charlie", "Delta"]),
        (ListFilter.COMPLETED, ["Bravo"]),
        (ListFilter.ON_HOLD, ["Echo"]),
        (ListFilter.DROPPED, ["Foxtrot"]),
        (ListFilter.PLANNED, ["Golf"]),
    ],
)
def test_every_filter_shows_its_entries(panel: StateController, chosen: ListFilter, names: list[str]) -> None:
    panel.handle_key(f"mal_filter:{chosen}")

    assert _names(panel) == names


def test_f_steps_through_all_filters_and_returns(panel: StateController) -> None:
    seen: list[ListFilter] = []
    for _ in ListFilter:
        panel.handle_key("text:F")
        seen.append(panel._mal._view.filter)

    assert seen == [
        ListFilter.COMPLETED,
        ListFilter.ON_HOLD,
        ListFilter.DROPPED,
        ListFilter.PLANNED,
        ListFilter.ALL,
        ListFilter.CURRENT,
    ]


@pytest.mark.parametrize(
    ("order", "label", "names"),
    [
        (ListOrder.DEFAULT, "domyślne", ["Alpha", "Charlie", "Delta"]),
        (ListOrder.TITLE, "tytuł", ["Alpha", "Charlie", "Delta"]),
        (ListOrder.SCORE, "ocena", ["Alpha", "Delta", "Charlie"]),
        (ListOrder.MEAN, "średnia MAL", ["Delta", "Alpha", "Charlie"]),
        (ListOrder.AIRED, "data emisji", ["Alpha", "Delta", "Charlie"]),
        (ListOrder.SEASON, "sezon", ["Alpha", "Delta", "Charlie"]),
        (ListOrder.REMAINING, "ile odcinków zostało", ["Delta", "Alpha", "Charlie"]),
        (ListOrder.UPDATED, "ostatnio zmienione", ["Alpha", "Charlie", "Delta"]),
    ],
)
def test_the_chosen_order_sorts_the_entries_and_is_named_above_them(
    panel: StateController, order: ListOrder, label: str, names: list[str]
) -> None:
    _keys(panel, "text:t", *["down"] * list(ListOrder).index(order), "enter")

    assert _names(panel) == names
    assert f"Sortowanie: {label}" in _frame(panel)


def test_another_order_shows_its_top_and_the_same_one_keeps_the_place(panel: StateController) -> None:
    _keys(panel, "down", "down", "text:t", "enter")
    assert panel._mal._view.cursor == 2

    _sort(panel, ListOrder.SCORE)
    assert panel._mal._view.cursor == 0


def test_t_opens_every_order_with_the_current_one_marked_under_the_cursor(panel: StateController) -> None:
    _sort(panel, ListOrder.SCORE)
    _keys(panel, "text:t")
    frame: str = _frame(panel)

    assert "Lista \u203a Sortowanie" in frame
    assert [line.strip() for line in frame.splitlines() if "●" in line] == [f"{POINTER} ● Ocena"]
    assert frame.count("○") == len(ListOrder) - 1
    assert "[x]" not in frame
    assert panel.cover() is None


@pytest.mark.parametrize("key", ["escape", "backspace", "interrupt"])
def test_leaving_the_orders_changes_nothing_and_stays_on_the_list(panel: StateController, key: str) -> None:
    before: list[str] = _names(panel)
    _keys(panel, "text:t", "down", "down")

    assert panel.handle_key(key) is StateResult.CONTINUE
    assert _names(panel) == before
    assert panel._mal._view.order is ListOrder.DEFAULT


@pytest.mark.parametrize("key", ["enter", "escape"])
def test_a_key_held_past_the_orders_does_not_reach_the_list(panel: StateController, key: str) -> None:
    _keys(panel, "text:t")
    for _ in range(4):
        assert panel.handle_key(key) is StateResult.CONTINUE

    assert not panel._mal.editing
    assert "Sortowanie: domyślne" in _frame(panel)


def test_letters_and_clicked_rows_do_not_reach_the_list_under_the_orders(panel: StateController, owner: _Owner) -> None:
    _keys(panel, "text:t", "text:c", "text:9", "delete", "space")

    assert not {"list_change", "list_remove_many"} & set(owner.kinds())
    _keys(panel, "text:t")
    assert not panel.select(1)


def test_a_clicked_tab_closes_the_orders(panel: StateController) -> None:
    _keys(panel, "text:t")
    panel.handle_key(state_module.tab_key(state_module._Tab.FILES))

    assert panel._tab == state_module._Tab.FILES
    assert not panel._mal.choosing_order


def test_the_default_order_puts_unwatched_downloads_first_then_what_comes_out_then_the_last_changes(
    panel: StateController, owner: _Owner
) -> None:
    owner.entries = (
        _entry(1, "Changed today", updated=1),
        _entry(2, "Changed long ago", updated=90),
        _entry(3, "Never changed"),
        _entry(4, "Subscribed", updated=50, local=LocalFacts(subscribed=True)),
        _entry(5, "Airing", updated=40, airing=True),
        _entry(6, "Downloaded and watched", progress=4, updated=30, local=LocalFacts(downloaded=4)),
        _entry(7, "Two episodes behind", progress=2, updated=80, local=LocalFacts(downloaded=4)),
        _entry(8, "Never started", updated=70, local=LocalFacts(downloaded=1)),
    )
    panel._mal.changed()

    assert _names(panel) == [
        "Never started",
        "Two episodes behind",
        "Airing",
        "Subscribed",
        "Changed today",
        "Downloaded and watched",
        "Changed long ago",
        "Never changed",
    ]


def test_titles_are_named_and_ordered_in_english_and_ties_follow_that_name(
    panel: StateController, owner: _Owner
) -> None:
    owner.entries = (
        _entry(1, "Aoi Umi", english="The Blue Sea", score=8, updated=1),
        _entry(2, "Zenbu no Kage", english="All the Shadows", score=8, updated=2),
        _entry(3, "Kuroi Tokei", score=8, updated=3),
    )
    panel._mal.changed()

    for order in (ListOrder.TITLE, ListOrder.SCORE):
        _sort(panel, order)
        assert panel._mal._view.order is order
        assert _names(panel) == ["Zenbu no Kage", "Kuroi Tokei", "Aoi Umi"]
    frame: str = _frame(panel)
    assert [line.split("  ")[0].strip(f" {POINTER}") for line in _rows(frame)] == [
        "All the Shadows",
        "Kuroi Tokei",
        "The Blue Sea",
    ]


def _rows(frame: str) -> list[str]:
    lines: list[str] = frame.splitlines()
    first: int = lines.index(_header(frame)) + 1
    rows: list[str] = lines[first : next(index for index in range(first, len(lines)) if not lines[index].strip())]
    left: int = _header(frame).index("Tytuł")
    return [row[left:] for row in rows]


def test_missing_values_leave_a_dash_in_every_column_but_the_episodes(panel: StateController) -> None:
    row: str = next(row for row in _rows(_frame(panel)) if "Charlie" in row)

    assert row.split() == ["Charlie", "–", "–", "1/?", "–", "–"]


@pytest.mark.parametrize("screen", [AnimeScreen.LIST, AnimeScreen.FOUND])
@pytest.mark.parametrize(
    ("seasons", "cells"),
    [
        (
            ("Jesień 2026", "Lato 2026", "Zima 2027", "Wiosna 2026", "2025", "–"),
            ("Jesień 2026", "Lato   2026", "Zima   2027", "Wiosna 2026", "       2025", "–"),
        ),
        (("Lato 2026", "Zima 2027"), ("Lato 2026", "Zima 2027")),
    ],
)
def test_the_years_of_all_seasons_stand_in_one_column_no_wider_than_the_longest_season(
    screen: AnimeScreen, seasons: tuple[str, ...], cells: tuple[str, ...]
) -> None:
    items: tuple[AnimeRow, ...] = tuple(
        AnimeRow(str(number), f"Kuroi Tokei {number}", date=season, kind="Movie")
        for number, season in enumerate(seasons)
    )
    lines: list[str] = render_anime(AnimeSnapshot(screen, "", items), 120, 30, 0).text.plain.splitlines()
    header: str = next(line for line in lines if "Sezon" in line)
    start, end = header.index("Sezon"), header.index("Typ")

    assert end - start == max(map(len, seasons)) + 2
    assert [line[start:end].rstrip() for line in lines if "Kuroi" in line] == list(cells)


def test_every_value_stands_under_its_heading(panel: StateController, owner: _Owner) -> None:
    owner.entries = (
        _entry(
            1,
            "Kuroi Tokei",
            score=9,
            progress=2,
            parts=13,
            mean=8.4,
            season=MalSeason(2023, "summer"),
            media_type="movie",
            local=LocalFacts(downloaded=5),
            updated=1,
        ),
    )
    panel._mal.changed()
    frame: str = _frame(panel)
    header: str = _header(frame)
    row: str = next(line for line in frame.splitlines() if "Kuroi Tokei" in line)

    assert row.split() == [POINTER, "[", "]", "Kuroi", "Tokei", "8.40", "9", "2/13", "Lato", "2023", "Movie"]
    assert [row.index(value) for value in ("Kuroi", "2/13", "Lato", "Movie")] == [
        header.index(label) for label in ("Tytuł", "Odcinki", "Sezon", "Typ")
    ]
    assert [row.index(value) + len(value) for value in ("8.40", "9")] == [
        header.index(label) + len(label) for label in ("MAL", "Ocena")
    ]
    assert "★" not in frame


@pytest.mark.parametrize("columns", [80, 120, 240])
def test_no_line_passes_the_terminal_width_with_long_and_japanese_titles(
    panel: StateController, owner: _Owner, columns: int
) -> None:
    owner.entries = (
        _entry(1, "Aoi Umi " * 30, progress=5, mean=6.5, season=MalSeason(2025, "winter"), updated=1),
        _entry(2, "進撃の巨人・最終章 後編 " * 8, progress=1, score=9, updated=2),
    )
    panel._mal.changed()

    lines: list[str] = _frame(panel, columns).splitlines()

    assert all(Text(line).cell_len <= columns for line in lines)
    assert any("…" in line for line in lines)
    assert any("進撃の巨人" in line for line in lines)
    assert any("5/12" in line for line in lines)


def test_120_columns_beside_a_cover_show_every_column_and_28_cells_of_the_title(
    panel: StateController, owner: _Owner, tmp_path: Path
) -> None:
    owner.entries = _shows(60)
    _with_covers(panel, owner, tmp_path)
    frame: str = _frame(panel)

    assert NATIVE_IMAGE_ANCHOR in frame
    assert _header(frame).replace(NATIVE_IMAGE_ANCHOR, "").split() == list(_COLUMNS)
    assert _title_cells(frame) >= 28


@pytest.mark.parametrize(
    ("columns", "rows", "covered", "hidden"),
    [
        (120, 40, True, ()),
        (94, 40, True, ("Typ",)),
        (84, 40, True, ("Sezon", "Typ")),
        (76, 40, True, ("MAL", "Sezon", "Typ")),
        (70, 40, True, ("MAL", "Ocena", "Sezon", "Typ")),
        (62, 40, True, ("MAL", "Ocena", "Sezon", "Typ")),
        (50, 40, True, ("MAL", "Ocena", "Sezon", "Typ")),
        (143, 26, True, ()),
        (120, 24, True, ()),
        (80, 20, False, ()),
        (72, 20, False, ("Typ",)),
        (50, 20, False, ("MAL", "Ocena", "Sezon", "Typ")),
    ],
)
def test_columns_leave_in_order_then_the_cover_and_their_values_stand_whole_in_the_description(  # noqa: PLR0913, PLR0917
    panel: StateController,
    owner: _Owner,
    tmp_path: Path,
    columns: int,
    rows: int,
    covered: bool,
    hidden: tuple[str, ...],
) -> None:
    owner.entries = tuple(
        _entry(
            number,
            f"Shiroi Kage no Monogatari Part {number}",
            score=9,
            progress=11,
            parts=13,
            mean=8.45,
            season=MalSeason(2023, "summer"),
            updated=number,
            local=LocalFacts(downloaded=12),
            picture_url=f"https://cdn.myanimelist.net/{number}.jpg",
        )
        for number in range(1, 61)
    )
    _with_covers(panel, owner, tmp_path)
    frame: str = _frame(panel, columns, rows)
    described: str = " ".join(_under_the_table(frame)[1:])
    facts: dict[str, str] = {
        "MAL": "MAL 8.45",
        "Ocena": "ocena 9",
        "Sezon": "sezon Lato 2023",
        "Typ": "typ TV",
    }

    assert (NATIVE_IMAGE_ANCHOR in frame) is covered
    assert _header(frame).replace(NATIVE_IMAGE_ANCHOR, "").split() == [item for item in _COLUMNS if item not in hidden]
    assert _title_cells(frame) >= (12 if covered and columns < 66 else 28)
    assert {label for label, fact in facts.items() if fact in described} == set(hidden)


@pytest.mark.parametrize(("rows", "high"), [(40, 13), (24, 13), (23, 11), (22, 11), (21, 9), (20, 9), (19, None)])
def test_a_short_window_takes_a_smaller_cover_before_it_takes_none(
    panel: StateController, owner: _Owner, tmp_path: Path, rows: int, high: int | None
) -> None:
    owner.entries = _shows(60)
    _with_covers(panel, owner, tmp_path)
    images: _Covers = cast("_Covers", panel._mal._covers[MalKind.ANIME].images)
    frame: str = _frame(panel, 143, rows)

    assert (NATIVE_IMAGE_ANCHOR in frame) is (high is not None)
    assert images.rows == high


@pytest.mark.parametrize("columns", [80, 120, 143])
@pytest.mark.parametrize("count", [1, 14, 60])
def test_the_filters_stand_right_over_the_table_beside_the_cover_and_the_cover_never_lifts_them(  # noqa: PLR0913, PLR0917
    monkeypatch: pytest.MonkeyPatch, panel: StateController, owner: _Owner, tmp_path: Path, columns: int, count: int
) -> None:
    owner.entries = _shows(count)
    _with_covers(panel, owner, tmp_path)
    _frame(panel, columns, 40)
    lines: list[str] = _frame(panel, columns, 40).splitlines()
    margin: int = next(line.index(NATIVE_IMAGE_ANCHOR) for line in lines if NATIVE_IMAGE_ANCHOR in line)
    header: int = next(index for index, line in enumerate(lines) if "Tytuł" in line)
    filters: int = next(index for index, line in enumerate(lines) if "Wszystko" in line)

    assert "Sortowanie" in lines[header - 1]
    for line in lines[filters:header]:
        assert len(line) - len(line.replace(NATIVE_IMAGE_ANCHOR, " ").lstrip()) >= margin + cover_box((10, 20))[0]
        assert len(line.rstrip()) <= columns
    monkeypatch.setattr(_Covers, "boxes", lambda self: ())
    bare: list[str] = _frame(panel, columns, 40).splitlines()
    assert all(NATIVE_IMAGE_ANCHOR not in line for line in bare)
    if columns > 100:
        assert header == next(index for index, line in enumerate(bare) if "Tytuł" in line)


@pytest.mark.parametrize("columns", [50, 56, 60, 65, 70, 80, 120])
def test_every_filter_stays_whole_and_clickable_beside_the_cover(
    panel: StateController, owner: _Owner, tmp_path: Path, columns: int
) -> None:
    owner.entries = _shows(300)
    _with_covers(panel, owner, tmp_path)
    _frame(panel, columns, 40)
    frame: Text = panel.render(columns, 40)
    lines: list[str] = frame.plain.splitlines()
    assert any(NATIVE_IMAGE_ANCHOR in line for line in lines) is (columns > 50)
    for name in ("Wszystko", "Oglądam", "Obejrzane", "Odłożone", "Porzucone", "Planowane"):
        row: int = next(index for index, line in enumerate(lines) if f"{name} " in line)
        click: Click = click_at(frame, TextPoint(row, lines[row].index(name)))
        assert click.key.startswith("mal_filter:")
    sorting: int = next(index for index, line in enumerate(lines) if "Sortowanie" in line)
    assert click_at(frame, TextPoint(sorting, lines[sorting].index("Sortowanie"))).kind is ClickKind.KEY


@pytest.mark.parametrize("choice", [("order:1",), ("order:1", "order:1"), ("down", "space")])
def test_a_marked_order_sorts_at_once_and_its_window_stays_until_esc(
    panel: StateController, choice: tuple[str, ...]
) -> None:
    _keys(panel, "text:t", *choice)

    assert panel._mal.choosing_order
    assert panel._mal._view.order is ListOrder.TITLE
    assert [line.strip() for line in _frame(panel).splitlines() if "●" in line] == [f"{POINTER} ● Tytuł"]
    assert not panel._mal.select(1)
    _keys(panel, "escape")
    assert "Sortowanie: tytuł" in _frame(panel)


@pytest.mark.parametrize(("columns", "shown"), [(50, False), (80, True)])
def test_filters_on_a_line_each_give_up_the_cover_instead_of_the_rows(
    panel: StateController, owner: _Owner, tmp_path: Path, columns: int, *, shown: bool
) -> None:
    owner.entries = _shows(300)
    _with_covers(panel, owner, tmp_path)
    _frame(panel, columns, 24)
    lines: list[str] = _frame(panel, columns, 24).splitlines()

    assert any(NATIVE_IMAGE_ANCHOR in line for line in lines) is shown
    assert sum("Wszystko" in line or "Planowane" in line for line in lines) <= 2


@pytest.mark.parametrize("found", [False, True])
@pytest.mark.parametrize("columns", [56, 80, 120, 143])
def test_the_cursor_never_changes_the_size_or_the_place_of_the_cover(
    panel: StateController, owner: _Owner, tmp_path: Path, columns: int, *, found: bool
) -> None:
    owner.entries = _shows(14)
    _with_covers(panel, owner, tmp_path)
    images: _Covers = cast("_Covers", panel._mal._covers[MalKind.ANIME].images)
    _frame(panel, columns, 40)
    if found:
        view: KindView = panel._mal._view
        view.open_search("kuroi").rows = tuple(
            row if index % 2 else replace(row, listed=None) for index, row in enumerate(owner.entries)
        )
        view.arrange()
    for rows in range(20, 32):
        seen: set[tuple[int | None, int, int]] = set()
        for _ in range(6):
            images.rows = None
            lines: list[str] = _frame(panel, columns, rows).splitlines()
            left: int = next((line.index(NATIVE_IMAGE_ANCHOR) for line in lines if NATIVE_IMAGE_ANCHOR in line), -1)
            seen.add((images.rows, left, next(index for index, line in enumerate(lines) if "Tytuł" in line)))
            panel.handle_key("down")
        assert len(seen) == 1, (rows, seen)
        panel._mal._view.to_top()


def test_a_star_in_a_title_keeps_a_blank_cell_before_the_next_letter(panel: StateController, owner: _Owner) -> None:
    owner.entries = (_entry(1, "Magical★Explorer"), _entry(2, "Lucky ☆ Day"), _entry(3, "Yoru♪"))
    panel._mal.changed()
    frame: str = _frame(panel)

    assert "Magical★ Explorer" in frame
    assert "Lucky ☆ Day" in frame
    assert "Yoru♪" in frame


@pytest.mark.parametrize(("columns", "rows"), [(120, 32), (80, 40), (80, 24), (62, 40)])
def test_the_table_and_the_cover_stand_still_while_the_cursor_and_the_window_move(
    panel: StateController, owner: _Owner, tmp_path: Path, columns: int, rows: int
) -> None:
    owner.entries = _shows(80)
    _with_covers(panel, owner, tmp_path)

    def place() -> tuple[int, str, int]:
        lines: list[str] = _frame(panel, columns, rows).splitlines()
        header: str = _header("\n".join(lines))
        keys: int = _first_keys(lines)
        return lines.index(header), header.replace(NATIVE_IMAGE_ANCHOR, " "), keys

    first: tuple[int, str, int] = place()
    seen: set[tuple[int, str, int]] = set()
    lengths: set[int] = set()
    for _ in range(80):
        panel.handle_key("down")
        seen.add(place())
        lengths.add(sum(map(bool, _under_the_table(_frame(panel, columns, rows))[1:])))
    for _ in range(20):
        panel.scroll(1)
        seen.add(place())

    assert seen == {first}
    assert len(lengths) > 1


@pytest.mark.parametrize("columns", [80, 50])
def test_a_narrow_terminal_breaks_the_filters_into_two_lines_and_keeps_every_count(
    panel: StateController, owner: _Owner, columns: int
) -> None:
    owner.entries = tuple(
        _entry(number, f"Title {number:04}", status=list(MalStatus)[number % 5], updated=number)
        for number in range(1, 2501)
    )
    panel._mal.changed()
    lines: list[str] = [line.strip() for line in _frame(panel, columns, 24).splitlines()]
    first: int = lines.index("Wszystko 2500 · Oglądam 500 · Obejrzane 500")

    assert lines[first + 1 : first + 3] == [
        "Odłożone 500 · Porzucone 500 · Planowane 500",
        "Anime · Mangi · Sortowanie: domyślne",
    ]
    assert _click(panel, "Planowane", columns).key == "mal_filter:planned"
    assert len(lines) <= 24


@pytest.mark.parametrize("entries", [_ENTRIES, ()])
def test_the_smallest_panel_still_shows_the_list(
    panel: StateController, owner: _Owner, entries: tuple[ListRow, ...]
) -> None:
    owner.entries = entries
    panel._mal.changed()

    assert ("Alpha" if entries else "Lista jest pusta") in _frame(panel, 50, 12)


@pytest.mark.parametrize(("columns", "rows"), [(80, 24), (120, 32)])
def test_a_list_longer_than_the_screen_keeps_its_filters_and_order_above_the_table(
    panel: StateController, owner: _Owner, columns: int, rows: int
) -> None:
    owner.entries = tuple(_entry(number, f"Title {number:03}", updated=number) for number in range(1, 101))
    panel._mal.changed()

    frame: str = _frame(panel, columns, rows)

    assert "Oglądam 100" in frame
    assert "Sortowanie: domyślne" in frame
    assert "Odcinki" in frame


@pytest.mark.parametrize(
    ("start", "end", "text"),
    [
        ("2025-01-10", "2025-03-28", "emisja 10.01.2025–28.03.2025"),
        ("2025-01-10", None, "emisja od 10.01.2025"),
        ("2025", "2025-04", "emisja 2025–04.2025"),
        ("2025-01-10", "2025-01-10", "emisja 10.01.2025 ·"),
        (None, "2025-04", "emisja do 04.2025"),
        (None, None, "Aoi Umi · 💢 Drama · 🏷️ Unheard Of"),
    ],
)
def test_the_description_gives_the_mal_name_then_the_airing_then_the_genres(
    panel: StateController, owner: _Owner, start: str | None, end: str | None, text: str
) -> None:
    owner.entries = (
        _entry(
            1,
            "Aoi Umi",
            english="The Blue Sea",
            start_date=start,
            end_date=end,
            genres=("Drama", "Unheard Of"),
            updated=1,
        ),
        _entry(2, "Kuroi Tokei", updated=2),
    )
    panel._mal.changed()
    panel.handle_key("home")
    notice, first, *_rest = _under_the_table(_frame(panel))

    assert notice == ""
    assert first.startswith("Aoi Umi")
    assert first.endswith("💢 Drama · 🏷️ Unheard Of")
    assert text in first
    panel.handle_key("down")
    assert _under_the_table(_frame(panel)) == ["", "", "", ""]


@pytest.mark.parametrize("columns", range(60, 140, 3))
def test_an_icon_and_the_name_of_its_genre_never_part(panel: StateController, owner: _Owner, columns: int) -> None:
    labels: tuple[str, ...] = ("⚔️ Action", "🏆 Award Winning", "☕ Slice of Life", "🎰 High Stakes Game", "🏫 School")
    owner.entries = (_entry(1, "Aoi Umi", genres=tuple(label.partition(" ")[2] for label in labels), updated=1),)
    panel._mal.changed()
    lines: list[str] = _under_the_table(_frame(panel, columns))

    assert all(any(label in line for line in lines) for label in labels)


def _green(text: Text) -> set[str]:
    return {text.plain[span.start : span.end].strip() for span in text.spans if str(span.style) == "success"}


def test_watched_episodes_are_green_as_in_the_subscriptions(panel: StateController, owner: _Owner) -> None:
    owner.entries = (
        _entry(1, "Behind", progress=2, updated=1, local=LocalFacts(downloaded=57)),
        _entry(2, "Watched", progress=68, parts=80, updated=2),
        _entry(3, "Unstarted", progress=0, parts=24, updated=3),
        replace(_entry(4, "Outside"), listed=None, local=LocalFacts(downloaded=1)),
    )
    panel._mal.changed()
    text: Text = panel.render(120, 32)
    subscribed: AnimeRow = AnimeRow("1", "Alpha", number="2/13", ready="7", status="")
    others: tuple[AnimeRow, ...] = (subscribed, replace(subscribed, key="2", number="0/24"))
    subscriptions: Text = render_anime(AnimeSnapshot(AnimeScreen.SUBSCRIPTIONS, "", others), 120, 24, 0).text

    assert "0/24" in text.plain
    assert "57" not in text.plain
    assert _green(text) == {"2/12", "68/80"}
    assert _green(subscriptions) == {"2/13"}


@pytest.mark.parametrize(
    "screen",
    [AnimeScreen.TITLES, AnimeScreen.ENTRIES, AnimeScreen.FOUND, AnimeScreen.MANGA_LIST, AnimeScreen.MANGA_FOUND],
)
def test_watched_episodes_and_read_chapters_are_green_in_every_table(screen: AnimeScreen) -> None:
    rows: tuple[AnimeRow, ...] = tuple(
        AnimeRow(str(number), f"Title {number}", score="8", progress=progress, ready="3/9")
        for number, progress in enumerate(("2/13", "0/24", "–", "5/?"))
    )

    assert _green(render_anime(AnimeSnapshot(screen, "", rows), 120, 24, 0).text) == {"2/13", "5/?"}


def test_the_search_knows_the_list_and_hears_its_changes_while_the_tab_is_closed(owner: _Owner) -> None:
    tab: MalListTab = _tab(owner)
    tab.changed(1)
    assert owner.calls == []

    known: Mapping[int, ListRow] | None = tab.known()
    assert known is not None
    assert known[2].listed is not None
    assert known[2].listed.score == 8

    owner.entries = (_entry(2, "Alpha", score=5, progress=3),)
    tab.changed(2)
    known = tab.known()
    assert known is not None
    assert known[2].listed is not None
    assert known[2].listed.score == 5
    assert owner.kinds() == ["list_show", "list_show"]


def test_the_search_knows_no_list_before_its_first_reading() -> None:
    assert _tab(_Owner((), read_at=None)).known() is None


def test_the_search_hears_a_change_of_anime_while_the_tab_shows_manga(panel: StateController, owner: _Owner) -> None:
    assert panel._mal.known() is not None
    _keys(panel, "text:g")
    owner.entries = (_entry(2, "Alpha", score=5, progress=3),)
    owner.revision = 2
    panel._mal.changed(2)
    known: Mapping[int, ListRow] | None = panel._mal.known()

    assert known is not None
    assert known[2].listed is not None
    assert known[2].listed.score == 5


def test_the_next_search_reads_a_list_that_could_not_be_read_before(owner: _Owner) -> None:
    owner.failures["list_show"] = ControlError("gone", code=ControlErrorCode.REFUSED)
    tab: MalListTab = _tab(owner)
    assert tab.known() is None

    owner.failures.clear()
    tab.read_known()
    assert tab.known() is not None


@pytest.mark.parametrize("columns", [120, 60])
def test_search_results_show_the_score_and_episodes_from_the_list(owner: _Owner, columns: int) -> None:
    entries: tuple[FranchiseEntry, ...] = tuple(
        FranchiseEntry(number, name, name, None, "TV", "FINISHED", 2025, None, "SELF", EntryGroup.SEASON, mal_id=mal_id)
        for number, name, mal_id in (
            (101, "Bravo", 4),
            (102, "Alpha", 2),
            (103, "Unlisted", 999),
            (104, "Unpaired", None),
        )
    )
    rows: tuple[AnimeRow, ...] = entry_rows(entries, _tab(owner).known())
    frame: str = render_anime(AnimeSnapshot(AnimeScreen.ENTRIES, "", rows), columns, 24, 0).text.plain

    assert _header(frame).split() == ["Premiera", "Tytuł", "Ocena", "Odcinki", "Typ", "Status"]
    shown: dict[str, list[str]] = {
        name: next(line for line in frame.splitlines() if name in line).split()[-4:-2]
        for name in ("Bravo", "Alpha", "Unlisted", "Unpaired")
    }
    assert shown == {"Bravo": ["10", "12/12"], "Alpha": ["8", "2/13"], "Unlisted": ["–", "–"], "Unpaired": ["–", "–"]}


def test_search_results_have_no_list_columns_without_a_list() -> None:
    entry: FranchiseEntry = FranchiseEntry(
        1, "Alpha", "Alpha", None, "TV", "FINISHED", 2025, None, "SELF", EntryGroup.SEASON, mal_id=2
    )
    frame: str = render_anime(AnimeSnapshot(AnimeScreen.ENTRIES, "", entry_rows((entry,))), 120, 24, 0).text.plain

    assert _header(frame).split() == ["Premiera", "Tytuł", "Typ", "Status"]


def test_the_description_follows_the_cursor_that_the_wheel_left_behind(panel: StateController, owner: _Owner) -> None:
    owner.entries = _shows(100)
    panel._mal.changed()
    before: list[str] = _under_the_table(_frame(panel))

    for _ in range(20):
        panel.scroll(1)

    assert _under_the_table(_frame(panel)) == before
    assert before[1]


def test_a_description_too_long_for_its_lines_loses_the_genres_first(panel: StateController, owner: _Owner) -> None:
    owner.entries = (
        _entry(
            1,
            "Kuroi Tokei " * 6,
            english="The Black Clock " * 5,
            mean=8.45,
            season=MalSeason(2023, "fall"),
            media_type="special",
            start_date="2023-10-01",
            genres=("Adventure", "Award Winning", "Drama", "Fantasy", "Slice of Life", "Shounen", "Mystery"),
            updated=1,
        ),
    )
    panel._mal.changed()
    _frame(panel)
    _keys(panel, "down")
    lines: list[str] = _under_the_table(_frame(panel, 80, 24))
    described: str = " ".join(lines[1:])

    assert lines[0] == ""
    assert ("The Black Clock " * 5).strip() in described
    assert "Kuroi Tokei Kuroi" in described
    assert described.startswith("typ Special · The Black Clock")
    assert "emisja od 01.10.2023" in described
    assert "Mystery" not in described
    assert lines[3].endswith("…")


_STATES: Final[tuple[Mapping[str, object], ...]] = (
    {},
    {"connection": ListConnection.SIGNED_OUT},
    {"connection": ListConnection.LOGIN_REQUIRED},
    {"connection": ListConnection.OFFLINE},
    {"connection": ListConnection.OTHER_ACCOUNT},
    {"connection": ListConnection.PAUSED, "paused_until": _NOW + timedelta(minutes=12)},
)
_SENTENCES: Final[tuple[str, ...]] = (
    "12 zmian czeka",
    "Niezalogowany do MyAnimeList · zaloguj: U → Połączenia → MyAnimeList",
    "Zaloguj ponownie: U → Połączenia → MyAnimeList · 12 zmian czeka",
    "Bez sieci · 12 zmian czeka · kopia z",
    "Czekają zmiany z innego konta MyAnimeList · nic nie jest wysyłane",
    "MyAnimeList wstrzymał zapytania · wznowienie za 12:00 · 12 zmian czeka",
)


@pytest.mark.parametrize(("change", "sentence"), tuple(zip(_STATES, _SENTENCES, strict=True)))
def test_80_columns_show_the_whole_question_and_the_whole_state_apart_from_the_description(
    panel: StateController, owner: _Owner, change: Mapping[str, object], sentence: str
) -> None:
    owner.entries = _shows(60)
    owner.waiting = 12
    owner.reading = True
    for name, value in change.items():
        setattr(owner, name, value)
    panel._mal.changed()
    state, *described = _under_the_table(_frame(panel, 80, 24))
    panel._notice = _QUESTION

    assert state.startswith(sentence)
    assert "…" not in state.replace("Odświeżam…", "")
    assert described[0]
    asked: list[str] = _under_the_table(_frame(panel, 80, 24))
    assert asked[:2] == [_QUESTION, state]
    assert asked[2] == described[0]
    beside: str = f"{_QUESTION} · {sentence.partition(' · ')[0]}"
    assert _under_the_table(_frame(panel, 200, 24))[0].startswith(beside)


@pytest.mark.parametrize("columns", [60, 80])
@pytest.mark.parametrize(
    ("change", "parts"),
    [
        ({"connection": ListConnection.OFFLINE}, ("Bez sieci", "12 zmian czeka")),
        ({"connection": ListConnection.LOGIN_REQUIRED}, ("Zaloguj ponownie: U → Połączenia → MyAnimeList",)),
        (
            {"connection": ListConnection.SIGNED_OUT},
            ("Niezalogowany do MyAnimeList", "zaloguj: U → Połączenia → MyAnimeList"),
        ),
    ],
)
def test_a_question_and_the_state_stand_whole_below_each_other_without_moving_the_table(
    panel: StateController, owner: _Owner, columns: int, change: Mapping[str, object], parts: tuple[str, ...]
) -> None:
    owner.entries = _shows(60)
    owner.waiting = 12
    panel._mal.changed()
    before: list[str] = _frame(panel, columns, 30).splitlines()
    for name, value in change.items():
        setattr(owner, name, value)
    panel._mal.changed()
    panel._notice = _QUESTION
    frame: str = _frame(panel, columns, 30)
    under: list[str] = _under_the_table(frame)

    assert _QUESTION.replace("· ", "") in " ".join(under).replace("· ", "")
    assert all(any(part in line for line in under) for part in parts)
    after: list[str] = frame.splitlines()
    assert after.index(_header(frame)) == before.index(_header("\n".join(before)))
    assert _first_keys(after) == _first_keys(before)


@pytest.mark.parametrize("columns", [60, 80])
@pytest.mark.parametrize("rows", [12, 13, 14, 15, 16, 18, 20])
@pytest.mark.parametrize("opened", [(), ("text:/", "text:k"), ("delete",)])
def test_a_low_terminal_gives_up_the_description_before_the_filters_and_the_row_of_the_cursor(
    panel: StateController, owner: _Owner, columns: int, rows: int, opened: tuple[str, ...]
) -> None:
    owner.entries = _shows(200)
    panel._mal.changed()
    _keys(panel, "mal_filter:all", *opened)
    frame: str = _frame(panel, columns, rows)

    assert len(frame.split("\n")) <= rows
    for word in ("Wszystko 200", "Oglądam 200", "Planowane 0", "Sortowanie", "Odcinki", POINTER):
        assert word in frame
    assert "Szukaj: k" in frame or opened != ("text:/", "text:k")
    assert "Usunąć" in frame or opened != ("delete",)


def test_hidden_values_stand_before_very_long_names(panel: StateController, owner: _Owner) -> None:
    owner.entries = (
        _entry(
            1,
            "Kuroi Tokei no Monogatari " * 8,
            english="The Black Clock and the White Shadow " * 8,
            mean=8.45,
            score=9,
            season=MalSeason(2023, "fall"),
            media_type="tv_special",
            local=LocalFacts(downloaded=7),
            updated=1,
        ),
    )
    panel._mal.changed()

    described: str = " ".join(_under_the_table(_frame(panel, 50, 24))[1:])

    assert described.startswith("MAL 8.45 · ocena 9 · sezon Jesień 2023 · typ TV Special · The Black")


def test_the_end_of_a_pause_is_noticed_without_an_event_and_r_works_again() -> None:
    moments: list[datetime] = [_NOW]
    owner: _Owner = _Owner()
    owner.connection, owner.paused_until = ListConnection.PAUSED, _NOW + timedelta(seconds=30)
    tab: MalListTab = _tab(owner, clock=lambda: moments[0])
    tab.enter()
    tab.tick()
    tab.handle("text:r")
    assert "wznowienie za 0:30" in tab.body(120, 32, None).plain
    assert owner.kinds() == ["list_status", "list_show"]

    moments[0] += timedelta(seconds=31)
    tab.handle("text:r")
    assert owner.kinds().count("list_refresh") == 1
    owner.connection, owner.paused_until = ListConnection.READY, None
    tab.tick()

    assert "wznowienie" not in tab.body(120, 32, None).plain
    reads: int = len(owner.calls)
    tab.tick()
    assert len(owner.calls) == reads


def test_80_columns_name_a_missing_client_id_whole(owner: _Owner) -> None:
    owner.connection = ListConnection.SIGNED_OUT
    tab: MalListTab = _tab(owner, client_id=False)
    tab.enter()

    assert "Brak identyfikatora MyAnimeList · wklej: U → Połączenia → MyAnimeList" in tab.body(80, 24, None).plain


@pytest.mark.parametrize("columns", [80, 200])
def test_a_title_the_table_cuts_is_repeated_whole_under_it(panel: StateController, owner: _Owner, columns: int) -> None:
    name: str = "Shiroi Kage no Monogatari to Kuroi Tokei Daini Ki"
    owner.entries = (_entry(1, name, season=MalSeason(2025, "summer"), updated=1),)
    panel._mal.changed()

    lines: list[str] = _frame(panel, columns).splitlines()

    assert any("…" in line and "Odcinki" not in line for line in lines)
    assert any(name in line for line in lines)


def test_the_wheel_can_leave_a_row_without_genres_behind(panel: StateController, owner: _Owner) -> None:
    owner.entries = tuple(_entry(number, f"Title {number:03}", updated=number) for number in range(1, 101))
    panel._mal.changed()
    _frame(panel)
    panel.handle_key("home")
    _frame(panel)

    for _ in range(20):
        panel.scroll(1)

    assert "Title 001" not in _frame(panel)


@pytest.mark.parametrize(
    ("change", "text"),
    [
        ({"connection": ListConnection.SIGNED_OUT}, "Niezalogowany do MyAnimeList · zaloguj: U → Połączenia"),
        ({"connection": ListConnection.LOGIN_REQUIRED}, "Zaloguj ponownie: U → Połączenia → MyAnimeList · kopia z"),
        ({"connection": ListConnection.OFFLINE}, "Bez sieci · kopia z"),
        ({"connection": ListConnection.OTHER_ACCOUNT}, "z innego konta MyAnimeList"),
        (
            {"connection": ListConnection.PAUSED, "paused_until": _NOW + timedelta(seconds=62)},
            "wstrzymał zapytania · wznowienie za 1:02",
        ),
        ({"waiting": 1}, "1 zmiana czeka"),
        ({"waiting": 3}, "3 zmiany czekają"),
        ({"waiting": 12}, "12 zmian czeka"),
        ({"waiting": 22}, "22 zmiany czekają"),
        ({"reading": True}, "Odświeżam…"),
    ],
)
def test_every_state_has_its_own_sentence(
    panel: StateController, owner: _Owner, change: Mapping[str, object], text: str
) -> None:
    for name, value in change.items():
        setattr(owner, name, value)
    panel._mal.changed()

    assert text in _frame(panel)


def test_a_missing_client_id_is_named_instead_of_the_sign_in_hint() -> None:
    owner: _Owner = _Owner(())
    owner.connection = ListConnection.SIGNED_OUT
    owner.read_at = None
    tab: MalListTab = _tab(owner, client_id=False)
    tab.enter()

    assert "Brak identyfikatora" in tab.body(120, 30, None).plain
    assert "list_refresh" not in owner.kinds()


@pytest.mark.parametrize(
    ("owner_value", "keys", "text"),
    [
        (_Owner((), read_at=_NOW), (), "Lista jest pusta"),
        (_Owner(_ENTRIES[3:4]), (), "Brak wpisów w tym filtrze"),
        (_Owner(), ("text:/", "text:zzz", "enter"), "Nic nie znaleziono"),
        (_Owner(), ("text:/", "text:brav", "enter"), "Nic nie znaleziono w tym filtrze · Wszystko: 1 (F)"),
    ],
)
def test_an_empty_table_says_why(owner_value: _Owner, keys: tuple[str, ...], text: str) -> None:
    tab: MalListTab = _tab(owner_value)
    tab.enter()
    for key in keys:
        tab.handle(key)

    assert text in tab.body(120, 30, None).plain


def test_the_first_reading_is_named_while_the_resident_reads() -> None:
    owner: _Owner = _Owner((), read_at=None)
    owner.reading = True
    tab: MalListTab = _tab(owner)
    tab.enter()

    assert "Pierwsze czytanie listy z MyAnimeList…" in tab.body(120, 30, None).plain


def test_a_lost_resident_is_named() -> None:
    owner: _Owner = _Owner()
    owner.failures["list_status"] = ControlError("gone", code=ControlErrorCode.REFUSED)
    tab: MalListTab = _tab(owner)
    tab.enter()

    assert "Brak połączenia z procesem w tle" in tab.body(120, 30, None).plain


def test_a_refused_reading_keeps_the_copy_and_says_so() -> None:
    owner: _Owner = _Owner(read_at=_NOW - timedelta(hours=1))
    owner.failures["list_refresh"] = ControlError(
        "no", code=ControlErrorCode.REFUSED, reason="refused_by_mal", answered=True
    )
    tab: MalListTab = _tab(owner)
    tab.enter()

    frame: str = tab.body(120, 30, None).plain
    assert "MyAnimeList odrzucił zapytanie" in frame
    assert "Alpha" in frame


@pytest.mark.parametrize(
    ("age", "connection", "refreshed"),
    [
        (timedelta(minutes=16), ListConnection.READY, True),
        (timedelta(minutes=14), ListConnection.READY, False),
        (timedelta(minutes=16), ListConnection.SIGNED_OUT, False),
    ],
)
def test_entering_the_tab_reads_mal_only_for_an_old_copy_of_a_signed_in_owner(
    age: timedelta, connection: ListConnection, refreshed: bool
) -> None:
    owner: _Owner = _Owner(read_at=_NOW - age)
    owner.connection = connection
    tab: MalListTab = _tab(owner)
    tab.enter()

    assert ("list_refresh" in owner.kinds()) is refreshed


def test_an_old_copy_is_read_again_only_after_15_minutes_while_the_tab_stays_open() -> None:
    moments: list[datetime] = [_NOW]
    owner: _Owner = _Owner(read_at=_NOW - timedelta(minutes=20))
    tab: MalListTab = _tab(owner, clock=lambda: moments[0])
    tab.enter()
    tab.tick()
    assert owner.kinds().count("list_refresh") == 1

    moments[0] = _NOW + timedelta(minutes=16)
    tab.tick()

    assert owner.kinds().count("list_refresh") == 2


def test_r_reads_mal_now_and_waits_as_long_as_a_full_list_needs(panel: StateController, owner: _Owner) -> None:
    panel.handle_key("text:r")

    refresh: tuple[str, Mapping[str, object] | None, float | None] = next(
        call for call in owner.calls if call[0] == "list_refresh"
    )
    assert refresh[1] == {"kinds": ["anime"]}
    assert refresh[2] == 600.0


def test_a_change_of_the_revision_keeps_the_cursor_on_its_title_at_its_screen_line(
    panel: StateController, owner: _Owner
) -> None:
    owner.entries = tuple(_entry(number, f"Title {number:03}", updated=number) for number in range(1, 101))
    panel._mal.changed()
    _frame(panel)
    _keys(panel, "home", *(["down"] * 40))
    before: list[str] = _frame(panel).splitlines()
    line: int = next(index for index, text in enumerate(before) if POINTER in text)

    owner.revision = 2
    owner.entries = (*owner.entries, _entry(500, "Newest", updated=0), _entry(501, "Also new", updated=0))
    owner.entries = tuple(
        ListRow(row.title, MalListed(MalStatus.CURRENT, updated_at=_NOW)) if row.title.mal_id > 499 else row
        for row in owner.entries
    )
    panel._receive(cast("ResidentSession", owner), {"event": "list_changed", "payload": {"revision": 2}})
    after: list[str] = _frame(panel).splitlines()

    assert "Title 041" in before[line]
    assert "Title 041" in after[line]
    assert POINTER in after[line]


def test_search_knows_every_name_of_a_title(panel: StateController) -> None:
    _keys(panel, "text:/", "text:blue", "enter")

    assert _names(panel) == ["Delta"]
    assert "Szukasz: blue" in _frame(panel)


def test_the_search_filters_while_it_is_typed_like_the_library_and_escape_clears_it(panel: StateController) -> None:
    panel.handle_key("mal_filter:all")
    _keys(panel, "down", "text:/", "text:l")
    assert _names(panel) == ["Alpha", "Charlie", "Delta", "Golf"]
    assert panel._mal._view.cursor == 0

    _keys(panel, "text:t")
    assert _names(panel) == ["Delta"]
    _keys(panel, "backspace", "enter")
    assert "Szukasz: l" in _frame(panel)
    _keys(panel, "text:/", "escape")

    assert len(_names(panel)) == 7
    assert "Szukasz" not in _frame(panel)


def test_search_finds_a_japanese_name(panel: StateController) -> None:
    _keys(panel, "text:/", "text:青い", "enter")

    assert _names(panel) == ["Delta"]


def test_escape_clears_the_search_on_the_found_title_and_then_leaves(panel: StateController) -> None:
    _keys(panel, "text:/", "text:delta", "enter")
    assert _names(panel) == ["Delta"]

    assert panel.handle_key("escape") is StateResult.CONTINUE
    assert _names(panel) == ["Alpha", "Charlie", "Delta"]
    assert panel._mal._view.cursor == 2
    assert panel.handle_key("escape") is StateResult.HOME


@pytest.mark.parametrize("trouble", ["no resident", "empty list", "damaged answer"])
def test_trouble_with_the_list_keeps_the_cursor_and_the_typed_text(
    panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch, trouble: str
) -> None:
    entries: tuple[ListRow, ...] = _shows(100)
    owner.entries = entries
    panel._mal.changed()
    _frame(panel)
    _keys(panel, *(["down"] * 50), "text:/")
    before: str = _frame(panel)
    chosen: str = _names(panel)[panel._mal._view.cursor]
    answer: Callable[..., Mapping[str, object]] = owner.command

    if trouble == "no resident":
        owner.failures["list_status"] = ControlError("gone", code=ControlErrorCode.REFUSED)
    elif trouble == "empty list":
        owner.entries, owner.read_at = (), None
    else:
        monkeypatch.setattr(owner, "command", lambda *args, **options: {"entries": 7})
    panel._mal.changed()
    assert "Szukaj: " in _frame(panel)
    panel.scroll(-1 if trouble == "empty list" else 0)
    owner.failures.clear()
    owner.entries, owner.read_at = entries, _NOW
    monkeypatch.setattr(owner, "command", answer)
    panel._mal.changed()

    assert _frame(panel) == before
    assert panel._mal.input is not None
    _keys(panel, "enter")
    assert _names(panel)[panel._mal._view.cursor] == chosen


def test_a_failed_reading_is_forgotten_after_the_next_good_one(panel: StateController, owner: _Owner) -> None:
    owner.failures["list_show"] = ControlError("no", code=ControlErrorCode.REFUSED, reason="storage", answered=True)
    panel._mal.changed()
    assert "Nie można odczytać albo zapisać plików listy" in _frame(panel)

    owner.failures.clear()
    panel._mal.changed()

    assert "Nie można odczytać" not in _frame(panel)


def test_letters_typed_into_the_search_field_never_act_as_keys(panel: StateController, owner: _Owner) -> None:
    _keys(panel, "text:/", "text:f", "text:t", "text:r", "text:o")

    assert panel._mal._view.filter is ListFilter.CURRENT
    assert panel._mal._view.order is ListOrder.DEFAULT
    assert owner.kinds().count("list_refresh") == 0
    assert panel._mal.input is not None
    assert panel._mal.input.text == "ftro"


def _click(controller: StateController, fragment: str, columns: int = 120) -> Click:
    frame: Text = controller.render(columns, 32)
    lines: list[str] = frame.plain.splitlines()
    row: int = next(index for index, line in enumerate(lines) if fragment in line)
    return click_at(frame, TextPoint(row, Text(lines[row][: lines[row].index(fragment)]).cell_len))


def test_a_click_on_a_row_moves_the_cursor_there(panel: StateController) -> None:
    click: Click = _click(panel, "Delta")

    assert click.kind is ClickKind.ROW
    assert panel.select(click.value)
    assert panel._mal._view.cursor == 2


@pytest.mark.parametrize(
    ("fragment", "key"),
    [("Obejrzane", "mal_filter:completed"), ("Sortowanie", "text:t"), ("F filtr", "text:f")],
)
def test_filters_order_and_footer_hints_answer_the_mouse(panel: StateController, fragment: str, key: str) -> None:
    click: Click = _click(panel, fragment)

    assert (click.kind, click.key) == (ClickKind.KEY, key)


def test_no_filter_order_or_search_moves_a_column(panel: StateController, owner: _Owner) -> None:
    owner.entries = (
        _entry(1, "Short", parts=1, updated=1),
        _entry(2, "The Longest Title of All " * 3, status=MalStatus.COMPLETED, parts=1100, progress=1100, updated=2),
        _entry(3, "Special", status=MalStatus.PLANNED, media_type="tv_special", season=MalSeason(2025, "spring")),
    )
    panel._mal.changed()
    headers: set[str] = {_header(_frame(panel, 160))}
    for chosen in (ListFilter.COMPLETED, ListFilter.PLANNED):
        _keys(panel, f"mal_filter:{chosen.value}")
        headers.add(_header(_frame(panel, 160)))
    _keys(panel, "mal_filter:all")
    _sort(panel, ListOrder.TITLE)
    headers.add(_header(_frame(panel, 160)))
    _keys(panel, "text:/", "text:S", "text:h", "text:o", "enter")
    headers.add(_header(_frame(panel, 160)))

    assert len(headers) == 1


def test_the_wheel_moves_the_window_without_the_cursor(panel: StateController, owner: _Owner) -> None:
    owner.entries = tuple(_entry(number, f"Title {number:03}", updated=number) for number in range(1, 101))
    panel._mal.changed()
    _frame(panel)
    panel.handle_key("home")
    _frame(panel)

    panel.scroll(1)
    frame: str = _frame(panel)

    assert "Title 001" not in frame
    assert "Title 004" in frame
    assert panel._mal._view.cursor == 0


def test_only_the_rows_of_the_window_are_built_for_a_long_list(
    panel: StateController, owner: _Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner.entries = tuple(_entry(number, f"Title {number:04}", updated=number) for number in range(1, 2501))
    panel._mal.changed()
    _frame(panel)
    built: list[int] = []
    measured: list[int] = []

    def measure(entries: Sequence[ListRow]) -> tuple[int, ...]:
        measured.append(len(entries))
        return (0,) * len(_COLUMNS)

    def spy(model: ListModel, columns: int, rows: int, now: float) -> ListPainted:
        painted: ListPainted = render_list(model, columns, rows, now)
        built.append(painted.visible)
        return painted

    monkeypatch.setattr("anishift.cli.interactive.mal_list_rows.column_widths", measure)
    monkeypatch.setattr("anishift.cli.interactive.mal_list.render_list", spy)
    _keys(panel, "down", "down")
    _frame(panel)

    assert measured == []
    assert built[0] < 40


def test_resident_answers_decode_with_the_fields_the_panel_session_adds() -> None:
    page: ListPage = ListPage(MalKind.ANIME, 4, _NOW, False, _ENTRIES)
    listing: ListCommands = ListCommands(cast("MalList", SimpleNamespace(show=lambda kind: page)))

    answer: ControlResponse = listing.handle(
        ControlRequest("command", "list_show", {"client_id": "panel", "kind": "anime"})
    )

    assert answer.ok
    assert answer.result is not None
    owner: _Owner = _Owner()
    owner.command = lambda kind, payload=None, *, timeout_s=None: (  # type: ignore[method-assign]
        answer.result if kind == "list_show" else _Owner().command(kind)
    )
    tab: MalListTab = _tab(owner)
    tab.enter()
    assert "Alpha" in tab.body(120, 30, None).plain


def _png() -> bytes:
    output: BytesIO = BytesIO()
    Image.new("RGB", (100, 140), (20, 40, 60)).save(output, "PNG")
    return output.getvalue()


@pytest.mark.parametrize(
    "address",
    ["http://cdn.myanimelist.net/a.jpg", "https://example.com/a.jpg", "https://cdn.myanimelist.net.evil.test/a.jpg"],
)
def test_a_cover_address_outside_the_mal_hosts_is_never_requested(address: str) -> None:
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=_png())

    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        assert download_cover(address, client) is None
    assert requests == []


@pytest.mark.parametrize(("status", "size", "kept"), [(200, 1000, True), (302, 10, False), (200, 3_000_000, False)])
def test_a_cover_is_taken_only_from_a_plain_answer_of_a_bounded_size(status: int, size: int, kept: bool) -> None:
    transport: httpx.MockTransport = httpx.MockTransport(lambda request: httpx.Response(status, content=b"x" * size))

    with httpx.Client(transport=transport) as client:
        assert (download_cover("https://cdn.myanimelist.net/a.jpg", client) is not None) is kept


class _Covers:
    def __init__(self) -> None:
        self.prepared: list[int] = []
        self.rows: int | None = None

    def boxes(self) -> tuple[tuple[int, int], ...]:
        return (19, 13), (16, 11), (13, 9)

    def resize(self, rows: int) -> None:
        self.rows = rows

    def image(self, mal_id: int) -> NativeImage | None:
        del mal_id
        return None

    def prepare(self, mal_ids: Iterable[int]) -> None:
        self.prepared.extend(mal_ids)


def test_covers_around_the_cursor_are_fetched_first_and_then_the_whole_list_once(tmp_path: Path) -> None:
    entries: tuple[ListRow, ...] = tuple(
        _entry(number, f"Title {number:03}", updated=number, picture_url=f"https://cdn.myanimelist.net/{number}.jpg")
        for number in range(1, 101)
    )
    fetched: list[str] = []
    covers: _Covers = _Covers()

    def download(address: str) -> bytes | None:
        fetched.append(address)
        return None if address.endswith("/2.jpg") else _png()

    tab: MalListTab = MalListTab(
        cast("ResidentSession", _Owner(entries)),
        lambda: None,
        clock=lambda: _NOW,
        covers={MalKind.ANIME: CoverStore(cast("CoverImages", covers), lambda: tmp_path)},
        download=download,
        run=_now,
    )
    tab.enter()
    tab.body(120, 32, None)
    tab.body(120, 32, None)

    assert [address.rpartition("/")[2] for address in fetched] == [f"{number}.jpg" for number in range(1, 101)]
    assert len(list(tmp_path.glob("*.jpg"))) == 99
    assert set(covers.prepared) == {1, 3, 4}
    assert "" in tab.body(120, 32, None).plain


def test_a_cover_that_failed_is_tried_again_on_the_next_visit(tmp_path: Path) -> None:
    fetched: list[str] = []

    def download(address: str) -> bytes | None:
        fetched.append(address)
        return None if len(fetched) == 1 else _png()

    tab: MalListTab = MalListTab(
        cast("ResidentSession", _Owner((_entry(1, "Alpha", picture_url="https://cdn.myanimelist.net/1.jpg"),))),
        lambda: None,
        clock=lambda: _NOW,
        covers={MalKind.ANIME: CoverStore(cast("CoverImages", _Covers()), lambda: tmp_path)},
        download=download,
        run=_now,
    )
    tab.enter()
    tab.body(120, 32, None)
    tab.body(120, 32, None)
    assert len(fetched) == 1
    tab.leave()
    tab.enter()
    tab.body(120, 32, None)

    assert len(fetched) == 2
    assert [path.name for path in tmp_path.glob("*.jpg")] == ["1.jpg"]


def test_a_change_announced_during_a_reading_is_read_after_it(owner: _Owner, monkeypatch: pytest.MonkeyPatch) -> None:
    tab: MalListTab = _tab(owner)
    answer: Callable[..., Mapping[str, object]] = owner.command

    def command(kind: str, payload: Mapping[str, object] | None = None, **options: float) -> Mapping[str, object]:
        page: Mapping[str, object] = answer(kind, payload, **options)
        if kind == "list_show" and len(owner.entries) > 1:
            owner.entries = owner.entries[:1]
            tab.changed()
        return page

    monkeypatch.setattr(owner, "command", command)
    tab.enter()

    assert [row.title.name for row in tab._view.shown] == ["Delta"]
    assert owner.kinds().count("list_show") == 2


def test_the_stored_covers_stay_inside_their_room(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "_COVER_STORE_BYTES", 2000)
    entries: tuple[ListRow, ...] = tuple(
        _entry(number, f"Title {number:03}", updated=number, picture_url=f"https://cdn.myanimelist.net/{number}.jpg")
        for number in range(1, 41)
    )
    tab: MalListTab = MalListTab(
        cast("ResidentSession", _Owner(entries)),
        lambda: None,
        clock=lambda: _NOW,
        covers={MalKind.ANIME: CoverStore(cast("CoverImages", _Covers()), lambda: tmp_path)},
        download=lambda address: _png(),
        run=_now,
    )
    tab.enter()
    tab.handle("end")
    tab.body(120, 32, None)

    assert sum(path.stat().st_size for path in tmp_path.glob("*.jpg")) <= 2000


def _account(owner: _Owner, *, client_id: bool = True) -> tuple[MalAccount, list[tuple[str, str]]]:
    said: list[tuple[str, str]] = []
    account: MalAccount = MalAccount(
        cast("ResidentSession", owner),
        lambda text, style: said.append((text, style)),
        has_client_id=lambda: client_id,
        run=_now,
    )
    account.load()
    return account, said


@pytest.mark.parametrize(
    ("connection", "client_id", "label"),
    [
        (ListConnection.READY, True, "zalogowany"),
        (ListConnection.SIGNED_OUT, True, "niezalogowany"),
        (ListConnection.SIGNED_OUT, False, "brak identyfikatora"),
        (ListConnection.LOGIN_REQUIRED, True, "zaloguj ponownie"),
    ],
)
def test_the_account_names_the_state_of_the_sign_in(
    owner: _Owner, connection: ListConnection, client_id: bool, label: str
) -> None:
    owner.connection = connection
    account, _said = _account(owner, client_id=client_id)

    assert account.label() == label


def test_signing_in_waits_for_the_browser(owner: _Owner) -> None:
    owner.connection = ListConnection.SIGNED_OUT
    account, said = _account(owner)

    account.sign_in()

    assert ("list_login", None, 330.0) in owner.calls
    assert account.label() == "zalogowany"
    assert said[-1] == ("✓ Zalogowano do MyAnimeList", "success")


def test_signing_in_without_a_client_id_only_explains(owner: _Owner) -> None:
    account, said = _account(owner, client_id=False)

    account.sign_in()

    assert "list_login" not in owner.kinds()
    assert said[-1] == ("✗ Najpierw wklej Client ID, krok 3", "error")


def test_the_account_opens_the_page_and_copies_the_address_it_asks_for(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner
) -> None:
    opened: list[str] = []
    copied: list[str] = []

    def opens(address: str) -> bool:
        opened.append(address)
        return True

    def copies(value: str) -> bool:
        copied.append(value)
        return True

    monkeypatch.setattr("anishift.cli.interactive.mal_list.webbrowser.open", opens)
    monkeypatch.setattr("anishift.cli.interactive.mal_list.copy_text", copies)
    account, said = _account(owner, client_id=False)

    account.open_page()
    account.copy_callback()

    assert opened == ["https://myanimelist.net/apiconfig"]
    assert copied == ["http://127.0.0.1:47821/callback"]
    assert [style for _text, style in said[-2:]] == ["success", "success"]


def test_signing_out_with_waiting_changes_names_them_and_needs_a_second_press(owner: _Owner) -> None:
    owner.waiting = 3
    account, said = _account(owner)

    account.sign_out()
    assert "list_logout" not in owner.kinds()
    assert "3" in said[-1][0]

    account.sign_out()

    assert ("list_logout", {"discard": 3}, 600.0) in owner.calls


def test_signing_out_with_nothing_waiting_needs_one_press(owner: _Owner) -> None:
    account, _said = _account(owner)

    account.sign_out()

    assert ("list_logout", {"discard": 0}, 600.0) in owner.calls


class _Settings:
    def __init__(self) -> None:
        self.settings: UserSettings = UserSettings()
        self.client_id: str = "id"

    def elevenreader_session(self) -> None:
        return None

    def settings_snapshot(self) -> UserSettings:
        return self.settings

    def settings_catalog(self, draft: UserSettings | None = None) -> tuple[SettingSpec, ...]:
        context: SettingCatalogContext = SettingCatalogContext.from_user_settings(draft or self.settings)
        return setting_catalog(context)

    def update_setting(self, setting_id: str, value: SettingValue) -> UserSettings:
        specs: dict[str, SettingSpec] = {spec.setting_id: spec for spec in self.settings_catalog()}
        assign_setting_value(self.settings, specs[setting_id], value)
        return self.settings

    def environment_setting_statuses(self) -> tuple[object, ...]:
        return ()

    def current_settings(self) -> object:
        return SimpleNamespace(mal_client_id=self.client_id, openai_compatible_base_url="")

    def update_environment_setting(self, setting_id: str, value: str | None) -> None:
        assert setting_id == "mal_client_id"
        self.client_id = value or ""


def test_the_connections_menu_leads_to_the_mal_sign_in_and_back(owner: _Owner) -> None:
    owner.connection = ListConnection.SIGNED_OUT
    panel: SettingsController = SettingsController(
        cast("AppService", _Settings()), lambda: None, resident=cast("ResidentSession", owner)
    )
    panel._mal = MalAccount(cast("ResidentSession", owner), panel._mal_changed, has_client_id=lambda: True, run=_now)
    panel._selected = next(index for index, item in enumerate(panel._items) if item.key == "category:connections")
    panel.handle_key("enter")
    row: int = next(index for index, item in enumerate(panel._items) if item.label == "MyAnimeList")
    assert panel._items[row].current == "niezalogowany"

    panel._selected = row
    panel.handle_key("enter")
    assert "MYANIMELIST" in panel.render(120, 30).plain
    assert [item.label for item in panel._items][3:5] == ["4. Zaloguj się", "Wyloguj"]

    for key in ("down", "down", "down", "enter"):
        panel.handle_key(key)
    assert "list_login" in owner.kinds()
    assert panel._items[3].current == "zalogowany"

    panel.handle_key("escape")

    assert panel._items[panel._selected].label == "MyAnimeList"


@pytest.mark.parametrize("size", [(80, 24), (120, 30)])
def test_a_pasted_client_id_is_stored_and_reaches_the_resident(owner: _Owner, size: tuple[int, int]) -> None:
    owner.connection = ListConnection.SIGNED_OUT
    settings: _Settings = _Settings()
    settings.client_id = ""
    panel: SettingsController = SettingsController(
        cast("AppService", settings), lambda: None, resident=cast("ResidentSession", owner)
    )
    panel._mal = MalAccount(
        cast("ResidentSession", owner), panel._mal_changed, has_client_id=lambda: bool(settings.client_id), run=_now
    )
    for entry in ("category:connections", "mal-account"):
        panel._activate(entry)
    first: str = panel.render(*size).plain
    assert "1. Otwórz stronę MyAnimeList · myanimelist.net/apiconfig" in first
    assert "2. Skopiuj adres powrotu · http://127.0.0.1:47821/callback" in first
    assert "3. Wklej Client ID · brak" in first
    assert "Create ID" in first

    for key in ("down", "down", "enter", "paste:abc123\r\n", "enter"):
        panel.handle_key(key)

    assert settings.client_id == "abc123"
    assert "reload_settings" in owner.kinds()
    assert "3. Wklej Client ID · ustawiony" in panel.render(*size).plain


def _client_id_field(owner: _Owner, settings: _Settings) -> SettingsController:
    panel: SettingsController = SettingsController(
        cast("AppService", settings), lambda: None, resident=cast("ResidentSession", owner)
    )
    panel._mal = MalAccount(cast("ResidentSession", owner), panel._mal_changed, has_client_id=lambda: True, run=_now)
    for entry in ("category:connections", "mal-account", "mal-client"):
        panel._activate(entry)
    return panel


def test_a_typed_client_id_is_stored_by_enter_only(monkeypatch: pytest.MonkeyPatch, owner: _Owner) -> None:
    settings: _Settings = _Settings()
    clock: list[float] = [100.0]
    monkeypatch.setattr("anishift.cli.interactive.settings.time.monotonic", lambda: clock[0])
    panel: SettingsController = _client_id_field(owner, settings)
    panel.handle_key("text:x")
    clock[0] += 60.0
    panel.flush_pending()
    panel.handle_key("escape")
    panel.close()

    assert settings.client_id == "id"
    assert "reload_settings" not in owner.kinds()


@pytest.mark.parametrize("pasted", ['"abc123"', "abc 123", "Client ID: abc123"])
def test_a_client_id_with_other_characters_is_refused(owner: _Owner, pasted: str) -> None:
    settings: _Settings = _Settings()
    panel: SettingsController = _client_id_field(owner, settings)
    for key in (f"paste:{pasted}", "enter"):
        panel.handle_key(key)

    assert settings.client_id == "id"
    assert "Client ID to same litery i cyfry" in panel.render(120, 30).plain


def test_another_client_id_asks_a_signed_in_owner_to_sign_in_again(owner: _Owner) -> None:
    panel: SettingsController = _client_id_field(owner, _Settings())
    for key in ("paste:other1", "enter"):
        panel.handle_key(key)

    assert "zaloguj się ponownie, krok 4" in panel.render(120, 30).plain


def test_leaving_the_tab_stops_reading_changes(panel: StateController, owner: _Owner) -> None:
    panel.handle_key("right")
    assert panel._tab == state_module._Tab.SUBSCRIPTIONS
    count: int = len(owner.calls)

    panel._mal.changed()

    assert len(owner.calls) == count
