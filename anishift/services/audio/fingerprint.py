"""Deterministic identities for narration and final audio derivatives."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Final

from anishift.services.audio.config import AudioConfig
from anishift.services.audio.normalize import (
    EDGE_TRIM_CLICK_MS,
    EDGE_TRIM_MARGIN_MS,
    EDGE_TRIM_PAUSE_MS,
)
from anishift.services.audio.output import MIX_LIMITER
from anishift.services.audio.types import ChannelPlan, TimedClip
from anishift.utils.pauses import SILENT_DBFS

__all__ = [
    "mix_fingerprint",
    "narration_fingerprint",
    "normalization_fingerprint",
    "sha256_file",
]

# ── Constants ────────────────────────────────────────────────────────────────

_NARRATION_ALGORITHM_VERSION: Final[int] = 1
"""Version of normalization and serialized timeline semantics."""

_MIX_ALGORITHM_VERSION: Final[int] = 5
"""Version of source alignment, stereo-downmix measured gain, channel mapping, amix, and limiter semantics."""

_NORMALIZATION_ALGORITHM_VERSION: Final[int] = 2
"""Version of provider-clip conversion semantics."""

_COPY_BUFFER_BYTES: Final[int] = 1024 * 1024
"""Streaming file-hash buffer size."""


def narration_fingerprint(
    *,
    scope_id: str,
    clips: tuple[TimedClip, ...],
    post_process_tempo: float,
    paragraph_pauses: bool,
    config: AudioConfig,
) -> str:
    """Hash ordered clip content, timing and speed-up, paragraph pauses, tempo, and target PCM settings."""
    ordered: tuple[TimedClip, ...] = tuple(
        sorted(clips, key=lambda clip: (clip.start_ms, clip.source_order)),
    )
    payload: dict[str, object] = {
        "algorithm_version": _NARRATION_ALGORITHM_VERSION,
        "scope_id": scope_id,
        "timeline_policy": config.timeline_policy.value,
        "paragraph_pauses": paragraph_pauses,
        "post_process_tempo": _canonical_float(post_process_tempo),
        "target": {
            "sample_rate": config.narrator_sample_rate,
            "sample_width": config.narrator_sample_width,
            "channels": config.narrator_channels,
        },
        "clips": [
            {
                "request_id": clip.request_id,
                "source_order": clip.source_order,
                "start_ms": clip.start_ms,
                "end_ms": clip.end_ms,
                "clip_hash": sha256_file(clip.clip_path),
                "clip_format": clip.clip_format.value,
                "sample_rate": clip.sample_rate,
                "channels": clip.channels,
                "duration_ms": clip.duration_ms,
                "speed_up_percent": clip.speed_up_percent,
            }
            for clip in ordered
        ],
    }
    return _digest(payload)


def mix_fingerprint(  # noqa: PLR0913 - source alignment is independent of content and output settings
    *,
    narration_fingerprint_value: str,
    narrator_path: Path,
    original_audio_path: Path | None,
    channel_plan: ChannelPlan,
    config: AudioConfig,
    source_offset_us: int = 0,
) -> str:
    """Hash only inputs and settings that affect the final sidecar."""
    original_identity: dict[str, object] | None = None
    if original_audio_path is not None:
        original_identity = {
            "hash": sha256_file(original_audio_path),
            "size": original_audio_path.stat().st_size,
        }
    payload: dict[str, object] = {
        "algorithm_version": _MIX_ALGORITHM_VERSION,
        "narration_fingerprint": narration_fingerprint_value,
        "narrator_hash": sha256_file(narrator_path),
        "original_audio": original_identity,
        "source_offset_us": source_offset_us,
        "gain": {
            "narrator_over_source_lu": _canonical_float(config.narrator_over_source_lu),
            "voice_offset_db": _canonical_float(config.voice_mix_offset_db),
            "original_db": _canonical_float(config.original_gain_db),
        },
        "amix": {
            "duration": "longest",
            "dropout_transition": 2,
            "normalize": True,
        },
        "limiter": MIX_LIMITER,
        "channel_plan": {
            "output_layout": channel_plan.output_layout,
            "output_channels": channel_plan.output_channels,
            "source_filter": channel_plan.source_filter,
            "narrator_filter": channel_plan.narrator_filter,
        },
        "output": {
            "profile": config.codec_profile.value,
            "bitrate": config.bitrate,
            "flac_compression_level": config.flac_compression_level,
        },
    }
    return _digest(payload)


def normalization_fingerprint(
    clip: TimedClip,
    *,
    post_process_tempo: float,
    config: AudioConfig,
) -> str:
    """Hash one provider clip and every setting affecting normalized PCM."""
    payload: dict[str, object] = {
        "algorithm_version": _NORMALIZATION_ALGORITHM_VERSION,
        "request_id": clip.request_id,
        "clip_hash": sha256_file(clip.clip_path),
        "clip_format": clip.clip_format.value,
        "sample_rate": clip.sample_rate,
        "channels": clip.channels,
        "duration_ms": clip.duration_ms,
        "post_process_tempo": _canonical_float(post_process_tempo),
        "target": {
            "sample_rate": config.narrator_sample_rate,
            "sample_width": config.narrator_sample_width,
            "channels": config.narrator_channels,
        },
        "edge_trim": {
            "threshold_dbfs": _canonical_float(SILENT_DBFS),
            "margin_ms": _canonical_float(EDGE_TRIM_MARGIN_MS),
            "click_ms": _canonical_float(EDGE_TRIM_CLICK_MS),
            "click_pause_ms": _canonical_float(EDGE_TRIM_PAUSE_MS),
        },
    }
    return _digest(payload)


def sha256_file(path: Path) -> str:
    """Return a prefixed streaming SHA-256 digest."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(_COPY_BUFFER_BYTES):
            digest.update(block)
    return f"sha256:{digest.hexdigest()}"


def _canonical_float(value: float) -> str:
    return format(value, ".17g")


def _digest(payload: dict[str, object]) -> str:
    encoded: bytes = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"
