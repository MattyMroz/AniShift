"""Pair the texts of whole episodes with the readings, one request an episode: pary.py <film> ... | all -> pary/NNN.json

A text row gets "at" (moment of the best answer), "lines" (numbers of the readings of that moment), "same" and "today" (its box now, 1920x1080).
"""
from typing import Final
import collections
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

import baza
import tekst
from loguru import logger

logger.remove()
import re

from anishift.services.fonts import FontIndex, system_font_paths
from anishift.services.subtitles.geometry import RenderProfile, screen_rects
from dzis import FONT, HERE, Path

JAPANESE: Final = re.compile(r"[\u3040-\u30ff\u3400-\u9fff々〆]")
"""Kana and kanji, the mark of a Japanese text."""
LATIN: Final = re.compile(r"[A-Za-z]{3,}")
"""Words of at least three Latin letters."""
FOLDER: Final = os.environ.get("PARY", "pary")
"""Folder of the pairs, from PARY."""
PROMPT = "C" if FOLDER == "pary" else "D"
"""The second folder holds pairs made with lines in Latin letters as well."""
FILMS: Final = json.loads((HERE / "filmy.json").read_text(encoding="utf-8"))
"""Films of the run with their files."""
RANK: Final = {"same": 3, "less": 2, "more": 2}
"""Weight of each way a pair of texts can compare."""


def box_of(points):
    return [min(x for x, _ in points), min(y for _, y in points), max(x for x, _ in points), max(y for _, y in points)]


def texts_of(name):
    return [r for r in json.loads((HERE / "napisy.json").read_text(encoding="utf-8")) if r["film"] == name]


def boxes_today(name, rows):
    """Box of every text as it stands today, measured by the program; the size of a capital comes with it."""
    fonts = FILMS[name]["fonts"]
    index = FontIndex.build((*(sorted(Path(fonts).glob("*")) if fonts else ()), *FONT.files), system_font_paths())
    subs = baza.pysubs2.load(str(HERE / "dzis" / f"{name}.ass"))
    profile = RenderProfile.from_subs(subs, index)
    events = [e for e in subs.events if e.type == "Dialogue"]
    kx, ky = 1920 / profile.play_res_x, 1080 / profile.play_res_y
    for r in rows:
        parts = [b for i in r["events"][:3] for b in screen_rects(events[i], events[i].text, profile)]
        r["today"] = [round(min(b.left for b in parts) * kx), round(min(b.top for b in parts) * ky), round(max(b.right for b in parts) * kx), round(max(b.bottom for b in parts) * ky)] if parts else None


def near(a, b):
    return max(abs(x - y) for x, y in zip(a, b)) < 14


def screens_of(name, rows):
    """Screens to ask about: a moment with the same texts and the same readings as the one before is left out."""
    read = json.loads((HERE / "odczyt" / f"{name}.json").read_text(encoding="utf-8"))["read"]
    out = []
    for key in sorted(read, key=float):
        t = float(key)
        lines = {n: dict(text=r["text"], box=box_of(r["points"]), conf=r["conf"]) for n, r in enumerate(read[key]) if JAPANESE.search(r["text"]) or (PROMPT == "D" and LATIN.search(r["text"]))}
        here = [k for k, r in enumerate(rows) if r["start"] <= t * 1000 < r["end"]]
        if not lines or not here:
            continue
        s = dict(t=t, key=key, lines=lines, texts=here, signs={tekst.mark_of(m): dict(en=rows[k]["src"], pl=rows[k]["pl"], box=rows[k]["today"] if rows[k]["where"] in ("przy", "srodek") else None) for m, k in enumerate(here)})
        if out and out[-1]["texts"] == here and len(out[-1]["lines"]) == len(lines):
            old = list(out[-1]["lines"].values())
            twin = sum(any(near(a["box"], b["box"]) and SequenceMatcher(None, a["text"], b["text"]).ratio() > 0.7 for b in old) for a in lines.values())
            if twin >= 0.8 * len(lines):
                if sum(r["conf"] for r in lines.values()) > sum(r["conf"] for r in old):
                    out[-1] = s
                continue
        out.append(s)
    return out


def plain(text):
    return "".join(c for c in text.casefold() if c.isalnum())


def doubt(pl, src, got, lines, mean):
    """Why a pair with a line in Latin letters is not taken: a name stays, a text that says the same already stays, and two scripts at once are not sure."""
    latin = [n for n in got if not JAPANESE.search(lines[n]["text"])]
    if not latin:
        return None
    if any(str(mean.get(str(n), "")).casefold().startswith("name") for n in latin):
        return "nazwa albo logo"
    if len(latin) < len(got):
        return "japoński i łaciński naraz"
    text = plain(" ".join(lines[n]["text"] for n in got))
    return "to samo stoi na ekranie" if max(SequenceMatcher(None, text, plain(v), autojunk=False).ratio() for v in (pl, src) if v) > 0.75 and SequenceMatcher(None, text, plain(pl), autojunk=False).ratio() > 0.75 else None


def one(name):
    target = HERE / FOLDER / f"{name}.json"
    if target.exists():
        return json.loads(target.read_text(encoding="utf-8"))
    rows = texts_of(name)
    boxes_today(name, rows)
    screens = screens_of(name, rows)
    answers, usage = tekst.pair(screens, PROMPT, 110, "") if screens else ([], [])
    for r in rows:
        r.update(at=None, lines=[], same=None, screens=0, doubts=[])
    for s, a in zip(screens, answers):
        for (mark, _), k in zip(s["signs"].items(), s["texts"]):
            r = rows[k]
            r["screens"] += 1
            got, same = tekst.picked(a, mark, s["lines"])
            why = doubt(r["pl"], r["src"], got, s["lines"], (a or {}).get("mean") or {}) if got else None
            if why:
                r["doubts"].append([s["key"], why, same, [s["lines"][n]["text"] for n in got]])
                continue
            if got and RANK.get(same, 0) > RANK.get(r["same"], 0):
                r.update(at=s["key"], lines=got, same=same, ja=" ".join(s["lines"][n]["text"] for n in got), mean=" ".join(str(((a or {}).get("mean") or {}).get(str(n), "")) for n in got))
    out = dict(film=name, usage=usage, screens=len(screens), rows=rows)
    target.write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    return out


if __name__ == "__main__":
    (HERE / FOLDER).mkdir(exist_ok=True)
    names = sys.argv[1:] if sys.argv[1] != "all" else [n for n in FILMS if (HERE / "odczyt" / f"{n}.json").exists()]
    with ThreadPoolExecutor(3) as pool:
        done = list(pool.map(one, names))
    c = collections.Counter()
    for d in done:
        for r in d["rows"]:
            c[r["same"] or ("no Japanese on the screen" if not r["screens"] else "none")] += 1
    print(len(done), "films", sum(len(d["usage"]) for d in done), "requests", c, "all requests", tekst.spent(), "most seconds", max((sum(u["s"] for u in d["usage"]) for d in done), default=0))
