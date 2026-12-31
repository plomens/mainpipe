#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolve the newest N official firmwares for every device in the roster.

For each template in templates/devices/*.json this asks the public Orbit FOTA
endpoint for the model's advertised build list, resolves every candidate through
the Orbit FUS endpoint (same service fus_mine_orbit.py mines from) and orders
them by the FUS file date embedded in the official firmware filename
(``SM-S928B_5_20261207184431_...zip`` -> 2026-12-07).  The newest N builds are
written back to the template (``firmware_history``) and summarised in
dist/firmware-history.json so the churn driver can mine them.

Usage:
  python3 scripts/firmware_history.py --all --count 5
  python3 scripts/firmware_history.py --device SM-S928B --count 5
"""
import argparse
import concurrent.futures
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROXY = "https://www.getyahrootback.com/api/orbit"
DATE_RE = re.compile(r"_(\d{8})\d{6}_")


def get_json(url, tries=3, timeout=40):
    last = ""
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"user-agent": "unbolt-firmware-history"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as exc:  # noqa: BLE001 - network errors are reported, not raised
            last = str(exc)
            time.sleep(2 * (attempt + 1))
    return {"ok": False, "error": last}


def resolve(model, csc, version):
    url = PROXY + "/resolve?" + urllib.parse.urlencode({"model": model, "csc": csc, "version": version})
    return get_json(url)


def history_for(model, csc, count):
    listing = get_json(PROXY + "/versions?" + urllib.parse.urlencode({"model": model, "csc": csc}))
    if not listing.get("ok"):
        raise RuntimeError("versions failed: %s" % listing.get("error"))
    latest_build = str(listing.get("latest", "")).split("/")[0].strip()
    prefix = latest_build[:6]  # model + EUX/region letter (XX, OX, ...), rejects odd carrier builds
    candidates, seen = [], set()
    for version in [listing.get("latest", "")] + [u.get("version", "") for u in listing.get("upgrades", [])]:
        build = version.split("/")[0].strip()
        if not build or build in seen or not build.startswith(prefix):
            continue
        seen.add(build)
        candidates.append(version)

    def one(version):
        info = resolve(model, csc, version)
        if not info.get("ok"):
            return None
        filename = info.get("filename", "")
        m = DATE_RE.search(filename)
        if not m:
            return None
        ap = (info.get("parts") or {}).get("AP", "")
        android = ""
        am = re.search(r"_OS(\d+)", ap)
        if am:
            android = am.group(1)
        return {
            "build": info.get("version", version).split("/")[0],
            "version": info.get("version", version),
            "date": m.group(1),
            "filename": filename,
            "android": android,
            "ap_name": ap,
            "size": info.get("size"),
        }

    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for row in pool.map(one, candidates):
            if row:
                rows.append(row)
    rows.sort(key=lambda r: r["date"], reverse=True)
    return listing.get("latest", ""), rows[:count], len(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--device", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--csc", default="")
    ap.add_argument("--count", type=int, default=5)
    ap.add_argument("--out", default=str(ROOT / "dist" / "firmware-history.json"))
    args = ap.parse_args()

    tmpl_dir = ROOT / "templates" / "devices"
    if args.all:
        devices = sorted(p.stem for p in tmpl_dir.glob("*.json"))
    else:
        devices = sorted(args.device)
    if not devices:
        print("error: pass --all or --device", file=sys.stderr)
        return 1

    summary = {}
    for did in devices:
        path = tmpl_dir / (did + ".json")
        tmpl = json.loads(path.read_text())
        csc = args.csc or (tmpl.get("fus_latest") or {}).get("region") or "EUX"
        try:
            latest, rows, resolved = history_for(did, csc, args.count)
        except Exception as exc:  # noqa: BLE001 - keep going for the other devices
            print("FAIL %s: %s" % (did, exc), flush=True)
            summary[did] = {"error": str(exc)}
            continue
        tmpl["firmware_history"] = rows
        tmpl["firmware_history_checked"] = time.strftime("%Y-%m-%d")
        path.write_text(json.dumps(tmpl, indent=1) + "\n")
        summary[did] = {"csc": csc, "latest": latest, "resolved": resolved,
                        "history": [r["build"] for r in rows]}
        print("%s %s -> %s (%d resolved)" % (did, csc, ", ".join(r["build"] for r in rows), resolved), flush=True)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"schema": 1, "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                               "count": args.count, "devices": summary}, indent=1) + "\n")
    print("wrote %s" % out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
