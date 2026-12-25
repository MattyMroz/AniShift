"""Final pictures for the owner: pary.py <raport folder>"""
from typing import Final
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import baza
import wersje
from PIL import Image, ImageDraw, ImageFont

WIDE, GAP, BACK = 1640, 12, (17, 17, 20)
BIG, SMALL = ImageFont.truetype(baza.LABEL, 40), ImageFont.truetype(baza.LABEL, 34)
YELLOW, WHITE, GREEN = (255, 214, 102), (245, 245, 245), (140, 225, 150)

PAGES: Final = {
    "65-szyldy-przed-po-1.png": ("Polski napis staje w miejscu japońskiego", ("dzis", "B"), [
        ("sign02", "Komunikator", (0, 0, 1920, 1080)),
        ("sign20", "Tabliczka z imieniem", (60, 440, 820, 868)),
        ("sign09", "Szyld na oddziale", (100, 60, 1840, 1039)),
        ("sign03", "Tabliczka na drzwiach", (260, 120, 1720, 941)),
        ("sign07", "List pisany ręcznie", (300, 140, 1500, 815)),
    ]),
    "65-szyldy-przed-po-2.png": ("Karty, ściany i sklepy", None, [
        ("sign05", "Karta postaci, ciemna scena", (160, 60, 1760, 960), "B"),
        ("sign14", "Napis na ścianie dworca", (300, 40, 1700, 827), "B"),
        ("sign08", "Szyld kawiarni", (200, 450, 1120, 968), "B"),
        ("sign11", "Neon nad sklepem, noc", (120, 440, 1220, 1059), "A"),
    ]),
    "65-szyldy-przed-po-3.png": ("Obok japońskiego, ale w jego stylu", ("dzis", "A"), [
        ("sign21", "Tytuł serii", (240, 0, 1680, 810)),
        ("sign12", "Zeszyt, ołówek", (390, 60, 1350, 600)),
        ("sign15", "Dopisek odręczny", (0, 0, 1920, 1080)),
        ("sign17", "Podpis miejsca, jasna scena", (0, 0, 1920, 1080)),
        ("sign19", "Telefon: nie ruszać, dziś jest dobrze", (700, 280, 1300, 618)),
    ]),
    "65-szyldy-dwa-kierunki.png": ("Dwa kierunki do wyboru", ("dzis", "A", "B"), [
        ("sign03", "Tabliczka na drzwiach", (260, 120, 1720, 941)),
        ("sign07", "List pisany ręcznie", (300, 140, 1500, 815)),
        ("sign04", "Karton", (0, 240, 1200, 915)),
    ]),
}
"""Pages to draw: title, columns and rows."""
NAMES: Final = {"dzis": "DZIŚ", "A": "PO", "B": "PO"}
"""Labels of the columns."""


def one(job):
    key, crop = job
    make, item, _ = wersje.SIGNS[key]
    wersje.SIGNS[key] = (make, item, crop)
    return wersje.one(key)[1]


def page(title, columns, rows, made):
    k = 2 if columns is None else len(columns)
    cell = (WIDE - GAP * (k + 1)) // k
    tops = []
    y = 84
    for row in rows:
        tops.append(y)
        c = row[2]
        y += 58 + 46 + round((c[3] - c[1]) * cell / (c[2] - c[0])) + 26
    sheet = Image.new("RGB", (WIDE, y), BACK)
    pen = ImageDraw.Draw(sheet)
    pen.text((GAP + 4, 14), title, font=ImageFont.truetype(baza.LABEL, 50), fill=WHITE)
    for n, (row, y) in enumerate(zip(rows, tops), 1):
        key, name, c = row[:3]
        pen.text((GAP + 4, y + 4), name, font=BIG, fill=YELLOW)
        for m, letter in enumerate(columns or ("dzis", row[3])):
            x = GAP + m * (cell + GAP)
            label = {"dzis": "DZIŚ", "A": "A: obok, w stylu obrazu", "B": "B: zamiast japońskiego"}[letter] if k == 3 else NAMES[letter]
            pen.text((x + 4, y + 58), label, font=SMALL, fill=WHITE if letter == "dzis" else GREEN)
            if "nie ruszać" in name and letter != "dzis":
                pen.rectangle((x, y + 56, x + cell, y + 102), fill=BACK)
                pen.text((x + 4, y + 58), "PRÓBA", font=SMALL, fill=WHITE)
            p = made[key, c][letter]
            sheet.paste(p.resize((cell, round(p.height * cell / p.width)), Image.LANCZOS), (x, y + 104))
    return sheet


if __name__ == "__main__":
    jobs = list(dict.fromkeys((r[0], r[2]) for _, _, rows in PAGES.values() for r in rows))
    with ProcessPoolExecutor(4) as pool:
        made = dict(zip(jobs, pool.map(one, jobs)))
    for file, (title, columns, rows) in PAGES.items():
        s = page(title, columns, rows, made)
        s.save(Path(sys.argv[1]) / file)
        print(file, s.size)
