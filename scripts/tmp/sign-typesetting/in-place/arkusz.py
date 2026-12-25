"""Today beside the new look for every accepted sign: arkusz.py <sample> <all|chosen> <out prefix> [per page]"""
import json
import pickle
import sys

import stol
from PIL import Image

import nowy
import proba


def around(boxes, least=760):
    """A 16:9 window around the boxes."""
    x0, y0, x1, y1 = min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)
    w = min(1920, max(least, (x1 - x0) * 1.35, (y1 - y0) * 1.6 * 16 / 9))
    h = w * 9 / 16
    x = min(max(0, (x0 + x1) / 2 - w / 2), 1920 - w)
    y = min(max(0, (y0 + y1) / 2 - h / 2), 1080 - h)
    return tuple(int(v) for v in (x, y, x + w, y + h))


def pair(sample, r, scenes):
    """Today and after, cut to the sign and its Japanese text."""
    c = scenes[r["scene"]]
    lines = stol.readings()[stol.key(c["film"], c["t"])]
    points = [p for k in c["signs"][r["sign"]]["answer"]["frames"] for p in lines[k]["points"]]
    japanese = [min(p[0] for p in points), min(p[1] for p in points), max(p[0] for p in points), max(p[1] for p in points)]
    _, decisions = pickle.loads(proba.store(sample, r["scene"]).read_bytes())
    fresh = [nowy.region(v).q for d in decisions if d["sign"] == r["sign"] and d["plan"] for v in d["plan"]["layouts"]]
    window = around([r["box"], japanese, *([q[:, 0].min(), q[:, 1].min(), q[:, 0].max(), q[:, 1].max()] for q in fresh)])
    today = stol.baza.frame(c["film"], c["t"], stol.subs_of(c["film"]))
    after = Image.open(proba.picture(sample, r["scene"])).convert("RGB")
    return today.crop(window), after.crop(window)


if __name__ == "__main__":
    sample, which, prefix = sys.argv[1:4]
    per = int(sys.argv[4]) if len(sys.argv) > 4 else 12
    rows = json.loads((stol.HERE / f"wynik-{sample.replace(':', '-')}.json").read_text(encoding="utf-8"))["rows"]
    scenes = json.loads((stol.HERE / f"para-{sample.replace(':', '-')}-B.json").read_text(encoding="utf-8"))["scenes"]
    rows = [r for r in rows if not r["why"] and (which == "all" or r["chosen"])]
    for page in range(0, len(rows), per):
        pictures, labels = [], []
        for n, r in enumerate(rows[page:page + per], page):
            pictures += pair(sample, r, scenes)
            labels += [f"{n}. {r['film']}:{r['event']} {r['pl'][:44]}", f"{r['sum']} " + ", ".join(f"{k} {v}" for k, v in r["doubts"].items())[:90]]
            print(n, r["film"], r["event"], r["pl"][:60], r["sum"], r["doubts"], r["raw"], r["cost"], r["face"])
        stol.baza.sheet(pictures, labels, 4 if per > 8 else 2, f"{prefix}-{page // per + 1}.jpg", cell=560 if per > 8 else 900, quality=88)
