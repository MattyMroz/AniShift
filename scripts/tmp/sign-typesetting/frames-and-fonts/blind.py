"""Blind pairs cut close to what changed, all sets shuffled together: blind.py -> pairs/blind/NN.png and pairs/blind.key.json"""
from typing import Final
import collections, json, random
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image
import lab
from pairs import picture
from triple import path

SETS: Final = [("font", "base", "fonts", "fontchanged.json", {"Comic Sans MS": 10, "Times New Roman": 10, "Georgia": 6, "Sub Alegreya": 4}),
        ("defect", "base", "panel", "panelchanged.json", None), ("shrink", "panel", "shrink", "shrinkchanged.json", {"panel": 8}),
        ("tint", "base", "tint", "tintchanged.json", {"tint": 10})]
"""Sets of blind pairs: name, folders, change list and counts."""
rnd = random.Random(24)
jobs = []
for kind, old, new, changes, counts in SETS:
    items = json.loads((lab.HERE / changes).read_text(encoding="utf-8"))
    if counts is None:
        seen = {}
        for x in items: seen.setdefault((x["file"], x["start"]), x)
        jobs += [(kind, old, new, x) for x in seen.values()]
        continue
    for font, n in counts.items():
        by = collections.defaultdict(dict)
        for x in items:
            if x["font"] == font and x["end"] - x["start"] >= 700 and x["file"][:3] not in ("000", "001", "002", "004", "005") and (font == "Sub Alegreya" or x["polish"] != x["source"]):
                by[x["file"]].setdefault(x["source"], x)
        files = sorted(by); rnd.shuffle(files); taken = []
        while len(taken) < n and any(by.values()):
            for f in files:
                if by[f] and len(taken) < n:
                    taken.append(by[f].pop(rnd.choice(sorted(by[f]))))
        jobs += [(kind, old, new, x) for x in taken]
rnd.shuffle(jobs)
place = lab.HERE / "pairs/blind"; place.mkdir(parents=True, exist_ok=True)
flips = [k % 2 == 0 for k in range(len(jobs))]; rnd.shuffle(flips)
for job in jobs: lab.folder(job[3]["file"])


def one(arg):
    n, (kind, old, new, x), swap = arg
    t = min((x["start"] + x["end"]) / 2000, x["start"] / 1000 + 2.5)
    a, b = lab.frame(x["file"], t, path(old, x["file"])), lab.frame(x["file"], t, path(new, x["file"]))
    diff = np.asarray(a, int) - np.asarray(b, int)
    ys, xs = np.where(np.abs(diff).max(2) > 24)
    if not len(ys): return None
    cx, cy = (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2
    w = max(760, (xs.max() - xs.min()) * 1.3); h = max(430, (ys.max() - ys.min()) * 1.3, w * 0.5); w = max(w, h * 1.4)
    left, top = min(max(0, cx - w / 2), max(0, a.width - w)), min(max(0, cy - h / 2), max(0, a.height - h))
    crop = tuple(round(v) for v in (left, top, min(a.width, left + w), min(a.height, top + h)))
    picture(a, b, place / f"{n:02}.png", swap, crop)
    return {"n": n, "kind": kind, "new": "A" if swap else "B", "t": t} | {k: x[k] for k in ("file", "i", "font", "polish") if k in x}


with ThreadPoolExecutor(5) as pool:
    key = [k for k in pool.map(one, [(n, j, s) for n, (j, s) in enumerate(zip(jobs, flips))]) if k]
(lab.HERE / "pairs/blind.key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
print(len(key), collections.Counter((k["kind"], k["font"]) for k in key), collections.Counter(k["new"] for k in key))
