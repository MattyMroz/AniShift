"""How Shisha writes Polish where the Japanese runs down: turned by a right angle, or letter under letter"""
import re

import baza

ROOT, turned, stacked, all_, examples = baza.SCRATCH / "big-features/kfx/wzorce", 0, 0, 0, []
for path in sorted(ROOT.rglob("*.ass")):
    if path.relative_to(ROOT).parts[0] not in ("shisha", "shisha-seri\x65"):
        continue
    try:
        subs = baza.pysubs2.load(str(path))
    except Exception:  # noqa: BLE001 - broken files of the collection are left out
        continue
    seen = set()
    for e in subs.events:
        text = e.plaintext.strip()
        if e.type != "Dialogue" or "\\pos(" not in e.text or "\\p1" in e.text or "\\k" in e.text or text in seen or len(text) < 3:
            continue
        seen.add(text)
        all_ += 1
        found = re.findall(r"\\frz?(-?[\d.]+)", e.text)
        if found and 75 <= abs(float(found[-1])) % 360 <= 105 or found and 255 <= abs(float(found[-1])) % 360 <= 285:
            turned += 1
            examples.append((path.relative_to(ROOT).parts[1][:24], text[:30], found[-1]))
        lines = text.split("\n")
        if len(lines) > 3 and max(len(v.strip()) for v in lines) <= 2:
            stacked += 1
print("signs", all_, "turned", turned, "stacked", stacked, examples[:25])
