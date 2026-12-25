"""Choose for every text of the screen the best sure rung: cover and write, plate, beside, or today's look.

Rung 1 is the judge of the earlier trial (nowy.py). Rungs 2 and 3 weigh harms: every harm is a word (little, medium, much) turned into 0..1 by HARMS,
and the place with the smallest sum wins, but only when today's place is clearly worse.
"""
from typing import Final
import collections
import copy
import json
import math
import re
import sys
import time
from types import SimpleNamespace

import baza
import numpy as np
import nowy
import ruch
import silnik
import stol
from PIL import Image, ImageDraw
from scipy import ndimage
from silnik import Place, Script, contrast

HERE: Final = baza.HERE
"""Folder of this script."""
FACE: Final = "offi"
"""Face of the dialogue in the table of faces."""
S = 3
"""Maps are three times smaller than the 1920x1080 frame."""
SIDE = 480
"""Half of the side of the map turned along the text."""

HARMS = {
    "leży na japońskim": (0.02, 0.22, 0.85),
    "daleko od japońskiego": (90.0, 430.0, 0.6),
    "na twarzy": (0.04, 0.35, 0.8),
    "na niespokojnym tle": (0.10, 0.50, 0.6),
    "przecina krawędź powierzchni": (0.15, 0.8, 0.3),
    "dużo szerszy niż japoński": (1.5, 3.5, 0.3),
    "skos poza powierzchnią": (0.15, 0.4, 0.9),
    "odstęp": (0.5, 5.0, 0.35),
    "nierówno z japońskim": (0.1, 1.5, 0.12),
    "mniejszy niż powinien": (1.05, 1.6, 0.5),
    "dużo wierszy": (2.0, 4.5, 0.25),
    "przy krawędzi ekranu": (0.0, 1.0, 0.1),
    "poza powierzchnią": (0.05, 0.6, 0.12),
    "widoczna tabliczka": (0.12, 0.5, 0.95),
    "tabliczka zakrywa rysunek": (0.06, 0.25, 0.95),
    "litery obok tabliczki": (0.15, 0.5, 0.95),
    "brzeg na krawędzi": (0.22, 0.65, 0.35),
    "drobny": (25.0, 18.0, 0.9),
    "nierówny ruch": (2.5, 7.0, 0.95),
    "japoński krótko widoczny": (0.65, 0.25, 0.6),
    "za krótko na przeczytanie": (1.0, 0.6, 1.0),
}
"""First number: none; second: full; third: how much a full harm weighs."""
MOST = 0.34
"""Harm from which a new place is not worth taking."""
GAIN = 0.22
"""How much smaller the harm of the new place must be than the harm of today's place."""


def harm(name, value):
    low, high, weight = HARMS[name]
    return np.clip((np.asarray(value, float) - low) / (high - low), 0, 1) * weight


def joined(parts):
    out = 1.0
    for p in parts:
        out = out * (1 - np.asarray(p, float))
    return 1 - out


# ── Scenes ────────────────────────────────────────────────────────────────────
def scenes_of(name):
    """Moments with a paired text, each with every text of that moment."""
    data = json.loads(baza.pairs(name).read_text(encoding="utf-8"))
    rows, events = data["rows"], stol.events_of(name)
    out = []
    for key in sorted({r["at"] for r in rows if r["lines"]}, key=float):
        t, signs = float(key), []
        for k, r in enumerate(rows):
            now = [i for i in r["events"] if events[i].start <= t * 1000 < events[i].end]
            if not now:
                continue
            g = dict(row=k, events=r["events"], now=now, pl=r["pl"], src=r["src"], spot=r["spot"], start=r["start"] / 1000, end=r["end"] / 1000, box=r["today"], where=r["where"], kind=r["kind"])
            if r["at"] == key:
                g["answer"] = dict(frames=r["lines"], ja=r["ja"], match="exact" if r["same"] == "same" else "part", sure="high")
            signs.append(g)
        out.append(dict(film=name, t=t, key=key, signs=signs, chosen=[]))
    return out


# ── Maps ──────────────────────────────────────────────────────────────────────
def shrunk(a):
    return a.reshape(1080 // S, S, 1920 // S, S, *a.shape[2:]).mean((1, 3))


def skin_of(small):
    """Large areas in the colors of skin with the eyes and mouths inside of them."""
    r, g, b = (small[..., k] for k in range(3))
    tone = (r > 95) & (r / np.maximum(g, 1) > 1.04) & (r / np.maximum(g, 1) < 1.55) & (g / np.maximum(b, 1) > 0.97) & (g / np.maximum(b, 1) < 1.4) & (r - b > 18) & (r - b < 115)
    tone = ndimage.binary_opening(tone, iterations=1)
    parts, count = ndimage.label(tone)
    if not count:
        return tone
    size = ndimage.sum_labels(tone, parts, np.arange(count + 1))
    big = size[parts] > 900
    big[parts == 0] = False
    return ndimage.binary_fill_holes(ndimage.binary_closing(big, iterations=4))


def detail_of(small):
    """Where the picture has lines and edges, also between two colors of one brightness."""
    slope = np.max([ndimage.gaussian_gradient_magnitude(small[..., k], 0.8) for k in range(3)], 0)
    return np.clip((slope - 7) / 14, 0, 1)


class Turned:
    """Maps turned along the text; a rectangle is asked in the turned axes with its middle in the middle of the block."""

    def __init__(self, middle, angle, maps):
        a = math.radians(angle)
        self.right, self.down = np.array([math.cos(a), -math.sin(a)]), np.array([math.sin(a), math.cos(a)])
        self.middle, self.angle = np.asarray(middle, float), angle
        u, v = np.meshgrid(np.arange(-SIDE, SIDE), np.arange(-SIDE, SIDE))
        p = self.middle / S + (u[..., None] + 0.5) * self.right + (v[..., None] + 0.5) * self.down
        x, y = np.floor(p[..., 0]).astype(int), np.floor(p[..., 1]).astype(int)
        out = (x < 8) | (y < 6) | (x > 1920 // S - 9) | (y > 1080 // S - 7)
        edge = (x < 18) | (y < 14) | (x > 1920 // S - 19) | (y > 1080 // S - 15)
        x, y = np.clip(x, 0, 1920 // S - 1), np.clip(y, 0, 1080 // S - 1)
        self.sums = {}
        for key, m in maps.items():
            m = m[y, x].astype(np.float32)
            if key == "forbid":
                m = np.maximum(m, out)
            self.sums[key] = np.pad(m.cumsum(0, dtype=np.float64).cumsum(1), ((1, 0), (1, 0)))
        self.sums["edge"] = np.pad(edge.astype(np.float64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))

    def turn(self, points):
        """Points of the frame as (along, across) in frame pixels from the middle."""
        d = np.asarray(points, float) - self.middle
        return np.stack([d @ self.right, d @ self.down], -1)

    def back(self, u, v):
        return self.middle + u * self.right + v * self.down

    def mean(self, key, x0, y0, x1, y1):
        c = self.sums[key]
        a, b, d, e = (np.clip(np.round(np.asarray(v, float) / S).astype(int) + SIDE, 0, 2 * SIDE) for v in (x0, y0, x1, y1))
        d, e = np.maximum(d, np.minimum(a + 1, 2 * SIDE)), np.maximum(e, np.minimum(b + 1, 2 * SIDE))
        return (c[e, d] - c[b, d] - c[e, a] + c[b, a]) / np.maximum((d - a) * (e - b), 1)


def upright(points):
    """The slope of a reading as the smallest turn from the horizontal."""
    p = Place(points)
    angle = (p.angle + 45) % 90 - 45
    return angle


# ── Colors ────────────────────────────────────────────────────────────────────
def dress(image, place):
    """Colors of the Japanese letters and of the line around them; None when they are not sure or not readable."""
    h = min(place.h, place.w)
    x0, y0 = np.maximum(np.min(place.grown(h * 0.5, h * 0.5), 0).astype(int), 0)
    x1, y1 = np.max(place.grown(h * 0.5, h * 0.5), 0).astype(int) + 1
    x1, y1 = min(x1, 1920), min(y1, 1080)
    img = image[y0:y1, x0:x1].astype(float)
    inside = place.mask((1920, 1080))[y0:y1, x0:x1]
    if inside.sum() < 80:
        return None
    colors = Image.fromarray(img[inside].astype(np.uint8)[None]).quantize(5, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    number = np.asarray(colors)[0]
    means = np.array([img[inside][number == n].mean(0) if (number == n).any() else [0, 0, 0] for n in range(5)])
    ring = place.mask((1920, 1080), 0.3 * h, 0.3 * h)[y0:y1, x0:x1] & ~place.mask((1920, 1080), 0.05 * h, 0.05 * h)[y0:y1, x0:x1]
    field = np.median(img[ring], 0) if ring.any() else means[0]
    best = None
    for n in range(5):
        away = np.linalg.norm(means[n] - field)
        if away < 45:
            continue
        m = np.linalg.norm(img - means[n], axis=2) < 32
        m &= place.mask((1920, 1080), 0.05 * h, 0.05 * h)[y0:y1, x0:x1]
        share = m.sum() / inside.sum()
        if not 0.05 < share < 0.6:
            continue
        core = ndimage.binary_erosion(m)
        firm = core.sum() / max(1, m.sum())
        rim_zone = ndimage.binary_dilation(m, iterations=max(2, round(0.05 * h))) & ~ndimage.binary_dilation(m, iterations=1)
        rim = np.median(img[rim_zone], 0) if rim_zone.sum() > 30 else field
        even = float((np.linalg.norm(img[rim_zone] - rim, axis=1) < 60).mean()) if rim_zone.sum() > 30 else 0.0
        worth = firm * min(1.0, share / 0.12) * (0.4 + even) * min(1.0, contrast(means[n], rim) / 4)
        if best is None or worth > best[0]:
            best = worth, means[n], rim, even
    if best is None:
        return None
    _, ink, rim, even = best
    if even < 0.45 or contrast(ink, rim) < 3.0:
        return None
    letters = np.linalg.norm(img - ink, axis=2) < 40
    far = ndimage.distance_transform_edt(~letters)
    beyond = place.mask((1920, 1080), 0.2 * h, 0.2 * h)[y0:y1, x0:x1] & (far > max(5, 0.12 * h)) & (far < max(10, 0.24 * h))
    other = float((np.linalg.norm(img[beyond] - rim, axis=1) > 45).mean()) if beyond.sum() > 40 else 0.0
    within = inside & (far > max(5, 0.12 * h))
    surface = within.sum() > 0.03 * inside.sum() and (np.linalg.norm(img[within] - rim, axis=1) < 40).mean() > 0.5
    return SimpleNamespace(ink=silnik.firm(ink, rim, 4.5), rim=rim, outlined=other > 0.6 and even > 0.55 and not surface)


def visible(ink, rim, ground):
    """Whether letters in these colors stand out: from their line, and from the picture by themselves or by a strong line."""
    return contrast(ink, rim) >= 4.4 and (contrast(ink, ground) >= 2.5 or contrast(rim, ground) >= 7)


def own_colors(name, g):
    """Colors that the typesetter gave to the text, as the player shows them; None for the plain white look."""
    subs, e = stol.subs_of(name), stol.events_of(name)[g["now"][0]]
    style = subs.styles[e.style]
    out = []
    for tag, base in ((r"\\1?c", style.primarycolor), (r"\\3c", style.outlinecolor)):
        found = re.search(tag + r"&H([0-9A-Fa-f]{6})", e.text)
        value = found[1] if found else f"{base.b:02X}{base.g:02X}{base.r:02X}"
        value = baza.shifted(value) if subs.info.get("YCbCr Matrix") == "TV.601" else value
        out.append(np.array([int(value[k:k + 2], 16) for k in (4, 2, 0)], float))
    return None if out[0].min() > 235 and out[1].max() < 40 else tuple(out)


# ── Places ────────────────────────────────────────────────────────────────────
def layouts(text, face):
    """Ways to break the text: the lines of today first, then even lines."""
    own = [nowy.bound(" ".join(v.split())) for v in text.split("\n") if v.strip()]
    whole, out = " ".join(own), []
    for n in range(1, 6):
        found = nowy.wrapped(whole, n, face)
        if found:
            out.append(found[1])
    if len(own) > 1 and own not in out:
        out.append(own)
    return out


GAP: Final = 1.42
"""Line height against the height of a capital."""


def size_of(lines, cap):
    """Width and height of the lines with room for marks over the capitals and tails under the line."""
    wide = max(nowy.width_of(v, FACE) for v in lines) * cap
    return wide, cap * (1 + GAP * (len(lines) - 1))


def beside(turned, blocks, lines_ways, wish, flat, tall):
    """The place with the smallest harm for the text near the Japanese blocks (boxes in the turned axes)."""
    best = None
    all_ = [min(b[0] for b in blocks), min(b[1] for b in blocks), max(b[2] for b in blocks), max(b[3] for b in blocks)]
    middles = [(b[0] + b[2]) / 2 for b in blocks]
    size = float(np.median([min(b[2] - b[0], b[3] - b[1]) for b in blocks]))
    centered = abs(turned.middle[0] - 960) < 60 or (len(blocks) > 1 and max(middles) - min(middles) < 0.5 * size and max(b[0] for b in blocks) - min(b[0] for b in blocks) > 0.8 * size)
    for lines in lines_ways:
        for part in (1.0, 0.9, 0.8, 0.7):
            cap = wish * part
            if cap < HARMS["drobny"][1]:
                continue
            w, h = size_of(lines, cap)
            pad, up, low = 0.32 * cap, 0.38 * cap, 0.34 * cap
            step = 12
            xs = np.arange(all_[0] - w - 260, all_[2] + 260, step)
            ys = np.arange(all_[1] - h - 260, all_[3] + 260, step)
            extra_x = [all_[0], all_[2] - w, (all_[0] + all_[2] - w) / 2, all_[2] + 0.5 * cap, all_[0] - w - 0.5 * cap]
            extra_y = [all_[1], all_[3] - h, (all_[1] + all_[3] - h) / 2, all_[3] + 0.75 * cap, all_[1] - h - 0.75 * cap, all_[3] + 1.1 * cap]
            x, y = np.meshgrid(np.r_[xs, extra_x], np.r_[ys, extra_y])
            x, y = x.ravel(), y.ravel()
            box = (x - pad, y - up, x + w + pad, y + h + low)
            free = turned.mean("forbid", *box) <= 0.002
            if not free.any():
                continue
            x, y = x[free], y[free]
            box = (x - pad, y - up, x + w + pad, y + h + low)
            far = np.full(len(x), 1e9)
            for b in blocks:
                dx = np.maximum(np.maximum(b[0] - (x + w), x - b[2]), 0)
                dy = np.maximum(np.maximum(b[1] - (y + h), y - b[3]), 0)
                far = np.minimum(far, np.hypot(dx, dy))
            over = (np.minimum(x + w, all_[2]) - np.maximum(x, all_[0])) / min(w, all_[2] - all_[0])
            beside_ = over < 0.15
            under = y > (all_[1] + all_[3]) / 2 - h / 2
            starts, ends, mids = np.abs(x - all_[0]), np.abs(x + w - all_[2]), np.abs(x + w / 2 - (all_[0] + all_[2]) / 2)
            first, second, third = (0.5, 0.0, 0.5) if centered or tall else (0.0, 0.25, 0.5)
            across = np.minimum(np.minimum(starts + first * cap, ends + third * cap), mids + second * cap)
            down = np.minimum(np.minimum(np.abs(y - all_[1]), np.abs(y + h - all_[3])), np.abs(y + h / 2 - (all_[1] + all_[3]) / 2))
            uneven = np.where(beside_, down, across) / cap
            side = np.where(beside_, np.where(x > all_[0], 0.04, 0.07), np.where(under, 0.0, 0.04))
            other = turned.mean("other", *box)
            tight = np.clip((0.55 * cap - far) / (0.3 * cap), 0, 1) * 0.1
            bx0, by0, bx1, by1 = box
            thin = 0.45 * cap
            strips = np.maximum.reduce([turned.mean("detail", bx0, by0, bx0 + thin, by1), turned.mean("detail", bx1 - thin, by0, bx1, by1), turned.mean("detail", bx0, by0, bx1, by0 + thin), turned.mean("detail", bx0, by1 - thin, bx1, by1)])
            parts = {
                "na twarzy": harm("na twarzy", turned.mean("skin", *box)),
                "na niespokojnym tle": harm("na niespokojnym tle", turned.mean("detail", *box)),
                "odstęp": harm("odstęp", far / cap),
                "nierówno z japońskim": harm("nierówno z japońskim", uneven),
                "przy krawędzi ekranu": harm("przy krawędzi ekranu", turned.mean("edge", *box)),
                "poza powierzchnią": harm("poza powierzchnią", other) * flat,
                "przecina krawędź powierzchni": harm("przecina krawędź powierzchni", 4 * other * (1 - other)) * np.clip((flat - 0.5) / 0.3, 0, 1),
                "skos poza powierzchnią": harm("skos poza powierzchnią", other) * (turned.angle != 0),
                "dużo szerszy niż japoński": np.full(len(x), harm("dużo szerszy niż japoński", w / max(all_[2] - all_[0], 9 * cap))),
                "ścisk": tight,
                "brzeg na krawędzi": harm("brzeg na krawędzi", strips),
                "mniejszy niż powinien": np.full(len(x), harm("mniejszy niż powinien", 1 / part)),
                "dużo wierszy": np.full(len(x), harm("dużo wierszy", len(lines))),
                "drobny": np.full(len(x), harm("drobny", cap)),
                "strona": side,
            }
            total = joined(parts.values())
            n = int(total.argmin())
            if best is None or total[n] < best.harm:
                best = SimpleNamespace(turned=turned, other=float(other[n]), harm=float(total[n]), lines=lines, cap=float(cap), u=float(x[n]), v=float(y[n]), w=float(w), h=float(h), beside=bool(beside_[n]), left=bool(x[n] < all_[0] - 0.5 * w), parts={k: round(float(v[n]), 2) for k, v in parts.items() if v[n] > 0.02})
    return best


def today_harm(turned, straight, box, blocks_straight, japanese):
    """Harm of the place of today, measured with the same words."""
    if not box:
        return 0.0, {}
    x0, y0, x1, y1 = box
    area = max(1, (x1 - x0) * (y1 - y0))
    cover = max((max(0, min(x1, b[2]) - max(x0, b[0])) * max(0, min(y1, b[3]) - max(y0, b[1])) for b in japanese), default=0) / area
    gap = min(math.hypot(max(b[0] - x1, x0 - b[2], 0), max(b[1] - y1, y0 - b[3], 0)) for b in blocks_straight)
    m = straight.middle
    rel = (x0 - m[0], y0 - m[1], x1 - m[0], y1 - m[1])
    parts = {"leży na japońskim": float(harm("leży na japońskim", cover)), "daleko od japońskiego": float(harm("daleko od japońskiego", gap)),
             "na twarzy": float(harm("na twarzy", straight.mean("skin", *rel))), "na niespokojnym tle": float(harm("na niespokojnym tle", straight.mean("detail", *rel)))}
    return float(joined(parts.values())), {k: round(v, 2) for k, v in parts.items() if v > 0.02}


# ── Writing ───────────────────────────────────────────────────────────────────
def put_beside(s, g, plan):
    """One event with the text at its new place, in the colors of the Japanese or in today's."""
    like, cap = g["now"][0], plan["cap"]
    name, file, bold, index = silnik.FACES[FACE]
    asc, desc, tall = silnik.metrics(file, index)
    fs = cap * (asc + desc) / tall
    a = math.radians(plan["angle"])
    right, down = np.array([math.cos(a), -math.sin(a)]), np.array([math.sin(a), math.cos(a)])
    at0, at1, start, end = plan["at"], plan["to"], plan["span"][0], plan["span"][1]
    if plan["dress"]:
        ink, rim = plan["dress"]
    else:
        ink, rim = (255, 255, 255), (0, 0, 0)
    for n, line in enumerate(v.replace("\u00a0", " ") for v in plan["lines"]):
        drop = down * (n * GAP * cap + cap / 2 - ((asc - tall / 2) - (asc + desc) / 2) / tall * cap)
        p, q = at0 + drop, at1 + drop
        where = f"\\pos({s.p(*p)})" if np.hypot(*(q - p)) < 3 else f"\\move({s.p(*p)},{s.p(*q)})"
        anchor = {"left": 4, "center": 5, "right": 6}[plan["align"]]
        text = f"{{\\an{anchor}{where}\\q2\\fn{name}\\b{bold}\\fs{fs * s.ky:.3f}\\fscx100\\fscy100" + (f"\\frz{plan['angle']:.2f}" if abs(plan["angle"]) > 0.05 else "") + f"\\bord{max(2.4, 0.1 * cap) * s.ky:.3f}\\shad0\\1c{silnik.ass(ink)}\\3c{silnik.ass(rim)}{s.blur(0.7)}}}{line}"
        e = s.add(like, text, 160)
        e.start, e.end = round(start * 1000), round(end * 1000)


def put_plate(s, g, plan):
    """The Japanese under a plate in the colors of its surface and the text over it."""
    before = len(s.subs.events)
    nowy.erase(s, g["now"][0], plan["look"], layer=150)
    s.write(g["now"][0], "\n".join(plan["lines"]).replace("\u00a0", " "), plan["face"], plan["middle"], plan["cap"], plan["ink"], plan["angle"], min(plan["sigma"], 1.6), layer=160, gap=GAP)
    fresh = s.subs.events[before:]
    for e in fresh:
        e.start, e.end = round(plan["span"][0] * 1000), round(plan["span"][1] * 1000)


def region_of(plan):
    """Pixels of the new text on the small map."""
    a = math.radians(plan["angle"])
    right, down = np.array([math.cos(a), -math.sin(a)]), np.array([math.sin(a), math.cos(a)])
    w, h = size_of(plan["lines"], plan["cap"])
    shift = {"left": 0, "center": 0.5, "right": 1}[plan["align"]]
    m = Image.new("L", (1920 // S, 1080 // S), 0)
    for at in (plan["at"], plan["to"], (plan["at"] + plan["to"]) / 2):
        p = at - right * w * shift
        pad, up, low = 0.18 * plan["cap"], 0.34 * plan["cap"], 0.3 * plan["cap"]
        q = [p - right * pad - down * up, p + right * (w + pad) - down * up, p + right * (w + pad) + down * (h + low), p - right * pad + down * (h + low)]
        ImageDraw.Draw(m).polygon([tuple(v / S) for v in q], fill=255)
    return np.asarray(m) > 0


# ── Decisions ─────────────────────────────────────────────────────────────────
class Film:
    """Decisions of one film; the new places are kept with their times, so later texts see them."""

    def __init__(self, name):
        self.name, self.taken, self.out = name, [], []
        self.read = json.loads((HERE / "odczyt" / f"{name}.json").read_text(encoding="utf-8"))["read"]

    def run(self):
        for scene in scenes_of(self.name):
            self.scene(scene)
        return self.out

    def busy(self, g):
        """Small map of everything the subtitles show in the time of the sign, today's place of the sign itself left out."""
        moved = {i for t in self.taken for i in t["events"]}
        back = nowy.background(self.name, g["start"], g["end"], set(g["events"]) | moved).any(0)
        for t in self.taken:
            if t["span"][0] < g["end"] - 0.1 and t["span"][1] > g["start"] + 0.1:
                back = back | t["mask"]
        return back

    def scene(self, scene):
        name, t, lines = self.name, scene["t"], self.read[scene["key"]]
        image = np.asarray(baza.frame(name, t))
        sure = nowy.judge(copy.deepcopy(scene), lines) if any(g.get("answer") for g in scene["signs"]) else []
        for d in sure:
            g = scene["signs"][d["sign"]]
            if not g.get("answer"):
                continue
            row = dict(film=name, row=g["row"], sign=d["sign"], t=t, pl=g["pl"], why1=d["why"], doubts1={k: round(v, 2) for k, v in d["doubts"].items() if v > 0.05}, rung=4, why=None)
            self.out.append(row)
            if not d["why"]:
                fresh = shrunk(d["fresh"].astype(float)) > 0.05
                if not (fresh & self.busy(g)).sum() > 6:
                    span = self.hold(g, t, stol.box_of(silnik.spread(d["plan"]["covered"], 3) | d["fresh"]), fresh, d["span"])
                    row.update(rung=1, plan=d, span=span)
                    self.taken.append(dict(events=g["events"], span=span, mask=ndimage.binary_dilation(fresh, iterations=2)))
        small = shrunk(image.astype(float))
        maps = dict(detail=detail_of(small), skin=skin_of(small))
        caps = nowy.capitals(name, t, scene["signs"])
        rest = [r for r in self.out if r["t"] == t and r["rung"] == 4]
        for row in sorted(rest, key=lambda r: -sum(len(lines[k]["text"]) for k in scene["signs"][r["sign"]]["answer"]["frames"])):
            self.move(scene, row, image, small, maps, lines, caps[row["sign"]])

    def move(self, scene, row, image, small, maps, lines, cap_today):
        g = scene["signs"][row["sign"]]
        mine = g["answer"]["frames"]
        quads = [np.array(lines[k]["points"], float) for k in mine]
        sizes = [min(Place(q).w, Place(q).h) for q in quads]
        size = float(np.median(sizes))
        placed = g["where"] == "przy"
        if placed and row["why1"] in ("szyld ma własną tabliczkę", "typesetter już zakrył japoński", "brak pary"):
            row["why"] = "typesetter dał już miejsce"
            return
        weights = [len(lines[k]["text"]) for k in mine]
        angles = [upright(lines[k]["points"]) for k in mine]
        angle = float(np.average(angles, weights=weights)) if max(angles) - min(angles) < 8 else 0.0
        tall = sum(Place(q).h > 1.3 * Place(q).w for q in quads) * 2 > len(quads)
        if abs(angle) < 1.2 or abs(angle) > 24 or tall:
            angle = 0.0
        points = np.concatenate(quads)
        follow = ruch.follow(self.name, scene["t"], [points[:, 0].min(), points[:, 1].min(), points[:, 0].max(), points[:, 1].max()], g["start"], g["end"])
        if follow is None:
            row["why"] = "nie da się śledzić"
            return
        letters = len(nowy.plain(g["pl"]))
        need = 0.5 + letters / 22
        long, shown = g["end"] - g["start"], follow.end - follow.start
        timing = {"nierówny ruch": float(harm("nierówny ruch", follow.uneven)), "japoński krótko widoczny": float(harm("japoński krótko widoczny", follow.seen)),
                  "za krótko na przeczytanie": float(harm("za krótko na przeczytanie", shown / min(long, need)))}
        way = follow.way if follow.way and follow.uneven < HARMS["nierówny ruch"][1] else None
        if self.jumps(scene, g, lines, mine, follow, way, size):
            row["why"] = "japoński przeskakuje"
            return
        row["raw"] = dict(seen=round(follow.seen, 2), far=round(follow.far, 1), uneven=round(follow.uneven, 1), long=round(long, 2), shown=round(shown, 2), size=round(size, 1), angle=round(angle, 1), tall=tall, cap=cap_today)
        busy = self.busy(g)
        forbid = busy.copy()
        for k, r in enumerate(lines):
            p = Place(r["points"])
            forbid |= shrunk(p.mask((1920, 1080), 4 + 0.05 * size, 4 + 0.05 * size).astype(float)) > 0.02
        if not way:
            for key, later in self.read.items():
                if key != scene["key"] and follow.start <= float(key) < follow.end:
                    for r in later:
                        forbid |= shrunk(Place(r["points"]).mask((1920, 1080), 3, 3).astype(float)) > 0.02
        middle = points.mean(0)
        lead = max(range(len(mine)), key=lambda n: weights[n])
        dressed = dress(image, Place(quads[lead]))
        surface = np.median(np.concatenate([image[Place(q).mask((1920, 1080), 0.25 * s, 0.25 * s) & ~Place(q).mask((1920, 1080), 0.03 * s, 0.03 * s)].astype(float) for q, s in zip(quads, sizes)]), 0)
        off = np.abs(small - surface).max(2) > 30
        around = np.zeros((1080 // S, 1920 // S), bool)
        for q, s in zip(quads, sizes):
            around |= shrunk((Place(q).mask((1920, 1080), 0.9 * s, 0.9 * s) & ~Place(q).mask((1920, 1080), 0.15 * s, 0.15 * s)).astype(float)) > 0.5
        flat = float(1 - off[around & ~forbid].mean()) if (around & ~forbid).any() else 0.0
        skin = maps["skin"] & ~(np.abs(small - surface).max(2) < 14) if flat > 0.8 else maps["skin"]
        every = dict(forbid=forbid, detail=maps["detail"], skin=skin, other=off)
        turned = Turned(middle, angle, every)
        straight = Turned(middle, 0.0, every) if angle else turned
        blocks = [(*turned.turn(q).min(0), *turned.turn(q).max(0)) for q in quads]
        plain_blocks = [(*q.min(0), *q.max(0)) for q in quads]
        others = [(*np.min(r["points"], 0), *np.max(r["points"], 0)) for r in lines if stol.JAPANESE.search(r["text"]) and r["conf"] > 0.3]
        now, now_parts = today_harm(turned, straight, g["box"], plain_blocks, others)
        row.update(today=round(now, 2), today_parts=now_parts, flat=round(flat, 2))
        wish = float(np.clip(0.62 * size, 0.92 * cap_today, 1.45 * cap_today)) if cap_today else 0.62 * size
        ways = layouts(g["pl"], FACE)
        found = beside(straight, [(*straight.turn(q).min(0), *straight.turn(q).max(0)) for q in quads], ways, wish, flat, tall)
        if angle:
            sloped = beside(turned, blocks, ways, wish, flat, tall)
            if sloped is not None and (found is None or sloped.harm < found.harm + 0.08):
                found = sloped
        late = joined(timing.values())
        read = " ".join(lines[k]["text"] for k in mine)
        whole = g["answer"]["match"] == "exact" and not nowy.numbers(read) - nowy.numbers(g["pl"] + " " + g["src"]) and not {"znak rysunku przy tekście", "litery poza odczytem", "liczba, której szyld nie ma"} & set(row["doubts1"])
        latin = {v.casefold() for v in re.findall(r"[A-Za-z×✕✖○◯〇]+", read)}
        whole = whole and not any(v not in (g["pl"] + " " + g["src"]).casefold() for v in latin)
        whole = whole and dressed is not None and not dressed.outlined and row["why1"] not in ("szyld ma własną tabliczkę", "typesetter już zakrył japoński", "dwa szyldy na jeden tekst")
        plate = self.plate(g, row, image, quads, sizes, angle, tall, lines, mine, surface, flat, forbid, cap_today) if late < 0.3 and not way and whole else None
        options = []
        if plate is not None:
            options.append((float(joined([plate["harm"], late, 0.03])), 2, plate))
            if joined([plate["harm"], late]) < 0.1:
                now = max(now, 0.3)
        if placed and plate is None:
            row["why"] = "typesetter dał już miejsce"
            return
        if found is not None and not placed:
            total = float(joined([found.harm, late, 0.05]))
            where = found.turned
            wears = dressed is not None and (dressed.outlined or (flat > 0.6 and found.other < 0.2 and np.linalg.norm(dressed.rim - surface) < 40))
            align = "center" if not found.beside else "right" if found.left else "left"
            shift = {"left": 0, "center": 0.5, "right": 1}[align]
            span = (follow.start, follow.end)
            at = where.back(found.u + found.w * shift, found.v)
            to = at.copy()
            if way:
                at, to = at + np.array(way(span[0])), to + np.array(way(span[1]))
            options.append((total, 3, dict(lines=found.lines, cap=found.cap, at=at, to=to, angle=where.angle, align=align, dress=(dressed.ink, dressed.rim) if wears else None, span=span, parts=found.parts)))
        if not options:
            row["why"] = "brak wolnego miejsca"
            return
        total, rung, plan = min(options, key=lambda o: o[0])
        row.update(new=round(total, 2), option=rung, parts={**plan["parts"], **{k: round(v, 2) for k, v in timing.items() if v > 0.02}})
        if total > MOST:
            row["why"] = "nowe miejsce ma za dużo wad"
            return
        if now - total < GAIN:
            row["why"] = "dziś stoi podobnie dobrze"
            return
        mask = region_of(plan) if rung == 3 else plan["mask"]
        if rung == 3:
            ground = np.median(small[mask], 0) if mask.any() else surface
            plan["dress"] = next((pair for pair in (plan["dress"], own_colors(self.name, g)) if pair and visible(*pair, ground)), None)
        if (mask & busy).sum() > 8:
            row["why"] = "inny napis w tym miejscu"
            return
        if rung == 2:
            plan["span"] = self.hold(g, scene["t"], stol.box_of(plan["plate"].mask((1920, 1080), 4, 4)), mask, plan["span"])
        row.update(rung=rung, plan=plan, span=plan["span"])
        self.taken.append(dict(events=g["events"], span=plan["span"], mask=mask))

    def hold(self, g, t, box, mask, span, most=3.0):
        """A longer span when the covered Japanese stands on after or before the subtitle, so it does not come back in the same shot."""
        start, end = span
        moved = {i for v in self.taken for i in v["events"]} | set(g["events"])
        for side in ("after", "before"):
            a, b = (g["end"] - 0.12, g["end"] + most) if side == "after" else (max(0.0, g["start"] - most), g["start"] + 0.12)
            if (side == "after" and end < g["end"] - 0.001) or (side == "before" and start > g["start"] + 0.001):
                continue
            stand = nowy.standing(self.name, t, box, a, b)
            if stand is None:
                continue
            new = stand[1] - 0.012 if side == "after" else stand[0] - 0.012
            if (side == "after" and new < end + 0.08) or (side == "before" and new > start - 0.08):
                continue
            x, y = (end, new) if side == "after" else (new, start)
            others = nowy.background(self.name, x, y, moved).any(0)
            for v in self.taken:
                if v["span"][0] < y and v["span"][1] > x:
                    others = others | v["mask"]
            if (others & mask).sum() > 6:
                continue
            start, end = (start, new) if side == "after" else (new, end)
        return start, end

    def jumps(self, scene, g, lines, mine, follow, way, size):
        """Whether another reading of the same time shows the same Japanese text at another place than the tracking says."""
        lead = max(mine, key=lambda k: len(lines[k]["text"]))
        text, here = lines[lead]["text"], np.mean(lines[lead]["points"], 0)
        for key, others in self.read.items():
            t = float(key)
            if key == scene["key"] or not follow.start <= t < follow.end:
                continue
            twins = [np.mean(r["points"], 0) for r in others if len(text) > 1 and nowy.SequenceMatcher(None, r["text"], text, autojunk=False).ratio() > 0.75]
            if not twins:
                continue
            want = here + np.array(way(t) if way else (0.0, 0.0))
            if min(np.hypot(*(p - want)) for p in twins) > max(14, 0.35 * size):
                return True
        return False

    def plate(self, g, row, image, quads, sizes, angle, tall, lines, mine, surface, flat, forbid, cap_today):
        """The plan of a flat plate over the Japanese, or None when the text does not fit on it."""
        size = float(np.median(sizes))
        a = math.radians(angle)
        right, down = np.array([math.cos(a), -math.sin(a)]), np.array([math.sin(a), math.cos(a)])
        points = np.concatenate(quads)
        u, v = points @ right, points @ down
        grow = 0.16 * size
        corner = lambda x, y: x * right + y * down
        block = Place([corner(u.min() - grow, v.min() - grow), corner(u.max() + grow, v.min() - grow), corner(u.max() + grow, v.max() + grow), corner(u.min() - grow, v.max() + grow)])
        for k, r in enumerate(lines):
            if k not in mine and r["conf"] > 0.25 and (block.mask((1920, 1080)) & Place(r["points"]).mask((1920, 1080))).sum() > 60:
                return None
        look = SimpleNamespace(surface=surface)
        blocked = np.zeros((1080, 1920), bool)
        for k, r in enumerate(lines):
            if k not in mine and r["conf"] > 0.25:
                blocked |= Place(r["points"]).mask((1920, 1080), 6, 6)
        left, right_room = nowy.room(image, block, look, blocked, 1.0 * block.w) if flat > 0.6 else (0.0, 0.0)
        side = min(left, right_room)
        wide, high = block.w + 2 * side - 0.3 * size, block.h
        face = nowy.face_of(self.name, g, [lines[k] for k in mine], 0.12)
        best = None
        for way in layouts(g["pl"], face):
            units = max(nowy.width_of(line, face) for line in way)
            cap = min(0.62 * size * (1.25 if tall else 1.0), wide / units, high / (1 + GAP * (len(way) - 1) + 0.35))
            if best is None or cap > best[0] * 1.04:
                best = cap, way, units
        cap, way, units = best
        letters = np.zeros((1080, 1920), bool)
        for q in quads:
            letters |= Place(q).mask((1920, 1080), 0.06 * size, 0.06 * size)
        body = block.mask((1920, 1080)) & ~letters
        strange_inside = float((np.abs(image[body].astype(float) - surface).max(1) > 35).mean()) if body.sum() > 100 else 0.0
        dressed = dress(image, Place(quads[int(np.argmax([len(lines[k]["text"]) for k in mine]))]))
        ends = block.mask((1920, 1080), 1.3 * size, 0) & ~block.mask((1920, 1080), 4, 4) & ~blocked
        like = lambda m: float((np.linalg.norm(image[m].astype(float) - dressed.ink, axis=1) < 70).mean()) if m.sum() > 50 else 0.0
        left_over = like(ends) / max(0.05, like(letters))
        edge = max(40, int(size))
        x0, y0 = np.maximum(block.q.min(0).astype(int) - edge, 0)
        x1, y1 = np.minimum(block.q.max(0).astype(int) + edge, (1920, 1080))
        img, inside = image[y0:y1, x0:x1].astype(np.float32), block.mask((1920, 1080), 2, 2)[y0:y1, x0:x1]
        keep = ~block.mask((1920, 1080), 5, 5)[y0:y1, x0:x1] & ~blocked[y0:y1, x0:x1]
        strange = np.abs(img - surface).max(2) > 60
        clean = silnik.filled(img, keep & ~strange if (keep & ~strange).sum() > 0.5 * keep.sum() else keep, (6, 14, 30, 60, 140))
        clean = np.where(clean.sum(2, keepdims=True) > 0, clean, surface)
        clean = silnik.soften(np.where(inside[..., None], clean, img), 3)
        band = block.mask((1920, 1080), 11, 11)[y0:y1, x0:x1] & keep
        smooth = silnik.soften(np.where(inside[..., None], silnik.filled(img, keep, (6, 14, 30, 60, 140)), img), 7)
        seam = float((np.abs(img[band] - smooth[band]).max(1) > 14).mean()) if band.any() else 1.0
        look = SimpleNamespace(box=(x0, y0, x1, y1), letters=inside, clean=clean, uneven=float(np.std(clean[inside], 0).max()))
        surface = np.median(clean[inside], 0)
        ink = silnik.firm(dressed.ink, surface, 4.5)
        span = nowy.standing(self.name, row["t"], stol.box_of(block.mask((1920, 1080), 4, 4)), g["start"], g["end"])
        if span is None:
            return None
        begin, end, last = span
        long = g["end"] - g["start"]
        lost = (max(0, begin - g["start"] - 0.09) + max(0, last - end - 0.09)) / long
        parts = {"widoczna tabliczka": float(harm("widoczna tabliczka", seam)), "tabliczka zakrywa rysunek": float(harm("tabliczka zakrywa rysunek", strange_inside)), "litery obok tabliczki": float(harm("litery obok tabliczki", left_over)), "mniejszy niż powinien": float(harm("mniejszy niż powinien", 0.95 * cap_today / max(cap, 1))), "drobny": float(harm("drobny", cap)), "obraz się rusza": float(nowy.ramp("obraz się rusza", lost))}
        layout = SimpleNamespace(block=block, width=units * cap, middle=block.center, high=block.h)
        mask = shrunk(block.mask((1920, 1080), max(0.0, (units * cap - block.w) / 2 + 4), 2).astype(float)) > 0.05
        return dict(harm=float(joined(parts.values())), parts={k: round(v, 2) for k, v in parts.items() if v > 0.02}, plate=block, look=look, surface=surface, ink=ink, face=face, lines=way, middle=block.center, cap=float(cap), angle=block.angle, sigma=1.0, mask=mask, layout=layout,
                    span=(g["start"] if begin - g["start"] < 0.02 else begin + 1 / stol.FPS, g["end"] if last - end < 0.06 else end - 2 / stol.FPS))


# ── Output ────────────────────────────────────────────────────────────────────
def written(name, rows, only=None):
    """Today's file with the taken texts in their new places."""
    s = Script(name)
    s.subs.info.setdefault("YCbCr Matrix", "None")
    for e in s.subs.events:
        e.layer += 100
    data = json.loads((HERE / "pary" / f"{name}.json").read_text(encoding="utf-8"))["rows"]
    for r in rows:
        if r["rung"] == 4 or (only is not None and r["row"] not in only):
            continue
        g = dict(events=data[r["row"]]["events"], now=[data[r["row"]]["events"][0]])
        if r["rung"] == 1:
            nowy.put(s, g, dict(r["plan"], span=r["span"]))
            continue
        for i in g["events"]:
            s.rows[i].type = "Comment"
        (put_plate if r["rung"] == 2 else put_beside)(s, g, r["plan"])
    return s


def decide(name):
    began = time.time()
    rows = Film(name).run()
    return name, rows, time.time() - began


if __name__ == "__main__":
    for name in sys.argv[1:]:
        _, rows, spent = decide(name)
        print(name, "seconds", round(spent, 1), collections.Counter((r["rung"], r["why"]) for r in rows).most_common())
        for r in rows:
            print("  ", r["rung"], r["pl"].replace("\n", "/")[:36], "| dziś", r.get("today"), r.get("today_parts"), "| nowe", r.get("new"), r.get("parts"), "|", r["why"], "| 1:", r["why1"], r.get("raw"))
