"""DeepL engine constants."""

from __future__ import annotations

from typing import Final

MAX_PAYLOAD_BYTES: Final[int] = 128 * 1024
"""DeepL request payload limit (128 KiB); SSOT of this limit."""

RATE_LIMIT_BASE_DELAY_S: Final[float] = 1.0
"""Base backoff delay for DeepL rate-limit retries."""

SERVER_FAILURE_STATUS: Final[int] = 500
"""First status saying DeepL failed on its own side, whatever the request was."""


__all__ = [
    "MAX_PAYLOAD_BYTES",
    "RATE_LIMIT_BASE_DELAY_S",
    "SERVER_FAILURE_STATUS",
]
