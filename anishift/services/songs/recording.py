"""Read the audio fingerprint and small frames of a recording with FFmpeg."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

from anishift.services.songs.errors import SongFileError
from anishift.utils.logger import get_logger

__all__ = ["read_fingerprint", "read_frames"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_FINGERPRINT_RATE: Final[int] = 11025
"""Sample rate of the chromaprint algorithm; the shift between two recordings is counted in its steps."""

_FRAME_FILTER: Final[str] = "fps=0.5,scale=64:36"
"""One small frame every 2 seconds, enough to count the colours of a song."""

_TIMEOUT_S: Final[float] = 300.0
"""Upper bound of one FFmpeg run; an episode takes about 2 seconds."""

_NO_WINDOW: Final[int] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
"""Windows flag keeping FFmpeg from opening its own window when the parent has none."""


# ── Readings ──────────────────────────────────────────────────────────────────


def read_fingerprint(ffmpeg: Path, media: Path) -> bytes:
    """Return the raw chromaprint of the first audio track, counted from the start of the file."""
    return _run(
        ffmpeg,
        media,
        "fingerprint",
        *("-map", "0:a:0", "-ac", "1", "-af", f"aresample={_FINGERPRINT_RATE}:async=1:first_pts=0"),
        *("-f", "chromaprint", "-fp_format", "raw"),
    )


def read_frames(ffmpeg: Path, media: Path) -> bytes:
    """Return small RGB frames of the whole recording as one run of pixels."""
    return _run(ffmpeg, media, "frames", "-map", "0:v:0", "-vf", _FRAME_FILTER, "-f", "rawvideo", "-pix_fmt", "rgb24")


def _run(ffmpeg: Path, media: Path, operation: str, *output: str) -> bytes:
    command: list[str] = [str(ffmpeg), "-v", "error", "-nostdin", "-threads", "4", "-i", str(media), *output, "-"]
    try:
        completed: subprocess.CompletedProcess[bytes] = subprocess.run(  # noqa: S603 - argv built here
            command, capture_output=True, check=True, timeout=_TIMEOUT_S, creationflags=_NO_WINDOW
        )
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning("Song recording could not be read", operation=operation, reason=type(error).__name__)
        message: str = f"FFmpeg could not read the {operation} of a recording"
        raise SongFileError(message) from error
    return completed.stdout
