"""Traps for the pairing: pulapki.py make -> scena-traps.json; pulapki.py score <prompt>

A screen with one sign gets the text of a sign of another series (right answer: none).
A screen with many signs keeps the texts, but the places of the signs move round (right answer: the truth).
"""
import copy
import json
import sys

import model
import stol
from prawda import TRUTH

scenes = json.loads((stol.HERE / "scena-truth.json").read_text(encoding="utf-8"))
if sys.argv[1] == "make":
    single = [n for n in TRUTH if len(scenes[n]["signs"]) == 1]
    out = copy.deepcopy(scenes)
    for k, n in enumerate(single):
        other = scenes[single[(k + 9) % len(single)]]["signs"][0]
        out[n]["signs"][0].update(src=other["src"], pl=other["pl"])
    for n in TRUTH:
        signs = out[n]["signs"]
        if len(signs) > 1:
            places = [g["box"] for g in signs]
            for g, b in zip(signs, places[1:] + places[:1]):
                g["box"] = b
    (stol.HERE / "scena-traps.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
else:
    out = json.loads((stol.HERE / f"para-traps-{sys.argv[2]}.json").read_text(encoding="utf-8"))["scenes"]
    none, foreign, moved, right = 0, 0, 0, 0
    for n, row in TRUTH.items():
        for mark, value in row.items():
            g = out[n]["signs"][next(k for k in range(60) if model.letter(k) == mark)]
            g.setdefault("answer", dict(frames=[], lost=True))
            got, want = set(g["answer"]["frames"] or []), {int(v) for v in value.split() if v != "p"}
            if len(row) == 1 and len(out[n]["signs"]) == 1:
                foreign, none = foreign + 1, none + (not got)
                if got:
                    print("  foreign taken", n, g["src"][:50], "->", g["answer"])
            else:
                moved, right = moved + 1, right + (got == want)
                if got != want:
                    print("  moved", n, mark, sorted(want), sorted(got), g["answer"], g["src"][:50])
    print(sys.argv[2], f"foreign signs refused {none}/{foreign}, signs with a wrong place still right {right}/{moved}")
