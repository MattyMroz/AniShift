"""Score pairing by text alone on the written truth: egzamin.py <prompt> <truth|traps> [screens in one request]

The same 34 screens, 23 traps and 49 moved signs that the picture variant was scored on (71/72, 23/23, 44/49).
"""
from typing import Final
import copy
import json
import sys

import baza
import stol
import tekst
from prawda import TRUTH

SCENES: Final = json.loads((baza.HERE / "scena-truth.json").read_text(encoding="utf-8"))
"""Scenes with written truth."""
OCR: Final = json.loads((baza.HERE / "ocr.json").read_text(encoding="utf-8"))
"""Readings of the scenes."""


def trapped():
    """A screen with one sign gets the text of a sign of another series; the places of many signs move round."""
    out = copy.deepcopy(SCENES)
    single = [n for n in TRUTH if len(SCENES[n]["signs"]) == 1]
    for k, n in enumerate(single):
        other = SCENES[single[(k + 9) % len(single)]]["signs"][0]
        out[n]["signs"][0].update(src=other["src"], pl=other["pl"])
    for n in TRUTH:
        signs = out[n]["signs"]
        if len(signs) > 1:
            places = [g["box"] for g in signs]
            for g, b in zip(signs, places[1:] + places[:1]):
                g["box"] = b
    return out


def screen(c, latin=False):
    lines = OCR[stol.key(c["film"], c["t"])]
    boxes = {n: r["points"] for n, r in enumerate(lines) if stol.JAPANESE.search(r["text"]) or (latin and stol.latin(r["text"]))}
    return dict(t=c["t"], lines={n: dict(text=lines[n]["text"], box=[min(x for x, _ in p), min(y for _, y in p), max(x for x, _ in p), max(y for _, y in p)]) for n, p in boxes.items()},
                signs={tekst.mark_of(k): dict(en=g["src"], pl=g["pl"], box=g["box"]) for k, g in enumerate(c["signs"])})


if __name__ == "__main__":
    prompt, kind = sys.argv[1:3]
    batch = int(sys.argv[3]) if len(sys.argv) > 3 else 1000
    scenes = trapped() if kind == "traps" else SCENES
    order = sorted(TRUTH)
    answers, usage = tekst.pair([screen(scenes[n], prompt == "D") for n in order], prompt, batch)
    (baza.HERE / f"egzamin-{kind}-{prompt}.json").write_text(json.dumps(dict(usage=usage, answers=dict(zip(order, answers))), ensure_ascii=False, indent=1), encoding="utf-8")
    good = wrong = none = foreign = foreign_refused = 0
    for n, a in zip(order, answers):
        s = screen(scenes[n], prompt == "D")
        for mark, value in TRUTH[n].items():
            want = {int(v) for v in value.split() if v != "p"}
            got, same = tekst.picked(a, mark, s["lines"])
            if kind == "traps" and len(SCENES[n]["signs"]) == 1:
                foreign, foreign_refused = foreign + 1, foreign_refused + (not got)
                if got:
                    print("  foreign taken", n, scenes[n]["signs"][0]["src"][:50], "->", [s["lines"][k]["text"] for k in got], same)
                continue
            fine = set(got) == want
            good, none, wrong = good + fine, none + (not got), wrong + (bool(got) and not fine)
            if not fine:
                print("  ", n, mark, "want", sorted(want), "got", got, same, scenes[n]["signs"][[tekst.mark_of(k) for k in range(60)].index(mark)]["src"][:44], "|", [s["lines"][k]["text"] for k in sorted(want | set(got)) if k in s["lines"]])
    print(prompt, kind, f"right {good}, none {none}, wrong {wrong}; foreign refused {foreign_refused}/{foreign}; requests", len(usage), usage, "all", tekst.spent())
