"""Read an episode with OneOCR at 1 frame per second and count on-screen Japanese text without a sign."""

from typing import Final
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from oneocr_onnx import OneOcrService

ffmpeg, video, subtitles, target = sys.argv[1:5]
WIDTH, HEIGHT, STEP = 1280, 720, 1.0
JAPANESE: Final = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
"""Kana and kanji, the mark of a Japanese text."""


def seconds(value):
    hours, minutes, rest = value.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(rest)


signs = []
for line in Path(subtitles).read_text(encoding="utf-8-sig").splitlines():
    if line.startswith("Dialogue:"):
        fields = line[9:].split(",", 9)
        text = re.sub(r"\{[^}]*\}", "", fields[9])
        placed = "\\pos" in fields[9] or "\\move" in fields[9] or "sign" in fields[3].lower()
        if placed and text.strip():
            signs.append((seconds(fields[1].strip()), seconds(fields[2].strip()), text))
pipe = subprocess.Popen(
    [ffmpeg, "-v", "error", "-i", video, "-vf", f"fps={1 / STEP},scale={WIDTH}:{HEIGHT}", "-f", "rawvideo",
     "-pix_fmt", "bgr24", "-"],
    stdout=subprocess.PIPE,
)
started, reading, rows, index = time.time(), 0.0, [], 0
with OneOcrService() as engine:
    while len(data := pipe.stdout.read(WIDTH * HEIGHT * 3)) == WIDTH * HEIGHT * 3:
        frame = np.frombuffer(data, np.uint8).reshape(HEIGHT, WIDTH, 3).copy()
        before = time.time()
        result = engine.recognize(frame)
        reading += time.time() - before
        at = index * STEP
        index += 1
        for line in result.lines:
            if len(JAPANESE.findall(line.text)) >= 2:
                box = [round(float(value)) for value in line.bounding_rect.as_xyxy]
                rows.append({"at": at, "text": line.text, "box": box})
covered = lambda at: any(start - 0.5 <= at <= end + 0.5 for start, end, _ in signs)
times = sorted({row["at"] for row in rows})
bare = [at for at in times if not covered(at)]
scenes = []
for at in bare:
    if scenes and at - scenes[-1][1] <= 2:
        scenes[-1][1] = at
    else:
        scenes.append([at, at])
summary = {
    "frames": index, "minutes_total": round((time.time() - started) / 60, 2),
    "ms_per_frame": round(reading * 1000 / max(index, 1)), "signs_in_subtitles": len(signs),
    "seconds_with_japanese": len(times), "seconds_without_sign": len(bare), "scenes_without_sign": len(scenes),
}
Path(target).write_text(json.dumps({"summary": summary, "scenes": scenes, "rows": rows}, ensure_ascii=False), encoding="utf-8")
print(summary)
for start, end in scenes[:40]:
    words = sorted({row["text"] for row in rows if start <= row["at"] <= end}, key=len, reverse=True)[:3]
    print(f"{int(start // 60)}:{int(start % 60):02d}-{int(end // 60)}:{int(end % 60):02d}", " | ".join(words)[:90])
