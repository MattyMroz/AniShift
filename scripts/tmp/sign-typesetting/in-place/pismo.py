"""Measure the lettering of a Japanese line and choose the kind of a Polish typeface: pismo.py -> pismo-pomiar.json (features of the labelled samples)

The line is turned level and scaled to one letter height; the same text drawn with a plain gothic font of the nearest weight is the yardstick,
so kanji and kana do not disturb the measures.
"""
from typing import Final
import functools
import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from types import SimpleNamespace

import baza
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage, signal
from silnik import Place

H = 128
"""Letter height in which everything is measured."""
GOTHIC: Final = [("C:/Windows/Fonts/YuGothL.ttc", 0), ("C:/Windows/Fonts/YuGothR.ttc", 0), ("C:/Windows/Fonts/YuGothM.ttc", 0), ("C:/Windows/Fonts/YuGothB.ttc", 0), (str(baza.SCRATCH / "kozgo.ttf"), 0)]
"""Plain gothic fonts used as the yardstick, by weight."""


# ── Letters ───────────────────────────────────────────────────────────────────
def level(image, points, margin=0.3):
    """The line turned level, with letters H pixels high; returns the strip and the scale."""
    p = Place(points)
    size = min(p.w, p.h)
    m = margin * size
    a, b, c, d = (np.array(q) for q in p.grown(m, m))
    k = H / size
    w, h = max(8, int((p.w + 2 * m) * k)), max(8, int((p.h + 2 * m) * k))
    if w * h > 6_000_000:
        k *= math.sqrt(6_000_000 / (w * h))
        w, h = int((p.w + 2 * m) * k), int((p.h + 2 * m) * k)
    return image.transform((w, h), Image.Transform.QUAD, (*a, *d, *c, *b), Image.Resampling.BICUBIC), k


def colors(strip, margin=0.3):
    """Ink, the color right around it, and the surface beyond; None when no color stands out."""
    a = np.asarray(strip, float)
    m = int(H * margin)
    inside = np.zeros(a.shape[:2], bool)
    inside[m:-m, m:-m] = True
    pixels = a[inside]
    number = np.asarray(Image.fromarray(pixels.astype(np.uint8)[None]).quantize(8, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE))[0]
    means = [pixels[number == n].mean(0) for n in range(8) if (number == n).sum() > 0.02 * len(pixels)]
    groups = []
    for c in means:
        near = next((g for g in groups if np.linalg.norm(g - c) < 36), None)
        if near is None:
            groups.append(c)
    ring = np.ones(a.shape[:2], bool)
    ring[m // 2:-m // 2, m // 2:-m // 2] = False
    field = np.median(a[ring], 0)
    best = None
    for c in groups:
        m1 = held_inside(np.linalg.norm(a - c, axis=2) < 40) & inside
        share = m1.sum() / inside.sum()
        if not 0.04 < share < 0.62:
            continue
        close = ndimage.binary_dilation(m1, iterations=5) & ~ndimage.binary_dilation(m1, iterations=2)
        if close.sum() < 50:
            continue
        rim = np.median(a[close], 0)
        even = float((np.linalg.norm(a[close] - rim, axis=1) < 55).mean())
        gap = float(np.linalg.norm(rim - c))
        core = ndimage.binary_erosion(m1, iterations=2).sum() / max(1, m1.sum())
        worth = gap * (0.3 + even) * (0.3 + core) * min(1.0, share / 0.1) * (1.0 if np.linalg.norm(c - field) > 40 else 0.4)
        if gap > 24 and (best is None or worth > best[0]):
            best = worth, c, rim, even
    if best is None:
        return None
    _, ink, rim, even = best
    share = part(a, ink, rim)
    dist = ndimage.distance_transform_edt(share < 0.5)
    zone = ndimage.binary_dilation(inside, iterations=m // 3)
    far = zone & (dist > 0.16 * H) & (dist < 0.34 * H)
    beyond = np.median(a[far], 0) if far.sum() > 60 else rim
    other = float((np.linalg.norm(a[far] - rim, axis=1) > 45).mean()) if far.sum() > 60 else 0.0
    outlined = other > 0.6 and even > 0.5
    wide = 0.0
    if outlined:
        steps = [np.median(np.linalg.norm(a[zone & (dist > d) & (dist <= d + 2)] - rim, axis=1)) if (zone & (dist > d) & (dist <= d + 2)).sum() > 30 else 999 for d in range(1, int(0.3 * H), 2)]
        wide = next((2 * n + 1 for n, v in enumerate(steps) if n > 0 and v > 45), 0) / H
    return SimpleNamespace(ink=ink, rim=rim, beyond=beyond, outlined=outlined, line=wide, even=even)


def held_inside(mask):
    """The mask without the parts that run out of the strip: a surface or a neighbor, not a letter of this line."""
    parts, count = ndimage.label(mask)
    if not count:
        return mask
    out = np.unique(np.concatenate([parts[:2].ravel(), parts[-2:].ravel(), parts[:, :2].ravel(), parts[:, -2:].ravel()]))
    size = ndimage.sum_labels(mask, parts, np.arange(count + 1))
    drop = np.zeros(count + 1, bool)
    drop[out] = size[out] > 0.02 * H * H
    drop[0] = True
    return ~drop[parts]


def part(a, ink, rim):
    """How much of the ink every pixel holds, from 0 to 1; a color off the way between both counts as none."""
    axis = ink - rim
    long = float(axis @ axis)
    share = ((a - rim) @ axis) / long
    side = np.linalg.norm(a - rim - share[..., None] * axis, axis=2) / math.sqrt(long)
    return np.where(side < 0.55, np.clip(share, 0, 1.2), 0)


def letters_of(strip, tone, margin=0.3):
    share = part(np.asarray(strip, float), tone.ink, tone.rim)
    mask = held_inside(share > 0.5)
    m = int(H * margin * 0.6)
    mask[:m], mask[-m:], mask[:, :m], mask[:, -m:] = False, False, False, False
    parts, count = ndimage.label(mask)
    if count:
        size = ndimage.sum_labels(mask, parts, np.arange(count + 1))
        mask &= size[parts] > 0.0012 * H * H
    return mask, share


# ── Features ──────────────────────────────────────────────────────────────────
def runs(mask, axis):
    """Length of the run of ink through every pixel along an axis."""
    m = mask if axis == 1 else mask.T
    padded = np.pad(m, ((0, 0), (1, 1)))
    step = np.diff(padded.astype(np.int8), axis=1)
    out = np.zeros(m.shape, np.int32)
    ys, xs = np.nonzero(step == 1)
    _, xe = np.nonzero(step == -1)
    for y, a, b in zip(ys, xs, xe):
        out[y, a:b] = b - a
    return out if axis == 1 else out.T


def features(mask):
    area = mask.sum()
    if area < 200:
        return None
    edge = mask & ~ndimage.binary_erosion(mask)
    t = 2.0 * area / max(1, edge.sum())
    across, down = runs(mask, 1), runs(mask, 0)
    upright = mask & (down > 2.6 * across) & (down > 0.16 * H)
    lying = mask & (across > 2.6 * down) & (across > 0.16 * H)
    tv = float(np.median(across[upright])) if upright.sum() > 60 else t
    th = float(np.median(down[lying])) if lying.sum() > 60 else t
    soft = ndimage.gaussian_filter(mask.astype(np.float32), 1.6)
    gy, gx = np.gradient(soft)
    power = np.hypot(gx, gy)
    angle = np.degrees(np.arctan2(gy, gx)) % 90
    near = np.minimum(angle, 90 - angle) < 7
    axis = float(power[near].sum() / max(1e-6, power.sum()))
    turn = np.degrees(np.arctan2(gy, gx)) % 180
    bars, _ = np.histogram(turn, bins=180, range=(0, 180), weights=power)
    five = np.convolve(np.r_[bars[-2:], bars, bars[:2]], np.ones(5), "valid")
    flat_, high_ = five[np.r_[0:16, 165:180]].max(), five[75:106].max()
    peak = float((flat_ + high_) / max(1e-6, bars.sum()))
    r = max(1, int(round(0.42 * t)))
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    disk = xx * xx + yy * yy <= r * r + 0.5
    opened = ndimage.binary_opening(mask, disk)
    lost = float((mask & ~opened).sum() / area)
    big = max(3, int(round(0.62 * t)))
    yy, xx = np.mgrid[-big:big + 1, -big:big + 1]
    round_ = (xx * xx + yy * yy <= big * big + 0.5).astype(np.float32)
    held = signal.fftconvolve(mask.astype(np.float32), round_ / round_.sum(), mode="same")
    rim = held[edge]
    corner, tip = float(np.percentile(rim, 6)), float(np.percentile(rim, 1.5))
    inner = float(np.percentile(rim, 96))
    dist = ndimage.distance_transform_edt(mask)
    ridge = mask & (dist >= ndimage.maximum_filter(dist, 5)) & (dist > 1.2)
    vary = float(np.std(dist[ridge]) / max(1e-6, dist[ridge].mean())) if ridge.sum() > 20 else 0.0
    return dict(peak=peak, corner=corner, tip=tip, inner=inner, t=t / H, tv=tv / H, th=th / H, contrast=tv / max(1.0, th), axis=axis, lost=lost, vary=vary)


@functools.cache
def drawn(text, font, index, tall, blur=0.0):
    """Features of the text in a gothic font at the same height and as soft as the picture."""
    face = ImageFont.truetype(font, int(H * 1.0), index=index)
    n = len(text)
    m = Image.new("L", (H + 40, (H + 6) * n + 40) if tall else ((H + 6) * n + 40, H + 60), 0)
    pen = ImageDraw.Draw(m)
    for k, c in enumerate(text):
        pen.text((20, 10 + k * (H + 6)) if tall else (20 + k * (H + 6), 10), c, font=face, fill=255)
    return features(ndimage.gaussian_filter(np.asarray(m, np.float32), blur) > 127)


def measure(image, points, text):
    """Features of the line and their relation to the gothic yardstick; None when the letters cannot be told from the picture."""
    p = Place(points)
    strip, _ = level(image, points)
    tone = colors(strip)
    if tone is None:
        return None
    mask, share = letters_of(strip, tone)
    f = features(mask)
    if f is None:
        return None
    clean = "".join(c for c in text if not c.isspace())[:14]
    step = np.hypot(*np.gradient(np.clip(share, 0, 1)))
    f["blur"] = float(1 / (math.sqrt(2 * math.pi) * max(np.percentile(step[mask], 97), 1e-3))) / H
    soft = round(min(8.0, f["blur"] * H) * 2) / 2
    marks = [drawn(clean, font, index, p.h > 1.3 * p.w, soft) for font, index in GOTHIC if baza.Path(font).exists()]
    g = min((v for v in marks if v), key=lambda v: abs(math.log(v["t"] / f["t"])), default=None)
    if g is None:
        return None
    f["rel"] = dict(peak=f["peak"] / g["peak"], corner=f["corner"] - g["corner"], tip=f["tip"] - g["tip"], inner=f["inner"] - g["inner"],contrast=f["contrast"] / g["contrast"], axis=f["axis"] / g["axis"], lost=f["lost"] / max(g["lost"], 1e-3), vary=f["vary"] / max(g["vary"], 1e-3), t=f["t"] / g["t"])
    f["ink"], f["rim"], f["outlined"], f["line"] = [round(v) for v in tone.ink], [round(v) for v in tone.rim], tone.outlined, round(tone.line, 3)
    return f


def one(r):
    try:
        return measure(baza.frame(r["film"], float(r["at"])), r["points"], r["text"])
    except (ValueError, IndexError) as error:
        return dict(error=str(error))


if __name__ == "__main__":
    rows = json.loads((baza.HERE / "pismo-probki.json").read_text(encoding="utf-8"))
    with ProcessPoolExecutor(4) as pool:
        out = list(pool.map(one, rows))
    (baza.HERE / "pismo-pomiar.json").write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    truth = json.loads((baza.HERE / "pismo-prawda.json").read_text(encoding="utf-8"))["prawda"]
    print(f"{'nr':>3} {'prawda':13} t    kontr  osie  rogi  zmiana | wzgledem gotyku: kontr osie rogi zmiana  t   rozm obrys hand")
    for n in sorted(range(len(rows)), key=lambda n: (str((truth[str(n)] or ["-"])[0]), n)):
        f = out[n]
        if not f or "error" in f:
            print(n, truth[str(n)], "brak", f)
            continue
        q = f["rel"]
        print(f"{n:3} {(truth[str(n)] or ['-'])[0]:13} {f['t']:.3f} {f['contrast']:.2f} | {q['contrast']:.2f} os {q['axis']:.2f} szczyt {q['peak']:.2f} zm {q['vary']:.2f} rog {q['corner']:+.3f} {q['tip']:+.3f} wn {q['inner']:+.3f} {f['blur']:.3f} {f['outlined'] and f['line']} {rows[n]['hand']} {rows[n]['text'][:8]}", "(cz. B)" if n % 2 else "")
