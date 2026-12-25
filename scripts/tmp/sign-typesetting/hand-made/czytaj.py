"""Read the clean frames of the chosen signs with OneOCR: czytaj.py <film:event[:moment]> ... -> ocr.json"""
import json
import sys

import baza
from oneocr_onnx import OneOcrService

out = baza.HERE / "ocr.json"
known = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
with OneOcrService() as engine:
    for item in sys.argv[1:]:
        name, i, *at = item.split(":")
        e = baza.spoken_free(baza.today(name))[int(i)]
        t = float(at[0]) if at else min((e.start + e.end) / 2000, e.start / 1000 + 2.5)
        picture = baza.frame(name, t)
        rows = []
        for line in engine.recognize(picture).lines:
            r = line.bounding_rect
            points = [[float(getattr(r, f"{a}{n}")) for a in "xy"] for n in (1, 2, 3, 4)]
            rows.append({"text": line.text, "points": points})
        known[item] = {"film": name, "t": t, "lines": rows}
        print("==", item, round(t, 2), picture.size)
        for r in rows:
            print("  ", r["text"], [[round(v) for v in p] for p in r["points"]])
out.write_text(json.dumps(known, ensure_ascii=False, indent=0), encoding="utf-8")
