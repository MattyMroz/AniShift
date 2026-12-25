"""Latin letters on the screen: how high a capital is, and which kind of typeface of the shelf draws the same word most alike.

A Japanese line fills its box, a Latin one does not, so sizes are taken from the letters themselves. The word is known from the reading, so no yardstick is
needed: every face of the shelf draws it and the drawing is laid over the letters of the picture.
"""
import functools
import math

import numpy as np
import pismo
from PIL import Image, ImageDraw, ImageFont
from polka import SHELF, fonts
from scipy import ndimage

LOW, TALL = set("gjpqyQ,;"), set("ABCDEFGHIJKLMNOPQRSTUVWXYZbdfhklt0123456789!?")
ALIKE = 0.50
"""Likeness of the drawing and the letters from which the kind is taken."""


def letters(image, points):
    """The letters of the line as a mask cut to their edges, and the pixels of the frame in one pixel of the mask; None when they do not stand out."""
    strip, k = pismo.level(image, points)
    tone = pismo.colors(strip)
    if tone is None:
        return None
    mask, _ = pismo.letters_of(strip, tone)
    if mask.sum() < 200:
        return None
    ys, xs = np.where(mask.any(1))[0], np.where(mask.any(0))[0]
    return mask[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1], 1 / k


def cap_of(image, points, text):
    """Height of a capital of the line in pixels of the frame: of single letters in a word of capitals, which may stand on an arc, else of the whole line."""
    found = letters(image, points)
    if found is None:
        return None
    mask, unit = found
    plain = [c for c in text if c.isalnum()]
    if all(c in TALL for c in plain):
        parts, _ = ndimage.label(mask)
        highs = [box[0].stop - box[0].start for n, box in enumerate(ndimage.find_objects(parts), 1) if (parts[box] == n).sum() > 0.25 * mask.sum() / max(1, len(plain))]
        if len(highs) >= 0.6 * len(plain):
            return float(np.median(highs)) * unit
    part = (1.0 if set(text) & TALL else 0.72) + (0.28 if set(text) & LOW else 0.0)
    return mask.shape[0] * unit / part


@functools.cache
def drawn(text, full):
    r = fonts()[full]
    face = ImageFont.truetype(r["file"], 120, index=r["index"])
    x0, y0, x1, y1 = face.getbbox(text)
    m = Image.new("L", (x1 - x0 + 4, y1 - y0 + 4), 0)
    ImageDraw.Draw(m).text((2 - x0, 2 - y0), text, font=face, fill=255)
    a = np.asarray(m) > 127
    ys, xs = np.where(a.any(1))[0], np.where(a.any(0))[0]
    return a[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1]


def likeness(mask, text, full):
    a = drawn(text, full)
    fitted = np.asarray(Image.fromarray(a).resize((mask.shape[1], mask.shape[0]), Image.Resampling.BILINEAR))
    both = (fitted & mask).sum() / max(1, (fitted | mask).sum())
    return float(both) - 0.35 * abs(math.log((a.shape[1] / a.shape[0]) / (mask.shape[1] / mask.shape[0])))


def kind_of(image, points, text):
    """The kind whose face lies best on the letters, and the likeness of every kind; no kind when none is alike enough."""
    found = letters(image, points)
    if found is None:
        return None, {}
    text = " ".join(text.split())
    worth = {kind: max(likeness(found[0], text, name) for name in names) for kind, (names, _) in SHELF.items() if kind != "wąskie"}
    best = max(worth, key=worth.get)
    return (best if worth[best] >= ALIKE else None), {k: round(v, 2) for k, v in worth.items()}
