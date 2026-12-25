"""Contrast of the letters against what is right behind them, today and in the chosen look: kontrast.py"""
from typing import Final
import copy
import re
import subprocess

import baza
import numpy as np
import wersje
from auto import readable

PICKED: Final = [("sign02", "B", (197, 198)), ("sign20", "B", (286,)), ("sign09", "B", (87,)), ("sign03", "B", (185,)), ("sign07", "B", (307,)), ("sign05", "B", (80, 81)), ("sign14", "B", (110,)), ("sign08", "B", (72,)), ("sign11", "A", (100, 101)), ("sign21", "A", (15,)), ("sign12", "A", (119, 121, 122)), ("sign15", "A", (49,)), ("sign17", "A", (165,)), ("sign19", "A", (331, 332))]
"""Chosen signs with the look and the event numbers of each."""


def mask(shot, subs, events):
    s = copy.deepcopy(subs)
    s.events = []
    for e in events:
        e = copy.copy(e)
        e.text = "{\\bord0\\shad0\\1c&HFFFFFF&}" + re.sub(r"\\shad[\d.]+|\\bord[\d.]+|\\\d?c&H[0-9A-Fa-f]+&?|\\blur[\d.]+|\\fad\([^)]*\)|\\\d?a(?:lpha)?&?H?[0-9A-Fa-f]+&?|\\t\([^()]*(?:\([^)]*\))?[^()]*\)", "", e.text)
        s.events.append(e)
    s.info["YCbCr Matrix"] = "None"
    file = baza.CACHE / "kontrast.ass"
    file.write_text(s.to_string("ass"), encoding="utf-8")
    raw = subprocess.run([baza.FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=1920x1080:r=24", "-vf", f"setpts=PTS+{shot.t}/TB,subtitles={file.name}:fontsdir={baza.fonts_of(shot.film).name}", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"], cwd=baza.CACHE, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8)[: 1920 * 1080].reshape(1080, 1920) > 170


if __name__ == "__main__":
    for key, letter, rows in PICKED:
        make, item, crop = wersje.SIGNS[key]
        shot = wersje.Shot(item, crop)
        before = baza.today(shot.film)
        a = readable(shot.today(), mask(shot, before, [baza.spoken_free(before)[i] for i in rows]))
        made = make(shot)[letter]
        written = [e for e in made.subs.events if e.style == "Czysty" and e.layer == 60]
        b = readable(shot.draw(made.subs), mask(shot, made.subs, written))
        print(f"{key:11} dziś {a:4.1f}  po {b:4.1f}")
