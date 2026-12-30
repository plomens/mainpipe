#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Grab the latest root-manager apps + aarch64 LKM modules from official releases.

Downloads selected assets into --dest, hashes them and writes rooters.json.
Selection: manager APK (arm64/universal) + aarch64 KernelSU/Root LKM .ko +
ksud/ksuinit for aarch64. No third-party mirrors; only the listed GitHub repos.
"""
import argparse, hashlib, json, os, re, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPOS = [
    {"id": "kernelsu", "repo": "tiann/KernelSU", "kind": "KernelSU"},
    {"id": "kernelsu-next", "repo": "KernelSU-Next/KernelSU-Next", "kind": "KernelSU-Next"},
    {"id": "magisk", "repo": "topjohnwu/Magisk", "kind": "Magisk"},
    {"id": "kitsune", "repo": "Jordan231111/KitsuneMagisk", "kind": "Kitsune Magisk (community continuation)"},
    {"id": "apatch", "repo": "bmax121/APatch", "kind": "APatch"},
    {"id": "sukisu", "repo": "SukiSU-Ultra/SukiSU-Ultra", "kind": "SukiSU-Ultra"},
    {"id": "resukisu", "repo": "ReSukiSU/ReSukiSU", "kind": "ReSukiSU (BakaSU)"},
]
# asset names that matter for the factory: manager APK, aarch64 LKM, ksud/ksuinit aarch64
KEEP = [
    re.compile(r"arm64|aarch64|universal", re.I),
    re.compile(r"\.apk$", re.I),
]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def curl(url, head=False, out=None):
    cmd = ["curl", "-fsSL", "--max-time", "180", "--retry", "2"]
    if head:
        cmd += ["-I"]
    if out:
        cmd += ["-o", out]
    cmd.append(url)
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip()[-200:])
    return p.stdout


def latest_release(repo):
    """Resolve tag + asset names via github.com HTML (no api.github.com needed)."""
    import re as _re
    url = "https://github.com/%s/releases/latest" % repo
    p = subprocess.run(["curl", "-fsSI", "--max-time", "60", url], capture_output=True, text=True)
    loc = ""
    for line in (p.stdout or "").splitlines():
        if line.lower().startswith("location:"):
            loc = line.split(":", 1)[1].strip()
    tag = loc.rstrip("/").split("/")[-1] if "/tag/" in loc else ""
    if not tag:
        raise RuntimeError("no latest release")
    html = curl("https://github.com/%s/releases/expanded_assets/%s" % (repo, tag))
    assets = []
    for m in _re.finditer(r'href="(/[^"]+/releases/download/[^"]+)"', html):
        href = m.group(1)
        name = href.rsplit("/", 1)[-1]
        assets.append({"name": name, "url": "https://github.com" + href})
    return tag, assets


def wanted(name):
    low = name.lower()
    if low.endswith(".apk"):
        return True
    if low.endswith(".ko") and ("aarch64" in low or "arm64" in low) and "x86_64" not in low:
        return True
    if re.match(r"^(ksud|ksuinit)-aarch64|^ksuinit-aarch64", low):
        return True
    if "aarch64" in low and "sha256" in low:
        return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default=str(ROOT / "rooters"))
    ap.add_argument("--manifest", default=str(ROOT / "rooters.json"))
    ap.add_argument("--upload-release", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    manifest = {"schema": 1, "grabbedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "rooters": []}
    for spec in REPOS:
        entry = {"id": spec["id"], "kind": spec["kind"], "repo": spec["repo"], "tag": "", "assets": [], "error": ""}
        try:
            tag, assets = latest_release(spec["repo"])
        except Exception as e:
            entry["error"] = str(e)
            manifest["rooters"].append(entry)
            print("WARN %s: %s" % (spec["repo"], entry["error"]))
            continue
        entry["tag"] = tag
        for a in assets:
            name = a.get("name", "")
            if not wanted(name):
                continue
            out = dest / ("%s__%s" % (spec["id"], name))
            if args.dry_run:
                print("[dry] %s %s" % (spec["id"], name)); continue
            if not out.exists():
                try:
                    curl(a["url"], out=str(out))
                except Exception as e:
                    print("WARN download %s/%s failed: %s" % (spec["repo"], name, e)); continue
            entry["assets"].append({"name": name, "file": out.name, "size": out.stat().st_size, "sha256": sha256(out), "url": a.get("url", "")})
        manifest["rooters"].append(entry)
        print("%-14s %-10s %d assets" % (spec["id"], entry["tag"], len(entry["assets"])))
    if not args.dry_run:
        Path(args.manifest).write_text(json.dumps(manifest, indent=1) + "\n")
        print("wrote", args.manifest)
        if args.upload_release:
            print("note: release upload needs api.github.com; run `gh release upload mainpipe-rooters-v1 -R plomens/mainpipe rooters/*` when DNS/API is reachable")

if __name__ == "__main__":
    main()
