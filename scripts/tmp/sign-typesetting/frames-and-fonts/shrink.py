"""Try panels cut to the source margins around the Polish text and look at the strips this would uncover."""
import json
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pysubs2
import lab
lab.quiet()
from anishift.services.subtitles import fitting as F
from anishift.services.subtitles.fuzzy import rise, fall

rows = [r for r in json.loads((lab.HERE / "drawings.json").read_text(encoding="utf-8")) if r["box"] and r["texts"] and r["box"] == r["was"]]
u = lambda qs: (min(q[0] for q in qs), min(q[1] for q in qs), max(q[2] for q in qs), max(q[3] for q in qs))
out = lab.HERE / "shrink"; out.mkdir(exist_ok=True)


def strips(r):
    w = r["box"]; s, p = u([t["src"] for t in r["texts"]]), u([t["pl"] for t in r["texts"]])
    cut = ((s[2] - s[0]) - (p[2] - p[0])) / 2
    if cut <= 1:
        return None
    new = (w[0] + cut, w[1], w[2] - cut, w[3])
    k = 1920 / r["canvas"][0]; found = []
    for f in (0.1, 0.3, 0.5, 0.7, 0.9):
        a = np.asarray(lab.frame(r["file"], (r["start"] + f * (r["end"] - r["start"])) / 1000), float)
        for x0, x1, near in ((w[0], new[0], (w[0] - 8, w[0])), (new[2], w[2], (w[2], w[2] + 8))):
            y0, y1 = int(w[1] * k), int(w[3] * k)
            part = a[y0:y1, max(0, int(x0 * k)):int(x1 * k)]; beside = a[y0:y1, max(0, int(near[0] * k)):int(near[1] * k)]
            if part.size == 0 or beside.size == 0 or part.shape[1] < 3: continue
            edges = np.abs(np.diff(part.mean(2), axis=0)).mean() + np.abs(np.diff(part.mean(2), axis=1)).mean()
            rough = float(part.mean(2).std()); apart = float(np.abs(part.mean((0, 1)) - beside.mean((0, 1))).max())
            found.append((edges, rough, apart))
    if not found: return None
    e, g, d = np.array(found).max(0)
    smooth = min(fall(e, 1.5, 5), fall(g, 6, 20)); agrees = fall(d, 8, 30)
    return {"file": r["file"], "i": r["i"], "cut": 2 * cut / (w[2] - w[0]), "new": new, "edges": e, "std": g, "apart": d, "allowed": bool(min(smooth, agrees) >= 0.5), "start": r["start"], "end": r["end"], "polish": r["texts"][0]["polish"], "source": r["texts"][0]["source"], "font": "panel"}


if __name__ == "__main__":
    with ThreadPoolExecutor(5) as pool:
        done = [d for d in pool.map(strips, rows) if d]
    much = [d for d in done if d["cut"] >= 0.1]
    print("panels", len(rows), "text narrower", len(done), "by a tenth of the panel", len(much), "strips smooth", sum(d["allowed"] for d in done), "of them wide", sum(d["allowed"] for d in much))
    for name in {d["file"] for d in much}:
        subs = pysubs2.load(str(lab.HERE / "panel" / name)); profile = F.RenderProfile.from_subs(subs, None) if hasattr(F, "RenderProfile") else None
        from anishift.services.subtitles.geometry import RenderProfile
        profile = RenderProfile.from_subs(subs, None)
        for d in (d for d in much if d["file"] == name):
            subs[d["i"]].text = F._resized(subs[d["i"]].text, F._panel(d["i"], subs[d["i"]], profile), F.Rect(*d["new"]))
        subs.save(str(out / name))
    (lab.HERE / "shrinkchanged.json").write_text(json.dumps(much, ensure_ascii=False, indent=1), encoding="utf-8")
    for d in sorted(much, key=lambda d: -d["cut"])[:30]: print(d["file"], d["i"], f"cut={d['cut']:.2f} edges={d['edges']:.1f} std={d['std']:.1f} apart={d['apart']:.0f}", d["allowed"])
