#!/usr/bin/env python3
"""Validate zones.json and build the published site.

Usage:
    python3 scripts/build.py            # validate + write site/v2/zones.json and site/v1/cameras.json
    python3 scripts/build.py --check    # validate only

zones.json is the only source. Published files add `version` (commit time, so it always increases) and
`generatedAt`. site/v1/cameras.json is derived from the zones for app builds that still read v1.
Any validation error fails the GitHub Action, so a bad edit never reaches the app.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "zones.json"
SITE = ROOT / "site"

TYPES = {"schoolZone", "speedCamera", "parkZone", "hospitalZone", "workZone", "reducedSpeed"}
ALLOWED_KEYS = {
    "id", "type", "lat", "lng", "headings", "speedLimitMph", "bufferFt", "name", "enforced", "schedule",
    "source", "verifiedAt",
}
REQUIRED_KEYS = {"id", "type", "lat", "lng", "headings", "speedLimitMph"}
SCHEDULE_KEYS = {"timeZone", "windows", "validFrom", "validUntil"}
SCHEDULE_REQUIRED = {"timeZone", "windows"}
WINDOW_KEYS = {"days", "start", "end"}
DEFAULT_BUFFER_FT = 100
# Washington State bounding box (generous).
LAT_RANGE = (45.5, 49.1)
LNG_RANGE = (-124.9, -116.9)
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
TIME_PATTERN = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
DATE_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
# IANA names look like Area/Location[/Sublocation], e.g. America/Los_Angeles; UTC is also accepted.
TIME_ZONE_PATTERN = re.compile(r"^(UTC|[A-Z][A-Za-z_]+(/[A-Za-z0-9_+-]+){1,2})$")

# v1 (cameras.json) compatibility: which v2 types old app builds can show, and as what.
V1_TYPES = {"speedCamera": "fixed", "schoolZone": "schoolZone"}


def number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_date(value: object) -> date | None:
    if not isinstance(value, str) or not DATE_PATTERN.match(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def known_time_zones() -> set[str]:
    try:
        from zoneinfo import available_timezones
        return available_timezones()
    except Exception:  # no tz database on this machine: fall back to the pattern only
        return set()


def validate_schedule(where: str, schedule: object) -> list[str]:
    where = f"{where}: schedule"
    if not isinstance(schedule, dict):
        return [f'{where} must be an object like {{"timeZone": "America/Los_Angeles", "windows": [...]}}']
    errors: list[str] = []
    for key in sorted(set(schedule) - SCHEDULE_KEYS):
        errors.append(f"{where}: unknown field '{key}' (typo?)")
    for key in sorted(SCHEDULE_REQUIRED - set(schedule)):
        errors.append(f"{where}: missing '{key}'")

    if "timeZone" in schedule:
        tz = schedule["timeZone"]
        zones = known_time_zones()
        if not (isinstance(tz, str) and TIME_ZONE_PATTERN.match(tz)) or (zones and tz not in zones):
            errors.append(f"{where}: timeZone {tz!r} is not an IANA time zone (use e.g. \"America/Los_Angeles\")")

    if "windows" in schedule:
        windows = schedule["windows"]
        if not isinstance(windows, list) or not windows:
            errors.append(f"{where}: windows must be a non-empty list of {{days, start, end}}")
        else:
            for j, window in enumerate(windows):
                errors += validate_window(f"{where} window #{j + 1}", window)

    start, until = schedule.get("validFrom"), schedule.get("validUntil")
    start_date = parse_date(start)
    until_date = parse_date(until)
    if "validFrom" in schedule and start_date is None:
        errors.append(f"{where}: validFrom {start!r} must be a date YYYY-MM-DD")
    if "validUntil" in schedule and until_date is None:
        errors.append(f"{where}: validUntil {until!r} must be a date YYYY-MM-DD")
    if start_date and until_date and start_date > until_date:
        errors.append(f"{where}: validFrom {start} is after validUntil {until}")
    return errors


def validate_window(where: str, window: object) -> list[str]:
    if not isinstance(window, dict):
        return [f'{where} must be an object like {{"days": [1,2,3,4,5], "start": "07:00", "end": "09:30"}}']
    errors: list[str] = []
    for key in sorted(set(window) - WINDOW_KEYS):
        errors.append(f"{where}: unknown field '{key}' (typo?)")
    for key in sorted(WINDOW_KEYS - set(window)):
        errors.append(f"{where}: missing '{key}'")
    if "days" in window:
        days = window["days"]
        if not (
            isinstance(days, list) and days and all(whole(d) and 1 <= d <= 7 for d in days)
            and len(set(days)) == len(days)
        ):
            errors.append(f"{where}: days must be a non-empty list of distinct weekdays 1-7 (1 = Monday, 7 = Sunday)")
    for key in ("start", "end"):
        if key in window and not (isinstance(window[key], str) and TIME_PATTERN.match(window[key])):
            errors.append(f"{where}: {key} {window[key]!r} must be a 24-hour time HH:MM, e.g. \"07:30\"")
    if window.get("start") is not None and window.get("start") == window.get("end"):
        errors.append(f"{where}: start and end are both {window['start']}; a window needs different times")
    return errors


def validate_zone(i: int, zone: object, seen: set[str]) -> list[str]:
    where = f"zone #{i + 1}"
    if not isinstance(zone, dict):
        return [f"{where}: must be an object"]
    errors: list[str] = []
    if isinstance(zone.get("id"), str):
        where = f"zone #{i + 1} ({zone['id']})"
    for key in sorted(set(zone) - ALLOWED_KEYS):
        hint = " (renamed to 'bufferFt')" if key == "detectionRangeFt" else " (renamed to 'name')" if key == "note" else " (typo?)"
        errors.append(f"{where}: unknown field '{key}'{hint}")
    for key in sorted(REQUIRED_KEYS - set(zone)):
        errors.append(f"{where}: missing '{key}'")

    if "id" in zone:
        zid = zone["id"]
        if not isinstance(zid, str) or not ID_PATTERN.match(zid):
            errors.append(f"{where}: id must be 2-64 lowercase letters, digits and dashes, e.g. \"bel-newport-way\"")
        elif zid in seen:
            errors.append(f"{where}: duplicate id")
        else:
            seen.add(zid)
    if "type" in zone and zone["type"] not in TYPES:
        errors.append(f"{where}: type {zone['type']!r} must be one of {sorted(TYPES)}")
    if "lat" in zone and not (number(zone["lat"]) and LAT_RANGE[0] <= zone["lat"] <= LAT_RANGE[1]):
        errors.append(f"{where}: lat {zone['lat']} is outside Washington")
    if "lng" in zone and not (number(zone["lng"]) and LNG_RANGE[0] <= zone["lng"] <= LNG_RANGE[1]):
        errors.append(f"{where}: lng {zone['lng']} is outside Washington (should be negative, about -122)")
    if "speedLimitMph" in zone and not (whole(zone["speedLimitMph"]) and 5 <= zone["speedLimitMph"] <= 80):
        errors.append(f"{where}: speedLimitMph must be a whole number 5-80")
    if "headings" in zone:
        h = zone["headings"]
        if not (isinstance(h, list) and all(number(x) and 0 <= x < 360 for x in h)):
            errors.append(f"{where}: headings must be a list of directions 0-359 (0 = north, 90 = east); [] = all")
    if "bufferFt" in zone and not (number(zone["bufferFt"]) and 25 <= zone["bufferFt"] <= 500):
        errors.append(f"{where}: bufferFt must be a number 25-500 (leave it out for the default {DEFAULT_BUFFER_FT})")
    if "enforced" in zone and not isinstance(zone["enforced"], bool):
        errors.append(f"{where}: enforced must be true or false")
    for key in ("name", "source"):
        if key in zone and not (isinstance(zone[key], str) and zone[key].strip()):
            errors.append(f"{where}: {key} must be non-empty text")
    if "verifiedAt" in zone and parse_date(zone["verifiedAt"]) is None:
        errors.append(f"{where}: verifiedAt {zone['verifiedAt']!r} must be a date YYYY-MM-DD")
    if "schedule" in zone:
        errors += validate_schedule(where, zone["schedule"])
    return errors


def validate(data: object) -> list[str]:
    if not isinstance(data, dict) or not isinstance(data.get("zones"), list):
        return ['top level must be {"zones": [...]}']
    errors = [f"unknown top-level field '{k}'" for k in sorted(set(data) - {"zones"})]
    if not data["zones"]:
        errors.append("zones is empty; refusing to publish an empty list")
    seen: set[str] = set()
    for i, zone in enumerate(data["zones"]):
        errors += validate_zone(i, zone, seen)
    return errors


def to_v1_camera(zone: dict) -> dict | None:
    """The v1 camera for a valid zone, or None when old app builds can't represent it.

    Old builds have no schedules, so scheduled zones are left out (they would alert at all hours), as are types
    v1 doesn't know.
    """
    v1_type = V1_TYPES.get(zone["type"])
    if v1_type is None or "schedule" in zone:
        return None
    camera = {"id": zone["id"]}
    if "name" in zone:
        camera["note"] = zone["name"]
    camera.update(
        type=v1_type, lat=zone["lat"], lng=zone["lng"], speedLimitMph=zone["speedLimitMph"], headings=zone["headings"]
    )
    if zone.get("bufferFt", DEFAULT_BUFFER_FT) != DEFAULT_BUFFER_FT:
        camera["detectionRangeFt"] = zone["bufferFt"]
    return camera


def to_v1(zones: list[dict]) -> list[dict]:
    return [c for c in map(to_v1_camera, zones) if c is not None]


def build_site(data: dict, site: Path, version: int) -> tuple[Path, Path, int]:
    """Write v2/zones.json and v1/cameras.json under `site`. `data` must already be valid."""
    header = {
        "version": version,
        "generatedAt": datetime.fromtimestamp(version, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    v2 = site / "v2" / "zones.json"
    v1 = site / "v1" / "cameras.json"
    cameras = to_v1(data["zones"])
    for path, body in ((v2, {**header, "zones": data["zones"]}), (v1, {**header, "cameras": cameras})):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(body, indent=1) + "\n")
    return v2, v1, len(cameras)


def commit_time() -> int:
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%ct"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
        return int(out)
    except (subprocess.CalledProcessError, ValueError, FileNotFoundError):
        return int(datetime.now(timezone.utc).timestamp())


def load(path: Path) -> tuple[object, list[str]]:
    """Parse and validate a zones file. Returns (data, errors)."""
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        return None, [f"{path.name} is not valid JSON: line {e.lineno}, column {e.colno}: {e.msg}"]
    return data, validate(data)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    data, errors = load(SOURCE)
    if errors:
        print(f"{SOURCE.name} has problems:")
        for e in errors:
            print(f"  - {e}")
        return 1
    count = len(data["zones"])
    if "--check" in argv:
        print(f"OK: {count} zones")
        return 0
    version = commit_time()
    v2, v1, v1_count = build_site(data, SITE, version)
    print(f"Wrote {v2.relative_to(ROOT)}: version {version}, {count} zones")
    print(f"Wrote {v1.relative_to(ROOT)}: version {version}, {v1_count} cameras (derived)")
    if v1_count == 0:
        print("Warning: no zone can be shown by v1 app builds; v1/cameras.json is empty and they keep their last copy")
    return 0


if __name__ == "__main__":
    sys.exit(main())
