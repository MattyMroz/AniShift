"""How much emptier each panel is than in the source, and how far its text moved off balance."""
import json, lab
from anishift.services.subtitles.fuzzy import rise
rows = [r for r in json.loads((lab.HERE / "drawings.json").read_text(encoding="utf-8")) if r["box"] and r["texts"]]
u = lambda qs: (min(q[0] for q in qs), min(q[1] for q in qs), max(q[2] for q in qs), max(q[3] for q in qs))
out = []
for r in rows:
    w, b = r["was"], r["box"]
    s, p = u([t["src"] for t in r["texts"]]), u([t["pl"] for t in r["texts"]])
    W, H = w[2] - w[0], w[3] - w[1]
    out.append(dict(id=f"{r['file'][:3]}-{r['i']}", grown=w != b, fill_w=(p[2] - p[0]) / W, src_w=(s[2] - s[0]) / W, fill_h=(p[3] - p[1]) / H, src_h=(s[3] - s[1]) / H,
                    off_x=((p[0] - b[0]) - (b[2] - p[2]) - ((s[0] - w[0]) - (w[2] - s[2]))) / 2 / W, off_y=((p[1] - b[1]) - (b[3] - p[3]) - ((s[1] - w[1]) - (w[3] - s[3]))) / 2 / H))
for o in sorted(out, key=lambda o: o["fill_w"] - o["src_w"]):
    print(o["id"], "GROWN" if o["grown"] else "", " ".join(f"{k}={v:.2f}" for k, v in o.items() if isinstance(v, float)))
n = len(out)
print(n, "panels; narrower text than source:", sum(o["fill_w"] < o["src_w"] - .02 for o in out), "by >10% of panel:", sum(o["fill_w"] < o["src_w"] - .1 for o in out), "by >20%:", sum(o["fill_w"] < o["src_w"] - .2 for o in out))
print("lower text:", sum(o["fill_h"] < o["src_h"] - .05 for o in out), "off balance x>3%", sum(abs(o["off_x"]) > .03 for o in out), "y>3%", sum(abs(o["off_y"]) > .03 for o in out), "grown", sum(o["grown"] for o in out))
print("source text fills <60% width:", sum(o["src_w"] < .6 for o in out), "polish <60%", sum(o["fill_w"] < .6 for o in out))
