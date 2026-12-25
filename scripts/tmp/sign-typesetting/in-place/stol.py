"""Bench of the pairing trial: samples, scenes, sign groups, readings of the clean frames."""
from typing import Final
import copy
import functools
import hashlib
import json
import random
import re
import subprocess
import sys
from pathlib import Path

HERE: Final = Path(__file__).resolve().parent
"""Folder of this script."""
OLD: Final = HERE.parent / "szyldy-ladniejsze"
"""Folder of the earlier trial."""
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE), str(OLD)]
import baza
import numpy as np

baza.CACHE, baza.FONTS = HERE / "klatki", HERE / "fonty"
baza.CACHE.mkdir(exist_ok=True)
import auto
import silnik

auto.PLACED = True
OCR: Final = HERE / "ocr.json"
"""File with the readings of the screen, kept on disk."""
OCR_PYTHON: Final = str(Path(__file__).resolve().parents[4].parent / "OneOCR/.venv/Scripts/python.exe")
"""Python of the OCR environment."""
JAPANESE: Final = re.compile(r"[\u3040-\u30ff\u3400-\u9fff々〆]")
"""Kana and kanji, the mark of a Japanese text."""
LATIN: Final = re.compile(r"[A-Za-z]{3,}")
"""Words of at least three Latin letters."""
FPS: Final = 24000 / 1001
"""Frame rate of the films."""


# ── Signs ─────────────────────────────────────────────────────────────────────
@functools.cache
def index():
    rows = {}
    for r in json.loads((OLD / "spis.json").read_text(encoding="utf-8")):
        rows.setdefault(r["file"][:3], {})[r["i"]] = r
    return rows


@functools.cache
def subs_of(name):
    return baza.today(name)


@functools.cache
def events_of(name):
    return baza.spoken_free(subs_of(name))


def spot(raw):
    found = re.search(r"\\(?:pos|move)\(\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)", raw)
    return (float(found[1]), float(found[2])) if found else None


def same_place(name, a, b):
    if a is None or b is None:
        return a is b
    return np.hypot(a[0] - b[0], a[1] - b[1]) < 12 * int(subs_of(name).info.get("PlayResY", 360)) / 360


def signs_at(name, t):
    """Signs on screen at a moment: events with one text at one place are one sign, also when they follow each other."""
    ms, groups = t * 1000, []
    rows = {i: r for i, r in index()[name].items() if not r["draw"] and not r["song"] and r["pl"].strip()}
    for i, r in rows.items():
        if not r["start"] <= ms < r["end"]:
            continue
        here = spot(r["raw"])
        mate = next((g for g in groups if g["pl"] == r["pl"] and same_place(name, here, g["spot"])), None)
        if mate:
            mate["events"].append(i)
        else:
            groups.append(dict(events=[i], now=[], pl=r["pl"], src=r["src"], spot=here))
    for g in groups:
        g["now"] = list(g["events"])
        start, end = min(rows[i]["start"] for i in g["events"]), max(rows[i]["end"] for i in g["events"])
        joined = True
        while joined:
            joined = False
            for i, r in rows.items():
                if i not in g["events"] and r["pl"] == g["pl"] and r["start"] <= end + 60 and r["end"] >= start - 60 and same_place(name, spot(r["raw"]), g["spot"]):
                    g["events"].append(i)
                    start, end, joined = min(start, r["start"]), max(end, r["end"]), True
        g["start"], g["end"] = start / 1000, end / 1000
    return groups


# ── Samples ───────────────────────────────────────────────────────────────────
def item(s):
    return f"{s['file'][:3]}:{s['i']}"


@functools.cache
def final():
    """The 150 signs of the earlier trial; one of them shows nothing on its frame."""
    return auto.sample(150)


@functools.cache
def rest(seed=7):
    """Placed signs that the final sample does not touch: no common sign, text or scene."""
    texts, scenes, pick, groups = {s["pl"] for s in final()}, final(), random.Random(seed), []
    shots = [s for s in json.loads((OLD / "ujecia.json").read_text(encoding="utf-8")) if "\\pos" in s["raw"]]
    for _, numbers in auto.SERIES:
        ours = [s for s in shots if int(s["file"][:3]) in numbers and not auto.STAFF.search(s["pl"]) and s["end"] - s["start"] > 700 and s["pl"] not in texts
                and not any(f["file"] == s["file"] and f["start"] < s["end"] and s["start"] < f["end"] for f in scenes)]
        pick.shuffle(ours)
        groups.append(ours)
    out, seen = [], set()
    while any(groups):
        for g in groups:
            while g:
                s = g.pop()
                if s["pl"] not in seen:
                    seen.add(s["pl"])
                    out.append(s)
                    break
    return out


# ── Readings ──────────────────────────────────────────────────────────────────
def read(pictures):
    """OneOCR lines of the given pictures, {path: [{text, points, words}]}; done in its own environment."""
    if not pictures:
        return {}
    listing = HERE / f"ocr-{hashlib.sha1(''.join(map(str, pictures)).encode()).hexdigest()[:8]}.txt"
    listing.write_text("\n".join(map(str, pictures)), encoding="utf-8")
    try:
        done = subprocess.run([OCR_PYTHON, str(HERE / "czytaj.py"), str(listing)], capture_output=True, check=True)
    finally:
        listing.unlink()
    return json.loads(done.stdout.decode("utf-8"))


def key(name, t):
    return f"{name}:{t:.3f}"


def clean_path(name, t):
    baza.frame(name, t)
    return str(baza.CACHE / (hashlib.sha1(f"{name}{t:.3f}1920".encode()).hexdigest()[:16] + ".png"))


def readings(scenes=()):
    """Readings of the clean frames of (film, moment) scenes, kept on disk."""
    known = json.loads(OCR.read_text(encoding="utf-8")) if OCR.exists() else {}
    paths = {clean_path(*s): key(*s) for s in dict.fromkeys(scenes) if key(*s) not in known}
    if paths:
        known.update({paths[path]: lines for path, lines in read(list(paths)).items()})
        OCR.write_text(json.dumps(known, ensure_ascii=False), encoding="utf-8")
    return known


def japanese(lines):
    return [n for n, r in enumerate(lines) if JAPANESE.search(r["text"])]


def latin(text):
    """Whether a line holds a word in Latin letters and no Japanese one."""
    return bool(LATIN.search(text)) and not JAPANESE.search(text)


# ── Drawing ───────────────────────────────────────────────────────────────────
def draw(name, t, subs, width=1920, frames=1, rate=24):
    """The subtitles alone on black, exact colors."""
    place, high = baza.fonts_of(name), width * 9 // 16
    text = subs.to_string("ass")
    file = baza.CACHE / f"d-{hashlib.sha1((text + str(t) + name + str(width)).encode()).hexdigest()[:16]}.ass"
    file.write_text(text, encoding="utf-8")
    done = subprocess.run([baza.FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", f"color=black:s={width}x{high}:r={rate},format=gbrp", "-vf", f"setpts=PTS+{t}/TB,subtitles={file.name}:fontsdir={place.name}", "-frames:v", str(frames), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], cwd=baza.CACHE, capture_output=True)
    file.unlink()
    if not done.stdout:
        raise RuntimeError(done.stderr.decode(errors="replace")[:400])
    a = np.frombuffer(done.stdout, np.uint8).reshape(-1, high, width, 3)
    return a[0] if frames == 1 else a


def bare(name):
    """A copy of today's file without events, in the exact colors."""
    subs = copy.copy(subs_of(name))
    subs.info = dict(subs.info)
    subs.info["YCbCr Matrix"] = "None"
    subs.events = []
    return subs


BARE: Final = re.compile(r"\\shad[\d.]+|\\[xy]?bord[\d.]+|\\\d?c&H[0-9A-Fa-f]+&?|\\\d?c(?=[\\}])|\\blur[\d.]+|\\be[\d.]+|\\fade?\([^)]*\)|\\\d?a(?:lpha)?&H[0-9A-Fa-f]+&?|\\r[^\\}]*")
"""Tags of color, outline, shadow and blur, removed for exact colors."""


def tone_of(n):
    return 40 + 5 * (n % 40), 40 + 5 * (n // 40), 250 - 5 * (n % 7)


def masks(name, t, groups):
    """Pixels of the letters of every sign, drawn in one go: each sign has a color of its own."""
    subs = bare(name)
    for n, g in enumerate(groups):
        r, gr, b = tone_of(n)
        for i in g["now"]:
            e = copy.copy(events_of(name)[i])
            e.text = f"{{\\bord0\\shad0\\blur0\\alpha&H00&\\1c&H{b:02X}{gr:02X}{r:02X}&}}" + BARE.sub("", e.text)
            subs.events.append(e)
    a = draw(name, t, subs).astype(int)
    return [np.abs(a - tone_of(n)).max(2) <= 2 for n in range(len(groups))]


def box_of(mask):
    y, x = np.where(mask)
    return (int(x.min()), int(y.min()), int(x.max()) + 1, int(y.max()) + 1) if len(x) else None
