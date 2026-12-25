"""List events that differ between two laid-out folders: changes.py <old> <new> <out.json>"""
import collections, json, re, sys
import lab
import pysubs2
from anishift.services.subtitles import visible_text, split_subtitles, load_subtitles
from anishift.services.subtitles.text import is_drawing
lab.quiet()
old, new, out = lab.HERE / sys.argv[1], lab.HERE / sys.argv[2], sys.argv[3]
fonts, kinds, items = collections.Counter(), collections.Counter(), []
for p in sorted(new.glob("*.ass")):
    a, b, s = pysubs2.load(str(old / p.name)), pysubs2.load(str(p)), load_subtitles(lab.PARTS / "src" / p.name)
    decisions = iter(split_subtitles(s, kind="ass").decisions)
    for i, (x, y, z) in enumerate(zip(a, b, s, strict=True)):
        d = next(decisions) if z.type == "Dialogue" else "comment"
        look = lambda f, e: vars(f.styles[e.style]) if e.style in f.styles else None
        if (x.text, x.start, x.end, look(a, x)) == (y.text, y.start, y.end, look(b, y)):
            continue
        f = (re.findall(r"\\fn([^\\}]+)", y.text) or [b.styles[y.style].fontname])[0]
        kinds["drawing" if is_drawing(z.text) else d] += 1; fonts[f] += 1
        items.append({"file": p.name, "i": i, "font": f, "start": z.start, "end": z.end, "polish": visible_text(y.text), "source": visible_text(z.text), "same_words": visible_text(x.text).split() == visible_text(y.text).split()})
(lab.HERE / out).write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
print("changed", len(items), dict(kinds), "files", len({i["file"] for i in items}), dict(fonts), "words changed", sum(not i["same_words"] for i in items))
