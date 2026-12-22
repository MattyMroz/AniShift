"""MyAnimeList domain exception hierarchy; no message carries a token, a client ID, an account or a title."""

from __future__ import annotations

from enum import StrEnum
from typing import ClassVar

from anishift.errors import AniShiftError, ErrorCode, ErrorContext, FatalError, TransientError

__all__ = [
    "MalError",
    "MalLoginRequiredError",
    "MalPausedError",
    "MalRefusedError",
    "MalSignInError",
    "MalStorageError",
    "MalUnavailableError",
    "MalUnconfirmedError",
    "SignInFailure",
]


class SignInFailure(StrEnum):
    """Reason why one sign-in ended without a stored token."""

    CLIENT_ID_MISSING = "client_id_missing"
    PORT_BUSY = "port_busy"
    BROWSER_FAILED = "browser_failed"
    DENIED = "denied"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    CODE_REFUSED = "code_refused"


class MalError(AniShiftError):
    """Base class for every MyAnimeList failure."""

    error_code: ClassVar[ErrorCode] = ErrorCode.API_ERROR

    def __init__(self, message: str = "", *, context: ErrorContext | None = None) -> None:
        """Initialize a MyAnimeList error with its specific default error code."""
        super().__init__(message, context=context or ErrorContext(code=self.error_code, message=message))


class MalRefusedError(MalError, FatalError):
    """MAL permanently refused one request; repeating it unchanged cannot succeed."""

    error_code = ErrorCode.MAL_REFUSED

    def __init__(self, status: int) -> None:
        """Keep the HTTP *status*, where 404 means that MAL does not know the title."""
        self.status: int = status
        super().__init__(f"MyAnimeList refused the request with HTTP {status}")


class MalLoginRequiredError(MalError, FatalError):
    """No usable sign-in is stored, so the owner has to sign in again."""

    error_code = ErrorCode.MAL_LOGIN_REQUIRED


class MalPausedError(MalError, TransientError):
    """MAL asked for a break, so no request is sent before its end."""

    error_code = ErrorCode.MAL_PAUSED

    def __init__(self, until: float) -> None:
        """Keep the end of the break as the epoch time *until*."""
        self.until: float = until
        super().__init__("MyAnimeList paused the requests")


class MalUnavailableError(MalError, TransientError):
    """MAL could not be reached or its answer was unusable; the outcome of a write is unknown."""

    error_code = ErrorCode.MAL_UNAVAILABLE


class MalUnconfirmedError(MalError, TransientError):
    """MAL accepted a change, but the entry could not be read back; the cause names the failure of that read."""

    error_code = ErrorCode.MAL_UNCONFIRMED


class MalSignInError(MalError, FatalError):
    """One sign-in ended without a stored token."""

    error_code = ErrorCode.MAL_SIGN_IN_FAILED

    def __init__(self, reason: SignInFailure) -> None:
        """Keep the *reason* for the caller's own message."""
        self.reason: SignInFailure = reason
        super().__init__(f"MyAnimeList sign-in failed: {reason}")


class MalStorageError(MalError, FatalError):
    """The encrypted token file could not be read, written or removed."""

    error_code = ErrorCode.IO_ERROR
