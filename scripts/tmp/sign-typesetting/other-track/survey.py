"""Count, for each ready episode, the signs of the track AniShift uses and of the other tracks of the same file."""

import json
import re

from anishift.errors import AniShiftError
from signs import WORK, chosen_of, info_of, read_track, role_of

rows = []
for folder in sorted((WORK / "tracks").iterdir()):
    info = info_of(folder)
    chosen = chosen_of(info)
    series = re.split(r" - S\d+E|\.S\d+E| - \d+ \[", info["video"])[0]
    row = {"folder": folder.name, "series": series, "video": info["video"], "chosen": chosen and chosen["file"], "polish": bool(chosen) and chosen["language"] == "pol", "tracks": {}}
    for track in info["tracks"]:
        try:
            read = read_track(folder / track["file"])
        except AniShiftError as error:
            print("broken", folder.name, track["file"], str(error)[:80])
            continue
        row["tracks"][track["file"]] = {"title": track["title"], "language": track["language"], "role": role_of(track, info["duration"]), "events": len(read.dialogue),
                                        "signs": len(read.signs), "placed": sum(sign.placed for sign in read.signs)}
    rows.append(row)
    if row["polish"]:
        own = row["tracks"][row["chosen"]]
        english = " ".join(f"{name}[{item['title'][:14]}]{item['signs']}/{item['placed']}" for name, item in row["tracks"].items() if item["language"] == "eng")
        best = sorted(((item["signs"], item["placed"], name) for name, item in row["tracks"].items() if item["language"] not in {"eng", "pol"}), reverse=True)[:3]
        print(f"{info['video'][:52]:52} pol {own['signs']}/{own['placed']} | {english} | inne {best}", flush=True)
(WORK / "survey.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print(len(rows), "episodes,", sum(row["polish"] for row in rows), "from a Polish track,", len({row["series"] for row in rows if row["polish"]}), "series")
