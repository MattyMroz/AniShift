"""Songs domain exception hierarchy; no message carries lyrics, a translation or a title."""

from __future__ import annotations

from typing import ClassVar

from anishift.errors import AniShiftError, ErrorCode, ErrorContext, FatalError, TransientError

__all__ = ["SongError", "SongFileError", "SongLookError", "SongSourceError", "SongTranslationError"]


class SongError(AniShiftError):
    """Base class for every songs-domain failure."""

    error_code: ClassVar[ErrorCode] = ErrorCode.UNKNOWN

    def __init__(self, message: str = "", *, context: ErrorContext | None = None) -> None:
        """Initialize a songs error with its specific default error code."""
        super().__init__(message, context=context or ErrorContext(code=self.error_code, message=message))


class SongSourceError(SongError, TransientError):
    """Raised when Karaoke Mugen cannot be reached or gives an unusable answer."""

    error_code = ErrorCode.API_ERROR


class SongTranslationError(SongError, FatalError):
    """Raised when the model breaks the line numbers of one song twice."""

    error_code = ErrorCode.TRANSLATION_FAILED


class SongLookError(SongError, FatalError):
    """Raised when an effect draws in a style outside the song styles, which the narrator would read aloud."""


class SongFileError(SongError, FatalError):
    """Raised when a recording, season file or subtitle file cannot be read or written."""

    error_code = ErrorCode.IO_ERROR
