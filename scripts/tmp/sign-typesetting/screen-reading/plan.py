"""Choose the screens worth a sign, join their lines into blocks and save one full-size frame of each screen."""

from typing import Final
import json
import math
import subprocess
import sys
import time

from common import FFMPEG, LATE, WORK, clock, height, letters, middle, scan_of, screens_of, songs_of, turned, video_of

SMALLEST: Final = 17.0
"""Smallest height of a line that is worth a sign."""


def angle(quad):
    return math.degrees(math.atan2(quad[3] - quad[1], quad[2] - quad[0]))


def together(first, second):
    """Whether two lines belong to one text: same slope and size, stacked or side by side."""
    slope = angle(first["quad"])
    if abs((angle(second["quad"]) - slope + 180) % 360 - 180) > 6:
        return False
    a, b = turned(first["quad"], slope), turned(second["quad"], slope)
    ha, hb = a[3] - a[1], b[3] - b[1]
    if not 0.68 < ha / hb < 1.47:
        return False
    size = (ha + hb) / 2
    down, across = max(b[1] - a[3], a[1] - b[3]), max(b[0] - a[2], a[0] - b[2])
    if down < -0.5 * size:
        return across < 1.2 * size
    lined = min(abs(a[0] - b[0]), abs((a[0] + a[2] - b[0] - b[2]) / 2), abs(a[2] - b[2])) < 0.9 * size
    return down < 0.75 * size and across < 0 and lined


def blocks_of(rows):
    groups = []
    for row in rows:
        mates = [group for group in groups if any(together(row, other) for other in group)]
        joined = [row] + [other for group in mates for other in group]
        groups = [group for group in groups if group not in mates] + [joined]
    blocks = []
    for group in groups:
        if not any(letters(row["text"]) for row in group):
            continue
        slope = sorted(angle(row["quad"]) for row in group)[len(group) // 2]
        size = sorted(height(row["quad"]) for row in group)[len(group) // 2]
        places = {id(row): turned(row["quad"], slope) for row in group}
        group.sort(key=lambda row: places[id(row)][1] + places[id(row)][3])
        lines = []
        for row in group:
            _, top, _, bottom = places[id(row)]
            if lines and (top + bottom) / 2 - lines[-1][0] < 0.5 * size:
                lines[-1][1].append(row)
            else:
                lines.append(((top + bottom) / 2, [row]))
        lines = [sorted(line, key=lambda row: places[id(row)][0]) for _, line in lines]
        blocks.append({"rows": [row for line in lines for row in line], "angle": slope, "height": size, "lines": len(lines),
                       "text": "\n".join("  ".join(row["text"] for row in line) for line in lines)})
    blocks.sort(key=lambda block: middle(block["rows"][0]["quad"])[::-1])
    return blocks


for name in sys.argv[1:]:
    started = time.time()
    scan, video = scan_of(name), video_of(name)
    named, dense = songs_of(video, scan["frames"])
    folder = WORK / "auto" / name
    folder.mkdir(parents=True, exist_ok=True)
    count = {"screens": 0, "song": 0, "small": 0, "moving": 0, "kept": 0}
    kept = []
    everything = {frame["at"]: frame["rows"] for frame in scan["frames"]}
    for screen in screens_of(scan["frames"]):
        count["screens"] += 1
        if any(start <= screen["best"] <= end for start, end in named + dense):
            count["song"] += 1
            continue
        rows = [row for row in everything[screen["best"]] if row["conf"] >= 0.5 and height(row["quad"]) >= SMALLEST * 0.8]
        blocks = [block for block in blocks_of(rows) if block["height"] >= SMALLEST and sum(letters(row["text"]) for row in block["rows"]) >= 2]
        if not blocks:
            count["small"] += 1
            continue
        if screen["moving"] * 2 > len(screen["seen"]) - 1 and screen["moving"]:
            count["moving"] += 1
            continue
        count["kept"] += 1
        number = len(kept)
        subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", f"{screen['best'] + LATE:.3f}", "-i", video, "-map", "0:v:0", "-frames:v", "1",
                        folder / f"{number:03d}.png"], check=True)
        kept.append({"id": number, "first": screen["first"], "last": screen["last"], "best": screen["best"], "blocks": blocks})
        print(number, clock(screen["first"]), [block["text"].replace("\n", "/")[:30] for block in blocks][:6])
    (folder / "plan.json").write_text(json.dumps({"count": count, "seconds": round(time.time() - started, 1), "screens": kept},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    print(name, count, "blocks", sum(len(screen["blocks"]) for screen in kept), f"{time.time() - started:.0f} s")
