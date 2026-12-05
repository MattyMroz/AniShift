"""Google Chrome on the ElevenReader profile: attached over CDP, headless or in a window, or a plain undriven window."""

from __future__ import annotations

import asyncio
import ctypes
import socket
import subprocess
import sys
from ctypes import wintypes
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from .api_backend import ReaderPage, claim_profile, speed_script, unavailable_error
from .config import find_chrome, lock_file, profile_dir
from .constants import CONNECT_ATTEMPTS, CONNECT_INTERVAL_S, LIBRARY_URL, PAGE_SPEED, SITE_COOKIE_DOMAIN, SITE_ORIGIN
from .host import (
    CHROME_MISSING_HINT,
    NAME,
    PROFILE_HINT,
    ChromeBusyError,
    ChromeMissingError,
    ErrorCode,
    ErrorContext,
    PrivateDirectoryError,
    ProcessLock,
    TtsConfigError,
    busy_error,
    get_logger,
    independent_child_flags,
    restrict_directory,
)

if TYPE_CHECKING:
    from pathlib import Path

    from playwright.async_api import Browser, BrowserContext, CDPSession, Page, Playwright

__all__ = ["ChromeBusyError", "ChromeMissingError", "ChromeSession", "hidden_window", "open_window"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_LOOPBACK: Final[str] = "127.0.0.1"
"""Interface the remote debugging port listens on."""

_EXIT_TIMEOUT_S: Final[float] = 10.0
"""Wait for Chrome to exit after an exit request or terminate before the next, harder stop."""

_BLANK_URLS: Final[frozenset[str]] = frozenset({"about:blank", "chrome://newtab/", "chrome://new-tab-page/"})
"""Empty start tabs, closed only after the first own tab opens, because a windowed Chrome exits with its last tab."""

_PROFILE_ARGS: Final[tuple[str, ...]] = ("--no-first-run", "--no-default-browser-check", "--no-proxy-server")
"""Flags of every Chrome started on the profile; skipping the proxy lookup saves seconds on each start."""

_HEADLESS_ARGS: Final[tuple[str, ...]] = (
    "--headless=new",
    "--window-size=1600,1000",
    "--autoplay-policy=no-user-gesture-required",
    "--mute-audio",
)
"""Flags for a recording run: no window, desktop layout, silent playback without a user gesture."""

_RENEWAL_DESKTOP: Final[str] = f"{NAME}-renewal"
"""Windows desktop of the renewal window, never switched to, so nothing shows on the user's screen."""

_GENERIC_ALL: Final[int] = 0x10000000
"""Full access to the renewal desktop."""

_CLOSE_WAIT_MS: Final[int] = 15000
"""Wait for the renewal Chrome to exit after ``WM_CLOSE`` before it is terminated."""

_WAIT_OBJECT_0: Final[int] = 0
"""``WaitForSingleObject`` result of a process that exited."""

_WM_CLOSE: Final[int] = 0x0010
"""Windows message that closes a window the way its close button does."""

_GW_OWNER: Final[int] = 4
"""``GetWindow`` relation of an owned window to its owner; a main window has none."""


class _StartupInfo(ctypes.Structure):
    """Windows ``STARTUPINFOW``."""

    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class _ProcessInformation(ctypes.Structure):
    """Windows ``PROCESS_INFORMATION``."""

    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


@dataclass(frozen=True, slots=True)
class _HiddenChrome:
    """Handles of a Chrome started on the renewal desktop."""

    desktop: int
    process: int


class ChromeSession:
    """One Chrome process on the private profile, attached over CDP and owned until :meth:`close`."""

    def __init__(self, root: Path, *, headless: bool) -> None:
        """Bind the session to the ElevenReader *root*, without starting anything yet."""
        self._root: Path = root
        self._headless: bool = headless
        self._lock: ProcessLock = ProcessLock(lock_file(root))
        self._process: subprocess.Popen[bytes] | None = None
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._blank_tabs: list[Page] = []

    @property
    def alive(self) -> bool:
        """Whether the browser is started, attached and its process still runs."""
        return (
            self._browser is not None
            and self._browser.is_connected()
            and self._process is not None
            and self._process.poll() is None
        )

    async def start(self) -> None:
        """Lock the profile, restrict it to the current account, start Chrome and attach to it."""
        if self.alive:
            return
        chrome: Path = _chrome()
        if not claim_profile(self._lock, self._root):
            raise busy_error()
        try:
            await self._launch(chrome)
        except BaseException:
            await self.close()
            raise

    async def new_page(self) -> ReaderPage:
        """Open a fresh tab in the attached browser."""
        if self._context is None:
            message: str = "ElevenReader browser is not started"
            raise unavailable_error(message)
        try:
            tab: Page = await self._context.new_page()
            blank_tabs, self._blank_tabs = self._blank_tabs, []
            for blank in blank_tabs:
                await blank.close()
            return ReaderPage(tab)
        except PlaywrightError:
            reason: str = "ElevenReader browser could not open a tab"
            raise unavailable_error(reason) from None

    async def forget_site(self) -> None:
        """Delete the ElevenReader cookies and site data from the profile, leaving every other site alone."""
        if self._context is None:
            message: str = "ElevenReader browser is not started"
            raise unavailable_error(message)
        try:
            await self._context.clear_cookies(domain=SITE_COOKIE_DOMAIN)
            tab: Page = await self._context.new_page()
            try:
                cdp: CDPSession = await self._context.new_cdp_session(tab)
                await cdp.send("Storage.clearDataForOrigin", {"origin": SITE_ORIGIN, "storageTypes": "all"})
            finally:
                await tab.close()
        except PlaywrightError:
            reason: str = "ElevenReader site data could not be deleted"
            raise unavailable_error(reason) from None

    async def close(self) -> None:
        """Ask Chrome to exit so the profile is saved, detach, stop it and release the lock; safe to repeat."""
        browser: Browser | None = self._browser
        playwright: Playwright | None = self._playwright
        process: subprocess.Popen[bytes] | None = self._process
        self._browser, self._playwright, self._process, self._context = None, None, None, None
        self._blank_tabs = []
        exiting: bool = False
        try:
            exiting = await _request_exit(browser)
            await _detach(browser, playwright)
        finally:
            try:
                if process is not None:
                    await asyncio.to_thread(_stop_process, process, grace_s=_EXIT_TIMEOUT_S if exiting else 0.0)
            finally:
                self._lock.release()

    async def _launch(self, chrome: Path) -> None:
        user_data: Path = _prepared_profile(self._root)
        port: int = _free_port()
        try:
            process: subprocess.Popen[bytes] = subprocess.Popen(  # noqa: S603 - installed Chrome with own argv
                _chrome_args(chrome, user_data, port, headless=self._headless),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            reason: str = "Google Chrome could not be started"
            raise unavailable_error(reason) from None
        self._process = process
        try:
            await self._attach(process, port)
        except PlaywrightError:
            reason = "ElevenReader could not drive Chrome"
            raise unavailable_error(reason) from None
        logger.info("ElevenReader browser started", headless=self._headless)

    async def _attach(self, process: subprocess.Popen[bytes], port: int) -> None:
        playwright: Playwright = await async_playwright().start()
        self._playwright = playwright
        browser: Browser = await _connect(playwright, process, port)
        self._browser = browser
        context: BrowserContext = browser.contexts[0]
        self._context = context
        if self._headless:
            await context.add_init_script(speed_script(PAGE_SPEED))
        self._blank_tabs = [page for page in context.pages if page.url in _BLANK_URLS]


def open_window(root: Path) -> None:
    """Start a plain Chrome window on the library, detached and undriven, for the owner to sign in himself."""
    chrome: Path = _chrome()
    user_data: Path = _prepared_profile(root)
    try:
        subprocess.Popen(  # noqa: S603 - installed Chrome with own argv
            _window_args(chrome, user_data),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | independent_child_flags(),
        )
    except OSError:
        reason: str = "Google Chrome could not be started"
        raise unavailable_error(reason) from None
    logger.info("ElevenReader sign-in window opened")


async def hidden_window(root: Path, wait_s: float) -> None:
    """Hold the profile, show the library in a plain undriven Chrome on a hidden desktop for *wait_s*, close it."""
    chrome: Path = _chrome()
    lock: ProcessLock = ProcessLock(lock_file(root))
    if not claim_profile(lock, root):
        raise busy_error()
    try:
        hidden: _HiddenChrome = _start_hidden(_window_args(chrome, _prepared_profile(root)))
        logger.info("ElevenReader hidden window opened")
        try:
            await asyncio.sleep(wait_s)
        finally:
            await asyncio.to_thread(_close_hidden, hidden)
    finally:
        lock.release()


def _chrome() -> Path:
    chrome: Path | None = find_chrome()
    if chrome is None:
        raise ChromeMissingError(context=_missing_chrome_context())
    return chrome


def _prepared_profile(root: Path) -> Path:
    user_data: Path = profile_dir(root)
    try:
        user_data.mkdir(parents=True, exist_ok=True)
        restrict_directory(root)
    except (OSError, PrivateDirectoryError) as error:
        raise TtsConfigError(context=_profile_context()) from error
    return user_data


async def _connect(playwright: Playwright, process: subprocess.Popen[bytes], port: int) -> Browser:
    for _ in range(CONNECT_ATTEMPTS):
        if process.poll() is not None:
            break
        try:
            return await playwright.chromium.connect_over_cdp(f"http://{_LOOPBACK}:{port}")
        except PlaywrightError:
            await asyncio.sleep(CONNECT_INTERVAL_S)
    reason: str = "ElevenReader could not attach to Chrome"
    raise unavailable_error(reason)


def _chrome_args(chrome: Path, user_data: Path, port: int, *, headless: bool) -> list[str]:
    args: list[str] = [str(chrome), f"--remote-debugging-port={port}", f"--user-data-dir={user_data}", *_PROFILE_ARGS]
    if headless:
        args.extend(_HEADLESS_ARGS)
    return [*args, "about:blank"]


def _window_args(chrome: Path, user_data: Path) -> list[str]:
    return [str(chrome), f"--user-data-dir={user_data}", *_PROFILE_ARGS, LIBRARY_URL]


def _start_hidden(args: list[str]) -> _HiddenChrome:
    user32, kernel32 = _win32()
    desktop: int | None = user32.CreateDesktopW(_RENEWAL_DESKTOP, None, None, 0, _GENERIC_ALL, None)
    if not desktop:
        reason: str = "ElevenReader could not create a hidden desktop"
        raise unavailable_error(reason)
    startup: _StartupInfo = _StartupInfo()
    startup.cb = ctypes.sizeof(_StartupInfo)
    startup.lpDesktop = f"winsta0\\{_RENEWAL_DESKTOP}"
    started: _ProcessInformation = _ProcessInformation()
    command: ctypes.Array[ctypes.c_wchar] = ctypes.create_unicode_buffer(subprocess.list2cmdline(args))
    if not kernel32.CreateProcessW(None, command, None, None, False, 0, None, None, startup, started):
        user32.CloseDesktop(desktop)
        reason = "Google Chrome could not be started"
        raise unavailable_error(reason)
    kernel32.CloseHandle(started.hThread)
    return _HiddenChrome(desktop=desktop, process=started.hProcess)


def _close_hidden(hidden: _HiddenChrome) -> None:
    user32, kernel32 = _win32()
    try:
        asked: bool = _post_close(user32, hidden.desktop) > 0
        if kernel32.WaitForSingleObject(hidden.process, _CLOSE_WAIT_MS if asked else 0) != _WAIT_OBJECT_0:
            logger.warning("ElevenReader hidden window ignored the close request and is stopped by force")
            kernel32.TerminateProcess(hidden.process, 1)
            kernel32.WaitForSingleObject(hidden.process, _CLOSE_WAIT_MS)
    finally:
        kernel32.CloseHandle(hidden.process)
        user32.CloseDesktop(hidden.desktop)
    logger.info("ElevenReader hidden window closed", asked=asked)


def _post_close(user32: ctypes.CDLL, desktop: int) -> int:
    if sys.platform != "win32":
        return 0
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    windows: list[int] = []

    def collect(window: int, _parameter: int) -> bool:
        if user32.IsWindowVisible(window) and not user32.GetWindow(window, _GW_OWNER):
            windows.append(window)
        return True

    user32.EnumDesktopWindows(desktop, callback_type(collect), 0)
    return sum(bool(user32.PostMessageW(window, _WM_CLOSE, 0, 0)) for window in windows)


def _win32() -> tuple[ctypes.CDLL, ctypes.CDLL]:
    if sys.platform != "win32":
        reason: str = "ElevenReader needs Windows for the hidden window"
        raise unavailable_error(reason)
    user32: ctypes.CDLL = ctypes.WinDLL("user32", use_last_error=True)
    user32.CreateDesktopW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    user32.EnumDesktopWindows.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    kernel32: ctypes.CDLL = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(_StartupInfo),
        ctypes.POINTER(_ProcessInformation),
    ]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return user32, kernel32


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((_LOOPBACK, 0))
        port: int = probe.getsockname()[1]
    return port


async def _request_exit(browser: Browser | None) -> bool:
    if browser is None or not browser.is_connected():
        return False
    try:
        cdp: CDPSession = await browser.new_browser_cdp_session()
    except PlaywrightError:
        return False
    try:
        await asyncio.wait_for(cdp.send("Browser.close"), timeout=_EXIT_TIMEOUT_S)
    except PlaywrightError:
        logger.debug("ElevenReader browser closed its connection while exiting")
    except TimeoutError:
        logger.warning("ElevenReader Chrome did not answer the exit request and is stopped by force")
        return False
    return True


async def _detach(browser: Browser | None, playwright: Playwright | None) -> None:
    try:
        if browser is not None:
            await browser.close()
    except PlaywrightError:
        logger.debug("ElevenReader browser was already disconnected")
    finally:
        if playwright is not None:
            await _stop_driver(playwright)


async def _stop_driver(playwright: Playwright) -> None:
    try:
        await playwright.stop()
    except PlaywrightError:
        logger.debug("ElevenReader Playwright driver was already stopped")


def _stop_process(process: subprocess.Popen[bytes], *, grace_s: float) -> None:
    if process.poll() is not None or _exits_within(process, grace_s):
        return
    try:
        process.terminate()
        process.wait(timeout=_EXIT_TIMEOUT_S)
    except subprocess.TimeoutExpired, OSError:
        _kill(process)


def _exits_within(process: subprocess.Popen[bytes], timeout_s: float) -> bool:
    if timeout_s <= 0:
        return False
    try:
        process.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        logger.warning("ElevenReader Chrome ignored the exit request and is stopped by force")
        return False
    return True


def _kill(process: subprocess.Popen[bytes]) -> None:
    try:
        process.kill()
        process.wait(timeout=_EXIT_TIMEOUT_S)
    except subprocess.TimeoutExpired, OSError:
        logger.warning("ElevenReader Chrome could not be stopped")


def _missing_chrome_context() -> ErrorContext:
    return ErrorContext(
        code=ErrorCode.TTS_CONFIG_INVALID, message="Google Chrome is not installed", suggestion=CHROME_MISSING_HINT
    )


def _profile_context() -> ErrorContext:
    return ErrorContext(
        code=ErrorCode.TTS_CONFIG_INVALID,
        message="ElevenReader browser profile could not be prepared",
        suggestion=PROFILE_HINT,
    )
