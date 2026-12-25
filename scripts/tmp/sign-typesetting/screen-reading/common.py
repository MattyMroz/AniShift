"""Shared reading of scans, chapters and subtitles for the typesetting experiment."""

from typing import Final
import os
import json
import math
import re
import subprocess
from difflib import SequenceMatcher
from pathlib import Path

HERE: Final = Path(__file__).resolve().parent
"""Folder of this script."""
ROOT: Final = HERE.parents[2]
"""Root folder that the paths of this script start from."""
READY: Final = ROOT / "workspace" / "ready"
"""Folder with the finished episodes."""
FFMPEG, FFPROBE = ROOT / "external/bin/ffmpeg/ffmpeg.exe", ROOT / "external/bin/ffmpeg/ffprobe.exe"
WORK: Final = Path(os.environ["SIGN_TRIAL_DIR"])
"""Folder with the data of the trials, from SIGN_TRIAL_DIR."""
JAPANESE: Final = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff々]")
"""Kana and kanji, the mark of a Japanese text."""
STAFF: Final = re.compile(
    "監督|原作|作詞|作曲|編曲|製作委員会|原画|動画|作画|脚本|構成|撮影|編集|音響|音楽|美術|色彩|制作|デザイン|プロデュ|演出|"
    "主題歌|キャスト|声優|宣伝|協力|KADOKAWA|仕上|コンテ|検査|進行")
"""Words that mark the credits of a release, not a text of the story."""
LATE = 0.458
"""The fps filter shows for second n the last frame before n + 0.5, so this is where that frame really is."""
EPISODES: Final = json.loads((HERE / "episodes.json").read_text(encoding="utf-8"))
"""Start of the file name of each episode of the trial."""


def video_of(name):
    return next(path for path in sorted(READY.glob("*.mkv")) if path.name.startswith(EPISODES[name]))


def letters(text):
    return len(JAPANESE.findall(text))


def scan_of(name):
    return json.loads((WORK / "frames" / name / "scan.json").read_text(encoding="utf-8"))


def chapters_of(video):
    found = json.loads(subprocess.run(
        [FFPROBE, "-v", "error", "-show_chapters", "-of", "json", video], capture_output=True, check=True).stdout)
    return [(float(row["start_time"]), float(row["end_time"]), row.get("tags", {}).get("title", "")) for row in found["chapters"]]


def songs_of(video, frames):
    """Return the intro and credits: named chapters, else stretches dense with staff words."""
    named = [(start, end) for start, end, title in chapters_of(video)
             if re.search(r"intro|opening|credits|ending|^op$|^ed$", title, re.IGNORECASE)]
    staff = [frame["at"] for frame in frames if sum(bool(STAFF.search(row["text"])) for row in frame["rows"]) >= 1]
    runs = []
    for at in staff:
        if runs and at - runs[-1][-1] <= 12:
            runs[-1].append(at)
        else:
            runs.append([at])
    dense = [(run[0] - 1, run[-1]) for run in runs if len(run) >= 8 and run[-1] - run[0] >= 25]
    return named, dense


def dialogue_of(path):
    """Return (start, end, style, raw, plain) of each line of an ASS or SRT file."""
    rows = []
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if path.suffix == ".srt":
        for block in re.split(r"\n\s*\n", text.replace("\r", "")):
            found = re.search(r"(\d+):(\d+):(\d+)[,.](\d+) --> (\d+):(\d+):(\d+)[,.](\d+)[^\n]*\n(.*)", block, re.DOTALL)
            if found:
                n = [int(value) for value in found.groups()[:8]]
                plain = re.sub(r"<[^>]*>|\{[^}]*\}", "", found.group(9)).replace("\n", " ").strip()
                rows.append((n[0] * 3600 + n[1] * 60 + n[2] + n[3] / 1000, n[4] * 3600 + n[5] * 60 + n[6] + n[7] / 1000, "srt", plain, plain))
        return rows
    for line in text.splitlines():
        if line.startswith("Dialogue:"):
            fields = line[9:].split(",", 9)
            start, end = (sum(float(part) * 60**power for power, part in enumerate(reversed(value.strip().split(":")))) for value in fields[1:3])
            plain = re.sub(r"\{[^}]*\}", "", fields[9]).replace("\\N", " ").replace("\\n", " ").replace("\\h", " ").strip()
            if "\\p1" not in fields[9] and plain:
                rows.append((start, end, fields[3], fields[9], plain))
    return rows


def used_subtitles(name):
    """Return the file the owner watches today, or the Polish track for an episode without a product."""
    video = video_of(name)
    ours = video.with_name(video.stem + ".pl.ass")
    if ours.exists():
        return ours
    return next(iter(sorted((WORK / "tracks" / name).glob("*-pol.*"))), None)


def alike(first, second):
    return SequenceMatcher(None, first, second, autojunk=False).ratio()


def box(quad):
    return min(quad[::2]), min(quad[1::2]), max(quad[::2]), max(quad[1::2])


def middle(quad):
    return sum(quad[::2]) / 4, sum(quad[1::2]) / 4


def height(quad):
    return ((quad[6] - quad[0]) ** 2 + (quad[7] - quad[1]) ** 2) ** 0.5


def turned(quad, degrees):
    """Return left, top, right, bottom of a quad after turning the picture back by its slope."""
    c, s = math.cos(math.radians(-degrees)), math.sin(math.radians(-degrees))
    points = [(quad[i] * c - quad[i + 1] * s, quad[i] * s + quad[i + 1] * c) for i in range(0, 8, 2)]
    across, down = [x for x, _ in points], [y for _, y in points]
    return min(across), min(down), max(across), max(down)


def clock(at):
    return f"{int(at // 60)}:{at % 60:04.1f}" if at % 1 else f"{int(at // 60)}:{int(at % 60):02d}"


def screens_of(frames):
    """Join neighbouring frames that show the same writing into one screen."""
    screens, current = [], None
    for frame in frames:
        rows = [row for row in frame["rows"] if letters(row["text"]) >= 2 and row["conf"] >= 0.4]
        if current and frame["at"] - current["last"] > 2:
            current = None
        if not rows:
            continue
        if current:
            before = current["rows"]
            still = moved = 0
            for row in rows:
                mates = [old for old in before if alike(row["text"], old["text"]) >= 0.5]
                near = [old for old in mates if abs(middle(row["quad"])[0] - middle(old["quad"])[0]) < 6
                        and abs(middle(row["quad"])[1] - middle(old["quad"])[1]) < 6]
                still += bool(near)
                moved += bool(mates and not near)
            if (still + moved) * 2 >= min(len(rows), len(before)):
                current["moving"] += moved > still
                current["last"] = frame["at"]
                current["rows"] = rows
                current["seen"].append((frame["at"], rows))
                continue
        current = {"first": frame["at"], "last": frame["at"], "rows": rows, "seen": [(frame["at"], rows)], "moving": 0}
        screens.append(current)
    for screen in screens:
        worth = {at: sum(letters(row["text"]) * row["conf"] for row in rows) for at, rows in screen["seen"]}
        good = [item for item in screen["seen"] if worth[item[0]] >= 0.9 * max(worth.values())]
        at, rows = min(good, key=lambda item: abs(item[0] - (screen["first"] + screen["last"]) / 2))
        screen["best"], screen["rows"] = at, rows
    return screens
