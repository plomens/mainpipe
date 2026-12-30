#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mainpipe kernel miner — extract a flashable kernel Image from Samsung firmware.

Turns a stock Samsung AP tar(.md5) / boot.img / init_boot.img into a pinned,
hash-verified kernel Image (+ dtb / dtbo) that can be registered as a
catalogue asset and compiled into AnyKernel3 packages.

Subcommands:
  mine    extract Image/dtb/dtbo from firmware or boot image, hash, write meta
  fragment  print/merge a catalogue fragment from a mine meta.json
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import platform
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAGISKBOOT = ROOT / "ak3" / "template" / "tools" / "magiskboot"
MAGISKBOOT_HOST = ROOT / "tools" / "magiskboot-x86_64"
ARM64_MAGIC = b"\x7fELF\x02\x01\x01"  # 64-bit little-endian ELF
SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{3,64}$")


def die(msg):
    print("error: " + msg, file=sys.stderr)
    raise SystemExit(1)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if p.returncode != 0:
        die("command failed (%s): %s" % (" ".join(str(c) for c in cmd), (p.stderr or p.stdout).strip()[-400:]))
    return p.stdout


def lz4_decompress(src, dst):
    if shutil.which("lz4"):
        run(["lz4", "-d", "-f", str(src), str(dst)])
        return
    # fall back to python lz4 if available
    try:
        import lz4.frame  # type: ignore
    except Exception:
        die("lz4 tool missing (apt-get install lz4)")
    with open(src, "rb") as f, open(dst, "wb") as o:
        o.write(lz4.frame.decompress(f.read()))


def extract_from_ap(ap_path, workdir):
    """Extract boot.img / init_boot.img / dtbo.img from a Samsung AP tar or zip."""
    ap_path = str(ap_path)
    target_names = ("boot.img", "init_boot.img", "dtbo.img")
    found = {}
    if ap_path.endswith(".zip"):
        run(["unzip", "-o", "-q", ap_path, "-d", str(workdir)])
        for root, _dirs, files in os.walk(workdir):
            for fn in files:
                for tn in target_names:
                    if fn == tn or fn == tn + ".lz4":
                        found.setdefault(tn, Path(root) / fn)
    else:
        # tar(.md5) — list and extract only the images we need
        listing = run(["tar", "-tf", ap_path])
        members = [m for m in listing.splitlines() if os.path.basename(m) in ("boot.img", "boot.img.lz4", "init_boot.img", "init_boot.img.lz4", "dtbo.img", "dtbo.img.lz4")]
        if not members:
            die("no boot.img / init_boot.img / dtbo.img inside %s" % ap_path)
        run(["tar", "-xf", ap_path, "-C", str(workdir)] + members)
        for m in members:
            base = os.path.basename(m)
            if base.endswith(".lz4"):
                tn = base[:-4]
                raw = workdir / m
                out = workdir / tn
                lz4_decompress(raw, out)
                found[tn] = out
            else:
                found[base] = workdir / m
    return found


def unpack_boot(image_path, workdir):
    workdir.mkdir(parents=True, exist_ok=True)
    mb = workdir / "magiskboot"
    src_mb = MAGISKBOOT_HOST if (platform.machine() in ("x86_64", "AMD64") and MAGISKBOOT_HOST.exists()) else MAGISKBOOT
    shutil.copy(src_mb, mb)
    os.chmod(mb, 0o755)
    shutil.copy(image_path, workdir / "boot.img")
    p = subprocess.run([str(mb), "unpack", "boot.img"], cwd=workdir, capture_output=True, text=True)
    if p.returncode != 0:
        die("magiskboot unpack failed: %s" % (p.stderr or p.stdout).strip()[-300:])
    kernel = workdir / "kernel"
    if not kernel.exists() or kernel.stat().st_size < 1024:
        return None, None
    with open(kernel, "rb") as f:
        magic = f.read(4)
    # arm64 Linux Image starts with "MZ" (EFI stub) or an arm64 ELF header; compressed payloads are rejected
    if not (magic[:2] == b"MZ" or magic[:3] == b"\x7fEL"):
        die("unpacked kernel does not look like a Linux Image (magic %r)" % magic)
    if kernel.stat().st_size < 4 * 1024 * 1024:
        print("warn: kernel Image is only %d bytes" % kernel.stat().st_size, file=sys.stderr)
    dtb = workdir / "dtb" if (workdir / "dtb").exists() else None
    return kernel, dtb


def cmd_mine(args):
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mine-") as td:
        tmp = Path(td)
        src = Path(args.source)
        if not src.exists():
            die("source not found: %s" % src)
        if not SAFE_ID.match(args.device) or not SAFE_ID.match(args.firmware):
            die("device and firmware ids must be alphanumeric ids (3-64 chars)")
        # 1) locate boot image(s)
        if src.suffix in (".tar", ".md5", ".zip") or src.name.endswith(".tar.md5"):
            found = extract_from_ap(src, tmp)
        else:
            found = {src.name: src}
        boot = found.get("boot.img")
        init_boot = found.get("init_boot.img")
        dtbo = found.get("dtbo.img")
        if not boot and not init_boot:
            die("no boot.img or init_boot.img found in source")
        kernel = dtb = None
        for label, img in (("boot", boot), ("init_boot", init_boot)):
            if not img:
                continue
            k, d = unpack_boot(img, tmp / ("unpack-" + label))
            if k:
                kernel, dtb = k, d
                break
        if not kernel:
            die("no kernel Image found in boot/init_boot (unpack yielded no kernel)")
        shutil.copy(kernel, out_dir / "Image")
        if dtb and Path(dtb).exists():
            shutil.copy(dtb, out_dir / "dtb")
        if dtbo and Path(dtbo).exists():
            # dtbo may be lz4 compressed
            if dtbo.suffix == ".lz4":
                lz4_decompress(dtbo, out_dir / "dtbo.img")
            else:
                shutil.copy(dtbo, out_dir / "dtbo.img")
    image_sha = sha256_file(out_dir / "Image")
    meta = {
        "schema": 1,
        "minedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "device": args.device,
        "firmware": args.firmware,
        "android": args.android,
        "kernel": args.kernel_label or "",
        "manager": args.manager,
        "assets": {
            "Image": {"path": "Image", "size": (out_dir / "Image").stat().st_size, "sha256": image_sha},
        },
    }
    for name in ("dtb", "dtbo.img"):
        p = out_dir / name
        if p.exists():
            meta["assets"][name] = {"path": name, "size": p.stat().st_size, "sha256": sha256_file(p)}
    (out_dir / "mine-meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    print(json.dumps(meta, indent=1))


def cmd_fragment(args):
    meta = json.loads(Path(args.meta).read_text())
    asset_name = "%s_%s_%s.img" % (meta["device"], meta["firmware"], args.manager)
    frag = {
        "id": meta["device"],
        "firmware": meta["firmware"],
        "asset": asset_name,
        "asset_sha256": meta["assets"]["Image"]["sha256"],
        "size": meta["assets"]["Image"]["size"],
        "kernel_label": args.kernel_label or meta.get("kernel") or ("Stock GKI (%s)" % meta["firmware"]),
        "note": args.note or "Mined from %s firmware; pair with the matching manager setup." % meta["firmware"],
        "android": meta.get("android", ""),
        "codename": args.codename,
        "mined_at": meta.get("minedAt", ""),
    }
    text = json.dumps(frag, indent=1)
    if args.out:
        Path(args.out).write_text(text + "\n")
    print(text)


def main():
    ap = argparse.ArgumentParser(description="Mainpipe kernel miner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("mine")
    m.add_argument("--source", required=True, help="AP tar(.md5), .zip, boot.img or init_boot.img")
    m.add_argument("--device", required=True)
    m.add_argument("--firmware", required=True)
    m.add_argument("--android", default="")
    m.add_argument("--manager", default="kernelsu-next")
    m.add_argument("--kernel-label", default="")
    m.add_argument("--out-dir", required=True)
    m.set_defaults(func=cmd_mine)
    f = sub.add_parser("fragment")
    f.add_argument("--meta", required=True)
    f.add_argument("--manager", default="kernelsu-next")
    f.add_argument("--codename", default="")
    f.add_argument("--kernel-label", default="")
    f.add_argument("--note", default="")
    f.add_argument("--out", default="")
    f.set_defaults(func=cmd_fragment)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
