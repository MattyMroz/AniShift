from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final
from urllib.parse import parse_qsl

import httpx

from anishift.services.http_requests import RequestControl
from anishift.services.mal import (
    MalClient,
    MalConnection,
    MalError,
    MalSession,
    MalStorageError,
    MalTokenStore,
)
from anishift.services.mal.tokens import MalToken

type Respond = Callable[[httpx.Request], httpx.Response]

CLIENT_ID: Final[str] = "client-id-0123456789"
ACCESS: Final[str] = "access-first"
REFRESH: Final[str] = "refresh-first"
NEW_ACCESS: Final[str] = "access-second"
NEW_REFRESH: Final[str] = "refresh-second"
NOW: Final[float] = 1_800_000_000.0
MONTH_S: Final[int] = 31 * 86400
DATE: Final[str] = "Fri, 15 Jan 2027 08:00:00 GMT"
TOKEN_PATH: Final[str] = "/v1/oauth2/token"  # noqa: S105 - public path

GRANT: Final[Mapping[str, object]] = {
    "token_type": "Bearer",
    "expires_in": MONTH_S,
    "access_token": NEW_ACCESS,
    "refresh_token": NEW_REFRESH,
}


class MemoryStore(MalTokenStore):
    def __init__(self, token: MalToken | None) -> None:
        super().__init__(Path("unused"))
        self.token: MalToken | None = token
        self.locked: bool = False
        self.unreadable: MalError | None = None

    def load(self) -> MalToken | None:
        if self.unreadable is not None:
            raise self.unreadable
        return self.token

    def save(self, token: MalToken) -> None:
        if self.locked:
            raise MalStorageError
        self.token = token
        self.unreadable = None

    def clear(self) -> None:
        self.token = None


class FakeMal:
    def __init__(
        self,
        respond: Respond,
        *,
        token: MalToken | None = None,
        signed_in: bool = True,
        client_id: str = CLIENT_ID,
    ) -> None:
        self.now: float = NOW
        self.client_id: str = client_id
        self.sent: list[httpx.Request] = []
        self._respond: Respond = respond
        self.store: MemoryStore = MemoryStore(token or MalToken(ACCESS, REFRESH, NOW + MONTH_S) if signed_in else None)
        self.control: RequestControl = RequestControl(
            httpx.MockTransport(self._answer), clock=lambda: self.now, sleep=self._sleep
        )
        self.http: httpx.Client = httpx.Client(transport=self.control, follow_redirects=True)
        self.session: MalSession = MalSession(
            MalConnection(self.http, self.control), lambda: self.client_id, self.store, clock=lambda: self.now
        )
        self.client: MalClient = MalClient(self.session)

    def _sleep(self, delay: float) -> None:
        self.now += delay

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(request)
        return self._respond(request)

    def calls(self) -> list[tuple[str, str]]:
        return [(request.method, request.url.path) for request in self.sent]


class RotatingServer:
    def __init__(self) -> None:
        self.issued: int = 0
        self.access: str = ACCESS
        self.refresh: str = REFRESH

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != TOKEN_PATH:
            return httpx.Response(200 if bearer(request) == self.access else 401, json={"id": 77})
        if form(request)["refresh_token"] != self.refresh:
            return httpx.Response(401, json={"error": "invalid_grant"})
        self.issued += 1
        self.access, self.refresh = f"access-{self.issued}", f"refresh-{self.issued}"
        return httpx.Response(200, json={**GRANT, "access_token": self.access, "refresh_token": self.refresh})


def form(request: httpx.Request) -> dict[str, str]:
    return dict(parse_qsl(request.content.decode()))


def bearer(request: httpx.Request) -> str:
    return request.headers["Authorization"].removeprefix("Bearer ")


def scripted(*answers: httpx.Response | Exception) -> Respond:
    remaining: list[httpx.Response | Exception] = list(answers)

    def respond(_: httpx.Request) -> httpx.Response:
        answer: httpx.Response | Exception = remaining.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return respond
