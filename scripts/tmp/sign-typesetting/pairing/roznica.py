"""Signs accepted now and not in an earlier result: roznica.py <sample> <earlier.json> <out.jpg>"""
import json
import sys
from pathlib import Path

import arkusz
import stol

sample, earlier, target = sys.argv[1:4]
load = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))["rows"]
key = lambda r: (r["scene"], r["sign"])
old, new = {key(r): r for r in load(earlier)}, load(stol.HERE / f"wynik-{sample.replace(':', '-')}.json")
scenes = json.loads((stol.HERE / f"para-{sample.replace(':', '-')}-B.json").read_text(encoding="utf-8"))["scenes"]
print("no longer", [(r["film"], r["event"], r["pl"][:24], r["why"]) for r in new if r["why"] and not old[key(r)]["why"]])
rows = [r for r in new if not r["why"] and old[key(r)]["why"]]
pictures, labels = [], []
for r in rows:
    pictures += arkusz.pair(sample, r, scenes)
    labels += [f"{r['film']}:{r['event']} {r['pl'][:40]}", f"{r['sum']} byl: {old[key(r)]['why']} | " + str(r["doubts"])[:60]]
    print(r["film"], r["event"], r["pl"][:40], r["sum"], r["doubts"], r["raw"].get("seam"))
if pictures:
    stol.baza.sheet(pictures, labels, 4, target, cell=640, quality=90)
