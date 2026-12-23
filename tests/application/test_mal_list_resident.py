from __future__ import annotations

import importlib
import json
import threading
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, cast, get_args

import httpx
import pytest
from mal_list_support import NEW, SHOW, WAIT_S, World
from test_library_series import _downloaded, _followed, _ready
from typer.testing import CliRunner, Result

from anishift.application import WATCH_STATE_FILE_NAME, AppService, InspectedWorkspace, WatchState, WatchStateStore
from anishift.application.mal_list import ListCommands
from anishift.application.mal_list.types import ListConnection
from anishift.cli import watch as cli_watch
from anishift.cli.exit_codes import EXIT_CANCELLED, EXIT_REFUSED
from anishift.cli.mal_list import KindName, StatusName
from anishift.config.settings import Settings
from anishift.platform.local_control import (
    ControlClient,
    ControlError,
    ControlErrorCode,
    ControlRequest,
    ControlResponse,
    connect,
)
from anishift.services.mal import MalKind, MalStatus

pytestmark = pytest.mark.integration

_SHOW: Final[dict[str, object]] = {"kind": "anime", "mal_id": SHOW[1]}


class _Service:
    def __init__(self, world: World, workspace_root: Path) -> None:
        workspace_root.mkdir()
        self.workspace_root: Path = workspace_root
        self.mal_list = world.list
        self.acquisition: None = None
        self.media_probe: None = None

    def discover(self, *, changed_paths: Sequence[Path] | None = None) -> InspectedWorkspace:
        del changed_paths
        return InspectedWorkspace((), ())

    def active_run_ids(self) -> tuple[str, ...]:
        return ()

    def set_background_admission(self, enabled: bool) -> None:
        del enabled

    def drain(self) -> None:
        pass

    def retain_runs(self, run_ids: Sequence[str]) -> None:
        del run_ids

    def current_settings(self) -> Settings:
        return Settings.model_construct()


class _Resident:
    def __init__(self, world: World, root: Path) -> None:
        self.world: World = world
        self.state_dir: Path = root / "watch"
        self._ready: threading.Event = threading.Event()
        service: AppService = cast("AppService", _Service(world, root / "workspace"))
        self._thread: threading.Thread = threading.Thread(
            target=lambda: cli_watch.run_resident(service, state_dir=self.state_dir, on_ready=self._ready.set)
        )
        self._thread.start()
        assert self._ready.wait(WAIT_S)

    def client(self) -> ControlClient:
        client: ControlClient | None = connect(self.state_dir)
        assert client is not None
        return client

    def run(self, *arguments: str) -> dict[str, Any]:
        result: Result = self.invoke(*arguments)
        assert result.exit_code == 0, result.stderr
        return cast("dict[str, Any]", json.loads(result.stdout))

    def invoke(self, *arguments: str) -> Result:
        return CliRunner().invoke(importlib.import_module("anishift.cli.main").app, ["list", *arguments])

    def stop(self) -> None:
        self.world.server.gate.set()
        client: ControlClient = self.client()
        client.call("shutdown")
        client.close()
        self._thread.join(WAIT_S)
        assert not self._thread.is_alive()


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    opened: World = World(tmp_path / "mal", started=False)
    yield opened
    opened.list.close()


@pytest.fixture
def resident(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Resident]:
    running: _Resident = _Resident(world, tmp_path)
    monkeypatch.setattr(cli_watch, "watch_state_dir", lambda: running.state_dir)
    yield running
    running.stop()


def _progress(entry: Mapping[str, Any]) -> int:
    return cast("int", entry["listed"]["progress"])


def test_commands_read_change_add_and_remove_through_the_resident(resident: _Resident) -> None:
    shown: dict[str, Any] = resident.run("show", "--status", "current", "--search", "tokei")
    assert [entry["title"]["name"] for entry in shown["entries"]] == ["Kuroi Tokei"]
    assert not shown["stale"]
    changed: dict[str, Any] = resident.run("set", "11", "--progress", "+1", "--score", "9")
    assert (_progress(changed["entry"]), changed["entry"]["listed"]["score"]) == (6, 9)
    assert _progress(resident.run("set", "11", "--progress", "-2")["entry"]) == 4
    assert _progress(resident.run("set", "11", "--kind", "manga", "--progress", "31")["entry"]) == 31
    assert [entry["title"]["mal_id"] for entry in resident.run("find", "Aoi")["entries"]] == [NEW[1]]
    assert resident.run("add", "13")["entry"]["listed"]["status"] == "planned"
    assert resident.run("remove", "12", "--yes")["entry"] is None
    resident.world.wait(lambda: resident.run("status")["waiting"] == 0)
    assert resident.world.server.progress(SHOW) == 4
    assert {key[1] for key in resident.world.server.listed if key[0] is MalKind.ANIME} == {11, 13}
    assert resident.run("refresh")["lists"][1]["count"] == 1


def test_command_problems_go_to_stderr_with_the_refusal_code(resident: _Resident) -> None:
    missing: Result = resident.invoke("set", "404", "--score", "5")
    assert (missing.exit_code, missing.stdout) == (EXIT_REFUSED, "")
    assert "not on the list" in missing.stderr
    unconfirmed: Result = resident.invoke("remove", "11")
    assert (unconfirmed.exit_code, unconfirmed.stdout) == (EXIT_REFUSED, "")
    assert "--yes" in unconfirmed.stderr
    assert [resident.invoke(*wrong).exit_code for wrong in (["set", "11"], ["set", "11", "--progress", "x"])] == [2, 2]


def test_old_copy_is_shown_offline_with_a_warning(resident: _Resident) -> None:
    resident.run("show")
    resident.world.server.now += 600
    resident.world.server.down = True
    result: Result = resident.invoke("show")
    assert result.exit_code == 0
    assert "using the copy read at" in result.stderr
    assert json.loads(result.stdout)["stale"]


def test_logout_tells_the_number_of_waiting_changes(resident: _Resident) -> None:
    resident.run("show")
    resident.world.server.down = True
    resident.run("set", "11", "--progress", "+1")
    refused: Result = resident.invoke("logout")
    assert refused.exit_code == EXIT_REFUSED
    assert "waiting: 1" in refused.stderr
    assert "logout --yes" in refused.stderr
    assert resident.run("logout", "--yes")["connection"] == "signed_out"
    assert "anishift list login" in resident.invoke("show").stderr
    resident.world.server.down = False
    assert resident.run("login")["connection"] == "ready"


@pytest.mark.parametrize("command", [["set", "11", "--progress", "+1"], ["add", "13"], ["remove", "12", "--yes"]])
def test_change_waiting_for_a_sign_in_says_so_on_stderr(resident: _Resident, command: list[str]) -> None:
    resident.run("show")
    resident.run("find", "Aoi")
    resident.world.server.answers = [httpx.Response(401), httpx.Response(400)] * 2
    assert "anishift list login" in resident.invoke("refresh").stderr
    result: Result = resident.invoke(*command)
    assert (result.exit_code, json.loads(result.stdout)["waiting"]) == (0, 1)
    assert "only after a new sign-in" in result.stderr
    assert "anishift list login" in result.stderr


def test_interrupted_login_is_cancelled_in_the_resident(resident: _Resident, monkeypatch: pytest.MonkeyPatch) -> None:
    resident.world.session.browser.clear()
    call = ControlClient.call

    def interrupted(client: ControlClient, kind: str, *arguments: Any, **options: Any) -> Mapping[str, object]:
        if kind != "list_login":
            return call(client, kind, *arguments, **options)
        waiting: threading.Thread = threading.Thread(target=lambda: _lost_call(client, call))
        waiting.start()
        assert resident.world.session.opened.wait(WAIT_S)
        raise KeyboardInterrupt

    monkeypatch.setattr(ControlClient, "call", interrupted)
    assert resident.invoke("login").exit_code == EXIT_CANCELLED
    resident.world.wait(lambda: not resident.world.list.status().signing_in)


def _lost_call(client: ControlClient, call: Any) -> None:
    try:
        call(client, "list_login")
    except ControlError:
        return


def test_slow_mal_holds_back_neither_the_owner_nor_the_list(resident: _Resident) -> None:
    resident.run("show")
    resident.world.server.gate.clear()
    resident.run("set", "11", "--progress", "+1")
    assert resident.world.server.entered.wait(WAIT_S)
    client: ControlClient = resident.client()
    assert client.call("status", timeout_s=WAIT_S)["instance_id"]
    assert client.call("list_status", timeout_s=WAIT_S)["waiting"] == 1
    assert _progress(resident.run("set", "11", "--progress", "+1")["entry"]) == 7
    client.close()


def test_two_clients_at_once_lose_no_step(resident: _Resident) -> None:
    resident.run("show")
    clients: list[ControlClient] = [resident.client(), resident.client()]

    def press(client: ControlClient) -> None:
        for _ in range(3):
            client.call("list_change", {**_SHOW, "edit": {"step": 1}})

    threads: list[threading.Thread] = [threading.Thread(target=press, args=(client,)) for client in clients]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT_S)
    for client in clients:
        client.close()
    resident.world.wait(lambda: resident.world.server.progress(SHOW) == 11)


def test_event_carries_only_the_revision_and_a_lost_change_notifies(resident: _Resident) -> None:
    resident.run("show")
    observer: ControlClient = resident.client()
    observer.subscribe()
    resident.world.server.refuse["PATCH", SHOW[1]] = 400
    resident.run("set", "11", "--progress", "+1")
    changes: list[object] = []
    for event in observer.events():
        if event["event"] == "list_changed":
            changes.append(event["payload"])
        if event["event"] == "notification":
            assert "Kuroi Tokei" in cast("Mapping[str, str]", event["payload"])["message"]
            break
    observer.close()
    assert changes
    assert all(isinstance(payload, dict) and list(payload) == ["revision"] for payload in changes)


def test_downloads_of_the_owner_reach_the_list_also_when_their_files_are_gone(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.server.pairs = {501: NEW[1], 502: SHOW[1]}
    state_dir: Path = tmp_path / "watch"
    state_dir.mkdir()
    WatchStateStore(state_dir / WATCH_STATE_FILE_NAME).save(
        WatchState(
            acquisitions=(_downloaded("a", 501, 3), _downloaded("b", 502, 7), _downloaded("c", 503, 1)),
            ready_groups=(_ready("a", "Aoi - S01E03"), _ready("b", "Kuroi - S01E07"), _ready("c", "Lost - S01E01")),
            subscriptions=(_followed(502, "Kuroi"),),
        )
    )
    running: _Resident = _Resident(world, tmp_path)
    monkeypatch.setattr(cli_watch, "watch_state_dir", lambda: running.state_dir)
    try:
        running.run("show")
        world.wait(lambda: len(running.run("status")["unpaired"]) == 1)
        shown: dict[int, dict[str, Any]] = {entry["title"]["mal_id"]: entry for entry in running.run("show")["entries"]}
        assert shown[NEW[1]]["listed"] is None
        assert (shown[NEW[1]]["local"]["downloaded"], shown[NEW[1]]["local"]["anilist_id"]) == (3, 501)
        assert (shown[SHOW[1]]["local"]["downloaded"], shown[SHOW[1]]["local"]["subscribed"]) == (7, True)
        assert running.run("status")["unpaired"] == ["Lost"]
        client: ControlClient = running.client()
        unlisted: Mapping[str, Any] = client.call("list_title", {"client_id": "panel", "kind": "anime", "mal_id": 13})
        assert (unlisted["title"]["parts"], unlisted["listed"]) == (12, None)
        assert client.call("list_pair", {"client_id": "panel", "mal_id": SHOW[1]}) == {"anilist_id": 502}
        answer: Mapping[str, Any] = client.call("list_watched", {"client_id": "panel", "anilist_id": 501, "episode": 2})
        assert _progress(answer["entries"][0]) == 2
        with pytest.raises(ControlError) as refused:
            client.call("list_watched", {"client_id": "panel", "anilist_id": 503, "episode": 1})
        assert refused.value.reason == "no_pair"
        client.close()
        world.settled()
        assert (world.server.progress(NEW), world.server.progress(SHOW)) == (2, 5)
    finally:
        running.stop()


def test_repeated_command_identifier_changes_the_entry_once(world: World) -> None:
    world.start()
    world.read()
    commands: ListCommands = ListCommands(world.list)
    request: ControlRequest = ControlRequest("same", "list_change", {**_SHOW, "edit": {"step": 1}})
    first: ControlResponse = commands.handle(request)
    assert commands.handle(request) == first
    assert world.progress(SHOW) == 6


_STEP: Final[dict[str, object]] = {"mal_id": SHOW[1], "edit": {"step": 1}}


@pytest.mark.parametrize(
    ("kind", "payload", "progress"),
    [
        ("list_change_many", {"kind": "anime", "changes": [_STEP]}, (6, None)),
        ("list_add_many", {"kind": "anime", "changes": [{"mal_id": NEW[1], "edit": {"step": 1}}]}, (5, 1)),
        ("list_remove_many", {"kind": "anime", "mal_ids": [SHOW[1]]}, (None, None)),
        ("list_watched", {"anilist_id": 501, "episode": 9}, (9, None)),
    ],
)
def test_repeated_change_of_many_entries_counts_once(
    world: World, kind: str, payload: Mapping[str, object], progress: tuple[int | None, int | None]
) -> None:
    world.server.pairs = {501: SHOW[1]}
    world.start()
    world.read()
    commands: ListCommands = ListCommands(world.list)
    first: ControlResponse = commands.handle(ControlRequest("same", kind, payload))
    assert first.ok
    assert commands.handle(ControlRequest("same", kind, payload)) == first
    world.settled()
    assert (world.progress(SHOW), world.progress(NEW)) == progress
    assert (world.server.progress(SHOW), world.server.progress(NEW)) == progress


def test_remembered_answers_never_hold_the_whole_list_many_times(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("anishift.application.mal_list.commands._REMEMBERED_ROWS", 5)
    world.start()
    world.read()
    commands: ListCommands = ListCommands(world.list)
    for number in range(4):
        commands.handle(ControlRequest(str(number), "list_change_many", {"kind": "anime", "changes": [_STEP]}))
    assert list(commands._answers) == ["2", "3"]


def test_shown_notices_are_forgotten_through_the_resident(resident: _Resident) -> None:
    resident.run("show")
    resident.world.server.refuse["PATCH", SHOW[1]] = 400
    resident.run("set", "11", "--progress", "+1")
    resident.world.wait(lambda: bool(resident.world.list.status().notices))
    client: ControlClient = resident.client()
    number: int = resident.world.list.status().notices[-1].number
    assert client.call("list_notices_seen", {"client_id": "panel", "number": number})["notices"] == []
    client.close()


@pytest.mark.parametrize(
    ("kind", "payload", "code"),
    [
        ("list_change_many", {"kind": "anime", "changes": []}, ControlErrorCode.INVALID_PAYLOAD),
        ("list_change_many", {"kind": "anime", "changes": [_STEP, _STEP]}, ControlErrorCode.INVALID_PAYLOAD),
        ("list_remove_many", {"kind": "anime", "mal_ids": [11, 11]}, ControlErrorCode.INVALID_PAYLOAD),
        ("list_remove_many", {"kind": "anime", "mal_ids": [404]}, ControlErrorCode.REFUSED),
        ("list_change", {"kind": "anime"}, ControlErrorCode.INVALID_PAYLOAD),
        ("list_change", {**_SHOW, "edit": {"status": "watching"}}, ControlErrorCode.INVALID_PAYLOAD),
        ("list_show", {"kind": "books"}, ControlErrorCode.INVALID_PAYLOAD),
        ("list_pair", {}, ControlErrorCode.INVALID_PAYLOAD),
        ("list_title", {"mal_id": 11}, ControlErrorCode.INVALID_PAYLOAD),
        ("list_title", {"kind": "anime", "mal_id": 404}, ControlErrorCode.REFUSED),
        ("list_watched", {"anilist_id": 501, "episode": "3"}, ControlErrorCode.INVALID_PAYLOAD),
        ("list_watched", {"anilist_id": 501, "episode": 3}, ControlErrorCode.REFUSED),
        ("list_nothing", {}, ControlErrorCode.UNKNOWN_COMMAND),
        ("list_change", {**_SHOW, "edit": {"score": 11}}, ControlErrorCode.REFUSED),
    ],
)
def test_wrong_requests_are_refused(
    world: World, kind: str, payload: Mapping[str, object], code: ControlErrorCode
) -> None:
    world.start()
    world.read()
    assert ListCommands(world.list).handle(ControlRequest("one", kind, payload)).code is code


def test_option_values_match_the_domain() -> None:
    assert set(get_args(KindName)) == set(MalKind)
    assert set(get_args(StatusName)) == set(MalStatus)


def test_no_title_or_account_reaches_the_log(resident: _Resident, monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[str] = []
    for module in ("service", "commands", "store"):
        logger = importlib.import_module(f"anishift.application.mal_list.{module}").logger
        for level in ("info", "warning", "error"):
            monkeypatch.setattr(logger, level, lambda *values, **fields: lines.append(repr((values, fields))))
    resident.run("show")
    resident.world.server.refuse["PATCH", SHOW[1]] = 400
    resident.run("set", "11", "--progress", "+1")
    resident.world.wait(lambda: bool(resident.world.list.status().notices))
    resident.invoke("set", "404", "--score", "5")
    assert lines
    assert not [line for line in lines if "Kuroi" in line or "77" in line]


def test_resident_without_a_sign_in_says_so(tmp_path: Path) -> None:
    world: World = World(tmp_path / "mal", signed_in=False)
    assert world.list.status().connection is ListConnection.SIGNED_OUT
    world.list.close()
    assert world.server.calls == []
