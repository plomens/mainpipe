#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""List the contents of a built AnyKernel3 zip as Markdown + JSON.

Used by the GitHub build-request workflow to show users exactly what is inside
their package (files, sizes, hashes) in the run summary and issue comment.
"""
import argparse
import hashlib
import json
import zipfile
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True, dest="zip_path")
    ap.add_argument("--meta", default="")
    ap.add_argument("--json-out", default="")
    ap.add_argument("--md-out", default="")
    args = ap.parse_args()

    zp = Path(args.zip_path)
    meta = json.loads(Path(args.meta).read_text()) if args.meta else {}
    h = hashlib.sha256()
    with open(zp, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    sha = h.hexdigest()

    items = []
    with zipfile.ZipFile(zp) as zf:
        for info in sorted(zf.infolist(), key=lambda i: i.filename):
            if info.is_dir():
                continue
            data = zf.read(info.filename)
            items.append({
                "name": info.filename,
                "size": info.file_size,
                "compressed": info.compress_size,
                "sha256": hashlib.sha256(data).hexdigest(),
            })
            if len(items) > 4000:
                break

    out = {
        "filename": zp.name,
        "size": zp.stat().st_size,
        "sha256": sha,
        "file_count": len(items),
        "meta": meta,
        "files": items,
    }
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(out, indent=1) + "\n")

    def human(n):
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024 or unit == "GB":
                return ("%.1f %s" % (n, unit)) if unit != "B" else ("%d B" % n)
            n /= 1024.0

    title = meta.get("filename") or zp.name
    lines = [
        "### Package contents — `%s`" % title,
        "",
        "- Size: **%s** (%d bytes)" % (human(out["size"]), out["size"]),
        "- SHA-256: `%s`" % sha,
        "- Files: **%d**" % out["file_count"],
        "",
        "| File | Size | SHA-256 |",
        "|---|---:|---|",
    ]
    for it in items:
        lines.append("| `%s` | %s | `%s` |" % (it["name"], human(it["size"]), it["sha256"][:16] + "…"))
    md = "\n".join(lines) + "\n"
    if args.md_out:
        Path(args.md_out).write_text(md)
    print(md)


if __name__ == "__main__":
    main()
