"""Today's Polish subtitles of all 109 episodes from the track AniShift really uses, and the list of the texts of the screen.

dzis.py -> dzis/NNN.ass, filmy.json {film: mkv, series, source, fonts}, napisy.json (one row = one text at one place, with all its Dialogue events)
"""
from typing import Final
import collections
import json
import re
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import baza
from loguru import logger

logger.remove()
from anishift.services.fonts import system_font_paths
from anishift.services.subtitles import FontSources, classifier, layout_translated, visible_text
from anishift.services.subtitles.restyle import DialogueFont
from anishift.services.subtitles.service import _source_texts, _split_with
from anishift.services.subtitles.text import is_drawing
from pysubs2 import SSAStyle
from lista import STAFF, series_of, spot
from signs import chosen_of, info_of, proposal, read_track

HERE: Final = Path(__file__).resolve().parent
"""Folder of this script."""
TRACKS: Final = baza.SCRATCH / "szyldy/tracks"
"""Folder of the extracted subtitle tracks."""
READY: Final = baza.ROOT / "workspace/ready"
"""Folder with the finished episodes."""
BENCH: Final = HERE.parent / "szyldy-ladniejsze/dzis"
"""Folder of the earlier files of the same films."""
FONT: Final = DialogueFont.from_file(baza.ROOT / "external/fonts/video/ITC Officina Sans Std PL - Bold.ttf")
"""Typeface of the dialogue, used to lay out text."""


def folder_of(video):
    return TRACKS / re.sub(r"[^\w-]+", "_", video.stem)[:90]


def laid(track, folder):
    """The Polish track laid out by the program, as it is today: a caption keeps the look of dialogue."""
    split = track.split
    if track.path.suffix == ".srt":
        split.subs.info |= {"PlayResX": "640", "PlayResY": "360", "WrapStyle": "0", "ScaledBorderAndShadow": "yes"}
        split.subs.styles.setdefault("Default", SSAStyle())
    split = _split_with("ass", split.subs, [e for e in split.subs.events if e.type == "Dialogue"], split.decisions, split.verdicts)
    fonts = FontSources(tuple(sorted((folder / "fonts").glob("*"))) if (folder / "fonts").exists() else (), system_font_paths())
    return layout_translated(split, _source_texts(split), fonts=fonts, dialogue_font=FONT, own_text=True).subs


def one(job):
    name, video = job
    folder = folder_of(video)
    info = info_of(folder)
    chosen = chosen_of(info)
    track = read_track(folder / chosen["file"])
    out = HERE / "dzis" / f"{name}.ass"
    polish = chosen["language"] == "pol"
    if polish:
        laid(track, folder).save(str(out))
    else:
        shutil.copy(BENCH / f"{name}.ass", out)
    theirs = [e for e in baza.pysubs2.load(str(out)).events if e.type == "Dialogue"]
    if len(theirs) != len(track.dialogue):
        return name, None, f"events differ {len(theirs)} {len(track.dialogue)}"
    silent = proposal.never_read(track.split, track.decisions)
    rows, styles = [], track.split.subs.styles
    for i, (a, b) in enumerate(zip(track.dialogue, theirs)):
        if track.decisions[i] != "displayed" or is_drawing(a.text) or classifier.sung(a) or i in silent:
            continue
        pl, src = visible_text(b.text).strip(), visible_text(a.text).strip()
        if not any(c.isalnum() for c in pl) or STAFF.search(pl):
            continue
        n, here = classifier._alignment(a, styles.get(a.style)), spot(b.text)
        where = "przy" if here else "gora" if n in (7, 8, 9) else "dol" if n in (1, 2, 3) else "srodek"
        mate = next((r for r in rows if r["pl"] == pl and r["where"] == where and a.start <= r["end"] + 500 and a.end >= r["start"] - 500 and (here is None or abs(here[0] - r["spot"][0]) + abs(here[1] - r["spot"][1]) < 20)), None)
        if mate:
            mate["events"].append(i)
            mate["start"], mate["end"] = min(mate["start"], a.start), max(mate["end"], a.end)
        else:
            rows.append(dict(film=name, series=series_of(name), events=[i], start=a.start, end=a.end, kind="podpis" if track.split.decisions[i] == "spoken" else "szyld", where=where, spot=here, src=src, pl=pl))
    return name, dict(mkv=str(video), series=series_of(name), track=chosen["file"], polish=polish, fonts=str(folder / "fonts") if (folder / "fonts").exists() else None, minutes=round(info["duration"] / 60, 1)), rows


if __name__ == "__main__":
    (HERE / "dzis").mkdir(exist_ok=True)
    jobs = [(f"{n:03d}", v) for n, v in enumerate(sorted(READY.glob("*.mkv")))]
    for file, row in baza.INDEX.items():
        assert Path(row["mkv"]) == jobs[int(file[:3])][1], file
    films, texts = {}, []
    with ProcessPoolExecutor(4) as pool:
        for name, film, rows in pool.map(one, jobs):
            if film is None:
                print(name, rows)
                continue
            films[name] = film
            texts += rows
    (HERE / "filmy.json").write_text(json.dumps(films, ensure_ascii=False, indent=0), encoding="utf-8")
    (HERE / "napisy.json").write_text(json.dumps(texts, ensure_ascii=False, indent=0), encoding="utf-8")
    table, count = collections.defaultdict(collections.Counter), collections.Counter(f["series"] for f in films.values())
    for r in texts:
        table[r["series"]][f"{r['kind']} {r['where']}"] += 1
    for title, c in sorted(table.items(), key=lambda x: -sum(x[1].values()) / count[x[0]]):
        print(f"{title:16} odc {count[title]:2}  razem/odc {sum(c.values()) / count[title]:6.1f}  {dict(c)}")
    print(len(films), "films", len(texts), "texts", collections.Counter(f"{r['kind']} {r['where']}" for r in texts))
