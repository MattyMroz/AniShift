"""Look at the letters that the measure sees: pismo_maski.py <out.jpg>"""
import json
import sys

import baza
import numpy as np
import pismo
from PIL import Image, ImageDraw, ImageFont

rows = json.loads((baza.HERE / "pismo-probki.json").read_text(encoding="utf-8"))
cells = []
for n, r in enumerate(rows):
    strip, _ = pismo.level(baza.frame(r["film"], float(r["at"])), r["points"])
    tone = pismo.colors(strip)
    m = pismo.letters_of(strip, tone)[0] if tone else np.zeros((60, 60), bool)
    p = Image.fromarray((m * 255).astype(np.uint8)).convert("RGB")
    both = Image.new("RGB", (p.width, p.height * 2)) if p.width >= p.height else Image.new("RGB", (p.width * 2, p.height))
    both.paste(strip, (0, 0))
    both.paste(p, (0, p.height) if p.width >= p.height else (p.width, 0))
    k = min(360 / both.width, 170 / both.height)
    cells.append(both.resize((max(4, int(both.width * k)), max(4, int(both.height * k)))))
page = Image.new("RGB", (7 * 366, (len(cells) // 7 + 1) * 200), (60, 60, 66))
pen, font = ImageDraw.Draw(page), ImageFont.truetype(baza.LABEL, 20)
for n, c in enumerate(cells):
    x, y = n % 7 * 366, n // 7 * 200
    pen.text((x + 4, y), str(n), font=font, fill=(255, 220, 120))
    page.paste(c, (x + 4, y + 26))
page.save(sys.argv[1], quality=88)
