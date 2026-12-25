"""How many texts of the screen have their Japanese text in the picture and stand away from it: licz.py -> etap1.json"""
from typing import Final
import collections
import json

import baza
from pary import FILMS, box_of

HERE: Final = baza.HERE
"""Folder of this script."""


def gap(a, b):
    """Empty space between two boxes in pixels, 0 when they touch."""
    dx, dy = max(a[0] - b[2], b[0] - a[2], 0), max(a[1] - b[3], b[1] - a[3], 0)
    return (dx * dx + dy * dy) ** 0.5


def rows():
    out = []
    for name in FILMS:
        path = HERE / "pary" / f"{name}.json"
        if not path.exists():
            continue
        read = json.loads((HERE / "odczyt" / f"{name}.json").read_text(encoding="utf-8"))["read"]
        for r in json.loads(path.read_text(encoding="utf-8"))["rows"]:
            if r["lines"]:
                boxes = [box_of(read[r["at"]][n]["points"]) for n in r["lines"]]
                r["ja_box"] = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]
                small = sorted(min(b[2] - b[0], b[3] - b[1]) for b in boxes)[len(boxes) // 2]
                r["size"], r["gap"] = small, gap(r["today"], r["ja_box"]) if r["today"] else 999
                r["near"] = r["gap"] < 1.5 * small + 20
            out.append(r)
    return out


if __name__ == "__main__":
    texts = rows()
    films = collections.Counter(f["series"] for f in FILMS.values())
    table, kinds = collections.defaultdict(collections.Counter), collections.Counter()
    for r in texts:
        c = table[r["series"]]
        c["texts"] += 1
        group = "podpis bez miejsca" if r["kind"] == "podpis" and r["where"] != "przy" else "szyld na gorze" if r["where"] == "gora" else "szyld na dole" if r["where"] == "dol" else "szyld ustawiony"
        state = "brak japonskiego" if not r["lines"] else "przy tekscie" if r["near"] else "daleko"
        kinds[group, state] += 1
        c[state] += 1
    print(f"{'series':16} odc  napisy | z japonskim | daleko od niego | przy nim   (na odcinek)")
    worth = 0
    for title, c in sorted(table.items(), key=lambda x: -x[1]["daleko"] / films[x[0]]):
        n = films[title]
        worth += c["daleko"] / n >= 5
        print(f"{title:16} {n:3} {c['texts'] / n:7.1f} {(c['daleko'] + c['przy tekscie']) / n:10.1f} {c['daleko'] / n:12.1f} {c['przy tekscie'] / n:12.1f}")
    print("series with texts", len(table), "with 5 or more far texts an episode", worth, "with 5 or more Japanese", sum((c["daleko"] + c["przy tekscie"]) / films[t] >= 5 for t, c in table.items()))
    for key, n in sorted(kinds.items()):
        print(*key, n)
    (HERE / "etap1.json").write_text(json.dumps(texts, ensure_ascii=False, indent=0), encoding="utf-8")
