"""Draw contact sheets of every screen with Japanese outside the intro and credits, with what the owner reads today."""

from typing import Final
import json
import re
import sys
import textwrap

from common import WORK, clock, dialogue_of, height, letters, scan_of, screens_of, songs_of, used_subtitles, video_of
from PIL import Image, ImageDraw, ImageFont

JP: Final = ImageFont.truetype("C:/Windows/Fonts/YuGothB.ttc", 17)
"""Typeface of the Japanese text."""
PL: Final = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 17)
"""Typeface of the Polish text."""
HEAD: Final = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 21)
"""Typeface of the headers."""
SIGN: Final = re.compile(r"\\pos|\\move|\\an[4-9]|\\a[5-9]")
"""Tags that place a line away from the bottom."""
SIGN_STYLE: Final = re.compile(r"sign|cart|caption|title|type|label|top|placeholder|sina[l]|letreiro|plaque|schild", re.IGNORECASE)
"""Style names that mark a sign."""

for name in sys.argv[1:]:
    scan, video = scan_of(name), video_of(name)
    named, dense = songs_of(video, scan["frames"])
    songs = named + dense
    screens = screens_of(scan["frames"])
    today = dialogue_of(used_subtitles(name))
    others = {}
    for path in sorted((WORK / "tracks" / name).glob("*.*")):
        others[path.stem] = [row for row in dialogue_of(path) if SIGN.search(row[3]) or SIGN_STYLE.search(row[2])]
    kept, dropped = [], {"song": 0, "small": 0}
    for screen in screens:
        if any(start <= screen["best"] <= end for start, end in songs):
            dropped["song"] += 1
            continue
        big = max(height(row["quad"]) for row in screen["rows"])
        if big < 14:
            dropped["small"] += 1
            continue
        kept.append(screen)
    print(name, "songs", [(clock(a), clock(b)) for a, b in songs], "| dense", [(clock(a), clock(b)) for a, b in dense],
          "| screens", len(screens), "kept", len(kept), dropped)
    index = []
    folder = WORK / "review"
    folder.mkdir(exist_ok=True)
    for sheet in range(0, len(kept), 9):
        page = Image.new("RGB", (3 * 640, 3 * 530), "#181818")
        draw = ImageDraw.Draw(page)
        for place, screen in enumerate(kept[sheet:sheet + 9]):
            x, y = place % 3 * 640, place // 3 * 530
            number = sheet + place
            image = Image.open(WORK / "frames" / name / f"{screen['best']:04d}.jpg")
            boxes = ImageDraw.Draw(image)
            for row in screen["rows"]:
                boxes.polygon([tuple(row["quad"][i:i + 2]) for i in range(0, 8, 2)], outline="#ff3030", width=2)
            page.paste(image.resize((632, 356)), (x + 4, y + 4))
            span = (screen["first"] - 0.04, screen["last"] + 0.96)
            here = [row for row in today if row[0] < span[1] and row[1] > span[0]]
            elsewhere = {key: [row[4] for row in rows if row[0] < span[1] and row[1] > span[0]] for key, rows in others.items()}
            elsewhere = {key: rows for key, rows in elsewhere.items() if rows}
            text = " | ".join(row["text"] for row in sorted(screen["rows"], key=lambda row: -height(row["quad"]) * letters(row["text"])))
            draw.text((x + 6, y + 362), f"#{number} {clock(screen['first'])}-{clock(screen['last'])}{' RUCH' if screen['moving'] else ''}", font=HEAD, fill="#ffd040")
            lines = textwrap.wrap(text, 36)[:3]
            for row, line in enumerate(lines):
                draw.text((x + 6, y + 388 + row * 20), line, font=JP, fill="#ffffff")
            pl = textwrap.wrap("DZIŚ: " + " / ".join(("[S] " if SIGN.search(row[3]) or SIGN_STYLE.search(row[2]) else "") + row[4] for row in here), 78)[:2]
            for row, line in enumerate(pl):
                draw.text((x + 6, y + 450 + row * 19), line, font=PL, fill="#80e080")
            best = max(elsewhere.items(), key=lambda item: ("eng" in item[0], len(item[1])), default=None)
            if best:
                for row, line in enumerate(textwrap.wrap(f"INNE ({len(elsewhere)}) {best[0]}: " + " / ".join(best[1]), 78)[:2]):
                    draw.text((x + 6, y + 489 + row * 19), line, font=PL, fill="#80b0ff")
            index.append({"id": number, "first": screen["first"], "last": screen["last"], "best": screen["best"], "moving": screen["moving"],
                          "text": text, "today": [row[4] for row in here], "tracks": elsewhere})
        page.save(folder / f"{name}-{sheet // 9:02d}.jpg", quality=86)
    (folder / f"{name}.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
