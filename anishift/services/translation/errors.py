"""Translation domain exception hierarchy (all inherit ``AniShiftError``)."""

from __future__ import annotations

from typing import ClassVar

from anishift.errors import AniShiftError, ErrorCode, ErrorContext, FatalError, TransientError


class TranslationError(AniShiftError):
    """Base class for every translation-domain failure."""

    error_code: ClassVar[ErrorCode] = ErrorCode.TRANSLATION_FAILED

    def __init__(self, message: str = "", *, context: ErrorContext | None = None) -> None:
        """Initialize a translation error with its specific default error code."""
        super().__init__(message, context=context or ErrorContext(code=self.error_code, message=message))


class TranslationEngineError(TranslationError):
    """An engine failed to produce a translation."""

    error_code = ErrorCode.TRANSLATION_ENGINE_ERROR


class TranslationContextLengthError(TranslationEngineError):
    """An LLM request exceeded the provider context window."""


class TranslationConfigError(TranslationError, FatalError):
    """Invalid translation configuration (non-retryable)."""

    error_code = ErrorCode.CONFIG_INVALID


class TranslationRateLimitError(TranslationError, TransientError):
    """Provider rate-limit hit (HTTP 429/503) - retryable with backoff."""

    error_code = ErrorCode.TRANSLATION_RATE_LIMITED


class TranslationNetworkError(TranslationError, TransientError):
    """Provider unreachable or failing on its own side (HTTP 5xx) - retryable with backoff."""

    error_code = ErrorCode.NETWORK_ERROR


class TranslationTimeoutError(TranslationError, TransientError):
    """Provider did not answer in time - retryable with backoff."""

    error_code = ErrorCode.TIMEOUT


class TranslationQuotaError(TranslationError, FatalError):
    """Provider character quota exhausted - non-retryable until reset."""

    error_code = ErrorCode.TRANSLATION_QUOTA_EXHAUSTED


class TranslationAuthError(TranslationError, FatalError):
    """Invalid or missing API key - non-retryable."""

    error_code = ErrorCode.TRANSLATION_AUTH_FAILED


__all__ = [
    "TranslationAuthError",
    "TranslationConfigError",
    "TranslationContextLengthError",
    "TranslationEngineError",
    "TranslationError",
    "TranslationNetworkError",
    "TranslationQuotaError",
    "TranslationRateLimitError",
    "TranslationTimeoutError",
]
