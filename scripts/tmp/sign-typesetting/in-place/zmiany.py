"""What the last tuning did: zmiany.py <old> <new>: causes of the refusals for motion, and every change of the texts placed before"""
import collections
import json
import sys

import baza
import kolor

old, new = ({(r["film"], r["row"]): r for r in json.loads((baza.HERE / f"wynik-{label}.json").read_text(encoding="utf-8"))["rows"]} for label in sys.argv[1:3])
moved = [k for k, r in old.items() if r["why"] == "obraz się rusza" and k[0] != "001"]
classes = collections.defaultdict(list)
for k in moved:
    r, c = new[k], new[k].get("czas")
    if c is None:
        name = "bez pomiaru"
    elif c["visible"] <= 0.12 * c["long"]:
        name = "nieruchomy, pojawia się później albo znika wcześniej" if c["absent"] > 0.09 else "nieruchomy, tylko się rozjaśnia albo gaśnie"
    else:
        name = "rusza się albo zmienia się obraz pod nim"
    classes[name].append((k, r["rung"], r["why"]))
print("refused for motion before:", len(moved))
for name, v in classes.items():
    print(f"  {name}: {len(v)}, now in place {sum(x[1] < 4 for x in v)}, reasons of the rest {collections.Counter(x[2] for x in v if x[1] == 4).most_common()}")
print("placed before", sum(r["rung"] < 4 for k, r in old.items() if k[0] != "001"), "now", sum(r["rung"] < 4 for k, r in new.items() if k[0] != "001"))
for k, a in old.items():
    b = new[k]
    if a["rung"] == 4 or k[0] == "001":
        continue
    if b["rung"] == 4:
        print("GONE", *k, a["pl"][:30], b["why"])
        continue
    diff = {f: (a.get(f), b.get(f)) for f in ("lines", "face", "cap") if a.get(f) != b.get(f)}
    time = [round((y - x) * 1000) for x, y in zip(a["span"], b["span"])]
    if max(map(abs, time)) > 90:
        diff["czas ms"] = time
    if b.get("pushed"):
        diff["pushed"] = True
    if kolor.far(b["ink"], b["raw"]) > 3:
        diff["kolor podbity"] = (b["raw"], b["ink"], round(kolor.far(b["ink"], b["raw"])))
    if diff:
        print("CHANGED", *k, a["pl"][:30], diff)
print("spans moved by up to two frames:", sum(1 for k, a in old.items() if a["rung"] < 4 and new[k]["rung"] < 4 and k[0] != "001" and 0 < max(abs(y - x) for x, y in zip(a["span"], new[k]["span"])) <= 0.09))
