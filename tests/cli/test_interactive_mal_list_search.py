from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Final, cast

import pytest
import test_subscription_draft as drafts
from prompt_toolkit.data_structures import Point
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from rich.text import Text
from test_interactive_mal_list import _NOW, _Covers, _entry, _frame, _names, _with_covers
from test_interactive_mal_list import _Owner as _ListOwner
from test_interactive_mal_list_edit import _click, _edits, _end_resident, _form, _hold, _Jobs, _refusal
from test_interactive_mal_list_links import _LISTED, _OUTSIDE, _on, _Owner, _said, _season
from test_interactive_mal_list_links import _build as _built

from anishift.application import (
    FranchiseEntry,
    ListRefusal,
    ListRow,
    MalKind,
    MalListed,
    MalStatus,
    TitleCandidate,
    TitleStatus,
)
from anishift.application.mal_list.types import ListConnection
from anishift.cli.interactive.anime import AnimeController, _Screen
from anishift.cli.interactive.native_image import NATIVE_IMAGE_ANCHOR, NativeImage
from anishift.cli.interactive.pointer import POINTER, Click, ClickKind, TextPoint, click_at
from anishift.cli.interactive.state import StateController, StateResult, _Tab, tab_key
from anishift.platform.local_control import ControlError, ControlErrorCode

pytestmark = pytest.mark.unit

_NEW: Final[ListRow] = replace(_entry(21, "Kuroi Tokei", parts=12), listed=None)
_FORM_KEYS: Final[str] = "↑↓ wybierz · ←→ zmień"


def _candidate(identifier: int, name: str, mal_id: int | None) -> TitleCandidate:
    return TitleCandidate(
        identifier, name, name, None, (), 2026, None, "TV", 3, TitleStatus.RELEASING, (), mal_id=mal_id
    )


@pytest.fixture
def owner() -> _Owner:
    made: _Owner = _Owner()
    made.titles = (_candidate(1, "Alpha", 11), _candidate(2, "Kuroi Tokei", 21), _candidate(3, "Lost Umi", None))
    made.mal.outside = (_NEW,)
    return made


@pytest.fixture
def moments(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    clock: list[float] = [100.0]
    monkeypatch.setattr("anishift.cli.interactive.mal_list.time.monotonic", lambda: clock[0])
    return clock


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch, owner: _Owner) -> Iterator[StateController]:
    controller: StateController = _built(monkeypatch, owner)
    _search(controller)
    try:
        yield controller
    finally:
        controller.close()


def _search(controller: StateController) -> None:
    controller._switch_tab(_Tab.ANIME)
    drafts._anime(controller).start_search()
    drafts._keys(controller, "text:kuroi", "enter")
    assert drafts._anime(controller)._screen in {_Screen.TITLES, _Screen.EPISODES}


def _press(controller: StateController, *keys: str) -> None:
    for key in keys:
        controller._mal._pressed = ("", 0.0)
        drafts._keys(controller, key)


def _at(controller: StateController, name: str) -> None:
    anime: AnimeController = drafts._anime(controller)
    _press(controller, "home")
    for _ in range([item.title for item in anime._view.items].index(name)):
        _press(controller, "down")


def _place(controller: StateController) -> tuple[object, ...]:
    anime: AnimeController = drafts._anime(controller)
    _frame(controller)
    return controller._tab, anime._screen, anime._view.items[anime._view.cursor].title, anime._query


def _cells(controller: StateController, name: str) -> list[str]:
    line: str = next(line for line in _frame(controller).splitlines() if f" {name} " in line)
    return line.split()[-5:-3]


def _asked(owner: _Owner) -> list[object]:
    return [payload for kind, payload, _timeout in owner.mal.calls if kind == "list_title"]


def test_n_on_a_listed_title_opens_its_entry_at_once_and_the_columns_show_the_saved_values(
    panel: StateController, owner: _Owner
) -> None:
    _at(panel, "Alpha")
    assert _cells(panel, "Alpha") == ["–", "0/4"]
    _press(panel, "text:n")
    assert tuple(_form(panel).values()) == ("Oglądam", "brak", "0/4")
    assert "Esc zapisz i wróć" in _frame(panel)
    assert _asked(owner) == []
    _press(panel, "down", "text:9", "down", "text:3", "escape")

    assert _place(panel) == (_Tab.ANIME, _Screen.TITLES, "Alpha", "kuroi")
    assert _edits(owner.mal) == [{"score": 9, "progress": 3}]
    assert _cells(panel, "Alpha") == ["9", "3/4"]
    assert "Alpha · 3/4 · ocena 9 · Ctrl+Z cofnij" in _frame(panel)


def test_n_on_a_title_outside_the_list_adds_it_only_after_the_form_is_saved(
    panel: StateController, owner: _Owner
) -> None:
    _at(panel, "Kuroi Tokei")
    assert _cells(panel, "Kuroi Tokei") == ["–", "–"]
    _press(panel, "text:N")
    assert tuple(_form(panel).values()) == ("Planowane", "brak", "0/12")
    assert "Enter dodaj na listę · Esc wróć bez dodania" in _frame(panel)
    _press(panel, "escape")
    assert owner.mal.sent() == []
    assert "Kuroi Tokei · nie dodano na listę" in _frame(panel)
    assert _place(panel) == (_Tab.ANIME, _Screen.TITLES, "Kuroi Tokei", "kuroi")

    _press(panel, "text:n", "down", "text:8", "enter")
    assert _edits(owner.mal) == [{"status": "planned", "score": 8}]
    assert owner.mal.listed("Kuroi Tokei") == (MalStatus.PLANNED, 8, 0)
    assert _cells(panel, "Kuroi Tokei") == ["8", "0/12"]
    assert "Dodano Kuroi Tokei · Planowane · ocena 8 · Ctrl+Z cofnij" in _frame(panel)
    assert _place(panel) == (_Tab.ANIME, _Screen.TITLES, "Kuroi Tokei", "kuroi")
    _press(panel, "up")
    assert "Ctrl+Z cofnij" not in _frame(panel)


def test_the_form_over_the_results_shows_the_cover_of_an_anime_while_the_list_shows_manga(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, tmp_path: Path
) -> None:
    picture: NativeImage = NativeImage(("",), (1.0,), 1.0, 19, 13, 13)
    monkeypatch.setattr(_Covers, "image", lambda self, mal_id: picture if mal_id == 11 else None)
    owner.mal.entries = tuple(
        replace(row, title=replace(row.title, picture_url="https://cdn.myanimelist.net/a.jpg"))
        for row in owner.mal.entries
    )
    controller: StateController = _built(monkeypatch, owner)
    _with_covers(controller, cast("_ListOwner", owner), tmp_path)
    controller._mal._switch_kind()
    _search(controller)
    _at(controller, "Alpha")
    _press(controller, "text:n")
    _frame(controller)

    assert NATIVE_IMAGE_ANCHOR in _frame(controller)
    assert controller.cover() is picture
    _press(controller, "escape")
    _frame(controller)
    assert controller.cover() is None
    controller.close()


def test_enter_adds_the_untouched_title_as_planned(panel: StateController, owner: _Owner) -> None:
    _at(panel, "Kuroi Tokei")
    _press(panel, "text:n", "enter")

    assert owner.mal.listed("Kuroi Tokei") == (MalStatus.PLANNED, 0, 0)
    assert "Dodano Kuroi Tokei · Planowane · Ctrl+Z cofnij" in _frame(panel)


def test_ctrl_z_on_the_results_takes_back_only_what_was_changed_there(panel: StateController, owner: _Owner) -> None:
    _at(panel, "Alpha")
    _press(panel, "text:n", "down", "text:9", "enter")
    _press(panel, "down", "text:n", "enter", "up")
    _press(panel, "undo")
    assert "Cofnięto dodanie: Kuroi Tokei" in _frame(panel)
    assert _cells(panel, "Kuroi Tokei") == ["–", "–"]
    assert all(row.title.mal_id != 21 for row in owner.mal.entries)
    _press(panel, "undo")
    assert "Cofnięto: Alpha · bez oceny" in _frame(panel)
    assert owner.mal.listed("Alpha")[1] == 0
    _press(panel, "undo")
    assert "Nie ma tu czego cofnąć" in _frame(panel)

    sent: int = len(owner.mal.sent())
    panel._switch_tab(_Tab.LIST)
    _on(panel, "Bravo")
    _press(panel, "text:7")
    panel._switch_tab(_Tab.ANIME)
    _press(panel, "undo")
    assert len(owner.mal.sent()) == sent + 1
    assert owner.mal.listed("Bravo")[1] == 7
    assert "cofn" not in _frame(panel).casefold()


def test_ctrl_z_takes_a_change_back_after_a_visit_on_another_tab_too(panel: StateController, owner: _Owner) -> None:
    _at(panel, "Alpha")
    _press(panel, "text:n", "down", "text:9", "enter")
    panel._switch_tab(_Tab.PROGRESS)
    panel._switch_tab(_Tab.ANIME)
    assert "Ctrl+Z cofnij" not in _frame(panel)
    _press(panel, "undo")

    assert owner.mal.listed("Alpha")[1] == 0
    assert "Cofnięto: Alpha" in _frame(panel)


def _click_tab(controller: StateController) -> None:
    controller.handle_key(tab_key(_Tab.SUBSCRIPTIONS))


_WAYS_OUT: Final[tuple[Callable[[StateController], object], ...]] = (
    _click_tab,
    lambda controller: controller.handle_key(tab_key(_Tab.LIST)),
    lambda controller: controller.show_library({}),
    StateController.show_processing,
    lambda controller: controller._show_subscription_list(None, ""),
    StateController.suspend,
)


@pytest.mark.parametrize("leave", [*_WAYS_OUT, StateController.close])
def test_every_way_out_saves_the_form_and_keeps_the_results(
    panel: StateController, owner: _Owner, leave: Callable[[StateController], object]
) -> None:
    _at(panel, "Alpha")
    _press(panel, "text:n", "down", "text:9")
    leave(panel)

    assert not panel._mal.editing
    assert _edits(owner.mal) == [{"score": 9}]
    panel._switch_tab(_Tab.ANIME)
    assert _place(panel) == (_Tab.ANIME, _Screen.TITLES, "Alpha", "kuroi")


@pytest.mark.parametrize("leave", _WAYS_OUT)
@pytest.mark.parametrize(("answer", "score"), [("enter", 9), ("escape", None)])
def test_a_change_from_mal_keeps_the_form_over_the_results_until_answered(
    panel: StateController, owner: _Owner, leave: Callable[[StateController], object], answer: str, score: int | None
) -> None:
    _at(panel, "Alpha")
    _press(panel, "text:n", "down", "text:9")
    owner.mal.phone("Alpha", progress=2)
    panel._mal.changed(owner.mal.revision)
    leave(panel)
    leave(panel)

    assert panel._tab == _Tab.ANIME
    assert owner.mal.sent() == []
    assert "Alpha · zmieniono na MAL, nic nie zapisano · zapisać to, co widać?" in _frame(panel)
    assert "Enter zapisz · Esc wyjdź bez zapisu" in _frame(panel)
    _press(panel, answer)
    assert _place(panel) == (_Tab.ANIME, _Screen.TITLES, "Alpha", "kuroi")
    assert owner.mal.listed("Alpha")[1:] == (score, 2)
    assert ("nic nie zapisano" in _frame(panel)) is (answer == "escape")


def test_a_title_added_on_the_phone_meanwhile_asks_before_it_is_changed(panel: StateController, owner: _Owner) -> None:
    _at(panel, "Kuroi Tokei")
    _press(panel, "text:n", "down", "text:8")
    owner.mal._store([replace(_NEW, listed=MalListed(MalStatus.CURRENT, 0, 4, updated_at=_NOW))])
    panel._mal.changed(owner.mal.revision)
    _press(panel, "escape")
    assert owner.mal.sent() == []
    assert tuple(_form(panel).values()) == ("Oglądam", "8", "4/12")
    _press(panel, "enter")

    assert owner.mal.listed("Kuroi Tokei") == (MalStatus.CURRENT, 8, 4)


@pytest.mark.parametrize(("answer", "score"), [("enter", 9), ("escape", None)])
def test_the_end_of_the_resident_keeps_the_unsaved_form_until_answered(
    panel: StateController, owner: _Owner, answer: str, score: int | None
) -> None:
    _at(panel, "Alpha")
    _press(panel, "text:n", "down", "text:9")
    _end_resident(panel)
    calls: int = len(owner.mal.calls)
    assert not panel.finished()
    assert "Proces w tle się zakończył · zmiana nie poszła · zapis uruchomi go ponownie" in _frame(panel)
    _press(panel, "up", tab_key(_Tab.LIST))
    assert not panel.finished()
    assert len(owner.mal.calls) == calls
    _press(panel, answer)

    assert panel.finished()
    assert owner.mal.listed("Alpha")[1] == score


def test_a_change_that_missed_the_resident_stays_under_the_results_until_a_key(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner
) -> None:
    jobs: _Jobs = _Jobs()
    panel: StateController = _built(monkeypatch, owner, jobs)
    _search(panel)
    jobs.finish()
    _at(panel, "Alpha")
    _press(panel, "text:n", "down", "text:9", "enter")
    _end_resident(panel)
    jobs.finish()
    assert not panel.finished()
    assert "Brak połączenia z procesem w tle · zmiana nie weszła" in _frame(panel)
    assert _cells(panel, "Alpha") == ["–", "0/4"]
    _press(panel, "text:c")

    assert panel.finished()
    assert owner.mal.sent() == []
    panel.close()


def test_a_refused_change_is_told_under_the_results(panel: StateController, owner: _Owner) -> None:
    _at(panel, "Alpha")
    owner.mal.failures["list_change_many"] = _refusal(ListRefusal.NOT_ON_LIST, 11)
    _press(panel, "text:n", "down", "text:9", "enter")

    assert "Zmiana nie weszła · Alpha · Tytułu nie ma już na liście" in _frame(panel)
    assert _cells(panel, "Alpha") == ["–", "0/4"]


def test_without_an_account_the_footer_leaves_n_out_and_the_key_says_where_to_sign_in(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner
) -> None:
    owner.mal.connection, owner.mal.read_at, owner.mal.entries = ListConnection.SIGNED_OUT, None, ()
    owner.mal.failures["list_title"] = _refusal(ListRefusal.SIGNED_OUT, 11)
    panel: StateController = _built(monkeypatch, owner)
    _search(panel)
    assert "N na listę" not in _frame(panel)
    _press(panel, "text:n")

    assert not panel._mal.editing
    assert "Alpha · Niezalogowany do MyAnimeList · zaloguj: U → Połączenia → MyAnimeList" in _frame(panel)
    panel.close()


def test_a_title_without_a_mal_number_says_so_in_one_sentence(panel: StateController, owner: _Owner) -> None:
    _at(panel, "Lost Umi")
    _press(panel, "text:n")

    assert "Lost Umi · Ten tytuł nie ma wspólnego numeru w MyAnimeList i AniList" in _frame(panel)
    assert not panel._mal.editing
    assert _asked(owner) == []


def test_a_title_that_mal_did_not_answer_for_can_be_tried_again(panel: StateController, owner: _Owner) -> None:
    owner.mal.failures["list_title"] = _refusal(ListRefusal.UNAVAILABLE, 21)
    _at(panel, "Kuroi Tokei")
    _press(panel, "text:n")
    assert "Kuroi Tokei · MyAnimeList nie odpowiada · spróbuj ponownie" in _frame(panel)
    owner.mal.failures.clear()
    _press(panel, "text:n")

    assert panel._mal.editing


def test_the_results_work_while_the_title_is_read_and_another_key_calls_the_form_off(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner
) -> None:
    jobs: _Jobs = _Jobs()
    panel: StateController = _built(monkeypatch, owner, jobs)
    _search(panel)
    jobs.finish()
    _at(panel, "Kuroi Tokei")
    _press(panel, "text:n")
    assert "Kuroi Tokei · Wczytuję tytuł z MyAnimeList…" in _frame(panel)
    _press(panel, "up")
    jobs.finish()
    assert not panel._mal.editing
    assert _place(panel)[2] == "Alpha"
    _press(panel, "down", "text:n")
    panel._switch_tab(_Tab.LIST)
    jobs.finish()
    assert not panel._mal.editing
    panel._switch_tab(_Tab.ANIME)
    _press(panel, "text:n")
    jobs.finish()
    assert panel._mal.editing
    panel.close()


@pytest.fixture
def alone(monkeypatch: pytest.MonkeyPatch, owner: _Owner) -> None:
    entry: Callable[[int], FranchiseEntry] = drafts._entry
    monkeypatch.setattr(drafts, "_entry", lambda number: replace(entry(number), english="Alpha", mal_id=11))
    owner.titles = (_candidate(1, "Alpha", 11),)


def _episodes(controller: StateController) -> tuple[object, ...]:
    anime: AnimeController = drafts._anime(controller)
    _frame(controller)
    return controller._shown_tab(), anime._screen, anime._view.cursor, frozenset(anime._episode_marks)


def _slow(monkeypatch: pytest.MonkeyPatch, owner: _Owner, jobs: _Jobs) -> StateController:
    panel: StateController = _built(monkeypatch, owner, jobs)
    _search(panel)
    jobs.finish()
    return panel


@pytest.mark.parametrize(
    "away",
    [
        lambda controller: _mouse(controller, "Alpha"),
        lambda controller: controller.select(0),
        lambda controller: _press(controller, "text:l"),
    ],
)
def test_a_click_or_a_key_of_the_whole_panel_calls_the_form_off_while_the_title_is_read(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, away: Callable[[StateController], object]
) -> None:
    jobs: _Jobs = _Jobs()
    panel: StateController = _slow(monkeypatch, owner, jobs)
    _at(panel, "Kuroi Tokei")
    _press(panel, "text:n")
    away(panel)
    jobs.finish()

    assert not panel._mal.editing
    assert "Wczytuję tytuł" not in _frame(panel)
    panel.close()


def test_a_click_leaves_the_message_of_a_saved_change(panel: StateController) -> None:
    _at(panel, "Kuroi Tokei")
    _press(panel, "text:n", "enter")
    _mouse(panel, "Alpha")

    assert "Dodano Kuroi Tokei" in _frame(panel)


def test_a_late_title_never_opens_its_form_after_the_tab_was_left(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner
) -> None:
    jobs: _Jobs = _Jobs()
    panel: StateController = _slow(monkeypatch, owner, jobs)
    _at(panel, "Alpha")
    _press(panel, "text:n", "down", "text:9", "enter")
    jobs.finish()
    _press(panel, "down", "text:n")
    late: list[Callable[[], None]] = list(jobs.waiting)
    jobs.waiting.clear()
    panel._switch_tab(_Tab.LIST)
    assert "Wczytuję tytuł" not in _frame(panel)
    panel._switch_tab(_Tab.ANIME)
    _press(panel, "undo")
    jobs.waiting.extend(late)
    jobs.finish()

    assert not panel._mal.editing
    assert "Cofnięto: Alpha" in _frame(panel)
    panel.close()


@pytest.mark.usefixtures("alone")
@pytest.mark.parametrize(
    "screen",
    [_Screen.QUERY, _Screen.BUSY, _Screen.PROBLEM, _Screen.CANDIDATES, _Screen.FILES, _Screen.DRAFT, None],
)
@pytest.mark.parametrize(("columns", "rows"), [(120, 32), (60, 16)])
def test_a_change_that_missed_the_resident_is_told_on_every_screen_of_anime(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, screen: _Screen | None, columns: int, rows: int
) -> None:
    jobs: _Jobs = _Jobs()
    panel: StateController = _slow(monkeypatch, owner, jobs)
    _press(panel, "text:n", "down", "text:9", "enter", "text:z")
    anime: AnimeController = drafts._anime(panel)
    assert anime._range == ""
    if screen is not None:
        anime._range = None
        anime._screen = screen
    _end_resident(panel)
    jobs.finish()

    assert not panel.finished()
    assert "Brak połączenia z procesem w tle · zmiana nie" in _frame(panel, columns, rows)
    _press(panel, "text:a")
    assert panel.finished()
    panel.close()


def test_an_older_resident_is_named_as_the_reason(panel: StateController, owner: _Owner) -> None:
    owner.mal.failures["list_title"] = ControlError("no", code=ControlErrorCode.UNKNOWN_COMMAND, answered=True)
    _at(panel, "Kuroi Tokei")
    _press(panel, "text:n")

    assert "Kuroi Tokei · Proces w tle jest starszy niż panel · uruchom go ponownie" in _frame(panel)


@pytest.mark.parametrize("hidden", [False, True])
def test_a_downloaded_title_found_on_the_lista_tab_starts_with_watching_too(
    panel: StateController, owner: _Owner, hidden: bool
) -> None:
    if hidden:
        owner.mal.entries = _LISTED
        owner.mal.outside = (_OUTSIDE, _NEW)
    panel._switch_tab(_Tab.LIST)
    panel._mal._reload()
    _press(panel, "text:n", "text:zulu", "enter", "enter")
    assert _form(panel)["Status"] == "Oglądam"
    _press(panel, "escape", "escape", "text:n", "text:kuroi", "enter", "enter")

    assert _form(panel)["Status"] == "Planowane"


def _from_search(controller: StateController) -> None:
    _press(controller, "text:/", "enter")


def _from_subscriptions(controller: StateController) -> None:
    controller._subscriptions = [drafts._row("a", "Alpha")]
    controller._switch_tab(_Tab.SUBSCRIPTIONS)
    _press(controller, "enter")


def _from_list(controller: StateController) -> None:
    controller._switch_tab(_Tab.LIST)
    _on(controller, "Alpha")
    _press(controller, "text:d", "text:a")


@pytest.mark.usefixtures("alone")
@pytest.mark.parametrize(
    ("open_episodes", "back"),
    [(_from_search, _Tab.ANIME), (_from_subscriptions, _Tab.SUBSCRIPTIONS), (_from_list, _Tab.LIST)],
)
def test_n_on_the_episodes_opens_their_entry_and_comes_back_to_the_same_place(
    panel: StateController, owner: _Owner, open_episodes: Callable[[StateController], None], back: _Tab
) -> None:
    open_episodes(panel)
    drafts._anime(panel)._episode_marks.clear()
    _press(panel, "home", "space", "down")
    before: tuple[object, ...] = _episodes(panel)
    assert before[1:] == (_Screen.EPISODES, 1, frozenset({1}))
    assert "N na listę" in _frame(panel)
    crumbs: tuple[str, ...] = panel.breadcrumb()
    _press(panel, "text:n")
    assert tuple(_form(panel).values()) == ("Oglądam", "brak", "0/4")
    assert panel._shown_tab() == before[0]
    assert (len(crumbs), panel.breadcrumb()) == (2, ())
    _press(panel, "down", "text:9", "escape")

    assert _episodes(panel) == before
    assert panel.breadcrumb() == crumbs
    assert "Alpha · ocena 9 · Ctrl+Z cofnij" in _frame(panel)
    _press(panel, "undo")
    assert owner.mal.listed("Alpha")[1] == 0
    assert _episodes(panel) == before
    _press(panel, "escape")
    assert panel._tab == back


@pytest.mark.usefixtures("alone")
@pytest.mark.parametrize("open_episodes", [_from_search, _from_subscriptions, _from_list])
def test_a_question_of_the_form_over_the_episodes_is_never_answered_by_a_click_on_the_shown_tab(
    panel: StateController, owner: _Owner, open_episodes: Callable[[StateController], None]
) -> None:
    open_episodes(panel)
    _press(panel, "text:n", "down", "text:9")
    owner.mal.phone("Alpha", progress=2)
    panel._mal.changed(owner.mal.revision)
    frame: Text = panel.render(120, 32)
    lines: list[str] = frame.plain.splitlines()
    row: int = next(index for index, line in enumerate(lines) if "Biblioteka" in line)
    name: str = ("Anime", "Lista", "Subskrypcje")[panel._shown_tab()]
    assert click_at(frame, TextPoint(row, lines[row].index(name))).kind is not ClickKind.CRUMB
    _press(panel, "escape")
    assert "zapisać to, co widać?" in _frame(panel)
    _press(panel, "enter")

    assert owner.mal.listed("Alpha")[1:] == (9, 2)
    assert drafts._anime(panel)._screen is _Screen.EPISODES


@pytest.mark.usefixtures("alone")
def test_ctrl_z_on_the_episodes_leaves_an_episode_marked_with_e_alone(panel: StateController, owner: _Owner) -> None:
    _from_subscriptions(panel)
    _press(panel, "text:n", "down", "text:9", "enter", "text:e")
    assert "Alpha · 1/4" in _frame(panel)
    _press(panel, "undo")

    assert "Nie ma tu czego cofnąć" in _frame(panel)
    assert owner.mal.listed("Alpha")[1:] == (9, 1)


@pytest.mark.usefixtures("alone")
def test_n_is_a_letter_in_the_search_and_in_the_range(panel: StateController, owner: _Owner) -> None:
    _press(panel, "text:/", "text:n")
    assert drafts._anime(panel)._query == "kuroin"
    assert not panel._mal.editing
    _press(panel, "enter", "text:z", "text:n")

    assert drafts._anime(panel)._range == "n"
    assert not panel._mal.editing
    assert _asked(owner) == []


@pytest.mark.parametrize("listed", [True, False])
def test_a_downloaded_title_outside_the_list_starts_with_watching_as_on_the_list(
    panel: StateController, owner: _Owner, listed: bool
) -> None:
    owner.titles = (_candidate(5, "Zulu", 14), _candidate(1, "Alpha", 11))
    if not listed:
        owner.mal.entries = _LISTED
        owner.mal.outside = (_OUTSIDE,)
        panel._mal._reload()
    _press(panel, "text:/", "enter")
    _at(panel, "Zulu")
    _press(panel, "text:n")
    assert tuple(_form(panel).values()) == ("Oglądam", "brak", "0/1")
    assert "Enter dodaj na listę · Esc wróć bez dodania" in _frame(panel)
    _press(panel, "enter")

    assert owner.mal.listed("Zulu") == (MalStatus.CURRENT, 0, 0)


def test_n_works_on_every_season_of_a_series(panel: StateController, owner: _Owner) -> None:
    owner.titles = (_candidate(1, "Slime", 99),)
    owner.extras = tuple(
        replace(drafts._entry(identifier), english=name, relation="SEQUEL", mal_id=mal_id)
        for identifier, name, mal_id in ((4, "Alpha", 11), (5, "Kuroi Tokei", 21), (6, "Bravo", 12))
    )
    _press(panel, "text:/", "enter")
    assert drafts._anime(panel)._screen is _Screen.ENTRIES
    assert "N na listę" in _frame(panel)
    _at(panel, "Kuroi Tokei")
    _press(panel, "text:n", "down", "text:6", "enter")
    assert _cells(panel, "Kuroi Tokei") == ["6", "0/12"]
    assert _place(panel) == (_Tab.ANIME, _Screen.ENTRIES, "Kuroi Tokei", "kuroi")
    _at(panel, "Bravo")
    _press(panel, "text:n")

    assert tuple(_form(panel).values()) == ("Oglądam", "brak", "2/12")


@pytest.mark.parametrize(("columns", "rows"), [(120, 32), (80, 24), (60, 16)])
def test_the_footer_the_form_and_the_message_fit_a_small_window(
    panel: StateController, columns: int, rows: int
) -> None:
    _at(panel, "Kuroi Tokei")
    results: str = _frame(panel, columns, rows)
    assert "N na listę" in results
    _press(panel, "text:n")
    form: str = _frame(panel, columns, rows)
    assert all(text in form for text in ("Kuroi Tokei", "Planowane", "0/12", _FORM_KEYS, "Enter dodaj na listę"))
    assert "Lost Umi" not in form
    _press(panel, "enter")
    saved: str = _frame(panel, columns, rows)
    assert "Dodano Kuroi Tokei · Planowane · Ctrl+Z cofnij" in saved

    for frame in (results, form, saved):
        lines: list[str] = frame.splitlines()
        assert len(lines) == rows - 1
        assert max(Text(line).cell_len for line in lines) <= columns


def _mouse(controller: StateController, text: str, columns: int = 120, rows: int = 32) -> Click | None:
    lines: list[str] = _frame(controller, columns, rows).splitlines()
    row: int = next(index for index, line in enumerate(lines) if text in line)
    point: Point = Point(Text(lines[row][: lines[row].index(text)]).cell_len, row)
    controller.mouse(MouseEvent(point, MouseEventType.MOUSE_DOWN, MouseButton.LEFT, frozenset()))
    return controller.mouse(MouseEvent(point, MouseEventType.MOUSE_UP, MouseButton.LEFT, frozenset()))


@pytest.mark.parametrize(("columns", "rows"), [(120, 32), (80, 24), (60, 16)])
def test_clicks_open_change_and_leave_the_form_and_take_the_change_back(
    panel: StateController, owner: _Owner, columns: int, rows: int
) -> None:
    _at(panel, "Alpha")
    click: Click | None = _mouse(panel, "N na listę", columns, rows)
    assert click is not None
    assert (click.kind, click.key) == (ClickKind.KEY, "text:n")
    _press(panel, click.key)
    assert _mouse(panel, "Status", columns, rows) is None
    _click(panel, "Ocena", "7")
    assert _form(panel)["Ocena"] == "7"
    frame: Text = panel.render(columns, rows)
    tabs: str = frame.plain.splitlines()[2]
    assert "Anime" in tabs
    _press(panel, "escape")
    undo: Click | None = _mouse(panel, "Ctrl+Z cofnij", columns, rows)
    assert undo is not None
    assert undo.key == "undo"
    _press(panel, undo.key)

    assert owner.mal.listed("Alpha")[1] == 0


def test_a_click_on_the_shown_tab_does_nothing_to_the_form(panel: StateController) -> None:
    _at(panel, "Alpha")
    _press(panel, "text:n")
    frame: Text = panel.render(120, 32)
    lines: list[str] = frame.plain.splitlines()
    row: int = next(index for index, line in enumerate(lines) if "Biblioteka" in line)

    assert click_at(frame, TextPoint(row, lines[row].index("Anime"))).kind is not ClickKind.TAB
    assert panel.select(0) is False
    panel.scroll(1)
    assert panel._mal.editing


@pytest.mark.parametrize("key", ["enter", "escape"])
def test_a_held_key_closes_the_form_and_never_reaches_the_results(
    panel: StateController, moments: list[float], key: str
) -> None:
    _at(panel, "Alpha")
    _press(panel, "text:n")
    _hold(panel, moments, key)
    assert _place(panel) == (_Tab.ANIME, _Screen.TITLES, "Alpha", "kuroi")
    _press(panel, "escape")

    assert drafts._anime(panel)._screen is _Screen.QUERY


def test_a_held_n_asks_once_and_a_held_ctrl_z_takes_back_one_change(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, moments: list[float]
) -> None:
    jobs: _Jobs = _Jobs()
    panel: StateController = _built(monkeypatch, owner, jobs)
    _search(panel)
    jobs.finish()
    _at(panel, "Kuroi Tokei")
    _hold(panel, moments, "text:n")
    jobs.finish()
    assert len(_asked(owner)) == 1
    _press(panel, "enter", "home", "text:n", "down", "text:9", "enter")
    jobs.finish()
    _hold(panel, moments, "undo")
    jobs.finish()

    assert "Przytrzymane Ctrl+Z cofa jedną zmianę" in _frame(panel)
    assert owner.mal.listed("Alpha")[1] == 0
    assert owner.mal.listed("Kuroi Tokei") == (MalStatus.PLANNED, 0, 0)
    panel.close()


def test_n_changes_anime_while_the_lista_tab_stands_on_manga(panel: StateController, owner: _Owner) -> None:
    panel._switch_tab(_Tab.LIST)
    _press(panel, "text:g")
    panel._switch_tab(_Tab.ANIME)
    _at(panel, "Alpha")
    _press(panel, "text:n", "down", "text:9", "enter")

    assert owner.mal.sent()[-1][1]["kind"] == "anime"
    assert _cells(panel, "Alpha") == ["9", "0/4"]
    assert panel._mal._view.kind is MalKind.MANGA


def test_a_change_of_the_account_closes_the_form_over_the_results_without_saving(
    panel: StateController, owner: _Owner
) -> None:
    owner.mal.account = 1
    _at(panel, "Alpha")
    _press(panel, "text:n", "down", "text:9")
    owner.mal.account = 2
    owner.mal.revision += 1
    panel._mal.changed(owner.mal.revision)

    assert not panel._mal.editing
    assert "Zmieniono konto MyAnimeList · formularz zamknięty, nic nie zapisano" in _frame(panel)
    assert owner.mal.sent() == []


def test_the_results_of_a_search_started_in_an_entry_of_the_lista_tab_come_back_too(
    panel: StateController, owner: _Owner
) -> None:
    _season(owner, 4)
    panel._switch_tab(_Tab.LIST)
    _on(panel, "Charlie")
    _press(panel, "text:d")
    assert drafts._anime(panel)._from_list == 1
    _press(panel, "text:/", "text:umi", "enter")
    query: str = drafts._anime(panel)._query
    _at(panel, "Kuroi Tokei")
    _press(panel, "text:n", "enter")

    assert _place(panel) == (_Tab.ANIME, _Screen.TITLES, "Kuroi Tokei", query)


def test_the_lista_tab_shows_the_change_and_keeps_its_own_messages(panel: StateController, owner: _Owner) -> None:
    _at(panel, "Kuroi Tokei")
    _press(panel, "text:n", "enter")
    panel._switch_tab(_Tab.LIST)
    panel.handle_key("mal_filter:planned")
    assert _names(panel) == ["Kuroi Tokei"]
    _press(panel, "text:8")
    assert _said(panel).startswith("Kuroi Tokei · ocena 8")
    panel._switch_tab(_Tab.ANIME)

    assert "ocena 8" not in _frame(panel)
    assert _cells(panel, "Kuroi Tokei") == ["8", "0/12"]


def test_other_keys_of_the_results_do_what_they_did(panel: StateController, owner: _Owner) -> None:
    _at(panel, "Alpha")
    _press(panel, "text:s")
    assert drafts._anime(panel)._screen is _Screen.DRAFT
    assert owner.mal.sent() == []
    _press(panel, "escape", "text:?")
    details: str = " ".join(" ".join(item.title for item in drafts._anime(panel)._view.items).split())
    assert "N na listę Otwiera status, ocenę i odcinki tytułu na liście MyAnimeList" in details
    assert "Ctrl+Z cofnij Cofa ostatnią zmianę listy MyAnimeList zrobioną tutaj klawiszem N" in details
    _press(panel, "text:n")
    assert not panel._mal.editing
    _press(panel, "text:?")
    assert panel.handle_key("escape") is StateResult.CONTINUE
    assert drafts._anime(panel)._screen is _Screen.QUERY


def test_a_connection_lost_while_the_title_is_read_is_told(panel: StateController, owner: _Owner) -> None:
    owner.mal.failures["list_title"] = ControlError("gone", code=ControlErrorCode.REFUSED)
    _at(panel, "Kuroi Tokei")
    _press(panel, "text:n")

    assert "Kuroi Tokei · Brak połączenia z procesem w tle" in _frame(panel)
    assert f"{POINTER} 2026" in _frame(panel)


def test_the_list_state_of_the_title_on_mal_wins_over_an_older_copy(panel: StateController, owner: _Owner) -> None:
    owner.mal.outside = (replace(_NEW, listed=MalListed(MalStatus.ON_HOLD, 6, 5, updated_at=_NOW)),)
    _at(panel, "Kuroi Tokei")
    _press(panel, "text:n")

    assert tuple(_form(panel).values()) == ("Odłożone", "6", "5/12")
    assert cast("Mapping[int, ListRow]", panel._mal.known())[21].listed is not None
    assert [row.title.mal_id for row in _LISTED] == [11, 12, 13]
