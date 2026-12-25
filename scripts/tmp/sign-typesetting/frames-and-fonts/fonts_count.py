import collections, json, lab
s = json.loads((lab.HERE / "signs.json").read_text(encoding="utf-8"))
print(len(s), "displayed text events;", sum(x["sung"] for x in s), "sung", sum(x["karaoke"] for x in s), "karaoke")
print("missing Polish letters in the source font:")
c = collections.Counter((x["font"], x["missing"], "sung" if x["sung"] else "", "kara" if x["karaoke"] else "") for x in s if x["missing"] or not x["exact"])
for k, v in c.most_common(): print("  ", v, k, sorted({x["file"][:3] for x in s if x["font"] == k[0]})[:12])
import re
print("fonts drawn today (sign events):", collections.Counter("officina" if "(dialog" in (x.get("outstyle") or "") else "?" for x in s))
import pysubs2
drawn = collections.Counter()
for name in {x["file"] for x in s}:
    a = pysubs2.load(str(lab.HERE / "base" / name))
    for x in (x for x in s if x["file"] == name):
        e = a[x["i"]]; fn = re.findall(r"\\fn([^\\}]+)", e.text) or [a.styles[e.style].fontname]
        drawn[fn[0], x["karaoke"]] += 1
print("drawn today:", drawn.most_common())
plain = [x for x in s if not x["sung"] and not x["karaoke"]]
print("signs without songs:", len(plain), "distinct texts", len({(x["file"], x["source"]) for x in plain}))
for f, n in collections.Counter(x["font"] for x in plain).most_common(): print("  ", f, n, "files", len({x["file"] for x in plain if x["font"] == f}), "distinct", len({(x["file"], x["source"]) for x in plain if x["font"] == f}))
