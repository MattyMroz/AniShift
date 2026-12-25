"""Where the time of one film goes: profil.py <film>"""
import cProfile
import pstats
import sys

import wmiejscu

if __name__ == "__main__":
    p = cProfile.Profile()
    rows = p.runcall(wmiejscu.Place_(sys.argv[1]).run)
    pstats.Stats(p).sort_stats("cumtime").print_stats(38)
    for r in rows:
        print(r["rung"], r["pl"].replace("\n", "/")[:36], "|", r["why"], "|", r.get("kind"), r.get("face"), r.get("cap"), r.get("size"), r.get("parts"), r.get("lines"))
