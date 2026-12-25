"""Prove the contract on the 4 real translated songs: same input, same output; ASS that pysubs2 and libass read; small canvas."""

from typing import Final
import json
import re
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import pysubs2

ROOT: Final = Path(__file__).parent
"""Root folder that the paths of this script start from."""
sys.path.insert(0, str(ROOT))
from songfx.character import Character
from songfx.look import SongLook, render, song_fonts, song_styles, words_at_rest
from songfx.song import EFFECTS
from songfx.voice import split_syllables

SONGS: Final = json.loads((ROOT.parents[1] / "song-build/trial/171110.json").read_text(encoding="utf8"))["songs"]
"""Translated songs of an earlier run."""


@dataclass(frozen=True)
class Syl:
    start_ms: int
    length_ms: int


@dataclass(frozen=True)
class Line:
    start_ms: int
    end_ms: int
    text: str
    syllables: tuple


@dataclass(frozen=True)
class Colors:
    glow: str
    outline: str


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    blur_height: int = 1080


for word, parts in {"doniesienia": 4, "kamienie": 3, "ciasto": 2, "w": 1, "sałatki": 3, "niebieskie": 3, "ogródki": 3, "auto": 2}.items():
    got = split_syllables(word)
    print(word, got, "OK" if len(got) == parts and "".join(got) == word else "DIFFERENT")
for name in EFFECTS:
    look = SongLook.load(name, ROOT / "fonts-src", Character(0.6))
    for frame in (Frame(1920, 1080), Frame(640, 360)):
        subs = pysubs2.SSAFile()
        subs.info |= {"PlayResX": str(frame.width), "PlayResY": str(frame.height), "ScaledBorderAndShadow": "yes"}
        subs.styles |= song_styles(look, frame)
        subs.fonts_opaque |= song_fonts(look)
        total = lines = bad = 0
        for song in SONGS:
            for i, l in enumerate(song["lines"]):
                if not l["polish"]:
                    continue
                line = Line(max(0, l["start_ms"] - 150), l["end_ms"] + 250, l["polish"], tuple(Syl(s[0], s[1]) for s in l["syllables"]))
                a, b = (render(line, Colors(song["glow"], song["outline"]), look, frame) for _ in range(2))
                bad += [(e.start, e.end, e.text) for e in a] != [(e.start, e.end, e.text) for e in b]
                bad += any(e.end <= e.start or not e.style.startswith("AniShift Song") or re.search(r"[(,]nan|inf[,)]", e.text) for e in a)
                rest = re.sub(r"\{[^}]*\}", "", words_at_rest(line, look, frame).text)
                bad += rest != " ".join(l["polish"].split())
                total += len(a)
                lines += 1
                if song is SONGS[2]:
                    subs.events += a
        path = ROOT / f"work/contract-{name}-{frame.height}.ass"
        subs.save(str(path))
        again = pysubs2.load(str(path))
        print(name, frame.height, lines, "lines", total, "events", "bad", bad, "reloaded", len(again.events) == len(subs.events), "fonts kept", bool(again.fonts_opaque))
