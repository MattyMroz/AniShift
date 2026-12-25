"""Letters of the pair that lie off the found surface, for the texts placed in a run: gole.py <label>"""
import json
import pickle
import sys

import baza
import numpy as np
import przebieg
import wnetrze
from silnik import Place

for name in sorted({r["film"] for r in json.loads((baza.HERE / f"wynik-{sys.argv[1]}.json").read_text(encoding="utf-8"))["rows"]}):
    read = json.loads((baza.HERE / "odczyt" / f"{name}.json").read_text(encoding="utf-8"))["read"]
    data = json.loads(baza.pairs(name).read_text(encoding="utf-8"))["rows"]
    for r in pickle.loads(przebieg.store(sys.argv[1], name).read_bytes()):
        if r["rung"] == 4:
            continue
        p, d = r["plan"], data[r["row"]]
        foreign = np.zeros((1080, 1920), bool)
        for k, line in enumerate(read[d["at"]]):
            if k not in d["lines"]:
                foreign |= Place(line["points"]).mask((1920, 1080), 2, 2)
        g = wnetrze.surface_of(np.asarray(baza.frame(name, r["t"])), p.again["quads"], p.size, foreign)
        if g is not None and g.bare > 0.005:
            print(f"{name}:{r['row']} {r['pl'][:30]!r} bare {g.bare:.3f} harm {wnetrze.harm('litery poza powierzchnią', g.bare):.2f} covered {g.covered:.2f}", flush=True)
