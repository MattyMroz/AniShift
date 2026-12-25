import importlib.util
import sys
from collections import defaultdict

import httpx

spec = importlib.util.spec_from_file_location("shisha_all", sys.argv[1])
module = importlib.util.module_from_spec(spec)
source = open(sys.argv[1], encoding="utf-8").read()
cut = source.find("\nif __name__")
exec(compile(source if cut < 0 else source[:cut], sys.argv[1], "exec"), module.__dict__)
with httpx.Client(timeout=90) as http:
    found, left = module.nodes(http)
print("pozycji", len(found), "nieodczytanych", left)
videos = [node for node in found.values() if node["type"] == 0 and node["name"].lower().endswith((".mkv", ".mp4"))]
print("filmów", len(videos), "razem GB", round(sum(node["size"] for node in videos) / 2**30, 1))
folders = defaultdict(list)
for node in videos:
    folders[found.get(node["parent"], {}).get("name", "?")].append(node)
for folder, items in sorted(folders.items(), key=lambda pair: -len(pair[1]))[:60]:
    print(len(items), round(sum(item["size"] for item in items) / len(items) / 2**20), "MB", folder[:60], "|", items[len(items) // 2]["name"][:70])
