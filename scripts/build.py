#!/usr/bin/env python3
"""Validate cameras.json and build the published site.

Usage:
    python3 scripts/build.py            # validate + write site/v1/cameras.json
    python3 scripts/build.py --check    # validate only

The published file adds `version` (commit time, so it always increases) and `generatedAt`.
Any validation error fails the GitHub Action, so a bad edit never reaches the app.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "cameras.json"
OUT = ROOT / "site" / "v1" / "cameras.json"

TYPES = {"fixed", "redLight", "averageSpeed", "schoolZone", "mobileZone"}
ALLOWED_KEYS = {
    "id", "note", "type", "lat", "lng", "speedLimitMph", "headings", "ticketThresholdMph",
    "detectionRangeFt", "alertDistanceFt", "active",
}
REQUIRED_KEYS = {"id", "type", "lat", "lng"}
# Washington State bounding box (generous).
LAT_RANGE = (45.5, 49.1)
LNG_RANGE = (-124.9, -116.9)
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")


def number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_camera(i: int, cam: object, seen: set[str]) -> list[str]:
    where = f"camera #{i + 1}"
    if not isinstance(cam, dict):
        return [f"{where}: must be an object"]
    errors: list[str] = []
    if isinstance(cam.get("id"), str):
        where = f"camera #{i + 1} ({cam['id']})"
    for key in sorted(set(cam) - ALLOWED_KEYS):
        errors.append(f"{where}: unknown field '{key}' (typo?)")
    for key in sorted(REQUIRED_KEYS - set(cam)):
        errors.append(f"{where}: missing '{key}'")

    cid = cam.get("id")
    if "id" in cam:
        if not isinstance(cid, str) or not ID_PATTERN.match(cid):
            errors.append(f"{where}: id must be lowercase letters, digits and dashes")
        elif cid in seen:
            errors.append(f"{where}: duplicate id")
        else:
            seen.add(cid)
    if "type" in cam and cam["type"] not in TYPES:
        errors.append(f"{where}: type must be one of {sorted(TYPES)}")
    if "lat" in cam and not (number(cam["lat"]) and LAT_RANGE[0] <= cam["lat"] <= LAT_RANGE[1]):
        errors.append(f"{where}: lat {cam['lat']} is outside Washington")
    if "lng" in cam and not (number(cam["lng"]) and LNG_RANGE[0] <= cam["lng"] <= LNG_RANGE[1]):
        errors.append(f"{where}: lng {cam['lng']} is outside Washington (should be negative, about -122)")

    def int_range(key: str, lo: int, hi: int) -> None:
        if key in cam and cam[key] is not None:
            v = cam[key]
            if not (isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi):
                errors.append(f"{where}: {key} must be a whole number {lo}-{hi}")

    def num_range(key: str, lo: float, hi: float) -> None:
        if key in cam and cam[key] is not None:
            v = cam[key]
            if not (number(v) and lo <= v <= hi):
                errors.append(f"{where}: {key} must be a number {lo}-{hi}")

    int_range("speedLimitMph", 5, 80)
    int_range("ticketThresholdMph", 0, 20)
    num_range("detectionRangeFt", 0, 3000)
    num_range("alertDistanceFt", 300, 5000)
    if "headings" in cam:
        h = cam["headings"]
        if not (isinstance(h, list) and all(number(x) and 0 <= x < 360 for x in h)):
            errors.append(f"{where}: headings must be a list of directions 0-359 (0 = north, 90 = east); [] = all")
    if "active" in cam and not isinstance(cam["active"], bool):
        errors.append(f"{where}: active must be true or false")
    if "note" in cam and not isinstance(cam["note"], str):
        errors.append(f"{where}: note must be text")
    return errors


def validate(data: object) -> list[str]:
    if not isinstance(data, dict) or not isinstance(data.get("cameras"), list):
        return ['top level must be {"cameras": [...]}']
    extra = set(data) - {"cameras"}
    errors = [f"unknown top-level field '{k}'" for k in sorted(extra)]
    if not data["cameras"]:
        errors.append("cameras is empty; refusing to publish an empty list")
    seen: set[str] = set()
    for i, cam in enumerate(data["cameras"]):
        errors += validate_camera(i, cam, seen)
    return errors


def commit_time() -> int:
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%ct"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
        return int(out)
    except (subprocess.CalledProcessError, ValueError, FileNotFoundError):
        return int(datetime.now(timezone.utc).timestamp())


def main() -> int:
    try:
        data = json.loads(SOURCE.read_text())
    except json.JSONDecodeError as e:
        print(f"cameras.json is not valid JSON: line {e.lineno}, column {e.colno}: {e.msg}")
        return 1
    errors = validate(data)
    if errors:
        print("cameras.json has problems:")
        for e in errors:
            print(f"  - {e}")
        return 1
    count = len(data["cameras"])
    if "--check" in sys.argv:
        print(f"OK: {count} cameras")
        return 0
    version = commit_time()
    published = {
        "version": version,
        "generatedAt": datetime.fromtimestamp(version, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cameras": data["cameras"],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(published, indent=1) + "\n")
    print(f"Wrote {OUT.relative_to(ROOT)}: version {version}, {count} cameras")
    return 0


if __name__ == "__main__":
    sys.exit(main())
