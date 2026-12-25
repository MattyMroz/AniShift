"""Build the before and after picture with verdicts in Polish."""

from typing import Final
import shutil
import textwrap
from pathlib import Path

from common import HERE, ROOT, WORK, used_subtitles, video_of
from PIL import Image, ImageDraw, ImageFont
from render import shot

GOOD, FAIR, BAD, OTHER = ("dobry", "#57c46a"), ("znośny", "#f0c040"), ("zły", "#ff6b62"), ("inna droga", "#66b0ff")
CASES: Final = [
    ("series-24", 1004.5, (330, 230, 889), "after", GOOD, "opis sceny 1"),
    ("series-09", 635.5, (540, 60, 1060), "after", GOOD, "opis sceny 2"),
    ("series-09", 173.5, (500, 0, 1400), "after", GOOD, "opis sceny 3"),
    ("series-09", 1411.5, (0, 0, 1920), "after", FAIR, "opis sceny 4"),
    ("series-09", 342.5, (280, 320, 1351), "after", FAIR, "opis sceny 5"),
    ("series-09", 275.5, (540, 600, 853), "after", FAIR, "opis sceny 6"),
    ("series-09", 297.5, (0, 0, 1920), "after", BAD, "opis sceny 7"),
    ("series-09", 330.5, (540, 600, 853), "after", BAD, "opis sceny 8"),
    ("series-24", 36.5, (0, 0, 1920), "after", BAD, "opis sceny 9"),
    ("series-09", 212.8, (60, 60, 1560), "after", BAD, "opis sceny 10"),
    ("series-09", 212.8, (60, 60, 1560), "borrowed-series-09", OTHER, "opis sceny 11"),
    ("series-09", 1266.0, (300, 0, 1600), "borrowed-series-09", OTHER, "opis sceny 12"),
]
"""Cases of the picture: source, time, crop, verdict and note."""
SERIES: Final = {"series-24": "SERIA A, odc. 9", "series-09": "SERIA B, odc. 7"}
"""Label of each series."""
WIDE, TALL, GAP, HEAD = 640, 360, 12, 106
folder = WORK / "render"
for name in SERIES:
    shutil.copy(used_subtitles(name), folder / f"today-{name}.ass")
    shutil.copy(HERE / f"{Path(video_of(name)).stem}.auto.pl.ass", folder / f"after-{name}.ass")
bold, plain = (ImageFont.truetype(f"C:/Windows/Fonts/{file}.ttf", size) for file, size in (("segoeuib", 38), ("segoeui", 33)))
page = Image.new("RGB", (2 * WIDE + 3 * GAP, 120 + len(CASES) * (HEAD + TALL + 2 * GAP)), "#151515")
draw = ImageDraw.Draw(page)
title = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 46)
draw.text((GAP, 8), "Napisy na ekranie: po lewej dziś, po prawej po zmianie", font=title, fill="white")
draw.text((GAP, 66), "10 prób programu z OCR i 2 przykłady tańszej drogi", font=plain, fill="#bbbbbb")
for number, (name, at, (x, y, wide), script, (verdict, color), text) in enumerate(CASES):
    top = 120 + number * (HEAD + TALL + 2 * GAP)
    minutes = f"{int(at // 60)}:{int(at % 60):02d}"
    label = f"{number + 1}. {verdict.upper()}"
    draw.text((GAP, top), label, font=bold, fill=color)
    draw.text((GAP + draw.textlength(label, font=bold) + 18, top + 4), f"{SERIES[name]}, {minutes}", font=plain, fill="#bbbbbb")
    for row, line in enumerate(textwrap.wrap(text, 84)[:2]):
        draw.text((GAP, top + 52 + row * 42), line, font=plain, fill="white")
    for column, source in enumerate((f"today-{name}.ass", f"after-{name}.ass" if script == "after" else f"{script}.ass")):
        target = folder / f"case-{number}-{column}.png"
        shot(name, source, at, target)
        crop = Image.open(target).convert("RGB").crop((x, y, x + wide, y + round(wide * TALL / WIDE)))
        page.paste(crop.resize((WIDE, TALL), Image.Resampling.LANCZOS), (GAP + column * (WIDE + GAP), top + HEAD))
page.save(ROOT / "scripts/tmp/raport/62-typesetting-przed-po.png")
print(page.size)
