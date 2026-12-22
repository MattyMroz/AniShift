"""Encryption of small secrets with the key of the current Windows account."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import TYPE_CHECKING, Final

from anishift.errors import ErrorCode, ErrorContext, FatalError

if TYPE_CHECKING:
    from _ctypes import CFuncPtr

__all__ = ["ProtectedDataError", "protect", "unprotect"]

# ── Constants ─────────────────────────────────────────────────────────────────

_UI_FORBIDDEN: Final[int] = 0x1
"""DPAPI flag that fails the call instead of showing a Windows prompt."""

_NOT_WINDOWS_MESSAGE: Final[str] = "Account encryption works only on Windows"
"""Refusal stated on a system without DPAPI."""

_ENCRYPT_FAILED_MESSAGE: Final[str] = "Windows could not encrypt the data for this account"
"""Refusal stated when DPAPI cannot encrypt."""

_DECRYPT_FAILED_MESSAGE: Final[str] = "The data is damaged or belongs to another Windows account"
"""Refusal stated when DPAPI cannot decrypt."""


# ── Types ─────────────────────────────────────────────────────────────────────


class ProtectedDataError(FatalError):
    """Raised when data cannot be encrypted or decrypted for the current account."""


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


# ── Encryption ────────────────────────────────────────────────────────────────


def protect(data: bytes) -> bytes:
    """Encrypt *data* so that only the current Windows account can read it."""
    return _transform("CryptProtectData", data, _ENCRYPT_FAILED_MESSAGE)


def unprotect(data: bytes) -> bytes:
    """Decrypt *data* made by :func:`protect` under the same Windows account."""
    return _transform("CryptUnprotectData", data, _DECRYPT_FAILED_MESSAGE)


def _transform(function: str, data: bytes, failure: str) -> bytes:
    if sys.platform != "win32":
        raise _refused(_NOT_WINDOWS_MESSAGE)
    crypt32: ctypes.CDLL = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32: ctypes.CDLL = ctypes.WinDLL("kernel32", use_last_error=True)
    transform: CFuncPtr = getattr(crypt32, function)
    transform.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    transform.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    buffer: ctypes.Array[ctypes.c_char] = ctypes.create_string_buffer(data, len(data))
    source: _DataBlob = _DataBlob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
    result: _DataBlob = _DataBlob()
    if not transform(ctypes.byref(source), None, None, None, None, _UI_FORBIDDEN, ctypes.byref(result)):
        raise _refused(failure, windows_error=ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32.LocalFree(result.data)


def _refused(message: str, *, windows_error: int | None = None) -> ProtectedDataError:
    details: dict[str, int] = {} if windows_error is None else {"windows_error": windows_error}
    return ProtectedDataError(context=ErrorContext(code=ErrorCode.IO_ERROR, message=message, details=details))
