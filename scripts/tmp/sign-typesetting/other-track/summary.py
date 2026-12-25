"""Add up the final run: signs, captions, pairing without a model, cost, and the promises about the dialogue."""

import json
import sys

from anishift.services.subtitles import load_subtitles, visible_text
from borrow import REPEATED, alike
from pairing import plan_of, tracks_of, typeset, words
from signs import WORK

sys.stdout.reconfigure(encoding="utf-8")
total = {}
for path in sorted((WORK / "out").glob("*/report.json")):
    report = json.loads(path.read_text(encoding="utf-8"))
    info, polish, donor, spoken = tracks_of(WORK / "tracks" / path.parent.name)
    plan = plan_of(polish, donor, spoken)
    captions = [number for number, sign in enumerate(polish.signs) if not sign.placed]
    places = [number for number in captions if any(typeset(sign, donor) and min(sign.end, polish.signs[number].end) - max(sign.start, polish.signs[number].start) > 0.5 * (polish.signs[number].end - polish.signs[number].start) for sign in donor.signs)]
    alone = [other for number, other in plan.moved.items() if typeset(donor.signs[number], donor)]
    after, today = load_subtitles(path.parent / "after.ass"), load_subtitles(path.parent / "today.ass")
    old = {(event.start, event.end, " ".join(visible_text(event.text).split())) for event in today.events}
    new = {(event.start, event.end, " ".join(visible_text(event.text).split())) for event in after.events}
    dropped = {" ".join(text.split()) for text in report["dropped"]}
    gone = [line for line in old - new if line[2] not in dropped]
    added = [event for event in after.events if (event.start, event.end, " ".join(visible_text(event.text).split())) not in old]
    twice = [(visible_text(event.text)[:50], visible_text(line.text)[:50]) for event in added for line in after.events
             if line is not event and min(event.end, line.end) - max(event.start, line.start) > 0.5 * min(event.end - event.start, line.end - line.start) and visible_text(line.text) != visible_text(event.text)
             and len(words(visible_text(event.text))) > 1 and alike(visible_text(event.text), visible_text(line.text)) >= REPEATED and alike(visible_text(line.text), visible_text(event.text)) >= REPEATED]
    row = {"donor": len(donor.signs), "added": len(report["rows"]), "captions": len(captions), "with a place": len(places), "paired by time alone": len(alone), "replaced": len(report["dropped"]),
           "requests": report["cost"]["requests"], "tokens": report["cost"]["in"] + report["cost"]["out"], "model s": report["cost"]["seconds"], "gone lines": len(gone), "twice": len(twice)}
    print(f"{report['video'][:44]:44} {row} {gone[:2]} {twice[:3]}")
    if any(line["typeset"] for line in report["rows"]) or places:
        for key, value in row.items():
            total[key] = round(total.get(key, 0) + value, 1)
        total["episodes"] = total.get("episodes", 0) + 1
print("episodes with placed signs", total)
