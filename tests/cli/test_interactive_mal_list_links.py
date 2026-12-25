from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Final, cast

import pytest
import test_subscription_draft as drafts
from conftest import HANG_GUARD_S
from test_interactive_mal_list import _NOW, _entry, _frame, _names, _now, _sort, _under_the_table
from test_interactive_mal_list_edit import _Editing, _edits, _Jobs, _line, _refusal

from anishift.application import (
    AppService,
    EpisodeKey,
    EpisodeReason,
    EpisodeStatus,
    ListRefusal,
    ListRow,
    LocalFacts,
    MalEntry,
    MalStatus,
    encode_view,
    entry_added,
    entry_changed,
    entry_edited,
)
from anishift.application.mal_list.types import EntryEdit, ListChanged
from anishift.cli.interactive.anime import AnimeController, _Screen
from anishift.cli.interactive.mal_list import MalListTab
from anishift.cli.interactive.mal_list_view import ListOrder
from anishift.cli.interactive.state import StateController, StateResult, _Tab
from anishift.cli.resident import ResidentSession
from anishift.platform.local_control import ControlError, ControlErrorCode

pytestmark = pytest.mark.unit

_LISTED: Final[tuple[ListRow, ...]] = (
    _entry(11, "Alpha", progress=0, parts=4, updated=1, local=LocalFacts(1, anilist_id=1)),
    _entry(12, "Bravo", progress=2, parts=12, updated=2),
    _entry(13, "Charlie", progress=1, parts=4, updated=3, local=LocalFacts(4, anilist_id=1, subscribed=True)),
)
_OUTSIDE: Final[ListRow] = replace(_entry(14, "Zulu", parts=1), listed=None, local=LocalFacts(1, anilist_id=5))
_LONG: Final[ListRow] = replace(_entry(15, "Yankee", parts=12), listed=None, local=LocalFacts(3, anilist_id=6))


class _Owner(drafts._Owner):
    def __init__(self) -> None:
        super().__init__()
        self.mal: _Editing = _Editing((*_LISTED, _OUTSIDE), ())
        self.pairs: dict[int, int] = {12: 1}
        self.watched: dict[int, int] = {1: 11, 5: 14}
        self.error: ControlError | None = None
        self.states: tuple[EpisodeStatus, ...] = ()
        self.unpaired: int = 0

    def new_session(self) -> _Owner:
        return self

    def episode_states(self, identifier: int, numbers: tuple[int, ...]) -> tuple[EpisodeStatus, ...]:
        super().episode_states(identifier, numbers)
        return self.states

    def command(
        self, kind: str, payload: Mapping[str, object] | None = None, *, timeout_s: float | None = None
    ) -> Mapping[str, object]:
        asked: Mapping[str, Any] = payload or {}
        if kind in {"list_pair", "list_watched"}:
            self.calls.append((kind, dict(asked)))
            assert timeout_s is not None
            assert timeout_s <= 10
            if self.error is not None:
                raise self.error
        match kind:
            case "list_pair":
                if asked["mal_id"] not in self.pairs:
                    raise _refusal(ListRefusal.NO_PAIR, asked["mal_id"])
                return {"anilist_id": self.pairs[asked["mal_id"]]}
            case "list_watched":
                return self._watched(asked["anilist_id"], asked["episode"])
            case "list_show":
                return {**self.mal.command(kind, payload, timeout_s=timeout_s), "unpaired": self.unpaired}
            case "list_remove_many":
                return self._removed(asked)
            case _ if kind.startswith("list_"):
                return self.mal.command(kind, payload, timeout_s=timeout_s)
        return super().command(kind, payload)

    def _watched(self, anilist_id: int, episode: int) -> Mapping[str, object]:
        row: ListRow = next(row for row in self.mal.entries if row.title.mal_id == self.watched[anilist_id])
        edit: EntryEdit = EntryEdit(watched=episode)
        change = (
            entry_added(row.title, edit) if row.listed is None else entry_edited(MalEntry(row.title, row.listed), edit)
        )
        after: ListRow = row if change == type(change)() else entry_changed(row, change, _NOW)
        self.mal._store([after])
        return encode_view(ListChanged((row,), (after,), self.mal.revision, 1))

    def _removed(self, asked: Mapping[str, Any]) -> Mapping[str, object]:
        self.calls.append(("list_remove_many", dict(asked)))
        before: list[ListRow] = [row for row in self.mal.entries if row.title.mal_id in asked["mal_ids"]]
        if asked.get("hide", True):
            self.mal._store((), asked["mal_ids"])
            return self.mal._answer(before, ())
        after: list[ListRow] = [row for row in (_OUTSIDE, _LONG) if row.title.mal_id in asked["mal_ids"]]
        shown: set[int] = {row.title.mal_id for row in after}
        self.mal._store(after, [mal_id for mal_id in asked["mal_ids"] if mal_id not in shown])
        return self.mal._answer(before, after)

    def sent(self, kind: str) -> list[object]:
        return [payload for name, payload in self.calls if name == kind]


@pytest.fixture
def owner() -> _Owner:
    return _Owner()


def _build(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, run: Callable[[Callable[[], None]], None] = _now
) -> StateController:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    session: ResidentSession = cast("ResidentSession", owner)
    controller: StateController = StateController(session, lambda: None, clock=lambda: drafts._NOW)
    controller._mal = MalListTab(
        session, lambda: None, clock=lambda: drafts._NOW, run=run, open_anime=controller._open_from_list
    )
    anime: AnimeController = AnimeController(
        cast("AppService", SimpleNamespace(acquisition=None)), lambda: None, resident=session
    )
    anime._clock = drafts._NOW.timestamp
    controller._connected = True
    controller._snapshot = {"auto_enabled": True}
    controller.attach_anime(anime)
    controller.handle_key("left")
    return controller


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch, owner: _Owner) -> Iterator[StateController]:
    controller: StateController = _build(monkeypatch, owner)
    try:
        yield controller
    finally:
        controller.close()
        controller._thread.join(HANG_GUARD_S)


def _on(panel: StateController, name: str) -> None:
    panel.handle_key("mal_filter:all")
    panel.handle_key("home")
    for _ in range(_names(panel).index(name)):
        panel.handle_key("down")


def _chosen(panel: StateController) -> str:
    return panel._mal._view.shown[panel._mal._view.cursor].title.name


def _said(panel: StateController) -> str:
    return _under_the_table(_frame(panel))[0]


def _library(panel: StateController, *sets: Mapping[str, object]) -> None:
    panel._snapshot = {
        "auto_enabled": True,
        "library": [
            {"name": f"Alpha - S01E0{index}", "available": True, "entry_title": "Alpha", "anilist_id": 1, **item}
            for index, item in enumerate(sets, start=1)
        ],
    }
    panel._switch_tab(_Tab.FILES)
    panel.handle_key("enter")
    assert panel._library_title is not None


def _set(number: int, **changes: object) -> dict[str, object]:
    return {"set_id": f"set-{number}", "season": 1, "series": "Alpha", "episode": number, "entry_episode": number} | (
        changes
    )


def _season(owner: _Owner, aired: int, total: int = 12) -> None:
    owner.listings[1] = replace(owner.listings[1], episodes=drafts._weekly(aired, total), episode_count=total)


def test_d_marks_the_three_next_episodes_that_are_neither_here_nor_ordered(
    panel: StateController, owner: _Owner
) -> None:
    _season(owner, 10)
    owner.states = (
        EpisodeStatus(EpisodeKey(1, 2), "ready", set_id="set-2"),
        EpisodeStatus(EpisodeKey(1, 3), "downloading"),
        EpisodeStatus(EpisodeKey(1, 4), "downloaded"),
        EpisodeStatus(EpisodeKey(1, 5), "not_ordered", EpisodeReason.RESULT_MISSING),
        EpisodeStatus(EpisodeKey(1, 6), "processing_failed", retry_group="group-6"),
        EpisodeStatus(EpisodeKey(1, 7), "processing_failed", EpisodeReason.TRANSFER_FAILED),
        EpisodeStatus(EpisodeKey(1, 8), "ordered"),
    )
    _on(panel, "Charlie")
    drafts._keys(panel, "text:d")

    anime: AnimeController = drafts._anime(panel)
    frame: str = _frame(panel)
    assert (panel._tab, anime._screen) == (_Tab.ANIME, _Screen.EPISODES)
    assert anime._episode_marks == {5, 7, 9}
    assert anime._positions[_Screen.EPISODES] == 1
    assert frame.count("[x]") == 3
    assert "Zaznaczone: 3" in frame
    drafts._keys(panel, "text:d")
    assert owner.sent("episode_download") == [(5, 7, 9)]
    assert owner.mal.sent() == []


@pytest.mark.parametrize(
    ("aired", "total", "ready", "sentence"),
    [
        (4, 12, 4, "następne odcinki są już pobrane albo zlecone · E5 jeszcze nie wyemitowano"),
        (4, 4, 4, "następne odcinki są już pobrane albo zlecone"),
        (1, 12, 0, "E2 jeszcze nie wyemitowano"),
        (1, 1, 0, "obejrzane są wszystkie odcinki"),
    ],
)
def test_d_says_why_it_marks_no_episode(  # noqa: PLR0913, PLR0917
    panel: StateController, owner: _Owner, aired: int, total: int, ready: int, sentence: str
) -> None:
    _season(owner, aired, total)
    owner.states = tuple(EpisodeStatus(EpisodeKey(1, n), "ready", set_id=f"set-{n}") for n in range(1, ready + 1))
    _on(panel, "Charlie")
    drafts._keys(panel, "text:d")

    assert drafts._anime(panel)._episode_marks == set()
    assert f"Nic nie zaznaczono · {sentence}" in _frame(panel)


@pytest.mark.parametrize("name", ["Alpha", "Bravo", "Charlie", "Zulu"])
def test_esc_comes_back_to_the_same_title_and_the_anime_tab_keeps_nothing_of_it(
    panel: StateController, name: str
) -> None:
    owner: _Owner = cast("_Owner", panel._parent)
    owner.listings[5] = replace(owner.listings[1], anilist_id=5)
    _on(panel, name)
    drafts._keys(panel, "text:d")
    assert panel._tab == _Tab.ANIME
    assert panel.handle_key("escape") is StateResult.CONTINUE

    assert panel._tab == _Tab.LIST
    assert _chosen(panel) == name
    anime: AnimeController = drafts._anime(panel)
    assert (anime._screen, anime._episode_marks, anime.nested) == (_Screen.QUERY, set(), False)


def test_esc_comes_back_from_an_entry_that_could_not_be_read(panel: StateController, owner: _Owner) -> None:
    del owner.listings[1]
    _on(panel, "Alpha")
    drafts._keys(panel, "text:d")
    assert drafts._anime(panel)._screen is _Screen.PROBLEM
    panel.handle_key("escape")

    assert (panel._tab, _chosen(panel)) == (_Tab.LIST, "Alpha")


def test_leaving_the_episodes_by_a_tab_key_drops_them(panel: StateController) -> None:
    _on(panel, "Alpha")
    drafts._keys(panel, "text:d")
    panel.handle_key("tab")
    assert panel._tab == _Tab.LIST
    assert not drafts._anime(panel).nested


@pytest.mark.parametrize(
    ("reason", "sentence"),
    [
        (None, "Bravo · Ten tytuł nie ma wspólnego numeru w MyAnimeList i AniList"),
        (
            ListRefusal.PAIR_UNAVAILABLE,
            "Bravo · Nie można teraz sprawdzić numeru tytułu w MyAnimeList i AniList · spróbuj ponownie",
        ),
    ],
)
@pytest.mark.parametrize("key", ["text:d", "text:s"])
def test_a_title_without_a_known_pair_ends_with_one_sentence_on_the_list(
    panel: StateController, owner: _Owner, key: str, reason: ListRefusal | None, sentence: str
) -> None:
    owner.pairs = {}
    owner.error = None if reason is None else _refusal(reason, 12)
    _on(panel, "Bravo")
    drafts._keys(panel, key)

    assert (panel._tab, _chosen(panel)) == (_Tab.LIST, "Bravo")
    assert _said(panel).startswith(sentence)


def test_a_lost_connection_while_asking_for_a_pair_is_told(panel: StateController, owner: _Owner) -> None:
    owner.error = ControlError("gone", code=ControlErrorCode.REFUSED)
    _on(panel, "Bravo")
    panel.handle_key("text:d")
    assert _said(panel).startswith("Bravo · Brak połączenia z procesem w tle")


def test_the_panel_works_while_a_pair_is_asked_for_and_another_key_calls_the_opening_off(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner
) -> None:
    jobs: _Jobs = _Jobs()
    controller: StateController = _build(monkeypatch, owner, jobs)
    try:
        jobs.finish()
        _on(controller, "Bravo")
        controller.handle_key("text:d")
        assert _said(controller).startswith("Bravo · Szukam tytułu w AniList…")
        controller.handle_key("down")
        assert _chosen(controller) != "Bravo"
        jobs.finish()
        assert controller._tab == _Tab.LIST
        _on(controller, "Bravo")
        controller.handle_key("text:d")
        jobs.finish()
        assert controller._tab == _Tab.ANIME
    finally:
        controller.close()


def _draft(panel: StateController) -> tuple[object, ...]:
    anime: AnimeController = drafts._anime(panel)
    panel.render(120, 32)
    return anime._screen, anime._view.items, anime._view.crumbs, anime._draft_marks, anime._draft_id


def test_s_opens_the_same_choice_as_in_the_anime_tab(
    monkeypatch: pytest.MonkeyPatch, panel: StateController, owner: _Owner
) -> None:
    other: StateController = _build(monkeypatch, _Owner())
    try:
        other._switch_tab(_Tab.ANIME)
        drafts._anime(other).start_search()
        drafts._keys(other, "text:slime", "enter", "text:s")
        owner.mal.entries = (replace(_LISTED[0], title=replace(_LISTED[0].title, name="Slime 1")),)
        panel._mal._reload()
        drafts._keys(panel, "text:s")
        assert _draft(panel) == _draft(other)
        assert _draft(panel)[0] is _Screen.DRAFT
    finally:
        other.close()


@pytest.mark.parametrize("keys", [("escape",), ("end", "enter")])
def test_a_closed_draft_comes_back_to_the_same_title(panel: StateController, keys: tuple[str, ...]) -> None:
    _on(panel, "Bravo")
    drafts._keys(panel, "text:s")
    assert drafts._anime(panel)._screen is _Screen.DRAFT
    drafts._keys(panel, *keys)

    assert (panel._tab, _chosen(panel)) == (_Tab.LIST, "Bravo")
    assert not drafts._anime(panel).nested


def _add(panel: StateController) -> None:
    drafts._keys(panel, "end", "up", "enter")


def test_a_saved_draft_orders_the_marked_episodes_and_comes_back_with_a_sentence(
    panel: StateController, owner: _Owner
) -> None:
    owner.reasons = {2: EpisodeReason.NO_SUGGESTION}
    _on(panel, "Bravo")
    drafts._keys(panel, "text:s")
    _add(panel)

    assert (panel._tab, _chosen(panel)) == (_Tab.LIST, "Bravo")
    assert owner.sent("subscription_add") == [1]
    assert owner.sent("episode_download") == [(1, 2)]
    assert _said(panel).startswith("Dodano subskrypcję · Bravo · Nie zlecono E2")


def test_an_order_with_a_lost_answer_is_told_on_the_list_where_enter_opens_a_form(
    panel: StateController, owner: _Owner
) -> None:
    owner.order_error = ControlError("lost", code=ControlErrorCode.REFUSED)
    _on(panel, "Bravo")
    drafts._keys(panel, "text:s")
    _add(panel)

    assert panel._tab == _Tab.LIST
    assert "Wynik zamówienia nieznany · Enter w Subskrypcjach sprawdza wynik" in _frame(panel)


def test_a_refused_subscription_stays_in_the_draft_and_esc_still_comes_back(
    panel: StateController, owner: _Owner
) -> None:
    owner.refusal = "subscription_limit"
    _on(panel, "Bravo")
    drafts._keys(panel, "text:s")
    _add(panel)
    assert drafts._anime(panel)._screen is _Screen.DRAFT
    panel.handle_key("escape")
    assert (panel._tab, _chosen(panel)) == (_Tab.LIST, "Bravo")


def test_s_says_that_the_title_is_followed_or_finished_and_stays_on_the_list(
    panel: StateController, owner: _Owner
) -> None:
    panel._subscriptions = [drafts._row("a", "Alpha")]
    _on(panel, "Alpha")
    drafts._keys(panel, "text:s")
    assert _said(panel).startswith("Alpha · subskrypcja już jest")
    assert panel._tab == _Tab.LIST

    panel._subscriptions = []
    owner.listings[1] = replace(owner.listings[1], status="FINISHED", episodes=drafts._weekly(4, 4))
    drafts._keys(panel, "text:s")
    assert (panel._tab, _chosen(panel)) == (_Tab.LIST, "Alpha")
    assert _said(panel).startswith("Nie można zasubskrybować · seria już wyszła w całości")


def test_the_title_outside_the_list_stands_on_top_with_dashes_and_counts_in_two_filters(
    panel: StateController, owner: _Owner
) -> None:
    owner.mal.entries = (*_LISTED, _OUTSIDE, _LONG)
    panel._mal._reload()
    frame: str = _frame(panel)
    assert "Wszystko 5 · Oglądam 5" in frame
    assert _names(panel)[:2] == ["Yankee", "Zulu"]
    assert _line(panel, "Zulu").split()[-5:-1] == ["–", "–", "–", "–"]
    _sort(panel, ListOrder.TITLE)
    assert _names(panel) == ["Alpha", "Bravo", "Charlie", "Yankee", "Zulu"]
    panel.handle_key("mal_filter:completed")
    assert _names(panel) == []


def test_plus_on_a_title_outside_the_list_adds_it_and_ctrl_z_shows_it_outside_again(
    panel: StateController, owner: _Owner
) -> None:
    owner.mal.outside = (_OUTSIDE, _LONG)
    owner.mal.entries = (*_LISTED, _OUTSIDE, _LONG)
    panel._mal._reload()
    _on(panel, "Yankee")
    panel.handle_key("text:+")
    assert _edits(owner.mal) == [{"step": 1}]
    assert _said(panel).startswith("Dodano Yankee · 1/12 · Oglądam · Ctrl+Z cofnij")
    panel.handle_key("undo")
    assert owner.sent("list_remove_many")[-1] == {
        "kind": "anime",
        "mal_ids": [15],
        "hide": False,
        "seen": [
            {
                "mal_id": 15,
                "listed": encode_view(entry_changed(_LONG, entry_added(_LONG.title, EntryEdit(step=1)), _NOW).listed),
            }
        ],
    }
    assert _said(panel).startswith("Cofnięto dodanie: Yankee")
    assert next(row for row in panel._mal._view.shown if row.title.name == "Yankee").listed is None
    _on(panel, "Zulu")
    panel.handle_key("text:+")
    assert _said(panel).startswith("Dodano Zulu · 1/1 · Obejrzane")


@pytest.mark.parametrize("key", ["text:c", "text:8", "text:-"])
def test_a_title_outside_the_list_has_to_be_added_before_other_changes(
    panel: StateController, owner: _Owner, key: str
) -> None:
    _on(panel, "Zulu")
    panel.handle_key(key)
    assert _said(panel).startswith("Zulu · najpierw dodaj na listę: + albo Enter")
    assert owner.mal.sent() == []


def test_marking_leaves_out_the_title_outside_the_list_and_its_form_starts_with_watching(
    panel: StateController,
) -> None:
    _on(panel, "Zulu")
    panel.handle_key("space")
    assert panel._mal._view.marks == set()
    panel.handle_key("text:a")
    assert panel._mal._view.marks == {11, 12, 13}
    panel.handle_key("escape")
    panel.handle_key("enter")
    form = panel._mal._form
    assert form is not None
    assert (form.adding, form.status) == (True, MalStatus.CURRENT)


def test_del_hides_the_title_outside_the_list_at_once_and_ctrl_z_brings_it_back(
    panel: StateController, owner: _Owner
) -> None:
    _on(panel, "Zulu")
    panel.handle_key("delete")
    assert "Zulu" not in _names(panel)
    assert _said(panel).startswith("Ukryto na Liście: Zulu · Ctrl+Z cofnij")
    assert owner.sent("list_remove_many") == [{"kind": "anime", "mal_ids": [14], "outside": [14]}]
    panel.handle_key("undo")
    assert _said(panel).startswith("Przywrócono Zulu")
    assert _chosen(panel) == "Zulu"
    assert owner.sent("list_remove_many")[-1] == {"kind": "anime", "mal_ids": [14], "hide": False, "seen": []}


def test_del_asks_when_a_marked_entry_left_the_list_and_never_touches_the_others(
    panel: StateController, owner: _Owner
) -> None:
    _on(panel, "Alpha")
    panel.handle_key("text:a")
    alpha: ListRow = replace(_LISTED[0], listed=None)
    owner.mal.entries = (alpha, *_LISTED[1:], _OUTSIDE)
    panel._mal.changed()
    assert _said(panel).startswith("Zniknęło zaznaczenie: Alpha · nie ma go już na liście")
    assert panel._mal._view.marks == {12, 13}
    panel._mal._view.marks.add(11)
    panel._mal._view.lost_marks = None
    panel.handle_key("delete")

    assert owner.sent("list_remove_many") == []
    assert _said(panel).startswith("Usunąć 3 wpisy? Daty i notatki z MAL przepadną")


@pytest.mark.parametrize(
    ("count", "words"),
    [(1, "1 pobrany tytuł bez pary z MAL"), (2, "2 pobrane tytuły bez pary z MAL"), (0, "")],
)
def test_the_state_counts_the_downloads_without_a_pair(
    panel: StateController, owner: _Owner, count: int, words: str
) -> None:
    owner.unpaired = count
    panel._mal._reload()
    assert words in _frame(panel)
    assert ("bez pary" in _frame(panel)) is bool(words)


def test_e_in_the_library_marks_the_episode_and_says_the_title_and_the_number(
    panel: StateController, owner: _Owner
) -> None:
    _library(panel, _set(1), _set(2), _set(3))
    panel.handle_key("down")
    panel.handle_key("text:e")

    assert owner.sent("list_watched") == [{"anilist_id": 1, "episode": 2}]
    assert "Alpha · 2/4" in _frame(panel)
    panel.handle_key("space")
    panel.handle_key("up")
    panel.handle_key("space")
    panel.handle_key("end")
    panel.handle_key("text:E")
    assert owner.sent("list_watched")[-1] == {"anilist_id": 1, "episode": 2}
    assert "Alpha · MAL ma już 2 · nic nie zmieniono" in _frame(panel)


def test_e_on_a_title_outside_the_list_says_that_it_was_added(panel: StateController) -> None:
    _library(panel, _set(1, anilist_id=5))
    panel.handle_key("text:e")

    assert "Dodano Zulu · 1/1 · Obejrzane" in _frame(panel)


def test_e_is_taken_back_only_on_the_list(panel: StateController, owner: _Owner) -> None:
    _library(panel, _set(3))
    panel.handle_key("text:e")
    assert owner.mal.listed("Alpha")[2] == 3
    undone: list[str] = []
    panel._undo_now = lambda: undone.append("library")  # type: ignore[method-assign]
    panel.handle_key("undo")
    assert (undone, owner.mal.listed("Alpha")[2]) == (["library"], 3)
    panel._switch_tab(_Tab.LIST)
    panel.handle_key("undo")
    assert owner.mal.listed("Alpha")[2] == 0
    assert _said(panel).startswith("Cofnięto: Alpha · 0/4")


def test_e_on_a_set_added_by_hand_says_one_sentence(panel: StateController, owner: _Owner) -> None:
    _library(panel, _set(3, entry_episode=None))
    panel.handle_key("text:e")
    assert "Nie znam numeru odcinka tego pliku · zaznacz go na Liście" in _frame(panel)
    assert owner.sent("list_watched") == []


@pytest.mark.parametrize(
    ("error", "sentence"),
    [
        (_refusal(ListRefusal.PAUSED, 11), "E3 nie zaznaczono · MyAnimeList wstrzymał zapytania · spróbuj ponownie"),
        (_refusal(ListRefusal.NO_PAIR, 11), "E3 nie zaznaczono · Ten tytuł nie ma wspólnego numeru"),
        (ControlError("gone", code=ControlErrorCode.REFUSED), "E3 nie zaznaczono · Brak połączenia z procesem w tle"),
    ],
)
def test_a_refused_e_is_told_where_it_was_pressed_or_later_on_the_list(
    monkeypatch: pytest.MonkeyPatch, owner: _Owner, error: ControlError, sentence: str
) -> None:
    jobs: _Jobs = _Jobs()
    controller: StateController = _build(monkeypatch, owner, jobs)
    try:
        jobs.finish()
        owner.error = error
        _library(controller, _set(3))
        controller.handle_key("text:e")
        assert "Zaznaczam obejrzane…" in _frame(controller)
        jobs.finish()
        assert sentence in _frame(controller)
        controller.handle_key("text:e")
        controller._switch_tab(_Tab.PROGRESS)
        jobs.finish()
        assert sentence not in _frame(controller)
        controller._switch_tab(_Tab.LIST)
        jobs.finish()
        assert _said(controller).startswith(sentence)
    finally:
        controller.close()


def test_e_typed_in_the_library_filter_is_a_letter(panel: StateController, owner: _Owner) -> None:
    _library(panel, _set(1))
    panel.handle_key("escape")
    panel.handle_key("text:/")
    panel.handle_key("text:e")
    assert panel._library_input is not None
    assert panel._library_input.text == "e"
    assert owner.sent("list_watched") == []


def test_e_in_the_episodes_of_a_subscription_marks_the_cursor_or_the_highest_marked(
    panel: StateController, owner: _Owner
) -> None:
    panel._subscriptions = [drafts._row("a", "Alpha")]
    panel._switch_tab(_Tab.SUBSCRIPTIONS)
    drafts._keys(panel, "enter", "text:e")
    assert owner.sent("list_watched") == [{"anilist_id": 1, "episode": 1}]
    assert "Alpha · 1/4" in _frame(panel)
    drafts._keys(panel, "text:a", "text:e")
    assert owner.sent("list_watched")[-1] == {"anilist_id": 1, "episode": 2}
    drafts._keys(panel, "text:a", "down", "down", "text:e")
    assert "E3 jeszcze nie wyemitowano" in _frame(panel)
    drafts._keys(panel, "text:z", "text:e")
    assert drafts._anime(panel)._range == "e"
    assert len(owner.sent("list_watched")) == 2


def test_d_s_and_e_act_only_on_their_own_tabs(panel: StateController, owner: _Owner) -> None:
    _on(panel, "Alpha")
    panel.handle_key("text:e")
    assert panel._tab == _Tab.LIST
    for tab in (_Tab.PROGRESS, _Tab.SUBSCRIPTIONS):
        panel._switch_tab(tab)
        panel.handle_key("text:e")
    assert owner.sent("list_watched") == []
    assert owner.mal.sent() == []
