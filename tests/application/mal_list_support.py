from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path
from typing import Any, Final
from urllib.parse import parse_qsl

import httpx

from anishift.application.mal_list import MalList, MalListStore
from anishift.application.mal_list.types import EntryKey, ListRow, ListStatus, NoticeCode
from anishift.services.catalog import ArmCatalog
from anishift.services.http_requests import RequestControl
from anishift.services.mal import (
    MalClient,
    MalConnection,
    MalKind,
    MalSession,
    MalSignInError,
    MalTokenStore,
    SignInFailure,
)
from anishift.services.mal.tokens import MalToken

NOW: Final[float] = 1_800_000_000.0
WAIT_S: Final[float] = 15.0
ACCOUNT: Final[int] = 77
SHOW: Final[EntryKey] = (MalKind.ANIME, 11)
OTHER: Final[EntryKey] = (MalKind.ANIME, 12)
NEW: Final[EntryKey] = (MalKind.ANIME, 13)
BOOK: Final[EntryKey] = (MalKind.MANGA, 11)

_PAGE: Final[int] = 1000
_WRITTEN: Final[Mapping[str, str]] = {"num_watched_episodes": "num_episodes_watched"}
_PARTS: Final[Mapping[str, tuple[str, str]]] = {
    "anime": ("num_episodes", "num_episodes_watched"),
    "manga": ("num_chapters", "num_chapters_read"),
}


class Crash(BaseException):
    pass


class Steps:
    def __init__(self, crash_at: int | None = None) -> None:
        self.names: list[str] = []
        self._crash_at: int | None = crash_at
        self.crashed: threading.Event = threading.Event()

    def __call__(self, name: str) -> None:
        if self.crashed.is_set():
            raise Crash
        self.names.append(name)
        if len(self.names) - 1 == self._crash_at:
            self.crashed.set()
            raise Crash


class SteppedStore(MalListStore):
    def __init__(self, directory: Path) -> None:
        super().__init__(directory)
        self.step: Callable[[str], None] = lambda _: None
        self.full: bool = False

    def _write(self, name: str, data: bytes) -> None:
        if self.full:
            raise OSError
        self.step(f"before {name}")
        super()._write(name, data)
        self.step(f"after {name}")


class MemoryTokens(MalTokenStore):
    def __init__(self, *, signed_in: bool = True) -> None:
        super().__init__(Path("unused"))
        self.token: MalToken | None = MalToken("access", "refresh", NOW + 31 * 86400) if signed_in else None

    def load(self) -> MalToken | None:
        return self.token

    def save(self, token: MalToken) -> None:
        self.token = token

    def clear(self) -> None:
        self.token = None


class BrowserSession(MalSession):
    def __init__(self, connection: MalConnection, tokens: MemoryTokens, clock: Callable[[], float]) -> None:
        super().__init__(connection, lambda: "client", tokens, clock=clock)
        self._tokens: MemoryTokens = tokens
        self.browser: threading.Event = threading.Event()
        self.browser.set()
        self.opened: threading.Event = threading.Event()

    def sign_in(self, cancelled: threading.Event, **_: Any) -> None:
        self.opened.set()
        while not self.browser.wait(0.005):
            if cancelled.is_set():
                raise MalSignInError(SignInFailure.CANCELLED)
        self._tokens.save(MalToken("access", "refresh", NOW + 31 * 86400))


class MalServer:
    def __init__(self) -> None:
        self.now: float = NOW
        self.ahead_s: float = 0.0
        self.account: int = ACCOUNT
        self.down: bool = False
        self.refuse: dict[tuple[str, int], int] = {}
        self.answers: list[httpx.Response] = []
        self.step: Callable[[str], None] = lambda _: None
        self.titles: dict[EntryKey, dict[str, Any]] = {}
        self.listed: dict[EntryKey, dict[str, Any]] = {}
        self.calls: list[tuple[str, str]] = []
        self.patches: list[dict[str, str]] = []
        self.entered: threading.Event = threading.Event()
        self.gate: threading.Event = threading.Event()
        self.gate.set()
        self.pairs: dict[int, int] = {}
        self.asked: list[tuple[str, int]] = []
        self.arm_down: bool = False
        self.arm_broken: set[int] = set()

    def local_now(self) -> datetime:
        return datetime.fromtimestamp(self.now, UTC)

    def stamp(self, ago_s: float = 0.0) -> str:
        return datetime.fromtimestamp(self.now + self.ahead_s - ago_s, UTC).isoformat(timespec="seconds")

    def put(self, key: EntryKey, name: str, *, parts: int = 0, listed: Mapping[str, Any] | None = None) -> None:
        self.titles[key] = {"id": key[1], "title": name, _PARTS[key[0]][0]: parts}
        if listed is not None:
            self.listed[key] = {"score": 0, "updated_at": self.stamp(86400.0), **listed}

    def phone(self, key: EntryKey, **values: Any) -> None:
        self.listed[key] = {**self.listed.get(key, {"score": 0}), **values, "updated_at": self.stamp()}

    def progress(self, key: EntryKey) -> int | None:
        entry: dict[str, Any] | None = self.listed.get(key)
        return None if entry is None else entry[_PARTS[key[0]][1]]

    def respond(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "arm.haglund.dev":
            return self._pair(request)
        self.calls.append((request.method, request.url.path))
        if self.down:
            raise httpx.ConnectError("offline")
        if self.answers:
            return self.answers.pop(0)
        self.step(f"before {request.method}")
        response: httpx.Response = self._answer(request)
        response.headers["Date"] = format_datetime(datetime.fromtimestamp(self.now + self.ahead_s, UTC), usegmt=True)
        if request.method != "GET":
            self.entered.set()
            assert self.gate.wait(WAIT_S)
        self.step(f"after {request.method}")
        return response

    def _pair(self, request: httpx.Request) -> httpx.Response:
        number: int = int(request.url.params["id"])
        self.asked.append((request.url.params["source"], number))
        if self.arm_down or number in self.arm_broken:
            raise httpx.ConnectError("offline")
        if request.url.params["source"] == "anilist":
            mal_id: int | None = self.pairs.get(number)
            return httpx.Response(200, text=json.dumps(None if mal_id is None else {"myanimelist": mal_id}))
        anilist_id: int | None = next((key for key, value in self.pairs.items() if value == number), None)
        return httpx.Response(200, text=json.dumps(None if anilist_id is None else {"anilist": anilist_id}))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        parts: list[str] = request.url.path.removeprefix("/v2/").split("/")
        if parts == ["users", "@me"]:
            return httpx.Response(200, json={"id": self.account})
        if parts[0] == "users":
            return self._page(MalKind(parts[2].removesuffix("list")), int(request.url.params.get("offset", 0)))
        if len(parts) == 1:
            return self._search(MalKind(parts[0]), request.url.params["q"].casefold())
        return self._entry((MalKind(parts[0]), int(parts[1])), request)

    def _search(self, kind: MalKind, text: str) -> httpx.Response:
        found: list[EntryKey] = [
            key for key, node in self.titles.items() if key[0] is kind and text in node["title"].casefold()
        ]
        return httpx.Response(200, json={"data": [{"node": self._node(key)} for key in found], "paging": {}})

    def _entry(self, key: EntryKey, request: httpx.Request) -> httpx.Response:
        refused: int | None = self.refuse.get((request.method, key[1]))
        if refused is not None or key not in self.titles:
            return httpx.Response(refused or 404)
        if request.method == "GET":
            return httpx.Response(200, json=self._node(key))
        if request.method == "DELETE":
            self.listed.pop(key, None)
            return httpx.Response(200, json=[])
        return self._patch(key, dict(parse_qsl(request.content.decode())))

    def _node(self, key: EntryKey) -> dict[str, Any]:
        listed: dict[str, Any] | None = self.listed.get(key)
        return {**self.titles[key], **({} if listed is None else {"my_list_status": listed})}

    def _page(self, kind: MalKind, offset: int) -> httpx.Response:
        keys: list[EntryKey] = [key for key in self.listed if key[0] is kind]
        following: str = f"https://api.myanimelist.net/v2/users/@me/{kind}list?offset={offset + _PAGE}"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"node": self.titles[key], "list_status": self.listed[key]} for key in keys[offset : offset + _PAGE]
                ],
                "paging": {"next": following} if offset + _PAGE < len(keys) else {},
            },
        )

    def _patch(self, key: EntryKey, form: dict[str, str]) -> httpx.Response:
        self.patches.append(form)
        total_name, progress_name = _PARTS[key[0]]
        total: int = self.titles[key][total_name]
        entry: dict[str, Any] = {"status": "watching", "score": 0, progress_name: 0, **self.listed.get(key, {})}
        for name, value in form.items():
            entry[_WRITTEN.get(name, name)] = value if name == "status" else int(value)
        if total and (form.get("status") == "completed" or entry[progress_name] > total):
            entry[progress_name] = total
        entry["updated_at"] = self.stamp()
        self.listed[key] = entry
        return httpx.Response(200, json=entry)


class World:
    def __init__(self, directory: Path, *, signed_in: bool = True, started: bool = True) -> None:
        self.directory: Path = directory
        self.server: MalServer = MalServer()
        self.tokens: MemoryTokens = MemoryTokens(signed_in=signed_in)
        self.revisions: list[int] = []
        self.notifications: list[str] = []
        self.server.put(SHOW, "Kuroi Tokei", parts=13, listed={"status": "watching", "num_episodes_watched": 5})
        self.server.put(OTHER, "Shiroi Kage", parts=24, listed={"status": "on_hold", "num_episodes_watched": 3})
        self.server.put(NEW, "Aoi Umi", parts=12)
        self.server.put(BOOK, "Kami no Hon", parts=80, listed={"status": "reading", "num_chapters_read": 30})
        self.open(started=started)

    def open(self, *, retry_s: float = 60.0, started: bool = True) -> MalList:
        self.server.step = lambda _: None
        control: RequestControl = RequestControl(
            httpx.MockTransport(self.server.respond), clock=lambda: self.server.now, sleep=self._sleep
        )
        http: httpx.Client = httpx.Client(transport=control)
        self.session: BrowserSession = BrowserSession(
            MalConnection(http, control), self.tokens, lambda: self.server.now
        )
        self.store: SteppedStore = SteppedStore(self.directory)
        self.list: MalList = MalList(
            MalClient(self.session),
            self.session,
            self.store,
            ArmCatalog(http),
            clock=self.server.local_now,
            retry_s=retry_s,
        )
        if started:
            self.start()
        return self.list

    def arm(self, steps: Steps) -> None:
        self.server.step = steps
        self.store.step = steps

    def start(self) -> None:
        self.list.start(self.revisions.append, lambda _, message: self.notifications.append(message))

    def restart(self, *, retry_s: float = 60.0) -> MalList:
        self.server.gate.set()
        self.list.close()
        return self.open(retry_s=retry_s)

    def read(self) -> None:
        self.list.refresh((MalKind.ANIME,))

    def settled(self) -> ListStatus:
        self.wait(lambda: self.list.waiting == 0 and self.list.status().waiting == 0)
        return self.list.status()

    def row(self, key: EntryKey) -> ListRow | None:
        return next((row for row in self.list.show(key[0]).entries if row.title.mal_id == key[1]), None)

    def progress(self, key: EntryKey) -> int | None:
        row: ListRow | None = self.row(key)
        return None if row is None or row.listed is None else row.listed.progress

    def notices(self) -> list[NoticeCode]:
        return [notice.code for notice in self.list.status().notices]

    def wait(self, done: Callable[[], bool]) -> None:
        deadline: float = time.monotonic() + WAIT_S
        while not done():
            assert time.monotonic() < deadline
            time.sleep(0.002)

    def _sleep(self, delay: float) -> None:
        self.server.now += delay
