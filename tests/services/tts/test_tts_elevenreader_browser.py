from __future__ import annotations

import asyncio
import ctypes
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest
from elevenreader_fakes import FakePlaywrightPage
from loguru import logger as loguru_logger
from playwright.async_api import Error as PlaywrightError

from anishift.platform.process_lock import ProcessLock
from anishift.services.tts import TtsProviderUnavailableError
from anishift.services.tts.engines.elevenreader import browser as browser_module
from anishift.services.tts.engines.elevenreader.api_backend import ReaderPage
from anishift.services.tts.engines.elevenreader.browser import (
    ChromeBusyError,
    ChromeMissingError,
    ChromeSession,
    _chrome_args,
    _ProcessInformation,
    _StartupInfo,
    _stop_process,
    hidden_window,
    open_window,
)

pytestmark = pytest.mark.unit


class _Process:
    def __init__(
        self,
        *,
        exited: bool = False,
        stubborn: bool = False,
        unkillable: bool = False,
        terminate_error: OSError | None = None,
    ) -> None:
        self.returncode: int | None = 1 if exited else None
        self.stubborn: bool = stubborn
        self.unkillable: bool = unkillable
        self.terminate_error: OSError | None = terminate_error
        self.exit_requested: bool = False
        self.calls: list[str] = []

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.calls.append("terminate")
        if self.terminate_error is not None:
            raise self.terminate_error
        if not self.stubborn:
            self.returncode = 0

    def wait(self, timeout: float) -> int:
        self.calls.append("wait")
        if self.exit_requested:
            self.returncode = 0
        if self.returncode is None:
            raise subprocess.TimeoutExpired("chrome", timeout)
        return self.returncode

    def kill(self) -> None:
        self.calls.append("kill")
        if not self.unkillable:
            self.returncode = -9


class _Tab:
    def __init__(self, url: str) -> None:
        self.url: str = url
        self.closed: bool = False

    async def close(self) -> None:
        self.closed = True


class _Context:
    def __init__(self) -> None:
        self.pages: list[_Tab] = [_Tab("about:blank"), _Tab("https://elevenreader.io/reader/library")]
        self.scripts: list[str] = []
        self.page_error: Exception | None = None
        self.script_error: Exception | None = None
        self.cleared_domains: list[re.Pattern[str]] = []
        self.tabs: list[FakePlaywrightPage] = []
        self.page_sends: list[tuple[FakePlaywrightPage, str, dict[str, object]]] = []
        self.page_cdp_error: Exception | None = None

    async def clear_cookies(self, *, domain: re.Pattern[str]) -> None:
        self.cleared_domains.append(domain)

    async def new_cdp_session(self, page: FakePlaywrightPage) -> _PageCdp:
        return _PageCdp(self, page)

    async def add_init_script(self, script: str) -> None:
        if self.script_error is not None:
            raise self.script_error
        self.scripts.append(script)

    async def new_page(self) -> FakePlaywrightPage:
        if self.page_error is not None:
            raise self.page_error
        tab: FakePlaywrightPage = FakePlaywrightPage()
        self.tabs.append(tab)
        return tab


class _PageCdp:
    def __init__(self, context: _Context, page: FakePlaywrightPage) -> None:
        self.context: _Context = context
        self.page: FakePlaywrightPage = page

    async def send(self, method: str, params: dict[str, object] | None = None) -> dict[str, object]:
        if self.context.page_cdp_error is not None:
            raise self.context.page_cdp_error
        self.context.page_sends.append((self.page, method, params or {}))
        return {}


class _Cdp:
    def __init__(self, browser: _Browser) -> None:
        self.browser: _Browser = browser

    async def send(self, method: str, params: dict[str, object] | None = None) -> dict[str, object]:
        self.browser.sent.append(method)
        if method != "Browser.close":
            refusal: str = f"Protocol error ({method}): Internal error"
            raise PlaywrightError(refusal)
        self.browser.process.exit_requested = self.browser.exits
        self.browser.connected = False
        message: str = "Target page, context or browser has been closed"
        raise PlaywrightError(message)


class _Browser:
    def __init__(self, process: _Process) -> None:
        self.process: _Process = process
        self.contexts: list[_Context] = [_Context()]
        self.connected: bool = True
        self.exits: bool = True
        self.cdp_error: Exception | None = None
        self.sent: list[str] = []
        self.close_error: Exception | None = None

    def is_connected(self) -> bool:
        return self.connected

    async def new_browser_cdp_session(self) -> _Cdp:
        if self.cdp_error is not None:
            raise self.cdp_error
        return _Cdp(self)

    async def close(self) -> None:
        self.connected = False
        if self.close_error is not None:
            raise self.close_error


class _Chromium:
    def __init__(self, browser: _Browser, failures: int) -> None:
        self.browser: _Browser = browser
        self.failures: int = failures
        self.urls: list[str] = []

    async def connect_over_cdp(self, url: str) -> _Browser:
        self.urls.append(url)
        if self.failures:
            self.failures -= 1
            message: str = "connect ECONNREFUSED"
            raise PlaywrightError(message)
        return self.browser


class _Playwright:
    def __init__(self, browser: _Browser, failures: int) -> None:
        self.chromium: _Chromium = _Chromium(browser, failures)
        self.stopped: bool = False

    async def stop(self) -> None:
        self.stopped = True


class _Starter:
    def __init__(self, playwright: _Playwright, error: Exception | None) -> None:
        self.playwright: _Playwright = playwright
        self.error: Exception | None = error

    async def start(self) -> _Playwright:
        if self.error is not None:
            raise self.error
        return self.playwright


class _Chrome:
    def __init__(self, root: Path) -> None:
        self.root: Path = root
        self.process: _Process = _Process()
        self.browser: _Browser = _Browser(self.process)
        self.playwright: _Playwright = _Playwright(self.browser, failures=1)
        self.argv: list[str] = []
        self.restricted: list[Path] = []
        self.driver_error: Exception | None = None

    def starter(self) -> _Starter:
        return _Starter(self.playwright, self.driver_error)

    def popen(self, argv: list[str], **kwargs: object) -> _Process:
        self.argv = argv
        return self.process


@pytest.fixture
def chrome(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Chrome:
    fake: _Chrome = _Chrome(tmp_path / "elevenreader")
    monkeypatch.setattr(browser_module, "find_chrome", lambda: tmp_path / "chrome.exe")
    monkeypatch.setattr(browser_module, "restrict_directory", fake.restricted.append)
    monkeypatch.setattr(subprocess, "Popen", fake.popen)
    monkeypatch.setattr(browser_module, "async_playwright", fake.starter)
    monkeypatch.setattr(browser_module, "CONNECT_INTERVAL_S", 0.0)
    return fake


def _lock_free(root: Path) -> bool:
    lock: ProcessLock = ProcessLock(root / "chrome.lock")
    acquired: bool = lock.acquire()
    lock.release()
    return acquired


class _User32:
    def __init__(self, windows: dict[int, tuple[bool, int]]) -> None:
        self.windows: dict[int, tuple[bool, int]] = windows
        self.created: list[tuple[object, ...]] = []
        self.enumerated: list[int] = []
        self.posted: list[tuple[int, int]] = []
        self.closed: list[int] = []

    def CreateDesktopW(self, *args: object) -> int:  # noqa: N802
        self.created.append(args)
        return 5

    def CloseDesktop(self, desktop: int) -> bool:  # noqa: N802
        self.closed.append(desktop)
        return True

    def EnumDesktopWindows(self, desktop: int, callback: Callable[[int, int], bool], parameter: int) -> bool:  # noqa: N802
        self.enumerated.append(desktop)
        for window in self.windows:
            callback(window, parameter)
        return True

    def IsWindowVisible(self, window: int) -> bool:  # noqa: N802
        return self.windows[window][0]

    def GetWindow(self, window: int, relation: int) -> int:  # noqa: N802
        assert relation == 4
        return self.windows[window][1]

    def PostMessageW(self, window: int, message: int, wparam: int, lparam: int) -> bool:  # noqa: N802
        self.posted.append((window, message))
        return True


class _Kernel32:
    def __init__(self, *, starts: bool = True, exits: bool = True) -> None:
        self.starts: bool = starts
        self.exits: bool = exits
        self.command: str = ""
        self.desktop: str | None = None
        self.calls: list[tuple[str, int, int]] = []
        self.closed: list[int] = []

    def CreateProcessW(  # noqa: N802, PLR0913, PLR0917
        self,
        application: None,
        command: ctypes.Array[ctypes.c_wchar],
        process_security: None,
        thread_security: None,
        inherit: bool,
        flags: int,
        environment: None,
        directory: None,
        startup: _StartupInfo,
        started: _ProcessInformation,
    ) -> bool:
        assert startup.cb == ctypes.sizeof(_StartupInfo)
        assert not inherit
        self.command = command.value
        self.desktop = startup.lpDesktop
        started.hProcess, started.hThread = 11, 12
        return self.starts

    def WaitForSingleObject(self, handle: int, milliseconds: int) -> int:  # noqa: N802
        self.calls.append(("wait", handle, milliseconds))
        return 0 if self.exits else 0x102

    def TerminateProcess(self, handle: int, code: int) -> bool:  # noqa: N802
        self.calls.append(("terminate", handle, code))
        self.exits = True
        return True

    def CloseHandle(self, handle: int) -> bool:  # noqa: N802
        self.closed.append(handle)
        return True


@pytest.fixture
def win32(monkeypatch: pytest.MonkeyPatch) -> tuple[_User32, _Kernel32]:
    user32: _User32 = _User32({21: (True, 0), 22: (True, 21), 23: (False, 0)})
    kernel32: _Kernel32 = _Kernel32()
    monkeypatch.setattr(browser_module, "_win32", lambda: (user32, kernel32))
    return user32, kernel32


def test_chrome_session_start_launches_attaches_and_keeps_blank_tabs(chrome: _Chrome, tmp_path: Path) -> None:
    session = ChromeSession(chrome.root, headless=True)

    asyncio.run(session.start())

    assert session.alive
    assert chrome.argv[0] == str(tmp_path / "chrome.exe")
    assert "--headless=new" in chrome.argv
    assert f"--user-data-dir={chrome.root / 'chrome-profile'}" in chrome.argv
    assert (chrome.root / "chrome-profile").is_dir()
    assert chrome.restricted == [chrome.root]
    assert len(chrome.playwright.chromium.urls) == 2
    context: _Context = chrome.browser.contexts[0]
    assert "__readerSpeed" in context.scripts[0]
    assert [tab.closed for tab in context.pages] == [False, False]
    assert not _lock_free(chrome.root)
    asyncio.run(session.close())


def test_chrome_session_closes_blank_tabs_once_after_its_first_own_tab(chrome: _Chrome) -> None:
    session = ChromeSession(chrome.root, headless=False)
    context: _Context = chrome.browser.contexts[0]

    async def scenario() -> list[list[bool]]:
        await session.start()
        try:
            started: list[bool] = [tab.closed for tab in context.pages]
            await session.new_page()
            opened: list[bool] = [tab.closed for tab in context.pages]
            await session.new_page()
            return [started, opened]
        finally:
            await session.close()

    assert asyncio.run(scenario()) == [[False, False], [True, False]]
    assert len(context.tabs) == 2
    assert [tab.closed for tab in context.pages] == [True, False]


def test_chrome_session_close_asks_chrome_to_exit_and_releases_lock(chrome: _Chrome) -> None:
    session = ChromeSession(chrome.root, headless=True)
    asyncio.run(session.start())

    asyncio.run(session.close())
    asyncio.run(session.close())

    assert not session.alive
    assert chrome.browser.sent == ["Browser.close"]
    assert chrome.playwright.stopped
    assert chrome.process.calls == ["wait"]
    assert _lock_free(chrome.root)


def test_chrome_session_close_chrome_ignoring_exit_request_terminates_it(chrome: _Chrome) -> None:
    session = ChromeSession(chrome.root, headless=True)
    asyncio.run(session.start())
    chrome.browser.exits = False
    captured: list[str] = []
    handler_id: int = loguru_logger.add(lambda message: captured.append(str(message)), level="WARNING")

    try:
        asyncio.run(session.close())
    finally:
        loguru_logger.remove(handler_id)

    assert any("ignored the exit request" in message for message in captured)
    assert chrome.browser.sent == ["Browser.close"]
    assert chrome.process.calls == ["wait", "terminate", "wait"]
    assert _lock_free(chrome.root)


def test_chrome_session_close_without_cdp_session_terminates_without_waiting(chrome: _Chrome) -> None:
    session = ChromeSession(chrome.root, headless=True)
    asyncio.run(session.start())
    chrome.browser.cdp_error = PlaywrightError("Browser has been closed")

    asyncio.run(session.close())

    assert chrome.browser.sent == []
    assert chrome.process.calls == ["terminate", "wait"]
    assert _lock_free(chrome.root)


def test_chrome_session_forget_site_clears_only_elevenreader_cookies_and_origin_data(chrome: _Chrome) -> None:
    session = ChromeSession(chrome.root, headless=True)
    asyncio.run(session.start())

    asyncio.run(session.forget_site())
    asyncio.run(session.close())

    domain: re.Pattern[str] = chrome.browser.contexts[0].cleared_domains[0]
    assert [bool(domain.search(name)) for name in ("elevenreader.io", ".elevenreader.io", "app.elevenreader.io")] == [
        True,
        True,
        True,
    ]
    assert [bool(domain.search(name)) for name in ("google.com", ".accounts.google.com", "notelevenreader.io")] == [
        False,
        False,
        False,
    ]
    context: _Context = chrome.browser.contexts[0]
    assert chrome.browser.sent == ["Browser.close"]
    assert context.page_sends == [
        (context.tabs[0], "Storage.clearDataForOrigin", {"origin": "https://elevenreader.io", "storageTypes": "all"})
    ]
    assert context.tabs[0].closed


def test_chrome_session_forget_site_cdp_failing_raises_unavailable_and_closes_its_tab(chrome: _Chrome) -> None:
    session = ChromeSession(chrome.root, headless=True)
    asyncio.run(session.start())
    context: _Context = chrome.browser.contexts[0]
    context.page_cdp_error = PlaywrightError("Protocol error (Storage.clearDataForOrigin): Internal error")

    with pytest.raises(TtsProviderUnavailableError, match="site data") as raised:
        asyncio.run(session.forget_site())
    asyncio.run(session.close())

    assert raised.value.__cause__ is None
    assert context.tabs[0].closed


def test_chrome_session_forget_site_before_start_raises_unavailable(chrome: _Chrome) -> None:
    with pytest.raises(TtsProviderUnavailableError, match="not started"):
        asyncio.run(ChromeSession(chrome.root, headless=True).forget_site())


def test_open_window_starts_plain_detached_chrome_on_library_without_debugging(
    chrome: _Chrome, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    flags: list[object] = []

    def popen(argv: list[str], **kwargs: object) -> _Process:
        chrome.argv = argv
        flags.append(kwargs.get("creationflags"))
        return chrome.process

    monkeypatch.setattr(subprocess, "Popen", popen)

    open_window(chrome.root)

    assert chrome.argv == [
        str(tmp_path / "chrome.exe"),
        f"--user-data-dir={chrome.root / 'chrome-profile'}",
        "--no-first-run",
        "--no-default-browser-check",
        "--no-proxy-server",
        "https://elevenreader.io/reader/library",
    ]
    assert flags == [getattr(subprocess, "DETACHED_PROCESS", 0)]
    assert chrome.restricted == [chrome.root]
    assert chrome.playwright.chromium.urls == []
    assert _lock_free(chrome.root)


def test_open_window_without_chrome_raises_missing(chrome: _Chrome, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_module, "find_chrome", lambda: None)

    with pytest.raises(ChromeMissingError):
        open_window(chrome.root)

    assert chrome.argv == []


def test_hidden_window_runs_plain_chrome_on_hidden_desktop_and_closes_its_main_window(
    chrome: _Chrome, win32: tuple[_User32, _Kernel32], tmp_path: Path
) -> None:
    user32, kernel32 = win32

    asyncio.run(hidden_window(chrome.root, 0.0))

    assert user32.created == [("anishift-renewal", None, None, 0, 0x10000000, None)]
    assert kernel32.desktop == "winsta0\\anishift-renewal"
    assert kernel32.command == subprocess.list2cmdline(
        [
            str(tmp_path / "chrome.exe"),
            f"--user-data-dir={chrome.root / 'chrome-profile'}",
            "--no-first-run",
            "--no-default-browser-check",
            "--no-proxy-server",
            "https://elevenreader.io/reader/library",
        ]
    )
    assert user32.enumerated == [5]
    assert user32.posted == [(21, 0x0010)]
    assert kernel32.calls == [("wait", 11, 15000)]
    assert sorted(kernel32.closed) == [11, 12]
    assert user32.closed == [5]
    assert chrome.argv == []
    assert _lock_free(chrome.root)


@pytest.mark.parametrize(
    ("windows", "calls"),
    [
        ({21: (True, 0)}, [("wait", 11, 15000), ("terminate", 11, 1), ("wait", 11, 15000)]),
        ({}, [("wait", 11, 0), ("terminate", 11, 1), ("wait", 11, 15000)]),
    ],
)
def test_hidden_window_chrome_not_exiting_is_terminated_and_its_handles_closed(
    chrome: _Chrome,
    win32: tuple[_User32, _Kernel32],
    windows: dict[int, tuple[bool, int]],
    calls: list[tuple[str, int, int]],
) -> None:
    user32, kernel32 = win32
    user32.windows = windows
    kernel32.exits = False

    asyncio.run(hidden_window(chrome.root, 0.0))

    assert kernel32.calls == calls
    assert sorted(kernel32.closed) == [11, 12]
    assert user32.closed == [5]
    assert _lock_free(chrome.root)


def test_hidden_window_cancelled_still_closes_chrome_and_desktop(
    chrome: _Chrome, win32: tuple[_User32, _Kernel32]
) -> None:
    user32, kernel32 = win32

    async def cancel() -> None:
        task: asyncio.Task[None] = asyncio.create_task(hidden_window(chrome.root, 60.0))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())

    assert user32.posted == [(21, 0x0010)]
    assert sorted(kernel32.closed) == [11, 12]
    assert user32.closed == [5]
    assert _lock_free(chrome.root)


def test_hidden_window_chrome_failing_to_start_raises_unavailable_and_closes_desktop(
    chrome: _Chrome, win32: tuple[_User32, _Kernel32]
) -> None:
    user32, kernel32 = win32
    kernel32.starts = False

    with pytest.raises(TtsProviderUnavailableError, match="could not be started"):
        asyncio.run(hidden_window(chrome.root, 0.0))

    assert user32.closed == [5]
    assert kernel32.closed == []
    assert _lock_free(chrome.root)


def test_hidden_window_with_profile_locked_raises_busy_and_creates_no_desktop(
    chrome: _Chrome, win32: tuple[_User32, _Kernel32]
) -> None:
    user32, _ = win32
    chrome.root.mkdir(parents=True)
    holder: ProcessLock = ProcessLock(chrome.root / "chrome.lock")
    assert holder.acquire()

    try:
        with pytest.raises(ChromeBusyError):
            asyncio.run(hidden_window(chrome.root, 0.0))
    finally:
        holder.release()

    assert user32.created == []


def test_chrome_session_close_browser_breaking_still_stops_chrome_and_releases_lock(chrome: _Chrome) -> None:
    session = ChromeSession(chrome.root, headless=True)
    asyncio.run(session.start())
    chrome.browser.close_error = RuntimeError("driver crashed")

    with pytest.raises(RuntimeError, match="driver crashed"):
        asyncio.run(session.close())

    assert chrome.playwright.stopped
    assert chrome.process.calls == ["wait"]
    assert _lock_free(chrome.root)


def test_chrome_session_close_gone_browser_is_tolerated(chrome: _Chrome) -> None:
    session = ChromeSession(chrome.root, headless=True)
    asyncio.run(session.start())
    chrome.browser.close_error = PlaywrightError("Browser has been closed")

    asyncio.run(session.close())

    assert chrome.process.calls == ["wait"]
    assert _lock_free(chrome.root)


def test_chrome_session_start_without_chrome_raises_missing_and_keeps_lock_free(
    chrome: _Chrome,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser_module, "find_chrome", lambda: None)

    with pytest.raises(ChromeMissingError):
        asyncio.run(ChromeSession(chrome.root, headless=True).start())

    assert chrome.argv == []


def test_chrome_session_start_with_profile_locked_raises_busy(chrome: _Chrome) -> None:
    chrome.root.mkdir(parents=True)
    holder: ProcessLock = ProcessLock(chrome.root / "chrome.lock")
    assert holder.acquire()

    try:
        with pytest.raises(ChromeBusyError) as error:
            asyncio.run(ChromeSession(chrome.root, headless=True).start())
    finally:
        holder.release()

    assert error.value.retry_after_s == 60.0
    assert chrome.argv == []


@pytest.mark.skipif(sys.platform != "win32", reason="Chrome holds its profile lockfile only on Windows")
def test_chrome_session_start_with_chrome_left_on_profile_raises_busy_and_starts_nothing(chrome: _Chrome) -> None:
    profile: Path = chrome.root / "chrome-profile"
    profile.mkdir(parents=True)
    (profile / "lockfile").write_bytes(b"")

    with (profile / "lockfile").open("rb"), pytest.raises(ChromeBusyError):
        asyncio.run(ChromeSession(chrome.root, headless=True).start())

    assert chrome.argv == []
    assert _lock_free(chrome.root)


def test_chrome_session_start_removes_stale_chrome_lockfile_and_starts(chrome: _Chrome) -> None:
    profile: Path = chrome.root / "chrome-profile"
    profile.mkdir(parents=True)
    (profile / "lockfile").write_bytes(b"")
    session = ChromeSession(chrome.root, headless=True)

    asyncio.run(session.start())

    assert not (profile / "lockfile").exists()
    assert session.alive
    asyncio.run(session.close())


def test_chrome_session_start_chrome_exiting_raises_unavailable_and_cleans_up(chrome: _Chrome) -> None:
    chrome.process.returncode = 1
    session = ChromeSession(chrome.root, headless=True)

    with pytest.raises(TtsProviderUnavailableError, match="attach"):
        asyncio.run(session.start())

    assert not session.alive
    assert chrome.playwright.stopped
    assert chrome.process.calls == []
    assert _lock_free(chrome.root)


@pytest.mark.parametrize("failing", ["driver", "init_script"])
def test_chrome_session_start_playwright_failing_raises_unavailable_and_cleans_up(
    chrome: _Chrome, failing: str
) -> None:
    error: PlaywrightError = PlaywrightError("Target page, context or browser has been closed")
    if failing == "driver":
        chrome.driver_error = error
    else:
        chrome.browser.contexts[0].script_error = error
    session = ChromeSession(chrome.root, headless=True)

    with pytest.raises(TtsProviderUnavailableError) as raised:
        asyncio.run(session.start())

    assert raised.value.__cause__ is None
    assert not session.alive
    assert chrome.process.returncode is not None
    assert _lock_free(chrome.root)


def test_chrome_session_start_popen_failing_raises_unavailable(
    chrome: _Chrome,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(argv: list[str], **kwargs: object) -> _Process:
        message: str = "access denied"
        raise PermissionError(message)

    monkeypatch.setattr(subprocess, "Popen", refuse)

    with pytest.raises(TtsProviderUnavailableError) as error:
        asyncio.run(ChromeSession(chrome.root, headless=True).start())

    assert error.value.__cause__ is None
    assert _lock_free(chrome.root)


def test_chrome_session_new_page_wraps_tab_or_raises_unavailable(chrome: _Chrome) -> None:
    session = ChromeSession(chrome.root, headless=True)
    with pytest.raises(TtsProviderUnavailableError, match="not started"):
        asyncio.run(session.new_page())

    async def scenario() -> ReaderPage:
        await session.start()
        try:
            page: ReaderPage = await session.new_page()
            chrome.browser.contexts[0].page_error = PlaywrightError("Target closed")
            with pytest.raises(TtsProviderUnavailableError, match="tab"):
                await session.new_page()
            return page
        finally:
            await session.close()

    assert isinstance(asyncio.run(scenario()), ReaderPage)


def test_headless_args_carry_debugging_port_profile_and_silent_headless_flags(tmp_path: Path) -> None:
    args: list[str] = _chrome_args(tmp_path / "chrome.exe", tmp_path / "profile", 9333, headless=True)

    assert args[0] == str(tmp_path / "chrome.exe")
    assert "--remote-debugging-port=9333" in args
    assert f"--user-data-dir={tmp_path / 'profile'}" in args
    assert "--headless=new" in args
    assert "--mute-audio" in args
    assert "--no-proxy-server" in args
    assert args[-1] == "about:blank"


@pytest.mark.parametrize(
    ("process", "calls"),
    [
        (_Process(exited=True), []),
        (_Process(), ["terminate", "wait"]),
        (_Process(stubborn=True), ["terminate", "wait", "kill", "wait"]),
        (_Process(terminate_error=PermissionError("gone")), ["terminate", "kill", "wait"]),
    ],
)
def test_stop_process_state_stops_with_matching_calls(process: _Process, calls: list[str]) -> None:
    _stop_process(cast("subprocess.Popen[bytes]", process), grace_s=0.0)

    assert process.calls == calls
    assert process.returncode is not None


def test_stop_process_unkillable_chrome_warns_without_raising() -> None:
    process = _Process(stubborn=True, unkillable=True)
    captured: list[str] = []
    handler_id: int = loguru_logger.add(lambda message: captured.append(str(message)), level="WARNING")

    try:
        _stop_process(cast("subprocess.Popen[bytes]", process), grace_s=0.0)
    finally:
        loguru_logger.remove(handler_id)

    assert process.calls == ["terminate", "wait", "kill", "wait"]
    assert any("could not be stopped" in message for message in captured)
