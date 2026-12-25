"""Is the bench file of a film ("dzis") made from the same track as the product in the library: zgodnosc.py"""
from typing import Final
import collections
import re

import baza
import lista
from anishift.services.subtitles import load_subtitles, visible_text

OLD: Final = baza.HERE.parent / "szyldy-ladniejsze/dzis"
"""Folder of the earlier files of the same films."""
for file in sorted(baza.INDEX):
    name = file[:3]
    product = baza.Path(baza.film(name)).with_suffix(".pl.ass")
    if not product.exists():
        print(name, lista.series_of(name), "no .pl.ass")
        continue
    p = [e for e in load_subtitles(product).events if e.type == "Dialogue"]
    if not (OLD / file).exists():
        print(name, lista.series_of(name), "no bench", len(p))
        continue
    d = [e for e in load_subtitles(OLD / file).events if e.type == "Dialogue"]
    a, b = (collections.Counter((e.start, " ".join(visible_text(e.text).split())) for e in x) for x in (p, d))
    share = sum((a & b).values()) / max(1, sum(a.values()))
    if share < 0.97 or len(p) != len(d):
        print(name, lista.series_of(name), "product", len(p), "bench", len(d), "same", round(share, 2))
