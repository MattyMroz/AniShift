"""Put paired signs in the place of their Japanese text, or refuse with a reason.

Every doubt is a fuzzy value from 0 (none) to 1 (large); the numbers stand only in DOUBTS. Doubts add up as chances do, and a sign
is changed only when the sum stays low, because a refusal costs nothing and today's look remains.
"""
from typing import Final
import copy
import math
import re
from difflib import SequenceMatcher
from types import SimpleNamespace

import stol
import numpy as np
import silnik
from PIL import Image, ImageFont
from scipy import ndimage
from silnik import Place, Script, contrast, filled, metrics, metrics_em, soften, spread

DOUBTS = {
    "odczyt inny niż na obrazie": (0.20, 0.55),
    "litery poza odczytem": (0.0, 1.0),
    "litery sklejone z obrazem": (0.03, 0.15),
    "litery w kilku kolorach": (0.10, 0.35),
    "wzór pod literami": (5.0, 14.0),
    "krawędź pod literami": (11.0, 28.0),
    "resztki po zakryciu": (6.0, 17.0),
    "słaby kontrast": (1.9, 1.4),
    "mniejszy niż dziś": (0.95, 0.62),
    "drobny napis": (22.0, 13.0),
    "obraz się rusza": (0.04, 0.22),
    "inny napis w tym miejscu": (0.02, 0.18),
    "wiersze różnej wielkości": (1.45, 2.1),
    "widoczna łata": (2.5, 7.0),
    "napis wchodzi na rysunek": (0.006, 0.04),
    "jeden znak w innym kolorze": (0.3, 0.6),
    "znak rysunku przy tekście": (0.0, 1.0),
    "liczba, której szyld nie ma": (0.0, 1.0),
    "litery z samego konturu": (0.056, 0.046),
    "dużo szerszy niż japoński": (2.3, 2.9),
    "lista zmieniona tylko w części": (0.34, 0.75),
    "nie czyta się po zmianie": (0.80, 0.45),
}
"""A doubt starts at the first number and is full at the second one."""
LIMIT: Final = 0.5
"""Sum of doubts from which a sign keeps today's look."""
LEAST = 4.0
"""Contrast that the new letters get at least, by a darker or lighter tone of the same color."""


def ramp(name, value):
    low, high = DOUBTS[name]
    return float(np.clip((value - low) / (high - low), 0, 1))


def total(doubts):
    return 1 - math.prod(1 - v for v in doubts.values())


# ── Letters ───────────────────────────────────────────────────────────────────
def measure(image, place, others):
    """Ink, surface and every pixel of the Japanese letters around one reading, with the doubts they raise."""
    h = place.h
    x0, y0 = np.maximum(np.min(place.grown(h, h), 0).astype(int), 0)
    x1, y1 = np.max(place.grown(h, h), 0).astype(int) + 1
    x1, y1 = min(x1, 1920), min(y1, 1080)
    img = image[y0:y1, x0:x1].astype(float)
    cut = lambda dx, dy=None: place.mask((1920, 1080), dx, dx if dy is None else dy)[y0:y1, x0:x1]
    inside, near = cut(0), cut(0.06 * h)
    foreign = others[y0:y1, x0:x1]
    ring = cut(0.25 * h) & ~cut(0.02 * h) & ~foreign
    if ring.sum() < 50:
        ring = cut(0.25 * h) & ~cut(0.02 * h)
    surface = np.median(img[ring], 0)
    far = np.linalg.norm(img - surface, axis=2)
    limit = np.percentile(far[inside], 97)
    ink = np.median(img[inside & (far > 0.75 * limit)], 0)
    axis = ink - surface
    long = max(float(axis @ axis), 1.0)
    share = ((img - surface) @ axis) / long
    side = np.linalg.norm(img - surface - share[..., None] * axis, axis=2) / math.sqrt(long)
    drawn = (share > 0.4) & (side < 0.6)
    parts, count = ndimage.label(ndimage.binary_dilation(drawn, iterations=1))
    mine, stray, leak = np.zeros_like(near), 0.0, 0
    wide = cut(0.35 * h)
    for n, box in enumerate(ndimage.find_objects(parts), 1):
        part = (parts == n) & drawn
        high, broad = box[0].stop - box[0].start, box[1].stop - box[1].start
        hit = (part & inside).sum()
        if hit > 0.4 * part.sum() or (hit > 6 and max(high, broad) < 0.3 * h):
            mine |= part
            leak += (part & ~wide).sum()
        elif hit > max(6, 0.03 * part.sum()) and max(high, broad) < 1.6 * h:
            mine |= part
            stray = 1.0
        elif not (part & foreign).sum() > 0.3 * part.sum() and 0.3 * h < max(high, broad) < 1.5 * h and part.sum() > 0.02 * h * h:
            y, x = np.where(part)
            d = np.stack([x + x0, y + y0], 1) - place.center
            along, down = np.abs(d @ place.right).min() - place.w / 2, np.abs((d @ place.down).mean())
            same = np.linalg.norm(np.median(img[part], 0) - ink) < max(35, 0.4 * math.sqrt(long))
            if along < 0.7 * h and down < 0.55 * h and same:
                stray = max(stray, 1.0)
    leak = leak / max(1, mine.sum())
    near = near | spread(mine, 3)
    halo = int(np.clip(round(0.06 * h), 2, 6))
    depth = np.where(mine, np.linalg.norm(img - surface, axis=2), 0)
    seen = np.median(img[mine & (depth >= np.percentile(depth[mine], 60))], 0) if mine.sum() > 30 else ink
    ink = seen if np.linalg.norm(seen - surface) > np.linalg.norm(ink - surface) else ink
    odd, reach = 0.0, max(1.0, float(np.linalg.norm(ink - surface)))
    for n, box in enumerate(ndimage.find_objects(parts), 1):
        part = (parts == n) & mine
        if part.sum() > 0.03 * h * h and max(box[0].stop - box[0].start, box[1].stop - box[1].start) > 0.25 * h:
            own = np.median(img[part & (depth >= np.percentile(depth[part], 60))], 0)
            away = np.linalg.norm(own - ink)
            odd = max(odd, away / reach if away > 30 else 0.0)
    for _ in range(3):
        axis = ink - surface
        share = ((img - surface) * axis).sum(2) / np.maximum((axis * axis).sum(-1), 1)
        keep = ~(near & spread(near & (np.abs(share) > 0.12), halo)) & ~(foreign & ~near)
        surface = filled(img, keep)
    keep = ~(near & spread(near & (np.abs(share) > 0.12), halo))
    flat = np.median(surface[inside], 0)
    axis = ink - surface
    share = ((img - surface) * axis).sum(2) / np.maximum((axis * axis).sum(2), 1)
    side = np.linalg.norm(img - surface - share[..., None] * axis, axis=2) / np.maximum(np.linalg.norm(axis, axis=2), 1)
    away, reach = np.linalg.norm(img - surface, axis=2), np.linalg.norm(ink - flat)
    strong = near & (away > max(18, 0.2 * reach))
    colors = float((strong & (side * reach > max(20, 0.25 * reach))).sum() / max(1, strong.sum()))
    band = (cut(0.12 * h) | near) & keep & ~foreign
    smooth = filled(img, keep & ~foreign, (6, 24, 60))
    rest = np.linalg.norm(img - soften(smooth, 4), axis=2)
    pattern = float(np.percentile(rest[band], 60)) if band.sum() > 30 else 99.0
    edge = float(np.percentile(rest[band], 90)) if band.sum() > 30 else 99.0
    calm = soften(surface, 5)
    best = None
    for grow in (3, 5, 7):
        letters = spread(near & (np.abs(share) > 0.12), grow)
        letters = near & (letters | ndimage.binary_closing(letters, iterations=int(np.clip(0.12 * h, 1, 12))))
        veil = np.clip(soften(letters.astype(float), 1.3), 0, 1)[..., None]
        result = img * (1 - veil) + surface * veil
        left = float(np.percentile(np.abs(result - calm).max(2)[near], 99))
        if best is None or left < best[0] - 1.5:
            best = left, letters
    step = np.hypot(*np.gradient(np.clip(share, 0, 1)))
    steep = np.percentile(step[inside], 99.3)
    look = SimpleNamespace(box=(x0, y0, x1, y1), letters=best[1], clean=surface, surface=flat, ink=ink, paint=silnik.firm(ink, flat, LEAST), place=place, uneven=float(np.std(surface[best[1]], 0).max()) if best[1].any() else 0.0,
                           sigma=float(np.clip(1 / (math.sqrt(2 * math.pi) * max(steep, 1e-3)), 0.4, 6)), contrast=contrast(ink, flat), thick=float(2 * mine.sum() / max(1, (mine & ~ndimage.binary_erosion(mine)).sum()) / h))
    raw = {"litery poza odczytem": stray, "litery sklejone z obrazem": leak, "litery w kilku kolorach": colors, "jeden znak w innym kolorze": odd, "wzór pod literami": pattern, "krawędź pod literami": edge, "resztki po zakryciu": best[0] - pattern, "słaby kontrast": look.contrast}
    return look, raw


# ── Layout ────────────────────────────────────────────────────────────────────
def place_of(line):
    """Where a reading stands; a mark before or after its words, which the box of the line also holds, stays outside."""
    p = Place(line["points"])
    if not line["words"]:
        return p
    ends = np.concatenate([np.array(w[1]) for w in line["words"]]) @ p.right
    first, last = p.q @ p.right, p.q @ p.right
    before, after = ends.min() - first.min(), last.max() - ends.max()
    a = p.right * (before - 0.1 * p.h) if before > 0.45 * p.h else 0 * p.right
    b = p.right * (after - 0.1 * p.h) if after > 0.45 * p.h else 0 * p.right
    return Place([p.q[0] + a, p.q[1] - b, p.q[2] - b, p.q[3] + a])


def rows_of(places):
    """Readings joined into rows down the slope; None when they do not form one plain column of text."""
    angles = [p.angle for p in places]
    if max(angles) - min(angles) > 6:
        return None
    down = places[int(np.argmax([p.w for p in places]))].down
    rows = []
    for p in sorted(places, key=lambda p: p.center @ down):
        if rows and abs((p.center - rows[-1][-1].center) @ down) < 0.5 * min(p.h, rows[-1][-1].h):
            rows[-1].append(p)
        else:
            rows.append([p])
    out = []
    for row in rows:
        if len(row) > 1:
            right = row[0].right
            row.sort(key=lambda p: p.center @ right)
            if any((b.q @ right).min() - (a.q @ right).max() > 1.2 * max(a.h, b.h) for a, b in zip(row, row[1:])):
                return None
        out.append(around(row))
    return out


def around(places):
    """The smallest sloped rectangle that holds all places."""
    if len(places) == 1:
        return places[0]
    lead = max(places, key=lambda p: p.w)
    points = np.concatenate([p.q for p in places])
    a, d = points @ lead.right, points @ lead.down
    corner = lambda u, v: u * lead.right + v * lead.down
    return Place([corner(a.min(), d.min()), corner(a.max(), d.min()), corner(a.max(), d.max()), corner(a.min(), d.max())])


def width_of(text, face):
    """Width of a line for capitals one pixel high."""
    _, file, _, number = silnik.FACES[face]
    pen = ImageFont.truetype(silnik.font_file(file), 200, index=number)
    return pen.getlength(text) / (metrics(file, number)[2] * 200 / metrics_em(file, number))


def wrapped(text, count, face):
    """The text in the given number of lines, as even as the words allow."""
    words = text.split(" ")
    if count > len(words):
        return None
    sizes = {}
    def best(a, k):
        if k == 1:
            line = " ".join(words[a:])
            return width_of(line, face), [line]
        if (a, k) not in sizes:
            tries = []
            for b in range(a + 1, len(words) - k + 2):
                line = " ".join(words[a:b])
                rest = best(b, k - 1)
                tries.append((max(width_of(line, face), rest[0]), [line, *rest[1]]))
            sizes[a, k] = min(tries, key=lambda t: t[0])
        return sizes[a, k]
    return best(0, count)


def bump(image, layout, look, covered, blocked):
    """Share of the ground under the new text that is a part of the picture and not the plain surface."""
    x0, y0, x1, y1 = stol.box_of(Place(region(layout).grown(0.2 * layout.cap, 0)).mask((1920, 1080)))
    zone = Place(region(layout).grown(0.2 * layout.cap, 0)).mask((1920, 1080))[y0:y1, x0:x1]
    other = (np.abs(image[y0:y1, x0:x1].astype(float) - look.surface).max(2) > 30) & ~covered[y0:y1, x0:x1] | blocked[y0:y1, x0:x1] & ~covered[y0:y1, x0:x1]
    return float((other & zone).sum() / max(1, zone.sum()))


def room(image, place, look, blocked, most):
    """How far the plain surface goes on to the left and to the right of a place, in pixels."""
    out = []
    for sign in (-1, 1):
        reach, step = 0, max(2, round(place.h * 0.08))
        while reach < most:
            middle = place.center + place.right * sign * (place.w / 2 + reach + step / 2 + place.h * 0.06)
            across, down = np.meshgrid(np.linspace(-step / 2, step / 2, 4), np.linspace(-place.h * 0.42, place.h * 0.42, 24))
            p = middle + across[..., None] * place.right + down[..., None] * place.down
            x, y = p[..., 0].round().astype(int), p[..., 1].round().astype(int)
            if x.min() < 12 or y.min() < 4 or x.max() > 1907 or y.max() > 1075 or blocked[y, x].any():
                break
            if (np.abs(image[y, x].astype(float) - look.surface).max(2) > 22).mean() > 0.03:
                break
            reach += step
        out.append(max(0, reach - place.h * 0.45))
    return out


def seam(after, look):
    """How much the cover shows on the new picture: its edge against the picture around, and the stains inside of it."""
    x0, y0, x1, y1 = look.box
    a = after[y0:y1, x0:x1].astype(float)
    axis = look.paint - look.clean
    share = ((a - look.clean) * axis).sum(2) / np.maximum((axis * axis).sum(2), 1)
    text = spread(share > 0.15, 4)
    inside, outside = look.letters & ~text, ~look.letters & ~text & spread(look.letters, 8)
    if inside.sum() < 60:
        return 0.0
    mean = lambda m, s: (soften(a * m[..., None], s) / np.maximum(soften(m.astype(float), s), 1e-6)[..., None], soften(m.astype(float), s))
    (within, w), (around_, v) = mean(inside, 2.5), mean(outside, 2.5)
    rim = (w > 0.2) & (v > 0.2)
    step = float(np.percentile(np.abs(within - around_).max(2)[rim], 85)) if rim.sum() > 30 else 0.0
    broad, _ = mean(inside, 9)
    fine, _ = mean(inside, 1.5)
    return max(step, float(np.percentile(np.abs(fine - broad).max(2)[inside], 95)))


def fitted(image, rows, look, blocked, text, face, leftward, covered):
    """The largest layout that stays on the plain surface; a tighter one is tried when the text runs into the picture."""
    tries = [laid(image, rows, look, blocked, text, face, leftward, part) for part in (1.0, 0.94, 0.85, 0.76)]
    for v in tries:
        v.bump = bump(image, v, look, covered, blocked)
    return next((v for v in tries if v.bump <= DOUBTS["napis wchodzi na rysunek"][0]), min(tries, key=lambda v: v.bump))


def laid(image, rows, look, blocked, text, face, leftward, part):
    """The largest layout of the text in the place of the rows: lines, capitals, middle, side of the text."""
    block = around(rows)
    tall = float(np.median([p.h for p in rows]))
    wish = 0.56 * tall
    left, right = room(image, block, look, blocked, 1.2 * block.w) if part == 1.0 else (0.0, 0.0)
    limit = block.w * (1.02 if part == 1.0 else part)
    tries = []
    for count in range(1, len(rows) + 2):
        found = wrapped(text, count, face)
        if not found:
            break
        wide, lines = found
        high = (block.h if len(rows) > 1 else 1.0 * tall) * part
        cap = min(wish, high * 0.86 / (1 + 1.5 * (count - 1)) if count > 1 else wish)
        need = wide * cap
        if need > limit:
            cap = min(cap, (limit + left + right) / wide)
            need = wide * cap
        tries.append((cap, -count, lines, need))
    cap, _, lines, need = max(tries, key=lambda t: (round(t[0] / wish, 1), t[1]))
    if leftward and max(left, right) < 1.15 * block.w and abs(left - right) < 0.35 * max(left, right):
        leftward = False
    slack = need - block.w
    if leftward:
        shift = slack / 2 if slack < right else right - slack / 2
    elif slack <= 0:
        shift = 0.0
    else:
        shift = float(np.clip(0, slack / 2 - left, right - slack / 2)) if left + right >= slack else 0.0
    middle = block.center + block.right * shift
    return SimpleNamespace(lines=lines, cap=cap, middle=middle, width=need, block=block, high=cap * (1 + 1.5 * (len(lines) - 1)) * 1.35)


def region(layout):
    p = layout.block
    r, d = p.right * layout.width / 2, p.down * layout.high / 2
    return Place([layout.middle - r - d, layout.middle + r - d, layout.middle + r + d, layout.middle - r + d])


# ── Today ─────────────────────────────────────────────────────────────────────
LAYOUT: Final = re.compile(r"\\(?:pos|move|org|i?clip)\([^)]*\)|\\an?\d+|\\fr[xyz]?-?[\d.]+|\\fa[xy]-?[\d.]+|\\t\([^)]*(?:\([^)]*\)[^)]*)*\)|\\k[fo]?\d+|\\q\d")
"""Tags that place, turn or time the text of an event."""


def capitals(name, t, signs):
    """Height of a capital letter of every sign today, in pixels of a 1080p picture."""
    subs = stol.bare(name)
    px, py = (int(subs.info.get(k, v)) for k, v in (("PlayResX", 640), ("PlayResY", 360)))
    out = []
    for first in range(0, len(signs), 24):
        chunk = signs[first:first + 24]
        subs.events = []
        for n, g in enumerate(chunk):
            e = copy.copy(stol.events_of(name)[g["now"][0]])
            tags = "".join(re.findall(r"^(?:\{[^}]*\})+", e.text))
            tags = LAYOUT.sub("", stol.BARE.sub("", tags))
            e.text = f"{{\\an5\\pos({(n % 6 + 0.5) * px / 6},{(n // 6 + 0.5) * py / 4})\\bord0\\shad0\\blur0\\alpha&H00&\\1c&HFFFFFF&}}{tags}H"
            e.layer = 0
            subs.events.append(e)
        a = stol.draw(name, t, subs).max(2) > 110
        for n in range(len(chunk)):
            x, y = n % 6 * 320, n // 6 * 270
            box = stol.box_of(a[y:y + 270, x:x + 320])
            out.append(box[3] - box[1] if box else 0)
    return out


def background(name, start, end, mine, wide=640):
    """Pixels of every subtitle that is not one of the given events, through the whole time, in small frames."""
    subs = stol.bare(name)
    subs.events = [copy.copy(e) for i, e in enumerate(stol.events_of(name)) if i not in mine and e.start < end * 1000 and e.end > start * 1000]
    count = max(1, min(40, math.ceil((end - start) * 4)))
    if not subs.events:
        return np.zeros((count, wide * 9 // 16, wide), bool)
    a = stol.draw(name, start + 0.02, subs, wide, count, count / max(0.25, end - start))
    a = a if a.ndim == 4 else a[None]
    return ndimage.binary_dilation(a.max(3) > 60, np.ones((1, 3, 3)))


def drawings(name, t):
    """Shapes drawn by the typesetter at the moment."""
    subs = stol.bare(name)
    subs.events = [copy.copy(e) for e in stol.events_of(name) if e.start <= t * 1000 < e.end and re.search(r"\\p[1-9]", e.text)]
    if not subs.events:
        return np.zeros((1080, 1920), bool)
    for e in subs.events:
        e.text = "{\\alpha&H00&\\1c&HFFFFFF&}" + re.sub(r"\\1?c&H[0-9A-Fa-f]+&?|\\1?a(?:lpha)?&H[0-9A-Fa-f]+&?|\\fade?\([^)]*\)", "", e.text)
    return stol.draw(name, t, subs).max(2) > 60


def standing(name, t, box, start, end):
    """The span around the moment in which the pixels of the box do not change."""
    x0, y0, x1, y1 = box
    w, h = (x1 - x0) // 2 * 2, (y1 - y0) // 2 * 2
    base = np.asarray(stol.baza.frame(name, t).crop((x0, y0, x0 + w, y0 + h)), int)
    raw = stol.subprocess.run([stol.baza.FFMPEG, "-loglevel", "error", "-ss", f"{max(0, start):.3f}", "-t", f"{end - start:.3f}", "-i", stol.baza.film(name), "-vf", f"scale=1920:-2:flags=lanczos,crop={w}:{h}:{x0}:{y0}", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)
    same = [(np.abs(f.astype(int) - base).max(2) > 26).mean() < 0.012 for f in frames]
    if not any(same):
        return None
    at = min(range(len(same)), key=lambda n: (not same[n], abs(start + n / stol.FPS - t)))
    a = b = at
    while a > 0 and same[a - 1]:
        a -= 1
    while b + 1 < len(same) and same[b + 1]:
        b += 1
    began = math.ceil(max(0, start) * stol.FPS - 0.02) / stol.FPS
    return began + a / stol.FPS, began + (b + 1) / stol.FPS, began + len(same) / stol.FPS


# ── Scenes ────────────────────────────────────────────────────────────────────
def lines_of(name, g):
    raw = stol.events_of(name)[g["now"][0]].text
    lines = [" ".join(v.replace("\\h", " ").split()) for v in re.split(r"\\[Nn]", re.sub(r"\{[^}]*\}", "", raw))]
    return [bound(v) for v in lines if v]


def bound(text):
    """The text with the groups of a number and a word of one letter tied to what follows."""
    text = re.sub(r"(?<=\d)[ \u00a0](?=\d{3}(?!\d))", "\u00a0", text)
    text = re.sub(r"(?<!\S)(\d{1,3}\.) (?=\S)", "\\1\u00a0", text)
    text = re.sub(r"(?<=\S) ([–—-])(?= )", "\u00a0\\1", text)
    text = re.sub(r" (\d{1,3})(?=$|[.,:;!?])", "\u00a0\\1", text)
    return re.sub(r"(?<![^\W_])([aiouwzAIOUWZ]) (?=\w)", "\\1\u00a0", text)


SYMBOLS: Final = set("<>＜＞‹›«»×✕✖✗○◯●◎◉←→↑↓⇒⇐▶◀▷◁▲▼△▽★☆♥♡❤♪♫■□◆◇✓✔")
"""Marks that stand alone on a screen and are not words."""


ARROWS = {"く", "へ", "ヘ", "ー", "一", "ロ", "口", "人", "入"}
"""Letters that the reader sees in arrows, lines and frames of a screen when they stand alone."""


def numbers(text):
    """Numbers of a text without the marks and spaces between their digits."""
    return set(re.findall(r"\d+", re.sub(r"(?<=\d)[.,\s](?=\d)", "", text)))


def plain(text):
    return "".join(c for c in (text or "") if c.isalnum())


def face_of(name, g, readings, thick):
    e = stol.events_of(name)[g["now"][0]]
    fonts = re.findall(r"\\fn([^\\}]+)", e.text)
    font = fonts[0] if fonts else stol.subs_of(name).styles[e.style].fontname
    if "Comic" in font or np.median([r.get("hand", 0) for r in readings]) > 0.7:
        return "print" if thick < 0.13 else "printb"
    if "Times" in font or "Georgia" in font:
        return "palab"
    return "ui" if thick < 0.105 else "uisemi" if thick < 0.14 else "uib"


def judge(scene, lines):
    """Decide about every sign of a scene: each gets doubts, a reason and, when it is possible, a plan."""
    name, t, signs = scene["film"], scene["t"], scene["signs"]
    image = np.asarray(stol.baza.frame(name, t))
    places = [place_of(r) for r in lines]
    spots = [p.mask((1920, 1080), 0.05 * p.h, 0.05 * p.h) for p in places]
    letters = stol.masks(name, t, signs)
    shapes, caps = drawings(name, t), capitals(name, t, signs)
    owners = {}
    for n, g in enumerate(signs):
        for k in (g.get("answer") or {}).get("frames") or []:
            owners.setdefault(k, []).append(n)
    out = []
    for n, g in enumerate(signs):
        d = dict(sign=n, doubts={}, why=None, plan=None)
        out.append(d)
        a = g.get("answer")
        if not a or not a["frames"] or any(k >= len(lines) for k in a["frames"]):
            d["why"] = "brak pary"
            continue
        if a["match"] != "exact":
            d["why"] = "para niepełna"
            continue
        if any(len(owners[k]) > 1 for k in a["frames"]):
            d["why"] = "dwa szyldy na jeden tekst"
            continue
        if shapes.any() and letters[n].any() and shapes[letters[n]].mean() > 0.3:
            d["why"] = "szyld ma własną tabliczkę"
            continue
        ours = d["ours"] = [places[k] for k in a["frames"]]
        if any(p.h > 1.3 * p.w for p in ours):
            d["why"] = "pismo pionowe"
            continue
        rows = rows_of(ours)
        if not rows:
            d["why"] = "tekst w kilku kolumnach"
            continue
        seen, told = plain("".join(lines[k]["text"] for k in a["frames"])), plain(a["ja"])
        match = SequenceMatcher(None, seen, told, autojunk=False).ratio()
        gap = abs(len(seen) - len(told)) / max(1, len(seen), len(told))
        extra = any(sum(c in told for c in plain(lines[k]["text"])) < 0.34 * len(plain(lines[k]["text"])) for k in a["frames"])
        d["doubts"]["odczyt inny niż na obrazie"] = 1.0 if extra else ramp("odczyt inny niż na obrazie", max(gap * 1.6, 1 - match - 0.15))
        signs_read = {c for c in "".join(lines[k]["text"] for k in a["frames"]) if c in SYMBOLS}
        arrow = len(a["frames"]) > 1 and any(plain(lines[k]["text"]) in ARROWS for k in a["frames"])
        d["doubts"]["znak rysunku przy tekście"] = float(arrow or bool(signs_read - set(g["pl"] + g["src"])))
        d["doubts"]["liczba, której szyld nie ma"] = float(bool(numbers("".join(lines[k]["text"] + " " for k in a["frames"])) - numbers(g["pl"] + " " + g["src"])))
        others = np.zeros((1080, 1920), bool)
        for k, s in enumerate(spots):
            if k not in a["frames"]:
                others |= s
        text = lines_of(name, g)
        siblings = [p.mask((1920, 1080), 0.05 * p.h, 0.02 * p.h) for p in rows]
        looks, raws = zip(*(measure(image, p, others | (np.logical_or.reduce([m for q, m in zip(rows, siblings) if q is not p]) if len(rows) > 1 else False)) for p in rows))
        worst = {key: (min if key == "słaby kontrast" else max)(r[key] for r in raws) for key in raws[0]}
        for key, value in worst.items():
            d["doubts"][key] = ramp(key, value)
        d["raw"] = {k: round(float(v), 2) for k, v in worst.items()}
        covered = np.zeros((1080, 1920), bool)
        for v in looks:
            x0, y0, x1, y1 = v.box
            covered[y0:y1, x0:x1] |= v.letters
        if shapes[covered].mean() > 0.15:
            d["why"] = "typesetter już zakrył japoński"
            continue
        blocked = others.copy()
        for m, mask in enumerate(letters):
            if m != n:
                blocked |= mask
        blocked |= shapes
        face = face_of(name, g, [lines[k] for k in a["frames"]], float(np.median([v.thick for v in looks])))
        uneven = max(p.h for p in rows) / min(p.h for p in rows)
        same_edge = [p for k, p in enumerate(places) if k not in a["frames"] or len(rows) > 1]
        first = rows[0]
        leftward = any(abs((p.q[0] - first.q[0]) @ first.right) < 0.25 * first.h and abs((p.center - first.center) @ first.right) > 0.5 * first.h and 0 < abs((p.center - first.center) @ first.down) < 6 * first.h for p in same_edge)
        if len(rows) > 1 and len(text) == len(rows):
            layouts = [fitted(image, [p], v, blocked, line, face, leftward, covered) for p, v, line in zip(rows, looks, text)]
            if uneven < DOUBTS["wiersze różnej wielkości"][0]:
                least = min(v.cap for v in layouts)
                for v, line in zip(layouts, text):
                    v.width, v.cap = v.width * least / v.cap, least
            along = layouts[0].block.right
            edges, middles = [p.q[0] @ along for p in rows], [p.center @ along for p in rows]
            ours = [v.middle @ along - v.width / 2 for v in layouts] if max(edges) - min(edges) <= max(middles) - min(middles) else [v.middle @ along for v in layouts]
            for v, a in zip(layouts, ours):
                v.middle = v.middle + along * (float(np.mean(ours)) - a)
        else:
            d["doubts"]["wiersze różnej wielkości"] = ramp("wiersze różnej wielkości", uneven)
            layouts = [fitted(image, rows, looks[0], blocked, " ".join(text), face, leftward, covered)]
        d["raw"]["bump"] = round(max(v.bump for v in layouts), 3)
        d["doubts"]["napis wchodzi na rysunek"] = ramp("napis wchodzi na rysunek", d["raw"]["bump"])
        cap = min(v.cap for v in layouts)
        d["raw"].update(cap=round(cap, 1), today=caps[n], angle=round(rows[0].angle, 1), thick=round(float(np.median([v.thick for v in looks])), 3))
        d["doubts"]["litery z samego konturu"] = ramp("litery z samego konturu", min(v.thick for v in looks))
        d["doubts"]["dużo szerszy niż japoński"] = ramp("dużo szerszy niż japoński", max(v.width / v.block.w for v in layouts))
        d["doubts"]["mniejszy niż dziś"] = ramp("mniejszy niż dziś", cap / max(1, caps[n]))
        d["doubts"]["drobny napis"] = ramp("drobny napis", cap)
        d["plan"] = dict(looks=looks, layouts=layouts, face=face, covered=covered, text=text)
        if total(d["doubts"]) >= LIMIT:
            d["why"] = max(d["doubts"], key=d["doubts"].get)
    clashes(scene, out, letters)
    movement(scene, out)
    lists(out)
    return out


def lists(out):
    """Refuse a row of a list or a table when most rows beside it keep today's look, because a half changed list looks broken."""
    boxes = {d["sign"]: around(d["ours"]) for d in out if d.get("ours")}
    size = {d["sign"]: float(np.median([p.h for p in d["ours"]])) for d in out if d.get("ours")}
    changed = True
    while changed:
        changed = False
        for d in out:
            if d["why"]:
                continue
            p, h, mates = boxes[d["sign"]], size[d["sign"]], []
            for e in out:
                if e is d or not e.get("ours"):
                    continue
                q, k = boxes[e["sign"]], size[e["sign"]]
                off = q.center - p.center
                across, down = abs(off @ p.right), abs(off @ p.down)
                near = down < 3.2 * h + (p.h - h + q.h - k) / 2 and across < (p.w + q.w) / 2 or down < 0.6 * h and across - (p.w + q.w) / 2 < 5 * h
                if near and max(h, k) < 1.4 * min(h, k) and abs(p.angle - q.angle) < 4:
                    mates.append(e)
            share = sum(bool(e["why"]) for e in mates) / len(mates) if mates else 0.0
            d["doubts"]["lista zmieniona tylko w części"] = ramp("lista zmieniona tylko w części", share) * min(1.0, len(mates) / 2)
            if total(d["doubts"]) >= LIMIT:
                d["why"], changed = "lista zmieniona tylko w części", True


def clashes(scene, out, letters):
    """Refuse a sign whose new place holds another subtitle; repeat, because a refused neighbor comes back to its place."""
    name, signs = scene["film"], scene["signs"]
    alive = [d for d in out if not d["why"]]
    if not alive:
        return
    mine = {i for g in signs for i in g["events"]}
    start, end = min(signs[d["sign"]]["start"] for d in alive), max(signs[d["sign"]]["end"] for d in alive)
    small = lambda m: m[1::3, 1::3]
    for d in alive:
        g = signs[d["sign"]]
        rest = background(name, g["start"], g["end"], mine)
        fresh = np.zeros((1080, 1920), bool)
        for v in d["plan"]["layouts"]:
            fresh |= region(v).mask((1920, 1080))
        d["fresh"] = fresh
        spot, now = small(fresh), small(ndimage.binary_dilation(letters[d["sign"]], iterations=3))
        then = float(rest[:, spot].mean()) if spot.any() else 0.0
        today = float(rest[:, now].mean()) if now.any() else 0.0
        d["doubts"]["inny napis w tym miejscu"] = ramp("inny napis w tym miejscu", then - today)
        d["raw"]["clash"] = round(then - today, 3)
        if total(d["doubts"]) >= LIMIT:
            d["why"] = "inny napis w tym miejscu"
    changed = True
    while changed:
        changed = False
        for d in out:
            if d["why"]:
                continue
            for e in out:
                if e is d:
                    continue
                other = letters[e["sign"]] if e["why"] else e["fresh"]
                if (other & (d["fresh"] | spread(d["plan"]["covered"], 2))).sum() > 12:
                    d["why"], changed = "sąsiedni szyld w tym miejscu", True
                    break


def movement(scene, out):
    """Refuse a sign whose Japanese text moves, and keep the new look inside the time in which the text stands."""
    for d in out:
        if d["why"]:
            continue
        g = scene["signs"][d["sign"]]
        m = spread(d["plan"]["covered"], 3) | d["fresh"]
        span = standing(scene["film"], scene["t"], stol.box_of(m), g["start"], g["end"])
        if span is None:
            d["why"] = "obraz się rusza"
            continue
        a, b, last = span
        long = g["end"] - g["start"]
        before, after = a - g["start"], max(0.0, last - b)
        lost = (max(0, before - 0.09) + max(0, after - 0.09)) / long
        d["doubts"]["obraz się rusza"] = ramp("obraz się rusza", lost)
        d["raw"]["lost"] = round(lost, 3)
        d["span"] = (g["start"] if before < 0.02 else a + 1 / stol.FPS, g["end"] if after < 0.06 else b - 2 / stol.FPS)
        if total(d["doubts"]) >= LIMIT:
            d["why"] = "obraz się rusza"


# ── Writing ───────────────────────────────────────────────────────────────────
def written(scene, decisions, only=None):
    """Today's file with the accepted signs in their new places, and the cost of every one of them."""
    s = Script(scene["film"])
    for e in s.subs.events:
        e.layer += 100
    cost = {}
    for d in decisions:
        if d["why"] or (only is not None and d["sign"] not in only):
            continue
        cost[d["sign"]] = put(s, scene["signs"][d["sign"]], d)
    return s, cost


def erase(s, like, look, cell=4, layer=50):
    """Cover the letters with the surface: every brighter tone lies on the darker one, so no seam opens between two tones."""
    x0, y0, x1, y1 = look.box
    h, w = (y1 - y0) // cell, (x1 - x0) // cell
    m = look.letters[:h * cell, :w * cell].reshape(h, cell, w, cell).any((1, 3))
    color = look.clean[:h * cell, :w * cell].reshape(h, cell, w, cell, 3).mean((1, 3))
    points = color[m]
    tones = 1 if look.uneven <= 1.2 else int(np.clip(round(np.ptp(points @ [0.3, 0.59, 0.11]) / 2.5), 2, 24))
    number = np.zeros(len(points), int)
    if tones > 1:
        number = np.asarray(Image.fromarray(np.clip(points, 0, 255).astype(np.uint8)[None]).quantize(tones, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE))[0]
    means = sorted((points[number == n].mean(0) for n in np.unique(number)), key=lambda c: c @ [0.3, 0.59, 0.11])
    rank = np.argmin(np.linalg.norm(points[:, None] - np.array(means)[None], axis=2), axis=1)
    grid = np.full(m.shape, -1)
    grid[m] = rank
    head = f"{{\\an7\\pos(0,0)\\bord0\\shad0\\fscx{100 * s.kx:.4f}\\fscy{100 * s.ky:.4f}{s.blur(1.3)}"
    for n, tone in enumerate(means):
        s.add(like, head + f"\\1c{silnik.ass(tone)}\\p1}}" + s.rects(grid >= n, cell, x0, y0), layer)


def put(s, g, d):
    """Write one accepted sign into the script; returns the number of events and their size in bytes."""
    before = len(s.subs.events)
    for i in g["events"]:
        s.rows[i].type = "Comment"
    like, plan = g["now"][0], d["plan"]
    for look in plan["looks"]:
        erase(s, like, look)
    slant = re.search(r"\\fax(-?[\d.]+)", s.rows[like].text)
    looks = plan["looks"] if len(plan["layouts"]) == len(plan["looks"]) else [plan["looks"][0]] * len(plan["layouts"])
    for v, look in zip(plan["layouts"], looks):
        s.write(like, "\n".join(v.lines).replace("\u00a0", " "), plan["face"], v.middle, v.cap, look.paint, v.block.angle, min(look.sigma, 2.2, 0.07 * v.cap), gap=1.5, extra=f"\\fax{slant[1]}" if slant else "")
    fresh = s.subs.events[before:]
    for e in fresh:
        e.start, e.end = round(d["span"][0] * 1000), round(d["span"][1] * 1000)
    return len(fresh), sum(len(e.text) + 60 for e in fresh)
