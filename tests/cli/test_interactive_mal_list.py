from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Final, cast

import httpx
import pytest
from PIL import Image
from rich.text import Text

from anishift.application import AppService, encode_view
from anishift.application.mal_list import ListCommands, MalList
from anishift.application.mal_list.types import KindStatus, ListConnection, ListPage, ListRow, ListStatus
from anishift.cli.interactive import mal_list as module
from anishift.cli.interactive import state as state_module
from anishift.cli.interactive.covers import CoverImages
from anishift.cli.interactive.mal_list import MalAccount, MalListTab, download_cover
from anishift.cli.interactive.mal_list_view import ListFilter, ListModel, ListOrder, ListPainted, render_list
from anishift.cli.interactive.native_image import NativeImage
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
    mean: float | None = None,
    updated: int = 0,
    media_type: str | None = "tv",
    other_names: tuple[str, ...] = (),
    genres: tuple[str, ...] = (),
    picture_url: str | None = None,
) -> ListRow:
    title: MalTitle = MalTitle(
        MalKind.ANIME,
        mal_id,
        name,
        other_names=other_names,
        media_type=media_type,
        parts=parts,
        mean=mean,
        genres=genres,
        season=season,
        start_date=start_date,
        picture_url=picture_url,
    )
    listed: MalListed = MalListed(
        status, score, progress, updated_at=None if not updated else _NOW - timedelta(days=updated)
    )
    return ListRow(title, listed)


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
            page: ListPage = ListPage(MalKind.ANIME, self.revision, self.read_at, False, self.entries)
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
        controller._thread.join(5)


def _frame(controller: StateController, columns: int = 120, rows: int = 32) -> str:
    return controller.render(columns, rows).plain


def _names(controller: StateController) -> list[str]:
    return [row.title.name for row in controller._mal._shown]


def _keys(controller: StateController, *keys: str) -> None:
    for key in keys:
        controller.handle_key(key)


def test_the_tab_stands_between_anime_and_subscriptions_and_opens_on_watching(panel: StateController) -> None:
    frame: str = _frame(panel)

    assert "Anime · Lista · Subskrypcje · Przetwarzanie · Biblioteka" in frame
    assert "Wszystko 7 · Oglądam 3 · Obejrzane 1 · Odłożone 1 · Porzucone 1 · Planowane 1" in frame
    assert "Sortowanie: ostatnio zmienione" in frame
    assert _names(panel) == ["Alpha", "Charlie", "Delta"]
    assert "MAL" in frame
    assert "Odcinki" in frame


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
        seen.append(panel._mal._filter)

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
        (ListOrder.UPDATED, "ostatnio zmienione", ["Alpha", "Charlie", "Delta"]),
        (ListOrder.TITLE, "tytuł", ["Alpha", "Charlie", "Delta"]),
        (ListOrder.SCORE, "ocena", ["Alpha", "Delta", "Charlie"]),
        (ListOrder.AIRED, "data emisji", ["Alpha", "Delta", "Charlie"]),
        (ListOrder.SEASON, "sezon", ["Alpha", "Delta", "Charlie"]),
        (ListOrder.REMAINING, "ile odcinków zostało", ["Delta", "Alpha", "Charlie"]),
    ],
)
def test_t_orders_the_entries_and_names_the_order(
    panel: StateController, order: ListOrder, label: str, names: list[str]
) -> None:
    for _ in range(list(ListOrder).index(order)):
        panel.handle_key("text:t")

    assert _names(panel) == names
    assert f"Sortowanie: {label}" in _frame(panel)


def test_missing_values_leave_a_placeholder_in_an_aligned_row(panel: StateController) -> None:
    lines: list[str] = _frame(panel).splitlines()
    row: str = next(line for line in lines if "Charlie" in line)

    assert "1 / ?" in row
    assert row.count("–") == 4
    assert Text(row).cell_len <= 120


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
    assert any("5 / 12" in line for line in lines)


@pytest.mark.parametrize(
    ("columns", "shown", "hidden"),
    [
        (120, ("MAL", "Ty", "Odcinki", "Sezon", "Typ"), ()),
        (50, ("MAL", "Ty", "Odcinki"), ("Sezon", "Typ")),
    ],
)
def test_narrow_terminals_drop_the_least_important_columns_first(
    panel: StateController, owner: _Owner, columns: int, shown: tuple[str, ...], hidden: tuple[str, ...]
) -> None:
    owner.entries = (_entry(1, "Shiroi Kage no Monogatari", season=MalSeason(2025, "summer"), updated=1),)
    panel._mal.changed()
    header: str = next(line for line in _frame(panel, columns).splitlines() if "Odcinki" in line and "·" not in line)

    assert all(label in header for label in shown)
    assert all(label not in header for label in hidden)


def test_an_80_column_terminal_keeps_every_filter_on_one_line(panel: StateController) -> None:
    frame: str = _frame(panel, 80, 24)

    assert "Oglądam 3" in frame
    assert "Planowane" in frame
    assert len(frame.splitlines()) <= 24
    assert all(Text(line).cell_len <= 80 for line in frame.splitlines())


@pytest.mark.parametrize(("columns", "rows"), [(80, 24), (120, 32)])
def test_a_list_longer_than_the_screen_keeps_its_filters_and_order_above_the_table(
    panel: StateController, owner: _Owner, columns: int, rows: int
) -> None:
    owner.entries = tuple(_entry(number, f"Title {number:03}", updated=number) for number in range(1, 101))
    panel._mal.changed()

    frame: str = _frame(panel, columns, rows)

    assert "Oglądam 100" in frame
    assert "Sortowanie: ostatnio zmienione" in frame
    assert "Odcinki" in frame


def test_genres_of_the_cursor_row_stand_under_the_table(panel: StateController) -> None:
    _keys(panel, "down", "down")

    assert "Mystery, Romance" in _frame(panel)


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

    assert "ANISHIFT_MAL_CLIENT_ID" in tab.body(120, 30, None).plain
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


def test_search_finds_a_japanese_name(panel: StateController) -> None:
    _keys(panel, "text:/", "text:青い", "enter")

    assert _names(panel) == ["Delta"]


def test_escape_in_the_search_field_keeps_the_previous_query_and_then_clears_it(panel: StateController) -> None:
    _keys(panel, "text:/", "text:delta", "enter", "text:/", "text:x", "escape")
    assert _names(panel) == ["Delta"]

    assert panel.handle_key("escape") is StateResult.CONTINUE
    assert _names(panel) == ["Alpha", "Charlie", "Delta"]
    assert panel.handle_key("escape") is StateResult.HOME


def test_letters_typed_into_the_search_field_never_act_as_keys(panel: StateController, owner: _Owner) -> None:
    _keys(panel, "text:/", "text:f", "text:t", "text:r", "text:o")

    assert panel._mal._filter is ListFilter.CURRENT
    assert panel._mal._order is ListOrder.UPDATED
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
    assert panel._mal._cursor == 2


@pytest.mark.parametrize(
    ("fragment", "key"),
    [("Obejrzane", "mal_filter:completed"), ("Sortowanie", "text:t"), ("F filtr", "text:f")],
)
def test_filters_order_and_footer_hints_answer_the_mouse(panel: StateController, fragment: str, key: str) -> None:
    click: Click = _click(panel, fragment)

    assert (click.kind, click.key) == (ClickKind.KEY, key)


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
    assert panel._mal._cursor == 0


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
        return (0,) * 6

    def spy(model: ListModel, columns: int, rows: int, now: float) -> ListPainted:
        painted: ListPainted = render_list(model, columns, rows, now)
        built.append(painted.visible)
        return painted

    monkeypatch.setattr("anishift.cli.interactive.mal_list.column_widths", measure)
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

    def box(self) -> tuple[int, int]:
        return (19, 13)

    def image(self, mal_id: int) -> NativeImage | None:
        del mal_id
        return None

    def prepare(self, mal_ids: Iterable[int]) -> None:
        self.prepared.extend(mal_ids)


def test_covers_are_fetched_only_around_the_cursor_and_once(tmp_path: Path) -> None:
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
        covers=cast("CoverImages", covers),
        covers_directory=lambda: tmp_path,
        download=download,
        run=_now,
    )
    tab.enter()
    tab.body(120, 32, None)
    tab.body(120, 32, None)

    assert len(fetched) == 4
    assert sorted(path.name for path in tmp_path.glob("*.jpg")) == ["1.jpg", "3.jpg", "4.jpg"]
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
        covers=cast("CoverImages", _Covers()),
        covers_directory=lambda: tmp_path,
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

    assert "Delta" in tab.body(120, 32, None).plain
    assert "Alpha" not in tab.body(120, 32, None).plain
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
        covers=cast("CoverImages", _Covers()),
        covers_directory=lambda: tmp_path,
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
    assert "ANISHIFT_MAL_CLIENT_ID" in said[-1][0]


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
        return SimpleNamespace(mal_client_id="id", openai_compatible_base_url="")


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
    assert [item.label for item in panel._items][:3] == ["Stan", "Zaloguj (otwórz przeglądarkę)", "Wyloguj"]

    panel.handle_key("down")
    panel.handle_key("enter")
    assert "list_login" in owner.kinds()
    assert panel._items[0].current == "zalogowany"

    panel.handle_key("escape")

    assert panel._items[panel._selected].label == "MyAnimeList"


def test_leaving_the_tab_stops_reading_changes(panel: StateController, owner: _Owner) -> None:
    panel.handle_key("right")
    assert panel._tab == state_module._Tab.SUBSCRIPTIONS
    count: int = len(owner.calls)

    panel._mal.changed()

    assert len(owner.calls) == count
