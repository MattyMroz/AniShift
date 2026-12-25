"""Windows clipboard boundary of the panel."""

from __future__ import annotations

import codecs
import shutil
import subprocess
import sys
from typing import Final

from anishift.utils.logger import get_logger

logger = get_logger(__name__)

_UNICODE_TEXT: Final[int] = 13
"""Windows clipboard format CF_UNICODETEXT."""


def read_text() -> str:
    """Return the text of the clipboard, empty when it holds none or another program keeps it open."""
    if sys.platform != "win32":
        return ""
    import ctypes  # noqa: PLC0415

    user32: ctypes.CDLL = ctypes.WinDLL("user32")
    kernel32: ctypes.CDLL = ctypes.WinDLL("kernel32")
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    if not user32.OpenClipboard(None):
        logger.warning("The clipboard was not read, because another program keeps it open")
        return ""
    try:
        handle: int | None = user32.GetClipboardData(_UNICODE_TEXT)
        address: int | None = kernel32.GlobalLock(handle) if handle else None
        if not address:
            return ""
        try:
            return ctypes.wstring_at(address)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def copy_text(value: str) -> bool:
    """Copy Unicode through clip.exe without placing the text in process arguments."""
    executable: str | None = shutil.which("clip.exe")
    if executable is None:
        return False
    try:
        subprocess.run(  # noqa: S603
            [executable],
            input=codecs.BOM_UTF16_LE + value.encode("utf-16-le"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning("Anime clipboard copy failed", error_class=type(error).__name__)
        return False
    return True
