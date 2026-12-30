#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mine a kernel Image for a Samsung device straight from FUS firmware.

Drives crucible's `fusdl.py` (download + decrypt + extract AP) then runs
`scripts/mine_kernel.py` on the AP tar and writes a catalogue fragment.

Requires the crucible workbench (default ~/Desktop/Unbolt One/Programs/crucible)
with network access to Samsung FUS. Firmware bundles are 10-30 GB; downloads are
resumable (Range), and an already-extracted AP tar is reused.

Example:
  python3 scripts/fus_mine.py --device SM-S928B --work-dir /mnt/windata/factory/SM-S928B
"""
import argparse
import glob
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CRUCIBLE = Path.home() / "Desktop" / "Unbolt One" / "Programs" / "crucible"


def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    p = subprocess.run([str(c) for c in cmd], **kw)
    return p.returncode


def main():
    ap = argparse.ArgumentParser(description="FUS -> kernel Image miner")
    ap.add_argument("--device", required=True, help="model id, e.g. SM-S928B")
    ap.add_argument("--region", default="EUX")
    ap.add_argument("--version", default="", help="firmware version override (default: latest)")
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--crucible", default=str(DEFAULT_CRUCIBLE))
    ap.add_argument("--manager", default="kernelsu-next")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--prune-ap", action="store_true", help="delete the downloaded/decrypted AP tar (and any leftover bundle) after the Image is mined; keep meta + Image only")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    fusdl = Path(args.crucible) / "fusdl.py"
    if not fusdl.exists():
        print("error: fusdl.py not found at %s (pass --crucible)" % fusdl, file=sys.stderr)
        return 1
    work = Path(args.work_dir)
    work.mkdir(parents=True, exist_ok=True)

    # 1) resolve version + AP filename
    cmd = [sys.executable, str(fusdl), "info", "-m", args.device, "-r", args.region, "--json"]
    if args.version:
        cmd += ["-v", args.version]
    print("+", " ".join(cmd), flush=True)
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        print("error: fusdl info failed: %s" % (p.stderr or p.stdout)[-400:], file=sys.stderr)
        return 1
    info = json.loads(p.stdout[p.stdout.index("{"):])
    ap_name = (info or {}).get("part_files", {}).get("AP", "")
    fw = (info or {}).get("version", args.version or "LATEST").split("/")[0]
    android = ""
    if "_OS" in ap_name:
        android = ap_name.rsplit("_OS", 1)[1].split(".")[0]
    print("device=%s fw=%s android=%s ap=%s" % (args.device, fw, android or "?", ap_name), flush=True)

    # 2) download + extract AP only (reuses the AP tar if already present)
    existing = sorted(glob.glob(str(work / "**" / "AP_*.tar.md5"), recursive=True))
    if existing and not args.dry_run:
        ap_tar = Path(existing[0])
        print("reusing extracted AP:", ap_tar)
    else:
        dl = [sys.executable, str(fusdl), "download", "-m", args.device, "-r", args.region, "-o", str(work), "--parts", "AP", "--no-keep"]
        if args.version:
            dl += ["-v", args.version]
        if args.dry_run:
            print("+", " ".join(dl)); return 0
        rc = run(dl)
        if rc != 0:
            print("error: fusdl download failed rc=%s" % rc, file=sys.stderr)
            return rc
        found = sorted(glob.glob(str(work / "**" / "AP_*.tar.md5"), recursive=True))
        if not found:
            print("error: AP tar not found under %s after download" % work, file=sys.stderr)
            return 1
        ap_tar = Path(found[0])

    # 3) mine kernel Image + catalogue fragment
    out = Path(args.out_dir) if args.out_dir else (ROOT / "mined" / args.device / fw)
    out.mkdir(parents=True, exist_ok=True)
    tmpl = ROOT / "templates" / "devices" / (args.device + ".json")
    codename = json.loads(tmpl.read_text()).get("codename", "") if tmpl.exists() else ""
    rc = run([sys.executable, str(ROOT / "scripts" / "mine_kernel.py"), "mine", "--source", str(ap_tar),
              "--device", args.device, "--firmware", fw, "--android", android,
              "--manager", args.manager, "--out-dir", str(out)])
    if rc != 0:
        return rc
    rc = run([sys.executable, str(ROOT / "scripts" / "mine_kernel.py"), "fragment",
              "--meta", str(out / "mine-meta.json"), "--manager", args.manager,
              "--codename", codename, "--out", str(out / "catalog-fragment.json")])
    if rc == 0 and args.prune_ap:
        # firmware bundle/AP is disposable once the Image + hashes are pinned
        for f in [ap_tar] + list(Path(work).glob("*.enc*")) + list(Path(work).glob("*.zip")):
            try:
                if f.exists():
                    f.unlink()
                    print("pruned", f, flush=True)
            except OSError as e:
                print("warn: could not prune %s: %s" % (f, e), file=sys.stderr)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
