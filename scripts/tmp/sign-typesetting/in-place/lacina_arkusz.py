"""Working texts without a Japanese pair that have Latin letters on the screen, with these lines framed: lacina_arkusz.py <out prefix> [per page]"""
from typing import Final
import json
import re
import sys

import baza
import stol
from PIL import ImageDraw

LATIN: Final = re.compile(r"[A-Za-z]{3,}")
"""Words of at least three Latin letters."""


def candidates():
    series = json.loads((baza.HERE / "podzial.json").read_text(encoding="utf-8"))["robocza"]
    out = []
    for name, f in baza.films().items():
        path = baza.HERE / "pary" / f"{name}.json"
        if f["series"] not in series or not path.exists():
            continue
        read = json.loads((baza.HERE / "odczyt" / f"{name}.json").read_text(encoding="utf-8"))["read"]
        for k, r in enumerate(json.loads(path.read_text(encoding="utf-8"))["rows"]):
            if r["lines"]:
                continue
            found = []
            for key, lines in read.items():
                if r["start"] <= float(key) * 1000 < r["end"]:
                    latin = [v for v in lines if not stol.JAPANESE.search(v["text"]) and LATIN.search(v["text"])]
                    if latin:
                        found.append((sum(len(v["text"]) for v in latin), key, latin))
            if found:
                _, key, latin = max(found, key=lambda v: v[0])
                out.append(dict(film=name, row=k, series=f["series"], pl=r["pl"], at=key, latin=[v["text"] for v in latin], boxes=[v["points"] for v in latin]))
    return out


if __name__ == "__main__":
    rows, per = candidates(), int(sys.argv[2]) if len(sys.argv) > 2 else 35
    (baza.HERE / "lacina.json").write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    for page in range(0, len(rows), per):
        pictures = []
        for r in rows[page:page + per]:
            p = baza.frame(r["film"], float(r["at"])).copy()
            pen = ImageDraw.Draw(p)
            for q in r["boxes"]:
                pen.polygon([tuple(v) for v in q], outline=(255, 0, 0), width=7)
            pictures.append(p)
        baza.sheet(pictures, [f"{n}. {r['film']}/{r['row']} {r['pl'][:26]} | {' / '.join(r['latin'])[:28]}".replace("\n", " ") for n, r in enumerate(rows[page:page + per], page)], 5, str(baza.HERE / f"{sys.argv[1]}-{page // per + 1}.jpg"), cell=500, quality=82)
    print(len(rows))
