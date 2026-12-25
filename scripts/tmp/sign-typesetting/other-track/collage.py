"""Build the before and after picture with verdicts in Polish."""

from typing import Final
import textwrap

from extract import READY, ROOT, WORK
from look import prepare, shot
from pairing import folder_like
from PIL import Image, ImageDraw, ImageFont

GOOD, SAME, BAD = ("lepiej", "#57c46a"), ("bez różnicy", "#f0c040"), ("gorzej", "#ff6b62")
SERIES_A, SERIES_B, SERIES_C = "SERIES A - S01E", "SERIES B - ", "SERIES C - S01E"
NAMES: Final = {SERIES_A: "SERIA A", SERIES_B: "SERIA B", SERIES_C: "SERIA C"}
"""Label of each series."""
CASES: Final = [
    (SERIES_A, "12", 1000.4, (0, 0, 1920), GOOD, "opis sceny 1"),
    (SERIES_A, "12", 380.6, (300, 235, 1480), GOOD, "opis sceny 2"),
    (SERIES_A, "12", 1214.7, (0, 0, 1920), GOOD, "opis sceny 3"),
    (SERIES_A, "08", 277.6, (0, 0, 1920), GOOD, "opis sceny 4"),
    (SERIES_A, "09", 231.8, (390, 0, 1530), GOOD, "opis sceny 5"),
    (SERIES_B, "11", 773.3, (0, 0, 1920), GOOD, "opis sceny 6"),
    (SERIES_A, "10", 251.0, (0, 0, 1920), GOOD, "opis sceny 7"),
    (SERIES_C, "08", 1223.0, (0, 0, 1920), GOOD, "opis sceny 8"),
    (SERIES_A, "12", 147.9, (0, 0, 1000), SAME, "opis sceny 9"),
    (SERIES_A, "12", 1399.5, (230, 230, 1460), BAD, "opis sceny 10"),
]
"""Cases of the picture: source, time, crop, verdict and note."""
WIDE, TALL, GAP, HEAD = 640, 360, 12, 106
bold, plain, title = (ImageFont.truetype(f"C:/Windows/Fonts/{file}.ttf", size) for file, size in (("segoeuib", 38), ("segoeui", 33), ("segoeuib", 44)))
page = Image.new("RGB", (2 * WIDE + 3 * GAP, 124 + len(CASES) * (HEAD + TALL + 2 * GAP)), "#151515")
draw = ImageDraw.Draw(page)
draw.text((GAP, 8), "Szyldy z drugiej ścieżki: po lewej dziś, po prawej po zmianie", font=title, fill="white")
draw.text((GAP, 68), "Miejsce, kolor i czas z angielskich napisów tego samego pliku", font=plain, fill="#bbbbbb")
for number, (series, episode, at, (x, y, wide), (verdict, color), text) in enumerate(CASES):
    out = prepare(folder_like(series + episode))
    video = next(path for path in READY.glob("*.mkv") if path.name.startswith(series + episode))
    top = 124 + number * (HEAD + TALL + 2 * GAP)
    label = f"{number + 1}. {verdict.upper()}"
    draw.text((GAP, top), label, font=bold, fill=color)
    draw.text((GAP + draw.textlength(label, font=bold) + 18, top + 4), f"{NAMES[series]}, odc. {int(episode)}, {int(at // 60)}:{int(at % 60):02d}", font=plain, fill="#bbbbbb")
    for row, line in enumerate(textwrap.wrap(text, 80)[:1]):
        draw.text((GAP, top + 52 + row * 42), line, font=plain, fill="white")
    target = WORK / f"case-{number}.png"
    shot(out, video, at, target)
    image = Image.open(target).convert("RGB")
    for column in range(2):
        crop = image.crop((column * image.width // 2 + x, y, column * image.width // 2 + x + wide, y + round(wide * TALL / WIDE)))
        page.paste(crop.resize((WIDE, TALL), Image.Resampling.LANCZOS), (GAP + column * (WIDE + GAP), top + HEAD))
page.save(ROOT / "scripts/tmp/raport/68-szyldy-ze-sciezki-przed-po.png")
print(page.size)
