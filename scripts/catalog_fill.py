#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Register a mined stock kernel in catalog.json + its device template.

Input is a mine directory containing Image and mine-meta.json (from
mine_kernel.py / fus_mine_orbit.py). The Image is copied to
dist/<asset> and optionally uploaded to the mainpipe-assets-v1 release.
Devices stay marked status=mined until a real hardware flash is recorded.
"""
import argparse, hashlib, json, re, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MANAGERS = {
    "kernelsu-next": {
        "label": "KernelSU-Next v3.4.2",
        "kernel_label": "Unbolt Mainpipe - Stock GKI {kver} (pair with BootPatcher init_boot)",
        "note": "Stock GKI {kver} kernel packaged for KernelSU-Next. Root comes from the BootPatcher-patched init_boot + kernelsu.ko.",
        "credit": "Root manager: KernelSU-Next (pair with BootPatcher-patched init_boot + kernelsu.ko {kver})",
    },
    "magisk": {
        "label": "Magisk",
        "kernel_label": "Unbolt Mainpipe - Stock GKI {kver} (built for Magisk)",
        "note": "Stock GKI {kver} kernel packaged for Magisk. Root is applied by your Magisk-patched init_boot.",
        "credit": "Root manager: Magisk (pair with your Magisk-patched init_boot)",
    },
    "kitsune": {
        "label": "Kitsune Magisk",
        "kernel_label": "Unbolt Mainpipe - Stock GKI {kver} (built for Kitsune Magisk)",
        "note": "Stock GKI {kver} kernel packaged for Kitsune Magisk. Root is applied by your Kitsune-patched init_boot.",
        "credit": "Root manager: Kitsune Magisk (pair with your Kitsune-patched init_boot)",
    },
    "kernelsu": {
        "label": "KernelSU",
        "kernel_label": "Unbolt Mainpipe - Stock GKI {kver} (built for KernelSU)",
        "note": "Stock GKI {kver} kernel packaged for KernelSU. Root is applied by your KernelSU-patched init_boot.",
        "credit": "Root manager: KernelSU (pair with your KernelSU-patched init_boot)",
    },
}
ORDER = ["kernelsu-next", "magisk", "kitsune", "kernelsu"]


def die(msg):
    print("error: " + msg, file=sys.stderr)
    raise SystemExit(1)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def kernel_version(image):
    raw = Path(image).read_bytes()
    m = re.search(rb"Linux version ([\x20-\x7e]{5,600})", raw)
    if not m:
        die("no Linux version string in Image")
    first = "Linux version " + m.group(1).decode("ascii", "replace")
    # kernel release token, e.g. 6.1.162-android14-11 or 6.6.127-android15-8 or 5.15.153-android13-8-00001-...
    km = re.match(r"Linux version (\S+)", first)
    release = km.group(1) if km else ""
    kver = release.split("-")[0] + ("-" + "-".join(release.split("-")[1:3]) if "-" in release else "")
    return kver, first


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", required=True)
    ap.add_argument("--fw", default="", help="firmware id (default from mine-meta)")
    ap.add_argument("--mine-dir", default="")
    ap.add_argument("--upload", action="store_true", help="upload asset to release mainpipe-assets-v1")
    ap.add_argument("--release-tag", default="mainpipe-assets-v1")
    ap.add_argument("--accept-unbadged-gki", action="store_true",
                    help="accept a generic GKI Image with no firmware build id when provenance records a FUS date match")
    args = ap.parse_args()
    fw = args.fw
    mine = Path(args.mine_dir) if args.mine_dir else None
    if mine is None:
        if not fw:
            die("pass --fw or --mine-dir")
        mine = ROOT / "mined" / args.device / fw
    meta = json.loads((mine / "mine-meta.json").read_text())
    fw = fw or meta["firmware"]
    image = mine / "Image"
    if not image.is_file():
        die("missing %s" % image)
    kver, linux_line = kernel_version(image)
    identity = "firmware-build-id"
    if fw not in linux_line:
        src = mine / "mine-source.json"
        msrc = json.loads(src.read_text()) if src.is_file() else {}
        unbadged = re.match(r"Linux version \d+\.\d+\.\d+-android\d+-\d+ \(build-user@build-host\)", linux_line)
        if not (args.accept_unbadged_gki and unbadged and msrc.get("identity") == "unbadged-gki-fus-date-match"):
            die("Image Linux version does not name firmware %s" % fw)
        identity = "unbadged-gki-fus-date-match"
    src = mine / "mine-source.json"
    msrc = json.loads(src.read_text()) if src.is_file() else {}
    tmpl_path = ROOT / "templates" / "devices" / (args.device + ".json")
    if not tmpl_path.is_file():
        die("missing device template %s" % tmpl_path)
    tmpl = json.loads(tmpl_path.read_text())
    firmware = {"id": fw, "android": str(meta.get("android") or tmpl.get("fus_latest", {}).get("android") or ""), "kernel": kver}
    # every root method uses the same stock GKI image (root comes from patched init_boot)
    asset = "%s_%s_stock.img" % (args.device, fw)
    dist_asset = ROOT / "dist" / asset
    dist_asset.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(image, dist_asset)
    sha = sha256_file(dist_asset)
    size = dist_asset.stat().st_size
    managers = []
    for mid in ORDER:
        m = MANAGERS[mid]
        managers.append({
            "id": mid,
            "label": m["label"],
            "asset": asset,
            "asset_sha256": sha,
            "kernel_label": m["kernel_label"].format(kver=kver),
            "kernel_string": ("Unbolt Mainpipe %s GKI %s stock kernel for %s - AnyKernel3 by osm0sis" % (args.device.replace("SM-", ""), kver, m["label"])),
            "credits": [
                "Kernel: stock GKI %s from %s" % (kver, fw),
                m["credit"].format(kver=kver),
                "Packaging: AnyKernel3 by osm0sis @ xda-developers",
            ],
            "note": m["note"].format(kver=kver),
        })
    label = "Android %s (%s)" % (firmware["android"] or "?", fw)
    fw_obj = {"id": fw, "label": label, "android": firmware["android"], "kernel": kver,
              "recoveries": [], "nethunters": [], "extras": [], "managers": managers}
    catalog_path = ROOT / "catalog.json"
    catalog = json.loads(catalog_path.read_text())
    dev = next((d for d in catalog.get("devices", []) if d.get("id") == args.device), None)
    if dev is None:
        dev = {"id": args.device, "name": tmpl.get("name", args.device),
               "codename": tmpl.get("codename", ""), "verification": "mined",
               "firmwares": []}
        catalog.setdefault("devices", []).append(dev)
    dev["verification"] = "mined"
    firmwares = dev.setdefault("firmwares", [])
    existing = next((f for f in firmwares if f.get("id") == fw), None)
    if existing is not None:
        firmwares[firmwares.index(existing)] = fw_obj
    else:
        firmwares.append(fw_obj)
    catalog["updated"] = __import__("time").strftime("%Y-%m-%d")
    catalog_path.write_text(json.dumps(catalog, indent=1) + "\n")
    tmpl.update({
        "status": "mined",
        "verified_on_device": False,
        "firmwares_in_catalog": sorted({fw} | set(tmpl.get("firmwares_in_catalog", []))),
        "mined": {
            "firmware": fw, "kernel": kver, "android": firmware["android"],
            "image_sha256": sha, "image_size": size,
            "asset": asset, "source": msrc, "identity": identity,
            "hardware_verified": False,
        },
        "notes": ("Kernel Image mined from official %s firmware and pinned in catalog.json; hardware flash verification is still pending." % fw
                  + (" Linux version has no device build id; accepted because the kernel build date matches the official FUS firmware file date." if identity != "firmware-build-id" else "")),
    })
    tmpl_path.write_text(json.dumps(tmpl, indent=1) + "\n")
    print("registered %s / %s  %s  Image %d B sha256=%s" % (args.device, fw, kver, size, sha))
    if args.upload:
        repo = tmpl.get("repo") or "plomens/mainpipe"
        cmd = ["gh", "release", "upload", args.release_tag, str(dist_asset), "--repo", repo, "--clobber"]
        r = None
        for attempt in range(5):
            r = subprocess.run(cmd)
            if r.returncode == 0:
                break
            print("gh release upload attempt %d failed rc=%s, retrying" % (attempt + 1, r.returncode), flush=True)
            __import__("time").sleep(5 * (attempt + 1))
        if r is None or r.returncode != 0:
            die("gh release upload failed rc=%s" % (r.returncode if r else "?"))
        print("uploaded %s to %s" % (asset, args.release_tag))
    else:
        print("asset staged at %s (rerun with --upload or: gh release upload %s dist/%s --repo plomens/mainpipe --clobber)" % (dist_asset, args.release_tag, asset))


if __name__ == "__main__":
    main()
