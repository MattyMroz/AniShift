"""An even glide of a surface with its text: the line of its way, sure to a pixel, or nothing."""
import math
import subprocess
from types import SimpleNamespace

import baza
import numpy as np
import ruch
import stol
from scipy import ndimage

LONGEST = 12.0
"""Seconds; a longer glide is not followed."""


def first_frame(moment):
    """Time of the first frame of the film that is shown from the moment on."""
    return math.ceil(moment * stol.FPS - 0.02) / stol.FPS


def native(name, start, end):
    raw = subprocess.run([baza.FFMPEG, "-loglevel", "error", "-ss", f"{max(0.0, start):.3f}", "-t", f"{end - start:.3f}", "-i", baza.film(name), "-vf", f"scale={ruch.WIDE}:{ruch.HIGH}:flags=area", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, ruch.HIGH, ruch.WIDE)


def glide(name, t, box, start, end):
    """The span and the shift of the box at every moment against its place at `t`; None when the way is not one even line."""
    if end - start > LONGEST:
        return None
    f = ruch.follow(name, t, box, start, end)
    if f is None or f.way is None or f.uneven > 4 or f.seen < 0.9 or f.end - f.start < 0.4:
        return None
    a, b = f.start + 0.01, f.end - 0.01
    film, began, here = native(name, a, b), first_frame(a), first_frame(t)
    if len(film) < 8:
        return None
    x0, y0, x1, y1 = (int(v / 2) for v in box)
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(ruch.WIDE, x1), min(ruch.HIGH, y1)
    at = int(np.clip(round((here - began) * stol.FPS), 0, len(film) - 1))
    patch, base = film[at][y0:y1, x0:x1].astype(np.float32), np.array(f.way(here))
    if min(patch.shape) < 6:
        return None
    times, spots = [], []
    for n in np.unique(np.linspace(0, len(film) - 1, 13).astype(int)):
        moment, reach = began + n / stol.FPS, 7
        guess = (np.array(f.way(moment)) - base) / 2
        u, v = int(round(x0 + guess[0])) - reach, int(round(y0 + guess[1])) - reach
        cx0, cy0, cx1, cy1 = max(0, -u), max(0, -v), min(patch.shape[1], ruch.WIDE - u - 2 * reach), min(patch.shape[0], ruch.HIGH - v - 2 * reach)
        if cx1 - cx0 < 0.5 * patch.shape[1] or cy1 - cy0 < 0.5 * patch.shape[0]:
            continue
        part = patch[cy0:cy1, cx0:cx1]
        view = film[n][v + cy0:v + cy1 + 2 * reach, u + cx0:u + cx1 + 2 * reach].astype(np.float32)
        r = ruch.likeness(view, part)
        j, i = np.unravel_index(int(r.argmax()), r.shape)
        sub = np.zeros(2)
        if 0 < i < r.shape[1] - 1 and 0 < j < r.shape[0] - 1:
            for k, (p, q) in enumerate(((r[j, i - 1], r[j, i + 1]), (r[j - 1, i], r[j + 1, i]))):
                d = p - 2 * r[j, i] + q
                sub[k] = 0.5 * (p - q) / d if d < 0 else 0.0
        times.append(moment)
        spots.append(2 * (np.array([u + i - x0, v + j - y0], float) + sub))
    if len(times) < 6 or max(times) - min(times) < 0.8 * (b - a):
        return None
    times, spots = np.array(times), np.array(spots)
    lines = [np.polyfit(times - here, spots[:, k], 1) for k in (0, 1)]
    rest = max(float(np.abs(spots[:, k] - np.polyval(lines[k], times - here)).max()) for k in (0, 1))
    speed = float(np.hypot(lines[0][0], lines[1][0]))
    if rest > 2.2:
        return None
    shift = lambda moment: np.array([lines[0][0], lines[1][0]]) * (moment - here)
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    same = []
    for n in range(0, len(film), max(1, len(film) // 40)):
        dx, dy = shift(began + n / stol.FPS) / 2
        now = ndimage.map_coordinates(film[n].astype(np.float32), [yy + dy, xx + dx], order=1, cval=-1)
        seen = now >= 0
        same.append(seen.mean() < 0.2 or (np.abs(now - patch)[seen] > 34).mean() < 0.03)
    if np.mean(same) < 0.94:
        return None
    return SimpleNamespace(start=f.start, end=f.end, shift=shift, speed=speed, rest=rest, shot=(f.start > start + 0.02, f.end < end - 0.02))
