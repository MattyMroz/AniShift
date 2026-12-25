from __future__ import annotations

import socket
import sys
import tempfile
import threading
import time
import webbrowser
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Final
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from conftest import HANG_GUARD_S
from loguru import logger as loguru_logger
from mal_support import (
    ACCESS,
    CLIENT_ID,
    GRANT,
    MONTH_S,
    NEW_ACCESS,
    NEW_REFRESH,
    NOW,
    REFRESH,
    FakeMal,
    form,
    scripted,
)

from anishift.platform.process_lock import ProcessLock
from anishift.services.mal import (
    MalChange,
    MalError,
    MalKind,
    MalRefusedError,
    MalSignInError,
    MalUnavailableError,
    SignInFailure,
)
from anishift.services.mal.callback import CALLBACK_URL
from anishift.services.mal.tokens import MalToken

pytestmark = pytest.mark.integration

_CODE: Final[str] = "code-from-the-browser"
_TIMEOUT_S: Final[float] = HANG_GUARD_S
_PORT_WAIT_S: Final[float] = 120.0


class _NoBrowser:
    def __init__(self) -> None:
        self.opened: list[str] = []

    def __call__(self, url: str) -> bool:
        self.opened.append(url)
        return False


class _Browser:
    def __init__(self, act: Callable[[Mapping[str, str]], None]) -> None:
        self._act: Callable[[Mapping[str, str]], None] = act
        self.query: dict[str, str] = {}
        self.address: str = ""
        self._thread: threading.Thread = threading.Thread()

    def __call__(self, url: str) -> bool:
        self.address = url.partition("?")[0]
        self.query = dict(parse_qsl(urlsplit(url).query))
        self._thread = threading.Thread(target=self._act, args=(self.query,))
        self._thread.start()
        return True

    def close(self) -> None:
        self._thread.join(_TIMEOUT_S)
        assert not self._thread.is_alive()


def _visit(pages: list[httpx.Response], *answers: Mapping[str, str], path: str = CALLBACK_URL) -> None:
    pages.extend(httpx.get(path, params=dict(answer), timeout=_TIMEOUT_S) for answer in answers)


def _failure(mal: FakeMal, browser: _Browser, timeout_s: float = _TIMEOUT_S) -> SignInFailure:
    with pytest.raises(MalSignInError) as caught:
        mal.session.sign_in(threading.Event(), open_browser=browser, timeout_s=timeout_s)
    browser.close()
    assert mal.store.token is None
    return caught.value.reason


def _signed_out(*answers: httpx.Response | Exception) -> FakeMal:
    return FakeMal(scripted(*answers), signed_in=False)


@pytest.fixture(autouse=True)
def _only_user_of_the_port() -> Iterator[None]:
    lock: ProcessLock = ProcessLock(Path(tempfile.gettempdir()) / "anishift-test-mal-callback.lock")
    deadline: float = time.monotonic() + _PORT_WAIT_S
    while not lock.acquire():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    yield
    lock.release()


def test_sign_in_stores_the_token_of_the_agreed_sign_in() -> None:
    pages: list[httpx.Response] = []
    browser: _Browser = _Browser(lambda query: _visit(pages, {"code": _CODE, "state": query["state"]}))
    mal: FakeMal = _signed_out(httpx.Response(200, json=dict(GRANT)))
    mal.session.sign_in(threading.Event(), open_browser=browser, timeout_s=_TIMEOUT_S)
    browser.close()
    assert mal.store.token == MalToken(NEW_ACCESS, NEW_REFRESH, NOW + MONTH_S)
    assert mal.session.signed_in()
    assert browser.address == "https://myanimelist.net/v1/oauth2/authorize"
    assert browser.query["code_challenge_method"] == "plain"
    assert len(browser.query["code_challenge"]) == 128
    assert browser.query["redirect_uri"] == "http://127.0.0.1:47821/callback"
    assert form(mal.sent[0]) == {
        "client_id": CLIENT_ID,
        "grant_type": "authorization_code",
        "code": _CODE,
        "code_verifier": browser.query["code_challenge"],
        "redirect_uri": "http://127.0.0.1:47821/callback",
    }
    assert [page.status_code for page in pages] == [200]
    assert "Możesz zamknąć tę kartę" in pages[0].text
    mal.session.sign_out()
    assert not mal.session.signed_in()


def test_a_client_id_changed_during_a_sign_in_waits_for_the_next_one() -> None:
    mal: FakeMal = _signed_out(httpx.Response(200, json=dict(GRANT)))

    def act(query: Mapping[str, str]) -> None:
        mal.client_id = "another"
        _visit([], {"code": _CODE, "state": query["state"]})

    browser: _Browser = _Browser(act)
    mal.session.sign_in(threading.Event(), open_browser=browser, timeout_s=_TIMEOUT_S)
    browser.close()

    assert browser.query["client_id"] == form(mal.sent[0])["client_id"] == CLIENT_ID


def test_two_sign_ins_in_a_row_use_new_random_values_on_the_same_port() -> None:
    seen: list[dict[str, str]] = []
    for _ in range(2):
        browser: _Browser = _Browser(lambda query: _visit([], {"code": _CODE, "state": query["state"]}))
        _signed_out(httpx.Response(200, json=dict(GRANT))).session.sign_in(
            threading.Event(), open_browser=browser, timeout_s=_TIMEOUT_S
        )
        browser.close()
        seen.append(browser.query)
    assert seen[0]["state"] != seen[1]["state"]
    assert seen[0]["code_challenge"] != seen[1]["code_challenge"]


def test_sign_in_ignores_foreign_answers_and_waits_for_its_own() -> None:
    pages: list[httpx.Response] = []

    def act(query: Mapping[str, str]) -> None:
        _visit(pages, {"code": "foreign", "state": "wrong"}, {"code": "foreign"}, {"state": query["state"]})
        _visit(pages, {"code": "foreign", "state": "żółć"}, {"error": "access_denied", "state": "wrong"})
        _visit(pages, {"code": "foreign", "state": query["state"]}, path="http://127.0.0.1:47821/other")
        _visit(pages, {"code": _CODE, "state": query["state"]})

    browser: _Browser = _Browser(act)
    mal: FakeMal = _signed_out(httpx.Response(200, json=dict(GRANT)))
    mal.session.sign_in(threading.Event(), open_browser=browser, timeout_s=_TIMEOUT_S)
    browser.close()
    assert [page.status_code for page in pages] == [400, 400, 400, 400, 400, 404, 200]
    assert form(mal.sent[0])["code"] == _CODE


def test_sign_in_with_a_wrong_state_only_times_out() -> None:
    browser: _Browser = _Browser(lambda _: _visit([], {"code": _CODE, "state": "wrong"}))
    mal: FakeMal = _signed_out()
    assert _failure(mal, browser, timeout_s=1.0) is SignInFailure.TIMED_OUT
    assert mal.sent == []


def test_sign_in_two_correct_answers_use_only_one_code() -> None:
    results: list[int | None] = []

    def visit(answer: Mapping[str, str]) -> int | None:
        try:
            return httpx.get(CALLBACK_URL, params=dict(answer), timeout=_TIMEOUT_S).status_code
        except httpx.TransportError:
            return None

    def act(query: Mapping[str, str]) -> None:
        with ThreadPoolExecutor(2) as pool:
            visits: list[Future[int | None]] = [
                pool.submit(visit, {"code": code, "state": query["state"]}) for code in ("one", "two")
            ]
        results.extend(future.result() for future in visits)

    browser: _Browser = _Browser(act)
    mal: FakeMal = _signed_out(httpx.Response(200, json=dict(GRANT)))
    mal.session.sign_in(threading.Event(), open_browser=browser, timeout_s=_TIMEOUT_S)
    browser.close()
    assert results.count(200) == 1
    assert form(mal.sent[0])["code"] == ("one", "two")[results.index(200)]
    assert len(mal.sent) == 1


def test_sign_in_denied_by_the_owner_ends_at_once() -> None:
    pages: list[httpx.Response] = []
    browser: _Browser = _Browser(lambda query: _visit(pages, {"error": "access_denied", "state": query["state"]}))
    mal: FakeMal = _signed_out()
    assert _failure(mal, browser) is SignInFailure.DENIED
    assert "nie dostał zgody" in pages[0].text
    assert mal.sent == []


def test_sign_in_cancelled_ends_before_its_deadline() -> None:
    cancelled: threading.Event = threading.Event()
    browser: _Browser = _Browser(lambda _: cancelled.set())
    mal: FakeMal = _signed_out()
    with pytest.raises(MalSignInError) as caught:
        mal.session.sign_in(cancelled, open_browser=browser, timeout_s=300)
    browser.close()
    assert caught.value.reason is SignInFailure.CANCELLED


def test_sign_in_is_not_blocked_by_a_silent_connection() -> None:
    def act(query: Mapping[str, str]) -> None:
        with socket.create_connection(("127.0.0.1", 47821), _TIMEOUT_S):
            _visit([], {"code": _CODE, "state": query["state"]})

    browser: _Browser = _Browser(act)
    mal: FakeMal = _signed_out(httpx.Response(200, json=dict(GRANT)))
    mal.session.sign_in(threading.Event(), open_browser=browser, timeout_s=3)
    browser.close()
    assert mal.session.signed_in()


@pytest.mark.parametrize("shared", [False, True])
def test_sign_in_on_a_busy_port_opens_no_browser(*, shared: bool) -> None:
    browser: _NoBrowser = _NoBrowser()
    with closing(socket.socket()) as other:
        if shared:
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", 47821))
        other.listen()
        with pytest.raises(MalSignInError) as caught:
            _signed_out().session.sign_in(threading.Event(), open_browser=browser)
    assert caught.value.reason is SignInFailure.PORT_BUSY
    assert browser.opened == []


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows lets SO_REUSEADDR take a port in use")
def test_waiting_sign_in_does_not_share_its_port() -> None:
    refused: list[OSError] = []

    def act(query: Mapping[str, str]) -> None:
        with closing(socket.socket()) as thief:
            thief.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                thief.bind(("127.0.0.1", 47821))
            except OSError as error:
                refused.append(error)
        _visit([], {"code": _CODE, "state": query["state"]})

    browser: _Browser = _Browser(act)
    mal: FakeMal = _signed_out(httpx.Response(200, json=dict(GRANT)))
    mal.session.sign_in(threading.Event(), open_browser=browser, timeout_s=_TIMEOUT_S)
    browser.close()
    assert len(refused) == 1


def _raising_browser(_: str) -> bool:
    raise webbrowser.Error


@pytest.mark.parametrize("open_browser", [_NoBrowser(), _raising_browser])
def test_sign_in_without_a_browser_ends_at_once(open_browser: Callable[[str], bool]) -> None:
    with pytest.raises(MalSignInError) as caught:
        _signed_out().session.sign_in(threading.Event(), open_browser=open_browser)
    assert caught.value.reason is SignInFailure.BROWSER_FAILED


def test_sign_in_without_a_client_id_ends_at_once() -> None:
    browser: _NoBrowser = _NoBrowser()
    mal: FakeMal = FakeMal(scripted(), signed_in=False, client_id="")
    with pytest.raises(MalSignInError) as caught:
        mal.session.sign_in(threading.Event(), open_browser=browser)
    assert caught.value.reason is SignInFailure.CLIENT_ID_MISSING
    assert browser.opened == []


@pytest.mark.parametrize("status", [400, 401])
def test_sign_in_with_a_code_refused_by_mal_stores_nothing(status: int) -> None:
    browser: _Browser = _Browser(lambda query: _visit([], {"code": _CODE, "state": query["state"]}))
    assert _failure(_signed_out(httpx.Response(status)), browser) is SignInFailure.CODE_REFUSED


@contextmanager
def _captured() -> Iterator[list[str]]:
    lines: list[str] = []
    handler_id: int = loguru_logger.add(lines.append, format="{message} {extra} {exception}", level="TRACE")
    try:
        yield lines
    finally:
        loguru_logger.remove(handler_id)


def _texts(error: BaseException | None) -> list[str]:
    texts: list[str] = []
    while error is not None:
        texts.extend((str(error), repr(error)))
        if isinstance(error, MalError):
            texts.append(repr(error.context))
        error = error.__cause__ or error.__context__
    return texts


def test_secrets_and_titles_stay_out_of_logs_errors_and_repr(capfd: pytest.CaptureFixture[str]) -> None:
    name: str = "Invented Secret Title"
    account: str = "invented-account"
    listed: dict[str, object] = {"id": 5, "title": name, "my_list_status": {"status": "watching"}}
    page: dict[str, object] = {"data": [{"node": listed, "list_status": {}}], "paging": {}}
    refusal: dict[str, str] = {"error": "invalid", "message": f"{ACCESS} {account} {name}"}
    browser: _Browser = _Browser(
        lambda query: _visit([], {"code": _CODE, "state": "wrong"}, {"code": _CODE, "state": query["state"]})
    )
    texts: list[str] = []
    with _captured() as lines:
        mal: FakeMal = _signed_out(
            httpx.Response(200, json=dict(GRANT)),
            httpx.Response(200, json={"id": 77, "name": account}),
            httpx.Response(200, json=page),
            httpx.Response(200, json={}),
            httpx.Response(200, json=listed),
            httpx.Response(400, json=refusal),
            httpx.ConnectError("offline"),
            httpx.Response(200, text=f"{NEW_ACCESS} {name}"),
            httpx.Response(401, json=refusal),
            httpx.Response(200, text=f"{NEW_ACCESS} {NEW_REFRESH}"),
        )
        mal.session.sign_in(threading.Event(), open_browser=browser, timeout_s=_TIMEOUT_S)
        browser.close()
        texts.append(str(mal.client.account_id()))
        texts.append(repr(mal.client.entries(MalKind.ANIME)))
        texts.append(repr(mal.client.save(MalKind.ANIME, 5, MalChange(score=7))))
        texts.extend((repr(mal.store.token), repr(mal.session), repr(mal.client)))
        with pytest.raises(MalRefusedError) as refused:
            mal.client.entries(MalKind.ANIME)
        texts.extend(_texts(refused.value))
        for _ in range(3):
            with pytest.raises(MalUnavailableError) as failed:
                mal.client.entries(MalKind.ANIME)
            texts.extend(_texts(failed.value))
    printed: str = "".join(capfd.readouterr())
    assert lines
    everything: str = "\n".join([*lines, *texts, printed])
    secrets: tuple[str, ...] = (
        ACCESS,
        REFRESH,
        NEW_ACCESS,
        NEW_REFRESH,
        CLIENT_ID,
        _CODE,
        browser.query["state"],
        browser.query["code_challenge"],
        name,
        account,
    )
    assert [secret for secret in secrets if secret in everything] == []
