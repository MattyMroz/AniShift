import json
import sys

from oneocr_onnx import OneOcrService

with OneOcrService() as engine:
    result = engine.recognize(sys.argv[1])
rows = []
for line in result.lines:
    rect = line.bounding_rect
    points = [[float(getattr(rect, f"{axis}{number}")) for axis in "xy"] for number in (1, 2, 3, 4)] if hasattr(rect, "x1") else [list(map(float, p)) for p in rect.points]
    rows.append({"text": line.text, "points": points})
    print(line.text, points)
json.dump(rows, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False)
