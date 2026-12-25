"""Run the whole decision on a sample: proba.py <sample> [prompt] -> wynik-<sample>.json and pictures in klatki/

Judge every sign, write the accepted ones, read the new picture with OCR and take back every sign that does not read well.
"""
import collections
import json
import pickle
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from difflib import SequenceMatcher

import stol
import nowy
import numpy as np
from PIL import Image
from silnik import Place


def store(sample, n):
    return stol.baza.CACHE / f"decyzje-{sample.replace(':', '-')}-{n}.pkl"


def picture(sample, n):
    return stol.baza.CACHE / f"po-{sample.replace(':', '-')}-{n}.png"


def draw(sample, n, scene, decisions):
    s, cost = nowy.written(scene, decisions)
    stol.baza.frame(scene["film"], scene["t"], s.subs).save(picture(sample, n))
    for d in decisions:
        if d["sign"] in cost:
            d["cost"] = cost[d["sign"]]


def one(job):
    sample, n, scene, lines = job
    began = time.time()
    decisions = nowy.judge(scene, lines)
    if any(not d["why"] for d in decisions):
        draw(sample, n, scene, decisions)
    store(sample, n).write_bytes(pickle.dumps((scene, decisions)))
    return n, time.time() - began, any(not d["why"] for d in decisions)


def readback(d, lines, others):
    """Doubt from reading the new picture: the Polish text must be there and nothing Japanese may stay."""
    want = nowy.plain("".join(d["plan"]["text"])).lower()
    zone = np.zeros((1080, 1920), bool)
    for v in d["plan"]["layouts"]:
        zone |= Place(nowy.region(v).grown(v.cap * 0.6, v.cap * 0.4)).mask((1920, 1080))
    got, left = [], ""
    for r in lines:
        p = Place(r["points"])
        x, y = np.clip(p.center.astype(int), 0, (1919, 1079))
        m = p.mask((1920, 1080), -0.1 * p.h, -0.1 * p.h)
        if zone[y, x] or (m & zone).sum() > 0.5 * m.sum():
            got.append(r["text"])
        if stol.JAPANESE.search(r["text"]) and (m & d["plan"]["covered"]).sum() > 0.1 * m.sum() and not (m & others).sum() > 0.5 * m.sum():
            left = r["text"]
    like = SequenceMatcher(None, want, nowy.plain("".join(got)).lower(), autojunk=False).ratio()
    d["raw"]["read"] = [round(like, 2), " ".join(got)[:80], left]
    return max(nowy.ramp("nie czyta się po zmianie", like), 1.0 if left else 0.0)


def again(job):
    sample, n, lines_after, lines = job
    scene, decisions = pickle.loads(store(sample, n).read_bytes())
    places = [Place(r["points"]) for r in lines]
    changed = False
    after = np.asarray(Image.open(picture(sample, n)).convert("RGB")) if any(not d["why"] for d in decisions) else None
    for d in decisions:
        if d["why"]:
            continue
        shown = max(nowy.seam(after, look) for look in d["plan"]["looks"])
        d["raw"]["seam"], d["doubts"]["widoczna łata"] = round(shown, 1), nowy.ramp("widoczna łata", shown)
        others = np.zeros((1080, 1920), bool)
        for k, p in enumerate(places):
            if k not in scene["signs"][d["sign"]]["answer"]["frames"]:
                others |= p.mask((1920, 1080), 0.1 * p.h, 0.1 * p.h)
        d["doubts"]["nie czyta się po zmianie"] = readback(d, lines_after, others)
        if nowy.total(d["doubts"]) >= nowy.LIMIT:
            d["why"], changed = max(("widoczna łata", "nie czyta się po zmianie"), key=d["doubts"].get), True
    if changed:
        nowy.clashes(scene, decisions, stol.masks(scene["film"], scene["t"], scene["signs"]))
        nowy.lists(decisions)
        if any(not d["why"] for d in decisions):
            draw(sample, n, scene, decisions)
    store(sample, n).write_bytes(pickle.dumps((scene, decisions)))
    rows = []
    for d in decisions:
        g = scene["signs"][d["sign"]]
        rows.append(dict(scene=n, sign=d["sign"], film=scene["film"], t=scene["t"], event=g["events"][0], chosen=sorted(set(g["events"]) & set(scene["chosen"])), pl=" ".join(g["pl"].split()), why=d["why"], box=g["box"],
                         doubts={k: round(v, 2) for k, v in d["doubts"].items() if v > 0}, sum=round(nowy.total(d["doubts"]), 2), raw=d.get("raw"), face=(d["plan"] or {}).get("face"), cost=d.get("cost"), span=d.get("span")))
    return rows


def main(sample, prompt="B"):
    began = time.time()
    scenes = json.loads((stol.HERE / f"para-{sample.replace(':', '-')}-{prompt}.json").read_text(encoding="utf-8"))["scenes"]
    known = stol.readings()
    lines = [known[stol.key(c["film"], c["t"])] for c in scenes]
    with ProcessPoolExecutor(4) as pool:
        done = list(pool.map(one, [(sample, n, c, lines[n]) for n, c in enumerate(scenes)]))
        fresh = [n for n, _, yes in done if yes]
        after = stol.read([str(picture(sample, n)) for n in fresh])
        rows = [r for part in pool.map(again, [(sample, n, after.get(str(picture(sample, n)), []), lines[n]) for n in range(len(scenes))]) for r in part]
    out = dict(seconds=round(time.time() - began, 1), slowest=round(max(s for _, s, _ in done), 1), rows=rows)
    (stol.HERE / f"wynik-{sample.replace(':', '-')}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for label, part in (("all signs", rows), ("chosen", [r for r in rows if r["chosen"]])):
        print(sample, label, len(part), "accepted", sum(not r["why"] for r in part), collections.Counter(r["why"] or "TAK" for r in part).most_common())
    print("seconds", out["seconds"], "slowest scene", out["slowest"])


if __name__ == "__main__":
    main(*sys.argv[1:3])
