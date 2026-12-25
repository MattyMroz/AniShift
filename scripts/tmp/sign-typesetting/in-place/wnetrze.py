"""Put a Polish text in the place of the Japanese one on an even surface: a plate, a bubble, a sheet, a screen, or any calm ground.

The surface is grown from the ring of the text by the difference between neighboring pixels, so a gradient passes and an edge stops it; letters are
its holes. The idea of a flood by neighbors with the letters as holes comes from scripts/tslib/platefill.py of anime-typeset, (c) 2026 sh1guchi, MIT License
(https://github.com/sh1guchi/anime-typeset); the code here is written anew.
"""
from typing import Final
import functools
import math
import re
from types import SimpleNamespace

import kolor
import lacina
import numpy as np
import pismo
import silnik
from polka import SHELF, fonts, stroke_of
from PIL import Image, ImageFont
from scipy import ndimage, sparse
from scipy.sparse import csgraph
from silnik import Place

STEPS = (3.2, 5.5, 9.0)
"""Largest difference of two neighboring pixels of one surface; the next one is tried when the ground is grainy."""
WISH = 0.74
"""Height of a Polish capital by the height of a Japanese letter that looks as large."""
GAP: Final = 1.38
"""Line height against the height of a capital."""
WEIGHT = 1.55
"""Stroke of a Polish face by the height of its capital against the stroke of a Japanese letter by its height, for lettering that looks as heavy: 1.71 joins the plain weight of a gothic with the plain weight of a sans, and the bold with the bold; a little less, because a word lies denser."""
TODAY = "dzisiejsze"
"""The owner's dialogue typeface as a kind of its own, for a comparison."""
TURNED = 0.1
"""Harm of a word that runs down a narrow strip like the Japanese; Shisha turns 108 of 14 181 signs this way, on strips of paper and menus."""
NEAR = 34.0
"""Distance of a color from the even change of the ground from which it is another surface."""

WORDS = {
    "brzeg pod literami": (0.70, 0.45, 0.95),
    "rysunek pod literami": (0.01, 0.06, 0.95),
    "niespokojna powierzchnia": (6.5, 13.5, 0.9),
    "litery poza powierzchnią": (0.03, 0.12, 0.95),
    "drobniejszy niż japoński": (0.80, 0.52, 0.9),
    "drobny": (26.0, 17.0, 0.95),
    "lżejszy niż japoński": (0.80, 0.50, 0.7),
    "słaby kontrast": (22.0, 12.0, 0.9),
    "jasny na jasnym": (1.45, 1.15, 0.9),
    "obraz się rusza": (0.05, 0.25, 0.95),
    "przesunięty": (0.6, 2.2, 0.4),
}
"""First number: none; second: full; third: how much the full harm weighs."""
MOST = 0.36
"""Harm from which the text keeps today's look."""


def harm(name, value):
    low, high, weight = WORDS[name]
    return float(np.clip((value - low) / (high - low), 0, 1)) * weight


# ── Surface ───────────────────────────────────────────────────────────────────
def grown(img, step):
    """Regions of pixels joined to their neighbors by a small difference of color."""
    h, w = img.shape[:2]
    a = ndimage.gaussian_filter(img.astype(np.float32), (0.7, 0.7, 0))
    number = np.arange(h * w).reshape(h, w)
    across = np.abs(a[:, 1:] - a[:, :-1]).max(2) <= step
    down = np.abs(a[1:] - a[:-1]).max(2) <= step
    row = np.r_[number[:, :-1][across], number[:-1][down]]
    col = np.r_[number[:, 1:][across], number[1:][down]]
    _, label = csgraph.connected_components(sparse.coo_matrix((np.ones(len(row), np.int8), (row, col)), shape=(h * w, h * w)), directed=False)
    return label.reshape(h, w)


def surface_of(image, quads, size, foreign):
    """The first ground that holds the letters well, from the finest step to the grainy one."""
    best = None
    for step in STEPS:
        g = ground_at(image, quads, size, foreign, step)
        if g is not None and (best is None or min(g.even, g.covered) > min(best.even, best.covered) + 0.05):
            best = g
        if best is not None and min(best.even, best.covered) > 0.8 and best.touching < 0.02:
            break
    return best


def ground_at(image, quads, size, foreign, step):
    """The even ground around and under the letters: where it is, what stands on it as letters, and how it looks without them."""
    points = np.concatenate(quads)
    reach = np.array([max(140, min(460, 5 * size)), max(110, 2.6 * size)]).astype(int)
    x0, y0 = np.maximum(points.min(0).astype(int) - reach, 0)
    x1, y1 = np.minimum(points.max(0).astype(int) + reach, (1920, 1080))
    img = image[y0:y1, x0:x1]
    cut = lambda dx, dy=None: np.logical_or.reduce([Place(q).mask((1920, 1080), dx, dx if dy is None else dy)[y0:y1, x0:x1] for q in quads])
    own, near, wide = cut(0.02 * size), cut(0.12 * size), cut(0.62 * size)
    others = foreign[y0:y1, x0:x1] & ~near
    label = grown(img, step)
    zone = cut(0.35 * size) & ~others
    numbers, counts = np.unique(label[zone], return_counts=True)
    order, all_ = np.argsort(-counts), int(zone.sum())
    big = [n for n in order[:40] if counts[n] > 0.02 * all_]
    if not big:
        return None
    base = np.median(img[(label == numbers[big[0]]) & zone], 0)
    kin = np.zeros(int(label.max()) + 1, bool)
    for n in big:
        kin[numbers[n]] = np.linalg.norm(np.median(img[(label == numbers[n]) & zone], 0) - base) < NEAR
    close = near_to(img, zone & kin[label], wide)
    flat = np.zeros(label.shape, bool)
    for n in big:
        part = label == numbers[n]
        if np.linalg.norm(np.median(img[part & zone], 0) - base) < NEAR:
            flat |= part & close
    pieces, count = ndimage.label(flat)
    held = np.zeros(count + 1, bool)
    held[np.unique(pieces[zone])] = True
    held[0] = False
    flat = held[pieces]
    rare = np.ones(int(label.max()) + 1, bool)
    rare[[numbers[n] for n in big]] = False
    flat |= rare[label] & zone & (np.linalg.norm(img.astype(float) - base, axis=2) < 14)
    body = ndimage.binary_fill_holes(ndimage.binary_closing(flat, iterations=1) | flat)
    holes = body & ~flat
    parts, count = ndimage.label(ndimage.binary_dilation(holes, iterations=1) & ~flat)
    erase, obstacle, touching, missed = np.zeros_like(flat), ~body, 0, 0
    lead = Place(quads[int(np.argmax([Place(q).w * Place(q).h for q in quads]))])
    tall = lead.h > 1.3 * lead.w
    ink = np.median(img[own & holes], 0) if (own & holes).sum() > 40 else base
    for n, box in enumerate(ndimage.find_objects(parts), 1):
        part = parts[box] == n
        area = int(part.sum())
        if area < 4:
            erase[box] |= part & near[box]
            continue
        around = ndimage.binary_dilation(np.pad(part, 3), iterations=3)[3:-3, 3:-3] & flat[box]
        if around.sum() > 6 and in_low(img[box], part, around) and not (part & own[box]).any():
            continue
        in_near, in_wide, in_other = float((part & near[box]).mean() / part.mean()), float((part & wide[box]).mean() / part.mean()), float((part & others[box]).mean() / part.mean())
        like = float(np.linalg.norm(np.median(img[box][part], 0) - ink)) < 75
        high = max(box[0].stop - box[0].start, box[1].stop - box[1].start)
        if in_near >= 0.4 and in_other < 0.12:
            erase[box] |= part
        elif in_wide >= 0.75 and like and high < 0.62 * size and in_other < 0.12:
            erase[box] |= part
        elif like and in_other < 0.2 and high < 1.35 * size and high > 0.18 * size:
            y, x = (box[0].start + box[0].stop) / 2 + y0, (box[1].start + box[1].stop) / 2 + x0
            off = np.array([x, y]) - lead.center
            along, across = abs(off @ (lead.down if tall else lead.right)) - (lead.h if tall else lead.w) / 2, abs(off @ (lead.right if tall else lead.down))
            if along < 1.1 * size and across < 0.45 * size:
                erase[box] |= part
                missed += area
            else:
                obstacle[box] |= part
        else:
            obstacle[box] |= part
            touching += int((part & near[box]).sum())
    grow = max(4, int(round(0.07 * size)))
    beside = ndimage.binary_dilation(erase, iterations=max(3, int(0.12 * size)))
    for n, box in enumerate(ndimage.find_objects(parts), 1):
        part = parts[box] == n
        high = max(box[0].stop - box[0].start, box[1].stop - box[1].start)
        if high < 0.2 * size and (part & obstacle[box]).any() and (part & beside[box]).any() and not (part & others[box]).any() and float(np.linalg.norm(np.median(img[box][part], 0) - ink)) < 110:
            erase[box] |= part
            obstacle[box] &= ~part
    erase &= ~others
    veil = ndimage.binary_dilation(erase, iterations=grow) & (body | ndimage.binary_dilation(flat, iterations=2)) & ~obstacle & ~others
    keep = flat & ~ndimage.binary_dilation(erase, iterations=grow + 1)
    if keep.sum() < 200:
        return None
    clean = silnik.filled(img.astype(np.float32), keep, (3, 8, 20, 50, 120))
    clean = np.where(clean.sum(2, keepdims=True) > 0, clean, base)
    clean = np.where(veil[..., None], silnik.soften(clean, 3), clean)
    calm = silnik.soften(np.where(keep[..., None], img, clean), 5)
    rough = np.abs(img - calm).max(2)[keep & cut(1.0 * size)]
    around = ndimage.binary_dilation(erase, iterations=max(4, int(0.08 * size))) & ~others
    edge = 2.5 * float(1 - body[around].mean()) if around.any() else 1.0
    held, inked = [], np.linalg.norm(img - ink, axis=2) < 60
    bare = float((inked & cut(-0.04 * size) & ~ndimage.binary_dilation(body, iterations=3)).sum() / max(1, (inked & erase).sum()))
    for q in quads:
        m = Place(q).mask((1920, 1080))[y0:y1, x0:x1]
        held.append(float((body & m).sum() / max(1, m.sum())))
    return SimpleNamespace(x0=x0, y0=y0, x1=x1, y1=y1, body=body, erase=erase, veil=veil, obstacle=obstacle | others, clean=clean, base=np.median(clean[own], 0), ink=ink, even=1 - edge, touching=touching / max(1, int(near.sum())),
                           rough=float(np.percentile(rough, 88)) if len(rough) > 50 else 99.0, covered=min(held), bare=bare, missed=missed / max(1, int(erase.sum())), tall=tall, lead=lead)


def near_to(img, ground, wide):
    """Pixels in the color of the ground, where the color may change evenly along the picture as light on a sheet does."""
    h, w = ground.shape
    yy, xx = np.nonzero(wide)
    y0, y1, x0, x1 = yy.min(), yy.max(), xx.min(), xx.max()
    ys, xs = np.nonzero(ground)
    pick = slice(None, None, max(1, len(ys) // 6000))
    ys, xs = ys[pick], xs[pick]
    unit = lambda y, x: np.stack([np.ones(np.shape(y)), (np.clip(x, x0, x1) - x0) / max(1, x1 - x0), (np.clip(y, y0, y1) - y0) / max(1, y1 - y0)], -1)
    a, colors = unit(ys, xs), img[ys, xs].astype(float)
    keep = np.ones(len(ys), bool)
    for _ in range(3):
        fit = np.linalg.lstsq(a[keep], colors[keep], rcond=None)[0]
        off = np.linalg.norm(colors - a @ fit, axis=1)
        keep = off < max(12.0, 2.0 * np.median(off))
        if keep.sum() < 30:
            keep[:] = True
            break
    gy, gx = np.mgrid[0:h, 0:w]
    return np.linalg.norm(img.astype(np.float32) - (unit(gy, gx) @ fit).astype(np.float32), axis=2) < NEAR


def in_low(img, part, around):
    """A grain of the ground: a hole that differs from its neighbors too little to be seen."""
    return float(np.abs(np.median(img[part], 0) - np.median(img[around], 0)).max()) < 12


# ── Looks ─────────────────────────────────────────────────────────────────────
def lined(tone, ground):
    """Whether the color around the letters is a line of its own and not the ground or the soft edge between ink and ground."""
    if not tone.outlined or np.linalg.norm(tone.rim - ground) < 45:
        return False
    axis = np.asarray(tone.ink, float) - ground
    long = float(axis @ axis)
    share = float((tone.rim - ground) @ axis) / max(1.0, long)
    side = float(np.linalg.norm(tone.rim - ground - share * axis)) / max(1.0, math.sqrt(long))
    return not (0 < share < 1 and side < 0.3)


def looks_of(image, points, ground):
    """What the letters look like besides their kind: colors, line around them, shadow, softness, lean and a change of color from top to bottom."""
    strip, k = pismo.level(image, points)
    tone = pismo.colors(strip)
    if tone is None:
        return None
    tone.outlined = lined(tone, ground)
    mask, share = pismo.letters_of(strip, tone)
    if mask.sum() < 200:
        return None
    a, high = np.asarray(strip, float), pismo.H
    core = mask & (ndimage.distance_transform_edt(mask) >= max(1.5, 0.35 * 2 * mask.sum() / max(1, (mask & ~ndimage.binary_erosion(mask)).sum()) / 2))
    core = core if core.sum() > 80 else mask
    rows = np.where(mask.any(1))[0]
    top, low = rows[0] + 0.3 * (rows[-1] - rows[0]), rows[0] + 0.7 * (rows[-1] - rows[0])
    yy = np.arange(a.shape[0])[:, None] * np.ones((1, a.shape[1]))
    up, down = np.median(a[core & (yy < top)], 0) if (core & (yy < top)).sum() > 40 else tone.ink, np.median(a[core & (yy > low)], 0) if (core & (yy > low)).sum() > 40 else tone.ink
    lum = lambda c: float(np.asarray(c) @ [0.299, 0.587, 0.114])
    d = max(3, int(0.045 * high))
    fat = ndimage.binary_dilation(mask, iterations=2)
    right_low = ndimage.shift(mask, (d, d), order=0) & ~fat
    left_up = ndimage.shift(mask, (-d, -d), order=0) & ~fat
    shade = None
    if not tone.outlined and right_low.sum() > 200 and left_up.sum() > 200:
        one, two = np.median(a[right_low], 0), np.median(a[left_up], 0)
        if lum(two) - lum(one) > 16 and np.linalg.norm(one - two) > 24:
            shade = np.percentile(a[right_low], 30, axis=0)
    soft = ndimage.gaussian_filter(mask.astype(np.float32), 1.6)
    gy, gx = np.gradient(soft)
    turn, power = np.degrees(np.arctan2(gy, gx)) % 180, np.hypot(gx, gy)
    bars, _ = np.histogram((turn + 90) % 180, bins=180, range=(0, 180), weights=power)
    five = np.convolve(bars, np.ones(5), "same")
    peak = int(np.argmax(five[70:111])) + 70
    lean = float(peak - 89.5) if five[peak] > 2.2 * max(1e-6, np.median(five[70:111])) else 0.0
    edge = mask & ~ndimage.binary_erosion(mask)
    step = np.hypot(*np.gradient(np.clip(share, 0, 1)))
    return SimpleNamespace(ink=np.median(a[core], 0), rim=tone.rim, outlined=tone.outlined, line=tone.line, up=up, down=down, graded=bool(np.linalg.norm(up - down) > 42), shade=shade, lean=lean if abs(lean) >= 5 else 0.0,
                           stroke=float(2 * mask.sum() / max(1, edge.sum())) / high, sigma=float(1 / (math.sqrt(2 * math.pi) * max(np.percentile(step[mask], 97), 1e-3))) / k)


def face_for(kind, stroke, narrow=False):
    """The face of the kind whose stroke by the height of a capital is the nearest, rather heavier than lighter."""
    names = ["OfficinaSansStdPL-Bold"] if kind == TODAY else SHELF["wąskie" if narrow else kind][0]
    return min(names, key=lambda n: abs(math.log(stroke_of(n)[0] / stroke)) * (1.0 if stroke_of(n)[0] >= stroke else 1.5))


@functools.cache
def drawn_with(full):
    r = fonts()[full]
    return ImageFont.truetype(r["file"], 200, index=r["index"]), silnik.metrics(r["file"], r["index"])[2] * 200 / silnik.metrics_em(r["file"], r["index"])


@functools.cache
def width_of(text, full):
    f, cap = drawn_with(full)
    return f.getlength(text) / cap


@functools.cache
def ways(text, full, most):
    return _ways(text, full, most)


# ── Layout ────────────────────────────────────────────────────────────────────
def _ways(text, full, most):
    """The text in one to `most` lines, as even as the words allow; a header keeps a line of its own."""
    if "\n" in text:
        first, rest = text.split("\n", 1)
        return [[first, *v] for v in _ways(rest, full, most)]
    whole, out = text.split(" "), []
    for count in range(1, min(most, len(whole)) + 1):
        best = None
        for cuts in _cuts(len(whole), count):
            lines = [" ".join(whole[a:b]) for a, b in zip((0, *cuts), (*cuts, len(whole)))]
            wide = max(width_of(v, full) for v in lines)
            if best is None or wide < best[0]:
                best = wide, lines
        if best[1] not in out:
            out.append(best[1])
    return out


def _cuts(n, count):
    import itertools
    options = list(itertools.combinations(range(1, n), count - 1))
    return options if len(options) < 1500 else options[:: len(options) // 1500 + 1]


def leftward_of(ground, quads, mates, size, middle, right, down, wide):
    """Whether the Japanese starts at a left edge: with other lines of its paragraph, or much nearer to the left side of its surface."""
    if ground.tall:
        return False
    all_ = [*quads, *mates]
    starts, ends = [(q @ right).min() for q in all_], [(q @ right).max() for q in all_]
    if len(all_) > 1:
        return max(starts) - min(starts) < 0.4 * size and max(ends) - min(ends) > 0.6 * size
    free = ground.body & ~(ground.obstacle & ~ground.veil)
    gaps = []
    for side in (-1, 1):
        gap = None
        for d in range(int(wide / 2), int(wide / 2 + 6 * size), 4):
            x, y = middle + side * d * right - (ground.x0, ground.y0)
            if not (0 <= y < free.shape[0] and 0 <= x < free.shape[1]):
                break
            if not free[int(y), int(x)]:
                gap = d - wide / 2
                break
        gaps.append(gap)
    left, right_ = gaps
    return left is not None and left < 2.5 * size and (right_ is None or right_ > 1.8 * left + 0.8 * size)


def narrow_strip(ground, quads, angle, size):
    """Whether the column of Japanese stands on a strip with an edge close at both sides: a hanging plate, the back of a book."""
    points, a = np.concatenate(quads), math.radians(angle)
    right, down = np.array([math.cos(a), -math.sin(a)]), np.array([math.sin(a), math.cos(a)])
    u, v = points @ right, points @ down
    for part in (0.25, 0.5, 0.75):
        for start, side in ((u.min(), -1), (u.max(), 1)):
            x, y = start * right + (v.min() + part * (v.max() - v.min())) * down - (ground.x0, ground.y0)
            steps = np.arange(0, 1.5 * size, 3)[:, None] * side * right + (x, y)
            inside = (steps[:, 1] >= 0) & (steps[:, 1] < ground.body.shape[0]) & (steps[:, 0] >= 0) & (steps[:, 0] < ground.body.shape[1])
            spots = steps[inside].astype(int)
            if ground.body[spots[:, 1], spots[:, 0]].all():
                return False
    return True


def place_text(ground, quads, size, angle, text, kind, stroke, blocked, most_lines, mates=(), head=1.0):
    """The largest text that fits on the surface around the middle of the Japanese letters; `head` is the scale of a first line set off by a break."""
    from drabina import Turned, S
    points = np.concatenate(quads)
    a = math.radians(angle)
    right, down = np.array([math.cos(a), -math.sin(a)]), np.array([math.sin(a), math.cos(a)])
    u, v = points @ right, points @ down
    middle = (u.min() + u.max()) / 2 * right + (v.min() + v.max()) / 2 * down
    wide, high = u.max() - u.min(), v.max() - v.min()
    ban = np.ones((1080, 1920), np.float32)
    ban[ground.y0:ground.y1, ground.x0:ground.x1] = (ground.obstacle & ~ground.veil) | ~ground.body
    ban = np.maximum(ban, blocked)
    turned = Turned(middle, angle, dict(forbid=ban.reshape(1080 // S, S, 1920 // S, S).max((1, 3))))
    leftward = leftward_of(ground, quads, mates, size, middle, right, down, wide)
    best = None
    for narrow in (False, True):
        if narrow and (kind != "bezszeryfowe" or (best and best.cap > 0.8 * WISH * size)):
            continue
        face = face_for(kind, stroke * WEIGHT, narrow)
        for lines in ways(text, face, most_lines):
            scales = [head if n == 0 and "\n" in text else 1.0 for n in range(len(lines))]
            tops = [0.0]
            for n in range(1, len(lines)):
                tops.append(tops[-1] + scales[n - 1] + (GAP - 1) * (1.4 if n == 1 and "\n" in text else 1.0))
            units = max(width_of(line, face) * s for line, s in zip(lines, scales))
            for step in range(13):
                cap = WISH * size * (1.06 - 0.055 * step)
                w, h = units * cap, cap * (tops[-1] + scales[-1])
                if w > max(1.9 * wide, wide + 5 * size) or cap < 12:
                    continue
                pad, up, low = 0.34 * cap, 0.42 * cap, 0.38 * cap
                shifts = np.array([-1.2, -0.8, -0.5, -0.25, 0, 0.25, 0.5, 0.8, 1.2]) * size
                x, y = np.meshgrid(shifts - (w / 2 if not leftward else wide / 2), shifts[2:7] - h / 2)
                x, y = x.ravel(), y.ravel()
                free = turned.mean("forbid", x - pad, y - up, x + w + pad, y + h + low) <= 0.002
                if not free.any():
                    continue
                far = np.hypot(x - (-w / 2 if not leftward else -wide / 2), y + h / 2)
                tight = np.clip(8 * turned.mean("forbid", x - 0.8 * cap, y - 0.62 * cap, x + w + 0.8 * cap, y + h + 0.6 * cap), 0, 1)
                loss = 0.16 * np.minimum(1.0, far / size) + 0.14 * tight
                loss[~free] = 1e9
                n = int(loss.argmin())
                worth = cap * (1 - 0.05 * (len(lines) - 1)) * (1 - loss[n]) * (0.94 if narrow else 1.0)
                if best is None or worth > best.worth:
                    best = SimpleNamespace(worth=worth, cap=float(cap), lines=lines, face=face, scales=scales, tops=tops, x=float(x[n]), y=float(y[n]), w=float(w), h=float(h), far=float(far[n] / size), angle=angle, turned=turned, leftward=leftward)
                if loss[n] < 0.02:
                    break
    return best


# ── Text ──────────────────────────────────────────────────────────────────────
def sentence(text, names, meaning, japanese):
    """A caption in capitals written like a sign: names known from the dialogue, from the meaning and Latin letters of the picture keep their capitals."""
    letters = [c for c in text if c.isalpha()]
    if not letters or sum(c.isupper() for c in letters) < 0.9 * len(letters) or len(letters) < 3:
        return text
    keep = {}
    for word in re.findall(r"(?<![.!?\w] )(?<!^)\b[A-Z][A-Za-z'’-]+", meaning or ""):
        keep.setdefault(word.casefold(), word)
    first = re.match(r"\W*([A-Z][a-z'’-]{3,})", meaning or "")
    if first and re.search(r"\s" + re.escape(first[1].casefold()) + r"\b", text.casefold()):
        keep.setdefault(first[1].casefold(), first[1])
    for word in re.findall(r"[A-Z]{2,}", (japanese or "") + " " + (meaning or "")):
        keep[word.casefold()] = word
    keep |= names
    low = re.sub(r"[^\W\d_]+", lambda m: keep.get(m[0].casefold()) or m[0].lower(), text)
    return re.sub(r"(^|[.!?…]\s+|[-–—:]\s)(\W*)([^\W\d_])", lambda m: m[1] + m[2] + (m[3].upper() if not m[1] or m[1][0] in ".!?…" else m[3]), low)


# ── Writing ───────────────────────────────────────────────────────────────────
def write(s, like, plan, span):
    """The surface over the Japanese letters and the Polish text in their look."""
    import nowy
    before = len(s.subs.events)
    g = plan.ground
    nowy.erase(s, like, SimpleNamespace(box=(g.x0, g.y0, g.x1, g.y1), letters=g.veil, clean=g.clean, uneven=float(np.std(g.clean[g.veil], 0).max())), layer=150)
    p, look = plan.place, plan.look
    r = fonts()[p.face]
    asc, desc, tall = silnik.metrics(r["file"], r["index"])
    a = math.radians(p.angle)
    right, down = np.array([math.cos(a), -math.sin(a)]), np.array([math.sin(a), math.cos(a)])
    part = p.cap / (WISH * plan.size)
    for n, line in enumerate(p.lines):
        u, cap, top = p.x if p.leftward else p.x + p.w / 2, p.cap * p.scales[n], p.y + p.tops[n] * p.cap
        fs = cap * (asc + desc) / tall
        base = p.turned.middle + right * u + down * (top + cap / 2 - ((asc - tall / 2) - (asc + desc) / 2) / tall * cap)
        head = f"\\an{4 if p.leftward else 5}\\pos({s.p(*base)})\\q2\\fn{r['family']}\\b{int(r['weight'] >= 650 and 'Bold' in r['full'])}\\i0\\fs{fs * s.ky:.3f}\\fscx100\\fscy100" + (f"\\frz{p.angle:.2f}" if abs(p.angle) > 0.05 else "") + (f"\\fax{math.tan(math.radians(-look.lean)):.3f}" if look.lean else "")
        line_wide = look.line * plan.size * part if look.outlined else 0.0
        head += f"\\bord{line_wide * s.ky:.3f}" + (f"\\3c{silnik.ass(look.rim)}" if line_wide else "")
        if look.shade is not None:
            head += f"\\shad{0.05 * p.cap * s.ky:.3f}\\4c{silnik.ass(look.shade)}\\4a&H30&"
        else:
            head += "\\shad0"
        head += s.blur(min(look.sigma, 0.08 * p.cap, 2.4)) + (f"\\fad({plan.fade[0]},{plan.fade[1]})" if any(plan.fade) else "")
        text = line.replace("\u00a0", " ")
        if look.graded and abs(p.angle) < 1.5 and plan.drift is None:
            y0, y1 = p.turned.middle[1] + top - 0.15 * cap, p.turned.middle[1] + top + 1.1 * cap
            bands = 7
            for k in range(bands):
                low, high = (0 if k == 0 else y0 + (y1 - y0) * k / bands), (1080 if k == bands - 1 else y0 + (y1 - y0) * (k + 1) / bands)
                tone = look.up + (look.down - look.up) * k / (bands - 1)
                s.add(like, f"{{{head}\\1c{silnik.ass(tone)}\\clip(0,{low * s.ky:.2f},{s.px},{high * s.ky:.2f})}}{text}", 160)
        else:
            s.add(like, f"{{{head}\\1c{silnik.ass(look.ink)}}}{text}", 160)
    fresh = s.subs.events[before:]
    for e in fresh:
        e.start, e.end = round(span[0] * 100) * 10, round(span[1] * 100) * 10
    if plan.drift is not None:
        (ax, ay), (bx, by) = plan.drift
        for e in fresh:
            e.text = re.sub(r"\\pos\((-?[\d.]+),(-?[\d.]+)\)", lambda m: f"\\move({float(m[1]) + ax * s.kx:.3f},{float(m[2]) + ay * s.ky:.3f},{float(m[1]) + bx * s.kx:.3f},{float(m[2]) + by * s.ky:.3f})", e.text)
    return len(fresh), sum(len(e.text) + 60 for e in fresh)


# ── Decision ──────────────────────────────────────────────────────────────────
def decide(image, quads, size, angle, text, kind, foreign, blocked, most_lines=3, mates=(), head=1.0, latin=None):
    """A plan and its harms, or a reason why there is none. `kind` None means the neutral face with the measured stroke."""
    ground = surface_of(image, quads, size, foreign)
    if ground is None:
        return None, "nie ma równej powierzchni", {}
    look = looks_of(Image.fromarray(image), max((q.tolist() for q in quads), key=lambda q: Place(q).w * Place(q).h), ground.base)
    if look is None:
        return None, "nie widać liter", {}
    parts = {"brzeg pod literami": harm("brzeg pod literami", min(ground.even, ground.covered)), "rysunek pod literami": harm("rysunek pod literami", ground.touching), "niespokojna powierzchnia": harm("niespokojna powierzchnia", ground.rough), "litery poza powierzchnią": harm("litery poza powierzchnią", ground.bare)}
    if 1 - math.prod(1 - v for v in parts.values()) >= MOST:
        return None, max(parts, key=parts.get), parts
    look.surface, before = look.rim if look.outlined else ground.base, look.ink
    look.ink = look.raw = kolor.measured(before, image, ground, look.surface)
    if look.raw is not before:
        part = image[ground.y0:ground.y1, ground.x0:ground.x1].astype(float)
        mask = ground.erase & (np.linalg.norm(part - look.raw, axis=2) < 60)
        edge = mask & ~ndimage.binary_erosion(mask)
        look.graded, look.shade, look.outlined, look.surface = False, None, False, ground.base
        look.stroke = float(2 * mask.sum() / max(1, edge.sum())) / size
    if latin:
        caps = [v for v in (lacina.cap_of(Image.fromarray(image), q.tolist(), t) for q, t in zip(quads, latin)) if v]
        if not caps:
            return None, "nie widać liter", parts
        cap = float(np.median(caps))
        lead = max(range(len(quads)), key=lambda n: Place(quads[n]).w * Place(quads[n]).h)
        box = min(Place(quads[lead]).w, Place(quads[lead]).h)
        kind, look.alike = lacina.kind_of(Image.fromarray(image), quads[lead].tolist(), latin[lead])
        size = cap / WISH
        look.stroke, look.line = look.stroke * box / cap / WEIGHT, look.line * box / size
    again = dict(quads=quads, size=size, angle=angle, text=text, stroke=look.stroke, most_lines=most_lines, mates=mates, head=head)
    found = place_text(ground, kind=kind or "bezszeryfowe", blocked=blocked, **again)
    if ground.tall and (found is None or found.cap < 0.7 * WISH * size) and narrow_strip(ground, quads, angle, size):
        along = dict(again, angle=angle - 90, most_lines=2)
        turned = place_text(ground, kind=kind or "bezszeryfowe", blocked=blocked, **along)
        if turned is not None and (found is None or turned.cap > 1.35 * found.cap):
            found, again, parts["obrócony"] = turned, along, TURNED
    if found is None:
        return None, "polski się nie mieści", parts
    look.ink = kolor.seen(look.raw, look.surface, found.cap)
    parts["słaby kontrast"] = max(harm("słaby kontrast", kolor.far(look.ink, look.surface)), harm("jasny na jasnym", silnik.contrast(look.ink, look.surface)))
    parts["drobniejszy niż japoński"] = harm("drobniejszy niż japoński", found.cap / (WISH * size))
    parts["drobny"] = harm("drobny", found.cap)
    parts["lżejszy niż japoński"] = harm("lżejszy niż japoński", stroke_of(found.face)[0] * found.cap / (look.stroke * size))
    parts["przesunięty"] = harm("przesunięty", found.far)
    plan = SimpleNamespace(ground=ground, look=look, place=found, size=size, kind=kind, drift=None, fade=(0, 0), again=again, blocked=blocked[::3, ::3].copy())
    return plan, None, parts
