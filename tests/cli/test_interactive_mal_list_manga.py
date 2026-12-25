from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, Final, cast

import pytest
from test_interactive_mal_list import (
    _NOW,
    _Covers,
    _entry,
    _frame,
    _header,
    _keys,
    _names,
    _now,
    _png,
    _title_cells,
    _under_the_table,
)
from test_interactive_mal_list_edit import _Editing, _edits, _form, _line, _panel

from anishift.application import ListRow, LocalFacts, MalKind, MalListed, MalStatus, MalTitle
from anishift.cli.interactive.actions import footer_segments
from anishift.cli.interactive.covers import CoverImages
from anishift.cli.interactive.mal_list import CoverStore, MalListTab
from anishift.cli.interactive.mal_list_view import WORDS, found_actions, list_actions
from anishift.cli.interactive.pointer import POINTER, Click, ClickKind, TextPoint, click_at
from anishift.cli.interactive.state import StateController, StateResult, _Tab
from anishift.cli.resident import ResidentSession

pytestmark = pytest.mark.unit


def _book(  # noqa: PLR0913
    mal_id: int,
    name: str,
    *,
    status: MalStatus | None = MalStatus.CURRENT,
    score: int = 0,
    progress: int = 0,
    parts: int | None = 100,
    volumes: int = 0,
    total: int | None = 10,
    media_type: str = "manga",
    start_date: str | None = "2015-10-04",
    updated: int = 1,
    picture_url: str | None = None,
) -> ListRow:
    row: ListRow = _entry(mal_id, name, score=score, updated=updated)
    title: MalTitle = MalTitle(
        MalKind.MANGA,
        mal_id,
        name,
        media_type=media_type,
        parts=parts,
        volumes=total,
        mean=8.25,
        genres=("Drama",),
        start_date=start_date,
        picture_url=picture_url,
    )
    assert row.listed is not None
    return ListRow(
        title, None if status is None else replace(row.listed, status=status, progress=progress, volumes=volumes)
    )


_ANIME: Final[tuple[ListRow, ...]] = (
    _entry(1, "Alpha", progress=2, parts=13, updated=1, local=LocalFacts(3, anilist_id=1)),
    _entry(2, "Bravo", progress=1, parts=12, updated=2),
)
_BOOKS: Final[tuple[ListRow, ...]] = (
    _book(1, "Kage", progress=99, volumes=9, updated=1),
    _book(2, "Tokei", progress=7, parts=None, total=None, media_type="manhwa", start_date="2018", updated=2),
    _book(3, "Umi", progress=3, volumes=1, media_type="light_novel", start_date=None, updated=3),
    _book(4, "Neko", status=MalStatus.COMPLETED, score=9, progress=100, volumes=2, media_type="manhua", updated=4),
)
_NEW: Final[ListRow] = _book(9, "Kuroi Hon", status=None, media_type="one_shot", parts=1, total=1)


class _Both(_Editing):
    def __init__(self) -> None:
        super().__init__(_ANIME, ())
        self.books: _Editing = _Editing(_BOOKS, (_NEW,))
        self.books.calls = self.calls

    def command(
        self, kind: str, payload: Mapping[str, object] | None = None, *, timeout_s: float | None = None
    ) -> Mapping[str, object]:
        if (payload or {}).get("kind") != "manga":
            return super().command(kind, payload, timeout_s=timeout_s)
        self.books.revision = self.revision
        answer: Mapping[str, object] = self.books.command(kind, payload, timeout_s=timeout_s)
        self.revision = self.books.revision
        return answer

    def read(self, name: str) -> tuple[MalStatus | None, int | None, int | None]:
        listed: MalListed | None = self.books.row(name).listed
        assert listed is not None
        return listed.status, listed.progress, listed.volumes


@pytest.fixture
def owner() -> _Both:
    return _Both()


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch, owner: _Both) -> Iterator[StateController]:
    controller: StateController = _panel(monkeypatch, owner)
    try:
        yield controller
    finally:
        controller.close()


def _said(controller: StateController) -> str:
    return _under_the_table(_frame(controller))[0]


def _on(controller: StateController, name: str) -> None:
    if controller._mal._view.kind is not MalKind.MANGA:
        _keys(controller, "text:g")
    _keys(controller, "mal_filter:all", "home", *["down"] * _names_index(controller, name))


def _names_index(controller: StateController, name: str) -> int:
    controller.handle_key("mal_filter:all")
    return _names(controller).index(name)


@pytest.mark.parametrize("columns", [120, 200])
def test_g_shows_the_manga_with_their_own_columns_and_words(panel: StateController, columns: int) -> None:
    assert "Anime · Mangi · Sortowanie: domyślne" in _frame(panel, columns)
    assert _names(panel) == ["Alpha", "Bravo"]
    _keys(panel, "text:G")
    frame: str = _frame(panel, columns)

    assert "Wszystko 4 · Czytam 3 · Przeczytane 1 · Odłożone 0 · Porzucone 0 · Planowane 0" in frame
    assert _header(frame).split() == ["Tytuł", "MAL", "Ocena", "Rozdziały", "Tomy", "Start", "Typ"]
    assert _line(panel, "Kage").split()[-6:] == ["8.25", "–", "99/100", "9/10", "2015", "Manga"]
    assert _line(panel, "Tokei").split()[-6:] == ["8.25", "–", "7/?", "0/?", "2018", "Manhwa"]
    assert _line(panel, "Umi").split()[-3:] == ["–", "Light", "Novel"]
    assert "publikacja od 04.10.2015 · 💢 Drama" in frame
    _keys(panel, "text:g")
    assert _names(panel) == ["Alpha", "Bravo"]


@pytest.mark.parametrize(("columns", "hidden"), [(80, "typ Manga"), (60, "tomy 9/10")])
def test_manga_values_without_room_stand_in_the_description(panel: StateController, columns: int, hidden: str) -> None:
    long: str = "Kage no Monogatari to Shiroi Hon"
    owner: _Both = cast("_Both", panel._parent)
    owner.books.entries = (replace(_BOOKS[0], title=replace(_BOOKS[0].title, name=long)), *_BOOKS[1:])
    _keys(panel, "text:g")
    frame: str = _frame(panel, columns, 24)

    assert "Rozdziały" in _header(frame)
    assert _title_cells(frame) >= 28 or columns == 60
    assert hidden in " ".join(_under_the_table(frame))


@pytest.mark.parametrize(
    ("name", "key", "edit", "after", "said"),
    [
        ("Umi", "text:+", {"step": 1}, (MalStatus.CURRENT, 4, 1), "Umi · 4/100"),
        ("Umi", "text:-", {"step": -1}, (MalStatus.CURRENT, 2, 1), "Umi · 2/100"),
        (
            "Kage",
            "text:+",
            {"step": 1},
            (MalStatus.COMPLETED, 100, 10),
            "Kage · 100/100 · tomy 10/10 · Przeczytane · oceń cyfrą 1\u20130",
        ),
        (
            "Umi",
            "text:c",
            {"status": "completed"},
            (MalStatus.COMPLETED, 100, 10),
            "Umi · 100/100 · tomy 10/10 · Przeczytane · oceń cyfrą 1\u20130",
        ),
        ("Tokei", "text:c", {"status": "completed"}, (MalStatus.COMPLETED, 7, 0), "Tokei · Przeczytane"),
        ("Neko", "text:-", {"step": -1}, (MalStatus.CURRENT, 99, 2), "Neko · 99/100 · Czytam"),
        ("Umi", "text:8", {"score": 8}, (MalStatus.CURRENT, 3, 1), "Umi · ocena 8"),
    ],
)
def test_keys_change_chapters_of_the_manga_and_ctrl_z_takes_them_back(  # noqa: PLR0913, PLR0917
    panel: StateController,
    owner: _Both,
    name: str,
    key: str,
    edit: dict[str, object],
    after: tuple[MalStatus, int, int],
    said: str,
) -> None:
    before: tuple[object, ...] = owner.read(name)
    _on(panel, name)
    _keys(panel, key)

    assert owner.sent()[0][1]["kind"] == "manga"
    assert _edits(owner) == [edit]
    assert owner.read(name) == after
    assert _said(panel).startswith(said)
    _keys(panel, "undo")
    if name != "Neko":
        assert owner.read(name) == before
    assert owner.read(name)[0] is before[0]
    assert owner.entries == _ANIME


@pytest.mark.parametrize(
    ("name", "key", "said"),
    [
        ("Neko", "text:+", "Neko · wszystkie rozdziały przeczytane"),
        ("Neko", "text:c", "Neko · ma już Przeczytane"),
        ("Kuroi", "text:-", "Kuroi · nie ma przeczytanego rozdziału do odjęcia"),
    ],
)
def test_manga_keys_without_effect_answer_with_words_of_reading(
    panel: StateController, owner: _Both, name: str, key: str, said: str
) -> None:
    owner.books.entries = (*_BOOKS[:3], _book(4, "Neko", status=MalStatus.COMPLETED, progress=100, volumes=10, score=9))
    owner.books.entries = (*owner.books.entries, _book(5, "Kuroi"))
    _on(panel, name)
    _keys(panel, key)

    assert _said(panel).startswith(said)
    assert owner.sent() == []


@pytest.mark.parametrize(
    ("name", "keys", "shown", "edit"),
    [
        ("Umi", ("down", "down", "text:9"), ("Czytam", "brak", "9/100", "1/10"), {"progress": 9}),
        ("Umi", ("down", "down", "down", "right"), ("Czytam", "brak", "3/100", "2/10"), {"volumes": 2}),
        ("Umi", ("down", "down", "down", "text:5", "text:0"), ("Czytam", "brak", "3/100", "10/10"), {"volumes": 10}),
        (
            "Neko",
            ("down", "down", "down", "right"),
            ("Czytam", "9", "100/100", "3/10"),
            {"status": "current", "volumes": 3},
        ),
        (
            "Umi",
            ("right",),
            ("Przeczytane", "brak", "100/100", "10/10"),
            {"status": "completed", "progress": 100, "volumes": 10},
        ),
        ("Umi", ("right", "right"), ("Odłożone", "brak", "3/100", "1/10"), {"status": "on_hold"}),
        (
            "Umi",
            ("right", "down", "down", "down", "left"),
            ("Czytam", "brak", "100/100", "9/10"),
            {"status": "current", "progress": 100, "volumes": 9},
        ),
        ("Neko", ("down", "text:7"), ("Przeczytane", "7", "100/100", "2/10"), {"score": 7}),
    ],
)
def test_the_manga_form_has_chapters_and_volumes_and_saves_only_what_changed(  # noqa: PLR0913, PLR0917
    panel: StateController,
    owner: _Both,
    name: str,
    keys: tuple[str, ...],
    shown: tuple[str, ...],
    edit: dict[str, object],
) -> None:
    _on(panel, name)
    _keys(panel, "enter", *keys)
    assert tuple(_form(panel)) == ("Status", "Ocena", "Rozdziały", "Tomy")
    assert tuple(_form(panel).values()) == shown
    _keys(panel, "enter")

    assert _edits(owner) == [edit]
    assert panel._mal._form is None


def _pointed(frame: str) -> str:
    return next(line for line in frame.splitlines() if POINTER in line)


@pytest.mark.parametrize("columns", [80, 60, 50])
@pytest.mark.parametrize("rows", [8, 9, 10, 11, 12, 13, 14, 16, 18])
def test_the_chosen_row_of_the_form_stays_in_sight_in_a_low_window(
    panel: StateController, owner: _Both, columns: int, rows: int
) -> None:
    owner.books.entries = tuple(_book(number, f"Kage {number:02}", updated=number) for number in range(1, 26))
    _keys(panel, "text:g", "text:a", "enter", "right", "right", "right")
    for names in (("Czytam", "Status "), ("brak", "Ocena "), ("rozdziały",), ("tomy",)):
        assert any(name in _pointed(_frame(panel, columns, rows)) for name in names)
        _keys(panel, "enter")
        frame: str = _frame(panel, columns, rows)
        assert any(name in _pointed(frame) for name in names)
        assert "Zmienić 25 wpisów?" in frame
        assert len(frame.splitlines()) <= rows
        _keys(panel, "down")


def test_the_form_of_marked_manga_changes_each_of_them(panel: StateController, owner: _Both) -> None:
    _on(panel, "Kage")
    _keys(panel, "text:a", "enter")
    assert set(_form(panel).values()) == {"bez zmian"}
    _keys(panel, "down", "down", "down", "text:2", "enter")

    assert [owner.read(name) for name in ("Kage", "Tokei", "Umi", "Neko")] == [
        (MalStatus.CURRENT, 99, 2),
        (MalStatus.CURRENT, 7, 2),
        (MalStatus.CURRENT, 3, 2),
        (MalStatus.CURRENT, 100, 2),
    ]


def test_ctrl_z_brings_a_completed_manga_with_missing_volumes_back(panel: StateController, owner: _Both) -> None:
    _on(panel, "Neko")
    _keys(panel, "enter", "right", "enter")
    assert owner.read("Neko") == (MalStatus.ON_HOLD, 100, 2)
    _keys(panel, "undo")

    assert owner.read("Neko") == (MalStatus.COMPLETED, 100, 10)
    assert "MAL daje tu zawsze pełną liczbę" in _frame(panel)


def test_d_s_and_e_do_nothing_on_a_manga_and_stand_in_no_hint(
    panel: StateController, owner: _Both, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[object] = []
    monkeypatch.setattr(panel._mal, "_open_anime", opened.append)
    _on(panel, "Kage")
    before: str = _frame(panel)
    calls: int = len(owner.calls)
    for key in ("text:d", "text:s", "text:e", "text:D", "text:S", "text:E"):
        assert panel.handle_key(key) is StateResult.CONTINUE

    assert (opened, panel._tab, _frame(panel), len(owner.calls)) == ([], _Tab.LIST, before, calls)
    screens = [list_actions(MalKind.MANGA, listed=listed) for listed in (True, False)]
    screens += [found_actions(MalKind.MANGA, row) for row in (None, _BOOKS[0], _NEW)]
    actions: set[tuple[str, str]] = {action for screen in screens for action in screen.listed}
    assert not {"D", "S", "E"} & {key for key, _label in actions}
    assert actions >= WORDS[MalKind.MANGA].descriptions.keys()
    assert " · ".join(footer_segments(panel._actions())) == (
        "+ \u2212 rozdział · 1\u20130 ocena · C przeczytane · Enter edytuj · Space zaznacz"
        " · F filtr · T sortowanie · / szukaj · G anime · W kolumny · ? klawisze · Esc wróć"
    )


def test_each_kind_keeps_its_cursor_filter_order_and_search(
    monkeypatch: pytest.MonkeyPatch, panel: StateController, owner: _Both
) -> None:
    _keys(panel, "down", "text:g", "mal_filter:all", "text:t", "down", "enter", "down", "down", "text:g")
    assert (_names(panel)[panel._mal._view.cursor], panel._mal._view.order.value) == ("Bravo", "default")
    assert "Oglądam 2" in _frame(panel)
    _keys(panel, "text:g")
    view = panel._mal._view
    assert (_names(panel)[view.cursor], view.filter.value, view.order.value) == ("Tokei", "all", "title")
    _keys(panel, "right", "left")
    assert panel._mal._view.kind is MalKind.MANGA

    other: StateController = _panel(monkeypatch, owner)
    assert _names(other) == ["Alpha", "Bravo"]
    other.close()


def test_the_orders_of_manga_leave_the_season_out(panel: StateController) -> None:
    _keys(panel, "text:g")
    _keys(panel, "text:t")
    frame: str = _frame(panel)

    assert "Mangi \u203a Sortowanie" in frame
    assert [re.split("[●○] ", line)[1].strip() for line in frame.splitlines() if re.search("[●○] ", line)] == [
        "Domyślne",
        "Tytuł",
        "Ocena",
        "Średnia MAL",
        "Data startu",
        "Ile rozdziałów zostało",
        "Ostatnio zmienione",
    ]


def test_ctrl_z_takes_back_a_change_of_the_other_kind_without_touching_its_number_here(
    panel: StateController, owner: _Both
) -> None:
    _keys(panel, "text:+", "text:g", "undo")

    assert owner.sent()[-1][1]["kind"] == "anime"
    assert owner.listed("Alpha")[2] == 2
    assert owner.books.entries == _BOOKS
    assert _said(panel).startswith("Cofnięto: Alpha · 2/13")
    assert panel._mal._view.kind is MalKind.MANGA


def test_an_empty_filter_offers_n_which_finds_and_adds_a_manga(panel: StateController, owner: _Both) -> None:
    owner.books.entries = _BOOKS[3:]
    _keys(panel, "text:g")
    assert "Brak wpisów w tym filtrze · N dodaj tytuł · F następny filtr" in _frame(panel)
    _keys(panel, "text:n")
    assert "Szukaj mang w MyAnimeList" in _frame(panel)
    _keys(panel, "text:kuroi", "enter")
    frame: str = _frame(panel)
    assert "Szukanie mang w MyAnimeList · kuroi" in frame
    assert _header(frame).split() == ["Tytuł", "MAL", "Ocena", "Rozdziały", "Na", "liście", "Start", "Typ"]
    assert "One-shot" in frame
    _keys(panel, "text:g")
    assert _names(panel) == ["Kuroi Hon"]
    _keys(panel, "enter", *["left"] * 3, "enter")

    assert owner.sent()[-1][1]["kind"] == "manga"
    assert owner.read("Kuroi Hon") == (MalStatus.COMPLETED, 1, 1)
    assert _said(panel).startswith("Dodano Kuroi Hon · 1/1 · tomy 1/1 · Przeczytane")
    _keys(panel, "escape")
    assert _names(panel) == []
    _keys(panel, "mal_filter:completed")
    assert set(_names(panel)) == {"Neko", "Kuroi Hon"}


def test_r_and_the_first_visit_read_only_the_shown_kind(panel: StateController, owner: _Both) -> None:
    owner.books.read_at = None
    _keys(panel, "text:g")
    asked: list[Any] = [payload for kind, payload, _timeout in owner.calls if kind == "list_refresh"]
    assert asked == [{"kinds": ["manga"]}]
    _keys(panel, "text:g", "text:r")
    asked = [payload for kind, payload, _timeout in owner.calls if kind == "list_refresh"]
    assert asked[-1] == {"kinds": ["anime"]}


def test_a_click_on_the_other_kind_switches_to_it(panel: StateController) -> None:
    frame = panel.render(120, 32)
    lines: list[str] = frame.plain.splitlines()
    row: int = next(index for index, line in enumerate(lines) if "Anime · Mangi · Sortowanie" in line)

    assert click_at(frame, TextPoint(row, lines[row].index("Mangi"))) == Click(ClickKind.KEY, key="text:g")


def test_an_anime_and_a_manga_with_one_number_have_their_own_covers(tmp_path: Path, owner: _Both) -> None:
    fetched: list[str] = []

    def download(address: str) -> bytes | None:
        fetched.append(address)
        return _png()

    owner.entries = (_entry(1, "Alpha", picture_url="https://cdn.myanimelist.net/anime.jpg"),)
    owner.books.entries = (_book(1, "Kage", picture_url="https://cdn.myanimelist.net/manga.jpg"),)
    images: dict[MalKind, _Covers] = {kind: _Covers() for kind in MalKind}
    tab: MalListTab = MalListTab(
        cast("ResidentSession", owner),
        lambda: None,
        clock=lambda: _NOW,
        covers={
            kind: CoverStore(cast("CoverImages", images[kind]), partial(tmp_path.joinpath, kind.value))
            for kind in MalKind
        },
        download=download,
        run=_now,
    )
    tab.enter()
    tab.body(120, 32, None)
    assert [path.name for path in tmp_path.rglob("*.jpg")] == ["1.jpg"]
    tab.handle("text:g")
    assert tab.cover() is None
    tab.body(120, 32, None)
    tab.body(120, 32, None)

    assert fetched == ["https://cdn.myanimelist.net/anime.jpg", "https://cdn.myanimelist.net/manga.jpg"]
    assert sorted(path.parent.name for path in tmp_path.rglob("*.jpg")) == ["anime", "manga"]
    assert [set(images[kind].prepared) for kind in MalKind] == [{1}, {1}]
