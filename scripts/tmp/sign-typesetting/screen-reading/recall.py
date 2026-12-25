"""Measure how many signs that human translators made fall on moments where the OCR saw Japanese writing."""

from typing import Final
import sys

from anishift.services.subtitles import load_subtitles, split_subtitles, visible_text
from anishift.services.subtitles.classifier import sung
from common import WORK, clock, letters, scan_of, songs_of, video_of

BEST: Final = {"series-09": "04-eng.ass", "series-24": "02-eng.ass", "series-01": "02-eng.ass", "series-18": "02-eng.ass", "series-15": "02-eng.ass", "series-14": "02-eng.ass",
        "series-20": "04-eng.ass", "series-12": "02-eng.ass", "series-23": "02-eng.ass", "series-16": "02-eng.ass", "series-22": "04-eng.ass", "series-19": "02-eng.ass"}
"""Track with the most signs of each episode."""
total = [0, 0]
for name in sys.argv[1:] or BEST:
    path = WORK / "tracks" / name / BEST[name]
    split = split_subtitles(load_subtitles(path), kind="ass")
    events = [event for event in split.subs.events if event.type == "Dialogue"]
    everything = name in {"series-20", "series-09"}
    signs = [(event.start / 1000, event.end / 1000, visible_text(event.text).replace("\n", " ")) for event, decision in zip(events, split.decisions, strict=True)
             if (decision == "displayed" or everything) and not sung(event) and visible_text(event.text).strip()]
    frames = scan_of(name)["frames"]
    songs = sum(songs_of(video_of(name), frames), [])
    moments = {}
    for start, end, text in signs:
        if not any(a <= (start + end) / 2 <= b for a, b in songs):
            moments.setdefault(round(start * 2), (start, end, []))[2].append(text)
    seen, missed = 0, []
    for start, end, texts in moments.values():
        rows = [row for frame in frames if start - 0.5 <= frame["at"] + 0.46 <= end + 0.5 for row in frame["rows"] if letters(row["text"]) >= 1]
        seen += bool(rows)
        if not rows:
            missed.append(f"{clock(start)} {' / '.join(texts)[:40]}")
    total = [total[0] + seen, total[1] + len(moments)]
    print(name, f"{seen}/{len(moments)}", missed[:12])
print("razem", total)
