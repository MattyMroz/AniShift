"""List and render the screens of an episode whose signs nobody has rated yet, after the rules changed."""

from typing import Final
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageDraw, ImageFont

from extract import READY, WORK
from look import prepare, screens_of, shot
from pairing import folder_like

sys.stdout.reconfigure(encoding="utf-8")
HEAD: Final = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 18)
"""Typeface of the sheet headers."""
WIDE, TALL, PER_SHEET = 720, 405, 4
folder = folder_like(sys.argv[1])
first = WORK / "out-v1" / folder.name
screens = json.loads((first / "screens.json").read_text(encoding="utf-8"))
seen = {sign for number in json.loads((first / "drawn.json").read_text(encoding="utf-8")) for sign in screens[number]["numbers"]}
out = prepare(folder)
report = json.loads((out / "report.json").read_text(encoding="utf-8"))
after = screens_of(report["rows"])
(out / "screens.json").write_text(json.dumps([{"at": at, "numbers": [row["number"] for row in rows]} for at, rows in after]), encoding="utf-8")
chosen = [(number, at, rows) for number, (at, rows) in enumerate(after) if any(row["number"] not in seen for row in rows)]
(out / "second.json").write_text(json.dumps(sorted({row["number"] for _, _, rows in chosen for row in rows if row["number"] not in seen})), encoding="utf-8")
(out / "shots").mkdir(exist_ok=True)
with ThreadPoolExecutor(3) as pool:
    list(pool.map(lambda item: shot(out, READY / report["video"], item[1], out / "shots" / f"s{item[0]:03d}.png"), chosen))
for sheet in range(0, len(chosen), PER_SHEET):
    part = chosen[sheet:sheet + PER_SHEET]
    page = Image.new("RGB", (2 * WIDE + 8, len(part) * (TALL + 28)), "#181818")
    draw = ImageDraw.Draw(page)
    for index, (number, at, rows) in enumerate(part):
        top = index * (TALL + 28)
        draw.text((6, top + 2), f"#{number}  {int(at // 60)}:{at % 60:04.1f}  signs {[row['number'] for row in rows]}", font=HEAD, fill="#ffd040")
        image = Image.open(out / "shots" / f"s{number:03d}.png").convert("RGB")
        half = image.width // 2
        for column in range(2):
            page.paste(image.crop((column * half, 0, (column + 1) * half, image.height)).resize((WIDE, TALL), Image.Resampling.LANCZOS), (column * (WIDE + 8), top + 26))
    page.save(out / f"second-{sheet // PER_SHEET:02d}.jpg", quality=86)
for number, _, rows in chosen:
    for row in rows:
        if row["number"] not in seen:
            print(f"#{number} s{row['number']} {row['how']} {(row['end'] - row['start']) / 1000:.1f}s h{row['height']:.0f} {row['en']!r} -> {row['pl']!r}")
print(len(chosen), "screens", (len(chosen) + PER_SHEET - 1) // PER_SHEET, "sheets", out)
