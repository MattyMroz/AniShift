"""Look at texts as they stand today with the red box of their Japanese: widok.py <out.jpg> <count> <columns> <film>[:kind] ..."""
import json
import random
import sys
from concurrent.futures import ThreadPoolExecutor

import baza
from PIL import ImageDraw

out, count, columns, *films = sys.argv[1:]
baza.CACHE.mkdir(exist_ok=True)
rows = []
for f in films:
    name, _, kind = f.partition(":")
    ours = [r for r in json.loads((baza.HERE / "etap1.json").read_text(encoding="utf-8")) if r["film"] == name and r["lines"] and (not kind or (kind == "far") != r["near"])]
    random.Random(1).shuffle(ours)
    rows += ours[:int(count)]


def one(r):
    p = baza.frame(r["film"], float(r["at"]), baza.today(r["film"]))
    ImageDraw.Draw(p).rectangle(r["ja_box"], outline="#ff2020", width=3)
    return p


with ThreadPoolExecutor(3) as pool:
    pictures = list(pool.map(one, rows))
baza.sheet(pictures, [f"{r['film']}:{r['events'][0]} {r['same']} {r['pl'][:40]} | {r['ja'][:18]}".replace("\n", "/") for r in rows], int(columns), out, cell=640, quality=82)
