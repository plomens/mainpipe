#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mine + register the latest firmwares from templates/devices/*.json.

For each device template, walk its ``firmware_history`` (newest first). Every
firmware that is not yet a firmware entry in catalog.json is mined through
scripts/fus_mine_orbit.py (Range stream of the AP tar's boot.img.lz4 via the
public Orbit FUS endpoint), registered with scripts/catalog_fill.py and, unless
--no-upload, its stock Image uploaded to the mainpipe-assets-v1 GitHub release.

Resume-safe: anything already in catalog.json is skipped, and the temporary
work directory under /mnt/windata/factory is pruned after each firmware unless
--keep-work is passed.

Usage:
  python3 scripts/churn_roster.py --all
  python3 scripts/churn_roster.py --device SM-S928B --no-upload
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK_ROOT = Path(os.environ.get("CHURN_WORK_ROOT", "/mnt/windata/factory"))


def die(msg):
    print("error: " + msg, file=sys.stderr)
    raise SystemExit(1)


def catalog_firmwares(catalog):
    out = {}
    for dev in catalog.get("devices", []):
        out[dev.get("id")] = {f.get("id") for f in dev.get("firmwares", [])}
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--device", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--csc", default="")
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--keep-work", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--duplicates", action="store_true",
                    help="also mine firmwares whose build is already in catalog.json")
    ap.add_argument("--summary", default=str(ROOT / "dist" / "churn-run.json"))
    args = ap.parse_args()

    tmpl_dir = ROOT / "templates" / "devices"
    devices = sorted(p.stem for p in tmpl_dir.glob("*.json")) if args.all else sorted(args.device)
    if not devices:
        die("pass --all or --device")

    jobs = []
    for did in devices:
        path = tmpl_dir / (did + ".json")
        if not path.is_file():
            print("skip %s: no template" % did, flush=True)
            continue
        tmpl = json.loads(path.read_text())
        csc = args.csc or (tmpl.get("fus_latest") or {}).get("region") or "EUX"
        history = tmpl.get("firmware_history") or []
        if not history:
            print("skip %s: no firmware_history (run firmware_history.py first)" % did, flush=True)
            continue
        for row in history:
            jobs.append((did, csc, row))

    results = []
    mined = 0
    skipped = 0
    failed = 0
    started = time.time()
    for did, csc, row in jobs:
        if args.limit and (mined + failed) >= args.limit:
            break
        fw = row.get("build")
        if not fw:
            continue
        catalog = json.loads((ROOT / "catalog.json").read_text())
        have = catalog_firmwares(catalog).get(did, set())
        if fw in have and not args.duplicates:
            skipped += 1
            continue
        version = row.get("version") or fw
        work = WORK_ROOT / ("%s-%s" % (did, fw))
        out = work / "mined"
        t0 = time.time()
        cmd = [sys.executable, str(ROOT / "scripts" / "fus_mine_orbit.py"),
               "--device", did, "--csc", csc, "--version", version,
               "--work-dir", str(work), "--out-dir", str(out),
               "--accept-unbadged-gki"]
        print("[%s] mine %s %s" % (did, fw, version), flush=True)
        rc = subprocess.run(cmd).returncode
        status = "mined"
        err = ""
        if rc != 0:
            status = "mine-failed"
            err = "fus_mine_orbit rc=%s" % rc
        else:
            fill = [sys.executable, str(ROOT / "scripts" / "catalog_fill.py"),
                    "--device", did, "--fw", fw, "--mine-dir", str(out),
                    "--accept-unbadged-gki"]
            if not args.no_upload:
                fill.append("--upload")
            rc2 = subprocess.run(fill).returncode
            if rc2 != 0:
                status = "register-failed"
                err = "catalog_fill rc=%s" % rc2
            else:
                mined += 1
        if status != "mined":
            failed += 1
        dt = round(time.time() - t0, 1)
        print("[%s] %s %s in %ss%s" % (did, fw, status, dt, (" - " + err) if err else ""), flush=True)
        results.append({"device": did, "firmware": fw, "version": version,
                        "status": status, "error": err, "seconds": dt})
        if not args.keep_work and status in ("mined", "register-failed"):
            # prune only after the mine dir was copied to dist by catalog_fill or when mine failed to register
            try:
                shutil.rmtree(work)
            except FileNotFoundError:
                pass
        summary = {
            "schema": 1,
            "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "elapsed_seconds": round(time.time() - started, 1),
            "mined": mined, "skipped": skipped, "failed": failed,
            "results": results,
        }
        out_path = Path(args.summary)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(summary, indent=1) + "\n")
        tmp.replace(out_path)

    summary = {
        "schema": 1,
        "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_seconds": round(time.time() - started, 1),
        "mined": mined, "skipped": skipped, "failed": failed,
        "results": results,
    }
    out_path = Path(args.summary)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=1) + "\n")
    print("done: mined=%d skipped=%d failed=%d in %ss -> %s" %
          (mined, skipped, failed, summary["elapsed_seconds"], out_path), flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
