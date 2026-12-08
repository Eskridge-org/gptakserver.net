#!/usr/bin/env python3
"""Join services/nodered/flows/*.json back into one Node-RED flows.json."""

import json
from pathlib import Path

here = Path(__file__).resolve().parent
parts = here / "flows"
by_id = {}
for path in sorted(parts.glob("*.json")):
    if path.name in {"manifest.json", "order.json"}:
        continue
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        continue
    for node in data:
        by_id[node["id"]] = node
spec_path = parts / "000-arcgis-template.map.json"
if spec_path.exists():
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    spec_text = "".join((parts / name).read_text(encoding="utf-8") for name in spec["parts"])
    by_id[spec["id"]][spec["field"]] = spec_text
order = json.loads((parts / "order.json").read_text(encoding="utf-8"))
flows = [by_id[node_id] for node_id in order]
dest = here / "flows.json"
dest.write_text(json.dumps(flows), encoding="utf-8")
print(f"wrote {dest} ({len(flows)} nodes)")
