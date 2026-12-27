#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unbolt AnyKernel3 builder.

Resolves a (device, firmware, manager) combination from catalog.json and compiles a
ready-to-flash AnyKernel3 zip using osm0sis's AnyKernel3 template plus the pinned,
hash-verified kernel Image for that combination.

Subcommands:
  resolve  print combo values (JSON or GITHUB_OUTPUT lines) for the workflow
  build    verify the Image sha256 and compile the AnyKernel3 zip + meta JSON
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ID_RE = re.compile(r"^[a-f0-9]{16}$")
SHA_RE = re.compile(r"^[a-f0-9]{64}$")
PLACEHOLDER_RE = re.compile(r"__[A-Z_]+__")
FIXED_ZIP_TIME = (2026, 12, 28, 0, 0, 0)


def die(msg):
    print("error: " + msg, file=sys.stderr)
    raise SystemExit(1)


def load_catalog(path):
    try:
        return json.loads(Path(path).read_text())
    except Exception as exc:
        die("cannot read catalog: %s" % exc)


def find_combo(catalog, device, firmware, manager):
    for dev in catalog.get("devices", []):
        if dev.get("id") != device:
            continue
        for fw in dev.get("firmwares", []):
            if fw.get("id") != firmware:
                continue
            for mgr in fw.get("managers", []):
                if mgr.get("id") == manager:
                    return dev, fw, mgr
    die("unsupported combination: device=%r firmware=%r manager=%r" % (device, firmware, manager))


def clean_line(value):
    text = str(value or "").replace("\r", " ").replace("\n", " ")
    text = text.replace('"', "'").replace("$", "").replace("`", "")
    return re.sub(r"\s+", " ", text).strip()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def filename_for(device, firmware, manager):
    return "unbolt-%s-%s-%s-ak3.zip" % (device, firmware, manager)


def cmd_resolve(args):
    catalog = load_catalog(args.catalog)
    dev, fw, mgr = find_combo(catalog, args.device, args.firmware, args.manager)
    asset = clean_line(mgr.get("asset"))
    asset_sha = str(mgr.get("asset_sha256") or "")
    if not asset or not SHA_RE.match(asset_sha):
        die("catalog entry for manager %r is missing asset/sha256" % args.manager)
    out = {
        "release_tag": clean_line(catalog.get("release_tag")),
        "asset": asset,
        "asset_sha256": asset_sha,
        "filename": filename_for(dev["id"], fw["id"], mgr["id"]),
        "device": dev["id"],
        "firmware": fw["id"],
        "manager": mgr["id"],
        "manager_label": clean_line(mgr.get("label")),
    }
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as fh:
            for key, value in out.items():
                fh.write("%s=%s\n" % (key, value))
    print(json.dumps(out, indent=2))


def add_tree(zf, root):
    root = Path(root)
    entries = sorted(p for p in root.rglob("*"))
    for path in entries:
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            die("template contains a symlink: %s" % rel)
        st = path.stat()
        if path.is_dir():
            zi = zipfile.ZipInfo(rel + "/", date_time=FIXED_ZIP_TIME)
            zi.external_attr = (stat.S_IFDIR | 0o755) << 16 | 0x10
            zi.compress_type = zipfile.ZIP_STORED
            zf.writestr(zi, b"")
            continue
        zi = zipfile.ZipInfo(rel, date_time=FIXED_ZIP_TIME)
        mode = stat.S_IMODE(st.st_mode)
        zi.external_attr = (stat.S_IFREG | mode) << 16
        zi.compress_type = zipfile.ZIP_DEFLATED
        zi.file_size = st.st_size
        with open(path, "rb") as src, zf.open(zi, "w") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)


def cmd_build(args):
    if not ID_RE.match(args.request_id):
        die("request id must be 16 lowercase hex characters")
    catalog = load_catalog(args.catalog)
    dev, fw, mgr = find_combo(catalog, args.device, args.firmware, args.manager)
    image = Path(args.image)
    if not image.is_file() or image.stat().st_size < 1024 * 1024:
        die("kernel Image is missing or too small: %s" % image)
    expected_sha = str(mgr.get("asset_sha256") or "")
    actual_sha = sha256_file(image)
    if actual_sha != expected_sha:
        die("kernel Image sha256 mismatch: got %s expected %s" % (actual_sha, expected_sha))
    if not SHA_RE.match(actual_sha):
        die("catalog asset_sha256 is malformed")

    template = Path(args.template) if args.template else ROOT / "ak3" / "template"
    if not (template / "anykernel.sh").is_file() or not (template / "tools" / "ak3-core.sh").is_file():
        die("AnyKernel3 template is incomplete at %s" % template)

    device = clean_line(dev["id"])
    codename = clean_line(dev["codename"])
    firmware = clean_line(fw["id"])
    android = clean_line(fw.get("android"))
    manager_label = clean_line(mgr.get("label"))
    kernel_label = clean_line(mgr.get("kernel_label"))
    kernel_string = clean_line(mgr.get("kernel_string"))
    if not kernel_string or len(kernel_string) > 200:
        die("kernel.string is empty or too long")

    guard = (
        'current_fw=$(getprop ro.boot.bootloader 2>/dev/null)\n'
        'if [ "$current_fw" != "%s" ]; then\n'
        '  abort "This AnyKernel3 was built for %s / %s (found: ${current_fw:-unknown}). Nothing was flashed."\n'
        'fi' % (firmware, device, firmware)
    )
    credits = [clean_line(c) for c in mgr.get("credits", []) if clean_line(c)]
    credit_lines = "\n".join('ui_print "%s"' % c for c in credits)

    replacements = {
        "__DEVICE__": device,
        "__DEVICE_CODENAME__": codename,
        "__FIRMWARE__": firmware,
        "__ANDROID_VERSION__": android,
        "__MANAGER_LABEL__": manager_label,
        "__KERNEL_LABEL__": kernel_label,
        "__KERNEL_STRING__": kernel_string,
        "__FIRMWARE_GUARD__": guard,
        "__CREDIT_LINES__": credit_lines,
    }

    stage = Path(tempfile.mkdtemp(prefix="unbolt-ak3-"))
    try:
        tree = stage / "tree"
        shutil.copytree(template, tree)
        script = tree / "anykernel.sh"
        text = script.read_text(encoding="utf-8")
        for key, value in replacements.items():
            text = text.replace(key, value)
        leftover = PLACEHOLDER_RE.search(text)
        if leftover:
            die("unresolved template placeholder: %s" % leftover.group(0))
        script.write_text(text, encoding="utf-8")
        script.chmod(0o755)
        shutil.copyfile(image, tree / "Image")
        (tree / "Image").chmod(0o644)

        out_zip = Path(args.out_zip)
        out_zip.parent.mkdir(parents=True, exist_ok=True)
        tmp_zip = out_zip.with_suffix(".zip.tmp")
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            add_tree(zf, tree)
        tmp_zip.replace(out_zip)

        with zipfile.ZipFile(out_zip) as zf:
            bad = zf.testzip()
            if bad:
                die("zip CRC check failed on %s" % bad)
            names = set(zf.namelist())
            required = {
                "META-INF/com/google/android/update-binary",
                "META-INF/com/google/android/updater-script",
                "anykernel.sh",
                "Image",
                "tools/ak3-core.sh",
                "tools/magiskboot",
                "LICENSE",
            }
            missing = sorted(required - names)
            if missing:
                die("zip is missing required files: %s" % ", ".join(missing))
            if zf.read("Image") and hashlib.sha256(zf.read("Image")).hexdigest() != expected_sha:
                die("zip Image hash mismatch")
            written = zf.read("anykernel.sh").decode("utf-8", "replace")
            for needle in ("osm0sis @ xda-developers", 'ro.boot.bootloader', firmware, "do.devicecheck=1", "device.name1=" + codename):
                if needle not in written:
                    die("anykernel.sh lost required content: %s" % needle)
            if "supported.versions=" + android not in written:
                die("anykernel.sh missing Android version gate")

        zip_sha = sha256_file(out_zip)
        size = out_zip.stat().st_size
        meta = {
            "ok": True,
            "request_id": args.request_id,
            "device": device,
            "device_name": clean_line(dev.get("name")),
            "firmware": firmware,
            "manager": mgr["id"],
            "manager_label": manager_label,
            "kernel": clean_line(fw.get("kernel")),
            "kernel_label": kernel_label,
            "image_sha256": expected_sha,
            "filename": filename_for(device, firmware, mgr["id"]),
            "size": size,
            "sha256": zip_sha,
            "anykernel3": "osm0sis @ xda-developers",
            "credits": credits,
            "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        if args.meta:
            Path(args.meta).parent.mkdir(parents=True, exist_ok=True)
            Path(args.meta).write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(meta, indent=2))
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", default=str(ROOT / "catalog.json"))
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_res = sub.add_parser("resolve")
    p_res.add_argument("--device", required=True)
    p_res.add_argument("--firmware", required=True)
    p_res.add_argument("--manager", required=True)
    p_res.add_argument("--github-output")
    p_res.set_defaults(func=cmd_resolve)

    p_bld = sub.add_parser("build")
    p_bld.add_argument("--device", required=True)
    p_bld.add_argument("--firmware", required=True)
    p_bld.add_argument("--manager", required=True)
    p_bld.add_argument("--image", required=True)
    p_bld.add_argument("--request-id", required=True)
    p_bld.add_argument("--out-zip", required=True)
    p_bld.add_argument("--meta")
    p_bld.add_argument("--template")
    p_bld.set_defaults(func=cmd_build)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
