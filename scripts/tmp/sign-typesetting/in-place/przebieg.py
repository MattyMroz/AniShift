"""Run the ladder on whole films: przebieg.py <label> <film> ... | robocza | kontrolna -> wynik-<label>.json, nowe-<label>/NNN.ass

Decide every text, draw the new frames, read them with OCR and take back every text that cannot be read there.
"""
from typing import Final
import collections
import json
import pickle
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from difflib import SequenceMatcher

import baza
import drabina
import nowy
import numpy as np
import stol
from silnik import Place

HERE: Final = baza.HERE
"""Folder of this script."""


def films_of(word):
    if word not in ("robocza", "kontrolna"):
        return [word]
    series = json.loads((HERE / "podzial.json").read_text(encoding="utf-8"))[word]
    return [n for n, f in baza.films().items() if f["series"] in series and (HERE / "pary" / f"{n}.json").exists()]


def store(label, name):
    return baza.CACHE / f"wybor-{label}-{name}.pkl"


def picture(label, name, t):
    return baza.CACHE / f"po-{label}-{name}-{t:.3f}.png"


def one(job):
    label, name = job
    began = time.time()
    rows = pickle.loads(store(label, name).read_bytes()) if "--dalej" in sys.argv else drabina.decide(name)[1]
    pictures = draw(label, name, rows)
    store(label, name).write_bytes(pickle.dumps(rows))
    return name, rows, pictures, time.time() - began


def draw(label, name, rows, only=None):
    """New frames of every moment with a taken text; the same file serves all of them."""
    taken = [r for r in rows if r["rung"] < 4 and (only is None or r["t"] in only)]
    if not taken:
        return []
    s, out = drabina.written(name, rows), []
    for t in sorted({r["t"] for r in taken}):
        moment = next((r for r in taken if r["t"] == t))
        path = picture(label, name, t)
        baza.frame(name, t, s.subs).save(path)
        out.append(str(path))
    return out


def readable(r, lines):
    """Likeness of the Polish text and the words read at its place."""
    want = nowy.plain(r["pl"]).lower()
    if r["rung"] == 1:
        zone = np.zeros((1080, 1920), bool)
        for v in r["plan"]["plan"]["layouts"]:
            zone |= Place(nowy.region(v).grown(v.cap * 0.6, v.cap * 0.4)).mask((1920, 1080))
        zone = zone[1::3, 1::3]
    else:
        zone = drabina.region_of(r["plan"]) if r["rung"] == 3 else r["plan"]["mask"]
    got = []
    for line in lines:
        m = Place(line["points"]).mask((1920, 1080), -0.1 * Place(line["points"]).h, -0.1 * Place(line["points"]).h)[1::3, 1::3]
        if (m & zone).sum() > 0.4 * m.sum():
            got.append(line)
    got.sort(key=lambda line: (round(Place(line["points"]).center[1] / 30), Place(line["points"]).center[0]))
    text = nowy.plain("".join(v["text"] for v in got)).lower()
    match = SequenceMatcher(None, want, text, autojunk=False)
    found = sum(b.size for b in match.get_matching_blocks()) / max(1, len(want))
    return round(found, 2), " ".join(v["text"] for v in got)[:80]


def main(label, names):
    began = time.time()
    films = [n for w in names for n in films_of(w)]
    if label != "kontrolna" and set(films) & set(films_of("kontrolna")):
        raise SystemExit("a film of the control part in a working run")
    known = {n: json.loads((HERE / "odczyt" / f"{n}.json").read_text(encoding="utf-8"))["seconds"] for n in films}
    with ProcessPoolExecutor(4) as pool:
        done = list(pool.map(one, [(label, n) for n in films]))
    listing = [p for _, _, pictures, _ in done for p in pictures]
    after = stol.read(listing)
    out, backs = [], 0
    (HERE / f"nowe-{label}").mkdir(exist_ok=True)
    for name, rows, pictures, spent in done:
        redo = set()
        for r in rows:
            if r["rung"] < 4:
                r["read"] = readable(r, after.get(str(picture(label, name, r["t"])), []))
                if r["read"][0] < 0.62:
                    r.update(rung_was=r["rung"], rung=4, why="nie czyta się po zmianie")
                    redo.add(r["t"])
        if redo:
            backs += len(redo)
            draw(label, name, rows, redo)
            store(label, name).write_bytes(pickle.dumps(rows))
        if any(r["rung"] < 4 for r in rows):
            drabina.written(name, rows).save(HERE / f"nowe-{label}" / f"{name}.ass")
        for r in rows:
            out.append({k: v for k, v in r.items() if k != "plan"} | dict(series=baza.films()[name]["series"], lines=(r.get("plan") or {}).get("lines"), cap=round(float((r.get("plan") or {}).get("cap") or 0), 1)))
    summary = dict(seconds=round(time.time() - began, 1), films={n: dict(seconds=round(s, 1), ocr=known[n]) for n, _, _, s in done})
    (HERE / f"wynik-{label}.json").write_text(json.dumps(dict(summary=summary, rows=out), ensure_ascii=False, indent=0, default=lambda v: v.tolist() if hasattr(v, "tolist") else float(v)), encoding="utf-8")
    count = collections.Counter(baza.films()[n]["series"] for n in films)
    print(label, len(films), "films", len(out), "texts with Japanese, changed", sum(r["rung"] < 4 for r in out), dict(collections.Counter(r["rung"] for r in out)), "seconds", summary["seconds"], "slowest", max((v["seconds"], k) for k, v in summary["films"].items()))
    for series, n in count.items():
        ours = [r for r in out if r["series"] == series]
        print(f"  {series:16} films {n:2} texts/film {len(ours) / n:5.1f} changed/film {sum(r['rung'] < 4 for r in ours) / n:5.1f}")
    print(collections.Counter(r["why"] for r in out if r["rung"] == 4).most_common())


if __name__ == "__main__":
    main(sys.argv[1], [w for w in sys.argv[2:] if w != "--dalej"])
