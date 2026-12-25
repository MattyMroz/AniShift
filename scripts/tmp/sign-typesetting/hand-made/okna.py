"""When does a Japanese text stand exactly where it was read: okna.py <item> <line> <start> <end>"""
from typing import Final
import json
import subprocess
import sys

import baza
import numpy as np
from silnik import Place

READ: Final = json.loads((baza.HERE / "ocr.json").read_text(encoding="utf-8"))
"""Readings of the chosen signs."""


def windows(item, line, start, end, fps=24000 / 1001):
    """Spans of time in which the pixels of the text are the same as on the frame that was read."""
    d = READ[item]
    m = Place(d["lines"][line]["points"]).mask((1920, 1080))
    y, x = np.where(m)
    box = (x.min(), y.min(), x.max() + 1, y.max() + 1)
    w, h = (int(box[2] - box[0]) + 1) // 2 * 2, (int(box[3] - box[1]) + 1) // 2 * 2
    base = np.asarray(baza.frame(d["film"], d["t"]).crop((box[0], box[1], box[0] + w, box[1] + h)), int)
    raw = subprocess.run([baza.FFMPEG, "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", baza.film(d["film"]), "-vf", f"scale=1920:-2:flags=lanczos,crop={w}:{h}:{box[0]}:{box[1]}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3).astype(int)
    same = [(np.abs(f - base).max(2) > 30).mean() < 0.03 for f in frames]
    edge = np.flatnonzero(np.diff([0, *map(int, same), 0]))
    return [(round(start + a / fps, 2), round(start + b / fps, 2)) for a, b in zip(edge[::2], edge[1::2])], len(same)


if __name__ == "__main__":
    print(sys.argv[1:], *windows(sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])))
