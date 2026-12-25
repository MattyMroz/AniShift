"""What a song is like: the look, the energy and the lettering follow from its tempo, sound and pictures."""

from __future__ import annotations

from typing import Final
import math
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import mean, median

from .color import Scene
from .voice import Syllable

# ── Constants ─────────────────────────────────────────────────────────────────

SOUND_RATE: Final[int] = 4000
"""Samples per second of the mono 16-bit sound the measurements expect."""

_STEP_MS: Final[int] = 20
"""Length of one loudness step."""

MOODS: Final[dict[str, tuple[str, float]]] = {
    "bojowy": ("fajerwerki", 0.2),
    "radosny": ("fajerwerki", 0.1),
    "zadziorny": ("krysztal", 0.2),
    "mroczny": ("krysztal", 0.0),
    "tęskny": ("kwiaty", -0.1),
    "delikatny": ("kwiaty", -0.2),
}
"""Words the translation may add for free, with the look they favour and the change of energy."""

# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Traits:
    """Measured features of a song, all but the pace between 0 and 1."""

    pace: float
    drive: float
    light: float
    color: float
    closing: bool


@dataclass(frozen=True, slots=True)
class Character:
    """How strongly a song moves and how loud it is at every moment."""

    energy: float = 0.6
    loudness: tuple[float, ...] = ()
    start: int = 0

    def force(self, t: float) -> float:
        """Return how strongly a syllable sung at a time moves, about 0.6 to 1.25."""
        return 0.62 + 0.42 * self.energy + 0.4 * (self.punch(t) - 0.5)

    def punch(self, t: float) -> float:
        """Return the loudness at a time between 0 and 1, or a middle value without sound."""
        i = round((t - self.start) / _STEP_MS)
        near = self.loudness[max(0, i - 2) : i + 6]
        return max(near) if near else 0.6


# ── Sound ─────────────────────────────────────────────────────────────────────


def hear(sound: bytes) -> tuple[tuple[float, ...], float]:
    """Return the loudness curve of a song and the strength of its beats."""
    samples = array("h", sound)
    size = SOUND_RATE * _STEP_MS // 1000
    levels = [math.log10(1 + sum(abs(v) for v in samples[i : i + size]) / size) for i in range(0, len(samples) - size, size)]
    if len(levels) < 10:
        return (), 0.5
    order = sorted(levels)
    low, high = order[len(order) // 10], order[len(order) * 97 // 100]
    curve = tuple(min(1.0, max(0.0, (v - low) / max(0.05, high - low))) for v in levels)
    rises = [max(0.0, b - a) for a, b in zip(curve, curve[3:], strict=False)]
    hits = sum(1 for a, b, c in zip(rises, rises[1:], rises[2:], strict=False) if b > 0.16 and b >= a and b > c)
    per_second = hits / (len(curve) * _STEP_MS / 1000)
    return curve, min(1.0, max(0.0, (per_second - 3) / 5))


# ── Choice ────────────────────────────────────────────────────────────────────


def measure(lines: Sequence[Sequence[Syllable]], drive: float, scene: Scene, *, closing: bool) -> Traits:
    """Measure a song from its syllables, sound and pictures."""
    pace = median(len(sung) * 1000 / max(1, sung[-1].end - sung[0].start) for sung in lines)
    light = mean(p.backdrop for _, p in scene.keys)
    color = mean(p.vividness for _, p in scene.keys)
    return Traits(pace, drive, light, color, closing)


def choose(traits: Traits, mood: str | None = None) -> tuple[str, float]:
    """Return the look and the energy of a song; the same song always gives the same answer."""
    pace = min(1.0, max(0.0, (traits.pace - 2.2) / 4.0))
    energy = 0.55 * pace + 0.45 * traits.drive - (0.12 if traits.closing else 0.0)
    favourite, change = MOODS.get(mood or "", ("", 0.0))
    energy = min(1.0, max(0.0, energy + change))
    dark = 1 - traits.light
    scores = {
        "fajerwerki": 1.1 * energy + 0.35 * traits.color,
        "krysztal": 0.95 * dark + 0.35 * (1 - abs(energy - 0.5) * 2),
        "kwiaty": 0.75 * (1 - energy) + 0.35 * traits.light + (0.15 if traits.closing else 0.0),
    }
    if favourite:
        scores[favourite] += 0.9
    return max(scores, key=lambda name: scores[name]), round(energy, 2)
