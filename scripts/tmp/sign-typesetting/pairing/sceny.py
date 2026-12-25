"""Scenes of a sample: sceny.py <name> -> scena-<name>.json (film, moment, signs with boxes, chosen signs)

Samples: truth (40 signs), tune (the next 110), final (the 150 of the earlier trial), film:<number> (every displayed sign of one film).
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor

import stol


def chosen(name):
    if name == "final":
        return stol.final()
    if name == "truth":
        return stol.rest()[:40]
    if name == "tune":
        return stol.rest()[40:150]
    if name == "tune2":
        return stol.rest()[150:290]
    if name == "fresh":
        return stol.rest()[290:]
    number, rows = name.split(":")[1], []
    for i, r in stol.index()[number].items():
        if not r["draw"] and not r["song"] and r["pl"].strip() and not stol.auto.STAFF.search(r["pl"]):
            rows.append(dict(r, t=round(min((r["start"] + r["end"]) / 2000, r["start"] / 1000 + 2.5), 2)))
    return rows


def scenes(rows):
    """One scene for all chosen signs that are on screen at the moment of the first of them."""
    out = []
    for s in sorted(rows, key=lambda s: (s["file"], s["t"])):
        name, i, t = s["file"][:3], s["i"], s["t"]
        for c in out:
            if c["film"] == name and any(i in g["events"] for g in c["signs"]):
                c["chosen"].append(i)
                break
        else:
            out.append(dict(film=name, t=t, signs=stol.signs_at(name, t), chosen=[i]))
    return out


def boxes(c):
    for g, m in zip(c["signs"], stol.masks(c["film"], c["t"], c["signs"])):
        g["box"] = stol.box_of(m)
    stol.baza.frame(c["film"], c["t"])
    return c


if __name__ == "__main__":
    stol.baza.frame
    for name in sys.argv[1:]:
        found = scenes(chosen(name))
        for film in {c["film"] for c in found}:
            stol.baza.fonts_of(film)
        with ProcessPoolExecutor(4) as pool:
            found = list(pool.map(boxes, found))
        known = stol.readings([(c["film"], c["t"]) for c in found])
        (stol.HERE / f"scena-{name.replace(':', '-')}.json").write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
        have = [c for c in found if stol.japanese(known[stol.key(c["film"], c["t"])])]
        print(name, "scenes", len(found), "with Japanese", len(have), "signs", sum(len(c["signs"]) for c in found), "chosen", sum(len(c["chosen"]) for c in found),
              "invisible", sum(g["box"] is None for c in found for g in c["signs"]))
