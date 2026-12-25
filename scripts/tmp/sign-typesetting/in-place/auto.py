"""Give a random sample of signs both looks without any hand work: auto.py <count> -> auto.json, auto-soft-*.jpg, auto-cover-*.jpg"""
from typing import Final
import collections
import copy
import json
import random
import re
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor

import baza
import numpy as np
import okna
import silnik
from PIL import Image
from silnik import Look, Place, Script, contrast, spread

SERIES: Final = [("series-01", range(0, 6)), ("series-02", [6]), ("series-04", range(8, 32)), ("series-05", range(32, 34)), ("series-07", range(36, 44)), ("series-09", range(45, 51)), ("series-10", [51]), ("series-11", range(52, 54)), ("series-12", range(54, 59)), ("series-15", [61]), ("series-16", [62]), ("series-18", [64]), ("series-19", range(65, 77)), ("series-20", range(77, 81)), ("series-21", range(81, 92)), ("series-23", range(93, 103)), ("series-24", range(103, 107)), ("series-25", [107]), ("series-26", [108])]
"""Placeholder series names with the film numbers of each."""
STAFF: Final = re.compile(r"Tłumacz|Translat|Timing|Editing|\bQC\b|Napisy:|Korekta|Edycja|Redakcja|Kontrola|kontrola|Ilustr|Illustr|Czas,|TŁUMACZ|KONTROLA|CZAS:|REDAKCJA|work of fiction|depictions of|LinkedIn", re.I)
"""Words that mark the credits of a release, not a text of the story."""
JAPANESE: Final = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
"""Kana and kanji, the mark of a Japanese text."""


PLACED = "stoi" in sys.argv
"""Take only signs that the typesetter placed next to a Japanese text, and only cover."""


def sample(count):
    shots = json.loads((baza.HERE / "ujecia.json").read_text(encoding="utf-8"))
    if PLACED:
        shots = [s for s in shots if "\\pos" in s["raw"]]
    pick = random.Random(66 if PLACED else 65)
    groups = []
    for title, numbers in SERIES:
        ours = [s for s in shots if int(s["file"][:3]) in numbers and not STAFF.search(s["pl"]) and s["end"] - s["start"] > 700]
        pick.shuffle(ours)
        groups.append(ours)
    out, seen = [], set()
    while len(out) < count and any(groups):
        for g in groups:
            while g:
                s = g.pop()
                if s["pl"] not in seen:
                    seen.add(s["pl"])
                    out.append(s)
                    break
    return out[:count]


def only(subs, i):
    """The file with one sign alone, for finding its box."""
    s = copy.deepcopy(subs)
    s.events = [baza.spoken_free(s)[i]]
    return s


def soft(subs, i):
    """Replace a hard outline with a blurred copy of the letters in the color of the outline."""
    s = copy.deepcopy(subs)
    e = baza.spoken_free(s)[i]
    st = s.styles[e.style]
    k = int(s.info["PlayResY"]) / 1080
    found = re.findall(r"\\bord([\d.]+)", e.text)
    bord = float(found[-1]) if found else st.outline
    if bord <= 0 or "\\blur" in e.text or "\\be" in e.text:
        return None
    under = copy.copy(e)
    line = f"&H{st.outlinecolor.b:02X}{st.outlinecolor.g:02X}{st.outlinecolor.r:02X}&"
    body = re.sub(r"\\1?c&H[0-9A-Fa-f]+&?", "", re.sub(r"\\shad[\d.]+|\\bord[\d.]+", "", e.text))
    body = re.sub(r"\\3c(&H[0-9A-Fa-f]+&?)", r"\\3c\1\\1c\1", body)
    under.text = f"{{\\1c{line}\\3c{line}\\shad0\\bord{bord}\\1a&H30&\\3a&H30&\\blur{bord * 0.55:.2f}}}" + body
    e.text = f"{{\\bord0\\shad0\\blur{0.8 * k / silnik.BLUR:.3f}}}" + re.sub(r"\\shad[\d.]+|\\bord[\d.]+", "", e.text)
    e.layer += 1
    s.events.insert(s.events.index(e), under)
    return s


def core(name, subs, i, t):
    """Pixels of the letters of a sign without their outline."""
    s = only(subs, i)
    e = s.events[0]
    e.text = "{\\bord0\\shad0\\1c&HFFFFFF&}" + re.sub(r"\\shad[\d.]+|\\bord[\d.]+|\\\d?c&H[0-9A-Fa-f]+&?|\\blur[\d.]+|\\fad\([^)]*\)|\\\d?a(?:lpha)?&H[0-9A-Fa-f]+&?", "", e.text)
    s.info["YCbCr Matrix"] = "None"
    place = baza.fonts_of(name)
    file = baza.CACHE / f"core-{name}-{i}.ass"
    file.write_text(s.to_string("ass"), encoding="utf-8")
    raw = subprocess.run([baza.FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=1920x1080:r=24", "-vf", f"setpts=PTS+{t}/TB,subtitles={file.name}:fontsdir={place.name}", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"], cwd=baza.CACHE, capture_output=True).stdout
    file.unlink()
    return np.frombuffer(raw, np.uint8)[: 1920 * 1080].reshape(1080, 1920) > 170


def readable(picture, letters):
    a = np.asarray(picture, float)
    ring = spread(letters, 5) & ~spread(letters, 2)
    return contrast(np.median(a[letters], 0), np.median(a[ring], 0))


def cover(subs, name, item, i, box, t, lines, start, end):
    """Put the sign in the place of the nearest Japanese text, or say why not."""
    japanese = [(n, Place(r["points"])) for n, r in enumerate(lines) if len(JAPANESE.findall(r["text"])) >= 2]
    if not japanese:
        return None, "brak odczytu"
    middle = np.array([(box[0] + box[2]) / 2, (box[1] + box[3]) / 2])
    placed = "\\pos" in baza.spoken_free(subs)[i].text or "\\move" in baza.spoken_free(subs)[i].text
    if placed:
        n, p = min(japanese, key=lambda x: np.hypot(*(np.clip(middle, x[1].q.min(0), x[1].q.max(0)) - middle)))
        if np.hypot(*(np.clip(middle, p.q.min(0), p.q.max(0)) - middle)) > max(110, 1.6 * p.h):
            return None, "japoński daleko"
    elif len(japanese) == 1:
        n, p = japanese[0]
    else:
        return None, "kilka tekstów"
    if p.h > 1.3 * p.w:
        return None, "pismo pionowe"
    if p.h < 26:
        return None, "drobny druk"
    picture = baza.frame(name, t)
    look = Look(picture, p, margin=0.05)
    ring = p.mask((1920, 1080), p.h * 0.18, p.h * 0.18) & ~p.mask((1920, 1080), p.h * 0.04, p.h * 0.04)
    rough = float(np.percentile(np.linalg.norm(np.asarray(picture, float)[ring] - look.surface, axis=1), 70))
    if look.contrast < 2.3:
        return None, f"słaby kontrast {look.contrast:.1f}"
    if rough > 26:
        return None, f"niejednolite tło {rough:.0f}"
    spans, _ = okna.windows(item, n, start / 1000, end / 1000)
    held = sum(b - a for a, b in spans) / ((end - start) / 1000)
    if held < 0.9:
        return None, f"tekst się rusza {held:.2f}"
    s = Script(name)
    raw = baza.spoken_free(subs)[i].text
    text = " ".join(re.sub(r"\{[^}]*\}", "", raw).replace("\\N", " ").replace("\\h", " ").split())
    font = subs.styles[baza.spoken_free(subs)[i].style].fontname + raw
    face = "print" if "Comic" in font else "palab" if "Times" in font or "Georgia" in font else "ui"
    s.hide(i)
    s.erase(i, look)
    cap = s.write(i, text, face, p.center, p.h * 0.52, look.ink, p.angle, look.sigma, wide=p.w * 1.02)
    if cap < 15:
        return None, "za długi przekład"
    return s.subs, f"kontrast {look.contrast:.1f}, tło {rough:.0f}"


def one(shot):
    name, i, t = shot["file"][:3], shot["i"], shot["t"]
    item = f"{name}:{i}"
    subs = baza.today(name)
    clean, today, alone = baza.frame(name, t), baza.frame(name, t, subs), baza.frame(name, t, only(subs, i))
    seen = np.abs(np.asarray(clean, int) - np.asarray(alone, int)).max(2) > 24
    if seen.sum() < 40:
        return None
    y, x = np.where(seen)
    box = [int(v) for v in (x.min(), y.min(), x.max(), y.max())]
    letters = core(name, subs, i, t)
    out = dict(item=item, text=shot["pl"][:60], box=box)
    if letters.sum() > 40:
        out["before"] = round(readable(today, letters), 1)
    s = None if PLACED else soft(subs, i)
    if s is not None:
        after = baza.frame(name, t, s)
        if letters.sum() > 40:
            out["after"] = round(readable(after, letters), 1)
        out["soft"] = True
    made, why = cover(subs, name, item, i, box, t, okna.READ[item]["lines"], shot["start"], shot["end"])
    out["cover"], out["why"] = made is not None, why
    pictures = {"today": today}
    if s is not None:
        pictures["soft"] = after
    if made is not None:
        pictures["cover"] = baza.frame(name, t, made)
    for key, p in pictures.items():
        p.save(baza.CACHE / f"auto-{name}-{i}-{key}.png")
    return out


def cut(box, clean_size=(1920, 1080)):
    """A 16:9 window around a sign."""
    w = min(1920, max(960, (box[2] - box[0]) * 1.5, (box[3] - box[1]) * 1.6 * 16 / 9))
    h = w * 9 / 16
    x = min(max(0, (box[0] + box[2]) / 2 - w / 2), 1920 - w)
    y = min(max(0, (box[1] + box[3]) / 2 - h / 2), 1080 - h)
    return tuple(int(v) for v in (x, y, x + w, y + h))


if __name__ == "__main__":
    shots = sample(int(sys.argv[1]))
    missing = [s for s in shots if f"{s['file'][:3]}:{s['i']}" not in okna.READ]
    if missing:
        subprocess.run([sys.executable, str(baza.HERE / "czytaj.py"), *(f"{s['file'][:3]}:{s['i']}:{s['t']}" for s in missing)], stdout=subprocess.DEVNULL, check=True)
        known = json.loads((baza.HERE / "ocr.json").read_text(encoding="utf-8"))
        for s in missing:
            read = known.pop(f"{s['file'][:3]}:{s['i']}:{s['t']}")
            known[f"{s['file'][:3]}:{s['i']}"] = read
        (baza.HERE / "ocr.json").write_text(json.dumps(known, ensure_ascii=False, indent=0), encoding="utf-8")
        okna.READ.update(known)
    with ProcessPoolExecutor(5) as pool:
        done = [d for d in pool.map(one, shots) if d]
    (baza.HERE / ("auto-stoi.json" if PLACED else "auto.json")).write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    for kind in ("cover",) if PLACED else ("soft", "cover"):
        pictures, labels = [], []
        for d in done:
            if d.get(kind):
                stem = f"auto-{d['item'].replace(':', '-')}"
                for key in ("today", kind):
                    pictures.append(Image.open(baza.CACHE / f"{stem}-{key}.png").crop(cut(d["box"]) if kind == "soft" else (0, 0, 1920, 1080)))
                    labels.append(f"{d['item']} {key} " + (f"{d.get('before')} -> {d.get('after')}" if kind == "soft" else d["why"]))
        for n in range(0, len(pictures), 32):
            baza.sheet(pictures[n : n + 32], labels[n : n + 32], 4, baza.HERE / f"auto-{'stoi-' if PLACED else ''}{kind}-{n // 32 + 1}.jpg", cell=560)
        print(kind, len(pictures) // 2)
    print("signs", len(done), collections.Counter(re.sub(r"[\d.]+", "", d["why"]).strip() if not d["cover"] else "tak" for d in done))
