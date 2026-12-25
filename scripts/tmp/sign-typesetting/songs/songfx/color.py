"""Colours of the effects, followed shot by shot in the pictures of the song."""

from __future__ import annotations

from typing import Final
import colorsys
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import batched

# ── Constants ─────────────────────────────────────────────────────────────────

_BINS: Final[int] = 36
"""Hue classes of the colour count."""

PICTURE: Final[tuple[int, int]] = (48, 27)
"""Width and height of the small pictures the colours are read from."""

PICTURE_MS: Final[int] = 500
"""Time between two small pictures."""

WHITE: Final[str] = "&HFFFFFF&"
"""Pure white."""

_DRIFT: Final[float] = 45 / 360
"""Widest change of hue inside one line."""

_YELLOW: Final[tuple[float, float]] = (35 / 360, 80 / 360)
"""Hues that turn a sickly green when mixed with blue; they become gold and lean to orange."""

_LOYALTY: Final[float] = 1.8
"""How much stronger a new hue must be before the text gives up its colour."""

_BRIGHT: Final[float] = 0.55
"""Backdrop from which light effects need darker, fuller colours."""

# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Stop:
    """One colour of the paint: its place from top to bottom, the share of the accent hue and the lightness."""

    place: float
    share: float
    lightness: float


@dataclass(frozen=True, slots=True)
class Palette:
    """Two hues of a shot and how bright and vivid the picture is behind the text, all between 0 and 1."""

    main: float
    accent: float
    backdrop: float = 0.5
    vividness: float = 0.5

    def tone(self, lightness: float, saturation: float = 1.0, *, mix: float = 0.0) -> str:
        """Return a tint of the main hue; the mix moves it towards the accent without leaving its family."""
        gap = (self.accent - self.main + 0.5) % 1 - 0.5
        drift = -_DRIFT if _YELLOW[0] <= self.main <= _YELLOW[1] else max(-_DRIFT, min(_DRIFT, gap))
        return ass_color((self.main + drift * mix) % 1, lightness, saturation)

    def lit(self, shot: Palette) -> Palette:
        """Return these hues in the light of a shot."""
        return Palette(self.main, self.accent, shot.backdrop, shot.vividness)

    def blend(self, stops: Sequence[Stop], depth: float) -> str:
        """Return the paint of a letter between its top at 0 and its bottom at 1."""
        rgb = [_rgb(self.accent if s.share > 0.5 else self.main, s.lightness, 1.0) for s in stops]
        if any(0 < s.share < 1 for s in stops):
            pair = [(_rgb(self.main, s.lightness, 1.0), _rgb(self.accent, s.lightness, 1.0), s.share) for s in stops]
            rgb = [tuple(a + (b - a) * k for a, b in zip(m, n, strict=True)) for m, n, k in pair]
        for (a, x), (b, y) in zip(zip(stops, rgb, strict=True), zip(stops[1:], rgb[1:], strict=True), strict=False):
            if depth <= b.place:
                k = (depth - a.place) / max(1e-6, b.place - a.place)
                return _written(tuple(p + (q - p) * k for p, q in zip(x, y, strict=True)))
        return _written(rgb[-1])

    def second(self, lightness: float, saturation: float = 1.0) -> str:
        """Return a tint of the accent hue."""
        return ass_color(self.accent, lightness, saturation)

    def flare(self, lightness: float, *, second: bool = False, depth: float = 0.28) -> str:
        """Return a tint for lights in the air: they get darker and fuller where the picture is bright."""
        over = min(1.0, max(0.0, (self.backdrop - _BRIGHT) / 0.3))
        return ass_color(self.accent if second else self.main, lightness * (1 - depth * over), 1.0)


@dataclass(frozen=True, slots=True)
class Scene:
    """Palettes in time; every one holds until the next."""

    keys: tuple[tuple[int, Palette], ...]

    def at(self, t: float) -> Palette:
        """Return the palette of the shot at a time."""
        found = self.keys[0][1]
        for start, palette in self.keys:
            if start > t:
                break
            found = palette
        return found

    def turns(self, start: float, end: float) -> list[tuple[int, Palette]]:
        """Return the palettes that begin inside a span."""
        return [(t, p) for t, p in self.keys if start < t < end]


# ── Tints ─────────────────────────────────────────────────────────────────────


def ass_color(hue: float, lightness: float, saturation: float = 1.0) -> str:
    """Return an ASS colour with even brightness between hues."""
    return _written(_rgb(hue, lightness, saturation))


def _rgb(hue: float, lightness: float, saturation: float) -> tuple[float, ...]:
    r, g, b = colorsys.hls_to_rgb(hue % 1, lightness, saturation)
    if lightness <= 0.25:
        return r, g, b
    light = 0.2126 * r + 0.7152 * g + 0.0722 * b
    lift = max(0.0, 0.3 + 0.35 * (lightness - 0.5) - light) * 0.7
    return tuple(c + (1 - c) * lift for c in (r, g, b))


def _written(rgb: tuple[float, ...]) -> str:
    r, g, b = rgb
    return f"&H{round(255 * b):02X}{round(255 * g):02X}{round(255 * r):02X}&"


def _noble(hue: float) -> float:
    if _YELLOW[0] <= hue <= _YELLOW[1]:
        return (38 + 12 * (hue - _YELLOW[0]) / (_YELLOW[1] - _YELLOW[0])) / 360
    return hue


# ── Shots ─────────────────────────────────────────────────────────────────────


def follow_scene(pictures: bytes, start: int = 0) -> Scene:
    """Read the colours in time from small RGB pictures taken every ``PICTURE_MS``."""
    size = PICTURE[0] * PICTURE[1] * 3
    shots = [pictures[i : i + size] for i in range(0, len(pictures) - size + 1, size)]
    read = [_hues(shot) for shot in shots]
    song = [sum(row[0][k] for row in read) for k in range(_BINS)]
    top = max(song) or 1.0
    keys: list[tuple[int, Palette]] = []
    main = accent = -1
    for i, (_, light, vivid) in enumerate(read):
        near = [sum(read[j][0][k] * w for j, w in ((max(0, i - 1), 0.3), (i, 1.0), (min(len(read) - 1, i + 1), 0.3))) for k in range(_BINS)]
        peak = max(near) or 1.0
        score = [0.4 * a / top + b / peak for a, b in zip(song, near, strict=True)]
        main = _loyal(score, main)
        far = [v if _apart(k, main) >= _BINS // 7 else 0.0 for k, v in enumerate(score)]
        accent = _loyal(far, accent) if max(far) > 0 else (main + _BINS // 3) % _BINS
        now = Palette(_noble((main + 0.5) / _BINS), _noble((accent + 0.5) / _BINS), round(light * 8) / 8, vivid)
        if not keys or (now.main, now.accent, now.backdrop) != (keys[-1][1].main, keys[-1][1].accent, keys[-1][1].backdrop):
            keys.append((start + i * PICTURE_MS - PICTURE_MS // 2, now))
    return Scene(tuple(keys))


def _hues(shot: bytes) -> tuple[list[float], float, float]:
    counts = [0.0] * _BINS
    vivid = 0.0
    light = 0.0
    band = PICTURE[0] * PICTURE[1] // 5
    for i, (r, g, b) in enumerate(batched(shot, 3, strict=False)):
        if i < band:
            light += (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s * v > 0.12:
            counts[int(h * _BINS) % _BINS] += (s * v) ** 2.5
            vivid += s * v
    weights = (0.25, 0.5, 1.0, 0.5, 0.25)
    smooth = [sum(counts[(i + k - 2) % _BINS] * w for k, w in enumerate(weights)) ** 0.6 for i in range(_BINS)]
    return smooth, light / band, min(1.0, 2 * vivid / (PICTURE[0] * PICTURE[1]))


def _loyal(score: Sequence[float], now: int) -> int:
    best = max(range(len(score)), key=score.__getitem__)
    return now if now >= 0 and score[now] > 0 and score[best] < _LOYALTY * score[now] else best


def _apart(a: int, b: int) -> int:
    return min((a - b) % _BINS, (b - a) % _BINS)
