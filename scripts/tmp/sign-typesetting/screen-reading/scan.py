"""Read episodes with OneOCR at 1 frame per second; keep every line with its corners and every frame with Japanese."""

from typing import Final
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from oneocr_onnx import OneOcrService
from PIL import Image

ffmpeg, out, listing = sys.argv[1:]
READY: Final = Path(__file__).resolve().parents[3] / "workspace" / "ready"
"""Folder with the finished episodes."""
WIDTH, HEIGHT = 1280, 720
JAPANESE: Final = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff々]")
"""Kana and kanji, the mark of a Japanese text."""


def corners(rect):
    return [round(getattr(rect, f"{axis}{n}"), 1) for n in range(1, 5) for axis in "xy"]


with OneOcrService() as engine:
    for name, prefix in json.loads(Path(listing).read_text(encoding="utf-8")).items():
        video = next(str(path) for path in sorted(READY.glob("*.mkv")) if path.name.startswith(prefix))
        folder = Path(out, name)
        if (folder / "scan.json").exists():
            continue
        folder.mkdir(parents=True, exist_ok=True)
        pipe = subprocess.Popen(
            [ffmpeg, "-v", "error", "-i", video, "-map", "0:v:0", "-vf", f"fps=1,scale={WIDTH}:{HEIGHT}",
             "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
        started, reading, frames, index, same, previous = time.time(), 0.0, [], 0, 0, None
        while len(data := pipe.stdout.read(WIDTH * HEIGHT * 3)) == WIDTH * HEIGHT * 3:
            frame = np.frombuffer(data, np.uint8).reshape(HEIGHT, WIDTH, 3)
            small = frame[4::8, 4::8].astype(np.int16)
            still = previous is not None and np.abs(small - previous).max() < 12
            previous = small
            before = time.time()
            lines = engine.recognize(frame.copy()).lines
            spent = time.time() - before
            reading += spent
            same += still
            rows = [{"text": line.text, "quad": corners(line.bounding_rect), "script": line.script, "style": int(line.style),
                     "conf": round(float(np.mean([word.confidence for word in line.words] or [0])), 3)} for line in lines]
            if any(len(JAPANESE.findall(row["text"])) >= 2 for row in rows):
                Image.fromarray(frame[:, :, ::-1]).save(folder / f"{index:04d}.jpg", quality=88)
            frames.append({"at": index, "still": bool(still), "ms": round(spent * 1000), "rows": rows})
            index += 1
        summary = {"video": video, "frames": index, "minutes": round((time.time() - started) / 60, 2),
                   "ocr_minutes": round(reading / 60, 2), "still_frames": int(same)}
        (folder / "scan.json").write_text(json.dumps({"summary": summary, "frames": frames}, ensure_ascii=False), encoding="utf-8")
        print(name, summary, flush=True)
