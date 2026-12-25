"""Read the listed pictures with OneOCR and print the lines as JSON (runs in the OneOCR environment)."""
import json
import sys
from pathlib import Path

from oneocr_onnx import OneOcrService
from PIL import Image


def corners(r):
    return [[round(float(getattr(r, f"{a}{n}")), 1) for a in "xy"] for n in (1, 2, 3, 4)]


out = {}
with OneOcrService() as engine:
    for path in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
        lines = engine.recognize(Image.open(path).convert("RGB")).lines
        out[path] = [{"text": r.text, "points": corners(r.bounding_rect), "hand": round(r.handwriting_confidence or 0.0, 2),
                      "words": [[w.text, corners(w.bounding_rect)] for w in r.words if w.bounding_rect]} for r in lines]
sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
