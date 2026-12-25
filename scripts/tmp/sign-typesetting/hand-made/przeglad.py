"""Contact sheet of today's signs: przeglad.py <out.jpg> <columns> <film:event[:moment]> ..."""
import sys
from concurrent.futures import ThreadPoolExecutor

import baza

out, columns, items = sys.argv[1], int(sys.argv[2]), sys.argv[3:]


def one(item):
    name, i, *at = item.split(":")
    subs = baza.today(name)
    e = baza.spoken_free(subs)[int(i)]
    t = float(at[0]) if at else min((e.start + e.end) / 2000, e.start / 1000 + 2.5)
    return baza.frame(name, t, subs)


with ThreadPoolExecutor(4) as pool:
    pictures = list(pool.map(one, items))
baza.sheet(pictures, items, columns, baza.HERE / out)
