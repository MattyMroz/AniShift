"""Choose the two colours of song subtitles from the frames of the song."""

from __future__ import annotations

from colorsys import hls_to_rgb, rgb_to_hsv
from itertools import batched
from typing import Final

from anishift.services.songs.types import SongColors

__all__ = ["song_colors"]

# ── Constants ─────────────────────────────────────────────────────────────────

_HUES: Final[int] = 36
"""Bins of the colour wheel."""

_SMOOTHING: Final[tuple[float, ...]] = (0.25, 0.5, 1.0, 0.5, 0.25)
"""Weights that spread one bin over its neighbours, so a hue on a bin edge is not split."""

_MIN_CHROMA: Final[float] = 0.12
"""Difference between the strongest and weakest channel below which a pixel is grey."""

_MIN_DISTANCE: Final[int] = 6
"""Fewest bins, 60 degrees, between the two colours."""

_GLOW: Final[tuple[float, float]] = (0.45, 0.95)
"""Lightness and saturation of the glow, bright enough to show the hue around white letters."""

_OUTLINE: Final[tuple[float, float]] = (0.2, 0.8)
"""Lightness and saturation of the letter outline, dark enough to read white letters on a light scene."""


# ── Colours ───────────────────────────────────────────────────────────────────


def song_colors(frames: bytes) -> SongColors:
    """Return the strongest hue as the glow and the strongest distant one as the outline; greys give greys."""
    strength: list[float] = _smoothed(_hue_strength(frames))
    first: int = max(range(_HUES), key=strength.__getitem__)
    second: int = max((hue for hue in range(_HUES) if _distance(hue, first) >= _MIN_DISTANCE), key=strength.__getitem__)
    if not strength[second]:
        second = first
    saturated: bool = strength[first] > 0
    return SongColors(_color(first, _GLOW, saturated=saturated), _color(second, _OUTLINE, saturated=saturated))


def _hue_strength(frames: bytes) -> list[float]:
    strength: list[float] = [0.0] * _HUES
    for red, green, blue in batched(frames, 3, strict=False):
        if max(red, green, blue) - min(red, green, blue) < 255 * _MIN_CHROMA:
            continue
        hue, saturation, value = rgb_to_hsv(red / 255, green / 255, blue / 255)
        strength[int(hue * _HUES) % _HUES] += saturation**1.5 * value
    return strength


def _smoothed(strength: list[float]) -> list[float]:
    reach: int = len(_SMOOTHING) // 2
    return [
        sum(weight * strength[(hue + step - reach) % _HUES] for step, weight in enumerate(_SMOOTHING))
        for hue in range(_HUES)
    ]


def _distance(hue: int, other: int) -> int:
    return min((hue - other) % _HUES, (other - hue) % _HUES)


def _color(hue: int, tone: tuple[float, float], *, saturated: bool) -> str:
    lightness, saturation = tone
    channels: tuple[float, float, float] = hls_to_rgb((hue + 0.5) / _HUES, lightness, saturation if saturated else 0.0)
    return "#" + "".join(f"{round(255 * channel):02X}" for channel in channels)
