"""Signs of one series: the picture, Shisha, today and new: shisha_obok.py <label> <out.png> [--spis]

Only the signs are drawn, without the dialogue. The typefaces of Shisha (Quando, HebarRounded PL) are not on the disk, so near ones stand in for them.
"""
from typing import Final
import os
import copy
import json
import pickle
import sys

import baza
import przebieg
import wmiejscu
from PIL import Image, ImageDraw, ImageFont

SERIES: Final = os.environ.get("SIGN_TRIAL_SERIES", "series")
"""Start of the file names of the series, from SIGN_TRIAL_SERIES."""
THEIRS: Final = baza.SCRATCH / f"big-features/shisha-{SERIES}"
"""Folder of the fansub files of the series."""
STAND_IN: Final = {"Quando": "Georgia", "HebarRounded PL": "Arial Rounded MT Bold PL"}
"""Near typeface for each fansub typeface that is not on the disk."""
FILMS: Final = {6: "036", 7: "037", 8: "038", 9: "039", 10: "040", 11: "041", 12: "042", 13: "043"}
"""Episode number mapped to the film number."""
WIDE, HIGH, HEAD, LINE = 640, 360, 48, 38


def theirs(episode):
    subs = baza.pysubs2.load(str(THEIRS / f"{SERIES}-s02e{episode:02d}.ass"))
    subs.events = [e for e in subs.events if e.type == "Dialogue" and e.style == "Znaki"]
    for e in subs.events:
        for name, other in STAND_IN.items():
            e.text = e.text.replace(f"\\fn{name}", f"\\fn{other}")
    return subs


def ours(name, subs, rows, events):
    """The file with the events of the signs only."""
    out = copy.copy(subs)
    keep = {i for r in rows for i in r["events"]}
    out.events = [e for n, e in enumerate(events) if n in keep and e.type == "Dialogue"] + [e for e in subs.events if e.style == "Czysty"]
    return out


def main(label, out):
    page_rows = []
    for episode, name in FILMS.items():
        rows = json.loads(baza.pairs(name).read_text(encoding="utf-8"))["rows"]
        found = pickle.loads(przebieg.store(label, name).read_bytes())
        shisha, today, new = theirs(episode), baza.today(name), wmiejscu.written(name, found)
        a, b = ours(name, today, rows, baza.spoken_free(today)), ours(name, new.subs, rows, new.rows)
        for k, r in enumerate(rows):
            mine = [e for e in shisha.events if min(e.end, r["end"]) - max(e.start, r["start"]) > 0.5 * (r["end"] - r["start"])]
            if not mine:
                continue
            result = next((v for v in found if v["row"] == k), None)
            t = result["t"] if result else (r["start"] + r["end"]) / 2000
            fade = result["plan"].fade[0] / 1000 if result and result["rung"] < 4 else 0
            t = min(max(t, r["start"] / 1000 + max(0.3, fade + 0.05)), r["end"] / 1000 - 0.1)
            page_rows.append(dict(episode=episode, film=name, row=k, t=t, pl=r["pl"], theirs=" / ".join(e.plaintext for e in mine), shift=[mine[0].start - r["start"], mine[0].end - r["end"]], face=" i ".join(sorted({v for v in STAND_IN for e in mine if STAND_IN[v] in e.text})),
                                  result=result, frames=[baza.frame(name, t), baza.frame(name, t, shisha), baza.frame(name, t, a), baza.frame(name, t, b)]))
    page_rows.sort(key=lambda r: ("Odcinek" not in r["theirs"], r["episode"], r["t"]))
    big, small = ImageFont.truetype(baza.LABEL, 25), ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 21)
    page = Image.new("RGB", (4 * WIDE + 5 * 10, HEAD + len(page_rows) * (HIGH + LINE + 10)), (18, 18, 22))
    pen = ImageDraw.Draw(page)
    for n, title in enumerate(("oryginał", "Shisha (krój zastępczy)", "dziś u nas", "nowe")):
        pen.text((10 + n * (WIDE + 10) + 4, 8), title, font=big, fill=(255, 214, 102))
    for n, r in enumerate(page_rows):
        y = HEAD + n * (HIGH + LINE + 10)
        for k, f in enumerate(r["frames"]):
            page.paste(f.resize((WIDE, HIGH), Image.LANCZOS), (10 + k * (WIDE + 10), y))
        v = r["result"]
        state = "nowe: w miejscu" if v and v["rung"] < 4 else f"nowe: jak dziś ({v['why']})" if v else "nowe: jak dziś (bez pary)"
        text = f"{n + 1}. E{r['episode']:02d}  Shisha: „{r['theirs']}” ({r['face']}, tu zastępczy)  |  u nas: „{r['pl']}”  |  {state}"
        while pen.textlength(text, font=small) > page.width - 30:
            text = text[:-2] + "…"
        pen.text((14, y + HIGH + 4), text, font=small, fill=(230, 230, 230))
        print(r["episode"], r["film"], r["row"], "t", round(r["t"], 2), "shift ms", r["shift"], "|", r["theirs"], "|", r["pl"], "|", state, v and v.get("parts"), v and v.get("face"), v and v.get("cap"))
    page.save(baza.HERE.parent / "raport" / out, optimize=True)


if __name__ == "__main__":
    main(*sys.argv[1:3])
