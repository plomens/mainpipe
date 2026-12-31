#!/usr/bin/env python3
import hashlib, io, json, os, re, sys, time, urllib.error, urllib.request, zipfile
from pathlib import Path

MAN = Path('/home/plomens/site-deploy/public/assets/ak3-ready.json')
CAT = Path('/home/plomens/unbolt-anykernel/catalog.json')
TMPL = Path('/home/plomens/unbolt-anykernel/templates/devices')
CACHE = Path('/tmp/opencode/ak3audit')
CACHE.mkdir(parents=True, exist_ok=True)
BASE = 'https://www.getyahrootback.com'

manifest = json.loads(MAN.read_text())
catalog = json.loads(CAT.read_text())
cat = {}
for d in catalog['devices']:
    for f in d['firmwares']:
        for m in f['managers']:
            cat[(d['id'], f['id'], m['id'])] = (d, f, m)
tmpl = {}
for p in TMPL.glob('*.json'):
    t = json.loads(p.read_text())
    tmpl[t['id']] = t
hist_date = {}
for did, t in tmpl.items():
    for h in t.get('firmware_history') or []:
        hist_date[(did, h['build'])] = (h.get('date'), h.get('filename', ''))

def fetch(bid):
    path = CACHE / (bid + '.zip')
    if path.exists() and path.stat().st_size > 1000000:
        return path, None
    url = BASE + f'/__manager__/ak3/{bid}/file'
    last = None
    for attempt in range(7):
        try:
            req = urllib.request.Request(url, headers={'user-agent': 'unbolt-ak3-audit', 'cache-control': 'no-cache'})
            with urllib.request.urlopen(req, timeout=90) as r:
                data = r.read()
            path.write_bytes(data)
            return path, None
        except urllib.error.HTTPError as e:
            last = f'HTTP {e.code}'
            if e.code == 429:
                time.sleep(8 * (attempt + 1)); continue
            break
        except Exception as e:
            last = str(e)
            time.sleep(3 * (attempt + 1))
    return None, last

REQ = {
    'Image', 'anykernel.sh', 'META-INF/com/google/android/update-binary',
    'META-INF/com/google/android/updater-script', 'tools/ak3-core.sh',
    'tools/magiskboot', 'tools/busybox', 'LICENSE', 'MAINPIPE.txt', 'banner',
}
MONTHS = {m: i + 1 for i, m in enumerate(['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'])}
out = []
issues = []
for b in manifest['builds']:
    bid = b['id']; did = b['device']; fw = b['firmware']; mgr = b['manager']
    rec = {'id': bid, 'device': did, 'firmware': fw, 'manager': mgr, 'issues': []}
    def bad(msg):
        rec['issues'].append(msg); issues.append(f"{bid} {did}/{fw}: {msg}")
    d, f, m = cat.get((did, fw, mgr), (None, None, None))
    if not d: bad('catalog entry missing')
    path, err = fetch(bid)
    if not path:
        bad(f'download failed: {err}'); out.append(rec); continue
    data = path.read_bytes()
    rec['size'] = len(data); rec['sha256'] = hashlib.sha256(data).hexdigest()
    if rec['sha256'] != b['sha256']: bad('zip sha256 != manifest')
    if rec['size'] != b['size']: bad('zip size != manifest')
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        badz = zf.testzip()
        if badz: bad(f'zip CRC fail {badz}')
        names = set(zf.namelist())
        missing = REQ - names
        if missing: bad(f'zip missing files {sorted(missing)}')
        extra_img = [n for n in names if n.lower().endswith(('.img','.ko','.zip')) and n != 'Image']
        if extra_img: bad(f'extra binaries {extra_img}')
        if names & {'recovery.img', 'recovery', 'nethunter'}: bad('recovery/nethunter present')
        ak = zf.read('anykernel.sh').decode('utf-8', 'replace')
        img = zf.read('Image')
    except Exception as e:
        bad(f'zip error {e}'); out.append(rec); continue
    # metadata vs catalog
    if d:
        if b.get('deviceName') != d.get('name'): bad('deviceName mismatch')
        if f:
            if b.get('android') != f.get('android'): bad('android mismatch')
            if b.get('kernel') != f.get('kernel'): bad('kernel mismatch')
            if b.get('firmwareLabel') != f.get('label'): bad('firmwareLabel mismatch')
        if m:
            if b.get('managerLabel') != m.get('label'): bad('managerLabel mismatch')
        # anykernel.sh checks
        rel = None
        mm = re.search(rb'Linux version (\d+\.[\x20-\x7e]{5,400})', img)
        if mm:
            rel = mm.group(1).split(b' ')[0].decode('latin1')
        rec['release'] = rel
        if img[0x38:0x3c] != b'ARMd': bad(f"Image magic {img[0x38:0x3c]!r}")
        isha = hashlib.sha256(img).hexdigest()
        rec['image_sha'] = isha
        if m and isha != m.get('asset_sha256'): bad('Image sha != catalog asset_sha256')
        # version string position
        mver = re.search(rb'Linux version (\d+\.[\x20-\x7e]{5,400})', img)
        verstr = mver.group(1).decode('latin1') if mver else ''
        rec['verstr'] = verstr[:200]
        # kmi
        exp = (f or {}).get('kernel', '')
        exp_kmi = '.'.join(exp.split('.')[:2])
        tkmi = (tmpl.get(did) or {}).get('kmi', '')
        if tkmi and tkmi != exp_kmi:
            rec['template_kmi_stale'] = f'{tkmi} != {exp_kmi}'
        if exp and (not rel or not rel.startswith(exp)): bad(f'release {rel} != catalog kernel {exp}')
        is_custom = m and m.get('asset', '').endswith('_kernelsu-next.img')
        # firmware association
        if is_custom:
            # locally-built Wild Kernels image: exempt from stock-FUS date check; must carry a git build marker
            rec['ident'] = 'custom'
            if not re.search(r'-g[0-9a-f]{7,16}', verstr): bad('custom kernel missing git build marker')
        elif fw in rel or fw in verstr:
            rec['ident'] = 'badged'
        else:
            # unbadged GKI: date check against FUS file date
            mk = re.search(r'#\d+ SMP PREEMPT [A-Z][a-z]{2} +([A-Z][a-z]{2}) +(\d{1,2}) [0-9:]+ UTC (\d{4})', verstr)
            fd, fn = hist_date.get((did, fw), (None, ''))
            okdate = False; delta = None
            if mk and fd:
                import datetime
                kd = datetime.date(int(mk.group(3)), MONTHS.get(mk.group(1), 0), int(mk.group(2)))
                fdd = datetime.date(int(fd[:4]), int(fd[4:6]), int(fd[6:8]))
                delta = (fdd - kd).days
                okdate = 0 <= delta <= 5
            rec['ident'] = 'unbadged-GKI'
            rec['date_delta'] = delta
            if not okdate: bad(f'unbadged kernel date not within 0-5d of FUS {fd} (delta={delta})')
        # anykernel properties
        km = re.search(r'kernel\.string=(.*)', ak)
        rec['ks'] = km.group(1).strip() if km else None
        if m and km and km.group(1).strip() != m.get('kernel_string'):
            bad(f"kernel.string mismatch: {km.group(1).strip()!r} vs {m.get('kernel_string')!r}")
        dm = re.search(r'device\.name1=(.*)', ak)
        if not dm or dm.group(1).strip() != d.get('codename'):
            bad(f"device.name1 {dm.group(1).strip() if dm else None!r} != codename {d.get('codename')!r}")
        for i in range(2, 6):
            if re.search(r'^device\.name%d=(\S+)' % i, ak, re.M): bad(f'device.name{i} set')
        sv = re.search(r'supported\.versions=(.*)', ak)
        if not sv or sv.group(1).strip() != str(f.get('android')):
            bad(f"supported.versions {sv.group(1).strip() if sv else None} != android {f.get('android')}")
        # firmware guard: only allowed token
        gm = re.search(r'case "\$current_fw \$current_build \$current_inc \$current_kver" in\n\s*\*"([^"]+)"\*\) ;;', ak)
        if not gm:
            bad('firmware guard pattern not found')
        elif gm.group(1) != fw:
            bad(f'firmware guard allows {gm.group(1)} != firmware {fw}')
        if f'Unbolt Mainpipe build: {did} / {fw} /' not in ak:
            bad('header build line mismatch')
        if f'Device: {did} ({d.get("codename")})  Firmware: {fw}' not in ak:
            bad('ui_print device line mismatch')
        if 'do.devicecheck=1' not in ak: bad('do.devicecheck != 1')
        if 'supported.versions=' not in ak: bad('no supported.versions')
        # KSU presence
        ksu = img.count(b'KernelSU')
        rec['ksu_strings'] = ksu
        rec['label'] = m.get('kernel_label') if m else ''
        rec['custom_kernel'] = m and m.get('asset', '').endswith('_kernelsu-next.img')
    out.append(rec)
    print(f"{'OK  ' if not rec['issues'] else 'FAIL'} {did:9s} {fw:16s} rel={rec.get('release',''):40s} ident={rec.get('ident',''):14s} ksu={rec.get('ksu_strings')} {('CUSTOM' if rec.get('custom_kernel') else 'stock')} {'; '.join(rec['issues'])}", flush=True)

report = {'builds': out, 'issues': issues, 'checked': len(out)}
Path('/tmp/opencode/ak3-audit-report.json').write_text(json.dumps(report, indent=1))
print('\nTOTAL', len(out), 'ISSUES', len(issues))
for i in issues: print(' -', i)
