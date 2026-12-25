"""List every text of the screen in the library: lista.py -> napisy.json

One row is one text at one place, with all its events. kind: "szyld" (displayed today) or "podpis" (capital caption that today counts as speech).
where: "przy" (the typesetter gave it a place), "gora" (top of the screen), "dol" (bottom, like dialogue).
"""
from typing import Final
import collections
import json
import re
import sys

import baza
import split_proposal
from loguru import logger

logger.remove()
sys.path.insert(0, str(baza.ROOT))
from anishift.services.subtitles import classifier, load_subtitles, split_subtitles, visible_text
from anishift.services.subtitles.text import is_drawing

SRC: Final = baza.SCRATCH / "sign-parts/src"
"""Folder of the source tracks."""
STAFF: Final = re.compile(r"Tłumacz|Translat|Timing|Editing|\bQC\b|Napisy:|Korekta|Edycja|Redakcja|Kontrola|kontrola|Ilustr|Illustr|Czas,|TŁUMACZ|KONTROLA|CZAS:|REDAKCJA|work of fiction|depictions of|LinkedIn|ILUSTR|fikcj", re.I)
"""Words that mark the credits of a release, not a text of the story."""
SERIES: Final = [("series-01", [*range(0, 6), 108]), ("series-02", [6]), ("series-03", [7]), ("series-04", range(8, 32)), ("series-05", range(32, 34)), ("series-06", [34, 35]), ("series-07", range(36, 44)), ("series-08", [44]),
          ("series-09", range(45, 51)), ("series-10", [51]), ("series-11", range(52, 54)), ("series-12", range(54, 59)), ("series-13", [59]), ("series-14", [60]), ("series-15", [61]), ("series-16", [62]), ("series-17", [63]), ("series-18", [64]),
          ("series-19", range(65, 77)), ("series-20", range(77, 81)), ("series-21", range(81, 92)), ("series-22", [92]), ("series-23", range(93, 103)), ("series-24", range(103, 107)), ("series-25", [107])]
"""Placeholder series names with the film numbers of each."""


def series_of(name):
    return next(title for title, numbers in SERIES if int(name) in numbers)


def spot(raw):
    found = re.search(r"\\(?:pos|move)\(\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)", raw)
    return (float(found[1]), float(found[2])) if found else None


def rows_of(name):
    src = load_subtitles(SRC / f"{name}.ass")
    split = split_subtitles(src, kind="ass")
    told = split_proposal.propose(split)
    silent = split_proposal.never_read(split, told.decisions)
    ours = [e for e in src.events if e.type == "Dialogue"]
    path = baza.HERE.parent / "szyldy-ladniejsze/dzis" / f"{name}.ass"
    if not path.exists():
        path = baza.Path(baza.film(name)).with_suffix(".pl.ass")
    theirs = [e for e in load_subtitles(path).events if e.type == "Dialogue"] if path.exists() else ours
    if len(theirs) != len(ours):
        print(name, "events differ", len(ours), len(theirs))
        return [], str(path)
    out = []
    for i, (a, b) in enumerate(zip(ours, theirs)):
        if told.decisions[i] != "displayed" or is_drawing(a.text) or classifier.sung(a) or i in silent:
            continue
        pl, text = visible_text(b.text).strip(), visible_text(a.text).strip()
        if not any(c.isalnum() for c in pl) or STAFF.search(pl):
            continue
        style = src.styles.get(a.style)
        n = classifier._alignment(a, style)
        here = spot(b.text)
        where = "przy" if here else "gora" if n in (7, 8, 9) else "dol" if n in (1, 2, 3) else "srodek"
        kind = "podpis" if split.decisions[i] == "spoken" else "szyld"
        mate = next((r for r in out if r["pl"] == pl and r["where"] == where and a.start <= r["end"] + 500 and a.end >= r["start"] - 500 and (here is None or abs(here[0] - r["spot"][0]) + abs(here[1] - r["spot"][1]) < 20)), None)
        if mate:
            mate["events"].append(i)
            mate["start"], mate["end"] = min(mate["start"], a.start), max(mate["end"], a.end)
        else:
            out.append(dict(film=name, series=series_of(name), events=[i], start=a.start, end=a.end, kind=kind, where=where, spot=here, src=text, pl=pl))
    return out, str(path)


if __name__ == "__main__":
    out, base = [], {}
    for file in sorted(baza.INDEX):
        rows, base[file[:3]] = rows_of(file[:3])
        out += rows
    (baza.HERE / "napisy.json").write_text(json.dumps(dict(rows=out, base=base), ensure_ascii=False, indent=0), encoding="utf-8")
    table = collections.defaultdict(collections.Counter)
    for r in out:
        table[r["series"]][f"{r['kind']} {r['where']}"] += 1
    films = collections.Counter(series_of(f[:3]) for f in baza.INDEX)
    for title, c in table.items():
        print(f"{title:16} odc {films[title]:2}  razem/odc {sum(c.values()) / films[title]:6.1f}  {dict(c)}")
    print(len(out), collections.Counter(f"{r['kind']} {r['where']}" for r in out))
