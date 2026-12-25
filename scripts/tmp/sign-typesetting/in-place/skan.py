"""Read the clean frames of the given moments with OneOCR (runs in the OneOCR environment): skan.py <jobs.json> <out folder> <part> <parts>

jobs.json: {film: {"mkv": path, "moments": [seconds]}} -> <out>/<film>.json {moment: [line]}, no frame is kept on disk.
"""
from typing import Final
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from oneocr_onnx import OneOcrService

FFMPEG: Final = str(Path(__file__).resolve().parents[3] / "external/bin/ffmpeg/ffmpeg.exe")
"""FFmpeg binary of the project."""


def corners(r):
    return [[round(float(getattr(r, f"{a}{n}")), 1) for a in "xy"] for n in (1, 2, 3, 4)]


def frame(mkv, t):
    raw = subprocess.run([FFMPEG, "-loglevel", "error", "-ss", f"{max(0.0, t):.3f}", "-i", mkv, "-vf", "scale=1920:1080:flags=lanczos", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(1080, 1920, 3).copy() if len(raw) == 1920 * 1080 * 3 else None


if __name__ == "__main__":
    jobs, out = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")), Path(sys.argv[2])
    part, parts = int(sys.argv[3]), int(sys.argv[4])
    out.mkdir(exist_ok=True)
    with OneOcrService() as engine:
        for name in list(jobs)[part::parts]:
            target = out / f"{name}.json"
            known = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {"seconds": 0, "read": {}}
            began = time.time()
            for t in jobs[name]["moments"]:
                if f"{t:.3f}" in known["read"]:
                    continue
                image = frame(jobs[name]["mkv"], t)
                lines = engine.recognize(image).lines if image is not None else []
                known["read"][f"{t:.3f}"] = [{"text": r.text, "points": corners(r.bounding_rect), "hand": round(r.handwriting_confidence or 0.0, 2), "conf": round(float(np.mean([w.confidence for w in r.words] or [0])), 2),
                                              "words": [[w.text, corners(w.bounding_rect)] for w in r.words if w.bounding_rect]} for r in lines]
            known["seconds"] = round(known["seconds"] + time.time() - began, 1)
            target.write_text(json.dumps(known, ensure_ascii=False), encoding="utf-8")
            print(name, len(known["read"]), known["seconds"], flush=True)
