from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast

import pytest
from conftest import HANG_GUARD_S

from anishift.application import LibrarySet
from anishift.cli.interactive import state as state_module
from anishift.cli.interactive import state_library
from anishift.cli.interactive.anime_state import AnimeRow, AnimeScreen, AnimeSnapshot
from anishift.cli.interactive.anime_view import render_anime
from anishift.cli.interactive.pointer import CRUMB_SEPARATOR
from anishift.cli.interactive.state import StateController
from anishift.cli.resident import ResidentSession

_POINTER: str = "\N{HEAVY RIGHT-POINTING ANGLE QUOTATION MARK ORNAMENT}"
_BLUE_BOX: str = "Blue.Box.S02E01.Deja.Vu.1080p.NF.WEB-DL.MULTi.DDP5.1.H.264.MSubs-ToonsHub"
_JUDAS: str = "[Judas] Ao no Hako - S02E02"
_LONG: str = (
    "Magic.Repo.Man.Dumped.by.My.Party.Ill.Cash.In.With.a.Cute.Support.Fairy.to.Become.the.Strongest"
    ".S01E01.1080p.CR.WEB-DL.AAC2.0.H.264-VARYG"
)
_LONG_TITLE: str = "Magic Repo Man Dumped by My Party Ill Cash In With a Cute Support Fairy to Become the Strongest"


@pytest.fixture
def library(monkeypatch: pytest.MonkeyPatch) -> Iterator[StateController]:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", SimpleNamespace()), lambda: None)
    controller._tab = state_module._Tab.FILES
    controller._connected = True
    controller._notice = ""
    controller._episode_info = {200: {}}
    try:
        yield controller
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def _rows(*names: str) -> list[dict[str, object]]:
    return [{"set_id": f"set-{index}", "name": name} for index, name in enumerate(names)]


def _line(frame: str, text: str) -> str:
    lines: list[str] = [line for line in frame.splitlines() if text in line]
    assert len(lines) == 1, text
    return lines[0]


def _keyed(set_id: str, name: str, episode: int, *, anilist_id: int = 200) -> dict[str, object]:
    return {
        "set_id": set_id,
        "name": name,
        "series": "Blue Box",
        "season": 2,
        "episode": episode,
        "anilist_id": anilist_id,
        "entry_title": "Blue Box Season 2",
        "title_source": "key",
    }


@pytest.mark.unit
def test_library_rows_sort_by_title_then_season_then_episode_with_the_film_last() -> None:
    snapshot: Mapping[str, object] = {
        "library": _rows(
            "[Grp] Show - 10 [1080p]",
            "[Grp] Show S2 - 01 [1080p]",
            "[Grp] Show [BD 1080p]",
            "[Grp] Show - 2 [1080p]",
            "zeta_notes",
            "[Grp] Abc 10 - 01 [1080p]",
            "[Grp] Abc 9 - 01 [1080p]",
            "[Grp] Hell's Paradise - 01 [1080p]",
            "[Grp] Gachiakuta - 01 [1080p]",
        )
    }

    order: list[object] = [row["name"] for row in state_library.library_rows(snapshot)]

    assert order == [
        "[Grp] Abc 9 - 01 [1080p]",
        "[Grp] Abc 10 - 01 [1080p]",
        "[Grp] Gachiakuta - 01 [1080p]",
        "[Grp] Hell's Paradise - 01 [1080p]",
        "[Grp] Show - 2 [1080p]",
        "[Grp] Show - 10 [1080p]",
        "[Grp] Show S2 - 01 [1080p]",
        "[Grp] Show [BD 1080p]",
        "zeta_notes",
    ]


@pytest.mark.unit
@pytest.mark.parametrize("columns", [50, 80, 120])
def test_titles_fit_at_50_80_and_120_columns(library: StateController, columns: int) -> None:
    library._snapshot = {"library": _rows(_BLUE_BOX, _LONG, "moj_film_wakacje", _JUDAS)}

    frame: str = library.render(columns, 24).plain

    header: str = _line(frame, "Stan")
    assert header.index("Tytuł") < header.index("Stan")
    assert all(len(line) <= columns for line in frame.splitlines())
    for title, count in (("Blue Box", "1"), ("Magic Repo", "1"), ("Nie rozpoznano", "1"), ("Ao no Hako", "1")):
        row: str = _line(frame, title)
        assert "z nazwy" in row or "Gotowe" in row
        assert count in row
    assert (
        frame.index("Ao no Hako") < frame.index("Blue Box") < frame.index("Magic Repo") < frame.index("Nie rozpoznano")
    )
    assert ("…" in _line(frame, "Magic Repo")) is (columns < 120)


@pytest.mark.unit
def test_episode_view_has_number_title_air_and_state_columns(library: StateController) -> None:
    library._snapshot = {"library": [_keyed("e2", _JUDAS, 2), _keyed("e1", _BLUE_BOX, 1)]}
    library._episode_info = {200: {1: ("Deja Vu", datetime(2026, 4, 1, 12, tzinfo=UTC)), 2: ("Second", None)}}
    library.handle_key("enter")

    frame: str = library.render(100, 30).plain

    header: str = _line(frame, "Emisja")
    assert [header.index(label) for label in ("Nr", "Tytuł", "Emisja", "Stan")] == sorted(
        header.index(label) for label in ("Nr", "Tytuł", "Emisja", "Stan")
    )
    first: str = _line(frame, "S02E01")
    assert first.index("Deja Vu") == header.index("Tytuł")
    assert first.index("01.04.2026") == header.index("Emisja")
    assert first.index("Gotowe") == header.index("Stan")
    assert frame.index("S02E01") < frame.index("S02E02")
    assert f"Biblioteka{CRUMB_SEPARATOR}Blue Box" in frame


@pytest.mark.unit
def test_missing_episode_data_shows_a_dash(library: StateController) -> None:
    library._snapshot = {"library": [_keyed("e1", _BLUE_BOX, 1)]}
    library.handle_key("enter")

    row: AnimeRow = state_library.episode_row(library._episodes()[0], {})

    assert (row.title, row.date, row.number) == ("—", "—", "S02E01")


@pytest.mark.unit
def test_a_hand_added_episode_shows_its_set_name_as_the_title() -> None:
    row: AnimeRow = state_library.episode_row({"set_id": "set", "name": _JUDAS}, {})

    assert (row.number, row.title, row.date, row.status) == ("S02E02", _JUDAS, "—", "Gotowe")


@pytest.mark.unit
def test_a_problem_set_shows_its_reason_in_the_state_column() -> None:
    row: AnimeRow = state_library.episode_row(
        {"set_id": "set", "name": _JUDAS, "available": False, "problem": "library_result_missing"}, {}
    )

    assert row.status == row.detail == "Brakuje potwierdzonego głównego wyniku"


@pytest.mark.unit
def test_library_breadcrumb_names_the_set_by_title_and_episode(library: StateController) -> None:
    library._details = LibrarySet("set", "group", _BLUE_BOX, None, f"ready/{_BLUE_BOX}.mkv", (), True, None)

    frame: str = library.render(120, 40).plain

    assert library.breadcrumb() == ("Biblioteka", "Blue Box S02E01")
    assert f"Biblioteka{CRUMB_SEPARATOR}Blue Box S02E01" in frame


@pytest.mark.unit
def test_details_breadcrumb_names_the_open_title_and_the_episode(library: StateController) -> None:
    library._snapshot = {"library": [_keyed("e2", _JUDAS, 2)]}
    library.handle_key("enter")
    library._details = LibrarySet(
        "e2", "group", _JUDAS, None, f"ready/{_JUDAS}.mkv", (), True, series="Blue Box", season=2, episode=2
    )

    assert library.breadcrumb() == ("Biblioteka", "Blue Box Season 2", "S02E02")


@pytest.mark.unit
def test_library_names_downloads_of_one_entry_after_the_owner_entry_whatever_their_files() -> None:
    snapshot: Mapping[str, object] = {"library": [_keyed("judas", _JUDAS, 2), _keyed("toonshub", _BLUE_BOX, 1)]}

    titles: list[state_library.LibraryTitle] = state_library.library_titles(snapshot)

    assert [state_library.title_row(item) for item in titles] == [
        AnimeRow("entry:200", "Blue Box Season 2", number="2", status="Gotowe")
    ]
    assert [state_library.library_row_id(item) for item in titles[0].sets] == ["toonshub", "judas"]


@pytest.mark.unit
def test_library_names_a_series_without_a_known_episode_and_keeps_the_file_episode() -> None:
    row: AnimeRow = state_library.episode_row(
        {"set_id": "set", "name": "[Judas] Tensei Shitara Slime Datta Ken - S04E01", "series": "Slime", "season": None},
        {},
    )

    assert row.number == "S04E01"


@pytest.mark.unit
def test_library_refresh_keeps_the_selected_title_after_the_order_changes(library: StateController) -> None:
    library._snapshot = {"library": _rows("[Grp] Show - 02 [1080p]", "[Grp] Zeta - 10 [1080p]")}
    library.handle_key("down")
    payload: dict[str, object] = {
        "library": [*_rows("[Grp] Show - 02 [1080p]", "[Grp] Zeta - 10 [1080p]"), *_rows("[Grp] Abc - 05 [1080p]")]
    }

    library._preserve_library_selection(payload)
    library._snapshot = payload

    assert library._titles()[library._selected].title == "Zeta"
    assert _POINTER in _line(library.render(80, 24).plain, "Zeta")


@pytest.mark.unit
def test_a_narrow_library_lists_titles_with_their_episode_counts(library: StateController) -> None:
    library._snapshot = {
        "library": _rows(_BLUE_BOX, _JUDAS),
        "relocations": [{"group_id": "group-1a2b", "name": f"{_BLUE_BOX}.mkv", "problem": "failed"}],
    }

    frame: str = library.render(40, 12).plain

    assert "Ao no Hako · 1" in _line(frame, _POINTER)
    assert "przenoszenie" not in frame
    assert "Powiększ" not in frame
    assert "Stan" not in frame


def _fill(panel: StateController, tab: int, count: int) -> None:
    panel._tab = tab
    panel._snapshot = {
        "auto_enabled": True,
        "library": _rows(*(f"[Grp] Show {index:02} - 01 [1080p]" for index in range(count))),
        "relocations": [{"group_id": "group-1a2b", "name": f"{_BLUE_BOX}.mkv", "problem": "failed"}],
    }
    panel._subscriptions = [
        {"subscription_id": f"sub-{index}", "title": f"Show {index:02}", "episode_count": 12, "aired": 3, "ready": 1}
        for index in range(count)
    ]


def _regions(lines: list[str]) -> tuple[int, int, int]:
    tabs: int = next(index for index, line in enumerate(lines) if "Biblioteka" in line and "Anime" in line)
    header: int = next(index for index, line in enumerate(lines) if line.strip().startswith("Tytuł"))
    keys: int = next(index for index, line in enumerate(lines) if "Esc wróć" in line)
    return tabs, header, keys


@pytest.mark.unit
@pytest.mark.parametrize("tab", [state_module._Tab.FILES, state_module._Tab.SUBSCRIPTIONS])
@pytest.mark.parametrize(("columns", "rows"), [(80, 24), (100, 30), (120, 40)])
def test_an_overflowing_table_fills_every_row_between_the_tabs_and_the_keys(
    library: StateController, tab: int, columns: int, rows: int
) -> None:
    _fill(library, tab, 40)

    lines: list[str] = library.render(columns, rows).plain.splitlines()

    tabs, header, keys = _regions(lines)
    data: list[str] = lines[header + 1 : keys - 1]
    assert header == tabs + 2
    assert not any(line.strip() for line in lines[tabs + 1 : header])
    assert not lines[keys - 1].strip()
    assert all("Show" in line for line in data)
    assert len(data) == library._page == len(lines) - header - 4
    assert keys == len(lines) - 2
    assert len(lines) == rows - 1
    assert lines[-1].strip() == "Automat: bezczynny · O wyłącz"
    assert "przenoszenie" not in "\n".join(lines)


@pytest.mark.unit
@pytest.mark.parametrize("tab", [state_module._Tab.FILES, state_module._Tab.SUBSCRIPTIONS])
def test_a_table_that_fits_stays_centered_between_the_tabs_and_the_keys(library: StateController, tab: int) -> None:
    _fill(library, tab, 5)

    lines: list[str] = library.render(100, 30).plain.splitlines()

    tabs, header, keys = _regions(lines)
    above: int = header - tabs - 1
    below: int = keys - header - 6
    assert [line for line in lines[header + 1 : header + 6] if "Show" in line] == lines[header + 1 : header + 6]
    assert min(above, below) > 2
    assert abs(above - below) <= 2
    assert lines[-1].strip() == "Automat: bezczynny · O wyłącz"


@pytest.mark.unit
def test_short_library_titles_keep_the_table_narrow_and_centered(library: StateController) -> None:
    library._snapshot = {"library": _rows("[Grp] Show - 01 [1080p]", "[Grp] Other Show - 02 [1080p]")}

    header: str = _line(library.render(100, 30).plain, "Stan")

    left: int = header.index("Tytuł") - 2
    right: int = 100 - header.index("Stan") - len("z nazwy")
    assert abs(left - right) <= 1
    assert left > 20


def _margins(header: str, first: str, last: str, last_width: int) -> tuple[int, int]:
    return header.index(first) - 2, 100 - header.index(last) - last_width


def _drawn_margins(frame: str, columns: int) -> tuple[int, int]:
    lines: list[str] = frame.splitlines()
    _tabs, header, keys = _regions(lines)
    table: list[str] = [line for line in lines[header : keys - 1] if line.strip()]
    return min(len(line) - len(line.lstrip()) for line in table), columns - max(len(line.rstrip()) for line in table)


@pytest.mark.unit
def test_a_subscription_table_of_long_titles_has_equal_drawn_margins(library: StateController) -> None:
    library._tab = state_module._Tab.SUBSCRIPTIONS
    library._snapshot = {"auto_enabled": True}
    due: str = datetime(2026, 11, 20, tzinfo=UTC).isoformat()
    library._subscriptions = [
        {
            "subscription_id": f"sub-{index}",
            "title": f"{_LONG_TITLE} {index:02}",
            "episode_count": 24,
            "aired": 22,
            "ready": 21,
            "due_at": due,
            "due_number": 22,
            "due_state": "polish",
        }
        for index in range(23)
    ]

    left, right = _drawn_margins(library.render(151, 40).plain, 151)

    assert abs(left - right) <= 1


@pytest.mark.unit
@pytest.mark.parametrize("tab", [state_module._Tab.FILES, state_module._Tab.SUBSCRIPTIONS])
def test_the_table_narrows_and_stays_centered_when_the_longest_name_scrolls_away(
    library: StateController, tab: int
) -> None:
    _fill(library, tab, 30)
    library._snapshot = {"library": _rows(_LONG, *(f"[Grp] Show {index:02} - 01 [1080p]" for index in range(30)))}
    library._subscriptions = [
        {"subscription_id": "sub-long", "title": _LONG_TITLE, "episode_count": 12, "aired": 3, "ready": 1},
        *library._subscriptions,
    ]
    first: str = library.render(100, 30).plain
    library.handle_key("end")
    scrolled: str = library.render(100, 30).plain

    wide_left, wide_right = _drawn_margins(first, 100)
    left, right = _drawn_margins(scrolled, 100)
    assert "Magic Repo" in _line(first, _POINTER)
    assert "…" in _line(first, _POINTER)
    assert "Magic Repo" not in scrolled
    assert wide_left <= 2
    assert abs(wide_left - wide_right) <= 1
    assert left > 20
    assert abs(left - right) <= 1


@pytest.mark.unit
def test_search_results_narrow_and_stay_centered_when_the_longest_title_scrolls_away() -> None:
    items: tuple[AnimeRow, ...] = (
        AnimeRow("long", _LONG_TITLE, date="2026", kind="TV"),
        *(AnimeRow(str(index), f"Show {index:02}", date="2026", kind="TV") for index in range(30)),
    )

    first: str = render_anime(AnimeSnapshot(AnimeScreen.TITLES, "Anime", items), 100, 30, 0).text.plain
    scrolled: str = render_anime(
        AnimeSnapshot(AnimeScreen.TITLES, "Anime", items, cursor=30, offset=20), 100, 30, 0
    ).text.plain

    wide_left, wide_right = _margins(_line(first, "Status"), "Premiera", "Status", len("Status"))
    left, right = _margins(_line(scrolled, "Status"), "Premiera", "Status", len("Status"))
    assert "Magic Repo" in first
    assert "Magic Repo" not in scrolled
    assert wide_left <= 2
    assert abs(wide_left - wide_right) <= 1
    assert left > 20
    assert abs(left - right) <= 1
