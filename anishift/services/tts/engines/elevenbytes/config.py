"""Validated configuration for the ElevenBytes proxy engine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Never, cast

from anishift.errors import ErrorCode, ErrorContext
from anishift.services.tts.config import TtsConfig
from anishift.services.tts.errors import TtsConfigError, TtsUnsupportedError

from .constants import DALLIN_ALIAS, DALLIN_VOICE_ID, ENDPOINTS
from .types import ElevenBytesEndpointVariant

__all__ = ["ElevenBytesConfig", "resolve_voice_id"]


@dataclass(frozen=True, slots=True)
class ElevenBytesConfig:
    """Provider settings resolved from the shared TTS configuration."""

    endpoint_variant: ElevenBytesEndpointVariant
    voice_id: str
    timeout_s: float
    max_concurrency: int
    vpn_enabled: bool

    @classmethod
    def from_tts_config(cls, config: TtsConfig) -> ElevenBytesConfig:
        """Resolve and validate ElevenBytes-specific settings."""
        raw_endpoint_variant: str = config.provider_model_id.strip().lower()
        if raw_endpoint_variant not in ENDPOINTS:
            _raise_config_error(
                f"Unknown ElevenBytes endpoint variant: {config.provider_model_id!r}",
                field_name="provider_model_id",
            )
        if config.engine_options:
            rendered: str = ", ".join(sorted(config.engine_options))
            _raise_unsupported_options(f"Unsupported ElevenBytes options: {rendered}")
        return cls(
            endpoint_variant=cast("ElevenBytesEndpointVariant", raw_endpoint_variant),
            voice_id=resolve_voice_id(config.voice_id),
            timeout_s=config.request_timeout_s,
            max_concurrency=config.max_concurrency,
            vpn_enabled=config.elevenbytes_vpn_enabled,
        )

    @property
    def endpoint(self) -> str:
        """Return the exact endpoint URL for this variant."""
        return ENDPOINTS[self.endpoint_variant]


def resolve_voice_id(alias_or_id: str) -> str:
    """Resolve Dallin while preserving caller-resolved custom voice IDs."""
    voice: str = alias_or_id.strip()
    if not voice:
        _raise_config_error("ElevenBytes voice id cannot be empty", field_name="voice_id")
    if voice.casefold() == DALLIN_ALIAS:
        return DALLIN_VOICE_ID
    return voice


def _raise_config_error(message: str, *, field_name: str) -> Never:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_CONFIG_INVALID,
        message=message,
        suggestion="Select run5 and a non-empty ElevenBytes voice.",
        details={"field": field_name},
    )
    raise TtsConfigError(context=context)


def _raise_unsupported_options(message: str) -> Never:
    context: ErrorContext = ErrorContext(
        code=ErrorCode.TTS_UNSUPPORTED,
        message=message,
        suggestion="Remove the voice settings; ElevenBytes accepts none.",
    )
    raise TtsUnsupportedError(context=context)
