"""Print what the Japanese text looks like on every frame that was read: pomiar.py [item]..."""
import json
import sys

import baza
import silnik

known = json.loads((baza.HERE / "ocr.json").read_text(encoding="utf-8"))
for item in sys.argv[1:] or known:
    d = known[item]
    picture = baza.frame(d["film"], d["t"])
    print("==", item)
    for n, line in enumerate(d["lines"]):
        place = silnik.Place(line["points"])
        if place.h < 24 or place.w < 24:
            continue
        print("  ", n, line["text"][:20], silnik.Look(picture, place))
