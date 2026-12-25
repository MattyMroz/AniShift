"""How the texts refused for motion move: ruchy.py <label>"""
import json
import sys

import baza
import numpy as np
import ruch
import slizg

for v in json.loads((baza.HERE / f"wynik-{sys.argv[1]}.json").read_text(encoding="utf-8"))["rows"]:
    if v["why"] != "obraz się rusza":
        continue
    n = v["film"]
    r = json.loads((baza.HERE / "pary" / f"{n}.json").read_text(encoding="utf-8"))["rows"][v["row"]]
    lines = json.loads((baza.HERE / "odczyt" / f"{n}.json").read_text(encoding="utf-8"))["read"][r["at"]]
    points = np.concatenate([np.array(lines[k]["points"], float) for k in r["lines"]])
    (x0, y0), (x1, y1) = points.min(0) - 12, points.max(0) + 12
    box = max(0, int(x0)), max(0, int(y0)), min(1920, int(x1)), min(1080, int(y1))
    a, b = r["start"] / 1000, r["end"] / 1000
    f = ruch.follow(n, float(r["at"]), box, a, b)
    rest = {k: x for k, x in v["parts"].items() if k != "obraz się rusza"}
    if f is None:
        print(n, v["row"], v["pl"][:20], "not followed", rest, flush=True)
        continue
    slide = slizg.glide(n, float(r["at"]), box, a, b)
    print(n, v["row"], v["pl"][:20], f"long {b - a:.1f} shot +{f.start - a:.2f} -{b - f.end:.2f} seen {f.seen:.2f} far {f.far:.0f} uneven {f.uneven:.1f}", rest, "GLIDE" if slide else "-", flush=True)
