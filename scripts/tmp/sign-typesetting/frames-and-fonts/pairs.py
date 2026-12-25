"""Render blind pairs: pairs.py <set name> <old folder> <new folder> <changes.json> <count per font> [font=...]
Each picture has A on the left and B on the right in random order; the key goes to pairs/<set>.key.json."""
from typing import Final
import collections, json, random, sys
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageDraw, ImageFont
import lab
from triple import path

FONT: Final = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 30)
"""Typeface of the labels."""


def picture(old, new, out, swap, crop=None):
    a, b = (new, old) if swap else (old, new)
    if crop:
        a, b = a.crop(crop), b.crop(crop)
    down = a.width > a.height * 1.3 and crop is not None and a.width > 900
    size = (a.width, a.height * 2 + 92) if down else (a.width * 2 + 12, a.height + 40)
    s = Image.new("RGB", size, (0, 0, 0)); d = ImageDraw.Draw(s)
    d.text((10, 3), "A", font=FONT, fill=(255, 255, 0)); s.paste(a, (0, 40))
    spot = (0, a.height + 90) if down else (a.width + 12, 40)
    d.text((10 if down else a.width + 22, a.height + 48 if down else 3), "B", font=FONT, fill=(255, 255, 0)); s.paste(b, spot)
    s.save(out)


def main():
    name, old, new, changes, per = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5])
    only = sys.argv[6].split(",") if len(sys.argv) > 6 else None
    rnd = random.Random(name)
    items = json.loads((lab.HERE / changes).read_text(encoding="utf-8"))
    groups = collections.defaultdict(dict)
    for x in items:
        if x["polish"] != x["source"] and x["end"] - x["start"] >= 700 and (only is None or x["font"] in only) and x["file"][:3] not in ("000", "001", "002", "004", "005"):
            groups[x["font"]].setdefault((x["file"], x["source"]), x)
    picked = []
    for f, g in groups.items():
        by = collections.defaultdict(list)
        for x in g.values(): by[x["file"]].append(x)
        files = sorted(by); rnd.shuffle(files); taken = []
        while len(taken) < per and any(by.values()):
            for n in files:
                if by[n] and len(taken) < per:
                    taken.append(by[n].pop(rnd.randrange(len(by[n]))))
        picked += taken
    rnd.shuffle(picked)
    place = lab.HERE / "pairs" / name; place.mkdir(parents=True, exist_ok=True)

    def one(job):
        n, x = job
        t = min((x["start"] + x["end"]) / 2000, x["start"] / 1000 + 2.5)
        lab.folder(x["file"])
        a, b = lab.frame(x["file"], t, path(old, x["file"]), width=1280), lab.frame(x["file"], t, path(new, x["file"]), width=1280)
        swap = rnd.random() < 0.5
        picture(a, b, place / f"{n:02}.png", swap)
        return {"n": n, "new": "A" if swap else "B", "t": t} | x
    for x in picked: lab.folder(x["file"])
    with ThreadPoolExecutor(5) as pool:
        key = list(pool.map(one, enumerate(picked)))
    (lab.HERE / "pairs" / f"{name}.key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    print(name, len(key), collections.Counter(k["font"] for k in key), collections.Counter(k["new"] for k in key))


if __name__ == "__main__":
    main()
