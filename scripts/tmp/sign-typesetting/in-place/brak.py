"""Look at texts without a pair and at everything OCR read there: brak.py <out.jpg> <count> <columns> <series> ..."""
import json
import random
import sys
from concurrent.futures import ThreadPoolExecutor

import baza
from PIL import ImageDraw

out, count, columns, *series = sys.argv[1:]
rows = []
for s in series:
    ours = [r for r in json.loads((baza.HERE / "etap1.json").read_text(encoding="utf-8")) if r["series"] == s and not r["lines"] and r["where"] != "przy"]
    random.Random(2).shuffle(ours)
    rows += ours[:int(count)]


def one(r):
    read = json.loads((baza.HERE / "odczyt" / f"{r['film']}.json").read_text(encoding="utf-8"))["read"]
    keys = [k for k in read if r["start"] <= float(k) * 1000 < r["end"]]
    key = max(keys, key=lambda k: len(read[k]))
    p = baza.frame(r["film"], float(key), baza.today(r["film"]))
    pen = ImageDraw.Draw(p)
    for line in read[key]:
        pen.polygon([tuple(q) for q in line["points"]], outline="#ff2020", width=3)
    return p, " / ".join(v["text"] for v in read[key])


with ThreadPoolExecutor(3) as pool:
    done = list(pool.map(one, rows))
baza.sheet([p for p, _ in done], [f"{r['film']}/{r['events'][0]} {r['pl'][:44]}".replace("\n", "/") for r in rows], int(columns), out, cell=520, quality=80)
for r, (_, text) in zip(rows, done):
    print(r["film"], r["pl"][:50].replace("\n", "/"), "||", text[:120])
