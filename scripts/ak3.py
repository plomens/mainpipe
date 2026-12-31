#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unbolt Mainpipe builder — AnyKernel creator & dispenser.

Resolves a (device, firmware, manager) combination plus optional recovery and
wired/inbuilt root modules (NetHunter, Zygisk Next, ViPER4Android, ...) from
catalog.json, then compiles a finished, flashable AnyKernel3 zip using osm0sis's
AnyKernel3 template and the pinned, hash-verified assets.

Subcommands:
  resolve  print combo values (JSON, optional GITHUB_OUTPUT lines) for the workflow
  build    verify assets and compile the Mainpipe AnyKernel3 zip + meta JSON
"""
import argparse
import hashlib
import json
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ID_RE = re.compile(r"^[a-f0-9]{16}$")
SHA_RE = re.compile(r"^[a-f0-9]{64}$")
SAFE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
PLACEHOLDER_RE = re.compile(r"__[A-Z_]+__")
FIXED_ZIP_TIME = (2026, 12, 28, 0, 0, 0)
MAX_RECOVERY_BYTES = 160 * 1024 * 1024
MAX_MODULE_BYTES = 160 * 1024 * 1024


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


def find_extra(entries, kind, wanted):
    if not wanted or wanted == "none":
        return None
    if wanted == "own":
        return {"id": "own"}
    for item in entries or []:
        if item.get("id") == wanted:
            return item
    die("unsupported %s option %r for this firmware" % (kind, wanted))


def parse_id_list(text):
    seen = []
    for part in str(text or "").split(","):
        part = part.strip()
        if part and part not in seen:
            seen.append(part)
    return seen


def resolve_extras(fw, recovery, nethunter, extras_text=""):
    rec = find_extra(fw.get("recoveries"), "recovery", recovery)
    nh = find_extra(fw.get("nethunters"), "nethunter", nethunter)
    available = {item.get("id"): item for item in (fw.get("extras") or [])}
    extras = []
    for eid in parse_id_list(extras_text):
        item = available.get(eid)
        if not item:
            die("unsupported extra %r for this firmware" % eid)
        extras.append(item)
    return rec, nh, extras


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


def filename_for(device, firmware, manager, has_recovery, has_nethunter, has_extras=False):
    suffix = ""
    if has_recovery:
        suffix += "r"
    if has_nethunter:
        suffix += "n"
    if has_extras:
        suffix += "m"
    mid = ("-" + suffix) if suffix else ""
    return "Unbolt-Mainpipe-%s-%s-%s%s-ak3.zip" % (device, firmware, manager, mid)


def check_asset(item, kind):
    asset = clean_line(item.get("asset"))
    sha = str(item.get("asset_sha256") or "")
    if not asset or not SHA_RE.match(sha):
        die("catalog entry for %s %r is missing asset/sha256" % (kind, item.get("id")))
    return asset, sha


def cmd_resolve(args):
    catalog = load_catalog(args.catalog)
    dev, fw, mgr = find_combo(catalog, args.device, args.firmware, args.manager)
    kernel_asset, kernel_sha = check_asset(mgr, "manager")
    rec, nh, extras = resolve_extras(fw, args.recovery, args.nethunter, args.extras)
    out = {
        "release_tag": clean_line(catalog.get("release_tag")),
        "kernel_asset": kernel_asset,
        "kernel_sha256": kernel_sha,
        "device": dev["id"],
        "device_name": clean_line(dev.get("name")),
        "codename": clean_line(dev.get("codename")),
        "firmware": fw["id"],
        "firmware_label": clean_line(fw.get("label")),
        "android": clean_line(fw.get("android")),
        "kernel": clean_line(fw.get("kernel")),
        "manager": mgr["id"],
        "manager_label": clean_line(mgr.get("label")),
        "kernel_label": clean_line(mgr.get("kernel_label")),
        "kernel_string": clean_line(mgr.get("kernel_string")),
        "recovery": (rec["id"] if rec else "none"),
        "recovery_label": clean_line(rec.get("label")) if rec else "",
        "recovery_asset": "",
        "recovery_sha256": "",
        "nethunter": (nh["id"] if nh else "none"),
        "nethunter_label": clean_line(nh.get("label")) if nh else "",
        "nethunter_asset": "",
        "nethunter_sha256": "",
        "extras": [],
        "download_assets": [],
        "filename": filename_for(
            dev["id"], fw["id"], mgr["id"], bool(rec), bool(nh), bool(extras)
        ),
    }
    if rec and rec["id"] != "own":
        out["recovery_asset"], out["recovery_sha256"] = check_asset(rec, "recovery")
        out["download_assets"].append(out["recovery_asset"])
    if nh and nh["id"] != "own":
        out["nethunter_asset"], out["nethunter_sha256"] = check_asset(nh, "nethunter")
        out["download_assets"].append(out["nethunter_asset"])
    for item in extras:
        asset, sha = check_asset(item, "extra")
        out["extras"].append({
            "id": item["id"],
            "label": clean_line(item.get("label")),
            "asset": asset,
            "sha256": sha,
        })
        out["download_assets"].append(asset)
    out["download_assets"].insert(0, kernel_asset)
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    if args.github_output:
        scalars = {
            "release_tag": out["release_tag"],
            "kernel_asset": out["kernel_asset"],
            "kernel_sha256": out["kernel_sha256"],
            "filename": out["filename"],
            "device": out["device"],
            "firmware": out["firmware"],
            "manager": out["manager"],
            "recovery": out["recovery"],
            "recovery_asset": out["recovery_asset"],
            "nethunter": out["nethunter"],
            "nethunter_asset": out["nethunter_asset"],
            "extras_ids": ",".join(e["id"] for e in out["extras"]),
            "has_extras": "true" if out["extras"] else "false",
        }
        with open(args.github_output, "a", encoding="utf-8") as fh:
            for key, value in scalars.items():
                fh.write("%s=%s\n" % (key, value))
    print(json.dumps(out, indent=2))


def recovery_shell_block(label):
    return """# Optional recovery image selected in Mainpipe
if [ -f "$AKHOME/recovery.img" ]; then
  ui_print " "
  ui_print "Mainpipe extra: recovery image (%s)"
  if [ "$(getprop ro.boot.flash.locked 2>/dev/null)" = "1" ]; then
    ui_print "Bootloader is locked - recovery.img was NOT flashed. Kernel only."
  elif [ "$(head -c 8 "$AKHOME/recovery.img" 2>/dev/null)" != "ANDROID!" ]; then
    ui_print "recovery.img is not an Android boot image - skipping recovery flash."
  else
    rec_slot=$(getprop ro.boot.slot_suffix 2>/dev/null)
    rec_target=""
    for cand in "/dev/block/by-name/recovery$rec_slot" "/dev/block/by-name/recovery" "/dev/block/bootdevice/by-name/recovery$rec_slot" "/dev/block/bootdevice/by-name/recovery"; do
      if [ -e "$cand" ]; then rec_target="$cand"; break; fi
    done
    rec_img_size=$(wc -c < "$AKHOME/recovery.img" 2>/dev/null || echo 0)
    rec_part_size=0
    [ -n "$rec_target" ] && rec_part_size=$(blockdev --getsize64 "$rec_target" 2>/dev/null || echo 0)
    if [ -z "$rec_target" ]; then
      ui_print "Recovery partition not found - recovery.img not flashed."
    elif [ "$rec_part_size" -gt 0 ] && [ "$rec_img_size" -gt "$rec_part_size" ]; then
      ui_print "recovery.img is larger than the recovery partition - not flashed."
    else
      mkdir -p /sdcard/Download/unbolt-backup 2>/dev/null
      if [ -d /sdcard/Download/unbolt-backup ] && dd if="$rec_target" of=/sdcard/Download/unbolt-backup/recovery-preflash.img bs=1048576 2>/dev/null; then
        ui_print "Backed up current recovery to /sdcard/Download/unbolt-backup/recovery-preflash.img"
      else
        ui_print "Could not back up the current recovery - recovery.img was NOT flashed."
        rec_target=""
      fi
      if [ -n "$rec_target" ] && dd if="$AKHOME/recovery.img" of="$rec_target" bs=1048576 2>/dev/null; then
        sync
        ui_print "Recovery flashed: %s"
      elif [ -n "$rec_target" ]; then
        ui_print "Recovery flash failed - kernel install already completed."
      fi
    fi
  fi
fi
""" % (label, label)


def modules_shell_block():
    return """# Optional root modules selected in Mainpipe (NetHunter, Zygisk Next, ViPER4Android, ...)
if [ -d "$AKHOME/modules" ]; then
  for modzip in "$AKHOME"/modules/*.zip; do
    [ -f "$modzip" ] || continue
    modname=$(basename "$modzip")
    ui_print " "
    ui_print "Mainpipe module: $modname"
    mod_installed=0
    if ps 2>/dev/null | grep zygote | grep -v grep >/dev/null 2>&1; then
      for ksud_bin in /data/adb/ksu/bin/ksud /data/adb/ksud; do
        if [ -x "$ksud_bin" ]; then
          if "$ksud_bin" module install "$modzip" 2>&1; then mod_installed=1; break; fi
        fi
      done
      if [ "$mod_installed" = "0" ] && [ -x /data/adb/magisk/magisk ]; then
        if /data/adb/magisk/magisk --install-module "$modzip" 2>&1; then mod_installed=1; fi
      fi
    fi
    if [ "$mod_installed" = "1" ]; then
      ui_print "Installed $modname - reboot to activate, then open its app if it has one."
    else
      mkdir -p /sdcard/Download/Mainpipe 2>/dev/null
      if cp "$modzip" "/sdcard/Download/Mainpipe/$modname" 2>/dev/null; then
        ui_print "Staged to /sdcard/Download/Mainpipe/$modname"
      else
        ui_print "Install $modname from modules/ inside this zip with your root manager."
      fi
      ui_print "After boot: Manager -> Modules -> Install from storage -> $modname"
    fi
  done
fi
"""


def validate_own_recovery(path):
    if path.stat().st_size > MAX_RECOVERY_BYTES:
        die("own recovery image is larger than 160 MB")
    with open(path, "rb") as fh:
        magic = fh.read(8)
    if magic != b"ANDROID!":
        die("own recovery file is not an Android boot image (missing ANDROID! magic)")


def validate_module_zip(path, label):
    if path.stat().st_size > MAX_MODULE_BYTES:
        die("%s is larger than 160 MB" % label)
    try:
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
            if bad:
                die("%s is corrupt at %s" % (label, bad))
            names = set(zf.namelist())
            if "module.prop" not in names:
                die("%s is missing module.prop (not a root module)" % label)
    except zipfile.BadZipFile:
        die("%s is not a valid zip" % label)


def add_tree(zf, root):
    root = Path(root)
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            die("staging tree contains a symlink: %s" % rel)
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
    rec, nh, extras = resolve_extras(fw, args.recovery, args.nethunter, args.extras)

    image = Path(args.image)
    if not image.is_file() or image.stat().st_size < 1024 * 1024:
        die("kernel Image is missing or too small: %s" % image)
    _, expected_sha = check_asset(mgr, "manager")
    if sha256_file(image) != expected_sha:
        die("kernel Image sha256 mismatch: got %s expected %s" % (sha256_file(image), expected_sha))

    # ---- recovery selection
    recovery_file = None
    recovery_meta = {"mode": "none", "label": "", "included": False}
    if rec:
        recovery_file = Path(args.recovery_file) if args.recovery_file else None
        if not recovery_file or not recovery_file.is_file():
            die("recovery was selected but no recovery file was provided")
        label = clean_line(rec.get("label")) if rec.get("id") != "own" else clean_line(args.recovery_label or "Custom recovery image")
        if rec.get("id") == "own":
            validate_own_recovery(recovery_file)
            if label and not re.search(r"\.img$", label, re.I):
                label += " (custom recovery.img)"
        else:
            _, rec_sha = check_asset(rec, "recovery")
            if sha256_file(recovery_file) != rec_sha:
                die("recovery sha256 mismatch for %s" % rec.get("asset"))
        recovery_meta = {
            "mode": rec.get("id"),
            "label": label,
            "filename": "recovery.img",
            "size": recovery_file.stat().st_size,
            "sha256": sha256_file(recovery_file),
            "included": True,
        }

    # ---- NetHunter module
    nethunter_file = None
    nethunter_meta = {"mode": "none", "label": "", "included": False}
    modules = []  # list of dicts: id, label, filename, path, sha256, size, source
    if nh:
        nethunter_file = Path(args.nethunter_file) if args.nethunter_file else None
        if not nethunter_file or not nethunter_file.is_file():
            die("NetHunter was selected but no NetHunter file was provided")
        label = clean_line(nh.get("label")) if nh.get("id") != "own" else clean_line(args.nethunter_label or "Custom NetHunter module")
        validate_module_zip(nethunter_file, label)
        if nh.get("id") == "own":
            validate_module_zip(nethunter_file, label)
        else:
            _, nh_sha = check_asset(nh, "nethunter")
            if sha256_file(nethunter_file) != nh_sha:
                die("NetHunter sha256 mismatch for %s" % nh.get("asset"))
        nethunter_meta = {
            "mode": nh.get("id"),
            "label": label,
            "filename": "nethunter.zip",
            "size": nethunter_file.stat().st_size,
            "sha256": sha256_file(nethunter_file),
            "included": True,
        }
        modules.append({
            "id": "nethunter",
            "label": label,
            "filename": "nethunter.zip",
            "path": nethunter_file,
            "sha256": sha256_file(nethunter_file),
            "size": nethunter_file.stat().st_size,
            "source": ("own" if nh.get("id") == "own" else "catalog"),
        })

    # ---- wired/inbuilt extra modules
    extras_meta = []
    extras_dir = Path(args.extras_dir) if args.extras_dir else None
    for item in extras:
        eid = item["id"]
        if not SAFE_ID_RE.match(eid):
            die("unsafe extra id %r" % eid)
        asset, sha = check_asset(item, "extra")
        if not extras_dir:
            die("extras were selected but --extras-dir was not provided")
        path = extras_dir / asset
        if not path.is_file():
            die("missing extra asset %s" % asset)
        label = clean_line(item.get("label"))
        validate_module_zip(path, label)
        if sha256_file(path) != sha:
            die("extra %s sha256 mismatch for %s" % (eid, asset))
        inner = eid + ".zip"
        modules.append({
            "id": eid,
            "label": label,
            "filename": inner,
            "path": path,
            "sha256": sha,
            "size": path.stat().st_size,
            "source": "catalog",
        })
        extras_meta.append({
            "id": eid,
            "label": label,
            "filename": inner,
            "size": path.stat().st_size,
            "sha256": sha,
            "note": clean_line(item.get("note")),
        })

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
        'current_build=$(getprop ro.build.display.id 2>/dev/null)\n'
        'current_inc=$(getprop ro.build.version.incremental 2>/dev/null)\n'
        'current_kver=$(cat /proc/version 2>/dev/null)\n'
        'case "$current_fw $current_build $current_inc $current_kver" in\n'
        '  *"%s"*) ;;\n'
        '  *) abort "This Mainpipe zip was built for %s / %s (found: bootloader=${current_fw:-unknown} build=${current_build:-unknown} kernel=${current_kver:-unknown}). Nothing was flashed." ;;\n'
        'esac' % (firmware, device, firmware)
    )
    credits = [clean_line(c) for c in mgr.get("credits", []) if clean_line(c)]
    if recovery_meta["included"]:
        credits.append("Recovery: " + recovery_meta["label"])
    for mod in modules:
        credits.append("Module: " + mod["label"] + " (" + mod["filename"] + ")")
    credit_lines = "\n".join('ui_print "%s"' % c for c in credits)
    summary_parts = []
    if recovery_meta["included"]:
        summary_parts.append("recovery=" + recovery_meta["label"])
    summary_parts += ["module=" + mod["label"] for mod in modules]
    extras_summary = clean_line(" + ".join(summary_parts)) if summary_parts else "none"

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
        "__EXTRAS_SUMMARY__": extras_summary,
        "__RECOVERY_BLOCK__": recovery_shell_block(recovery_meta["label"]) if recovery_meta["included"] else "# No recovery image selected.",
        "__MODULES_BLOCK__": modules_shell_block() if modules else "# No root modules selected.",
    }

    stage = Path(tempfile.mkdtemp(prefix="unbolt-mainpipe-"))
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
        check = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        if check.returncode != 0:
            die("rendered anykernel.sh failed bash -n: %s" % check.stderr.strip())

        shutil.copyfile(image, tree / "Image")
        (tree / "Image").chmod(0o644)
        if recovery_file:
            shutil.copyfile(recovery_file, tree / "recovery.img")
            (tree / "recovery.img").chmod(0o644)
        if modules:
            mod_dir = tree / "modules"
            mod_dir.mkdir(mode=0o755, exist_ok=True)
            for mod in modules:
                dest = mod_dir / mod["filename"]
                shutil.copyfile(mod["path"], dest)
                dest.chmod(0o644)
                if sha256_file(dest) != mod["sha256"]:
                    die("module %s changed while staging" % mod["filename"])

        built_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        readme_lines = [
            "Unbolt Mainpipe build",
            "=====================",
            "Request:  " + args.request_id,
            "Built:    " + built_at,
            "Device:   %s (%s)" % (device, clean_line(dev.get("name"))),
            "Firmware: %s — %s" % (firmware, clean_line(fw.get("label"))),
            "Android:  " + android + "  Kernel base: " + clean_line(fw.get("kernel")),
            "Manager:  %s — %s" % (manager_label, kernel_label),
            "Recovery: " + (recovery_meta["label"] + " (recovery.img in this zip)" if recovery_meta["included"] else "none"),
            "Modules:  " + (", ".join(m["label"] + " (modules/" + m["filename"] + ")" for m in modules) if modules else "none"),
            "",
            "How to flash:",
            "  1. Flash this zip in Unbolt Recovery/TWRP or your kernel flasher (Unbolt Manager).",
            "  2. The script checks device codename, Android version and the firmware build/bootloader first.",
            "  3. If recovery.img is included it is written to the recovery partition only on an",
            "     unlocked bootloader; the old recovery is backed up to /sdcard/Download/unbolt-backup/.",
            "  4. Each root module in modules/ is installed through KernelSU-Next/Magisk when this",
            "     zip is flashed from booted Android. From recovery it is staged to",
            "     /sdcard/Download/Mainpipe/ for installation in your root manager after boot.",
            "",
            "Files:",
            "  Image          - kernel image flashed to boot",
            "  recovery.img   - optional recovery image (when selected)",
            "  modules/*.zip  - optional root modules wired into this build",
            "",
            "Credits:",
            "  AnyKernel3 by osm0sis @ xda-developers (see LICENSE)",
        ]
        for c in credits:
            readme_lines.append("  " + c)
        (tree / "MAINPIPE.txt").write_text("\n".join(readme_lines) + "\n", encoding="utf-8")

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
                "MAINPIPE.txt",
                "tools/ak3-core.sh",
                "tools/magiskboot",
                "LICENSE",
            }
            if recovery_meta["included"]:
                required.add("recovery.img")
            for mod in modules:
                required.add("modules/" + mod["filename"])
            missing = sorted(required - names)
            if missing:
                die("zip is missing required files: %s" % ", ".join(missing))
            if hashlib.sha256(zf.read("Image")).hexdigest() != expected_sha:
                die("zip Image hash mismatch")
            written = zf.read("anykernel.sh").decode("utf-8", "replace")
            for needle in ("osm0sis @ xda-developers", "ro.boot.bootloader", "current_kver=$(cat /proc/version", "current_fw $current_build $current_inc $current_kver", firmware, "do.devicecheck=1", "device.name1=" + codename):
                if needle not in written:
                    die("anykernel.sh lost required content: %s" % needle)
            if "supported.versions=" + android not in written:
                die("anykernel.sh missing Android version gate")
            if recovery_meta["included"] and "recovery.img" not in written:
                die("anykernel.sh is missing the recovery block")
            if modules and "modules/*.zip" not in written:
                die("anykernel.sh is missing the modules block")

        zip_sha = sha256_file(out_zip)
        size = out_zip.stat().st_size
        filename = filename_for(
            device, firmware, mgr["id"], recovery_meta["included"], nethunter_meta["included"], bool(extras_meta)
        )
        meta = {
            "ok": True,
            "mainpipe": True,
            "request_id": args.request_id,
            "device": device,
            "device_name": clean_line(dev.get("name")),
            "firmware": firmware,
            "manager": mgr["id"],
            "manager_label": manager_label,
            "kernel": clean_line(fw.get("kernel")),
            "kernel_label": kernel_label,
            "image_sha256": expected_sha,
            "filename": filename,
            "size": size,
            "sha256": zip_sha,
            "anykernel3": "osm0sis @ xda-developers",
            "credits": credits,
            "recovery": recovery_meta,
            "nethunter": nethunter_meta,
            "extras": extras_meta,
            "modules": [
                {
                    "id": m["id"],
                    "label": m["label"],
                    "filename": m["filename"],
                    "size": m["size"],
                    "sha256": m["sha256"],
                    "source": m["source"],
                }
                for m in modules
            ],
            "built_at": built_at,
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
    p_res.add_argument("--recovery", default="none")
    p_res.add_argument("--nethunter", default="none")
    p_res.add_argument("--extras", default="")
    p_res.add_argument("--json-out")
    p_res.add_argument("--github-output")
    p_res.set_defaults(func=cmd_resolve)

    p_bld = sub.add_parser("build")
    p_bld.add_argument("--device", required=True)
    p_bld.add_argument("--firmware", required=True)
    p_bld.add_argument("--manager", required=True)
    p_bld.add_argument("--recovery", default="none")
    p_bld.add_argument("--recovery-file")
    p_bld.add_argument("--recovery-label")
    p_bld.add_argument("--nethunter", default="none")
    p_bld.add_argument("--nethunter-file")
    p_bld.add_argument("--nethunter-label")
    p_bld.add_argument("--extras", default="")
    p_bld.add_argument("--extras-dir")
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
