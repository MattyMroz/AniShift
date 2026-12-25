"""Follow a Japanese text through the time of its Polish sign: when the shot starts and ends, where the text stands and how it moves."""
import subprocess
from types import SimpleNamespace

import baza
import numpy as np
from scipy import ndimage, signal

WIDE, HIGH = 960, 540
CUT = 26.0
"""Mean change of a small gray picture between two neighboring frames that means another shot."""
SEEN = 0.55
"""Likeness of the patch from which the text counts as seen."""


def frames(name, start, end, rate):
    raw = subprocess.run([baza.FFMPEG, "-loglevel", "error", "-ss", f"{max(0.0, start):.3f}", "-t", f"{end - start:.3f}", "-i", baza.film(name), "-vf", f"fps={rate}:round=near,scale={WIDE}:{HIGH}:flags=area", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, HIGH, WIDE)


def exact(name, moment):
    """The time of the first frame of a new shot near the moment, from every frame of the film."""
    fps, first = 24000 / 1001, max(0.0, moment - 0.25)
    raw = subprocess.run([baza.FFMPEG, "-loglevel", "error", "-ss", f"{first:.3f}", "-t", "0.5", "-i", baza.film(name), "-vf", "scale=240:135:flags=area", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
    film = np.frombuffer(raw, np.uint8).reshape(-1, 135, 240).astype(np.float32)
    if len(film) < 3:
        return moment
    step = np.abs(np.diff(film, axis=0)).mean((1, 2))
    return first + (int(step.argmax()) + 0.5) / fps


def likeness(view, patch):
    """Normalized correlation of the patch with every place of the view."""
    p = patch - patch.mean()
    norm = float(np.sqrt((p * p).sum()))
    one = np.ones_like(patch)
    v = view - view.mean()
    top = signal.fftconvolve(v, p[::-1, ::-1], mode="valid")
    mean = signal.fftconvolve(v, one, mode="valid") / patch.size
    power = signal.fftconvolve(v * v, one, mode="valid") - patch.size * mean * mean
    return top / (norm * np.sqrt(np.maximum(power, 1.0)))


def follow(name, t, box, start, end):
    """Track the box (1920x1080 pixels, read at the moment t) between start and end.

    Returns the span of the shot, the share of it in which the text is seen, and the way: None, or the shift at two moments.
    """
    rate = 12 if end - start <= 10 else 6 if end - start <= 25 else 3
    film = frames(name, start, end, rate).astype(np.float32)
    if len(film) < 2:
        return None
    small = np.stack([ndimage.zoom(f[::4, ::4], 0.5, order=1) for f in film])
    step = np.abs(np.diff(small, axis=0)).mean((1, 2))
    at = int(np.clip(round((t - start) * rate), 0, len(film) - 1))
    calm = np.array([np.median(np.r_[step[max(0, i - 6):i], step[i + 1:i + 7]]) if len(step) > 2 else 0.0 for i in range(len(step))])
    cuts = [i for i in range(len(step)) if step[i] > CUT and step[i] > 4 * calm[i]]
    a = max((i + 1 for i in cuts if i < at), default=0)
    b = min((i for i in cuts if i >= at), default=len(film) - 1)
    x0, y0, x1, y1 = (int(v / 2) for v in box)
    x0, y0, x1, y1 = max(0, x0 - 4), max(0, y0 - 4), min(WIDE, x1 + 4), min(HIGH, y1 + 4)
    patch = film[at][y0:y1, x0:x1]
    if patch.shape[0] < 6 or patch.shape[1] < 6 or patch.std() < 2:
        return None
    way, seen = np.full((len(film), 2), np.nan), np.zeros(len(film))
    for side in (range(at, b + 1), range(at - 1, a - 1, -1)):
        here, speed = np.zeros(2), np.zeros(2)
        for n in side:
            guess, reach = here + speed, 22
            u0, v0 = int(round(x0 + guess[0])) - reach, int(round(y0 + guess[1])) - reach
            u1, v1 = u0 + (x1 - x0) + 2 * reach, v0 + (y1 - y0) + 2 * reach
            view = np.pad(film[n], ((max(0, -v0), max(0, v1 - HIGH)), (max(0, -u0), max(0, u1 - WIDE))), mode="edge")[max(0, v0):max(0, v0) + v1 - v0, max(0, u0):max(0, u0) + u1 - u0]
            if view.shape != (v1 - v0, u1 - u0):
                break
            r = likeness(view, patch)
            j, i = np.unravel_index(int(r.argmax()), r.shape)
            best = float(r[j, i])
            sub = np.zeros(2)
            if 0 < i < r.shape[1] - 1 and 0 < j < r.shape[0] - 1:
                for k, (p, q) in enumerate(((r[j, i - 1], r[j, i + 1]), (r[j - 1, i], r[j + 1, i]))):
                    d = p - 2 * best + q
                    sub[k] = 0.5 * (p - q) / d if d < 0 else 0.0
            seen[n] = best
            if best >= SEEN:
                new = np.array([u0 + i - x0, v0 + j - y0], float) + sub
                speed = 0.5 * speed + 0.5 * (new - here) if n != at else np.zeros(2)
                here = new
                way[n] = new * 2
    good = ~np.isnan(way[:, 0])
    n = np.flatnonzero(good)
    out = SimpleNamespace(start=start + a / rate if a else start, end=start + (b + 1) / rate if b < len(film) - 1 else end, seen=float(good[a:b + 1].mean()), first=start + n[0] / rate, last=start + (n[-1] + 1) / rate, way=None, uneven=0.0, cuts=len(cuts))
    out.start = exact(name, out.start) if a else start
    out.end = exact(name, out.end) if b < len(film) - 1 else end
    far = np.abs(way[good]).max() if len(n) else 0.0
    out.far = float(far)
    if far > 4 and len(n) > 2:
        time = start + n / rate
        fit = [np.polyfit(time, way[good][:, k], 1) for k in (0, 1)]
        rest = np.stack([way[good][:, k] - np.polyval(fit[k], time) for k in (0, 1)], 1)
        out.uneven = float(np.percentile(np.abs(rest), 95))
        out.way = lambda moment: (float(np.polyval(fit[0], moment)), float(np.polyval(fit[1], moment)))
    return out
