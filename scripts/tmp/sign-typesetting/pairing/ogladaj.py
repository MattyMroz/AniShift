"""Sheets for the eye: numbered readings beside today's look: ogladaj.py <sample> <first> <count> <out.jpg>"""
import json
import sys

import model
import stol

if __name__ == "__main__":
    sample, first, count, out = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    scenes = json.loads((stol.HERE / f"scena-{sample}.json").read_text(encoding="utf-8"))
    known, pictures, labels = stol.readings(), [], []
    for n, c in list(enumerate(scenes))[first:first + count]:
        lines = known[stol.key(c["film"], c["t"])]
        pictures += [model.numbered(c, lines), stol.baza.frame(c["film"], c["t"], stol.subs_of(c["film"]))]
        labels += [f"scena {n}  {c['film']} {c['t']}", ""]
        print(f"--- {n} {c['film']} {c['t']}", {k: lines[k]["text"] for k in stol.japanese(lines)})
        for m, g in enumerate(c["signs"]):
            print("   ", model.letter(m), "*" if set(g["events"]) & set(c["chosen"]) else " ", g["events"][:3], " ".join(g["src"].split())[:70], "|", " ".join(g["pl"].split())[:70], g["box"])
    stol.baza.sheet(pictures, labels, 2, out, cell=940, quality=85)
