#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate the device roster: templates/devices/*.json against catalog.json."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    catalog = json.loads((ROOT / "catalog.json").read_text())
    cat_devices = {d["id"]: d for d in catalog.get("devices", [])}
    templates = {}
    for p in sorted((ROOT / "templates" / "devices").glob("*.json")):
        t = json.loads(p.read_text())
        if not t.get("id") or not t.get("codename"):
            print("error: template %s missing id/codename" % p.name, file=sys.stderr)
            return 1
        if t["id"] in templates:
            print("error: duplicate template id %s" % t["id"], file=sys.stderr)
            return 1
        templates[t["id"]] = t
    errors = 0
    for did, t in templates.items():
        in_cat = did in cat_devices
        if t.get("status") == "verified" and not in_cat:
            print("error: %s marked verified but absent from catalog.json" % did)
            errors += 1
        if in_cat:
            fws = [f["id"] for f in cat_devices[did].get("firmwares", [])]
            missing = [f for f in t.get("firmwares_in_catalog", []) if f not in fws]
            if missing:
                print("error: %s template lists firmwares not in catalog: %s" % (did, missing))
                errors += 1
        print("%-10s %-10s %-9s catalog=%s" % (did, t["codename"], t.get("status"), "yes" if in_cat else "no"))
    for did in cat_devices:
        if did not in templates:
            print("warn: catalog device %s has no template" % did)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
