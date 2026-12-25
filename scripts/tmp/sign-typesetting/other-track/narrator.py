"""Estimate what the narrator would do: captions read as dialogue today, and signs that fit a pause today and after."""

import json
import re
import sys

from anishift.services.subtitles import load_subtitles, sign_candidates, split_subtitles, visible_text
from anishift.services.subtitles.signs import __file__ as _signs_file  # noqa: F401 - the weights this estimate leaves out
from pairing import tracks_of
from signs import WORK

LETTERS_PER_S = 15
"""Rough reading speed of the narrator, only for this estimate."""
sys.stdout.reconfigure(encoding="utf-8")


def fitting(path):
    """Count sign candidates and those with enough silence inside their own window."""
    split = split_subtitles(load_subtitles(path), kind="ass")
    speech = sorted((line.start, line.end) for line in split.spoken)
    found = [candidate for candidate in sign_candidates(split) if re.search(r"[^\W\d_]{2}", candidate.text)]
    fit = 0
    for candidate in found:
        busy = [(start, end) for start, end in speech if start < candidate.end + 1500 and end > candidate.start]
        at, longest = candidate.start, 0
        for start, end in [*busy, (candidate.end + 1500, 0)]:
            longest = max(longest, start - at)
            at = max(at, end)
        fit += longest / 1000 >= len(candidate.text) / LETTERS_PER_S and candidate.weight_for > candidate.weight_against
    return len(split.spoken), len(found), fit


for path in sorted((WORK / "out").glob("*/report.json")):
    report = json.loads(path.read_text(encoding="utf-8"))
    info, polish, donor, spoken = tracks_of(WORK / "tracks" / path.parent.name)
    read = [sign for sign in polish.signs if not sign.placed and polish.split.decisions[sign.events[0]] == "spoken"]
    moved = [sign for sign in read if sign.text in report["dropped"]]
    print(f"{report['video'][:44]:44} captions read as dialogue today {len(read):3}, of them moved into signs {len(moved):3} | spoken, signs, fit a pause: today {fitting(path.parent / 'today.ass')} after {fitting(path.parent / 'after.ass')}")
