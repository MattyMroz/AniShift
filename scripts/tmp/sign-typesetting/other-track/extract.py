"""Extract every text subtitle track and every font of each ready MKV, one file at a time."""

from typing import Final
import os
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT: Final = Path(__file__).resolve().parents[3]
"""Root folder that the paths of this script start from."""
READY: Final = ROOT / "workspace" / "ready"
"""Folder with the finished episodes."""
WORK: Final = Path(os.environ["SIGN_TRIAL_DIR"]) / "szyldy"
"""Folder of the extracted tracks, under SIGN_TRIAL_DIR."""
PROBE, EXTRACT = ROOT / "external/bin/ffmpeg/ffprobe.exe", ROOT / "external/bin/mkvtoolnix/mkvextract.exe"
KINDS: Final = {"ass": "ass", "subrip": "srt"}
"""File ending of each subtitle codec."""


def folder_of(video):
    return WORK / "tracks" / re.sub(r"[^\w-]+", "_", video.stem)[:90]


def main():
    for video in sorted(READY.glob("*.mkv")):
        folder = folder_of(video)
        if (folder / "info.json").exists():
            continue
        started = time.time()
        folder.mkdir(parents=True, exist_ok=True)
        probe = json.loads(subprocess.run([PROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", video], capture_output=True, check=True).stdout)
        tracks, command, fonts, attached = [], [EXTRACT, video, "tracks"], ["attachments"], 0
        for stream in probe["streams"]:
            tags = {key.lower(): value for key, value in stream.get("tags", {}).items()}
            if "filename" in tags:
                attached += 1
                if re.search(r"\.(ttf|otf|ttc)$", tags["filename"], re.IGNORECASE):
                    fonts.append(f"{attached}:{folder / 'fonts' / Path(tags['filename']).name}")
                continue
            if stream["codec_type"] == "subtitle" and stream.get("codec_name") in KINDS:
                name = f"{stream['index']:02d}-{tags.get('language', 'und')}.{KINDS[stream['codec_name']]}"
                entries = next((int(value) for key, value in tags.items() if key.startswith("number_of_frames")), None)
                tracks.append({"id": stream["index"], "file": name, "language": tags.get("language"), "title": tags.get("title", ""),
                               "forced": bool(stream["disposition"]["forced"]), "default": bool(stream["disposition"]["default"]), "entries": entries})
                command.append(f"{stream['index']}:{folder / name}")
        if tracks:
            done = subprocess.run(command + (fonts if len(fonts) > 1 else []), capture_output=True)
            if done.returncode > 1:
                sys.exit(done.stdout.decode(errors="replace")[-500:])
        picture = next(stream for stream in probe["streams"] if stream["codec_type"] == "video")
        info = {"video": video.name, "duration": float(probe["format"]["duration"]), "width": picture["width"], "height": picture["height"], "tracks": tracks}
        (folder / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{video.name[:60]:60} {len(tracks)} tracks {len(fonts) - 1} fonts {time.time() - started:.1f} s", flush=True)


if __name__ == "__main__":
    main()
