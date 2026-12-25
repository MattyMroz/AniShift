"""Fetch one middle episode of every series in the public Shisha folder: shisha-all.py plan | get."""

from typing import Final
import os
import base64
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

sys.stdout.reconfigure(encoding="utf-8")
FOLDER, KEY = os.environ["SHISHA_FOLDER"], os.environ["SHISHA_KEY"]
HERE: Final = Path(__file__).parent
"""Folder of this script."""
OUT: Final = HERE / "kfx" / "wzorce" / "shisha-seri\x65"
"""Folder of the downloaded files."""
API: Final = "https://g.api.mega.co.nz/cs"
"""Endpoint of the file host."""
LIMIT: Final = 60 * 2**20
"""Largest file to download, in bytes."""


def decode(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def cipher(key, mode):
    return Cipher(algorithms.AES(key), mode).decryptor()


def nodes(http):
    data = http.post(API, params={"id": 1, "n": FOLDER}, json=[{"a": "f", "c": 1, "r": 1}]).raise_for_status().json()[0]["f"]
    keys, found, waiting = {"": decode(KEY)}, {}, list(data)
    for _ in range(12):
        left = []
        for node in waiting:
            pairs = [part.split(":", 1) for part in node.get("k", "").split("/") if ":" in part]
            opened = None
            for _owner, sealed in pairs:
                for base in [keys[""]]:
                    key = cipher(base, modes.ECB()).update(decode(sealed))
                    aes = bytes(a ^ b for a, b in zip(key[:16], key[16:])) if node["t"] == 0 else key[:16]
                    if len(aes) != 16:
                        continue
                    attrs = cipher(aes, modes.CBC(bytes(16))).update(decode(node["a"])[: len(decode(node["a"])) // 16 * 16])
                    if attrs.startswith(b'MEGA{"'):
                        opened = key, aes, json.loads(attrs[4:].rstrip(b"\0").decode("utf-8", "replace"))["n"]
                if opened:
                    break
            if opened is None:
                left.append(node)
                continue
            key, aes, name = opened
            if node["t"] != 0:
                keys[node["h"]] = aes
            found[node["h"]] = {"name": name, "type": node["t"], "parent": node.get("p"), "size": node.get("s", 0), "key": key, "aes": aes}
        if len(left) == len(waiting):
            break
        waiting = left
    return found, len(waiting)


def parents(found, handle):
    parts = []
    while handle in found:
        parts.append(found[handle]["name"])
        handle = found[handle]["parent"]
    return parts[::-1]


def safe(name):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).rstrip(" .")[:110]


def number(name):
    clean = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", name)
    hits = re.findall(r"(?:- |E|\s)(\d{1,3})(?:v\d)?(?=\D|$)", clean) or re.findall(r"\[(\d{1,3})\]", name)
    return int(hits[-1]) if hits else 0


with httpx.Client(timeout=240, follow_redirects=True) as http:
    found, closed = nodes(http)
    series = defaultdict(list)
    for handle, item in found.items():
        if item["type"] == 0 and item["name"].lower().endswith((".ass", ".ssa")):
            path = parents(found, handle)
            if "18" not in "/".join(re.findall(r"\[[^\]]*18[^\]]*\]", "/".join(path[1:-1]))):
                series["/".join(path[1:-1]) or path[-1]].append((number(item["name"]), item["name"], handle, item["size"]))
    print("odczytane", len(found), "nieodczytane", closed, "folderów z napisami", len(series), "plików", sum(map(len, series.values())))
    chosen = []
    for folder, rows in sorted(series.items()):
        rows.sort()
        songs = [row for row in rows if re.search(r"NC ?(OP|ED)|\b(OP|ED)\b", row[1])]
        fits = [row for row in rows if row[3] <= LIMIT] or []
        if fits:
            chosen.append((folder, fits[len(fits) // 2]))
        if len(fits) >= 10:
            chosen.append((folder, fits[-2]))
        chosen += [(folder, row) for row in songs[:4] if row[3] <= LIMIT and (folder, row) not in chosen]
    total = sum(row[3] for _, row in chosen)
    print("do pobrania", len(chosen), "plików", total // 2**20, "MB")
    if sys.argv[1] == "plan":
        for folder, row in chosen[:12]:
            print("  ", folder[-60:], "|", row[1][-70:], row[3] // 1024, "KB")
        sys.exit()
    done, failed = 0, []
    for folder, (_, name, handle, size) in chosen:
        target = OUT / safe(folder.replace("/", " - ")) / safe(Path(name).stem)
        target = target.with_name(target.name + ".ass")
        if len(str(target)) > 235:
            target = OUT / safe(folder.split("/")[0])[:40].rstrip(" .") / (safe(Path(name).stem)[:40].rstrip(" .") + "-" + handle + ".ass")
        if target.is_file() and target.stat().st_size == size:
            done += 1
            continue
        for attempt in range(3):
            try:
                link = http.post(API, params={"id": 2, "n": FOLDER}, json=[{"a": "g", "g": 1, "n": handle}]).raise_for_status().json()[0]
                item = found[handle]
                plain = cipher(item["aes"], modes.CTR(item["key"][16:24] + bytes(8))).update(http.get(link["g"]).raise_for_status().content)
                assert len(plain) == size
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(plain)
                done += 1
                break
            except (httpx.HTTPError, AssertionError, KeyError, TypeError) as error:
                time.sleep(5 * (attempt + 1))
                problem = type(error).__name__
        else:
            failed.append((name, problem))
        if done % 25 == 0:
            print("pobrane", done, flush=True)
        time.sleep(0.3)
    print("GOTOWE", done, "nieudane", len(failed), failed[:5])
