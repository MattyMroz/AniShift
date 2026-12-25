from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final, cast

import pytest
from conftest import HANG_GUARD_S
from typer.testing import CliRunner

import anishift.application as application_module
from anishift.application import (
    AppService,
    EpisodeKey,
    EpisodeListing,
    EpisodeOffer,
    Franchise,
    InspectedWorkspace,
    ListedEpisode,
    encode_view,
)
from anishift.application.acquisition import episode_read_timeout_s
from anishift.application.mal_list import MalList
from anishift.cli import control as cli_control
from anishift.cli import watch as watch_module
from anishift.cli.exit_codes import EXIT_INCOMPLETE, EXIT_REFUSED, EXIT_SUCCESS
from anishift.cli.interactive.state_texts import refusal_text
from anishift.cli.mal_list import list_app
from anishift.cli.resident import ResidentSession
from anishift.cli.watch import RESIDENT_LOCK_FILE_NAME, run_resident, spawn_resident
from anishift.config.settings import Settings
from anishift.platform import autostart
from anishift.platform import tray as tray_module
from anishift.platform.autostart import AutostartStatus, resident_command
from anishift.platform.local_control import (
    INSTANCE_FILE_NAME,
    KEY_FILE_NAME,
    ControlClient,
    ControlError,
    ControlErrorCode,
    ControlRequest,
    ControlResponse,
    ControlServer,
    InstanceRecord,
    connect,
    connect_or_start,
    control_endpoint,
    ensure_authkey,
    read_instance,
    write_instance,
)
from anishift.platform.process_lock import ProcessLock
from anishift.services.torrents.errors import TorrentClientError

_TIMEOUT_S: Final[float] = HANG_GUARD_S
_CLOSE_REFUSED: Final[str] = "The private torrent client did not finish shutting down"

_WATCH_STUCK: Final[str] = "The workspace watcher did not finish closing"


def _paged_discovery(tmp_path: Path, revisions: Iterator[str]) -> tuple[ResidentSession, ControlServer, list[int]]:
    offsets: list[int] = []

    def handle(request: ControlRequest) -> ControlResponse:
        offset: int = cast("int", request.payload["offset"])
        offsets.append(offset)
        page: dict[str, object] = {"groups": [], "warnings": [], "next_offset": None if offset else 1}
        return ControlResponse.succeeded({**page, "revision": next(revisions)})

    endpoint: str = control_endpoint(tmp_path)
    server: ControlServer = ControlServer(endpoint, b"discover-test", handle)
    return ResidentSession(tmp_path, lambda: ControlClient(endpoint, b"discover-test")), server, offsets


@pytest.mark.integration
def test_discover_rereads_pages_that_came_from_different_revisions(tmp_path: Path) -> None:
    session, server, offsets = _paged_discovery(tmp_path, iter(("a", "b", "c", "c")))
    try:
        workspace: InspectedWorkspace = session.discover()
    finally:
        session.close()
        server.close()

    assert workspace.groups == ()
    assert offsets == [0, 1, 0, 1]


@pytest.mark.integration
def test_discover_refuses_a_workspace_that_changes_between_every_page(tmp_path: Path) -> None:
    session, server, offsets = _paged_discovery(tmp_path, (str(number) for number in range(100)))
    try:
        with pytest.raises(ControlError) as refusal:
            session.discover()
    finally:
        session.close()
        server.close()

    assert refusal.value.code is ControlErrorCode.REFUSED
    assert not refusal.value.connection_lost
    assert refusal_text(refusal.value) == "Pliki zmieniały się w trakcie odczytu · spróbuj ponownie"
    assert offsets == [0, 1, 0, 1, 0, 1]


@pytest.mark.integration
def test_offer_start_releases_catalog_lock(tmp_path: Path) -> None:
    endpoint: str = control_endpoint(tmp_path)
    key: bytes = b"offer-test"
    server: ControlServer = ControlServer(
        endpoint, key, lambda request: ControlResponse.succeeded({"offer_id": "one", "instance_id": "test"})
    )
    session: ResidentSession = ResidentSession(tmp_path, lambda: ControlClient(endpoint, key))
    try:
        assert session.episode_offer_start(EpisodeKey(1, 1), command_id="start")["offer_id"] == "one"
        assert session._catalog_lock.acquire(blocking=False)
        session._catalog_lock.release()
    finally:
        session.close()
        server.close()


@pytest.mark.integration
def test_disconnect_keeps_catalog_with_open_offer(tmp_path: Path) -> None:
    endpoint: str = control_endpoint(tmp_path)
    key: bytes = b"offer-test"
    sessions: list[str | None] = []

    def respond(request: ControlRequest) -> ControlResponse:
        sessions.append(request.session_id)
        return ControlResponse.succeeded({"offer_id": "one", "instance_id": "test", "state": "searching"})

    server: ControlServer = ControlServer(endpoint, key, respond)
    session: ResidentSession = ResidentSession(tmp_path, lambda: ControlClient(endpoint, key))
    try:
        session.episode_offer_start(EpisodeKey(1, 1), command_id="start")
        session.disconnect()
        assert session.episode_offer_get("one")["state"] == "searching"
        assert sessions[0] == sessions[1]
        session.interrupt_reads()
        session.episode_offer_get("one")
        assert sessions[2] != sessions[0]
    finally:
        session.close()
        server.close()


_RESIDENT_SCRIPT: Final[str] = """
import sys, time
from pathlib import Path
from types import SimpleNamespace
from typing import cast

from anishift.application import AppService, InspectedWorkspace
from anishift.cli.watch import run_resident


class _Service:
    subscriptions = None
    acquisition = None
    media_probe = None
    mal_list = None

    def __init__(self, workspace_root):
        self.workspace_root = workspace_root
        workspace_root.mkdir(parents=True, exist_ok=True)

    def discover(self, *, changed_paths=None):
        return InspectedWorkspace((), ())

    def active_run_ids(self):
        return ()

    def set_background_admission(self, enabled):
        del enabled

    def close(self):
        pass

    def drain(self):
        pass

    def retain_runs(self, run_ids):
        del run_ids

    def current_settings(self):
        return SimpleNamespace(subscription_shadow=False)


state_dir = Path(sys.argv[1])
ready = Path(sys.argv[2])
code = run_resident(
    cast(AppService, _Service(state_dir / "workspace")),
    state_dir=state_dir,
    on_ready=lambda: ready.write_text("ready", encoding="utf-8"),
)
Path(sys.argv[3]).write_text(str(code), encoding="utf-8")
"""


class _Service:
    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root: Path = workspace_root
        workspace_root.mkdir(parents=True, exist_ok=True)
        self.subscriptions: None = None
        self.acquisition: None = None
        self.media_probe: None = None
        self.mal_list: MalList | None = None
        self.admissions: list[bool] = []

    def discover(self, *, changed_paths: Sequence[Path] | None = None) -> InspectedWorkspace:
        del changed_paths
        return InspectedWorkspace((), ())

    def active_run_ids(self) -> tuple[str, ...]:
        return ()

    def set_background_admission(self, enabled: bool) -> None:
        self.admissions.append(enabled)

    def drain(self) -> None:
        pass

    def retain_runs(self, run_ids: Sequence[str]) -> None:
        del run_ids

    def current_settings(self) -> Settings:
        return Settings.model_construct()


def _as_service(service: _Service) -> AppService:
    return cast("AppService", service)


@pytest.mark.parametrize("playback", [True, False])
def test_library_result_sends_playback_only_for_confirmed_product_selection(tmp_path: Path, playback: bool) -> None:
    def call(
        kind: str,
        payload: Mapping[str, object],
        *,
        instance_id: str | None = None,
        command_id: str | None = None,
        timeout_s: float | None = None,
    ) -> Mapping[str, object]:
        assert kind == "library_open"
        assert timeout_s is None
        assert command_id is None
        assert instance_id is None
        assert isinstance(payload["client_id"], str)
        assert {key: value for key, value in payload.items() if key != "client_id"} == {
            "set_id": "episode",
            **({} if playback else {"playback": False}),
        }
        return {"path": "ready/01.mkv" if playback else "ready/01.eac3"}

    client: ControlClient = cast("ControlClient", SimpleNamespace(call=call))
    session: ResidentSession = ResidentSession(tmp_path, lambda: client)
    result: Path = session.library_result("episode") if playback else session.library_result("episode", playback=False)
    assert result == tmp_path / ("ready/01.mkv" if playback else "ready/01.eac3")


def test_episode_selection_reads_send_only_their_keys_and_decode_the_owner_views(tmp_path: Path) -> None:
    franchise: Franchise = Franchise(selected_id=7, entries=(), relations=(), complete=False)
    listing: EpisodeListing = EpisodeListing(7, 70, "TV", "RELEASING", 1, (ListedEpisode(1),), (), None, None, None)
    offer: EpisodeOffer = EpisodeOffer(
        EpisodeKey(7, 1), (), None, datetime(2026, 9, 29, 12, tzinfo=UTC), {"match": 0, "insufficient_evidence": 0}
    )
    answers: dict[str, Franchise | EpisodeListing | EpisodeOffer] = {
        "franchise": franchise,
        "episodes": listing,
        "offer": offer,
    }
    sent: list[dict[str, object]] = []
    waits: list[float | None] = []

    def call(
        kind: str, payload: Mapping[str, object], *, instance_id: str | None = None, timeout_s: float | None = None
    ) -> Mapping[str, object]:
        assert (kind, instance_id) == ("acquisition", None)
        sent.append(dict(payload))
        waits.append(timeout_s)
        return encode_view(answers[str(payload["operation"])])

    session: ResidentSession = ResidentSession(tmp_path, lambda: cast("ControlClient", SimpleNamespace(call=call)))
    assert session.franchise(7) == franchise
    assert session.episodes(7) == listing
    assert session.offer(EpisodeKey(7, 1)) == offer
    assert sent == [
        {"operation": "franchise", "anilist_id": 7},
        {"operation": "episodes", "anilist_id": 7},
        {"operation": "offer", "anilist_id": 7, "number": 1},
    ]
    assert waits == [episode_read_timeout_s()] * 3


class _Channel:
    def __init__(self, reply: threading.Event | None = None) -> None:
        self.sent: list[Mapping[str, object]] = []
        self.closed: threading.Event = threading.Event()
        self.calling: threading.Event = threading.Event()
        self._reply: threading.Event | None = reply

    def call(
        self,
        kind: str,
        payload: Mapping[str, object],
        *,
        instance_id: str | None = None,
        command_id: str | None = None,
        timeout_s: float | None = None,
    ) -> Mapping[str, object]:
        self.sent.append(payload)
        self.calling.set()
        if self._reply is not None:
            assert self._reply.wait(_TIMEOUT_S)
        return encode_view(EpisodeListing(1, None, None, "UNKNOWN", None, (), (), None, None, None))

    def close(self) -> None:
        self.closed.set()


def test_an_episode_read_after_close_is_refused_without_opening_a_channel(tmp_path: Path) -> None:
    channels: list[_Channel] = []

    def opened() -> ControlClient:
        channels.append(_Channel())
        return cast("ControlClient", channels[-1])

    session: ResidentSession = ResidentSession(tmp_path, opened)
    session.close()
    with pytest.raises(ControlError, match="closed"):
        session.episodes(1)
    assert len(channels) == 1
    assert channels[0].sent == []


def test_a_channel_opened_while_the_session_closes_is_closed_without_sending_the_read(tmp_path: Path) -> None:
    connecting: threading.Event = threading.Event()
    proceed: threading.Event = threading.Event()
    main: _Channel = _Channel()
    late: _Channel = _Channel()
    replies: list[_Channel] = [main, late]

    def opened() -> ControlClient:
        channel: _Channel = replies.pop(0)
        if channel is late:
            connecting.set()
            assert proceed.wait(_TIMEOUT_S)
        return cast("ControlClient", channel)

    session: ResidentSession = ResidentSession(tmp_path, opened)
    failures: list[ControlError] = []

    def read() -> None:
        try:
            session.episodes(1)
        except ControlError as error:
            failures.append(error)

    reader: threading.Thread = threading.Thread(target=read)
    reader.start()
    assert connecting.wait(_TIMEOUT_S)
    session.close()
    proceed.set()
    reader.join(_TIMEOUT_S)
    assert not reader.is_alive()
    assert [error.code for error in failures] == [ControlErrorCode.REFUSED]
    assert late.closed.is_set()
    assert late.sent == []


def test_close_returns_during_an_unanswered_episode_read_and_closes_its_channel(tmp_path: Path) -> None:
    reply: threading.Event = threading.Event()
    channels: list[_Channel] = [_Channel(), _Channel(reply)]
    session: ResidentSession = ResidentSession(tmp_path, lambda: cast("ControlClient", channels.pop(0)))
    catalog: _Channel = channels[-1]
    reader: threading.Thread = threading.Thread(target=lambda: session.episodes(1))
    reader.start()
    try:
        assert catalog.calling.wait(_TIMEOUT_S)
        session.close()
        assert catalog.closed.is_set()
    finally:
        reply.set()
        reader.join(_TIMEOUT_S)
    assert not reader.is_alive()


class _LostChannel(_Channel):
    def __init__(self, problem: ControlError) -> None:
        super().__init__()
        self._problem: ControlError = problem

    def call(
        self,
        kind: str,
        payload: Mapping[str, object],
        *,
        instance_id: str | None = None,
        command_id: str | None = None,
        timeout_s: float | None = None,
    ) -> Mapping[str, object]:
        self.sent.append(payload)
        raise self._problem


@pytest.mark.parametrize(
    ("problem", "reopened"),
    [
        (ControlError("lost", code=ControlErrorCode.REFUSED), True),
        (ControlError("refused", code=ControlErrorCode.REFUSED, answered=True), False),
        (ControlError("late", code=ControlErrorCode.INTERNAL), True),
        (ControlError("large", code=ControlErrorCode.REFUSED, reason="request_too_large"), False),
    ],
)
@pytest.mark.parametrize("catalog", [False, True])
def test_only_a_lost_connection_is_replaced_on_the_next_call(
    tmp_path: Path, problem: ControlError, *, reopened: bool, catalog: bool
) -> None:
    lost: _LostChannel = _LostChannel(problem)
    healthy: _Channel = _Channel()
    channels: list[_Channel] = [_Channel(), lost, healthy] if catalog else [lost, healthy]
    session: ResidentSession = ResidentSession(tmp_path, lambda: cast("ControlClient", channels.pop(0)))

    def read() -> object:
        return session.episodes(1) if catalog else session.command("status")

    with pytest.raises(ControlError):
        read()
    assert lost.closed.is_set() is reopened
    if reopened:
        read()
        assert len(healthy.sent) == 1
    else:
        with pytest.raises(ControlError):
            read()
        assert len(lost.sent) == 2
        assert channels == [healthy]


def test_a_command_after_a_timed_out_answer_reconnects_and_receives_its_own_result(tmp_path: Path) -> None:
    release: threading.Event = threading.Event()
    late: threading.Event = threading.Event()

    def answer(request: ControlRequest) -> ControlResponse:
        if request.payload.get("order") != "first":
            return ControlResponse.succeeded({"order": request.payload.get("order")})
        assert release.wait(_TIMEOUT_S)
        late.set()
        return ControlResponse.refused(ControlErrorCode.REFUSED, "first only", "first_only")

    endpoint: str = control_endpoint(tmp_path)
    key: bytes = ensure_authkey(tmp_path)
    server: ControlServer = ControlServer(endpoint, key, answer)
    timeouts: list[float] = [0.2]
    session: ResidentSession = ResidentSession(
        tmp_path, lambda: ControlClient(endpoint, key, timeout_s=timeouts.pop() if timeouts else _TIMEOUT_S)
    )
    try:
        with pytest.raises(ControlError) as timeout:
            session.command("probe", {"order": "first"})
        release.set()
        assert late.wait(_TIMEOUT_S)
        second: Mapping[str, object] = session.command("probe", {"order": "second"})
        third: Mapping[str, object] = session.command("probe", {"order": "third"})
    finally:
        release.set()
        session.close()
        server.close()

    assert not timeout.value.answered
    assert second["order"] == "second"
    assert third["order"] == "third"


def test_disconnect_reopens_both_channels_on_the_next_call_but_never_after_close(tmp_path: Path) -> None:
    opened: list[_Channel] = []

    def connect_channel() -> ControlClient:
        opened.append(_Channel())
        return cast("ControlClient", opened[-1])

    session: ResidentSession = ResidentSession(tmp_path, connect_channel)
    session.episodes(1)
    session.disconnect()
    assert all(channel.closed.is_set() for channel in opened)
    session.command("status")
    session.episodes(1)
    assert [len(channel.sent) for channel in opened] == [0, 1, 1, 1]
    session.close()
    session.disconnect()
    with pytest.raises(ControlError, match="closed"):
        session.command("status")
    assert len(opened) == 4


@pytest.mark.parametrize("catalog", [False, True])
def test_disconnect_leaves_a_call_in_flight_to_finish_on_its_own_connection(tmp_path: Path, *, catalog: bool) -> None:
    reply: threading.Event = threading.Event()
    busy: _Channel = _Channel(reply)
    channels: list[_Channel] = [_Channel(), busy] if catalog else [busy]
    session: ResidentSession = ResidentSession(tmp_path, lambda: cast("ControlClient", channels.pop(0)))
    results: list[object] = []

    def call() -> None:
        results.append(session.episodes(1) if catalog else session.command("episode_download"))

    caller: threading.Thread = threading.Thread(target=call)
    caller.start()
    try:
        assert busy.calling.wait(_TIMEOUT_S)
        session.disconnect()
        assert not busy.closed.is_set()
    finally:
        reply.set()
        caller.join(_TIMEOUT_S)
    assert not caller.is_alive()
    assert len(results) == 1
    assert not busy.closed.is_set()


def _serve_resident(state_dir: Path) -> threading.Thread:
    ready: threading.Event = threading.Event()
    thread: threading.Thread = threading.Thread(
        target=lambda: run_resident(
            _as_service(_Service(state_dir / "workspace")), state_dir=state_dir, on_ready=ready.set
        ),
        daemon=True,
    )
    thread.start()
    assert ready.wait(timeout=_TIMEOUT_S)
    return thread


def _stop_resident(state_dir: Path, thread: threading.Thread) -> None:
    stopper: ControlClient | None = connect(state_dir)
    if stopper is not None:
        try:
            stopper.call("shutdown")
        finally:
            stopper.close()
    thread.join(timeout=_TIMEOUT_S)
    assert not thread.is_alive()


def test_a_panel_session_reaches_a_restarted_resident_and_observes_it_again(tmp_path: Path) -> None:
    residents: list[threading.Thread] = [_serve_resident(tmp_path)]

    def opened() -> ControlClient:
        return connect_or_start(tmp_path, spawn=lambda: residents.append(_serve_resident(tmp_path)))

    lazy: ResidentSession = ResidentSession(tmp_path, opened)
    notified: ResidentSession = ResidentSession(tmp_path, opened)
    try:
        first: object = lazy.command("status")["instance_id"]
        assert notified.command("status")["instance_id"] == first
        observer: ResidentSession = notified.new_session()
        frames: Iterator[Mapping[str, object]] = observer.observe()
        assert next(frames)["event"] == "state_changed"
        _stop_resident(tmp_path, residents[0])
        list(frames)
        observer.close()
        notified.disconnect()
        second: object = notified.command("status")["instance_id"]
        assert second != first
        with pytest.raises(ControlError) as lost:
            lazy.command("status")
        assert not lost.value.answered
        assert lazy.command("status")["instance_id"] == second
        resumed: ResidentSession = notified.new_session()
        try:
            restored: Mapping[str, object] = next(resumed.observe())
        finally:
            resumed.close()
        payload: object = restored["payload"]
        assert isinstance(payload, Mapping)
        assert (restored["event"], payload["instance_id"]) == ("state_changed", second)
        assert len(residents) == 2
    finally:
        lazy.close()
        notified.close()
        _stop_resident(tmp_path, residents[-1])


def test_a_second_resident_is_refused_and_records_no_instance(tmp_path: Path) -> None:
    lock: ProcessLock = ProcessLock(tmp_path / RESIDENT_LOCK_FILE_NAME)
    assert lock.acquire()
    try:
        code: int = run_resident(_as_service(_Service(tmp_path / "workspace")), state_dir=tmp_path)
    finally:
        lock.release()

    assert code == EXIT_REFUSED
    assert not (tmp_path / INSTANCE_FILE_NAME).exists()


def test_a_resident_serves_commands_and_stops_on_the_shutdown_command(tmp_path: Path) -> None:
    service = _Service(tmp_path / "workspace")
    ready = threading.Event()
    codes: list[int] = []
    thread = threading.Thread(
        target=lambda: codes.append(
            run_resident(_as_service(service), state_dir=tmp_path, on_ready=ready.set),
        ),
        daemon=True,
    )
    thread.start()
    try:
        assert ready.wait(timeout=_TIMEOUT_S)
        client: ControlClient | None = connect(tmp_path)
        assert client is not None
        try:
            status = client.call("status")
            client.call("shutdown")
        finally:
            client.close()
        thread.join(timeout=_TIMEOUT_S)
    finally:
        if thread.is_alive():
            stopper: ControlClient | None = connect(tmp_path)
            if stopper is not None:
                stopper.call("shutdown", command_id="stop-fallback")
                stopper.close()
            thread.join(timeout=_TIMEOUT_S)

    assert status["pid"] == os.getpid()
    assert codes == [EXIT_SUCCESS]
    assert not (tmp_path / INSTANCE_FILE_NAME).exists()


def test_a_started_resident_records_itself_and_answers_on_its_endpoint(tmp_path: Path) -> None:
    service = _Service(tmp_path / "workspace")
    ready = threading.Event()
    thread = threading.Thread(
        target=lambda: run_resident(_as_service(service), state_dir=tmp_path, on_ready=ready.set),
        daemon=True,
    )
    thread.start()
    try:
        assert ready.wait(timeout=_TIMEOUT_S)
        recorded = read_instance(tmp_path)
        reported = cli_control.resident_status(tmp_path)
    finally:
        stopper: ControlClient | None = connect(tmp_path)
        if stopper is not None:
            stopper.call("shutdown")
            stopper.close()
        thread.join(timeout=_TIMEOUT_S)

    assert recorded is not None
    assert recorded.pid == os.getpid()
    assert recorded.endpoint == control_endpoint(tmp_path)
    assert (tmp_path / KEY_FILE_NAME).is_file()
    assert reported == cli_control.ResidentStatus(running=True, pid=os.getpid())


@pytest.mark.parametrize("pause_s", [0.0, 0.3])
def test_a_resident_at_its_connection_limit_is_reported_as_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pause_s: float
) -> None:
    def slowly(state_dir: Path) -> ControlClient | None:
        client: ControlClient | None = connect(state_dir)
        time.sleep(pause_s)
        return client

    monkeypatch.setattr(cli_control, "connect", slowly)
    monkeypatch.setattr(cli_control, "open_control", slowly)
    monkeypatch.setattr(watch_module, "watch_state_dir", lambda: tmp_path)
    key: bytes = ensure_authkey(tmp_path)
    endpoint: str = control_endpoint(tmp_path)
    write_instance(tmp_path, InstanceRecord("one", 4321, endpoint, "2026-12-23T12:00:00+00:00"))
    server: ControlServer = ControlServer(
        endpoint, key, lambda _request: ControlResponse.succeeded(), max_connections=1
    )
    held: ControlClient = ControlClient(endpoint, key)
    try:
        held.call("status")
        reported = cli_control.resident_status(tmp_path)
        listed = CliRunner().invoke(list_app, ["status"])
    finally:
        held.close()
        server.close()

    assert reported == cli_control.ResidentStatus(running=True, pid=4321)
    assert listed.exit_code == EXIT_REFUSED
    assert "The resident already serves its maximum number of clients" in listed.stderr


def test_no_resident_answers_before_one_is_started(tmp_path: Path) -> None:
    assert cli_control.resident_status(tmp_path) == cli_control.ResidentStatus(running=False, pid=None)


@pytest.mark.integration
def test_two_racing_residents_leave_exactly_one_owner(tmp_path: Path) -> None:
    state_dir: Path = tmp_path / "watch"
    state_dir.mkdir()
    environment: dict[str, str] = {
        **os.environ,
        "ANISHIFT_CONFIG_DIR": str(tmp_path / "config"),
        "ANISHIFT_WORKSPACE_ROOT": str(tmp_path / "workspace"),
    }
    children: list[subprocess.Popen[str]] = [
        subprocess.Popen(  # noqa: S603 - fixed probe on this interpreter
            [
                sys.executable,
                "-c",
                _RESIDENT_SCRIPT,
                str(state_dir),
                str(tmp_path / f"ready-{index}"),
                str(tmp_path / f"code-{index}"),
            ],
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for index in range(2)
    ]
    try:
        owner_client: ControlClient | None = _awaited_client(state_dir)
        assert owner_client is not None
        try:
            owner_client.call("status")
            ready_indices: list[int] = [index for index in range(2) if (tmp_path / f"ready-{index}").is_file()]
            assert len(ready_indices) == 1
            loser_index: int = 1 - ready_indices[0]
            stdout: str
            stderr: str
            stdout, stderr = children[loser_index].communicate(timeout=30)
            assert children[loser_index].returncode == 0, (stdout, stderr)
            assert int((tmp_path / f"code-{loser_index}").read_text(encoding="utf-8")) == EXIT_REFUSED
            owner_client.call("shutdown")
        finally:
            owner_client.close()
        for child in children:
            stdout, stderr = child.communicate(timeout=30)
            assert child.returncode == 0, (stdout, stderr)
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=HANG_GUARD_S)

    codes: list[int] = [int((tmp_path / f"code-{index}").read_text(encoding="utf-8")) for index in range(2)]
    assert sorted(codes) == sorted((EXIT_SUCCESS, EXIT_REFUSED))
    assert not (state_dir / INSTANCE_FILE_NAME).exists()


def test_the_resident_argv_uses_the_windowless_interpreter() -> None:
    launcher: Path = Path(sys.executable).with_name("pythonw.exe")
    if not launcher.is_file():
        pytest.skip("this interpreter ships no windowless launcher")

    argv: list[str] = resident_command()

    assert argv == [str(launcher), "-m", "anishift.cli.main", "watch", "resident"]


def test_spawning_a_resident_detaches_it_from_this_process(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: dict[str, object] = {}

    def popen(command: object, **options: Any) -> object:
        recorded["command"] = command
        recorded.update(options)
        return SimpleNamespace(poll=lambda: None)

    monkeypatch.setattr("anishift.cli.watch.subprocess.Popen", popen)
    monkeypatch.setattr("anishift.platform.autostart.resident_command", lambda: ["python", "-m", "anishift.cli.main"])

    spawn_resident()

    assert recorded["stdin"] == subprocess.DEVNULL
    assert recorded["stdout"] == subprocess.DEVNULL
    assert recorded["stderr"] == subprocess.DEVNULL
    if sys.platform == "win32":
        assert recorded["creationflags"] == subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
    else:
        assert recorded["start_new_session"] is True


def _awaited_client(state_dir: Path) -> ControlClient | None:
    deadline: float = time.monotonic() + HANG_GUARD_S
    while time.monotonic() < deadline:
        client: ControlClient | None = connect(state_dir)
        if client is not None:
            return client
        time.sleep(0.05)
    return None


class _Acquisition:
    def __init__(self, *, refusing: bool = False) -> None:
        self.events: list[str] = []
        self.request_control: None = None
        self.refusing: bool = refusing
        self.selective: bool = False

    def prepare_client(self) -> None:
        self.events.append("prepare")

    def close_client(self) -> None:
        self.events.append("close_client")
        if self.refusing:
            raise TorrentClientError(_CLOSE_REFUSED)

    def close(self) -> None:
        self.events.append("close")


class _ClientService(_Service):
    def __init__(self, workspace_root: Path, acquisition: _Acquisition) -> None:
        super().__init__(workspace_root)
        self.acquisition: Any = acquisition

    def pause_runs(self) -> None:
        pass

    def resume_runs(self) -> None:
        pass


def test_three_panels_share_one_client_and_closing_one_leaves_the_resident_until_a_full_end(tmp_path: Path) -> None:
    acquisition = _Acquisition()
    service = _ClientService(tmp_path / "workspace", acquisition)
    ready = threading.Event()
    codes: list[int] = []
    thread = threading.Thread(
        target=lambda: codes.append(
            run_resident(_as_service(cast("_Service", service)), state_dir=tmp_path, on_ready=ready.set)
        ),
        daemon=True,
    )
    thread.start()
    try:
        assert ready.wait(timeout=_TIMEOUT_S)
        client: ControlClient | None = connect(tmp_path)
        assert client is not None
        try:
            _assert_shared_panels(client, tmp_path)
            assert thread.is_alive()
            client.call("shutdown")
        finally:
            client.close()
        thread.join(timeout=_TIMEOUT_S)
    finally:
        if thread.is_alive():
            stopper: ControlClient | None = connect(tmp_path)
            if stopper is not None:
                stopper.call("shutdown", command_id="stop-fallback")
                stopper.close()
            thread.join(timeout=_TIMEOUT_S)

    assert not thread.is_alive()
    assert codes == [EXIT_SUCCESS]
    assert acquisition.events == ["prepare", "close_client", "close"]
    assert not (tmp_path / INSTANCE_FILE_NAME).exists()


def _assert_shared_panels(first: ControlClient, state_dir: Path) -> None:
    with ExitStack() as stack:
        second: ControlClient | None = connect(state_dir)
        assert second is not None
        stack.callback(second.close)
        third: ControlClient | None = connect(state_dir)
        assert third is not None
        stack.callback(third.close)
        identity: object = first.call("status")["instance_id"]
        assert second.call("status")["instance_id"] == identity
        assert third.call("status")["instance_id"] == identity
        second.close()
        assert third.call("status")["shutting_down"] is False


@pytest.mark.parametrize(
    ("reported", "registrations"),
    [(AutostartStatus.MISSING, 1), (AutostartStatus.DISABLED, 0), (AutostartStatus.ENABLED, 0)],
)
def test_only_a_missing_logon_task_is_registered_when_the_resident_starts(
    monkeypatch: pytest.MonkeyPatch, reported: AutostartStatus, registrations: int
) -> None:
    registered: list[Sequence[str]] = []
    monkeypatch.setattr(autostart, "status", lambda **_options: reported)
    monkeypatch.setattr(autostart, "register", lambda command, **_options: registered.append(command))
    monkeypatch.setattr(autostart, "watch_command", lambda: ["pythonw.exe", "-m", "anishift.cli.main", "watch"])

    watch_module._ensure_autostart()

    assert len(registered) == registrations


def test_an_unavailable_task_scheduler_never_stops_the_resident_from_starting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(**_options: object) -> AutostartStatus:
        raise autostart.AutostartUnsupportedError

    monkeypatch.setattr(autostart, "status", refuse)

    watch_module._ensure_autostart()


class _Tray:
    def __init__(self, action: Callable[[str], None]) -> None:
        self.action: Callable[[str], None] = action
        self.states: list[tuple[bool, bool]] = []
        self.busy_states: list[bool] = []
        self.incomplete_states: list[bool] = []
        self.notifications: list[tuple[str, str]] = []
        self.notification_ids: list[str | None] = []
        self.closed: int = 0

    @property
    def available(self) -> bool:
        return True

    def update(
        self,
        *,
        auto_enabled: bool,
        busy: bool,
        problem: bool = False,
        pausing: bool = False,
        incomplete: bool = False,
    ) -> None:
        del problem
        self.busy_states.append(busy)
        self.states.append((auto_enabled, pausing))
        self.incomplete_states.append(incomplete)

    def notify(self, title: str, message: str, notification_id: str | None = None) -> None:
        self.notifications.append((title, message))
        self.notification_ids.append(notification_id)

    def close(self, *, notification: tuple[str, str] | None = None) -> None:
        if notification is not None:
            self.notifications.append(notification)
        self.closed += 1


class _RunningService(_ClientService):
    def __init__(self, workspace_root: Path, acquisition: _Acquisition) -> None:
        super().__init__(workspace_root, acquisition)
        self.running: bool = True

    def active_run_ids(self) -> tuple[str, ...]:
        return ("run-1",) if self.running else ()


def test_the_tray_shows_settling_until_the_started_work_reaches_its_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _RunningService(tmp_path / "workspace", _Acquisition())
    trays: list[_Tray] = []
    monkeypatch.setattr(watch_module, "contain_children", lambda: None)
    monkeypatch.setattr(autostart, "status", lambda **_options: AutostartStatus.ENABLED)
    monkeypatch.setattr(tray_module, "TrayIcon", _recording_tray(trays))
    ready = threading.Event()
    codes: list[int] = []
    thread = threading.Thread(
        target=lambda: codes.append(
            run_resident(
                _as_service(cast("_Service", service)),
                state_dir=tmp_path,
                on_ready=ready.set,
                enable_tray=True,
            )
        ),
        daemon=True,
    )
    thread.start()
    try:
        assert ready.wait(timeout=_TIMEOUT_S)
        client: ControlClient | None = connect(tmp_path)
        assert client is not None
        try:
            client.call("set_auto", {"enabled": False}, command_id="pause-1")
            settling: list[tuple[bool, bool]] = list(trays[0].states)
            service.running = False
            client.call("set_auto", {"enabled": True}, command_id="resume-1")
            client.call("set_auto", {"enabled": False}, command_id="pause-2")
            client.call("shutdown", command_id="end-1")
        finally:
            client.close()
        thread.join(timeout=_TIMEOUT_S)
    finally:
        if thread.is_alive():
            stopper: ControlClient | None = connect(tmp_path)
            if stopper is not None:
                service.running = False
                stopper.call("shutdown", command_id="stop-fallback")
                stopper.close()
            thread.join(timeout=_TIMEOUT_S)

    assert codes == [EXIT_SUCCESS]
    assert (False, True) in settling
    assert (False, False) not in settling
    assert trays[0].states[-1] == (False, False)
    assert trays[0].closed == 1


def _recording_tray(trays: list[_Tray]) -> Callable[[Callable[[str], None]], _Tray]:
    def build(action: Callable[[str], None]) -> _Tray:
        tray = _Tray(action)
        trays.append(tray)
        return tray

    return build


class _CapturedOwner:
    def __init__(self, service: AppService, store: object, **_options: object) -> None:
        del service, store
        self.broadcasts: list[Callable[[Mapping[str, object], bool], None]] = []
        self.finished: threading.Event = threading.Event()

    def attach_broadcast(self, broadcast: Callable[[Mapping[str, object], bool], None]) -> None:
        self.broadcasts.append(broadcast)

    def files_changed(self, change: object) -> None:
        del change

    def handle(self, request: object) -> ControlResponse:
        del request
        return ControlResponse.succeeded({})

    def disconnect(self, client_id: str) -> None:
        del client_id

    def tray_action(self, action: str) -> None:
        del action

    def request_shutdown(self) -> None:
        self.finished.set()

    def serve(self) -> None:
        self.finished.wait(_TIMEOUT_S)


def _recording_owner(owners: list[_CapturedOwner]) -> Callable[..., _CapturedOwner]:
    def build(service: AppService, store: object, **options: object) -> _CapturedOwner:
        owner = _CapturedOwner(service, store, **options)
        owners.append(owner)
        return owner

    return build


def _state_frame(request_state: str) -> dict[str, object]:
    return {
        "event": "state_changed",
        "payload": {
            "auto_enabled": request_state == "running",
            "requests": [
                {
                    "request_id": "request-1",
                    "origin": "user",
                    "source_selection": "auto",
                    "state": request_state,
                    "group_ids": ["episode-01"],
                }
            ],
        },
    }


def test_the_tray_reports_no_work_for_a_request_that_only_waits_for_the_pause_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _ClientService(tmp_path / "workspace", _Acquisition())
    owners: list[_CapturedOwner] = []
    trays: list[_Tray] = []
    monkeypatch.setattr(watch_module, "contain_children", lambda: None)
    monkeypatch.setattr(application_module, "AutomationOwner", _recording_owner(owners))
    monkeypatch.setattr(autostart, "status", lambda **_options: AutostartStatus.ENABLED)
    monkeypatch.setattr(tray_module, "TrayIcon", _recording_tray(trays))
    ready = threading.Event()
    codes: list[int] = []
    thread = threading.Thread(
        target=lambda: codes.append(
            run_resident(_as_service(service), state_dir=tmp_path, on_ready=ready.set, enable_tray=True)
        ),
        daemon=True,
    )
    thread.start()
    try:
        assert ready.wait(timeout=_TIMEOUT_S)
        broadcast: Callable[[Mapping[str, object], bool], None] = owners[0].broadcasts[0]
        broadcast(_state_frame("paused"), False)
        broadcast(_state_frame("running"), False)
        broadcast(
            {"event": "notification", "payload": {"title": "Ready", "message": "One", "notification_id": "first"}}, True
        )
        broadcast(
            {"event": "notification", "payload": {"title": "Ready", "message": "Two", "notification_id": "second"}},
            True,
        )
    finally:
        owners[0].request_shutdown()
        thread.join(timeout=_TIMEOUT_S)

    assert codes == [EXIT_SUCCESS]
    assert trays[0].busy_states == [False, True]
    assert trays[0].notification_ids == ["first", "second"]


@pytest.mark.parametrize(
    ("refusing", "expected"),
    [(False, (1, EXIT_SUCCESS, 0)), (True, (3, EXIT_INCOMPLETE, 1))],
)
def test_a_private_client_that_will_not_close_is_retried_and_then_reported_by_the_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refusing: bool, expected: tuple[int, int, int]
) -> None:
    attempts, code, notifications = expected
    monkeypatch.setattr(watch_module, "contain_children", lambda: None)
    monkeypatch.setattr(watch_module, "_CLOSE_RETRY_S", 0.0)
    monkeypatch.setattr(autostart, "status", lambda **_options: AutostartStatus.ENABLED)
    trays: list[_Tray] = []
    monkeypatch.setattr(tray_module, "TrayIcon", _recording_tray(trays))
    acquisition = _Acquisition(refusing=refusing)
    service = _ClientService(tmp_path / "workspace", acquisition)
    ready = threading.Event()
    codes: list[int] = []
    thread = threading.Thread(
        target=lambda: codes.append(
            run_resident(_as_service(service), state_dir=tmp_path, on_ready=ready.set, enable_tray=True)
        ),
        daemon=True,
    )
    thread.start()
    try:
        assert ready.wait(timeout=_TIMEOUT_S)
        client: ControlClient | None = connect(tmp_path)
        assert client is not None
        try:
            client.call("shutdown", command_id="end-1")
        finally:
            client.close()
        thread.join(timeout=_TIMEOUT_S)
    finally:
        if thread.is_alive():
            stopper: ControlClient | None = connect(tmp_path)
            if stopper is not None:
                stopper.call("shutdown", command_id="stop-fallback")
                stopper.close()
            thread.join(timeout=_TIMEOUT_S)

    assert not thread.is_alive()
    assert codes == [code]
    assert acquisition.events.count("close_client") == attempts
    assert acquisition.events[-1] == "close"
    assert len(trays[0].notifications) == notifications
    assert trays[0].closed == 1
    assert not (tmp_path / INSTANCE_FILE_NAME).exists()


class _FailingWatch:
    def __init__(self, root: Path, on_change: Callable[[object], None]) -> None:
        del root, on_change
        self.mode: str = "native"
        self.closes: int = 0

    def close(self) -> None:
        self.closes += 1
        raise TimeoutError(_WATCH_STUCK)


def test_a_watcher_that_will_not_close_still_lets_the_end_release_everything_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    watches: list[_FailingWatch] = []

    def build(root: Path, on_change: Callable[[object], None]) -> _FailingWatch:
        watch = _FailingWatch(root, on_change)
        watches.append(watch)
        return watch

    monkeypatch.setattr(watch_module, "contain_children", lambda: None)
    monkeypatch.setattr(autostart, "status", lambda **_options: AutostartStatus.ENABLED)
    monkeypatch.setattr(watch_module, "DirectoryWatch", build)
    trays: list[_Tray] = []
    monkeypatch.setattr(tray_module, "TrayIcon", _recording_tray(trays))
    acquisition = _Acquisition()
    service = _ClientService(tmp_path / "workspace", acquisition)
    ready = threading.Event()
    codes: list[int] = []
    thread = threading.Thread(
        target=lambda: codes.append(
            run_resident(_as_service(service), state_dir=tmp_path, on_ready=ready.set, enable_tray=True)
        ),
        daemon=True,
    )
    thread.start()
    try:
        assert ready.wait(timeout=_TIMEOUT_S)
        client: ControlClient | None = connect(tmp_path)
        assert client is not None
        try:
            client.call("shutdown", command_id="end-1")
        finally:
            client.close()
        thread.join(timeout=_TIMEOUT_S)
    finally:
        if thread.is_alive():
            stopper: ControlClient | None = connect(tmp_path)
            if stopper is not None:
                stopper.call("shutdown", command_id="stop-fallback")
                stopper.close()
            thread.join(timeout=_TIMEOUT_S)

    assert not thread.is_alive()
    assert codes == [EXIT_INCOMPLETE]
    assert watches[0].closes == 1
    assert acquisition.events == ["prepare", "close_client", "close"]
    assert trays[0].closed == 1
    assert not (tmp_path / INSTANCE_FILE_NAME).exists()
    assert connect(tmp_path) is None
