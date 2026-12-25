"""Extract every text subtitle track of episodes and count the signs each track holds, judged by the AniShift classifier."""

from typing import Final
import json
import re
import subprocess
import sys
from pathlib import Path

from anishift.services.subtitles import is_drawing,load_subtitles, split_subtitles, visible_text
from anishift.services.subtitles.classifier import sung

out, wanted = Path(sys.argv[1]), sys.argv[2]
READY: Final = Path("workspace/ready").resolve()
"""Folder with the finished episodes."""
FFMPEG: Final = Path("external/bin/ffmpeg").resolve()
"""FFmpeg binary of the project."""
EPISODE: Final = re.compile(r"^(.*?)(?: - |\.)(S\d+E\d+|\d{2}(?= \[))")
"""Series name and episode number in a file name."""


def signs_of(path):
    split = split_subtitles(load_subtitles(path), kind=path.suffix[1:])
    dialogue = [event for event in split.subs.events if event.type == "Dialogue"]
    shown = [event for event, decision in zip(dialogue, split.decisions, strict=True)
             if decision == "displayed" and not is_drawing(event.text) and visible_text(event.text).strip()
             and not sung(event)]
    return [(event.start / 1000, event.end / 1000, visible_text(event.text)) for event in shown], len(dialogue)


if wanted == "series":
    chosen = {}
    for path in sorted(READY.glob("*.mkv")):
        found = EPISODE.match(path.name)
        chosen.setdefault(found.group(1) if found else path.stem, path)
    chosen = {path.stem[:60]: path for path in chosen.values()}
else:
    prefixes = json.loads(Path(wanted).read_text(encoding="utf-8"))
    chosen = {name: next(path for path in sorted(READY.glob("*.mkv")) if path.name.startswith(prefix)) for name, prefix in prefixes.items()}
report = {}
for name, path in chosen.items():
    folder = out / re.sub(r"[^\w-]+", "_", name)
    folder.mkdir(parents=True, exist_ok=True)
    probe = json.loads(subprocess.run(
        [FFMPEG / "ffprobe.exe", "-v", "error", "-select_streams", "s", "-show_entries",
         "stream=index,codec_name:stream_tags=language,title", "-of", "json", path], capture_output=True, check=True).stdout)
    tracks, command = [], [FFMPEG / "ffmpeg.exe", "-v", "error", "-y", "-i", path]
    for stream in probe["streams"]:
        kind = {"ass": "ass", "subrip": "srt"}.get(stream["codec_name"])
        if kind is None:
            continue
        tags = stream.get("tags", {})
        target = folder / f"{stream['index']:02d}-{tags.get('language', 'und')}.{kind}"
        tracks.append((target, tags.get("language", "und"), tags.get("title", "")))
        command += ["-map", f"0:{stream['index']}", "-c", "copy", target]
    if not all(target.exists() for target, _, _ in tracks):
        subprocess.run(command, check=True)
    rows = []
    for target, language, title in tracks:
        try:
            signs, total = signs_of(target)
        except Exception as error:  # noqa: BLE001 - a broken track is a row of the report, not the end of the survey
            rows.append({"track": target.name, "title": title, "error": str(error)[:80]})
            continue
        rows.append({"track": target.name, "language": language, "title": title, "events": total, "signs": len(signs),
                     "moments": len({round(start) for start, _, _ in signs})})
    used = path.with_name(path.stem + ".pl.ass")
    ours = None
    if used.exists():
        signs, total = signs_of(used)
        ours = {"events": total, "signs": len(signs), "moments": len({round(start) for start, _, _ in signs})}
    report[name] = {"tracks": rows, "ours": ours}
    line = " ".join(f"{row['track'][:6]}{'!' if 'orced' in row['title'] or 'ign' in row['title'] else ''}={row.get('signs')}/{row.get('events')}" for row in rows)
    print(f"{name[:44]:44} nasz={ours and (ours['signs'], ours['events'])} | {line}", flush=True)
(out / f"tracks-{Path(wanted).stem}.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
