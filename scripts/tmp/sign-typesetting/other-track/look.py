"""Render each screen with added signs twice, today on the left and after on the right, in numbered sheets."""

from typing import Final
import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageDraw, ImageFont

from extract import READY, ROOT, WORK
from pairing import folder_like

FFMPEG: Final = ROOT / "external/bin/ffmpeg/ffmpeg.exe"
"""FFmpeg binary of the project."""
HEAD: Final = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 22)
"""Typeface of the sheet headers."""
WIDE, TALL, PER_SHEET = 900, 506, 3


def prepare(folder):
    """Put the subtitles and every font of the episode and of the owner beside each other for libass."""
    out = WORK / "out" / folder.name
    fonts = out / "fonts"
    if not fonts.exists():
        fonts.mkdir()
        for path in [*(folder / "fonts").glob("*"), *(ROOT / "external/fonts/video").glob("*.[ot]tf")]:
            shutil.copy(path, fonts / path.name)
    return out


def shot(out, video, at, target, scripts=("today.ass", "after.ass")):
    """Write one picture with the same frame under each subtitle file, side by side, at full size."""
    count = len(scripts)
    graph = f"[0:v:0]split={count}" + "".join(f"[i{number}]" for number in range(count)) + ";"
    graph += ";".join(f"[i{number}]ass={script}:fontsdir=fonts[o{number}]" for number, script in enumerate(scripts))
    graph += ";" + "".join(f"[o{number}]" for number in range(count)) + (f"hstack={count}" if count > 1 else "null") + "[v]"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-copyts", "-ss", f"{at:.3f}", "-i", video, "-filter_complex", graph, "-map", "[v]", "-frames:v", "1", target], check=True, cwd=out)


def screens_of(rows):
    """Join added signs that are seen together, and choose the moment that shows the most of them."""
    groups = []
    for row in sorted(rows, key=lambda row: row["start"]):
        home = next((group for group in groups if any(min(row["end"], old["end"]) - max(row["start"], old["start"]) >= 0.5 * min(row["end"] - row["start"], old["end"] - old["start"]) for old in group)), None)
        if home is None:
            groups.append([row])
        else:
            home.append(row)
    chosen = []
    for group in groups:
        left = list(group)
        while left:
            moments = [min(row["end"] - 80, max(row["start"] + 0.6 * (row["end"] - row["start"]), row["start"] + 100)) for row in left]
            at = max(moments, key=lambda moment: sum(row["start"] + 60 < moment < row["end"] - 60 for row in left))
            seen = [row for row in left if row["start"] + 50 < at < row["end"] - 50] or left[:1]
            chosen.append((at / 1000, seen))
            left = [row for row in left if row not in seen]
    return sorted(chosen, key=lambda item: item[0])


def main():
    prefix, only = sys.argv[1], set(map(int, sys.argv[2:]))
    folder = folder_like(prefix)
    out = prepare(folder)
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    video = READY / report["video"]
    screens = screens_of(report["rows"])
    (out / "screens.json").write_text(json.dumps([{"at": at, "numbers": [row["number"] for row in rows]} for at, rows in screens]), encoding="utf-8")
    (out / "shots").mkdir(exist_ok=True)
    wanted = [(number, item) for number, item in enumerate(screens) if not only or number in only]
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda item: shot(out, video, item[1][0], out / "shots" / f"{item[0]:03d}.png"), wanted))
    for sheet in range(0, len(wanted), PER_SHEET):
        part = wanted[sheet:sheet + PER_SHEET]
        page = Image.new("RGB", (2 * WIDE + 8, len(part) * (TALL + 34)), "#181818")
        draw = ImageDraw.Draw(page)
        for index, (number, (at, rows)) in enumerate(part):
            top = index * (TALL + 34)
            draw.text((6, top + 2), f"#{number}  {int(at // 60)}:{at % 60:04.1f}  signs {[row['number'] for row in rows]}", font=HEAD, fill="#ffd040")
            image = Image.open(out / "shots" / f"{number:03d}.png").convert("RGB")
            half = image.width // 2
            for column in range(2):
                page.paste(image.crop((column * half, 0, (column + 1) * half, image.height)).resize((WIDE, TALL), Image.Resampling.LANCZOS), (column * (WIDE + 8), top + 32))
        page.save(out / f"sheet-{sheet // PER_SHEET:02d}.jpg", quality=86)
    print(out, len(screens), "screens")


if __name__ == "__main__":
    main()
