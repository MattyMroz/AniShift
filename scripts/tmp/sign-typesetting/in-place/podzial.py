"""Split the series into the working and the control part before anything is tuned: podzial.py -> podzial.json

Two series go to the working part, because the first rung was tuned on them. The others stand in pairs of like size and a coin with a fixed seed splits every pair.
"""
import collections
import json
import random

import baza

if __name__ == "__main__":
    texts = json.loads((baza.HERE / "etap1.json").read_text(encoding="utf-8"))
    films = collections.Counter(f["series"] for f in baza.films().values())
    size = collections.Counter(r["series"] for r in texts if r["lines"])
    known = ["series-09", "series-01"]
    order = sorted((s for s in {r["series"] for r in texts} if s not in known), key=lambda s: (-size[s] / films[s], s))
    coin, work, control = random.Random(69), list(known), []
    for a in range(0, len(order), 2):
        pair = order[a:a + 2]
        coin.shuffle(pair)
        control.append(pair[0])
        work += pair[1:]
    (baza.HERE / "podzial.json").write_text(json.dumps(dict(robocza=work, kontrolna=control), ensure_ascii=False, indent=1), encoding="utf-8")
    for title, part in (("robocza", work), ("kontrolna", control)):
        print(title, len(part), "series", sum(films[s] for s in part), "episodes", sum(size[s] for s in part), "texts with Japanese:", ", ".join(f"{s} {size[s]}" for s in part))
