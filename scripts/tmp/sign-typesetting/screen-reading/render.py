"""Render the film with today's subtitles and with the added signs, one pair for each screen that got a sign."""

from typing import Final
import json
import shutil
import subprocess
import sys
from pathlib import Path

from common import FFMPEG, HERE, ROOT, WORK, used_subtitles, video_of
from PIL import Image, ImageDraw, ImageFont

HEAD: Final = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 26)
"""Typeface of the sheet headers."""
PER_SHEET: Final = 4
"""Number of screens on one sheet."""


def shot(name, script, at, target):
    subprocess.run(
        [FFMPEG, "-v", "error", "-y", "-copyts", "-ss", f"{at:.3f}", "-i", video_of(name), "-map", "0:v:0", "-frames:v", "1",
         "-vf", f"ass={script}:fontsdir=fonts", target], check=True, cwd=WORK / "render")


def main():
    name = sys.argv[1]
    only = set(sys.argv[2:])
    folder = WORK / "render"
    folder.mkdir(exist_ok=True)
    if not (folder / "fonts").exists():
        (folder / "fonts").mkdir()
        for path in (ROOT / "external/fonts").rglob("*.[ot]tf"):
            shutil.copy(path, folder / "fonts" / path.name)
    shutil.copy(used_subtitles(name), folder / "today.ass")
    shutil.copy(HERE / f"{Path(video_of(name)).stem}.auto.pl.ass", folder / "after.ass")
    rows = [row for row in json.loads((WORK / "auto" / name / "report.json").read_text(encoding="utf-8"))["rows"] if row["result"] == "drawn"]
    screens = {}
    for row in rows:
        screens.setdefault(row["id"].split(".")[0], []).append(row)
    screens = {key: value for key, value in screens.items() if not only or key in only}
    done = []
    for key, group in screens.items():
        at = min(max(max(row["best"] for row in group), max(row["timing"]["start"] for row in group) + 0.1), min(row["timing"]["end"] for row in group) - 0.1)
        for script in ("today", "after"):
            shot(name, f"{script}.ass", at, folder / f"{name}-{key}-{script}.png")
        done.append((key, at, group))
    for sheet in range(0, len(done), PER_SHEET):
        part = done[sheet:sheet + PER_SHEET]
        page = Image.new("RGB", (2 * 960 + 12, len(part) * 580), "#181818")
        draw = ImageDraw.Draw(page)
        for index, (key, at, group) in enumerate(part):
            draw.text((8, index * 580 + 2), f"#{key}  {int(at // 60)}:{at % 60:04.1f}  " + ", ".join(f"{row['id']} {row['use']}/{row['mode']}" for row in group), font=HEAD, fill="#ffd040")
            for column, script in enumerate(("today", "after")):
                image = Image.open(folder / f"{name}-{key}-{script}.png").convert("RGB").resize((960, 540), Image.Resampling.LANCZOS)
                page.paste(image, (column * 972, index * 580 + 38))
        page.save(folder / f"sheet-{name}-{sheet // PER_SHEET}.jpg", quality=88)
    print(name, len(done), "screens", len(rows), "blocks")


if __name__ == "__main__":
    main()
