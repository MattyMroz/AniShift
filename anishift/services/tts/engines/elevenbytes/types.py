"""Provider-local value types for ElevenBytes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from anishift.services.tts.types import AudioFormat

__all__ = [
    "ElevenBytesEndpointVariant",
    "ElevenBytesResponse",
]

type ElevenBytesEndpointVariant = Literal["run5"]
"""Validated ElevenBytes endpoint variant."""


@dataclass(frozen=True, slots=True)
class ElevenBytesResponse:
    """Provider-native response accepted by the transport boundary."""

    audio: bytes
    format: AudioFormat
    content_type: str
    request_time_ms: float
