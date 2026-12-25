"""List the displayed source texts that have no Polish text yet."""
import collections, json
import lab
lab.quiet()
from anishift.services.subtitles import visible_text, sign_parts
from anishift.services.subtitles.text import is_drawing, is_karaoke
found = collections.OrderedDict(); total = have = 0
for name in lab.index():
    if not lab.film(name).with_suffix(".pl.ass").exists():
        import pysubs2
        from anishift.services.subtitles import load_subtitles, split_subtitles
        subs = load_subtitles(lab.PARTS / "src" / name); split = split_subtitles(subs, kind="ass"); texts = {}
        lost = [i for i, e in enumerate([e for e in subs if e.type == "Dialogue"]) if split.decisions[i] == "displayed" and visible_text(e.text).strip() and not is_drawing(e.text)]
    else:
        split, texts, product, lost = lab.load(name)
    ours = [e for e in split.subs.events if e.type == "Dialogue"]
    total += sum(split.decisions[i] == "displayed" and not is_drawing(e.text) and bool(visible_text(e.text).strip()) for i, e in enumerate(ours))
    for i in lost:
        e = ours[i]
        if is_drawing(e.text) or is_karaoke(e.text): continue
        n = len(sign_parts(e, split.subs.styles.get(e.style)))
        found.setdefault(visible_text(e.text), [n, name, e.start // 1000, e.style, 0, texts.get(i)])[4] += 1
print("displayed", total, "without", sum(v[4] for v in found.values()), "distinct", len(found))
(lab.HERE / "missing.json").write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
for k, v in found.items():
    print(v[1], v[2], v[3], f"x{v[4]}", f"parts={v[0]}", repr(k)[:260], "|", v[5])
