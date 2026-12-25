"""What the refused signs would look like: odmowy.py <sample> <out prefix> ; only signs that have a plan and stand still"""
from typing import Final
import json
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor

import stol
import nowy
import arkusz
import proba

SKIP: Final = {"obraz się rusza", "sąsiedni szyld w tym miejscu"}
"""Reasons of refusal that leave nothing to show."""


def one(job):
    sample, n = job
    scene, decisions = pickle.loads(proba.store(sample, n).read_bytes())
    lines, out = stol.readings()[stol.key(scene["film"], scene["t"])], []
    today = stol.baza.frame(scene["film"], scene["t"], stol.subs_of(scene["film"]))
    for d in decisions:
        if not d["why"] or not d["plan"] or d["why"] in SKIP:
            continue
        g = scene["signs"][d["sign"]]
        why, d["why"] = d["why"], None
        d.setdefault("span", (g["start"], g["end"]))
        s, _ = nowy.written(scene, [d])
        points = [p for k in g["answer"]["frames"] for p in lines[k]["points"]]
        window = arkusz.around([g["box"], [min(p[0] for p in points), min(p[1] for p in points), max(p[0] for p in points), max(p[1] for p in points)]])
        after = stol.baza.frame(scene["film"], scene["t"], s.subs)
        big = {k: round(v, 1) for k, v in sorted(d["doubts"].items(), key=lambda x: -x[1]) if v > 0.05}
        out.append((today.crop(window), after.crop(window), f"{scene['film']}:{g['events'][0]} {g['pl'][:36]}".replace("\n", " "), f"{why}: " + " ".join(f"{k.split()[0]} {k.split()[-1]} {v}" for k, v in big.items())[:70]))
    return out


if __name__ == "__main__":
    sample, prefix = sys.argv[1:3]
    count = len(json.loads((stol.HERE / f"para-{sample.replace(':', '-')}-B.json").read_text(encoding="utf-8"))["scenes"])
    with ProcessPoolExecutor(4) as pool:
        rows = [r for part in pool.map(one, [(sample, n) for n in range(count)]) for r in part]
    for page in range(0, len(rows), 20):
        part = rows[page:page + 20]
        stol.baza.sheet([p for r in part for p in r[:2]], [v for r in part for v in r[2:]], 4, f"{prefix}-{page // 20 + 1}.jpg", cell=560, quality=85)
    print(len(rows))
