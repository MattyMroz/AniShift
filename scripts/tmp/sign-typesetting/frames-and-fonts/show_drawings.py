import json, lab
rows = json.loads((lab.HERE / "drawings.json").read_text(encoding="utf-8"))
gone = json.loads((lab.HERE / "missing.json").read_text(encoding="utf-8"))
for r in rows:
    b = r["box"]; w = r["was"]
    f = lambda q: "-" if q is None else " ".join(f"{v:.0f}" for v in q)
    print(r["file"][:3], r["i"], f"{r['start']/1000:.1f}+{(r['end']-r['start'])/1000:.1f}", r["canvas"], "L", r["layer"], "WAS", f(w), "NOW", f(b), r["text"][:150])
    for t in r["texts"]:
        print("     ", t["i"], t["share"], "GONE" if t["source"] in gone else "", "src", f(t["src"]), "pl", f(t["pl"]), repr(t["source"][:60]), "|", repr(t["polish"][:60]))
