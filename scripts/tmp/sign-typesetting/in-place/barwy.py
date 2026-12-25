"""Color of the Polish letters against the letters of the screen: barwy.py <label> [film ...]

"pushed" is the distance between the measured ink and the ink that was written (CIE Lab, 1976); "seen" compares the letters of both frames.
"""
import json
import pickle
import sys

import baza
import numpy as np
import przebieg
import silnik
import wmiejscu
import wnetrze
from PIL import Image
from silnik import Place


def lab(c):
    c = np.asarray(c, float) / 255
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    x = c @ np.array([[0.4124, 0.2126, 0.0193], [0.3576, 0.7152, 0.1192], [0.1805, 0.0722, 0.9505]]) / np.array([0.9505, 1.0, 1.089])
    f = np.where(x > 0.008856, np.cbrt(x), 7.787 * x + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def far(a, b):
    return float(np.linalg.norm(lab(a) - lab(b)))


def ink_on(image, ground, zone):
    """Color of the letters in the zone: the pixels that differ the most from the surface without letters."""
    img = image[ground.y0:ground.y1, ground.x0:ground.x1].astype(float)
    off = np.linalg.norm(img - ground.clean, axis=2)
    off[~zone] = 0
    if (off > 12).sum() < 40:
        return None
    limit = np.percentile(off[off > 12], 70)
    return np.median(img[off >= limit], 0)


if __name__ == "__main__":
    label, films = sys.argv[1], sys.argv[2:] or sorted({r["film"] for r in json.loads((baza.HERE / f"wynik-{sys.argv[1]}.json").read_text(encoding="utf-8"))["rows"]})
    out = []
    for name in films:
        for r in pickle.loads(przebieg.store(label, name).read_bytes()):
            if r["rung"] == 4:
                continue
            p = r["plan"]
            g, image = p.ground, np.asarray(baza.frame(name, r["t"]))
            quads = p.again["quads"]
            raw = wnetrze.looks_of(Image.fromarray(image), max((q.tolist() for q in quads), key=lambda q: Place(q).w * Place(q).h), g.base)
            surface = p.look.rim if p.look.outlined else g.base
            new = np.asarray(Image.open(wmiejscu.picture(label, name, r["t"])).convert("RGB"))
            zone = np.zeros((1080, 1920), bool)
            zone[g.y0:g.y1, g.x0:g.x1] = g.erase
            text = wmiejscu.Place_.full(p)
            a, b = ink_on(image, g, g.erase), ink_on(new, g, text[g.y0:g.y1, g.x0:g.x1])
            out.append((far(raw.ink, p.look.ink), far(a, b) if a is not None and b is not None else -1, name, r["row"], r["pl"][:26], [int(v) for v in raw.ink], [int(v) for v in p.look.ink], [int(v) for v in surface], round(silnik.contrast(raw.ink, surface), 2), round(far(raw.ink, surface)), None if a is None else [int(v) for v in a], None if b is None else [int(v) for v in b]))
    print("texts", len(out), "pushed over 3:", sum(v[0] > 3 for v in out), "over 10:", sum(v[0] > 10 for v in out), "seen over 10:", sum(v[1] > 10 for v in out), "over 15:", sum(v[1] > 15 for v in out), "over 20:", sum(v[1] > 20 for v in out))
    for v in sorted(out, key=lambda v: -max(v[0], v[1])):
        if v[0] > 3 or v[1] > 10:
            print(f"pushed {v[0]:4.0f} seen {v[1]:4.0f}", *v[2:5], "ink", v[5], "->", v[6], "on", v[7], "contrast", v[8], "distance", v[9], "| on screen", v[10], "->", v[11])
