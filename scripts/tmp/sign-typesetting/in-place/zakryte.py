"""Lines in Latin letters that a new text covers, and what changed against an older run: zakryte.py <old label> <new label> (run with PARY=pary-l)"""
from typing import Final
import json
import pickle
import sys

import baza
import numpy as np
import przebieg
import stol
import wmiejscu
from silnik import Place

old, new = ({(r["film"], r["row"]): r for r in json.loads((baza.HERE / f"wynik-{label}.json").read_text(encoding="utf-8"))["rows"]} for label in sys.argv[1:3])
before = {k for k, r in old.items() if r["rung"] < 4}
print("placed before", len(before), "placed now", sum(r["rung"] < 4 for r in new.values()), "of them with an English pair", sum(r["rung"] < 4 and bool(r.get("latin")) for r in new.values()))
SAME: Final = ("rung", "why", "cap", "face", "lines", "size", "kind", "span", "stroke", "lean")
"""Keys of a result that are compared between runs."""
for k in sorted(before):
    a, b = old[k], new.get(k)
    diff = {f: (a.get(f), b.get(f)) for f in SAME if a.get(f) != b.get(f)} if b else "gone"
    if diff:
        print("CHANGED", *k, repr(a["pl"][:30]), diff)
for k in sorted(new.keys() - {k for k in old}):
    if new[k]["rung"] < 4:
        print("NEW TEXT", *k, repr(new[k]["pl"][:30]), new[k].get("latin"))
seen = 0
for name in sorted({k[0] for k in new}):
    read = json.loads((baza.HERE / "odczyt" / f"{name}.json").read_text(encoding="utf-8"))["read"]
    data = json.loads(baza.pairs(name).read_text(encoding="utf-8"))["rows"]
    for r in pickle.loads(przebieg.store(sys.argv[2], name).read_bytes()):
        if r["rung"] == 4:
            continue
        g, veil = r["plan"].ground, np.zeros((1080, 1920), bool)
        veil[g.y0:g.y1, g.x0:g.x1] = g.veil
        zone = veil | wmiejscu.Place_.full(r["plan"])
        for n, line in enumerate(read[data[r["row"]]["at"]]):
            if not stol.latin(line["text"]):
                continue
            m = Place(line["points"]).mask((1920, 1080))
            seen += 1
            if (m & zone).sum() > 0.03 * m.sum():
                print("COVERS", name, r["row"], repr(r["pl"][:30]), "over", repr(line["text"]), f"veil {(m & veil).sum() / m.sum():.2f} text {(m & zone).sum() / m.sum():.2f}", "PAIR" if n in data[r["row"]]["lines"] else "not its pair")
print("lines in Latin letters on the same frames", seen)
