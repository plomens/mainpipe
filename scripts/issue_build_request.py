#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Parse a GitHub build-request issue form and validate it against catalog.json.

Reads the issue body from --body-file or the ISSUE_BODY env var, writes a
normalized JSON request and GITHUB_OUTPUT lines. All values are validated
against the pinned catalogue so the workflow never passes raw issue text to a
shell or build command.
"""
import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def die(msg):
    print("error: " + msg, file=sys.stderr)
    raise SystemExit(1)


def sections(body):
    out = {}
    cur = None
    buf = []
    for line in body.replace("\r\n", "\n").splitlines():
        m = re.match(r"^###\s+(.*?)\s*$", line)
        if m:
            if cur is not None:
                out[cur] = "\n".join(buf).strip()
            cur = m.group(1).strip().lower()
            buf = []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        out[cur] = "\n".join(buf).strip()
    return out


def pick(sec, names):
    for n in names:
        if n in sec:
            return sec[n]
    return ""


def first_token(text):
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("_No response_"):
            continue
        m = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)", line)
        if m:
            return m.group(1)
    return ""


def checkbox_items(text):
    items = []
    for line in (text or "").splitlines():
        m = re.match(r"^\s*-\s*\[[xX]\]\s+(.+?)\s*$", line)
        if not m:
            continue
        val = m.group(1).strip()
        if val.lower().startswith("i understand"):
            continue
        tok = first_token(val)
        if tok:
            items.append(tok)
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--body-file", default="")
    ap.add_argument("--issue-number", default=os.environ.get("ISSUE_NUMBER", "0"))
    ap.add_argument("--catalog", default=str(ROOT / "catalog.json"))
    ap.add_argument("--json-out", default="")
    ap.add_argument("--github-output", default="")
    args = ap.parse_args()

    body = Path(args.body_file).read_text() if args.body_file else os.environ.get("ISSUE_BODY", "")
    sec = sections(body)
    device = first_token(pick(sec, ["phone", "device", "device model"]))
    firmware = first_token(pick(sec, ["firmware", "firmware build"]))
    manager = first_token(pick(sec, ["root method", "manager", "root manager"]))
    recovery = first_token(pick(sec, ["recovery"])) or "none"
    nethunter = first_token(pick(sec, ["nethunter", "nethunter / module"])) or "none"
    extras = checkbox_items(pick(sec, ["extra modules", "modules"]))
    # de-dupe while keeping form order
    extras = list(dict.fromkeys(extras))
    confirm = pick(sec, ["confirmation"])
    confirmed = bool(re.search(r"^\s*-\s*\[[xX]\]\s+I understand", confirm, re.M))

    catalog = json.loads(Path(args.catalog).read_text())
    devices = catalog.get("devices", [])
    dev = next((d for d in devices if d.get("id") == device), None)
    errors = []
    if not device:
        errors.append("No phone selected.")
    elif not dev:
        errors.append("Unknown phone `%s`. Pick one from the dropdown." % device)
    if not firmware:
        errors.append("No firmware selected.")
    if not manager:
        errors.append("No root method selected.")
    if recovery not in ("none", "unbolt", "own"):
        errors.append("Unknown recovery option `%s`." % recovery)
    if nethunter not in ("none", "unbolt", "own"):
        errors.append("Unknown NetHunter option `%s`." % nethunter)
    if not confirmed:
        errors.append("Tick the confirmation checkbox.")

    fw = mgr = None
    if dev and firmware:
        fw = next((f for f in dev.get("firmwares", []) if f.get("id") == firmware), None)
        if not fw:
            have = ", ".join(f.get("id", "") for f in dev.get("firmwares", []))
            errors.append("Firmware `%s` does not belong to %s. Available: %s." % (firmware, device, have))
    if fw and manager:
        mgr = next((m for m in fw.get("managers", []) if m.get("id") == manager), None)
        if not mgr:
            have = ", ".join(m.get("id", "") for m in fw.get("managers", []))
            errors.append("Root method `%s` is not available for %s/%s. Available: %s." % (manager, device, firmware, have))
    if fw and recovery == "unbolt":
        if not any(r.get("id") == "unbolt" for r in fw.get("recoveries", [])):
            errors.append("Unbolt Recovery is not pinned for %s/%s; choose `none` or build it on the website with your own image." % (device, firmware))
    if fw and nethunter == "unbolt":
        if not any(n.get("id") == "unbolt" for n in fw.get("nethunters", [])):
            errors.append("Unbolt NetHunter is not pinned for %s/%s; choose `none`." % (device, firmware))
    if recovery == "own" or nethunter == "own":
        errors.append("Custom uploads are only supported on the website flow; choose `none` or `unbolt` here.")
    if fw and extras:
        allowed = {e.get("id") for e in fw.get("extras", [])}
        bad = [e for e in extras if e not in allowed]
        if bad:
            errors.append("These modules are not pinned for %s/%s: %s. Leave Modules unchecked or pick a Fold 6 firmware." % (device, firmware, ", ".join(bad)))
    valid = not errors
    extras_csv = ",".join(extras)
    rid = ""
    if valid:
        key = "gh-issue|%s|%s|%s|%s|%s|%s|%s" % (args.issue_number, device, firmware, manager, recovery, nethunter, extras_csv)
        rid = hashlib.sha256(key.encode()).hexdigest()[:16]

    result = {
        "valid": valid,
        "errors": errors,
        "device": device,
        "device_name": dev.get("name", "") if dev else "",
        "codename": dev.get("codename", "") if dev else "",
        "firmware": firmware,
        "manager": manager,
        "recovery": recovery if recovery in ("none", "unbolt") else "none",
        "nethunter": nethunter if nethunter in ("none", "unbolt") else "none",
        "extras": extras_csv,
        "request_id": rid,
        "issue_number": args.issue_number,
    }
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(result, indent=1) + "\n")
    if args.github_output:
        lines = []
        for k in ("valid", "device", "device_name", "codename", "firmware", "manager", "recovery", "nethunter", "extras", "request_id", "issue_number"):
            v = result[k]
            if isinstance(v, bool):
                v = "true" if v else "false"
            lines.append("%s=%s" % (k, v))
        with open(args.github_output, "a") as f:
            f.write("\n".join(lines) + "\n")
    print(json.dumps(result, indent=1))
    if not valid:
        print("invalid request: " + "; ".join(errors), file=sys.stderr)
    return 0


if __name__ == "__main__":
    main()
