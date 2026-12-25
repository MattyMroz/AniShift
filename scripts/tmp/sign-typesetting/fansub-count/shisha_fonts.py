import collections
import re
import sys
from pathlib import Path

import pysubs2

root = Path(sys.argv[1])
fonts = collections.Counter()
series = collections.defaultdict(set)
signs_per_file = {}
colors = 0
total = 0
for path in sorted(root.rglob("*.ass")):
    try:
        subs = pysubs2.load(str(path))
    except Exception as error:  # noqa: BLE001
        print("pomijam", path.name[:60], type(error).__name__)
        continue
    seen = set()
    for event in subs.events:
        if event.type != "Dialogue" or "\\pos(" not in event.text and "\\move(" not in event.text:
            continue
        text = event.plaintext.strip()
        if len(text) < 3 or "\\p1" in event.text or "\\k" in event.text or text in seen:
            continue
        if re.search(r"op|ed|kara|song|romaji", event.style, re.I):
            continue
        seen.add(text)
        inline = re.findall(r"\\fn([^\\}]+)", event.text)
        style = subs.styles.get(event.style)
        name = (inline[-1] if inline else style.fontname if style else "?").strip()
        fonts[name] += 1
        series[name].add(path.name[:40])
        colors += "\\c&" in event.text or "\\1c" in event.text
        total += 1
    signs_per_file[path.name] = len(seen)
print("plików", len(signs_per_file), "szyldów", total, "z własnym kolorem", colors, "krojów", len(fonts))
for name, count in fonts.most_common(45):
    print(f"{count:5} {len(series[name]):3} {name}")
print("najwięcej szyldów:")
for name, count in sorted(signs_per_file.items(), key=lambda item: -item[1])[:15]:
    print(count, name[:110])
