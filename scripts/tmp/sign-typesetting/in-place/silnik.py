"""Measure a Japanese text on a frame and write ASS events that look like a part of the picture."""
from typing import Final
import os
import copy
import math
import re

import baza
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from fontTools.ttLib import TTCollection, TTFont
from scipy.ndimage import uniform_filter1d

BLUR = 0.8493
"""libass draws \\blurN as a Gaussian of N * 0.8493 script pixels."""

FACES: Final = {
    "offi": ("ITC Officina Sans Std PL Book", "ITC Officina Sans Std PL - Bold.ttf", 1, 0),
    "print": ("Segoe Print", "segoepr.ttf", 0, 0), "printb": ("Segoe Print", "segoeprb.ttf", 1, 0),
    "ink": ("Ink Free", "Inkfree.ttf", 0, 0), "script": ("Segoe Script", "segoesc.ttf", 0, 0), "mistral": ("Mistral", "MISTRAL.TTF", 0, 0),
    "comic": ("Comic Sans MS", "comic.ttf", 0, 0), "comicb": ("Comic Sans MS", "comicbd.ttf", 1, 0),
    "ui": ("IBM Plex Sans", "IBMPlexSans-Regular.ttf", 0, 0), "uisemi": ("IBM Plex Sans SmBld", "IBMPlexSans-SemiBold.ttf", 0, 0), "uib": ("IBM Plex Sans", "IBMPlexSans-Bold.ttf", 1, 0),
    "yu": ("Yu Gothic UI", "YuGothM.ttc", 0, 1), "scriptb": ("Segoe Script", "segoescb.ttf", 1, 0), "nunito": ("Nunito", "nunito-bold.ttf", 1, 0),
    "times": ("Times New Roman", "times.ttf", 0, 0), "timesb": ("Times New Roman", "timesbd.ttf", 1, 0),
    "palab": ("Palatino Linotype", "palab.ttf", 1, 0), "antb": ("Book Antiqua", "ANTQUAB.TTF", 1, 0), "censb": ("Century Schoolbook", "SCHLBKB.TTF", 1, 0),
    "bookb": ("Bookman Old Style", "BOOKOSB.TTF", 1, 0), "cambb": ("Cambria", "cambriab.ttf", 1, 0), "georgiab": ("Georgia", "georgiab.ttf", 1, 0),
    "gothicb": ("Century Gothic", "GOTHICB.TTF", 1, 0), "trebb": ("Trebuchet MS", "trebucbd.ttf", 1, 0), "arial": ("Arial", "arial.ttf", 0, 0), "arialb": ("Arial", "arialbd.ttf", 1, 0),
    "frank": ("Franklin Gothic Medium", "framd.ttf", 0, 0), "corsiva": ("Monotype Corsiva", "MTCORSVA.TTF", 0, 0), "bubble": ("Bubble Sans", "Bubble Sans 1.01.otf", 0, 0),
}
"""Typefaces by short name: family, file, bold and index."""


# ── Colors ────────────────────────────────────────────────────────────────────
def ass(color):
    r, g, b = (int(round(float(np.clip(v, 0, 255)))) for v in color)
    return f"&H{b:02X}{g:02X}{r:02X}&"


def unshifted(value):
    """The color to write in a TV.601 file so that a player shows the given one on a BT.709 film."""
    b, g, r = (int(value[k : k + 2], 16) for k in (0, 2, 4))
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    cb, cr = (b - y) / 1.8556, (r - y) / 1.5748
    out = (y + 1.772 * cb, y - 0.344136 * cb - 0.714136 * cr, y + 1.402 * cr)
    return "".join(f"{min(255, max(0, round(v))):02X}" for v in out)


def luminance(color):
    c = np.asarray(color, float) / 255
    c = np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return float(c @ [0.2126, 0.7152, 0.0722])


def contrast(a, b):
    x, y = sorted((luminance(a), luminance(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def firm(ink, surface, least):
    """The ink moved toward black or white, in its own hue, only as far as the wanted contrast needs."""
    ink, end = np.asarray(ink, float), 0.0 if luminance(ink) < luminance(surface) else 255.0
    for step in range(0, 95, 3):
        moved = ink * (1 - step / 100) + end * step / 100
        if contrast(moved, surface) >= least:
            return moved
    return moved


# ── Places ────────────────────────────────────────────────────────────────────
class Place:
    """The four corners of a text on a 1920x1080 frame: left top, right top, right bottom, left bottom."""

    def __init__(self, points):
        self.q = np.array(points, float)
        across, down = (self.q[1] + self.q[2] - self.q[0] - self.q[3]) / 2, (self.q[3] + self.q[2] - self.q[0] - self.q[1]) / 2
        self.w, self.h = float(np.hypot(*across)), float(np.hypot(*down))
        self.center = self.q.mean(0)
        self.angle = -math.degrees(math.atan2(across[1], across[0]))
        self.right, self.down = across / self.w, down / self.h

    def grown(self, dx, dy):
        r, d = self.right * dx, self.down * dy
        return [tuple(p) for p in (self.q[0] - r - d, self.q[1] + r - d, self.q[2] + r + d, self.q[3] - r + d)]

    def mask(self, size, dx=0, dy=0):
        m = Image.new("L", size, 0)
        ImageDraw.Draw(m).polygon(self.grown(dx, dy), fill=255)
        return np.asarray(m) > 0


def spread(mask, pixels):
    return np.asarray(Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(2 * pixels + 1))) > 0


def soften(a, sigma):
    """Near Gaussian blur of a float array: three running means along both axes."""
    r = max(1, round(math.sqrt(4 * sigma * sigma + 1) / 2 - 0.5))
    a = np.asarray(a, np.float32)
    for _ in range(3):
        for axis in (0, 1):
            a = uniform_filter1d(a, 2 * r + 1, axis, mode="nearest")
    return a


def filled(img, keep, sigmas=(3, 8, 24, 60)):
    """The picture with the not kept pixels painted from their neighbors, near ones first."""
    out, known = img * keep[..., None], keep.astype(float)
    result, done = np.where(keep[..., None], img, 0.0), keep.copy()
    for s in sigmas:
        weight = soften(known, s)
        paint = soften(out, s) / np.maximum(weight, 1e-6)[..., None]
        fresh = ~done & (weight > 0.12)
        result[fresh], done = paint[fresh], done | fresh
    return result


class Look:
    """What the Japanese text looks like: ink, surface, softness, the pixels of the letters and the surface without them."""

    def __init__(self, picture, place, margin=0.16, ink=None, reach=0.14, grow=3, both=False):
        self.place = place
        x0, y0 = np.maximum(np.min(place.grown(place.h * 0.5, place.h * 0.5), 0).astype(int), 0)
        x1, y1 = np.max(place.grown(place.h * 0.5, place.h * 0.5), 0).astype(int) + 1
        x1, y1 = min(x1, picture.width), min(y1, picture.height)
        self.box = (x0, y0, x1, y1)
        img = np.asarray(picture.crop(self.box), float)
        near = place.mask(picture.size, place.h * margin, place.h * margin)[y0:y1, x0:x1]
        inside = place.mask(picture.size)[y0:y1, x0:x1]
        ring = near & ~place.mask(picture.size, -place.h * 0.02, -place.h * 0.02)[y0:y1, x0:x1]
        surface = np.median(img[ring], 0)
        far = np.linalg.norm(img - surface, axis=2)
        if ink is None:
            limit = np.percentile(far[inside], 97)
            ink = np.median(img[inside & (far > 0.75 * limit)], 0)
        self.ink = np.asarray(ink, float)
        for _ in range(3):
            axis = self.ink - surface
            share = ((img - surface) @ axis) / (axis @ axis)
            keep = ~(near & spread(near & (np.abs(share) > reach), 2))
            local = filled(img, keep)
            surface = local
            axis = self.ink - surface
            share = ((img - surface) * axis).sum(2) / np.maximum((axis * axis).sum(2), 1)
            surface = np.median(local[inside], 0)
        self.letters = near & spread(near & ((np.abs(share) if both else share) > reach), grow)
        self.clean = local
        self.surface = surface
        self.uneven = float(np.std(local[self.letters], 0).max()) if self.letters.any() else 0.0
        step = np.hypot(*np.gradient(np.clip(share, 0, 1)))
        steep = np.percentile(step[inside], 99.3)
        self.sigma = float(np.clip(1 / (math.sqrt(2 * math.pi) * max(steep, 1e-3)), 0.4, 6))
        self.contrast = contrast(self.ink, self.surface)

    def __str__(self):
        return f"tusz {ass(self.ink)} tlo {ass(self.surface)} kontrast {self.contrast:.1f} rozmycie {self.sigma:.2f}px nierownosc {self.uneven:.1f} kat {self.place.angle:.1f} wys {self.place.h:.0f} szer {self.place.w:.0f}"


# ── Events ────────────────────────────────────────────────────────────────────
class Script:
    """A copy of today's file in which one sign gets a new look."""

    def __init__(self, name):
        self.name, self.subs = name, baza.today(name)
        self.rows = baza.spoken_free(self.subs)
        self.px, self.py = (int(self.subs.info.get(k, v)) for k, v in (("PlayResX", 640), ("PlayResY", 360)))
        self.kx, self.ky = self.px / 1920, self.py / 1080

    def row(self, i):
        return self.rows[i]

    def hide(self, *numbers):
        self.hidden = numbers
        for i in numbers:
            self.rows[i].type = "Comment"

    def since(self, moment):
        """Start the new look at the moment given in seconds and leave today's sign before it."""
        if moment is None:
            return
        ms = round(moment * 1000)
        for i in self.hidden:
            if self.rows[i].start < ms:
                self.rows[i].type, self.rows[i].end = "Dialogue", ms
        for e in self.subs.events:
            if e.style == "Czysty":
                e.start = max(e.start, ms)

    def save(self, path):
        """Write the file for a player: the colors are turned back so that mpv shows exactly the measured ones."""
        subs = copy.deepcopy(self.subs)
        if subs.info.get("YCbCr Matrix") == "TV.601":
            for e in subs.events:
                if e.style == "Czysty":
                    e.text = re.sub(r"(\\\d?c&H)([0-9A-Fa-f]{6})", lambda m: m[1] + unshifted(m[2]), e.text)
        path.write_text(subs.to_string("ass"), encoding="utf-8")

    def add(self, like, text, layer):
        e = copy.copy(self.rows[like])
        e.type, e.text, e.layer, e.effect = "Dialogue", text, layer, ""
        e.style, e.type = "Czysty", "Dialogue"
        if "Czysty" not in self.subs.styles:
            s = baza.pysubs2.SSAStyle(fontname="Segoe UI", fontsize=20, outline=0, shadow=0, bold=False)
            s.marginl = s.marginr = s.marginv = 0
            self.subs.styles["Czysty"] = s
        self.subs.events.append(e)
        return e

    def p(self, x, y):
        return f"{x * self.kx:.3f},{y * self.ky:.3f}"

    def blur(self, sigma):
        return f"\\blur{sigma * self.ky / BLUR:.3f}"

    def erase(self, like, look, layer=50, cell=4, tones=14, extra=""):
        """Cover the Japanese letters with the surface that would be under them."""
        x0, y0, x1, y1 = look.box
        h, w = (y1 - y0) // cell, (x1 - x0) // cell
        m = look.letters[: h * cell, : w * cell].reshape(h, cell, w, cell).any((1, 3))
        color = look.clean[: h * cell, : w * cell].reshape(h, cell, w, cell, 3).mean((1, 3))
        k = tones if look.uneven > 2.5 or tones == 1 else 1
        if k == 1:
            color[:] = look.surface
        points = color[m]
        shades = Image.fromarray(np.clip(points, 0, 255).astype(np.uint8)[None]).quantize(k, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) if k > 1 else None
        number = np.full(m.shape, -1)
        number[m] = np.asarray(shades)[0] if k > 1 else 0
        head = f"{{\\an7\\pos(0,0)\\bord0\\shad0\\fscx{100 * self.kx:.4f}\\fscy{100 * self.ky:.4f}{self.blur(1.3)}{extra}"
        size = 0
        layers = [(m, points.mean(0))] + ([(number == n, points[number[m] == n].mean(0)) for n in range(k) if (number == n).any()] if k > 1 else [])
        for grid, tone in layers:
            text = head + f"\\1c{ass(tone)}\\p1}}" + self.rects(grid, cell, x0, y0)
            self.add(like, text, layer)
            size += len(text)
        return len(layers), size

    @staticmethod
    def rects(grid, cell, x0, y0):
        """Rectangles of the grid, joined along the rows and then down the columns."""
        open_, out = {}, []
        for y in range(grid.shape[0] + 1):
            runs = set()
            if y < grid.shape[0]:
                edge = np.flatnonzero(np.diff(np.concatenate(([0], grid[y].astype(int), [0]))))
                runs = set(zip(edge[::2], edge[1::2]))
            for run in list(open_):
                if run not in runs:
                    out.append((*run, open_.pop(run), y))
            for run in runs:
                open_.setdefault(run, y)
        return " ".join(f"m {x0 + a * cell} {y0 + t * cell} l {x0 + b * cell} {y0 + t * cell} {x0 + b * cell} {y0 + d * cell} {x0 + a * cell} {y0 + d * cell}" for a, b, t, d in out)

    def write(self, like, text, face, center, cap, color, angle=0.0, sigma=1.0, layer=60, wide=None, extra="", halo=None, spacing=0.0, gap=1.45, align=0, drift=None):
        """Write the text with capitals `cap` pixels high, its middle at `center` (pixels); more lines go down the slope."""
        name, file, bold, index = FACES[face]
        asc, desc, tall = metrics(file, index)
        lines = text.split("\n")
        pen = ImageFont.truetype(font_file(file), 200, index=index)
        ratio = 200 / (metrics_em(file, index))
        widest = max(pen.getlength(t) + spacing * 200 * len(t) for t in lines) / (tall * ratio) * cap
        if wide and widest > wide:
            cap *= wide / widest
        fs = cap * (asc + desc) / tall
        a = math.radians(angle)
        right, down = np.array([math.cos(a), -math.sin(a)]), np.array([math.sin(a), math.cos(a)])
        for n, line in enumerate(lines):
            middle = np.array(center, float) + down * ((n - (len(lines) - 1) / 2) * gap * cap)
            shift = ((asc - tall / 2) - (asc + desc) / 2) / tall * cap
            at = middle - down * shift
            anchor = {0: 5, -1: 4, 1: 6}[align]
            where = f"\\pos({self.p(*at)})" if drift is None else f"\\move({self.p(at[0] - drift[0], at[1] - drift[1])},{self.p(at[0] + drift[0], at[1] + drift[1])})"
            head = f"{{\\an{anchor}{where}\\fn{name}\\b{bold}\\fs{fs * self.ky:.3f}\\frz{angle:.2f}\\bord0\\shad0"
            if spacing:
                head += f"\\fsp{spacing * fs * self.ky:.3f}"
            if halo is not None:
                tone, reach, alpha = halo
                self.add(like, head + f"\\bord{reach * cap * self.ky:.3f}\\3c{ass(tone)}\\1c{ass(tone)}\\alpha&H{alpha:02X}&{self.blur(reach * cap * 0.8)}{extra}}}{line}", layer - 1)
            self.add(like, head + f"\\1c{ass(color)}{self.blur(sigma)}{extra}}}{line}", layer)
        return cap


def font_file(file):
    import pathlib
    for place in (str(baza.ROOT / "external/fonts/video"), "C:/Windows/Fonts", str(pathlib.Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Windows/Fonts")):
        if (pathlib.Path(place) / file).exists():
            return str(pathlib.Path(place) / file)
    raise FileNotFoundError(file)


_KNOWN: Final = {}
"""Font files already found on disk."""


def _font(file, index):
    if (file, index) not in _KNOWN:
        path = font_file(file)
        f = TTCollection(path).fonts[index] if path.lower().endswith("ttc") else TTFont(path)
        o = f["OS/2"]
        cap = getattr(o, "sCapHeight", 0) or 0
        if not cap:
            glyphs = f.getGlyphSet()
            from fontTools.pens.boundsPen import BoundsPen
            pen = BoundsPen(glyphs)
            glyphs[f.getBestCmap()[ord("H")]].draw(pen)
            cap = pen.bounds[3]
        _KNOWN[file, index] = (o.usWinAscent, o.usWinDescent, cap, f["head"].unitsPerEm)
    return _KNOWN[file, index]


def metrics(file, index):
    return _font(file, index)[:3]


def metrics_em(file, index):
    return _font(file, index)[3]


def retag(raw, drop, add):
    """Remove the named tags from an event and put new ones at its start."""
    for tag in drop:
        raw = re.sub(r"\\" + tag + r"(?:&H[0-9A-Fa-f]+&?|\([^)]*\)|-?[\d.]+)", "", raw)
    return "{" + add + "}" + raw
