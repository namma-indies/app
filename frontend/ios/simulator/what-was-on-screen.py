"""Prints what the app showed when a simulator run failed, so that the job's log
says enough without downloading its pictures."""

import json
import sys
from pathlib import Path


def walk(node, seen):
    if isinstance(node, dict):
        label = " ".join(
            str(node[k]).strip() for k in ("text", "accessibilityText", "hintText") if node.get(k)
        )
        if label and "bounds" in node and (label, node["bounds"]) not in seen:
            seen.add((label, node["bounds"]))
            print(f"  {node['bounds']}  {label[:120]}")
        for value in node.values():
            walk(value, seen)
    elif isinstance(node, list):
        for value in node:
            walk(value, seen)


for path in sorted(Path(sys.argv[1]).rglob("*.json")):
    print(f"On screen, from {path.name}:")
    walk(json.loads(path.read_text()), set())
for path in sorted(Path(sys.argv[1]).rglob("maestro.log")):
    print(f"Last lines of {path.name}:")
    print("\n".join(line[:300] for line in path.read_text(errors="replace").splitlines()[-25:]))
