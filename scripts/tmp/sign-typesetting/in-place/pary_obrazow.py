"""Contact sheets of today beside the new look: pary_obrazow.py <label> <out prefix> [per page] [film ...]"""
import json
import sys

import baza
import przebieg
from PIL import Image

if __name__ == "__main__":
    single = "--nowe" in sys.argv
    label, prefix, per, *films = [a for a in sys.argv[1:] if a != "--nowe"]
    rows = [r for r in json.loads((baza.HERE / f"wynik-{label}.json").read_text(encoding="utf-8"))["rows"] if r["rung"] < 4 and (not films or r["film"] in films)]
    per = int(per)
    for page in range(0, len(rows) if single else 0, per):
        part = rows[page:page + per]
        baza.sheet([Image.open(przebieg.picture(label, r["film"], r["t"])).convert("RGB") for r in part], [f"{n}. {r['film']}/{r['row']} s{r['rung']} {r['pl'][:36]}".replace("\n", "/") for n, r in enumerate(part, page)], 5, f"{prefix}-{page // per + 1}.jpg", cell=500, quality=80)
    if single:
        raise SystemExit(len(rows))
    for page in range(0, len(rows), per):
        pictures, labels = [], []
        for n, r in enumerate(rows[page:page + per], page):
            pictures += [baza.frame(r["film"], r["t"], baza.today(r["film"])), Image.open(przebieg.picture(label, r["film"], r["t"])).convert("RGB")]
            labels += [f"{n}. {r['film']}/{r['row']} {r['pl'][:44]}".replace("\n", "/"), f"szczebel {r['rung']} {r.get('new')} {r.get('parts')}"[:80]]
        baza.sheet(pictures, labels, 4, f"{prefix}-{page // per + 1}.jpg", cell=640, quality=80)
    print(len(rows))
