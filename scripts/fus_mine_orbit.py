#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mine a Samsung stock kernel Image from FUS firmware without downloading the
whole 20 GB AP tar.

Resolves the latest firmware through the public Orbit FUS endpoint
(www.getyahrootback.com/api/orbit), reads the ZIP central directory by HTTP
Range, then streams the AP deflate member through tar and saves only
boot.img(.lz4).  Samsung FUS enc4 payloads are AES-128-ECB over independent
blocks, so arbitrary 16-byte-aligned ranges decrypt on their own.

The emitted mine-meta.json / Image match scripts/mine_kernel.py output and are
validated by unpacking the boot image with magiskboot.
"""
import argparse, json, lz4.frame, os, re, struct, subprocess, sys, time, zlib
from pathlib import Path
import requests
from Cryptodome.Cipher import AES

ROOT = Path(__file__).resolve().parent.parent
CRUCIBLE = Path.home() / "Desktop" / "Unbolt One" / "Programs" / "crucible"
sys.path.insert(0, str(CRUCIBLE / "vendor" / "fusclient"))
import fusclient as fc  # noqa: E402

PROXY = "https://www.getyahrootback.com/api/orbit"


def die(msg):
    print("error: " + msg, file=sys.stderr)
    raise SystemExit(1)


def get_range(url, start, end, timeout=180):
    last = None
    for attempt in range(6):
        try:
            r = requests.get(url, headers={"Range": "bytes=%d-%d" % (start, end)}, timeout=timeout)
            if r.status_code in (200, 206) and len(r.content) == end - start + 1:
                return r.content
            last = "http %s len %s want %s" % (r.status_code, len(r.content), end - start + 1)
            if r.status_code == 429:
                time.sleep(6 * (attempt + 1))
                continue
        except Exception as e:
            last = str(e)
        time.sleep(2 * (attempt + 1))
    raise RuntimeError("range %d-%d failed: %s" % (start, end, last))


def resolve(model, csc, version=""):
    params = {"model": model, "csc": csc}
    if version:
        params["version"] = version
    last = ""
    for attempt in range(5):
        try:
            r = requests.get(PROXY + "/resolve", params=params, timeout=90)
            if r.status_code == 200:
                data = r.json()
                if data.get("ok"):
                    return data
                last = "orbit resolve failed: %s" % data.get("error")
            else:
                last = "orbit resolve HTTP %s: %s" % (r.status_code, r.text[:200])
        except Exception as exc:  # noqa: BLE001 - retried below
            last = str(exc)
        time.sleep(3 * (attempt + 1))
    die(last or "orbit resolve failed")


def zip_index(url, size):
    """Return list of central-directory entries from a remote Zip64 archive."""
    tail = min(size, 4 * 1024 * 1024)
    start = (size - tail) & ~15
    raw = get_range(url, start, size - 1)
    dec = AES.new(key_global, AES.MODE_ECB).decrypt(raw)
    pad = dec[-1]
    if 1 <= pad <= 16 and dec[-pad:] == bytes([pad]) * pad:
        dec = dec[:-pad]
    eocd = dec.rfind(b"PK\x05\x06")
    if eocd < 0:
        die("EOCD not found in firmware tail")
    pos = dec.rfind(b"PK\x06\x07", 0, eocd)
    if pos < 0:
        die("Zip64 locator not found")
    _d1, z64_off, _d2 = struct.unpack("<IQI", dec[pos + 4:pos + 20])
    zpos = dec.rfind(b"PK\x06\x06", 0, pos)
    if zpos < 0:
        die("Zip64 EOCD not found")
    _sig, _sz, _vm, _vn, _disk, _cdisk, _nd, ntot, cdsize, cdoff = struct.unpack(
        "<IQHHIIQQQQ", dec[zpos:zpos + 56])
    if cdoff < start:
        st = cdoff & ~15
        raw2 = get_range(url, st, cdoff + cdsize - 1)
        cd = AES.new(key_global, AES.MODE_ECB).decrypt(raw2)[cdoff - st:cdoff - st + cdsize]
    else:
        cd = dec[cdoff - start:cdoff - start + cdsize]
    entries = []
    i = 0
    while i < len(cd) and cd[i:i + 4] == b"PK\x01\x02":
        (_sig, _vm, _vn, flag, method, _mt, _md, crc, csize, usize, nlen, xlen, clen,
         _dsk, _ia, _ea, lho) = struct.unpack("<IHHHHHHIIIHHHHHII", cd[i:i + 46])
        name = cd[i + 46:i + 46 + nlen].decode("utf-8", "replace")
        extra = cd[i + 46 + nlen:i + 46 + nlen + xlen]
        j = 0
        while j + 4 <= len(extra):
            hid, hsz = struct.unpack("<HH", extra[j:j + 4])
            body = extra[j + 4:j + 4 + hsz]
            if hid == 1:
                k = 0
                if usize == 0xffffffff:
                    usize = struct.unpack("<Q", body[k:k + 8])[0]; k += 8
                if csize == 0xffffffff:
                    csize = struct.unpack("<Q", body[k:k + 8])[0]; k += 8
                if lho == 0xffffffff:
                    lho = struct.unpack("<Q", body[k:k + 8])[0]; k += 8
            j += 4 + hsz
        entries.append({"name": name, "method": method, "csize": csize, "usize": usize,
                        "lho": lho, "crc": crc, "flag": flag})
        i += 46 + nlen + xlen + clen
    return entries


class TarStream:
    def __init__(self, out_dir, targets):
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.targets = set(targets)
        self.found = {}
        self.buf = bytearray()
        self.state = "header"
        self.rem = 0
        self.name = None
        self.size = 0
        self.fh = None
        self.saved = 0
        self.offset = 0
        self.longname = None
        self.capture = bytearray()
        self.skipped = []

    def _finish(self):
        if self.fh:
            self.fh.close()
            self.fh = None
            base = os.path.basename(self.name)
            print("saved %s size=%d stream_pos=%d" % (self.name, self.saved, self.offset), flush=True)
            self.found[base] = self.saved

    def feed(self, data):
        self.offset += len(data)
        self.buf.extend(data)
        while True:
            if self.state in ("data", "skip", "longname", "pax"):
                if self.rem <= 0:
                    if self.state == "data":
                        self._finish()
                    if self.state == "longname":
                        self.longname = bytes(self.capture).split(b"\0")[0].decode("utf-8", "replace")
                    pad = (512 - (self.size % 512)) % 512
                    self.rem = pad
                    self.state = "pad" if pad else "header"
                    continue
                take = min(self.rem, len(self.buf))
                if take <= 0:
                    return
                chunk = bytes(self.buf[:take]); del self.buf[:take]
                self.rem -= take
                if self.state == "data":
                    self.fh.write(chunk); self.saved += take
                elif self.state == "longname":
                    self.capture.extend(chunk)
                continue
            if self.state == "pad":
                take = min(self.rem, len(self.buf))
                if take <= 0:
                    return
                del self.buf[:take]; self.rem -= take
                if self.rem == 0:
                    self.state = "header"; self.name = None
                continue
            if len(self.buf) < 512:
                return
            hdr = bytes(self.buf[:512]); del self.buf[:512]
            if hdr == b"\0" * 512:
                continue
            name = hdr[:100].split(b"\0")[0].decode("utf-8", "replace")
            prefix = hdr[345:500].split(b"\0")[0].decode("utf-8", "replace")
            if prefix:
                name = prefix + "/" + name
            if self.longname:
                name = self.longname; self.longname = None
            try:
                size = int(hdr[124:136].split(b"\0")[0].strip() or b"0", 8)
            except Exception:
                size = 0
            typ = hdr[156:157]
            if typ == b"L":
                self.state = "longname"; self.size = size; self.rem = size; self.capture = bytearray(); continue
            if typ in (b"x", b"g"):
                if size == 0:
                    continue
                self.state = "pax"; self.size = size; self.rem = size; continue
            if typ not in (b"0", b"\0", b"5"):
                if size == 0:
                    continue
                self.state = "skip"; self.size = size; self.rem = size; continue
            base = os.path.basename(name)
            self.name = name; self.size = size; self.saved = 0
            if base in self.targets and base not in self.found and size > 0:
                self.fh = open(self.out_dir / base, "wb")
                print("extracting %s size=%d stream_pos=%d" % (name, size, self.offset), flush=True)
                self.state = "data"; self.rem = size
            elif size > 0:
                if len(self.skipped) < 60:
                    print("skip %s size=%d stream_pos=%d" % (name, size, self.offset), flush=True)
                self.skipped.append(base)
                self.state = "skip"; self.rem = size


def stream_member(url, data_start, csize, out_dir, targets, key, chunk=32 << 20,
                  abort_after=None, file_size=None):
    """Stream a deflated ZIP member, stopping when all targets are found."""
    dec_key = AES.new(key, AES.MODE_ECB)
    data_end = data_start + csize - 1
    nchunks = (csize + chunk - 1) // chunk
    tar = TarStream(out_dir, targets)
    inflater = zlib.decompressobj(-15)
    for i in range(nchunks):
        cs = data_start + i * chunk
        ce = min(data_end, cs + chunk - 1)
        s = cs & ~15
        # AES block: end must be the last byte of the 16-byte block (ce | 15),
        # capped at the encrypted file size (always a multiple of 16) - 1
        e = ce | 15
        if file_size:
            e = min(e, file_size - 1)
        raw = get_range(url, s, e)
        plain_enc = dec_key.decrypt(raw)[cs - s:cs - s + (ce - cs + 1)]
        out = inflater.decompress(plain_enc)
        tar.feed(out)
        if any(t in tar.found for t in targets):
            print("target found at chunk %d/%d, stopping" % (i + 1, nchunks), flush=True)
            break
        if abort_after and (i + 1) * chunk >= abort_after:
            break
    return tar


def main():
    ap = argparse.ArgumentParser(description="Stream-mine a stock kernel from FUS via Orbit")
    ap.add_argument("--device", required=True)
    ap.add_argument("--csc", default="EUX")
    ap.add_argument("--version", default="")
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--manager", default="kernelsu-next")
    ap.add_argument("--chunk-mb", type=int, default=32)
    ap.add_argument("--accept-unbadged-gki", action="store_true",
                    help="accept a generic GKI Image whose Linux version has no device build id when the kernel build date matches the official FUS firmware filename date")
    args = ap.parse_args()

    global key_global
    work = Path(args.work_dir); work.mkdir(parents=True, exist_ok=True)
    info = resolve(args.device, args.csc, args.version)
    fw = info["version"].split("/")[0]
    fw_ver = info["fw_ver"]
    logic = info["logic_val"]
    size = int(info["size"])
    ap_name = info["parts"].get("AP") if isinstance(info.get("parts"), dict) else ""
    if not ap_name:
        die("resolve did not return an AP filename")
    url = PROXY + "/download?model=%s&csc=%s&version=%s" % (args.device, args.csc, info["version"])
    key_global = fc.v4_key(fw_ver, logic)
    print("resolved %s %s size=%d ap=%s" % (args.device, fw, size, ap_name), flush=True)
    entries = zip_index(url, size)
    ap = next((e for e in entries if e["name"] == ap_name), None)
    if not ap:
        die("AP entry %s not found in zip index" % ap_name)
    if ap["method"] != 8:
        die("AP entry uses compression method %s (expected deflate)" % ap["method"])
    print("AP csize=%d usize=%d lho=%d" % (ap["csize"], ap["usize"], ap["lho"]), flush=True)
    # parse local header for actual data start
    lh_base = ap["lho"] & ~15
    lh = AES.new(key_global, AES.MODE_ECB).decrypt(get_range(url, lh_base, lh_base + 511))
    off = ap["lho"] & 15
    lh = lh[off:off + 30]
    if lh[:4] != b"PK\x03\x04":
        die("bad AP local header magic")
    nlen, xlen = struct.unpack("<HH", lh[26:30])
    data_start = ap["lho"] + 30 + nlen + xlen

    targets = {"boot.img.lz4", "boot.img"}
    tar = stream_member(url, data_start, ap["csize"], work, targets, key_global,
                        chunk=args.chunk_mb << 20, file_size=size)
    if "boot.img.lz4" in tar.found:
        boot_path = work / "boot.img"
        with open(work / "boot.img.lz4", "rb") as fi, open(boot_path, "wb") as fo:
            fo.write(lz4.frame.decompress(fi.read()))
        print("decompressed boot.img %d bytes" % boot_path.stat().st_size)
    elif "boot.img" in tar.found:
        boot_path = work / "boot.img"
    else:
        die("boot.img not found in AP tar stream")
    out = Path(args.out_dir) if args.out_dir else (ROOT / "mined" / args.device / fw)
    out.mkdir(parents=True, exist_ok=True)
    android = str(info.get("android") or "")
    if not android:
        m = re.search(r"_OS(\d+)", ap_name)
        android = m.group(1) if m else ""
    cmd = [sys.executable, str(ROOT / "scripts" / "mine_kernel.py"), "mine",
           "--source", str(work / "boot.img"), "--device", args.device,
           "--firmware", fw, "--android", android, "--manager", args.manager,
           "--out-dir", str(out)]
    rc = subprocess.run(cmd).returncode
    if rc != 0:
        die("mine_kernel failed rc=%s" % rc)
    # verifier: kernel Image must mention the firmware build id, or be an
    # unbadged generic GKI build whose compile date matches the FUS file date
    image = out / "Image"
    if image.is_file():
        raw = image.read_bytes()
        m = re.search(rb"Linux version ([\x20-\x7e]{5,600})", raw)
        first = ("Linux version " + m.group(1).decode("ascii", "replace")) if m else ""
        identity = "firmware-build-id"
        if fw not in first and fw.encode() not in raw:
            unbadged = re.match(r"Linux version \d+\.\d+\.\d+-android\d+-\d+ \(build-user@build-host\)", first)
            km = re.search(r"#\d+ SMP PREEMPT [A-Z][a-z]{2} +([A-Z][a-z]{2}) +(\d{1,2}) [0-9:]+ UTC (\d{4})", first)
            fm = re.search(r"_(20\d{6})\d+_[a-z0-9]+_fac\.zip", info.get("filename", ""))
            months = {m: "%02d" % (i + 1) for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}
            date_ok = False
            if km and fm and months.get(km.group(1)):
                import datetime
                try:
                    kde = datetime.date(int(km.group(3)), int(months[km.group(1)]), int(km.group(2)))
                    fde = datetime.date(int(fm.group(1)[:4]), int(fm.group(1)[4:6]), int(fm.group(1)[6:8]))
                    # FUS packages the build a few days after the kernel compile; allow 0-5 days before the file date
                    date_ok = 0 <= (fde - kde).days <= 5
                except ValueError:
                    date_ok = False
            if not (args.accept_unbadged_gki and unbadged and date_ok):
                die("mined Image Linux version does not name firmware %s and is not a dated unbadged GKI build: %r" % (fw, first[:120]))
            identity = "unbadged-gki-fus-date-match"
            print("accepted unbadged GKI Image: kernel build date matches FUS file date %s" % fm.group(1), flush=True)
        print("verified Image Linux version: " + first[:120], flush=True)
        (out / "mine-source.json").write_text(json.dumps({
            "source": "FUS via Orbit endpoint", "model": args.device, "csc": args.csc,
            "version": info["version"], "fw_ver": fw_ver, "filename": info["filename"],
            "size": size, "ap_name": ap_name, "ap_csize": ap["csize"],
            "ap_usize": ap["usize"], "android": android,
            "identity": identity,
            "fetchedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }, indent=1) + "\n")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
