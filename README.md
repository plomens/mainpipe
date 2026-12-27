# Unbolt AnyKernel3 builder

GitHub Actions does the work for the Unbolt Manager website flow: a visitor picks
**phone + firmware + manager**, the site dispatches this workflow through the GitHub
API, this repo compiles an **AnyKernel3** zip from the pinned, hash-verified kernel
Image and the AnyKernel3 template, and the result is published to Cloudflare R2 where
the website serves it as a direct download.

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

## Request flow

1. Website `POST /__manager__/ak3` (phone + firmware + manager) creates a request in KV
   and calls GitHub `workflow_dispatch` on `.github/workflows/build-ak3.yml`.
2. The run (`ak3-<request_id>`) resolves the combo, downloads the pinned kernel Image
   from the `kernel-assets-v1` release, compiles the AnyKernel3 zip and publishes:
   - `manager/ak3/<request_id>.zip` in the R2 bucket `unbolt-downloads`
   - `manager/ak3/<request_id>.json` (sha256, size, filename, combo metadata)
   - on failure: `manager/ak3/<request_id>.error.json`
3. The website polls `/__manager__/ak3/<request_id>` and serves the file at
   `/__manager__/ak3/<request_id>/file` once the metadata object exists.

## Local build

```bash
python3 scripts/ak3.py resolve --device SM-F956B --firmware F956BXXU2BYD9 --manager kernelsu-next
python3 scripts/ak3.py build --device SM-F956B --firmware F956BXXU2BYD9 --manager kernelsu-next \
  --image /path/to/Image --request-id 0123456789abcdef \
  --out-zip dist/build.zip --meta dist/meta.json
```

## License

- Unbolt builder code (this repo's scripts/workflow/catalog): GPL-3.0-or-later, Unbolt Inc.
- AnyKernel3 template and scripts in `ak3/template/`: see `ak3/template/LICENSE`
  (AnyKernel3 license, osm0sis @ xda-developers and contributors).
- Kernel Images: GPL-2.0 (Linux kernel) from their respective upstream sources; source
  provenance is recorded in the release notes of `kernel-assets-v1`.
