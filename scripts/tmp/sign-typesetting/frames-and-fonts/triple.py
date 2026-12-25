"""Stack rows of source, today (and more folders) for file:index items: triple.py <out.png> <width> <folder,folder> <file:index>..."""
import sys
from concurrent.futures import ThreadPoolExecutor
from PIL import Image
import lab
import pysubs2


def moment(e):
    return min((e.start + e.end) / 2000, e.start / 1000 + 2.5)


def path(folder, name):
    return lab.PARTS / "src" / name if folder == "src" else lab.HERE / folder / name


if __name__ == "__main__":
    out, width, folders, items = sys.argv[1], int(sys.argv[2]), sys.argv[3].split(","), sys.argv[4:]
    jobs = []
    for item in items:
        n, i = item.split(":"); name = n + ".ass"; lab.folder(name)
        e = pysubs2.load(str(lab.PARTS / "src" / name))[int(i)]
        jobs += [(name, moment(e), path(f, name) if f != "none" else None) for f in folders]
    with ThreadPoolExecutor(5) as pool:
        done = list(pool.map(lambda j: lab.frame(j[0], j[1], j[2], width=width), jobs))
    h = max(d.height for d in done); k = len(folders)
    sheet = Image.new("RGB", (k * (width + 6), (len(done) // k) * (h + 6)), (90, 0, 90))
    for n, d in enumerate(done):
        sheet.paste(d, ((n % k) * (width + 6), (n // k) * (h + 6)))
    sheet.save(out)
