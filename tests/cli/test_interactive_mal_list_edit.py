from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final, cast

import pytest
from rich.text import Text
from test_interactive_mal_list import (
    _NOW,
    _entry,
    _frame,
    _keys,
    _names,
    _now,
    _Owner,
    _shows,
    _sort,
    _under_the_table,
    _with_covers,
)

from anishift.application import decode_view, encode_view
from anishift.application.mal_list.rules import added, changed, edited, matches
from anishift.application.mal_list.types import (
    EntryChange,
    EntryEdit,
    ListChanged,
    ListConnection,
    ListRefusal,
    ListRow,
    MalListError,
    Notice,
    NoticeCode,
)
from anishift.cli.interactive.actions import footer_segments, pack_footer
from anishift.cli.interactive.covers import cover_box
from anishift.cli.interactive.mal_list import MalAccount, MalListTab
from anishift.cli.interactive.mal_list_edit import EntryForm, Message, removal
from anishift.cli.interactive.mal_list_view import WORDS, ListFilter, ListOrder, found_actions, list_actions
from anishift.cli.interactive.native_image import NATIVE_IMAGE_ANCHOR
from anishift.cli.interactive.pointer import POINTER, Click, ClickKind, TextPoint, click_at
from anishift.cli.interactive.state import _AUTOMATION_KEY, StateController, StateResult, tab_key
from anishift.cli.resident import ResidentSession
from anishift.platform.local_control import TOO_MANY_CONNECTIONS, ControlError, ControlErrorCode
from anishift.services.mal import MalChange, MalEntry, MalKind, MalListed, MalStatus

pytestmark = pytest.mark.unit

_UNDO: Final[str] = "Ctrl+Z cofnij"
_ACCENT: Final[str] = "brand_accent"

_LISTED: Final[tuple[ListRow, ...]] = (
    _entry(1, "Alpha", score=8, progress=2, parts=13, updated=1),
    _entry(2, "Bravo", progress=1, parts=None, updated=2),
    _entry(3, "Charlie", score=6, progress=11, parts=12, updated=3),
    _entry(4, "Delta", progress=1, parts=1, updated=4, status=MalStatus.COMPLETED),
    _entry(5, "Echo", progress=3, parts=12, updated=5, status=MalStatus.ON_HOLD),
    _entry(6, "Foxtrot", progress=0, parts=1, updated=6, status=MalStatus.PLANNED),
    _entry(7, "Golf", progress=40, parts=None, updated=7, status=MalStatus.COMPLETED, score=9),
    _entry(8, "Hotel", progress=4, parts=12, updated=8, status=MalStatus.DROPPED),
)
_OUTSIDE: Final[tuple[ListRow, ...]] = tuple(
    ListRow(_entry(number, name, parts=parts).title, None)
    for number, name, parts in ((21, "Kuroi Tokei", 12), (22, "Kuroi Kage", 1), (23, "Kuroi Umi", None))
)


class _Editing(_Owner):
    def __init__(self, entries: Sequence[ListRow] = _LISTED, outside: Sequence[ListRow] = _OUTSIDE) -> None:
        super().__init__(entries)
        self.outside: tuple[ListRow, ...] = tuple(outside)
        self.notices: tuple[Notice, ...] = ()
        self.unreachable: bool = False
        self.lose: str = ""

    def new_session(self) -> _Editing:
        if self.unreachable:
            raise ControlError("gone", code=ControlErrorCode.REFUSED)
        return self

    def command(
        self, kind: str, payload: Mapping[str, object] | None = None, *, timeout_s: float | None = None
    ) -> Mapping[str, object]:
        handled: Callable[[Mapping[str, Any]], Mapping[str, object]] | None = {
            "list_change_many": self._change,
            "list_add_many": self._add,
            "list_remove_many": self._remove,
            "list_find": self._find,
            "list_title": self._title,
            "list_notices_seen": self._seen,
        }.get(kind)
        if handled is None or kind in self.failures:
            status: Mapping[str, object] = super().command(kind, payload, timeout_s=timeout_s)
            shown: list[dict[str, object]] = [encode_view(notice) for notice in self.notices]
            return {**status, "notices": shown} if "notices" in status else status
        self.calls.append((kind, payload, timeout_s))
        if self.lose == "before":
            raise ControlError("lost", code=ControlErrorCode.REFUSED)
        answer: Mapping[str, object] = handled(cast("Mapping[str, Any]", payload))
        if self.lose == "after":
            raise ControlError("lost", code=ControlErrorCode.REFUSED)
        return answer

    def sent(self) -> list[tuple[str, dict[str, object]]]:
        kinds: set[str] = {"list_change_many", "list_add_many", "list_remove_many"}
        return [(kind, dict(payload or {})) for kind, payload, _timeout in self.calls if kind in kinds]

    def row(self, name: str) -> ListRow:
        return next(row for row in self.entries if row.title.name == name)

    def listed(self, name: str) -> tuple[MalStatus | None, int | None, int | None]:
        listed: MalListed | None = self.row(name).listed
        assert listed is not None
        return listed.status, listed.score, listed.progress

    def phone(self, name: str, **values: Any) -> None:
        row: ListRow = self.row(name)
        assert row.listed is not None
        self._store([replace(row, listed=replace(row.listed, updated_at=_NOW, **values))])

    def _store(self, rows: Sequence[ListRow], removed: Sequence[int] = ()) -> None:
        known: dict[int, ListRow] = {row.title.mal_id: row for row in self.entries}
        known |= {row.title.mal_id: row for row in rows}
        self.entries = tuple(row for mal_id, row in known.items() if mal_id not in removed)
        self.revision += 1

    def _answer(self, before: Sequence[ListRow], after: Sequence[ListRow]) -> Mapping[str, object]:
        self.waiting += 1
        return encode_view(ListChanged(tuple(before), tuple(after), self.revision, self.waiting))

    def _change(self, payload: Mapping[str, Any]) -> Mapping[str, object]:
        before: list[ListRow] = []
        after: list[ListRow] = []
        for item in payload["changes"]:
            asked: EntryChange = decode_view(EntryChange, item)
            row: ListRow | None = next((row for row in self.entries if row.title.mal_id == asked.mal_id), None)
            if row is None:
                raise _refusal(ListRefusal.NOT_ON_LIST, asked.mal_id)
            try:
                written = edited(MalEntry(row.title, row.listed), asked.edit)
            except MalListError as error:
                raise _refusal(error.reason, asked.mal_id) from error
            before.append(row)
            after.append(changed(row, written, _NOW))
        self._store(after)
        return self._answer(before, after)

    def _add(self, payload: Mapping[str, Any]) -> Mapping[str, object]:
        asked: list[EntryChange] = [decode_view(EntryChange, item) for item in payload["changes"]]
        titles: dict[int, ListRow] = {row.title.mal_id: row for row in (*self.outside, *self.entries)}
        after: list[ListRow] = [
            changed(replace(titles[item.mal_id], listed=None), added(titles[item.mal_id].title, item.edit), _NOW)
            for item in asked
        ]
        self._store(after)
        return self._answer((), after)

    def _remove(self, payload: Mapping[str, Any]) -> Mapping[str, object]:
        before: list[ListRow] = [row for row in self.entries if row.title.mal_id in payload["mal_ids"]]
        self.outside = (*self.outside, *(replace(row, listed=None) for row in before))
        self._store((), payload["mal_ids"])
        return self._answer(before, ())

    def _find(self, payload: Mapping[str, Any]) -> Mapping[str, object]:
        found: list[ListRow] = [row for row in (*self.entries, *self.outside) if matches(row.title, payload["text"])]
        return {"entries": [encode_view(row) for row in found]}

    def _title(self, payload: Mapping[str, Any]) -> Mapping[str, object]:
        rows: tuple[ListRow, ...] = (*self.entries, *self.outside)
        row: ListRow | None = next((row for row in rows if row.title.mal_id == payload["mal_id"]), None)
        if row is None:
            raise _refusal(ListRefusal.UNKNOWN_TITLE, payload["mal_id"])
        return encode_view(row)

    def _seen(self, payload: Mapping[str, Any]) -> Mapping[str, object]:
        self.notices = tuple(notice for notice in self.notices if notice.number > payload["number"])
        return {}


def _refusal(reason: ListRefusal, mal_id: int) -> ControlError:
    return ControlError(
        "refused", code=ControlErrorCode.REFUSED, reason=reason.value, answered=True, details={"mal_id": mal_id}
    )


class _Jobs:
    def __init__(self) -> None:
        self.waiting: list[Callable[[], None]] = []

    def __call__(self, job: Callable[[], None]) -> None:
        self.waiting.append(job)

    def finish(self) -> None:
        while self.waiting:
            self.waiting.pop(0)()


def _panel(
    monkeypatch: pytest.MonkeyPatch, owner: _Editing, run: Callable[[Callable[[], None]], None] = _now
) -> StateController:
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    controller: StateController = StateController(cast("ResidentSession", owner), lambda: None, clock=lambda: _NOW)
    controller._mal = MalListTab(cast("ResidentSession", owner), lambda: None, clock=lambda: _NOW, run=run)
    controller._connected = True
    controller._snapshot = {"auto_enabled": True}
    controller.handle_key("left")
    return controller


@pytest.fixture
def owner() -> _Editing:
    return _Editing()


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch, owner: _Editing) -> Iterator[StateController]:
    controller: StateController = _panel(monkeypatch, owner)
    try:
        yield controller
    finally:
        controller.close()


def _on(controller: StateController, name: str, *, chosen: ListFilter = ListFilter.ALL) -> None:
    controller.handle_key(f"mal_filter:{chosen}")
    controller.handle_key("home")
    for _ in range(_names(controller).index(name)):
        controller.handle_key("down")


def _said(controller: StateController, columns: int = 120) -> str:
    return _under_the_table(_frame(controller, columns))[0]


def _line(controller: StateController, name: str) -> str:
    starts: tuple[str, ...] = tuple(f"{mark} {name} " for mark in ("]", POINTER, " "))
    return next(line for line in _frame(controller).splitlines() if any(start in line for start in starts))


def _edits(owner: _Editing) -> list[dict[str, object]]:
    return [
        {name: value for name, value in cast("dict[str, object]", item["edit"]).items() if value}
        for _kind, payload in owner.sent()
        for item in cast("list[dict[str, Any]]", payload.get("changes", []))
    ]


@pytest.mark.parametrize(
    ("name", "key", "edit", "cells", "said"),
    [
        ("Alpha", "text:+", {"step": 1}, "3/13", "Alpha · 3/13"),
        ("Alpha", "text:-", {"step": -1}, "1/13", "Alpha · 1/13"),
        ("Alpha", "text:\u2212", {"step": -1}, "1/13", "Alpha · 1/13"),
        ("Bravo", "text:+", {"step": 1}, "2/?", "Bravo · 2/?"),
        ("Charlie", "text:+", {"step": 1}, "12/12", "Charlie · 12/12 · Obejrzane"),
        ("Echo", "text:+", {"step": 1}, "4/12", "Echo · 4/12 · Oglądam"),
        ("Hotel", "text:+", {"step": 1}, "5/12", "Hotel · 5/12 · Oglądam"),
        ("Foxtrot", "text:+", {"step": 1}, "1/1", "Foxtrot · 1/1 · Obejrzane · oceń cyfrą 1\u20130"),
        ("Golf", "text:-", {"step": -1}, "39/?", "Golf · 39/? · Oglądam"),
        ("Alpha", "text:0", {"score": 10}, "10", "Alpha · ocena 10"),
        ("Alpha", "text:9", {"score": 9}, "9", "Alpha · ocena 9"),
        ("Bravo", "text:8", {"score": 8}, "8", "Bravo · ocena 8"),
        ("Alpha", "text:7", {"score": 7}, "7", "Alpha · ocena 7"),
        ("Alpha", "text:6", {"score": 6}, "6", "Alpha · ocena 6"),
        *(("Alpha", f"text:{n}", {"score": n}, str(n), f"Alpha · ocena {n}") for n in range(1, 6)),
        ("Alpha", "text:c", {"status": "completed"}, "13/13", "Alpha · 13/13 · Obejrzane"),
        ("Alpha", "text:C", {"status": "completed"}, "13/13", "Alpha · 13/13 · Obejrzane"),
        ("Echo", "text:c", {"status": "completed"}, "12/12", "Echo · 12/12 · Obejrzane · oceń cyfrą 1\u20130"),
        ("Bravo", "text:c", {"status": "completed"}, "1/?", "Bravo · Obejrzane · oceń cyfrą 1\u20130"),
    ],
)
def test_each_key_sends_one_change_shows_it_and_says_it(  # noqa: PLR0913, PLR0917
    panel: StateController,
    owner: _Editing,
    name: str,
    key: str,
    edit: dict[str, object],
    cells: str,
    said: str,
) -> None:
    _on(panel, name)
    panel.handle_key(key)

    assert _edits(owner) == [edit]
    assert cells in _line(panel, name).split()
    assert _said(panel).startswith(f"{said} · {_UNDO}")
    assert panel._mal._view.rows == {row.title.mal_id: row for row in owner.entries}
    assert POINTER in _line(panel, name)


@pytest.mark.parametrize(
    ("name", "key", "said"),
    [
        ("Delta", "text:+", "Delta · wszystkie odcinki obejrzane"),
        ("Foxtrot", "text:-", "Foxtrot · nie ma obejrzanego odcinka do odjęcia"),
        ("Alpha", "text:8", "Alpha · ma już ocenę 8"),
        ("Delta", "text:c", "Delta · ma już Obejrzane · oceń cyfrą 1\u20130"),
        ("Golf", "text:c", "Golf · ma już Obejrzane"),
    ],
)
def test_a_key_that_changes_nothing_says_so_and_sends_nothing(
    panel: StateController, owner: _Editing, name: str, key: str, said: str
) -> None:
    _on(panel, name)
    panel.handle_key(key)

    assert _said(panel) == said
    assert owner.sent() == []
    panel.handle_key("undo")
    assert _said(panel) == "Nie ma czego cofnąć na Liście"


def test_twenty_quick_presses_count_on_the_screen_before_any_answer_and_end_in_one_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner: _Editing = _Editing((_entry(1, "Alpha", progress=5, parts=None), _entry(2, "Bravo", progress=1)))
    jobs: _Jobs = _Jobs()
    panel: StateController = _panel(monkeypatch, owner, jobs)
    jobs.finish()
    panel.handle_key("home")
    for number in range(6, 26):
        panel.handle_key("text:+")
        assert f"{number}/?" in _line(panel, "Alpha")
        assert _said(panel).startswith(f"Alpha · {number}/?")
    assert owner.sent() == []

    jobs.finish()

    assert len(owner.sent()) == 20
    assert owner.listed("Alpha")[2] == 25
    assert "25/?" in _line(panel, "Alpha")
    assert _said(panel).startswith("Alpha · 25/?")
    assert owner.listed("Bravo")[2] == 1
    panel.close()


def test_an_answer_with_a_newer_number_than_the_screen_replaces_the_shown_one(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha")
    owner.phone("Alpha", progress=8)
    panel.handle_key("text:+")

    assert "9/13" in _line(panel, "Alpha")
    assert _said(panel).startswith("Alpha · 9/13")
    panel.handle_key("undo")
    assert owner.listed("Alpha")[2] == 8


def test_a_finished_entry_keeps_its_place_so_the_next_press_never_reaches_its_neighbour(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Charlie", chosen=ListFilter.CURRENT)
    before: list[str] = _names(panel)
    _keys(panel, "text:+", "text:+", "text:+", "text:9")

    assert _names(panel) == before
    assert owner.listed("Charlie") == (MalStatus.COMPLETED, 9, 12)
    assert owner.listed("Alpha") == (MalStatus.CURRENT, 8, 2)
    assert "Oglądam 2 · Obejrzane 3" in _frame(panel)
    panel._mal.changed()
    assert _names(panel) == before

    _sort(panel, ListOrder.TITLE)

    assert "Charlie" not in _names(panel)


@pytest.mark.parametrize("key", ["text:t", "text:f", "text:r", "right"])
def test_changed_entries_move_to_their_new_place_with_the_next_look_at_the_list(
    panel: StateController, key: str
) -> None:
    _on(panel, "Hotel")
    panel.handle_key("text:+")
    assert _names(panel)[-1] == "Hotel"

    _keys(panel, key, *{"right": ["left"], "text:t": ["enter"]}.get(key, []))
    panel.handle_key("mal_filter:current")
    panel.handle_key("mal_filter:all")
    _sort(panel, ListOrder.UPDATED)

    assert _names(panel)[0] == "Hotel"


def test_space_and_a_mark_entries_and_a_key_changes_only_those(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Alpha")
    _keys(panel, "space", "down", "down", "space", "down")
    frame: str = _frame(panel)

    assert "Zaznaczone: 2" in frame
    assert [line.split("[x] ")[1].split()[0] for line in frame.splitlines() if "[x]" in line] == ["Alpha", "Charlie"]
    panel.handle_key("text:+")
    assert [item for _kind, payload in owner.sent() for item in cast("list[Any]", payload["changes"])] == [
        {"mal_id": mal_id, "edit": encode_view(EntryEdit(step=1))} for mal_id in (1, 3)
    ]
    assert _said(panel).startswith(f"Zmieniono 2 wpisy · Obejrzane 1 · {_UNDO}")
    _keys(panel, "text:c", "text:0")
    assert _said(panel).startswith(f"Zmieniono 2 wpisy · ocena 10 · {_UNDO}")
    assert [owner.listed(name) for name in ("Alpha", "Charlie", "Delta")] == [
        (MalStatus.COMPLETED, 10, 13),
        (MalStatus.COMPLETED, 10, 12),
        (MalStatus.COMPLETED, None, 1),
    ]
    panel.handle_key("text:0")
    assert _said(panel) == "Nic do zmiany w zaznaczonych · 3 zmiany czekają"

    _keys(panel, "text:a")
    assert "Zaznaczone: 8" in _frame(panel)
    _keys(panel, "text:a")
    assert "Zaznaczone" not in _frame(panel)


def test_a_click_on_a_box_marks_its_row(panel: StateController) -> None:
    frame: Text = panel.render(120, 32)
    lines: list[str] = frame.plain.splitlines()
    row: int = next(index for index, line in enumerate(lines) if "Bravo" in line)
    click: Click = click_at(frame, TextPoint(row, Text(lines[row][: lines[row].index("[ ]")]).cell_len))

    assert click == Click(ClickKind.TOGGLE, 1)
    assert panel.select(click.value)
    panel.handle_key("space")
    assert panel._mal._view.marks == {2}


def test_escape_unmarks_then_clears_the_search_then_leaves(panel: StateController) -> None:
    _on(panel, "Alpha")
    _keys(panel, "text:/", "text:l", "enter", "space")

    assert panel.handle_key("escape") is StateResult.CONTINUE
    assert panel._mal._view.marks == set()
    assert "Szukasz: l" in _frame(panel)
    assert panel.handle_key("escape") is StateResult.CONTINUE
    assert "Szukasz" not in _frame(panel)
    assert panel.handle_key("escape") is StateResult.HOME


def test_a_mark_never_outlives_the_view_of_its_entry(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Alpha")
    _keys(panel, "space", "down", "down", "space", "text:/", "text:char", "enter")
    assert panel._mal._view.marks == {3}

    _keys(panel, "escape", "escape", "text:a", "mal_filter:on_hold", "text:+")

    assert owner.listed("Echo")[2] == 4
    assert owner.listed("Alpha")[2] == 2


def test_more_than_20_entries_need_a_second_press_of_the_same_key(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _Editing = _Editing(tuple(_entry(n, f"Title {n:03}", progress=2, updated=n) for n in range(1, 22)))
    panel: StateController = _panel(monkeypatch, owner)
    _keys(panel, "text:a", "text:7")
    assert _said(panel) == "Zmienić 21 wpisów? 7 jeszcze raz"
    _keys(panel, "text:8")
    assert _said(panel) == "Zmienić 21 wpisów? 8 jeszcze raz"
    _keys(panel, "escape")
    assert len(panel._mal._view.marks) == 21
    _keys(panel, "text:8", "down", "text:8", "escape", "text:-")
    assert _said(panel) == "Zmienić 21 wpisów? \u2212 jeszcze raz"
    assert owner.sent() == []
    _keys(panel, "text:-")

    assert len(owner.sent()) == 1
    assert {owner.listed(row.title.name)[2] for row in owner.entries} == {1}
    panel.close()


def test_20_entries_change_without_a_question(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _Editing = _Editing(tuple(_entry(n, f"Title {n:03}", updated=n) for n in range(1, 21)))
    panel: StateController = _panel(monkeypatch, owner)
    _keys(panel, "text:a", "text:8")

    assert {owner.listed(row.title.name)[1] for row in owner.entries} == {8}
    assert _said(panel).startswith(f"Zmieniono 20 wpisów · ocena 8 · {_UNDO}")
    panel.close()


def test_a_refused_entry_leaves_the_whole_change_out_and_names_its_title(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "space", "down", "space")
    owner.entries = tuple(row for row in owner.entries if row.title.name != "Bravo")
    panel.handle_key("text:9")

    assert _said(panel).startswith("Zmiana nie weszła: 2 wpisy · Bravo · Tytułu nie ma już na liście")
    assert owner.listed("Alpha")[1] == 8
    assert "Bravo" not in _names(panel)
    assert " 8 " in _line(panel, "Alpha")
    panel.handle_key("undo")
    assert _said(panel).startswith("Nie ma czego cofnąć")


def test_a_failure_waits_behind_the_answer_to_a_quick_next_key(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _Editing = _Editing()
    jobs: _Jobs = _Jobs()
    panel: StateController = _panel(monkeypatch, owner, jobs)
    jobs.finish()
    _on(panel, "Alpha")
    panel.handle_key("text:9")
    owner.failures["list_change_many"] = _refusal(ListRefusal.STORAGE, 1)
    jobs.finish()
    _keys(panel, "down")
    assert _said(panel).startswith("Zmiana nie weszła · Alpha · Nie można odczytać albo zapisać plików listy")
    _keys(panel, "down")

    assert _said(panel) == ""
    panel.close()


@pytest.mark.parametrize("columns", [80, 120])
def test_del_asks_with_the_loss_and_removes_at_the_second_press(
    panel: StateController, owner: _Editing, columns: int
) -> None:
    _on(panel, "Bravo")
    panel.handle_key("delete")
    assert _said(panel, columns) == "Usunąć Bravo? Daty i notatki z MAL przepadną · Del jeszcze raz"
    assert owner.sent() == []
    _keys(panel, "delete")

    assert owner.sent() == [("list_remove_many", {"kind": "anime", "mal_ids": [2]})]
    assert "Bravo" not in _names(panel)
    assert _said(panel, columns).startswith(f"Usunięto Bravo · {_UNDO}")
    assert _names(panel)[panel._mal._view.cursor] == "Charlie"


@pytest.mark.parametrize("between", ["down", "escape", "text:t", "text:?"])
def test_another_key_withdraws_the_question_about_a_removal(
    panel: StateController, owner: _Editing, between: str
) -> None:
    _on(panel, "Bravo")
    _keys(panel, "delete", between, *(["escape"] if between in {"text:?", "text:t"} else []), "delete")

    assert owner.sent() == []
    assert "jeszcze raz" in _said(panel)


@pytest.fixture
def moments(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    moments: list[float] = [100.0]
    monkeypatch.setattr("anishift.cli.interactive.mal_list.time.monotonic", lambda: moments[0])
    return moments


def _hold(controller: StateController, moments: list[float], key: str, presses: int = 40) -> None:
    for number in range(presses):
        controller.handle_key(key)
        moments[0] += 0.033 if number else 0.5
    moments[0] += 1


def test_a_held_del_neither_confirms_its_question_nor_reaches_the_next_entry(
    panel: StateController, owner: _Editing, moments: list[float]
) -> None:
    _on(panel, "Bravo")
    _hold(panel, moments, "delete")
    assert owner.sent() == []
    assert _said(panel).startswith("Usunąć Bravo?")

    _hold(panel, moments, "delete")

    assert [payload["mal_ids"] for _kind, payload in owner.sent()] == [[2]]
    assert _said(panel).startswith("Usunięto Bravo")
    panel.handle_key("delete")
    assert _said(panel).startswith("Usunąć Charlie?")


@pytest.mark.parametrize(
    ("key", "values"),
    [("text:+", (None, 6)), ("text:-", (None, 4)), ("text:7", (7, 5)), ("text:c", (None, 50))],
)
def test_a_held_key_changes_more_than_20_entries_once_and_only_after_a_press_of_its_own(
    monkeypatch: pytest.MonkeyPatch, moments: list[float], key: str, values: tuple[int | None, int]
) -> None:
    owner: _Editing = _Editing(tuple(_entry(n, f"Show {n:02}", progress=5, parts=50, updated=n) for n in range(1, 31)))
    panel: StateController = _panel(monkeypatch, owner)
    panel.handle_key("text:a")
    _hold(panel, moments, key)
    assert owner.sent() == []
    assert "Zmienić 30 wpisów?" in _said(panel)

    _hold(panel, moments, key)

    assert len(owner.sent()) == 1
    assert {owner.listed(row.title.name)[1:] for row in owner.entries} == {values}
    assert _said(panel).startswith("Zmieniono 30 wpisów")
    panel.close()


def test_a_held_enter_opens_the_form_and_never_saves_it(
    panel: StateController, owner: _Editing, moments: list[float]
) -> None:
    _keys(panel, "text:n", "text:kuroi")
    _hold(panel, moments, "enter")
    assert _form(panel)["Status"] == "Planowane"
    assert owner.sent() == []

    _hold(panel, moments, "enter")

    assert [kind for kind, _payload in owner.sent()] == ["list_add_many"]


def test_a_held_plus_still_counts_on_one_entry(panel: StateController, owner: _Editing, moments: list[float]) -> None:
    _on(panel, "Bravo")
    _hold(panel, moments, "text:+", 10)

    assert owner.listed("Bravo")[2] == 11


def test_marked_entries_are_removed_together_and_come_back_together(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Alpha")
    before: tuple[ListRow, ...] = owner.entries
    names: list[str] = _names(panel)
    _keys(panel, "space", "down", "down", "space", "delete")
    assert _said(panel) == "Usunąć 2 wpisy? Daty i notatki z MAL przepadną · Del jeszcze raz"
    _keys(panel, "delete")
    assert _said(panel).startswith(f"Usunięto 2 wpisy · {_UNDO}")
    assert len(owner.entries) == 6

    panel.handle_key("undo")

    assert _names(panel) == names
    assert _said(panel).startswith("Przywrócono 2 wpisy")
    assert [owner.listed(row.title.name) for row in before if row.title.mal_id in {1, 3}] == [
        (MalStatus.CURRENT, 8, 2),
        (MalStatus.CURRENT, 6, 11),
    ]


def test_ctrl_z_takes_the_changes_back_one_by_one_from_the_newest(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Charlie")
    _keys(panel, "text:9", "text:+", "text:c", "up", "text:+")
    said: list[str] = []
    for _ in range(4):
        _keys(panel, "undo")
        said.append(_said(panel).partition(" · 1 zmiana")[0].partition(" · 2")[0])

    assert owner.listed("Charlie") == (MalStatus.CURRENT, 6, 11)
    assert owner.listed("Bravo") == (MalStatus.CURRENT, None, 1)
    assert [line.split(" · ")[0] for line in said[:3]] == ["Cofnięto: Bravo", "Cofnięto: Charlie", "Cofnięto: Charlie"]
    assert _said(panel).startswith("Nie ma czego cofnąć na Liście")


@pytest.mark.parametrize(
    ("name", "keys"),
    [
        ("Echo", ("text:+",)),
        ("Echo", ("text:c",)),
        ("Golf", ("text:-",)),
        ("Delta", ("text:-",)),
        ("Foxtrot", ("text:+",)),
        ("Bravo", ("text:5",)),
        ("Alpha", ("enter", "right", "down", "right", "down", "text:1", "enter")),
        ("Hotel", ("delete", "delete")),
        ("Golf", ("delete", "delete")),
    ],
)
def test_ctrl_z_brings_back_status_score_and_progress_exactly(
    panel: StateController, owner: _Editing, name: str, keys: tuple[str, ...]
) -> None:
    status, score, progress = owner.listed(name)
    _on(panel, name)
    _keys(panel, *keys)
    assert all(row.title.name != name for row in owner.entries) or owner.listed(name) != (status, score, progress)

    panel.handle_key("undo")

    after: tuple[MalStatus | None, int | None, int | None] = owner.listed(name)
    assert (after[0], after[1] or 0, after[2]) == (status, score or 0, progress)


@pytest.mark.parametrize(
    ("status", "progress", "key", "restored"),
    [
        (MalStatus.CURRENT, 15, "text:-", (MalStatus.CURRENT, None, 12)),
        (MalStatus.COMPLETED, 10, "text:-", (MalStatus.COMPLETED, None, 12)),
    ],
)
def test_ctrl_z_after_mal_changed_the_length_restores_what_the_title_still_allows(
    monkeypatch: pytest.MonkeyPatch,
    status: MalStatus,
    progress: int,
    key: str,
    restored: tuple[MalStatus, int | None, int],
) -> None:
    owner: _Editing = _Editing((_entry(1, "Alpha", status=status, progress=progress, parts=12),))
    panel: StateController = _panel(monkeypatch, owner)
    _keys(panel, "mal_filter:all", key, "undo")

    assert owner.listed("Alpha") == restored
    panel.close()


def test_ctrl_z_points_at_the_entry_it_restored_only_when_the_view_shows_it(panel: StateController) -> None:
    _on(panel, "Alpha")
    _keys(panel, "text:+", "down", "down", "undo")
    assert _names(panel)[panel._mal._view.cursor] == "Alpha"
    _keys(panel, "text:+", "mal_filter:on_hold", "undo")

    assert _names(panel)[panel._mal._view.cursor] == "Echo"
    assert panel._mal._view.chosen_id == 5


def test_ctrl_z_before_the_answer_restores_what_the_resident_really_had(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _Editing = _Editing()
    jobs: _Jobs = _Jobs()
    panel: StateController = _panel(monkeypatch, owner, jobs)
    jobs.finish()
    _on(panel, "Alpha")
    owner.phone("Alpha", progress=7)
    _keys(panel, "text:+", "undo")
    assert "2/13" in _line(panel, "Alpha")
    jobs.finish()

    assert owner.listed("Alpha") == (MalStatus.CURRENT, 8, 7)
    assert "7/13" in _line(panel, "Alpha")
    panel.close()


def test_ctrl_z_leaves_an_entry_that_the_phone_changed_since(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Alpha")
    _keys(panel, "space", "down", "space", "text:+", "text:7")
    owner.phone("Alpha", progress=9)
    panel._mal.changed()

    panel.handle_key("undo")
    assert (owner.listed("Alpha")[1], owner.listed("Bravo")[1]) == (8, 0)
    _keys(panel, "undo")
    assert "zmienione później, zostają: 1" in _said(panel)
    assert (owner.listed("Alpha")[2], owner.listed("Bravo")[2]) == (9, 1)

    _keys(panel, "escape", "home", "text:+")
    owner.phone("Alpha", progress=3)
    panel._mal.changed()
    panel.handle_key("undo")

    assert _said(panel).startswith("Alpha · zmienione później, nie cofam")
    assert owner.listed("Alpha")[2] == 3


def test_a_refused_ctrl_z_can_be_pressed_again(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Alpha")
    panel.handle_key("text:+")
    owner.failures["list_change_many"] = _refusal(ListRefusal.STORAGE, 1)
    panel.handle_key("undo")
    assert "3/13" in _line(panel, "Alpha")
    assert _said(panel).startswith("Zmiana nie weszła · Alpha")
    owner.failures.clear()
    _keys(panel, "undo")

    assert owner.listed("Alpha")[2] == 2


def _form(controller: StateController) -> dict[str, str]:
    form: EntryForm | None = controller._mal._form
    assert form is not None
    return {line.label: line.value.strip() for line in form.lines()}


def _block(controller: StateController, columns: int, rows: int = 32) -> list[str]:
    lines: list[str] = _frame(controller, columns, rows).splitlines()
    title: int = next(index for index, line in enumerate(lines) if "Biblioteka" in line or "Lista (" in line) + 1
    last: int = next(index for index, line in enumerate(lines) if "wybierz" in line or "Esc wyjdź" in line)
    return [line.rstrip() for line in lines[title:last] if line.strip()]


def _chosen(controller: StateController) -> list[str]:
    frame: Text = controller.render(120, 32)
    chosen: list[str] = [frame.plain[span.start : span.end].strip() for span in frame.spans if span.style == _ACCENT]
    return [text for text in chosen[chosen.index(POINTER) :] if text]


def _click(controller: StateController, label: str, target: str, columns: int = 120) -> None:
    frame: Text = controller.render(columns, 32)
    field: str = f"mal_form:{tuple(_form(controller)).index(label)}:"
    keys: list[str] = [
        click_at(frame, TextPoint(row, line.index(target))).key
        for row, line in enumerate(frame.plain.splitlines())
        if target in line
    ]
    controller.handle_key(next(key for key in keys if key.startswith(field)))


def test_the_form_shows_every_choice_under_the_panel_title_and_lights_the_chosen_ones(panel: StateController) -> None:
    _on(panel, "Alpha")
    panel.handle_key("enter")

    assert _block(panel, 120) == [
        " " * 53 + "Lista \u203a Alpha",
        " " * 31 + f"{POINTER} Oglądam · Obejrzane · Odłożone · Porzucone · Planowane",
        " " * 37 + "brak · 1 · 2 · 3 · 4 · 5 · 6 · 7 · 8 · 9 · 10",
        " " * 55 + "\u2212  2/13 +",
    ]
    lines: list[str] = _frame(panel).splitlines()
    fields: list[int] = [index for index, line in enumerate(lines) if "brak · 1" in line or "2/13" in line]
    assert [lines[index - 1].strip() for index in fields] == ["", ""]
    assert _chosen(panel) == [POINTER, "Oglądam", "8", "2/13"]
    assert "↑↓ wybierz · ←→ zmień · cyfry wpisz · Backspace kasuj · Esc zapisz i wróć" in _frame(panel)
    assert panel.cover() is None


def _pictured(controller: StateController, owner: _Editing, directory: Path) -> None:
    owner.entries = tuple(
        replace(row, title=replace(row.title, picture_url=f"https://cdn.myanimelist.net/{row.title.mal_id}.jpg"))
        for row in owner.entries
    )
    _with_covers(controller, owner, directory)
    _frame(controller)


@pytest.mark.parametrize(
    ("columns", "rows", "slot"), [(120, 32, 13), (90, 24, 13), (90, 18, 9), (70, 32, 13), (52, 32, 11)]
)
def test_the_form_keeps_the_cover_of_its_title_beside_the_choices(  # noqa: PLR0913, PLR0917
    panel: StateController, owner: _Editing, tmp_path: Path, columns: int, rows: int, slot: int
) -> None:
    _pictured(panel, owner, tmp_path)
    _on(panel, "Bravo")
    panel.handle_key("enter")
    _frame(panel, columns, rows)
    lines: list[str] = _frame(panel, columns, rows).splitlines()
    choices: str = next(line for line in lines if "Obejrzane" in line)

    assert panel._mal._cover_id == 2
    top, margin = next(
        (row, line.index(NATIVE_IMAGE_ANCHOR)) for row, line in enumerate(lines) if NATIVE_IMAGE_ANCHOR in line
    )
    assert choices.index("Oglądam") >= margin + cover_box((10, 20), slot)[0]
    assert len(choices.rstrip()) < columns
    assert top + slot <= next(index for index, line in enumerate(lines) if "wybierz" in line)


def test_a_form_of_several_entries_shows_no_cover(panel: StateController, owner: _Editing, tmp_path: Path) -> None:
    _pictured(panel, owner, tmp_path)
    _on(panel, "Alpha")
    _keys(panel, "space", "down", "space", "enter")
    _frame(panel)

    assert NATIVE_IMAGE_ANCHOR not in _frame(panel)
    assert panel._mal._cover_id is None


@pytest.mark.parametrize("columns", [120, 80, 60, 50])
@pytest.mark.parametrize("marked", [False, True])
def test_no_value_moves_the_form_and_nothing_leaves_a_narrow_window(
    panel: StateController, columns: int, *, marked: bool
) -> None:
    _on(panel, "Alpha")
    _keys(panel, *(["text:a"] if marked else []), "enter")
    shapes: set[tuple[tuple[int, int], ...]] = set()
    for key in ("right", "right", "down", "text:0", "backspace", "down", "text:1", "text:3", *["right"] * 3, "text:7"):
        _keys(panel, key)
        block: list[str] = _block(panel, columns)
        assert max(map(len, block)) < columns
        shapes.add(tuple((len(line) - len(line.replace(POINTER, " ").lstrip()), len(line)) for line in block))

    assert len(shapes) == 1


def test_a_form_without_room_for_every_choice_shows_the_chosen_ones(panel: StateController) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter", "right")

    assert [" ".join(line.split()) for line in _block(panel, 50, 13)] == [
        "Lista \u203a Alpha",
        f"{POINTER} Status Obejrzane",
        "Ocena 8",
        "\u2212 13/13 +",
    ]


@pytest.mark.parametrize("key", ["backspace", "delete"])
def test_backspace_takes_the_score_back_to_none(panel: StateController, owner: _Editing, key: str) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter", "down", "text:1", key)
    assert _form(panel)["Ocena"] == "brak"
    _keys(panel, "escape")
    assert owner.listed("Alpha") == (MalStatus.CURRENT, 0, 2)
    _keys(panel, "text:a", "enter", "down", "text:1", key)

    assert _form(panel)["Ocena"] == "bez zmian"


@pytest.mark.parametrize(
    ("name", "keys", "values", "edit"),
    [
        ("Alpha", ("down", "text:9"), ("Oglądam", "9", "2/13"), {"score": 9}),
        ("Alpha", ("down", "text:0"), ("Oglądam", "10", "2/13"), {"score": 10}),
        ("Alpha", ("down", *["left"] * 12), ("Oglądam", "brak", "2/13"), {"score": 0}),
        ("Alpha", ("down", *["right"] * 9), ("Oglądam", "10", "2/13"), {"score": 10}),
        ("Alpha", ("right",), ("Obejrzane", "8", "13/13"), {"status": "completed", "progress": 13}),
        ("Alpha", ("right", "right"), ("Odłożone", "8", "2/13"), {"status": "on_hold"}),
        ("Alpha", ("down", "down", "right"), ("Oglądam", "8", "3/13"), {"progress": 3}),
        ("Alpha", ("down", "down", "text:1", "text:3"), ("Oglądam", "8", "13/13"), {"progress": 13}),
        ("Alpha", ("down", "down", "text:9", "text:9"), ("Oglądam", "8", "13/13"), {"progress": 13}),
        ("Alpha", ("down", "down", "text:1", "text:0", "backspace"), ("Oglądam", "8", "1/13"), {}),
        ("Alpha", ("down", "down", "text:1", "up", "down", "text:2", "text:4"), ("Oglądam", "", "13/13"), {}),
        ("Golf", ("down", "down", "left"), ("Oglądam", "9", "39/?"), {"progress": 39}),
        ("Delta", ("down", "down", "text:0"), ("Oglądam", "brak", "0/1"), {"status": 1, "progress": 0}),
        ("Delta", ("down", "down", "text:0", "text:1"), ("Obejrzane", "brak", "1/1"), None),
        ("Bravo", ("right",), ("Obejrzane", "brak", "1/?"), {"status": "completed"}),
        ("Alpha", ("right", "left"), ("Oglądam", "8", "2/13"), None),
        ("Alpha", (), ("Oglądam", "8", "2/13"), None),
    ],
)
@pytest.mark.parametrize("leave", ["enter", "escape", "interrupt"])
def test_the_form_shows_every_step_and_saves_only_what_changed(  # noqa: PLR0913, PLR0917
    panel: StateController,
    owner: _Editing,
    name: str,
    keys: tuple[str, ...],
    values: tuple[str, str, str],
    edit: dict[str, object] | None,
    leave: str,
) -> None:
    edit = None if edit is None else dict(edit)
    _on(panel, name)
    _keys(panel, "enter", *keys)
    shown: tuple[str, ...] = tuple(_form(panel).values())
    assert [value for value, wanted in zip(shown, values, strict=True) if wanted] == [v for v in values if v]
    assert owner.sent() == []
    _keys(panel, leave)

    assert panel._mal._form is None
    if edit is None:
        assert owner.sent() == []
        assert _said(panel) == f"{name} · bez zmian"
        return
    item: dict[str, Any] = cast("list[dict[str, Any]]", owner.sent()[0][1]["changes"])[0]["edit"]
    sent: dict[str, object] = {key: value for key, value in item.items() if value is not None and key != "step"}
    if edit.pop("status", None) == 1:
        assert sent.pop("status") == "current"
        assert sent == edit
    for key, value in edit.items():
        assert sent[key] == value
    if "score" in edit:
        assert sent == edit


def test_watching_chosen_on_a_finished_title_never_turns_back_into_completed(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Delta")
    _keys(panel, "enter", "down", "down", "left")
    _click(panel, "Status", "Oglądam")
    _click(panel, "Odcinki", "+")
    assert tuple(_form(panel).values()) == ("Oglądam", "brak", "1/1")
    _keys(panel, "escape")

    assert owner.listed("Delta") == (MalStatus.CURRENT, None, 1)


def test_the_form_keeps_13_of_13_with_watching_and_clears_a_score(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter", "down", *["left"] * 8, "down", "text:1", "text:3", "enter")

    assert owner.listed("Alpha") == (MalStatus.CURRENT, 0, 13)
    assert _said(panel).startswith(f"Alpha · 13/13 · bez oceny · {_UNDO}")


@pytest.mark.parametrize(
    ("name", "keys", "edit", "after"),
    [
        ("Alpha", ("down", "down", "text:6"), {"progress": 6}, (MalStatus.ON_HOLD, 8, 6)),
        ("Bravo", ("down", "down", "right"), {"progress": 2}, (MalStatus.ON_HOLD, None, 2)),
        ("Echo", ("down", "down", "left"), {"progress": 2}, (MalStatus.ON_HOLD, None, 2)),
        (
            "Alpha",
            ("down", "down", "text:1", "text:3"),
            {"status": "current", "progress": 13},
            (MalStatus.CURRENT, 8, 13),
        ),
        ("Delta", ("down", "down", "left"), {"status": "current"}, (MalStatus.CURRENT, None, 0)),
        ("Golf", ("down", "down", "left"), {"status": "current", "progress": 39}, (MalStatus.CURRENT, 9, 39)),
    ],
)
def test_episodes_from_the_form_leave_the_status_from_the_phone(  # noqa: PLR0913, PLR0917
    panel: StateController,
    owner: _Editing,
    name: str,
    keys: tuple[str, ...],
    edit: dict[str, object],
    after: tuple[object, ...],
) -> None:
    _on(panel, name)
    _keys(panel, "enter", *keys)
    owner.phone(name, status=MalStatus.ON_HOLD)
    _keys(panel, "escape")

    assert _edits(owner) == [edit]
    assert owner.listed(name) == after


def test_episodes_of_marked_entries_leave_the_status_from_the_phone(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Alpha")
    _keys(panel, "space", "down", "space", "enter", "down", "down", "text:6")
    owner.phone("Alpha", status=MalStatus.ON_HOLD)
    _keys(panel, "escape")

    assert _edits(owner) == [{"progress": 6}, {"progress": 6}]
    assert owner.listed("Alpha") == (MalStatus.ON_HOLD, 8, 6)


@pytest.mark.parametrize("key", ["text:+", "text:-"])
def test_a_step_leaves_the_status_to_the_rule_of_the_resident(
    panel: StateController, owner: _Editing, key: str
) -> None:
    _on(panel, "Alpha")
    panel.handle_key(key)
    row: ListRow = _LISTED[0]

    assert _edits(owner) == [{"step": 1 if key == "text:+" else -1}]
    change: MalChange = edited(MalEntry(row.title, row.listed), EntryEdit(step=1 if key == "text:+" else -1))
    assert change.status is None


def test_a_score_from_the_form_never_moves_the_episodes_marked_on_the_phone(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter", "down", "text:9")
    owner.phone("Alpha", progress=9)
    panel._mal.changed()
    _keys(panel, "enter")
    assert owner.sent() == []
    assert tuple(_form(panel).values()) == ("Oglądam", "9", "9/13")
    _keys(panel, "enter")

    assert owner.listed("Alpha") == (MalStatus.CURRENT, 9, 9)


def test_a_form_of_an_entry_changed_meanwhile_saves_nothing_and_shows_the_new_values(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter", "down", "down", "right")
    owner.phone("Alpha", progress=13, status=MalStatus.COMPLETED)
    panel._mal.changed()
    _keys(panel, "enter")

    assert owner.sent() == []
    assert tuple(_form(panel).values()) == ("Obejrzane", "8", "13/13")
    assert "Alpha · zmieniono na MAL · twoja zmiana nie weszła, widać wartości z MAL" in _frame(panel)
    _keys(panel, "enter")
    assert owner.sent() == []
    assert panel._mal._form is None


def test_an_untouched_form_of_an_entry_changed_meanwhile_closes_at_once(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter")
    owner.phone("Alpha", progress=9)
    panel._mal.changed()
    _keys(panel, "escape")

    assert owner.sent() == []
    assert panel._mal._form is None
    assert _said(panel) == "Alpha · bez zmian"


@pytest.mark.parametrize(
    ("gone", "value", "said"),
    [
        ((1,), "text:7", "Zmieniono 2 wpisy · ocena 7 · pominięto 1 wpis spoza listy · Ctrl+Z cofnij"),
        ((1, 2), "text:7", "Charlie · ocena 7 · pominięto 2 wpisy spoza listy · Ctrl+Z cofnij"),
        ((1, 2), "text:6", "Charlie · bez zmian · pominięto 2 wpisy spoza listy"),
        ((1, 2, 3), "text:7", "Zaznaczonych wpisów nie ma już na liście"),
    ],
)
def test_marked_entries_that_left_the_list_are_counted_in_the_answer(
    panel: StateController, owner: _Editing, gone: tuple[int, ...], value: str, said: str
) -> None:
    panel.handle_key(f"mal_filter:{ListFilter.CURRENT}")
    _keys(panel, "text:a", "enter", "down", value)
    owner._store((), gone)
    panel._mal.changed()
    _keys(panel, "escape")

    assert panel._mal._form is None
    assert said in _frame(panel)


def test_a_change_of_the_account_closes_the_form_without_sending_and_says_so(
    panel: StateController, owner: _Editing
) -> None:
    owner.account = 1
    panel._mal.changed()
    _on(panel, "Alpha")
    _keys(panel, "enter", "down", "text:9")
    owner.account = 2
    panel._mal.changed()

    assert panel._mal._form is None
    assert _said(panel) == "Zmieniono konto MyAnimeList · formularz zamknięty, nic nie zapisano"
    _keys(panel, "down", "up", "escape")
    assert owner.sent() == []


def test_a_held_escape_never_saves_values_nobody_has_read(
    panel: StateController, owner: _Editing, moments: list[float]
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter", "down", "text:9")
    owner.phone("Alpha", progress=9)
    panel._mal.changed()
    _hold(panel, moments, "escape")
    assert owner.sent() == []
    assert tuple(_form(panel).values()) == ("Oglądam", "9", "9/13")
    assert "Alpha · zmieniono na MAL, nic nie zapisano · zapisać to, co widać?" in _frame(panel)
    assert "Enter zapisz · Esc wyjdź bez zapisu" in _frame(panel)

    panel.handle_key("enter")

    assert owner.listed("Alpha") == (MalStatus.CURRENT, 9, 9)


def test_a_form_of_marked_entries_keeps_its_choices_when_one_of_them_changed_meanwhile(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "space", "down", "space", "enter", "down", "text:7")
    owner.phone("Bravo", progress=5)
    panel._mal.changed()
    _keys(panel, "enter")
    assert owner.sent() == []
    assert "Bravo · zmieniono na MAL" in _frame(panel)
    assert _form(panel)["Ocena"] == "7"
    _keys(panel, "enter")

    assert (owner.listed("Alpha"), owner.listed("Bravo")) == ((MalStatus.CURRENT, 7, 2), (MalStatus.CURRENT, 7, 5))


@pytest.mark.parametrize("key", ["text:1", "text:+", "text:-", "text:c", "delete", "enter"])
def test_marks_that_went_away_without_a_key_are_told_and_the_next_change_does_nothing(
    panel: StateController, owner: _Editing, key: str
) -> None:
    _on(panel, "Alpha", chosen=ListFilter.CURRENT)
    _keys(panel, "space")
    owner.phone("Alpha", status=MalStatus.ON_HOLD)
    panel._mal.changed()
    assert _said(panel) == "Zniknęło zaznaczenie: Alpha · nie należy już do tego widoku"
    before: tuple[ListRow, ...] = owner.entries
    _keys(panel, "down", key)
    for _ in range(3):
        panel.handle_key(key)

    assert _said(panel).startswith("Zniknęło zaznaczenie: Alpha · nie należy już do tego widoku · nic nie zmieniono")
    assert (owner.sent(), owner.entries, panel._mal._form) == ([], before, None)
    _keys(panel, "text:9")
    assert len(owner.sent()) == 1


def test_a_change_of_several_marked_entries_waits_when_some_of_them_went_away(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha", chosen=ListFilter.CURRENT)
    _keys(panel, "text:a")
    owner.phone("Alpha", status=MalStatus.ON_HOLD)
    owner.phone("Bravo", status=MalStatus.ON_HOLD)
    panel._mal.changed()
    assert _said(panel) == "Zniknęło zaznaczenie: 2 wpisy · nie należą już do tego widoku"
    _keys(panel, "text:5")
    assert owner.sent() == []
    _keys(panel, "text:5")

    assert owner.listed("Charlie")[1] == 5


@pytest.mark.parametrize("key", ["text:1", "text:+", "text:-", "text:c", "delete", "enter"])
def test_a_change_never_reaches_the_neighbour_of_an_entry_that_went_away_under_the_cursor(
    panel: StateController, owner: _Editing, key: str
) -> None:
    _on(panel, "Alpha", chosen=ListFilter.CURRENT)
    owner.phone("Alpha", status=MalStatus.ON_HOLD)
    panel._mal.changed()
    assert _said(panel) == "Zniknął wpis: Alpha · nie należy już do tego widoku"
    before: tuple[ListRow, ...] = owner.entries
    for _ in range(3):
        panel.handle_key(key)

    assert _said(panel).startswith("Zniknął wpis: Alpha · nie należy już do tego widoku · nic nie zmieniono")
    assert (owner.sent(), owner.entries, panel._mal._form) == ([], before, None)
    _keys(panel, "text:9")
    assert len(owner.sent()) == 1


def test_a_change_after_the_cursor_moved_off_an_entry_that_went_away_needs_no_second_press(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha", chosen=ListFilter.CURRENT)
    owner.phone("Alpha", status=MalStatus.ON_HOLD)
    panel._mal.changed()
    _keys(panel, "down", "text:9")

    assert len(owner.sent()) == 1


def test_an_entry_removed_by_a_key_lets_the_next_change_reach_its_neighbour(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha", chosen=ListFilter.CURRENT)
    _keys(panel, "delete", "delete", "text:9")

    assert "Zniknął" not in _said(panel)
    assert len(owner.sent()) == 2


@pytest.mark.parametrize("key", ["text:f", "text:t", "text:r"])
def test_marks_taken_off_by_a_key_need_no_warning(panel: StateController, owner: _Editing, key: str) -> None:
    _on(panel, "Alpha", chosen=ListFilter.CURRENT)
    _keys(panel, "space", "text:c", key, *(["enter"] if key == "text:t" else []), "text:5")

    assert "Zniknęło" not in _said(panel)
    assert len(owner.sent()) == 2


def test_an_answer_that_skips_a_revision_brings_the_change_made_elsewhere(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _Editing = _Editing()
    jobs: _Jobs = _Jobs()
    panel: StateController = _panel(monkeypatch, owner, jobs)
    jobs.finish()
    _on(panel, "Alpha")
    panel.handle_key("text:+")
    owner.phone("Bravo", progress=7)
    owner.notices = (_notice(9, "Red Cat"),)
    panel._mal.changed(owner.revision)
    jobs.finish()

    assert "7/?" in _line(panel, "Bravo")
    _keys(panel, "down")
    assert _said(panel).startswith("Red Cat · MyAnimeList odrzucił zmianę")
    panel.close()


@pytest.mark.parametrize("account", [None, 6])
def test_ctrl_z_forgets_the_changes_of_an_account_that_signed_out(
    panel: StateController, owner: _Editing, account: int | None
) -> None:
    owner.account = 5
    panel._mal.changed()
    _on(panel, "Alpha")
    _keys(panel, "text:+", "delete", "delete")
    panel._switch_tab(2)
    owner.account = account
    owner.entries = _LISTED[1:]
    panel._switch_tab(1)
    sent: int = len(owner.sent())
    _keys(panel, "undo", "undo")

    assert _said(panel).startswith("Nie ma czego cofnąć na Liście")
    assert len(owner.sent()) == sent


def test_ctrl_z_of_a_watched_episode_survives_the_first_look_at_the_list(
    monkeypatch: pytest.MonkeyPatch, owner: _Editing
) -> None:
    owner.account = 5
    panel: StateController = _panel(monkeypatch, owner)
    panel._mal._undo.append(removal([_LISTED[0]], _NOW))
    panel._mal.changed()

    assert len(panel._mal._undo) == 1
    panel.close()


def test_a_notice_shown_in_one_panel_leaves_the_other_at_its_next_reading(
    monkeypatch: pytest.MonkeyPatch, owner: _Editing
) -> None:
    first: StateController = _panel(monkeypatch, owner)
    second: StateController = _panel(monkeypatch, owner)
    owner.notices = (_notice(7, "Red Cat"), _notice(8, "Blue Sea"))
    first._mal.changed()
    second._mal.changed()
    assert _said(first).startswith("Red Cat")
    second._mal.changed()

    assert _said(second).startswith("Blue Sea")
    first._mal.changed()
    assert _said(first).startswith("Red Cat")
    _keys(first, "down")
    assert _said(first) == ""
    first.close()
    second.close()


def test_escape_saves_the_shown_values_as_one_change_with_one_undo(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter", "right", "right", "right", "left", "down", "text:1", "text:4", "escape")

    assert panel._mal._form is None
    assert _edits(owner) == [{"status": "on_hold", "score": 4}]
    assert _said(panel).startswith(f"Alpha · Odłożone · ocena 4 · {_UNDO}")
    _keys(panel, "undo")
    assert owner.listed("Alpha") == (MalStatus.CURRENT, 8, 2)
    _keys(panel, "undo")
    assert _said(panel).startswith("Nie ma czego cofnąć na Liście")


def _click_tab(controller: StateController) -> None:
    controller.handle_key(tab_key(2))
    assert controller._tab == 2


def _open_library(controller: StateController) -> None:
    controller.show_library({})


@pytest.mark.parametrize(
    "leave",
    [_click_tab, _open_library, StateController.show_processing, StateController.suspend, StateController.close],
)
def test_every_way_out_of_the_form_saves_what_it_shows(
    panel: StateController, owner: _Editing, leave: Callable[[StateController], None]
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter", "down", "text:9")
    leave(panel)

    assert panel._mal._form is None
    assert _edits(owner) == [{"score": 9}]
    panel._mal.enter()
    assert panel._mal._speech.current() == Message("", "Alpha", f" · ocena 9 · {_UNDO}")


@pytest.mark.parametrize("leave", [_click_tab, StateController.close])
def test_leaving_an_untouched_form_sends_nothing(
    panel: StateController, owner: _Editing, leave: Callable[[StateController], None]
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter")
    leave(panel)

    assert owner.sent() == []
    assert panel._mal._form is None


def test_a_closing_panel_waits_until_the_resident_has_the_last_change(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _Editing = _Editing()
    panel: StateController = _panel(monkeypatch, owner)
    _on(panel, "Alpha")
    slow: Callable[[Mapping[str, Any]], Mapping[str, object]] = owner._change

    def change(payload: Mapping[str, Any]) -> Mapping[str, object]:
        time.sleep(0.2)
        return slow(payload)

    monkeypatch.setattr(owner, "_change", change)
    monkeypatch.setattr(panel._mal, "_run", lambda job: threading.Thread(target=job, daemon=True).start())
    _keys(panel, "enter", "down", "text:9")
    panel.close()

    assert owner.listed("Alpha") == (MalStatus.CURRENT, 9, 2)


_WAYS_OUT: Final[tuple[Callable[[StateController], object], ...]] = (
    lambda controller: controller.handle_key(tab_key(2)),
    _open_library,
    StateController.show_processing,
    lambda controller: controller._show_subscription_list(None, ""),
    StateController.suspend,
)


@pytest.mark.parametrize("leave", _WAYS_OUT)
@pytest.mark.parametrize(("answer", "score"), [("enter", 9), ("escape", 8)])
def test_a_form_that_met_a_change_from_mal_keeps_the_owner_on_the_list_until_answered(
    panel: StateController, owner: _Editing, leave: Callable[[StateController], object], answer: str, score: int
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter", "down", "text:9")
    owner.phone("Alpha", progress=9)
    panel._mal.changed()
    leave(panel)
    leave(panel)

    assert panel._tab == 1
    assert owner.sent() == []
    assert "Alpha · zmieniono na MAL, nic nie zapisano · zapisać to, co widać?" in _frame(panel)
    _keys(panel, answer)
    assert panel._mal._form is None
    assert owner.listed("Alpha") == (MalStatus.CURRENT, score, 9)
    assert ("nic nie zapisano" in _said(panel)) is (answer == "escape")
    leave(panel)
    assert panel._mal._open is None


@pytest.mark.parametrize("leave", _WAYS_OUT)
def test_a_form_of_more_than_20_entries_keeps_the_owner_on_the_list_until_answered(
    monkeypatch: pytest.MonkeyPatch, leave: Callable[[StateController], object]
) -> None:
    owner: _Editing = _Editing(tuple(_entry(n, f"Title {n:03}", updated=n) for n in range(1, 26)))
    panel: StateController = _panel(monkeypatch, owner)
    _keys(panel, "text:a", "enter", "down", "text:7")
    leave(panel)

    assert panel._tab == 1
    assert owner.sent() == []
    assert "Zmienić 25 wpisów?" in _frame(panel)
    _keys(panel, "enter")
    assert {owner.listed(row.title.name)[1] for row in owner.entries} == {7}
    panel.close()


def test_a_form_whose_change_mal_replaced_says_so_before_it_lets_the_owner_leave(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter", "down", "down", "right")
    owner.phone("Alpha", progress=9)
    panel._mal.changed()
    panel.handle_key(tab_key(2))
    assert panel._tab == 1
    assert "Alpha · zmieniono na MAL · twoja zmiana nie weszła, widać wartości z MAL" in _frame(panel)
    panel.handle_key(tab_key(2))

    assert panel._tab == 2
    assert owner.sent() == []


def test_a_form_of_an_entry_that_left_the_list_says_so_before_it_lets_the_owner_leave(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter", "down", "text:9")
    owner._store((), (1,))
    panel._mal.changed()
    panel.handle_key(tab_key(2))

    assert (panel._tab, panel._mal._form) == (1, None)
    assert _said(panel) == "Tytułu nie ma już na liście"


def test_a_found_title_added_on_the_phone_meanwhile_asks_before_it_takes_the_score(
    panel: StateController, owner: _Editing
) -> None:
    _keys(panel, "text:n", "text:kuroi", "enter", "enter", "down", "text:8")
    row: ListRow = owner.outside[0]
    owner._store([replace(row, listed=MalListed(MalStatus.CURRENT, 0, 4, updated_at=_NOW))])
    panel._mal.changed()
    _keys(panel, "escape")
    assert owner.sent() == []
    assert tuple(_form(panel).values()) == ("Oglądam", "8", "4/12")
    assert "zapisać to, co widać?" in _frame(panel)
    _keys(panel, "enter")

    assert owner.listed("Kuroi Tokei") == (MalStatus.CURRENT, 8, 4)


@pytest.mark.parametrize("columns", [69, 72, 74, 120])
def test_the_first_change_of_a_new_entry_moves_nothing_in_its_form(
    panel: StateController, owner: _Editing, tmp_path: Path, columns: int
) -> None:
    owner.outside = tuple(
        replace(row, title=replace(row.title, picture_url=f"https://cdn.myanimelist.net/{row.title.mal_id}.jpg"))
        for row in owner.outside
    )
    _with_covers(panel, owner, tmp_path)
    _keys(panel, "text:n", "text:kuroi", "enter", "enter")

    def places() -> list[tuple[int, int]]:
        _frame(panel, columns, 20)
        lines: list[str] = _frame(panel, columns, 20).splitlines()
        marks: tuple[str, ...] = (NATIVE_IMAGE_ANCHOR, "Oglądam", "brak · 1")
        return [(row, line.index(mark)) for row, line in enumerate(lines) for mark in marks if mark in line]

    before: list[tuple[int, int]] = places()
    _keys(panel, "left")

    assert "Esc zapisz i wróć" in _frame(panel)
    assert len(before) >= 2
    assert places() == before


def _end_resident(controller: StateController) -> None:
    session: Any = SimpleNamespace(command=lambda _kind: {"subscriptions": []}, library=lambda: (), close=lambda: None)
    controller._receive(session, {"event": "state_changed", "payload": {"shutting_down": True}})


@pytest.mark.parametrize("keys", [(), ("enter",), ("enter", "down", "text:9", "enter")])
def test_a_panel_without_an_unsaved_form_closes_with_the_resident(
    panel: StateController, owner: _Editing, keys: tuple[str, ...]
) -> None:
    _on(panel, "Alpha")
    _keys(panel, *keys)
    _end_resident(panel)
    calls: int = len(owner.calls)

    assert panel.finished()
    panel.close()
    assert len(owner.calls) == calls


@pytest.mark.parametrize(("answer", "score"), [("enter", 9), ("escape", 8)])
def test_a_panel_with_an_unsaved_form_outlives_the_resident_until_answered(
    panel: StateController, owner: _Editing, answer: str, score: int
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "enter", "down", "text:8", "text:9")
    calls: int = len(owner.calls)
    _end_resident(panel)
    assert not panel.finished()
    assert "Proces w tle się zakończył · zmiana nie poszła · zapis uruchomi go ponownie" in _frame(panel)
    assert "Enter zapisz · Esc wyjdź bez zapisu" in _frame(panel)
    _keys(panel, "up", "down", "escape")
    assert not panel.finished()
    assert len(owner.calls) == calls
    _keys(panel, answer)

    assert panel.finished()
    assert owner.listed("Alpha") == (MalStatus.CURRENT, score, 2)


def test_a_change_that_missed_the_ended_resident_stays_on_the_screen_until_a_key(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha")
    _end_resident(panel)
    calls: int = len(owner.calls)
    _keys(panel, "text:+")

    assert len(owner.calls) == calls
    assert not panel.finished()
    assert _said(panel).startswith("Brak połączenia z procesem w tle · zmiana nie weszła")
    _keys(panel, "down")
    assert panel.finished()


@pytest.mark.parametrize("key", [tab_key(2), tab_key(4), _AUTOMATION_KEY, "tab", "text:u"])
def test_no_key_reaches_a_resident_that_ended_while_a_missed_change_is_on_the_screen(
    panel: StateController, owner: _Editing, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions: list[str] = []
    _on(panel, "Alpha")
    _end_resident(panel)
    _keys(panel, "text:+")
    monkeypatch.setattr(owner, "new_session", lambda: sessions.append("new"))
    monkeypatch.setattr(panel, "_command", lambda kind, payload: sessions.append(kind))

    assert panel.handle_key(key) is StateResult.CONTINUE
    assert sessions == []
    assert panel.finished()


def test_a_question_about_many_entries_after_the_end_of_the_resident_names_their_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner: _Editing = _Editing(tuple(_entry(n, f"Title {n:03}", updated=n) for n in range(1, 26)))
    panel: StateController = _panel(monkeypatch, owner)
    _keys(panel, "text:a", "enter", "down", "text:7")
    _end_resident(panel)

    assert "25 wpisów" in _frame(panel)
    _keys(panel, "escape")
    assert owner.sent() == []
    panel.close()


@pytest.mark.parametrize("opened", [("enter",), ("text:/",), ("text:n",)])
def test_keys_of_the_whole_panel_do_nothing_in_the_form_and_in_the_fields(
    panel: StateController, owner: _Editing, opened: tuple[str, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[str] = []
    monkeypatch.setattr(panel, "_command", lambda kind, payload: commands.append(kind))
    _keys(panel, *opened)
    results: set[StateResult] = {
        panel.handle_key(key) for key in ("tab", "text:o", "text:k", "text:l", "text:m", "text:u", "text:?")
    }

    assert results == {StateResult.CONTINUE}
    assert (commands, panel._log, panel._help, panel._tab) == ([], None, False, 1)
    assert owner.sent() == []


def test_keys_of_the_whole_panel_work_on_the_list(
    panel: StateController, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    commands: list[str] = []
    monkeypatch.setattr(panel, "_command", lambda kind, payload: commands.append(kind))
    monkeypatch.setattr("anishift.cli.interactive.state.log_path", lambda: tmp_path / "log.jsonl")

    assert panel.handle_key("text:o") is StateResult.CONTINUE
    assert commands == ["set_auto"]
    assert panel.handle_key("text:k") is StateResult.COVERS
    assert panel.handle_key("text:m") is StateResult.MANUAL
    assert panel.handle_key("text:u") is StateResult.SETTINGS
    panel.handle_key("text:l")
    assert panel._log is not None
    _keys(panel, "escape", "text:?")
    assert "Usuwa wpis z listy MyAnimeList" in _frame(panel)
    _keys(panel, "escape", "tab")
    assert panel._tab == 2


def test_marked_entries_open_a_form_where_every_row_starts_unchanged(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Alpha")
    _keys(panel, "space", "down", "down", "down", "space", "enter")
    assert "Lista \u203a Zaznaczone: 2" in _frame(panel)
    assert set(_form(panel).values()) == {"bez zmian"}
    _keys(panel, "left", "down", "left", "down", "left", "backspace")
    assert set(_form(panel).values()) == {"bez zmian"}
    panel.handle_key("enter")
    assert owner.sent() == []

    _keys(panel, "enter", "down", "text:7", "enter")

    assert (owner.listed("Alpha"), owner.listed("Delta")) == (
        (MalStatus.CURRENT, 7, 2),
        (MalStatus.COMPLETED, 7, 1),
    )


@pytest.mark.parametrize(
    ("keys", "alpha", "delta", "shown"),
    [
        (
            ("down", "down", "text:9"),
            (MalStatus.CURRENT, 8, 9),
            (MalStatus.COMPLETED, None, 1),
            ("bez zmian", "bez zmian", "9"),
        ),
        (
            ("down", "down", "right"),
            (MalStatus.CURRENT, 8, 0),
            (MalStatus.CURRENT, None, 0),
            ("bez zmian", "bez zmian", "0"),
        ),
        (
            ("right", "right"),
            (MalStatus.COMPLETED, 8, 13),
            (MalStatus.COMPLETED, None, 1),
            ("Obejrzane", "bez zmian", "pełna liczba"),
        ),
        (
            ("right", "right", "right"),
            (MalStatus.ON_HOLD, 8, 2),
            (MalStatus.ON_HOLD, None, 1),
            ("Odłożone", "bez zmian", "bez zmian"),
        ),
        (
            ("right", "right", "down", "down", "text:1"),
            (MalStatus.CURRENT, 8, 1),
            (MalStatus.CURRENT, None, 1),
            ("Oglądam", "bez zmian", "1"),
        ),
        (
            ("down", "right", "right"),
            (MalStatus.CURRENT, 1, 2),
            (MalStatus.COMPLETED, 1, 1),
            ("bez zmian", "1", "bez zmian"),
        ),
    ],
)
def test_the_form_of_marked_entries_keeps_what_each_of_them_has(  # noqa: PLR0913, PLR0917
    panel: StateController,
    owner: _Editing,
    keys: tuple[str, ...],
    alpha: tuple[object, ...],
    delta: tuple[object, ...],
    shown: tuple[str, ...],
) -> None:
    _on(panel, "Alpha")
    _keys(panel, "space", "down", "down", "down", "space", "enter", *keys)
    assert tuple(_form(panel).values()) == shown
    panel.handle_key("enter")

    assert (owner.listed("Alpha"), owner.listed("Delta")) == (alpha, delta)


def test_the_form_of_more_than_20_entries_asks_before_it_saves(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _Editing = _Editing(tuple(_entry(n, f"Title {n:03}", updated=n) for n in range(1, 26)))
    panel: StateController = _panel(monkeypatch, owner)
    _keys(panel, "text:a", "enter", "down", "text:7", "enter")
    assert "Zmienić 25 wpisów?" in _frame(panel)
    assert "Enter zapisz · Esc wyjdź bez zapisu" in _frame(panel)
    _keys(panel, "right", "escape")
    assert "Zmienić 25 wpisów?" in _frame(panel)
    assert owner.sent() == []
    _keys(panel, "enter")

    assert {owner.listed(row.title.name)[1] for row in owner.entries} == {8}
    assert panel._mal._form is None
    panel.close()


def test_escape_at_the_question_leaves_the_form_without_saving_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _Editing = _Editing(tuple(_entry(n, f"Title {n:03}", updated=n) for n in range(1, 26)))
    panel: StateController = _panel(monkeypatch, owner)
    _keys(panel, "text:a", "enter", "down", "text:7", "escape", "escape")

    assert owner.sent() == []
    assert panel._mal._form is None
    assert _said(panel) == "Nic nie zapisano · 25 wpisów bez zmian"
    panel.close()


@pytest.mark.parametrize("columns", [120, 60])
def test_a_click_chooses_in_the_form_and_never_saves(panel: StateController, owner: _Editing, columns: int) -> None:
    _on(panel, "Alpha")
    panel.handle_key("enter")
    _click(panel, "Status", "Odłożone", columns)
    _click(panel, "Ocena", "4", columns)
    for _ in range(9):
        _click(panel, "Odcinki", "+", columns)
    assert tuple(_form(panel).values()) == ("Odłożone", "4", "11/13")
    _click(panel, "Odcinki", "\u2212", columns)
    _click(panel, "Ocena", "brak", columns)
    _click(panel, "Odcinki", "+", columns)

    assert tuple(_form(panel).values()) == ("Odłożone", "brak", "11/13")
    assert owner.sent() == []
    assert panel.select(2) is False


def test_n_searches_mal_and_adds_a_title_only_after_the_form_is_saved(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Charlie")
    _keys(panel, "text:n", "text:k", "text:u", "enter")
    assert "Wpisz co najmniej 3 litery" in _frame(panel)
    assert "Szukaj w MyAnimeList: ku" in _frame(panel)
    _keys(panel, "text:roi", "enter")
    frame: str = _frame(panel)
    assert "Szukanie w MyAnimeList · kuroi" in frame
    assert "Wyniki: 3" in frame
    assert "Na liście" in frame
    assert "[ ]" not in frame
    assert owner.calls[-1] == ("list_find", {"kind": "anime", "text": "kuroi"}, 120.0)

    _keys(panel, "enter")
    assert tuple(_form(panel).values()) == ("Planowane", "brak", "0/12")
    assert "Enter dodaj na listę · Esc wróć bez dodania" in _frame(panel)
    _keys(panel, "escape")
    assert owner.sent() == []
    assert _said(panel) == "Kuroi Tokei · nie dodano na listę"
    _keys(panel, "enter", "down", "text:8")
    assert "Esc zapisz i wróć" in _frame(panel)
    _keys(panel, "escape")

    assert owner.sent() == [
        (
            "list_add_many",
            {
                "kind": "anime",
                "changes": [
                    {"mal_id": 21, "edit": encode_view(EntryEdit(status=MalStatus.PLANNED, score=8, progress=0))}
                ],
            },
        )
    ]
    assert _said(panel).startswith(f"Dodano Kuroi Tokei · Planowane · ocena 8 · {_UNDO}")
    assert "Planowane" in _line(panel, "Kuroi Tokei")
    _keys(panel, "undo")
    assert _said(panel).startswith("Cofnięto dodanie: Kuroi Tokei")
    assert all(row.title.mal_id != 21 for row in owner.entries)
    _keys(panel, "escape")
    assert _names(panel)[panel._mal._view.cursor] == "Charlie"


def test_a_held_ctrl_z_takes_back_only_the_newest_change(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Alpha")
    _keys(panel, "text:1", "text:2", "text:3", "undo")
    for _ in range(10):
        panel.handle_key("undo")
    assert owner.listed("Alpha")[1] == 2
    assert _said(panel).startswith("Przytrzymane Ctrl+Z cofa jedną zmianę")
    _keys(panel, "undo")

    assert owner.listed("Alpha")[1] == 1


def test_a_found_title_enters_the_list_only_through_its_form(panel: StateController, owner: _Editing) -> None:
    _keys(panel, "text:n", "text:kuroi", "enter")
    for key in ("text:9", "text:c", "text:-", "text:+"):
        panel.handle_key(key)
        assert "Kuroi Tokei · najpierw dodaj na listę: Enter" in _said(panel)
    _keys(panel, "delete", "delete", "space", "text:a")

    assert owner.sent() == []


def test_a_found_title_already_on_the_list_opens_its_own_entry(panel: StateController, owner: _Editing) -> None:
    _keys(panel, "text:n", "text:echo", "enter")
    assert "Odłożone" in _line(panel, "Echo")
    _keys(panel, "enter")
    assert tuple(_form(panel).values()) == ("Odłożone", "brak", "3/12")
    _keys(panel, "down", "text:7", "enter")

    assert [kind for kind, _payload in owner.sent()] == ["list_change_many"]
    assert owner.listed("Echo") == (MalStatus.ON_HOLD, 7, 3)


def test_the_search_says_that_it_runs_that_it_failed_and_that_it_found_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner: _Editing = _Editing()
    jobs: _Jobs = _Jobs()
    panel: StateController = _panel(monkeypatch, owner, jobs)
    jobs.finish()
    _keys(panel, "text:n", "text:zzz", "enter")
    assert "Szukam w MyAnimeList…" in _frame(panel)
    jobs.finish()
    assert "Nic nie znaleziono" in _frame(panel)
    owner.failures["list_find"] = ControlError(
        "no", code=ControlErrorCode.REFUSED, reason=ListRefusal.UNAVAILABLE.value, answered=True
    )
    _keys(panel, "text:n", "enter")
    jobs.finish()
    assert "MyAnimeList nie odpowiada" in _frame(panel)
    owner.failures.clear()
    _keys(panel, "text:n", "enter", "escape")
    jobs.finish()

    assert panel._mal._view.found is None
    assert "Alpha" in _frame(panel)
    panel.close()


def _notice(number: int, name: str, code: NoticeCode = NoticeCode.REFUSED) -> Notice:
    title = _entry(number, f"{name} no Monogatari", english=name).title
    return Notice(code, _NOW, title, number)


def test_every_notice_is_shown_once_with_its_title_and_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _Editing = _Editing()
    owner.notices = (_notice(0, "Old Song"), _notice(41, "Blue Sea", NoticeCode.MAL_WON), _notice(42, "Red Cat"))
    panel: StateController = _panel(monkeypatch, owner)
    seen: list[str] = []
    for _ in range(5):
        seen.append(_said(panel))
        assert _said(panel) == seen[-1]
        panel._mal.changed()
        panel.handle_key("down")

    assert seen == [
        "Old Song · MyAnimeList odrzucił zmianę · wróciła poprzednia wartość",
        "Blue Sea · Nowsza zmiana na MyAnimeList zastąpiła zmianę z AniShift",
        "Red Cat · MyAnimeList odrzucił zmianę · wróciła poprzednia wartość",
        "",
        "",
    ]
    assert [payload for kind, payload, _timeout in owner.calls if kind == "list_notices_seen"] == [
        {"number": 0},
        {"number": 41},
        {"number": 42},
    ]
    assert not owner.notices
    owner.notices = (_notice(50, "New Key"),)
    panel._mal.changed()
    assert _said(panel).startswith("New Key")
    panel.close()


def test_a_notice_waits_until_the_answer_to_a_key_was_read(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Alpha")
    panel.handle_key("text:+")
    owner.notices = (_notice(7, "Red Cat"),)
    panel._mal.changed()
    assert _said(panel).startswith("Alpha · 3/13")
    assert "list_notices_seen" not in owner.kinds()
    panel.handle_key("down")

    assert _said(panel).startswith("Red Cat · MyAnimeList odrzucił")


@pytest.mark.parametrize("presses", [1, 3])
def test_a_change_without_a_resident_is_told_and_leaves_the_screen(
    monkeypatch: pytest.MonkeyPatch, presses: int
) -> None:
    owner: _Editing = _Editing()
    jobs: _Jobs = _Jobs()
    panel: StateController = _panel(monkeypatch, owner, jobs)
    jobs.finish()
    _on(panel, "Alpha")
    owner.unreachable = True
    _keys(panel, *["text:+"] * presses)
    assert f"{2 + presses}/13" in _line(panel, "Alpha")
    jobs.finish()

    words: str = "zmiana nie weszła" if presses == 1 else "zmiany nie weszły: 3"
    assert _said(panel) == f"Brak połączenia z procesem w tle · {words}"
    assert "2/13" in _line(panel, "Alpha")
    owner.unreachable = False
    panel.handle_key("undo")
    assert _said(panel).startswith("Nie ma czego cofnąć")
    panel.close()


def test_too_many_windows_are_named_on_the_list_and_in_the_sign_in(panel: StateController, owner: _Editing) -> None:
    full: ControlError = ControlError("full", code=ControlErrorCode.REFUSED, reason=TOO_MANY_CONNECTIONS, answered=True)
    sentence: str = "Za dużo otwartych okien AniShift · zamknij jedno z nich"
    said: list[str] = []
    account: MalAccount = MalAccount(
        cast("ResidentSession", owner), lambda text, _style: said.append(text), has_client_id=lambda: True, run=_now
    )
    owner.failures |= {"list_change_many": full, "list_login": full}
    _on(panel, "Alpha")
    _keys(panel, "text:9")
    account.sign_in()

    assert _said(panel) == f"Zmiana nie weszła · Alpha · {sentence}"
    assert said[-1] == f"✗ {sentence}"
    owner.failures = {"list_status": full}
    panel._mal.changed()
    _keys(panel, "down")
    assert _said(panel) == sentence


@pytest.mark.parametrize("columns", [80, 120])
def test_a_connection_cut_before_the_change_entered_says_that_it_did_not(
    panel: StateController, owner: _Editing, columns: int
) -> None:
    _on(panel, "Alpha")
    owner.lose = "before"
    panel.handle_key("text:+")

    assert _said(panel, columns).startswith("Połączenie z procesem w tle zerwane · zmiana nie weszła")
    assert "2/13" in _line(panel, "Alpha")
    assert len(owner.sent()) == 1


def test_a_connection_cut_after_the_change_entered_keeps_it_and_never_repeats_it(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha")
    owner.lose = "after"
    panel.handle_key("text:+")

    assert owner.listed("Alpha")[2] == 3
    assert len(owner.sent()) == 1
    assert "3/13" in _line(panel, "Alpha")
    assert _said(panel).startswith(f"Alpha · 3/13 · {_UNDO}")
    owner.lose = ""
    panel.handle_key("undo")
    assert owner.listed("Alpha")[2] == 2


def test_a_cut_connection_that_does_not_come_back_leaves_the_outcome_open(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Alpha")
    owner.lose = "after"
    owner.failures["list_status"] = ControlError("gone", code=ControlErrorCode.REFUSED)
    panel.handle_key("text:+")

    assert _said(panel).startswith("Brak połączenia z procesem w tle · nie wiadomo, czy zmiana weszła")
    assert "2/13" in _line(panel, "Alpha")
    owner.failures.clear()
    panel._mal.changed()
    assert "3/13" in _line(panel, "Alpha")


def test_an_answered_revision_is_not_read_again_but_a_newer_one_is(panel: StateController, owner: _Editing) -> None:
    _on(panel, "Alpha")
    panel.handle_key("text:+")
    reads: int = owner.kinds().count("list_show")
    session: ResidentSession = cast("ResidentSession", owner)
    panel._receive(session, {"event": "list_changed", "payload": {"revision": owner.revision}})
    assert owner.kinds().count("list_show") == reads
    panel._receive(session, {"event": "list_changed", "payload": {"revision": owner.revision + 1}})
    assert owner.kinds().count("list_show") == reads + 1
    owner.revision = 1
    panel._mal.changed()
    panel._receive(session, {"event": "list_changed", "payload": {"revision": 2}})

    assert owner.kinds().count("list_show") == reads + 3


@pytest.mark.parametrize("columns", [80, 120])
def test_a_long_title_shortens_instead_of_the_rest_of_the_message(
    monkeypatch: pytest.MonkeyPatch, columns: int
) -> None:
    owner: _Editing = _Editing((_entry(1, "Shiroi Kage no Monogatari " * 5, progress=11, parts=12),))
    panel: StateController = _panel(monkeypatch, owner)
    panel.handle_key("text:+")
    assert _said(panel, columns).startswith("Shiroi Kage no")
    assert f"… · 12/12 · Obejrzane · oceń cyfrą 1\u20130 · {_UNDO}" in _said(panel, columns)
    panel.handle_key("delete")
    assert _said(panel, columns).endswith("…? Daty i notatki z MAL przepadną · Del jeszcze raz")
    assert Message("Usunąć ", "Shiroi Kage no Monogatari", "?").fitted(20) == "Usunąć Shiroi Kage…?"
    panel.close()


def test_the_undo_hint_of_a_message_answers_the_mouse(panel: StateController) -> None:
    panel.handle_key("text:+")
    frame: Text = panel.render(120, 32)
    lines: list[str] = frame.plain.splitlines()
    row: int = next(index for index, line in enumerate(lines) if _UNDO in line)

    assert click_at(frame, TextPoint(row, lines[row].index(_UNDO))) == Click(ClickKind.KEY, key="undo")


def test_the_footer_names_the_most_important_keys_and_shortens_like_the_others(panel: StateController) -> None:
    footer: tuple[str, ...] = pack_footer(footer_segments(panel._actions()), 116)
    shown: str = " · ".join(footer)

    assert shown == (
        "+ \u2212 odcinek · 1\u20130 ocena · C obejrzane · Enter edytuj · Space zaznacz"
        " · F filtr · T sortowanie · / szukaj · G mangi · W kolumny · ? klawisze · Esc wróć"
    )
    narrow: tuple[str, ...] = pack_footer(footer_segments(panel._actions()), 50)
    assert narrow[0].startswith("+ \u2212 odcinek · 1\u20130 ocena")
    assert narrow[-1].endswith("? klawisze · Esc wróć")
    assert len(narrow) == 2


def test_the_help_describes_every_key_with_the_words_of_the_list(panel: StateController) -> None:
    actions = [
        action
        for screen in (
            *(list_actions(MalKind.ANIME, listed=listed) for listed in (True, False)),
            *(found_actions(MalKind.ANIME, row) for row in (None, _LISTED[0], _OUTSIDE[0])),
        )
        for action in screen.listed
    ]
    panel.handle_key("text:?")
    frame: str = _frame(panel, 120, 44)

    assert {("Del", "usuń z listy"), ("Ctrl+Z", "cofnij"), ("Space", "zaznacz"), ("N", "dodaj")} <= set(actions)
    shown: tuple[tuple[str, str], ...] = list_actions(MalKind.ANIME, listed=True).listed
    for action in shown:
        assert " ".join(action) in " ".join(frame.split())
    for action, sentence in WORDS[MalKind.ANIME].descriptions.items():
        assert action in actions
        assert action not in shown or sentence in " ".join(frame.split())
    assert "Usuwa wpis z listy MyAnimeList po drugim naciśnięciu" in frame
    assert "P objęło kilka" not in frame


def test_an_empty_list_offers_only_the_keys_that_work(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _Editing = _Editing(())
    panel: StateController = _panel(monkeypatch, owner)
    for key in ("text:+", "text:-", "text:5", "text:c", "enter", "space", "text:a", "delete", "undo"):
        panel.handle_key(key)

    assert owner.sent() == []
    assert "F filtr · T sortowanie · / szukaj · G mangi · W kolumny · ? klawisze · Esc wróć" in _frame(panel)
    panel.close()


def test_a_question_survives_neither_the_loss_of_its_entry_nor_a_visit_elsewhere(
    panel: StateController, owner: _Editing
) -> None:
    _on(panel, "Bravo")
    panel.handle_key("delete")
    owner.entries = tuple(row for row in owner.entries if row.title.name != "Bravo")
    panel._mal.changed()
    _keys(panel, "delete")
    assert _said(panel).startswith("Zniknął wpis: Bravo · nie ma go już na liście")
    _keys(panel, "delete")
    assert _said(panel).startswith("Usunąć Charlie?")
    _keys(panel, "right", "left", "delete")

    assert owner.sent() == []


def test_100_marked_entries_change_with_one_command(monkeypatch: pytest.MonkeyPatch) -> None:
    owner: _Editing = _Editing(_shows(100))
    owner.connection = ListConnection.OFFLINE
    panel: StateController = _panel(monkeypatch, owner)
    _keys(panel, "text:a", "text:1", "text:1")

    assert len(owner.sent()) == 1
    assert {row.listed.score for row in owner.entries if row.listed is not None} == {1}
    panel.handle_key("undo")
    assert _said(panel).startswith("Cofnąć zmianę w 90 wpisach? Ctrl+Z jeszcze raz")
    panel.handle_key("undo")
    assert len(owner.sent()) == 1
    _keys(panel, "undo")
    assert [row.listed.score for row in owner.entries if row.listed is not None] == [n % 11 for n in range(1, 101)]
    assert _said(panel).startswith("Cofnięto: ")
    panel.close()


def test_a_form_opened_before_midnight_keeps_the_moment_of_its_save(
    monkeypatch: pytest.MonkeyPatch, owner: _Editing
) -> None:
    moments: list[datetime] = [_NOW]
    panel: StateController = _panel(monkeypatch, owner)
    monkeypatch.setattr(panel._mal, "_clock", lambda: moments[0])
    _keys(panel, "enter", "down", "text:9")
    moments[0] += timedelta(minutes=5)
    panel.handle_key("enter")

    assert panel._mal._undo[0].at == _NOW + timedelta(minutes=5)
    panel.close()
