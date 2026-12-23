"""AniShift base error hierarchy."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

__all__ = [
    "AniShiftError",
    "ConfigError",
    "ErrorCode",
    "ErrorContext",
    "ExecutionError",
    "FatalError",
    "MediaError",
    "MediaProbeError",
    "PlanningError",
    "RunConflictError",
    "ToolsUnavailableError",
    "TransientError",
    "UnsupportedMediaError",
    "WorkflowError",
]


class ErrorCode(StrEnum):
    """Enumerated error codes across all domains."""

    # Generic
    UNKNOWN = "UNKNOWN"
    TIMEOUT = "TIMEOUT"
    CANCELLED = "CANCELLED"

    # Config
    CONFIG_INVALID = "CONFIG_INVALID"
    CONFIG_MISSING = "CONFIG_MISSING"

    # Input / IO
    FILE_NOT_FOUND = "FILE_NOT_FOUND"
    IO_ERROR = "IO_ERROR"

    # Workspace / binaries
    WORKSPACE_NOT_RESOLVED = "WORKSPACE_NOT_RESOLVED"
    BINARY_NOT_FOUND = "BINARY_NOT_FOUND"
    BINARY_HASH_MISMATCH = "BINARY_HASH_MISMATCH"

    # Autostart
    AUTOSTART_FAILED = "AUTOSTART_FAILED"
    AUTOSTART_UNSUPPORTED = "AUTOSTART_UNSUPPORTED"

    # Extraction
    EXTRACTION_FAILED = "EXTRACTION_FAILED"
    TRACK_NOT_FOUND = "TRACK_NOT_FOUND"

    # Media
    MEDIA_PROBE_FAILED = "MEDIA_PROBE_FAILED"
    MEDIA_UNSUPPORTED = "MEDIA_UNSUPPORTED"

    # Subtitles
    SUBTITLE_PARSE_FAILED = "SUBTITLE_PARSE_FAILED"

    # Translation
    TRANSLATION_FAILED = "TRANSLATION_FAILED"
    TRANSLATION_AUTH_FAILED = "TRANSLATION_AUTH_FAILED"
    TRANSLATION_ENGINE_ERROR = "TRANSLATION_ENGINE_ERROR"
    TRANSLATION_QUOTA_EXHAUSTED = "TRANSLATION_QUOTA_EXHAUSTED"
    TRANSLATION_RATE_LIMITED = "TRANSLATION_RATE_LIMITED"

    # LLM
    LLM_AUTH_FAILED = "LLM_AUTH_FAILED"
    LLM_CONFIG_INVALID = "LLM_CONFIG_INVALID"
    LLM_CONTEXT_EXCEEDED = "LLM_CONTEXT_EXCEEDED"
    LLM_MODEL_INVALID = "LLM_MODEL_INVALID"
    LLM_OUTPUT_BLOCKED = "LLM_OUTPUT_BLOCKED"
    LLM_PAYMENT_REQUIRED = "LLM_PAYMENT_REQUIRED"
    LLM_PROVIDER_UNAVAILABLE = "LLM_PROVIDER_UNAVAILABLE"
    LLM_QUOTA_EXHAUSTED = "LLM_QUOTA_EXHAUSTED"
    LLM_RATE_LIMITED = "LLM_RATE_LIMITED"
    LLM_REQUEST_FAILED = "LLM_REQUEST_FAILED"

    # TTS
    TTS_FAILED = "TTS_FAILED"
    TTS_AUTH_FAILED = "TTS_AUTH_FAILED"
    TTS_CONFIG_INVALID = "TTS_CONFIG_INVALID"
    TTS_ENGINE_ERROR = "TTS_ENGINE_ERROR"
    TTS_ENGINE_UNAVAILABLE = "TTS_ENGINE_UNAVAILABLE"
    TTS_INPUT_INVALID = "TTS_INPUT_INVALID"
    TTS_CLIP_INVALID = "TTS_CLIP_INVALID"
    TTS_NETWORK_ERROR = "TTS_NETWORK_ERROR"
    TTS_QUOTA_EXHAUSTED = "TTS_QUOTA_EXHAUSTED"
    TTS_RATE_LIMITED = "TTS_RATE_LIMITED"
    TTS_RESUME_CONFLICT = "TTS_RESUME_CONFLICT"
    TTS_RESUME_ERROR = "TTS_RESUME_ERROR"
    TTS_RESUME_SCHEMA = "TTS_RESUME_SCHEMA"
    TTS_TIMEOUT = "TTS_TIMEOUT"
    TTS_UNSUPPORTED = "TTS_UNSUPPORTED"
    TTS_VOICE_INVALID = "TTS_VOICE_INVALID"

    # Audio
    AUDIO_FAILED = "AUDIO_FAILED"

    # Composition
    COMPOSITION_FAILED = "COMPOSITION_FAILED"

    # Pipeline
    PIPELINE_FAILED = "PIPELINE_FAILED"
    PIPELINE_STEP_FAILED = "PIPELINE_STEP_FAILED"

    # Torrents
    TORRENT_SOURCE_FAILED = "TORRENT_SOURCE_FAILED"
    TORRENT_CLIENT_UNAVAILABLE = "TORRENT_CLIENT_UNAVAILABLE"
    TORRENT_CLIENT_UNAUTHORIZED = "TORRENT_CLIENT_UNAUTHORIZED"
    TORRENT_CLIENT_REFUSED = "TORRENT_CLIENT_REFUSED"

    # Catalog
    TITLE_CATALOG_FAILED = "TITLE_CATALOG_FAILED"
    EPISODE_CATALOG_FAILED = "EPISODE_CATALOG_FAILED"

    # MyAnimeList
    MAL_LOGIN_REQUIRED = "MAL_LOGIN_REQUIRED"
    MAL_PAUSED = "MAL_PAUSED"
    MAL_REFUSED = "MAL_REFUSED"
    MAL_SIGN_IN_FAILED = "MAL_SIGN_IN_FAILED"
    MAL_UNAVAILABLE = "MAL_UNAVAILABLE"
    MAL_UNCONFIRMED = "MAL_UNCONFIRMED"

    # Network / API
    NETWORK_ERROR = "NETWORK_ERROR"
    API_ERROR = "API_ERROR"


@dataclass(frozen=True, slots=True)
class ErrorContext:
    """Structured error metadata — code + message + suggestion + docs link."""

    code: ErrorCode
    message: str
    suggestion: str = ""
    docs_url: str = ""
    details: dict[str, Any] = field(default_factory=dict)


class AniShiftError(Exception):
    """Base exception for all AniShift errors."""

    def __init__(
        self,
        message: str = "",
        *,
        context: ErrorContext | None = None,
    ) -> None:
        """Initialise with an optional plain *message* or structured *context*."""
        if context and not message:
            message = context.message
        super().__init__(message)
        self.context = context or ErrorContext(
            code=ErrorCode.UNKNOWN,
            message=message,
        )


class TransientError(AniShiftError):
    """Base class for retryable errors (network, rate-limit, timeout)."""


class ConfigError(AniShiftError):
    """Base error for rejected configuration requests and invalid settings."""


class WorkflowError(AniShiftError):
    """Base error for application planning and execution failures."""


class PlanningError(WorkflowError):
    """Raised when a planning contract or dependency graph is invalid."""


class ExecutionError(WorkflowError):
    """Raised when an execution contract cannot be fulfilled safely."""


class ToolsUnavailableError(ExecutionError):
    """Raised when the media tools every file needs are missing or refused by the system."""


class RunConflictError(WorkflowError):
    """Raised when a second run conflicts with an active workflow."""


class MediaError(WorkflowError):
    """Base error for neutral media identification failures."""


class MediaProbeError(MediaError):
    """Raised when a supported container cannot be identified safely."""


class UnsupportedMediaError(MediaError):
    """Raised when no media adapter supports the requested container."""


class FatalError(AniShiftError):
    """Base class for non-retryable errors (config, missing binary, bad input)."""
