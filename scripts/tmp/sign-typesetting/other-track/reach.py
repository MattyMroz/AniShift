"""Count how many episodes on a Polish track have a richer track beside it, and what those extra signs are."""

import json
from collections import defaultdict

from anishift.services.subtitles import load_subtitles
from signs import WORK, read_track

rows = json.loads((WORK / "survey.json").read_text(encoding="utf-8"))
polish = [row for row in rows if row["polish"]]


def covered(sign, others):
    """Return the share of the sign's time during which the other track shows any sign."""
    shared = sum(max(0, min(sign.end, other.end) - max(sign.start, other.start)) for other in others)
    return shared / max(1, sign.end - sign.start)


groups = defaultdict(list)
total = 0
for row in polish:
    folder = WORK / "tracks" / row["folder"]
    own = read_track(folder / row["chosen"])
    english = {name: item for name, item in row["tracks"].items() if item["language"] == "eng"}
    if not english:
        continue
    best = max(english, key=lambda name: (english[name]["placed"], english[name]["signs"], english[name]["role"] == "dialogue"))
    donor = read_track(folder / best)
    missing = [sign for sign in donor.signs if covered(sign, own.signs) < 0.3]
    bare = [sign for sign in own.signs if not sign.placed]
    movable = [sign for sign in bare if any(other.placed and min(sign.end, other.end) - max(sign.start, other.start) > 0.5 * (sign.end - sign.start) for other in donor.signs)]
    any_more = max((item["signs"] for name, item in row["tracks"].items() if item["language"] not in {"pol", "jpn"}), default=0)
    res = [load_subtitles(folder / name).info.get("PlayResY", "-") for name in (row["chosen"], best)]
    row["reach"] = {"own": len(own.signs), "donor": len(donor.signs), "donor_file": best, "donor_placed": sum(sign.placed for sign in donor.signs),
                    "missing": len(missing), "missing_placed": sum(sign.placed for sign in missing), "movable": len(movable), "any": any_more}
    reach = row["reach"]
    print(f"{row['video'][:46]:46} pol {reach['own']:3} {row['chosen'][-3:]} | {best} {reach['donor']:3} (ustawione {reach['donor_placed']:3}) | brak po polsku {reach['missing']:3} (ust. {reach['missing_placed']:3}) | do przeniesienia {reach['movable']:3} | inny język {any_more:3} | {'/'.join(res)}")
    groups[row["series"]].append(row)

(WORK / "reach.json").write_text(json.dumps(polish, ensure_ascii=False, indent=1), encoding="utf-8")
more = [row for row in polish if row.get("reach") and row["reach"]["donor"] >= row["reach"]["own"] + 5]
any_language = [row for row in polish if row.get("reach") and max(row["reach"]["any"], row["reach"]["donor"]) >= row["reach"]["own"] + 5]
useful = [row for row in polish if row.get("reach") and row["reach"]["missing_placed"] + row["reach"]["movable"] >= 5]
for label, part in (("ang. >=5 więcej", more), ("dowolny język >=5 więcej", any_language), ("co najmniej 5 ustawionych szyldów do wzięcia", useful)):
    print(label, len(part), "odc.,", len({row["series"] for row in part}), "serii:", sorted({row["series"][:24] for row in part}))
