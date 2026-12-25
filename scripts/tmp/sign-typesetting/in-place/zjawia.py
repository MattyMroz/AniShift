"""When the text of the screen is there: every frame of the subtitle's time is told apart as still, fading on a still surface, absent, or seen otherwise.

A Polish text may stand in place only while the frame shows the same letters on the same surface. A frame without the text costs nothing: there is nothing to
cover, so the Polish text comes and goes with the original. A frame that shows the text in another place or on another picture is a real loss.
"""
import subprocess
from types import SimpleNamespace

import baza
import numpy as np
import ruch
import slizg
import stol
from scipy import ndimage

SEEN = 0.55
"""Likeness of the letters with some place of a frame from which the text counts as seen there."""
SURE = 0.85
"""Likeness from which letters that tremble by a few pixels on a still surface count as standing: the cover is wider than the letters by more than that."""
MOVED = 0.7
"""Likeness from which the text counts as seen far from its place, as a message that went up a chat."""
READ = 17.0
"""Letters read in a second, the norm of subtitles in this project."""
SHORTEST = 5 / 6
"""Seconds under which no subtitle is shown, the least time of one event in the rules of Netflix."""


def needed(text):
    """Seconds to read the text."""
    return max(SHORTEST, len(" ".join(text.split())) / READ)


def presence(name, t, box, plan, painted, start, end):
    """The span around `t` in which the text can be covered, and how the rest of the time looks."""
    x0, y0, x1, y1 = box
    w, h = (x1 - x0) // 2 * 2, (y1 - y0) // 2 * 2
    base = np.asarray(baza.frame(name, t).crop((x0, y0, x0 + w, y0 + h))).astype(np.int16)
    raw = subprocess.run([baza.FFMPEG, "-loglevel", "error", "-ss", f"{max(0, start):.3f}", "-t", f"{end - start:.3f}", "-i", baza.film(name), "-vf", f"scale=1920:-2:flags=lanczos,crop={w}:{h}:{x0}:{y0}", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    film = np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)
    if len(film) < 2:
        return None
    g = plan.ground
    full = lambda a, fill: _framed(a, g, fill)[y0:y0 + h, x0:x0 + w]
    letters, veil, clean = full(g.erase, False), full(g.veil, False), np.where(full(g.veil, False)[..., None], full(g.clean, 0.0), base)
    zone = ndimage.binary_dilation(painted[y0:y0 + h, x0:x0 + w], iterations=3)
    rest = zone & ~ndimage.binary_dilation(veil, iterations=2)
    d = base - clean
    long = (d * d).sum(2)
    core = letters & (long > 0.35 * np.percentile(long[letters], 90)) if letters.any() else letters
    states, shares, quiet = [], [], []
    for f in film:
        off = np.abs(f - base).max(2) > 26
        quiet.append(rest.sum() > 200 and off[rest].mean() < 0.012)
        if off[zone].mean() < 0.012:
            states.append("stoi")
            shares.append(1.0)
            continue
        share = float(np.median((((f - clean) * d).sum(2) / np.maximum(long, 1))[core])) if core.sum() > 30 else 0.0
        shares.append(share)
        still = quiet[-1]
        between = np.abs(f - (clean + share * d))[zone].max(1)
        states.append(("blednie" if share > 0.12 else "puste") if still and -0.2 < share < 1.2 and (between > 30).mean() < 0.02 else "?")
    began = slizg.first_frame(start)
    if "?" in states:
        ys, xs = np.nonzero(letters)
        spot = (x0 + xs.min()) // 2, (y0 + ys.min()) // 2, (x0 + xs.max()) // 2 + 1, (y0 + ys.max()) // 2 + 1
        whole = slizg.native(name, start, end)
        here = np.asarray(baza.frame(name, t).convert("L").resize((ruch.WIDE, ruch.HIGH), 4)).astype(np.float32)
        patch = here[spot[1]:spot[3], spot[0]:spot[2]]
        reach, found = 60, {}
        for n, state in enumerate(states):
            if state != "?" or n >= len(whole):
                continue
            u0, v0, u1, v1 = max(0, spot[0] - reach), max(0, spot[1] - reach), min(ruch.WIDE, spot[2] + reach), min(ruch.HIGH, spot[3] + reach)
            r = ruch.likeness(whole[n][v0:v1, u0:u1].astype(np.float32), patch) if min(patch.shape) >= 6 else np.ones((1, 1))
            if float(r.max()) >= SEEN:
                j, i = np.unravel_index(int(r.argmax()), r.shape)
                shift = 2 * max(abs(u0 + i - spot[0]), abs(v0 + j - spot[1]))
                states[n] = "stoi" if quiet[n] and float(r.max()) >= SURE and shift <= max(2, min(4, 0.07 * plan.size - 2)) else "inaczej"
                continue
            if n // 4 not in found:
                found[n // 4] = float(ruch.likeness(whole[n].astype(np.float32), patch).max())
            states[n] = "inaczej" if found[n // 4] >= MOVED else "nie ma"
    states = ["inaczej" if s == "?" else s for s in states]
    at = int(np.clip(round((slizg.first_frame(t) - began) * stol.FPS), 0, len(states) - 1))
    if states[at] != "stoi":
        near = [n for n in range(max(0, at - 1), min(len(states), at + 2)) if states[n] == "stoi"]
        if not near:
            return None
        at = near[0]
    a = b = at
    while a > 0 and states[a - 1] in ("stoi", "blednie"):
        a -= 1
    while b + 1 < len(states) and states[b + 1] in ("stoi", "blednie"):
        b += 1
    fades = [sum(1 for s in part if s == "blednie") for part in (states[a:at], states[at:b + 1])]
    if fades[0]:
        for _ in range(4):
            if a > 0 and states[a - 1] == "puste":
                a, fades[0] = a - 1, fades[0] + 1
    if fades[1]:
        for _ in range(4):
            if b + 1 < len(states) and states[b + 1] == "puste":
                b, fades[1] = b + 1, fades[1] + 1
    states = ["nie ma" if s == "puste" else s for s in states]
    out = states[:a] + states[b + 1:]
    return SimpleNamespace(start=start if a == 0 else began + a / stol.FPS - 0.012, end=end if b == len(states) - 1 else began + (b + 1) / stol.FPS - 0.012, visible=(len(out) - out.count("nie ma")) / stol.FPS, absent=out.count("nie ma") / stol.FPS,
                           late=states[:a].count("nie ma") / stol.FPS, soon=states[b + 1:].count("nie ma") / stol.FPS, fade=tuple(round(1000 * n / stol.FPS) if n >= 3 else 0 for n in fades), again="stoi" in out, frames=len(states))


def _framed(a, g, fill):
    out = np.full((1080, 1920, *a.shape[2:]), fill, a.dtype)
    out[g.y0:g.y1, g.x0:g.x1] = a
    return out
