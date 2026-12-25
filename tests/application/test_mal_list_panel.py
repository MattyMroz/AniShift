from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any, Final

import pytest
from conftest import HANG_GUARD_S
from mal_list_support import BOOK, NEW, OTHER, SHOW, World
from test_library_series import _downloaded, _ready
from test_mal_list_resident import _Resident

from anishift.application import WATCH_STATE_FILE_NAME, WatchState, WatchStateStore
from anishift.application.mal_list.types import EntryKey, ListConnection
from anishift.cli.interactive.mal_list import WatchedAnswer
from anishift.cli.interactive.state import StateController
from anishift.cli.resident import ResidentSession
from anishift.platform.local_control import ControlClient, ControlError, ControlErrorCode, connect
from anishift.services.mal import MalKind, MalStatus

pytestmark = pytest.mark.integration

_LONG: Final[EntryKey] = (MalKind.ANIME, 21)
_CUT: Final[ControlError] = ControlError("cut", code=ControlErrorCode.REFUSED)


class _Panel:
    def __init__(self, world: World, state_dir: Path, root: Path) -> None:
        self.world: World = world

        def reach() -> ControlClient:
            client: ControlClient | None = connect(state_dir)
            if client is None:
                raise ControlError("gone", code=ControlErrorCode.REFUSED)
            return client

        self.state: StateController = StateController(ResidentSession(root, reach), lambda: None)
        self.state.handle_key("left")
        world.wait(lambda: bool(self.state._mal._view.shown))
        self.settle()
        self.keys("mal_filter:all")

    def keys(self, *keys: str) -> None:
        for key in keys:
            self.state._mal._pressed = ("", 0.0)
            self.state.handle_key(key)

    def on(self, key: EntryKey) -> None:
        self.keys("home")
        shown: list[int] = [row.title.mal_id for row in self.state._mal._view.shown]
        self.keys(*["down"] * shown.index(key[1]))

    def settle(self) -> None:
        self.world.wait(lambda: not self.state._mal._working and not self.state._mal._refreshing)

    def shown(self, key: EntryKey) -> tuple[MalStatus | None, int, int] | None:
        row = self.state._mal._view.rows.get(key[1])
        if row is None or row.listed is None:
            return None
        return row.listed.status, row.listed.score or 0, row.listed.progress or 0

    def said(self) -> str:
        lines: list[str] = self.state.render(120, 32).plain.splitlines()
        keys: int = next(index for index, line in enumerate(lines) if line.strip().startswith(("+ ", "Enter ")))
        return lines[keys - 4].strip()

    def close(self) -> None:
        self.state.close()
        self.state._thread.join(HANG_GUARD_S)


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    opened: World = World(tmp_path / "mal", started=False)
    opened.server.put(_LONG, "Hoshi no Uta", listed={"status": "plan_to_watch", "num_episodes_watched": 0, "score": 7})
    yield opened
    opened.list.close()


@pytest.fixture
def resident(world: World, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[_Resident]:
    if "downloads" in request.fixturenames:
        request.getfixturevalue("downloads")
    running: _Resident = _Resident(world, tmp_path)
    yield running
    if running._thread.is_alive():
        running.stop()


@pytest.fixture
def panel(world: World, resident: _Resident, tmp_path: Path) -> Iterator[_Panel]:
    opened: _Panel = _Panel(world, resident.state_dir, tmp_path / "workspace")
    yield opened
    opened.close()


def _on_mal(world: World, key: EntryKey) -> tuple[object, object, object] | None:
    entry: dict[str, Any] | None = world.server.listed.get(key)
    return None if entry is None else (entry["status"], entry["score"], entry["num_episodes_watched"])


@pytest.mark.parametrize(
    ("key", "keys", "after"),
    [
        (SHOW, ("text:+",), ("watching", 0, 6)),
        (SHOW, ("text:-",), ("watching", 0, 4)),
        (OTHER, ("text:+",), ("watching", 0, 4)),
        (SHOW, ("text:0",), ("watching", 10, 5)),
        (SHOW, ("text:c", "text:9"), ("completed", 9, 13)),
        (SHOW, ("text:c", "text:-"), ("watching", 0, 12)),
        (SHOW, ("enter", "down", "down", "text:1", "text:3", "enter"), ("watching", 0, 13)),
        (_LONG, ("enter", "down", *["left"] * 7, "enter"), ("plan_to_watch", 0, 0)),
        (SHOW, ("enter", "right", "right", "down", "text:9", "escape"), ("on_hold", 9, 5)),
        (SHOW, ("space", "text:8"), ("watching", 8, 5)),
        (SHOW, ("text:+", "text:8", "undo", "undo"), ("watching", 0, 5)),
        (SHOW, ("delete", "delete"), None),
        (SHOW, ("text:8", "delete", "delete", "undo"), ("watching", 8, 5)),
    ],
)
def test_every_key_ends_on_mal_with_the_value_the_panel_shows(
    panel: _Panel, world: World, key: EntryKey, keys: tuple[str, ...], after: tuple[object, ...] | None
) -> None:
    others: dict[EntryKey, object] = {other: _on_mal(world, other) for other in (SHOW, OTHER, _LONG) if other != key}
    panel.on(key)
    panel.keys(*keys)
    world.wait(lambda: _on_mal(world, key) == after and world.list.waiting == 0)
    panel.settle()

    shown = panel.shown(key)
    assert (None if shown is None else shown[1:]) == (None if after is None else after[1:])
    assert {other: _on_mal(world, other) for other in others} == others
    assert world.list.status().notices == ()


def _read_on_mal(world: World) -> tuple[object, ...]:
    entry: dict[str, Any] = world.server.listed[BOOK]
    return entry["status"], entry["score"], entry["num_chapters_read"], entry.get("num_volumes_read", 0)


def test_manga_keys_end_on_the_manga_list_and_leave_the_anime_with_the_same_number(panel: _Panel, world: World) -> None:
    world.server.titles[BOOK]["num_volumes"] = 9
    panel.keys("text:g")
    world.wait(lambda: panel.shown(BOOK) == (MalStatus.CURRENT, 0, 30))
    panel.settle()
    panel.keys("text:+", "text:8", "text:c")
    world.wait(lambda: _read_on_mal(world) == ("completed", 8, 80, 9) and world.list.waiting == 0)
    panel.keys("undo", "undo", "undo")
    world.wait(lambda: _read_on_mal(world) == ("reading", 0, 30, 0) and world.list.waiting == 0)
    panel.keys("enter", "down", "down", "down", "text:4", "enter")
    world.wait(lambda: _read_on_mal(world) == ("reading", 0, 30, 4) and world.list.waiting == 0)
    panel.settle()

    assert _on_mal(world, SHOW) == ("watching", 0, 5)
    assert world.list.status().notices == ()


@pytest.mark.parametrize(
    ("before", "phone", "keys", "said"),
    [
        ((), 9, ("text:+",), "Kuroi Tokei · MAL ma już 9 · nic nie zmieniono"),
        (("text:+",), 11, ("undo",), "Kuroi Tokei · Tytuł zmieniono na MyAnimeList · zmiana z AniShift nie weszła"),
        ((), 9, ("text:-",), "Kuroi Tokei · Tytuł zmieniono na MyAnimeList · zmiana z AniShift nie weszła"),
        ((), 3, ("text:-",), "Kuroi Tokei · Tytuł zmieniono na MyAnimeList · zmiana z AniShift nie weszła"),
    ],
)
def test_a_relative_key_leaves_a_newer_number_from_the_phone(  # noqa: PLR0913, PLR0917
    panel: _Panel, world: World, before: tuple[str, ...], phone: int, keys: tuple[str, ...], said: str
) -> None:
    panel.on(SHOW)
    panel.keys(*before)
    panel.settle()
    world.settled()
    panel.settle()
    world.server.now += 600
    world.server.phone(SHOW, num_episodes_watched=phone)
    world.server.now += 60
    panel.keys(*keys)
    panel.settle()
    world.settled()
    world.wait(lambda: panel.shown(SHOW) == (MalStatus.CURRENT, 0, phone))
    panel.keys("up")

    assert world.server.progress(SHOW) == phone
    assert panel.said().startswith(said)


def test_a_title_added_on_the_phone_after_the_search_stays_as_the_phone_has_it(panel: _Panel, world: World) -> None:
    panel.keys("text:n", "text:aoi", "enter")
    world.wait(lambda: bool(panel.state._mal._view.shown) and panel.state._mal._view.shown[0].title.mal_id == NEW[1])
    world.server.now += 60
    world.server.phone(NEW, status="completed", score=9, num_episodes_watched=12)
    world.server.now += 60
    panel.keys("enter", "enter")
    panel.settle()
    world.settled()
    world.wait(lambda: panel.shown(NEW) == (MalStatus.COMPLETED, 9, 12))

    assert _on_mal(world, NEW) == ("completed", 9, 12)


@pytest.fixture
def downloads(world: World, tmp_path: Path) -> None:
    world.server.pairs = {501: NEW[1], 502: SHOW[1]}
    (tmp_path / "watch").mkdir()
    WatchStateStore(tmp_path / "watch" / WATCH_STATE_FILE_NAME).save(
        WatchState(
            acquisitions=(_downloaded("a", 501, 3), _downloaded("b", 502, 7)),
            ready_groups=(_ready("a", "Aoi - S01E03"), _ready("b", "Kuroi - S01E07")),
        )
    )


def _outside(panel: _Panel, key: EntryKey) -> bool:
    row = panel.state._mal._view.rows.get(key[1])
    return row is not None and row.listed is None


@pytest.mark.usefixtures("downloads")
def test_a_downloaded_title_outside_the_list_is_added_hidden_and_taken_back_through_the_real_resident(
    panel: _Panel, world: World
) -> None:
    world.wait(lambda: _outside(panel, NEW) and panel.state._mal._view.rows[NEW[1]].title.parts == 12)
    assert panel.state._mal._view.shown[0].title.mal_id == NEW[1]
    assert _on_mal(world, NEW) is None
    panel.on(NEW)
    panel.keys("text:+")
    world.wait(lambda: _on_mal(world, NEW) == ("watching", 0, 1) and world.list.waiting == 0)
    panel.settle()
    panel.keys("undo")
    world.wait(lambda: _on_mal(world, NEW) is None and world.list.waiting == 0)
    world.wait(lambda: _outside(panel, NEW))
    panel.settle()
    panel.keys("delete")
    panel.settle()
    assert panel.shown(NEW) is None
    assert not _outside(panel, NEW)
    assert world.row(NEW) is None
    panel.keys("undo")
    panel.settle()
    assert _outside(panel, NEW)
    row = world.row(NEW)
    assert row is not None
    assert row.listed is None


@pytest.mark.usefixtures("downloads")
def test_an_episode_marked_in_the_library_reaches_mal_and_is_taken_back_on_the_list(
    panel: _Panel, world: World
) -> None:
    told: list[WatchedAnswer] = []
    panel.state._mal.watch(502, 8, told.append)
    world.wait(lambda: _on_mal(world, SHOW) == ("watching", 0, 8) and world.list.waiting == 0)
    world.wait(lambda: bool(told))
    assert told == [WatchedAnswer("Kuroi Tokei · 8/13")]
    panel.settle()
    panel.keys("undo")
    world.wait(lambda: _on_mal(world, SHOW) == ("watching", 0, 5) and world.list.waiting == 0)
    world.server.now += 60
    world.server.phone(SHOW, status="on_hold", num_episodes_watched=9)
    world.server.now += 60
    panel.state._mal.watch(502, 8, told.append)
    world.wait(lambda: panel.shown(SHOW) == (MalStatus.ON_HOLD, 0, 9))
    panel.keys("up")

    assert _on_mal(world, SHOW) == ("on_hold", 0, 9)
    assert panel.said().startswith("Kuroi Tokei · MAL ma już 9 · nic nie zmieniono")


def test_twenty_quick_presses_end_in_one_value_everywhere(panel: _Panel, world: World) -> None:
    panel.on(_LONG)
    for number in range(1, 21):
        panel.keys("text:+")
        assert panel.shown(_LONG) == (MalStatus.CURRENT, 7, number)
    world.wait(lambda: _on_mal(world, _LONG) == ("watching", 7, 20) and world.list.waiting == 0)
    panel.settle()

    assert panel.shown(_LONG) == (MalStatus.CURRENT, 7, 20)
    assert world.list.status().notices == ()
    panel.keys(*["undo"] * 20)
    world.wait(lambda: _on_mal(world, _LONG) == ("plan_to_watch", 7, 0))


def test_a_title_found_with_n_reaches_mal_after_the_form_and_leaves_with_ctrl_z(panel: _Panel, world: World) -> None:
    panel.keys("text:n", "text:aoi", "enter")
    world.wait(lambda: bool(panel.state._mal._view.shown) and panel.state._mal._view.shown[0].title.mal_id == NEW[1])
    panel.keys("enter", "escape")
    assert _on_mal(world, NEW) is None
    panel.keys("enter", "enter")
    world.wait(lambda: _on_mal(world, NEW) == ("plan_to_watch", 0, 0))
    panel.keys("undo")
    world.wait(lambda: _on_mal(world, NEW) is None and world.list.waiting == 0)

    assert panel.shown(NEW) is None


def test_a_change_of_many_and_a_removal_come_back_without_a_network(panel: _Panel, world: World) -> None:
    before: dict[EntryKey, object] = {key: panel.shown(key) for key in (SHOW, OTHER, _LONG)}
    world.server.down = True
    panel.keys("text:a", "text:c", "text:3", "delete", "delete")
    assert {panel.shown(key) for key in before} == {None}
    panel.settle()
    world.wait(lambda: world.list.connection is ListConnection.OFFLINE)
    assert world.list.waiting == 3
    panel.keys("undo", "undo", "undo")
    panel.settle()

    assert {key: panel.shown(key) for key in before} == before
    assert {key: _shown_by_resident(world, key) for key in before} == before
    world.server.down = False
    calls: int = len(world.server.patches)
    world.restart()
    world.settled()
    assert len(world.server.patches) == calls


def _shown_by_resident(world: World, key: EntryKey) -> tuple[MalStatus | None, int, int] | None:
    row = world.row(key)
    if row is None or row.listed is None:
        return None
    return row.listed.status, row.listed.score or 0, row.listed.progress or 0


def test_one_entry_removed_elsewhere_leaves_all_marked_ones_as_they_were(
    panel: _Panel, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    before: dict[EntryKey, object] = {key: panel.shown(key) for key in (SHOW, _LONG)}
    monkeypatch.setattr(panel.state._mal, "changed", lambda *_: None)
    panel.keys("text:a")
    world.list.remove(OTHER)
    panel.keys("text:4")
    panel.settle()

    assert panel.said().startswith("Zmiana nie weszła: 3 wpisy · Shiroi Kage · Tytułu nie ma już na liście")
    assert {key: _shown_by_resident(world, key) for key in (SHOW, _LONG)} == before
    assert {key: panel.shown(key) for key in (SHOW, OTHER, _LONG)} == {**before, OTHER: None}


@pytest.mark.parametrize("entered", [True, False])
def test_a_cut_connection_counts_a_press_once_or_says_that_it_did_not_enter(
    panel: _Panel, world: World, monkeypatch: pytest.MonkeyPatch, *, entered: bool
) -> None:
    call: Callable[..., Mapping[str, object]] = ControlClient.call
    cut: list[str] = []

    def answer(client: ControlClient, kind: str, *arguments: Any, **options: Any) -> Mapping[str, object]:
        if kind != "list_change_many" or cut:
            return call(client, kind, *arguments, **options)
        cut.append(kind)
        if not entered:
            client.close()
        call(client, kind, *arguments, **options)
        client.close()
        raise _CUT

    monkeypatch.setattr(ControlClient, "call", answer)
    panel.on(SHOW)
    panel.keys("text:+")
    world.wait(lambda: bool(cut))
    panel.settle()

    progress: int = 6 if entered else 5
    assert panel.shown(SHOW) == (MalStatus.CURRENT, 0, progress)
    assert panel.said().startswith(
        "Kuroi Tokei · 6/13" if entered else "Połączenie z procesem w tle zerwane · zmiana nie weszła"
    )
    world.settled()
    assert world.server.progress(SHOW) == progress


def test_a_change_after_the_resident_ended_is_told_and_leaves_the_screen(
    panel: _Panel, resident: _Resident, world: World
) -> None:
    resident.stop()
    panel.on(SHOW)
    panel.keys("text:+")
    assert panel.shown(SHOW) in {(MalStatus.CURRENT, 0, 6), (MalStatus.CURRENT, 0, 5)}
    panel.settle()

    assert panel.shown(SHOW) == (MalStatus.CURRENT, 0, 5)
    assert panel.said().startswith("Brak połączenia z procesem w tle · zmiana nie weszła")
    assert world.server.progress(SHOW) == 5


def test_an_unsaved_form_holds_the_panel_open_after_the_real_resident_ended(
    panel: _Panel, resident: _Resident, world: World
) -> None:
    panel.on(SHOW)
    panel.keys("enter", "down", "text:9")
    resident.stop()
    world.wait(lambda: panel.state._finished)
    assert not panel.state.finished()
    assert "Proces w tle się zakończył · zmiana nie poszła" in panel.state.render(120, 32).plain
    panel.keys("enter")
    panel.settle()

    assert not panel.state.finished()
    assert panel.said().startswith("Brak połączenia z procesem w tle · zmiana nie weszła")
    panel.keys("down")
    assert panel.state.finished()
    assert _on_mal(world, SHOW) == ("watching", 0, 5)


def test_a_change_refused_by_mal_is_told_once_with_its_title_and_the_old_value(panel: _Panel, world: World) -> None:
    world.server.refuse["PATCH", SHOW[1]] = 400
    panel.on(SHOW)
    panel.keys("text:+")
    world.wait(lambda: bool(world.list.status().notices))
    panel.keys("up")
    world.wait(lambda: panel.said().startswith("Kuroi Tokei · MyAnimeList odrzucił zmianę"))
    world.wait(lambda: world.list.status().notices == ())
    panel.settle()
    assert panel.shown(SHOW) == (MalStatus.CURRENT, 0, 5)
    panel.keys("up")

    assert panel.said() == ""
