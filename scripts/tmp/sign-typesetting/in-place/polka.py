"""The shelf of Polish typefaces: a kind, its weights from light to heavy, and the free typeface for the product. polka.py <out.jpg> draws it with the measured strokes.

The stroke of a face is measured like the stroke of the Japanese letters (twice the area by the outline), for capitals one unit high.
"""
import functools
import json
import sys

import baza
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage

SHELF = {
    "szeryfowe": (["Garamond", "Palatino Linotype", "Georgia", "Palatino Linotype Bold", "Georgia Bold"], "Gentium Book Plus albo Noto Serif"),
    "bezszeryfowe": (["Noto Sans Light", "IBM Plex Sans", "Noto Sans Devanagari Medium", "IBM Plex Sans SmBld", "IBM Plex Sans Bold", "Noto Sans Black"], "IBM Plex Sans i Noto Sans (już wolne)"),
    "wąskie": (["Franklin Gothic Medium Cond", "Archivo Condensed Bold", "Archivo Condensed Black"], "Archivo Condensed (już wolny)"),
    "zaokrąglone": (["Nunito Regular", "Nunito Medium", "Nunito Bold", "Arial Rounded MT Bold PL"], "Nunito (już wolny), najgrubsze M PLUS Rounded 1c"),
    "odręczne": (["Ink Free", "Segoe Print", "Segoe Print Bold"], "Patrick Hand i Kalam"),
    "pędzlowe": (["Segoe Script", "Mistral", "Segoe Script Bold"], "Caveat Brush albo Kaushan Script"),
    "komiksowe": (["Comic Sans MS", "Comic Sans MS Bold", "Bubble Sans Regular"], "Comic Neue i Baloo 2"),
    "techniczne": (["Cascadia Mono Regular"], "Cascadia Mono (już wolny)"),
}
"""Kinds in the order of their share in the signs of Shisha are serif, sans, handwriting, rounded, brush, comic, technical and narrow."""


@functools.cache
def fonts():
    return {r["full"]: r for r in json.loads((baza.HERE / "kroje.json").read_text(encoding="utf-8"))}


@functools.cache
def stroke_of(full):
    """Mean stroke of the face for capitals one unit high, and the width of a mean letter."""
    r = fonts()[full]
    f = ImageFont.truetype(r["file"], 300, index=r["index"])
    m = Image.new("L", (6000, 520), 0)
    text = "Przykład Stacja Napis"
    ImageDraw.Draw(m).text((20, 60), text, font=f, fill=255)
    a = np.asarray(m) > 127
    h = Image.new("L", (600, 520), 0)
    ImageDraw.Draw(h).text((20, 60), "H", font=f, fill=255)
    rows = np.where((np.asarray(h) > 127).any(1))[0]
    cap = rows[-1] - rows[0] + 1
    edge = a & ~ndimage.binary_erosion(a)
    return float(2 * a.sum() / edge.sum() / cap), float(f.getlength(text) / len(text) / cap)


if __name__ == "__main__":
    rows = [(kind, name) for kind, (names, _) in SHELF.items() for name in names]
    page = Image.new("RGB", (1500, 64 * len(rows) + 10), (245, 245, 245))
    pen, label = ImageDraw.Draw(page), ImageFont.truetype(baza.LABEL, 20)
    for n, (kind, name) in enumerate(rows):
        r = fonts()[name]
        pen.text((8, n * 64 + 18), f"{kind}: {name} {stroke_of(name)[0]:.3f}", font=label, fill=(160, 30, 30))
        pen.text((560, n * 64 + 4), "Łąka Żółć 1 250 jenów ĄĘ", font=ImageFont.truetype(r["file"], 44, index=r["index"]), fill=(20, 20, 20))
    page.save(sys.argv[1], quality=90)
