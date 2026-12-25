"""The first and the last moment of every new text: kraje.py <label> <out prefix> [film ...], four frames: before, first, last, after"""
import json
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor

import baza
import drabina
import przebieg


def one(job):
    label, name = job
    rows = pickle.loads(przebieg.store(label, name).read_bytes())
    taken = [r for r in rows if r["rung"] < 4]
    if not taken:
        return []
    s, out = drabina.written(name, rows), []
    for r in taken:
        a, b = r["span"]
        b = min(b, baza.films()[name]["minutes"] * 60 - 4)
        out.append((f"{name}/{r['row']} s{r['rung']} {r['pl'][:30]} {b - a:.1f}s".replace("\n", "/"), [baza.frame(name, t, s.subs, 640) for t in (max(0.0, a - 0.05), a + 0.02, b - 0.05, b + 0.03)]))
    return out


if __name__ == "__main__":
    label, prefix, *films = sys.argv[1:]
    films = films or list(json.loads((baza.HERE / f"wynik-{label}.json").read_text(encoding="utf-8"))["summary"]["films"])
    with ProcessPoolExecutor(4) as pool:
        rows = [r for part in pool.map(one, [(label, n) for n in films]) for r in part]
    for page in range(0, len(rows), 24):
        part = rows[page:page + 24]
        baza.sheet([p for _, ps in part for p in ps], [v for name, _ in part for v in (name, "pierwsza", "ostatnia", "po")], 8, f"{prefix}-{page // 24 + 1}.jpg", cell=320, quality=80)
    print(len(rows))
