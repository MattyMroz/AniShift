"""What changed in the pairs when lines in Latin letters came in: lacina_pary.py (run with PARY=pary-l)"""
import json

import baza
import stol

taken = {(r["film"], r["row"]) for r in json.loads((baza.HERE / "wynik-n.json").read_text(encoding="utf-8"))["rows"] if r["rung"] < 4}
count = dict(films=0, rows=0, same=0, lost=0, new=0, other=0)
for path in sorted((baza.HERE / "pary-l").glob("*.json")):
    name = path.stem
    old = json.loads((baza.HERE / "pary" / path.name).read_text(encoding="utf-8"))["rows"]
    new = json.loads(path.read_text(encoding="utf-8"))["rows"]
    read = json.loads((baza.HERE / "odczyt" / path.name).read_text(encoding="utf-8"))["read"]
    count["films"] += 1
    for k, (a, b) in enumerate(zip(old, new)):
        count["rows"] += 1
        words = lambda r: sorted(read[r["at"]][n]["text"] for n in r["lines"]) if r["lines"] else []
        x, y = words(a), words(b)
        mark = "*IN PLACE*" if (name, k) in taken else ""
        latin = [t for t in y if stol.latin(t)]
        if latin:
            print("LATIN ", name, k, repr(b["pl"][:44]), "->", y, b["same"], "|", b.get("mean", "")[:50], mark)
        if b["doubts"]:
            print("DOUBT ", name, k, repr(b["pl"][:44]), b["doubts"][:2], mark)
        kind = "same" if x == y and a["same"] == b["same"] else "lost" if x and not y else "new" if y and not x else "other"
        count[kind] += 1
        if kind != "same" and (mark or kind == "lost") and not latin:
            print(kind.upper(), name, k, repr(b["pl"][:40]), a["same"], x, "->", b["same"], y, mark)
print(count)
