"""The ink of the Polish letters: the measured color of the screen, moved only as far as the letters need to be seen."""
import numpy as np
import silnik

SEEN = ((27.0, 34.0), (50.0, 24.0))
"""Distance of colors (CIE Lab, 1976) that letters of this height need to stand out; small letters need more."""


def lab(c):
    c = np.asarray(c, float) / 255
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    x = c @ np.array([[0.4124, 0.2126, 0.0193], [0.3576, 0.7152, 0.1192], [0.1805, 0.0722, 0.9505]]) / np.array([0.9505, 1.0, 1.089])
    f = np.where(x > 0.008856, np.cbrt(x), 7.787 * x + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def far(a, b):
    return float(np.linalg.norm(lab(a) - lab(b)))


def on_screen(image, ground, zone):
    """Color of the letters in the zone: the pixels that differ the most from the surface without letters."""
    img = image[ground.y0:ground.y1, ground.x0:ground.x1].astype(float)
    off = np.linalg.norm(img - ground.clean, axis=2)
    off[~zone] = 0
    if (off > 12).sum() < 40:
        return None
    return np.median(img[off >= np.percentile(off[off > 12], 70)], 0)


def measured(ink, image, ground, surface):
    """The ink, or the color of the pixels under the letters when the measured one is hardly there on the surface."""
    if silnik.contrast(ink, surface) >= 1.25 or far(ink, surface) >= 45:
        return ink
    other = on_screen(image, ground, ground.erase)
    return other if other is not None and silnik.contrast(other, surface) > 2 * silnik.contrast(ink, surface) else ink


def seen(ink, surface, cap):
    """The ink moved toward black or white, in its own hue, until letters of this height stand out from the surface."""
    least = float(np.interp(cap, *zip(*SEEN)))
    ink = np.asarray(ink, float)
    end = 0.0 if silnik.luminance(ink) < silnik.luminance(surface) else 255.0
    moved = ink
    for step in range(0, 95, 3):
        moved = ink * (1 - step / 100) + end * step / 100
        if far(moved, surface) >= least:
            break
    return moved
