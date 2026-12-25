import importlib.util
import re
import sys

import httpx

spec = importlib.util.spec_from_file_location("shisha_all", sys.argv[1])
module = importlib.util.module_from_spec(spec)
source = open(sys.argv[1], encoding="utf-8").read()
cut = source.find("\nif __name__")
exec(compile(source if cut < 0 else source[:cut], sys.argv[1], "exec"), module.__dict__)
with httpx.Client(timeout=90) as http:
    found, _left = module.nodes(http)


def path(node):
    names = [node["name"]]
    while node.get("parent") in found:
        node = found[node["parent"]]
        names.append(node["name"])
    return "/".join(reversed(names))


pattern = re.compile(sys.argv[2], re.I)
rows = sorted((path(node), node["size"]) for node in found.values() if node["type"] == 0)
for name, size in rows:
    if pattern.search(name):
        print(round(size / 2**20, 1), "MB", name[-150:])
