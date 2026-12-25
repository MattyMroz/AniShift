"""Measure how a face looks: width, weight, contrast, serif and hand-drawn, from its drawn letters."""
from typing import Final
from dataclasses import dataclass
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont
import numpy as np

SIZE: Final = 400
"""Font size in which letters are measured."""


@dataclass(frozen=True)
class Shape:
    width: float      # mean advance of the alphabet in x-heights
    weight: float     # stem of l-like stroke in x-heights
    contrast: float   # thick to thin stroke of o
    serif: float      # how much wider the foot of H's stem is than the stem
    wobble: float     # how far a stem of H leans or bends, in stems
    caps: float       # x-height to cap height

    def far(self, other):
        """Fuzzy unlikeness, 0 the same, 1 plainly another kind of letter."""
        r = lambda v, a, b: min(1.0, max(0.0, (v - a) / (b - a)))
        kinds = (
            r(abs(self.serif - other.serif), 0.25, 0.9),
            r(abs(self.contrast - other.contrast), 0.5, 1.8),
            r(abs(self.wobble - other.wobble), 0.03, 0.10),
            0.7 * r(abs(np.log(self.width / other.width)), 0.10, 0.45),
            0.7 * r(abs(np.log(self.weight / other.weight)), 0.25, 0.9),
        )
        left = 1.0
        for k in kinds:
            left *= 1 - k
        return 1 - left


def _glyph(font, char):
    image = Image.new("L", (SIZE * 2, SIZE * 2), 0)
    ImageDraw.Draw(image).text((SIZE // 2, SIZE // 4), char, font=font, fill=255)
    a = np.asarray(image) > 127
    ys, xs = np.where(a)
    return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1] if len(ys) else np.zeros((1, 1), bool)


def _first_run(row):
    on = np.flatnonzero(row)
    if not len(on):
        return 0, 0
    end = on[0]
    while end + 1 < len(row) and row[end + 1]:
        end += 1
    return on[0], end - on[0] + 1


@lru_cache(None)
def shape(path, index=0):
    font = ImageFont.truetype(str(path), SIZE, index=index)
    x = _glyph(font, "x").shape[0]
    h = _glyph(font, "H")
    cap = h.shape[0]
    rows = [_first_run(h[int(cap * f)]) for f in (0.15, 0.25, 0.35, 0.65, 0.75, 0.85)]
    stem = float(np.median([w for _, w in rows]))
    foot = max(_first_run(h[int(cap * f)])[1] for f in (0.01, 0.03, 0.97, 0.985))
    lefts = np.array([s for s, _ in rows], float)
    o = _glyph(font, "o")
    side = _first_run(o[o.shape[0] // 2])[1]
    top = _first_run(o[:, o.shape[1] // 2])[1]
    top_all = [_first_run(o[:, c])[1] for c in range(o.shape[1] // 3, 2 * o.shape[1] // 3)]
    thin = max(1, min(top, min(top_all)))
    fit = np.polyfit(range(len(lefts)), lefts, 1)
    lean = abs(fit[0] * 5) / max(stem, 1)
    bend = float(np.abs(lefts - np.polyval(fit, range(len(lefts)))).max()) / max(stem, 1)
    return Shape(font.getlength("abcdefghijklmnopqrstuvwxyz") / 26 / x, stem / x, side / thin, foot / max(stem, 1) - 1, lean * 0.5 + bend, x / cap)


if __name__ == "__main__":
    import sys
    base = shape(sys.argv[1])
    for p in sys.argv[1:]:
        s = shape(p)
        print(p.replace("\\", "/").split("/")[-1][:34].ljust(35), " ".join(f"{k}={getattr(s, k):.2f}" for k in ("width", "weight", "contrast", "serif", "wobble", "caps")), f"far={s.far(base):.2f}")
