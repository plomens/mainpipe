# Mainpipe — Unbolt AnyKernel creator & dispenser

GitHub Actions does the work for the Unbolt website flow: a visitor picks
**phone + firmware + kernel root manager**, chooses optional **recovery** (Unbolt
Recovery or their own recovery file) and **wired/inbuilt modules** (NetHunter,
Zygisk Next, ViPER4Android, Play Integrity Fix, Tricky Store, OverlayFS — or
their own NetHunter/module zip), the site dispatches this workflow through the
GitHub API, this repo compiles a finished, flashable **AnyKernel3** zip from the
pinned, hash-verified assets and the AnyKernel3 template, and the result is
published to Cloudflare R2 where the website dispenses it as a direct download.

## Credit — AnyKernel3 by osm0sis

Huge shout-out to **osm0sis @ xda-developers** for [AnyKernel3](https://github.com/osm0sis/AnyKernel3),
the ramdisk-mod script and `magiskboot` toolchain that make these kernel zips possible.
The `ak3/template/` files (including `tools/ak3-core.sh`, `update-binary`, `magiskboot`,
`busybox`, etc.) come from AnyKernel3 and keep their original `LICENSE`, `banner` and
`## osm0sis @ xda-developers` headers. Every zip this workflow compiles also prints the
AnyKernel3 / osm0sis credit on the flash screen (`anykernel.sh`).

## Supported catalogue (v1)

See [`catalog.json`](catalog.json) — single source of truth used by both the workflow and
the website worker (`site-deploy/src/manager-hub.js`).

| Phone | Firmware | Manager | Kernel Image |
|---|---|---|---|
| SM-F956B (Galaxy Z Fold 6, `q6q`) | F956BXXU2BYD9 (Android 15 / One UI 7) | KernelSU-Next v3.4.2 | GKI 6.1.124 KSUN (Wild Kernels build, sha256 `352666a1…`) |
| SM-F956B | F956BXXU2BYD9 | Magisk | Stock GKI 6.1.124 (sha256 `551e68aa…`) |
| SM-F956B | F956BXXU2BYD9 | Kitsune Magisk | Stock GKI 6.1.124 (sha256 `551e68aa…`) |
| SM-F956B | F956BXXS4DZI1 (Android 16 / One UI 8.5) | KernelSU-Next v3.4.2 | Stock GKI 6.1.145 (pair with BootPatcher init_boot, sha256 `a930a64b…`) |
| SM-F956B | F956BXXS4DZI1 | Magisk | Stock GKI 6.1.145 (sha256 `a930a64b…`) |
| SM-F956B | F956BXXS4DZI1 | Kitsune Magisk | Stock GKI 6.1.145 (sha256 `a930a64b…`) |

Per-firmware extras selectable in Mainpipe:

- **Recovery:** Unbolt Recovery or your own recovery `.img` upload. Both firmware lines
  have a pinned Unbolt Recovery asset: `SM-F956B_F956BXXU2BYD9_recovery-hybrid.img`
  for One UI 7 and `SM-F956B_F956BXXS4DZI1_recovery-unbolt.img` (TWRP 3.7.1_12-Unbolt-q6q
  on the DZI1 6.1.145 kernel, dtb, dtbo and 411 modules; sha256 `0c1f4a7d…`) for
  One UI 8.5. The script flashes it to the recovery partition after the kernel on
  unlocked bootloaders, backs up the previous recovery first, and skips it safely on a
  locked bootloader.
- **NetHunter:** Unbolt NetHunter 1.4.0 module or your own module zip.
- **Wired/built-in modules:** Zygisk Next 1.5.2, Vector Xposed Framework v2.2
  (`xposed-vector`, asset `vector-3120.zip`), ViPER4Android RE Fork 8.0, Play Integrity
  Fix v4.10, Tricky Store 1.4.1, OverlayFS MetaModule 1.3.1.
- Selected modules are installed through KernelSU-Next (`ksud module install`) or
  Magisk (`magisk --install-module`) when the zip is flashed from booted Android; from
  recovery they are staged to `/sdcard/Download/Mainpipe/` for installation in the root
  manager after boot.

Only combinations whose kernel passed verification are listed. Other devices/firmwares
or managers stay on the website's "Request a custom build" form until their kernel is
verified and added here.

### Safety gates in every compiled zip

- `anykernel.sh` is rendered per build: `do.devicecheck=1` (`device.name1=q6q`),
  `supported.versions=15` and a firmware guard on `ro.boot.bootloader` — a zip built for
  `F956BXXU2BYD9` aborts without flashing on any other firmware (e.g. DZI1).
- Before zipping, the Image's SHA-256 must equal `asset_sha256` from `catalog.json`.
- After zipping, the script re-opens the archive: CRC check, required files
  (`META-INF/com/google/android/update-binary`, `anykernel.sh`, `Image`,
  `tools/ak3-core.sh`, `tools/magiskboot`, `LICENSE`), Image hash, osm0sis credit and
  device/firmware/version gates.

## Ready-made zips in the site dispenser

The Unbolt ROOT/OS page (`https://www.getyahrootback.com/unbolt-os/`) shows a Samsung
phone scroller and file grid of curated prebuilt zips, listed in
`site-deploy/public/assets/ak3-ready.json` (read by `public/assets/unbolt-os.js` and
`public/assets/unbolt-factory.js`).

The standard package database covers every device in `catalog.json` × every catalogued
firmware × KernelSU-Next (LKM), with `recovery=none`, `nethunter=none`, `extras=""` —
kernel + AnyKernel3 installer only, no recovery and no NetHunter. Each device's last 5
official firmwares are resolved by `scripts/firmware_history.py` (FOTA list → FUS file
date, written to `templates/devices/*.json` as `firmware_history`) and mined/registered
by `scripts/churn_roster.py`:

```bash
python3 scripts/firmware_history.py --all --count 5   # refresh last-5 histories
python3 scripts/churn_roster.py --all                 # mine + register + upload any missing firmware
python3 scripts/catalog_fill.py --device SM-S928B --fw S928BXXS6EZK1 --mine-dir ... --accept-unbadged-gki --upload
```

`site-deploy/scripts/build-ak3-ready.py` derives its presets from `catalog.json`; each
has a deterministic 16-hex request id
(`sha256("unbolt-standard-v1|device|firmware|manager|none|none|")[:16]`), so re-running:

```bash
python3 scripts/build-ak3-ready.py --dispatch
python3 scripts/build-ak3-ready.py --collect --wait 1800
python3 scripts/build-ak3-ready.py --verify
```

rebuilds the same R2 object keys and refreshes the manifest. Redeploy the site after
`--collect` so the new manifest and hashes go live (the JSON is fetched `no-store`,
and a deploy purges `/assets/*.json`). If the catalogue changes (new firmware, manager,
recovery or module), update `catalog.json` here, run
`site-deploy/scripts/sync_ak3_catalog.py`, and redeploy the Worker so the builder and
dispenser agree.

## Request flow

1. Website `POST /__manager__/ak3/upload?kind=recovery|nethunter` (optional) streams
   the user's own file to R2 after magic validation; `POST /__manager__/ak3` (phone +
   firmware + manager + recovery + nethunter + extras) creates a request in KV and
   calls GitHub `workflow_dispatch` on `.github/workflows/build-ak3.yml`.
2. The run (`mainpipe-<request_id>`) resolves the combo, downloads the pinned assets
   from the `mainpipe-assets-v1` release (and any own upload from R2), compiles the
   AnyKernel3 zip and publishes:
   - `manager/ak3/<request_id>.zip` in the R2 bucket `unbolt-downloads`
   - `manager/ak3/<request_id>.json` (sha256, size, filename, combo metadata)
   - on failure: `manager/ak3/<request_id>.error.json`
3. The website polls `/__manager__/ak3/<request_id>` and serves the file at
   `/__manager__/ak3/<request_id>/file` once the metadata object exists.

## Local build

```bash
python3 scripts/ak3.py resolve --device SM-F956B --firmware F956BXXU2BYD9 --manager kernelsu-next \
  --recovery unbolt --nethunter unbolt --extras zygisk-next,viperfx
python3 scripts/ak3.py build --device SM-F956B --firmware F956BXXU2BYD9 --manager kernelsu-next \
  --recovery unbolt --recovery-file /path/to/recovery.img \
  --nethunter unbolt --nethunter-file /path/to/nethunter.zip \
  --extras zygisk-next,viperfx --extras-dir /path/to/assets \
  --image /path/to/Image --request-id 0123456789abcdef \
  --out-zip dist/build.zip --meta dist/meta.json
```

## License

- Unbolt builder code (this repo's scripts/workflow/catalog): GPL-3.0-or-later, Unbolt Inc.
- AnyKernel3 template and scripts in `ak3/template/`: see `ak3/template/LICENSE`
  (AnyKernel3 license, osm0sis @ xda-developers and contributors).
- Kernel Images: GPL-2.0 (Linux kernel) from their respective upstream sources; source
  provenance is recorded in the release notes of `kernel-assets-v1`.


## Kernel miner + device templates (factory backend)

`scripts/mine_kernel.py` + `.github/workflows/mine-kernel.yml` mine a kernel Image
from a Samsung AP tar(.md5) / firmware zip / boot.img / init_boot.img: the workflow
dispatches with `device`, `firmware`, `codename`, `android`, `manager`, `kernel_label`
and either `source_url` (direct firmware/boot URL) or `upload_id` (R2
`manager/ak3/uploads/<id>`). It decompresses `.lz4`, unpacks with the x86_64
`magiskboot` (`tools/magiskboot-x86_64`), rejects non-Linux-Image payloads, pins the
SHA-256, uploads `<device>_<firmware>_<manager>.img` + `mine-meta.json` +
`catalog-fragment.json` to the `mainpipe-assets-v1` release and to R2
`manager/mined/<device>/<firmware>/`. Merge the fragment into `catalog.json`, run
`site-deploy/scripts/sync_ak3_catalog.py` and redeploy the Worker.

Device roster: `templates/devices/*.json`; `scripts/device_roster.py` validates them
against `catalog.json`. `SM-F956B` (q6q) is the verified device; `SM-S928B` (e3q,
S24 Ultra), `SM-S918B` (dm3q, S23 Ultra) and `SM-F946B` (q5q, Z Fold 5) are templates
waiting for a mined + hardware-verified kernel Image before they enter the public
catalogue.

Local check: `python3 scripts/mine_kernel.py mine --source boot.img --device SM-F956B
--firmware F956BXXS4DZI1 --out-dir /tmp/mine-test` produced a 36,432,384-byte arm64
Linux kernel Image in the 2026-12-31 run.


### Bulk Samsung mining via FUS (`scripts/fus_mine.py`)

`scripts/fus_mine.py --device SM-S928B --work-dir /mnt/windata/factory/SM-S928B`
resolves the latest FUS firmware (EUX), downloads + decrypts + extracts only the AP
tar through crucible `fusdl.py` (resumable; 10-30 GB per device, needs free disk),
then runs `mine_kernel.py` and writes `mined/<device>/<firmware>/catalog-fragment.json`.
Add `--prune-ap` to delete the AP tar and any leftover `.enc4`/zip once the Image and
its hashes are written — the 10–30 GB firmware is disposable after mining; only the
mined Image, `mine-meta.json` and the catalogue fragment need to be kept.

Roster as of 2026-12-31 (14 Samsung flagships/folds in `templates/devices/`, FUS
latest EUX metadata captured): SM-F956B q6q verified; SM-F966B q7q, SM-F946B q5q,
SM-F936B q4q, SM-F741B b6q, SM-F766B b7q, SM-F731B b5q, SM-S938B pa1q, SM-S931B pa3q,
SM-S928B e3q, SM-S921B e1q, SM-S918B dm3q, SM-S911B dm1q, SM-S908B b0q are
templates awaiting a mined + hardware-verified kernel Image.

### Rooter vault (`scripts/grab_rooters.py`, `rooters.json`)

`python3 scripts/grab_rooters.py` pulls the latest manager APKs + aarch64 LKM modules from
official GitHub releases into `rooters/` (166 MB, gitignored) and writes `rooters.json`
with tags, sizes and SHA-256: KernelSU v3.3.2, KernelSU-Next v3.4.2, Magisk v31.1,
Kitsune Magisk (community continuation) and APatch 11307. SukiSU-Ultra and ReSukiSU were
unavailable from HTML fallback at the 2026-12-31 grab (api.github.com DNS was down).
Classic KernelSU v3.3.2 is also added as a `kernelsu` manager option in `catalog.json`
for both SM-F956B firmwares (stock kernel Image; pair with a KernelSU-patched init_boot).

### GitHub workshop: build from an issue, see package contents, download prebuilts

The **Build an AnyKernel3 package** issue form (`.github/ISSUE_TEMPLATE/build-request.yml`,
label `build-request`) lets anyone request a package without running a workflow manually:

1. Open **Issues → New issue → Build an AnyKernel3 package**, pick phone, firmware, root method,
   recovery, NetHunter and optional modules, tick the confirmation box, submit.
2. `.github/workflows/build-request.yml` parses the form with `scripts/issue_build_request.py`
   and validates every value against `catalog.json` (unknown device/firmware/manager, modules not
   pinned for that firmware, or Recovery/NetHunter not available for that firmware are rejected
   with a comment on the issue).
3. A valid request resolves assets from release `mainpipe-assets-v1`, compiles the AnyKernel3 zip
   with `scripts/ak3.py build`, lists every file with size and SHA-256 via
   `scripts/package_contents.py`, posts the package contents on the issue, and uploads the zip +
   `meta.json` + `contents.json` as the `Unbolt-Mainpipe-ak3-<request_id>` workflow artifact.
4. Editing the issue re-runs the validation/build.

Packages are named `Unbolt-Mainpipe-<device>-<firmware>-<manager>[-flags]-ak3.zip` and their
kernel version string starts with `Unbolt Mainpipe` (for example
`Unbolt Mainpipe F956B 6.1.124 KSUN v3.4.2 (33355) - AnyKernel3 by osm0sis`).

Earlier full-stack Fold 6 packages live on the **`mainpipe-prebuilt-v1`** GitHub release of
`plomens/mainpipe`; the standard prebuilt database (all roster devices × last 5 firmwares,
KernelSU-Next, no recovery/NetHunter) is published through the `ak3-ready.json` manifest built
from `mainpipe-assets-v1` stock kernels. The Unbolt Factory page links to the issue form, the
standard packages grid and the `mainpipe-assets-v1` kernel assets release.
