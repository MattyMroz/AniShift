"""The first and the last frames of the new look: brzegi.py <sample> <out.jpg> [chosen]

For every accepted sign: the frame before it starts, the first one, the last one and the one after, cut to the sign.
"""
import json
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor

import stol
import nowy
import proba


def one(job):
    sample, n, only = job
    scene, decisions = pickle.loads(proba.store(sample, n).read_bytes())
    out = []
    taken = [d for d in decisions if not d["why"]]
    if not taken:
        return out
    s, _ = nowy.written(scene, decisions)
    seen = set()
    for d in taken:
        g = scene["signs"][d["sign"]]
        a, b = d["span"]
        if (round(a, 1), round(b, 1)) in seen or (only and not set(g["events"]) & set(scene["chosen"])):
            continue
        seen.add((round(a, 1), round(b, 1)))
        box = stol.box_of(d["fresh"] | d["plan"]["covered"])
        x, y = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
        w = min(1920, max(640, int((box[2] - box[0]) * 1.4)))
        h = w * 9 // 16
        left, top = min(max(0, x - w // 2), 1920 - w), min(max(0, y - h // 2), 1080 - h)
        out.append((f"{scene['film']}:{g['events'][0]} {a:.2f}-{b:.2f} szyld {g['start']:.2f}-{g['end']:.2f}",
                    [stol.baza.frame(scene["film"], t, s.subs).crop((left, top, left + w, top + h)) for t in (a - 0.06, a + 0.015, b - 0.06, b + 0.03)]))
    return out


if __name__ == "__main__":
    sample, target = sys.argv[1:3]
    count = len(json.loads((stol.HERE / f"para-{sample.replace(':', '-')}-B.json").read_text(encoding="utf-8"))["scenes"])
    with ProcessPoolExecutor(4) as pool:
        rows = [r for part in pool.map(one, [(sample, n, "chosen" in sys.argv) for n in range(count)]) for r in part]
    stol.baza.sheet([p for _, ps in rows for p in ps], [v for name, _ in rows for v in (name, "pierwsza", "ostatnia", "po")], 4, target, cell=440, quality=82)
    print(len(rows))
