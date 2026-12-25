"""Lay out the whole corpus with the checked-out code: base.py <out folder> <processes> [name]..."""
import json, sys, time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path
import lab


def one(job):
    name, out = job
    lab.quiet()
    t = time.perf_counter()
    split, texts, product, lost = lab.load(name)
    if not texts:
        return name, None
    lab.folder(name)
    done = lab.lay(name, split, texts)
    done.subs.save(str(Path(out) / name))
    return name, {"report": asdict(done.report), "lost": lost, "seconds": round(time.perf_counter() - t, 1)}


if __name__ == "__main__":
    out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
    names = sys.argv[3:] or [n for n in lab.index() if lab.film(n).with_suffix(".pl.ass").exists() and lab.film(n).exists()]
    with ProcessPoolExecutor(int(sys.argv[2])) as pool:
        done = dict(pool.map(one, [(n, str(out)) for n in names]))
    (out / "report.json").write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    import anishift
    print(anishift.__file__, len(done), "no texts:", [n for n, d in done.items() if d is None], "lost parts:", {n: len(d["lost"]) for n, d in done.items() if d and d["lost"]})
    print(sum(d["seconds"] for d in done.values() if d))
