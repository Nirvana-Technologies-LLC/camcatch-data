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

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import available_timezones

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "zones.json"
SITE = ROOT / "site"

TYPES = {"schoolZone", "speedCamera", "parkZone", "hospitalZone", "workZone", "reducedSpeed"}
ALLOWED_KEYS = {
    "id", "type", "lat", "lng", "headings", "speedLimitMph", "bufferFt", "name", "enforced", "schedule",
    "source", "verifiedAt",
}
REQUIRED_KEYS = {"id", "type", "lat", "lng", "headings", "speedLimitMph"}
# Provenance fields stay in the data repo; the app doesn't use them, so they aren't published.
UNPUBLISHED_KEYS = {"source", "verifiedAt"}
# v1 field names that were renamed in v2, for a helpful error message.
LEGACY_HINTS = {"detectionRangeFt": "bufferFt", "note": "name"}
SCHEDULE_KEYS = {"timeZone", "windows", "validFrom", "validUntil"}
SCHEDULE_REQUIRED = {"timeZone", "windows"}
WINDOW_KEYS = {"days", "start", "end"}
DEFAULT_BUFFER_FT = 100
# Washington State bounding box (generous).
LAT_RANGE = (45.5, 49.1)
LNG_RANGE = (-124.9, -116.9)
ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{1,63}")
TIME_PATTERN = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# IANA names look like Area/Location[/Sublocation], e.g. America/Los_Angeles; UTC is also accepted.
TIME_ZONE_PATTERN = re.compile(r"UTC|[A-Z][A-Za-z_]+(/[A-Za-z0-9_+-]+){1,2}")

# v1 (cameras.json) compatibility: which v2 types old app builds can show, and as what.
V1_TYPES = {"speedCamera": "fixed", "schoolZone": "schoolZone"}

Zone = dict[str, Any]


class SourceError(ValueError):
    """A problem found while parsing, before validation (duplicate key, NaN)."""


def number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def matches(pattern: re.Pattern[str], value: object) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def parse_date(value: object) -> date | None:
    if not matches(DATE_PATTERN, value):
        return None
    try:
        return date.fromisoformat(value)  # type: ignore[arg-type]
    except ValueError:
        return None


@lru_cache(maxsize=1)
def known_time_zones() -> frozenset[str]:
    """IANA names from the tz database; empty when the machine has none (then only the pattern is checked)."""
    return frozenset(available_timezones())


def validate_schedule(where: str, schedule: object) -> list[str]:
    where = f"{where}: schedule"
    if not isinstance(schedule, dict):
        return [f'{where} must be an object like {{"timeZone": "America/Los_Angeles", "windows": [...]}}']
    errors: list[str] = []
    for key in sorted(set(schedule) - SCHEDULE_KEYS):
        errors.append(f"{where}: unknown field {key!r} (typo?)")
    for key in sorted(SCHEDULE_REQUIRED - set(schedule)):
        errors.append(f"{where}: missing {key!r}")

    if "timeZone" in schedule:
        tz = schedule["timeZone"]
        zones = known_time_zones()
        if not matches(TIME_ZONE_PATTERN, tz) or (zones and tz not in zones):
            errors.append(f"{where}: timeZone {tz!r} is not an IANA time zone (use e.g. \"America/Los_Angeles\")")

    if "windows" in schedule:
        windows = schedule["windows"]
        if not isinstance(windows, list) or not windows:
            errors.append(f"{where}: windows must be a non-empty list of {{days, start, end}}")
        else:
            for j, window in enumerate(windows):
                errors += validate_window(f"{where} window #{j + 1}", window)

    start, until = schedule.get("validFrom"), schedule.get("validUntil")
    start_date, until_date = parse_date(start), parse_date(until)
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
        errors.append(f"{where}: unknown field {key!r} (typo?)")
    for key in sorted(WINDOW_KEYS - set(window)):
        errors.append(f"{where}: missing {key!r}")
    if "days" in window:
        days = window["days"]
        if not (
            isinstance(days, list) and days and all(whole(d) and 1 <= d <= 7 for d in days)
            and len(set(days)) == len(days)
        ):
            errors.append(f"{where}: days must be a non-empty list of distinct weekdays 1-7 (1 = Monday, 7 = Sunday)")
    times_ok = True
    for key in ("start", "end"):
        if key in window and not matches(TIME_PATTERN, window[key]):
            times_ok = False
            errors.append(f"{where}: {key} {window[key]!r} must be a 24-hour time HH:MM, e.g. \"07:30\"")
    if times_ok and "start" in window and window["start"] == window.get("end"):
        errors.append(f"{where}: start and end are both {window['start']}; a window needs different times")
    return errors


def validate_zone(i: int, zone: object, seen: set[str]) -> list[str]:
    where = f"zone #{i + 1}"
    if not isinstance(zone, dict):
        return [f"{where}: must be an object"]
    errors: list[str] = []
    if isinstance(zone.get("id"), str):
        where = f"zone #{i + 1} ({zone['id']!r})"
    for key in sorted(set(zone) - ALLOWED_KEYS):
        hint = f"renamed to {LEGACY_HINTS[key]!r}" if key in LEGACY_HINTS else "typo?"
        errors.append(f"{where}: unknown field {key!r} ({hint})")
    for key in sorted(REQUIRED_KEYS - set(zone)):
        errors.append(f"{where}: missing {key!r}")

    if "id" in zone:
        zid = zone["id"]
        if not matches(ID_PATTERN, zid):
            errors.append(f"{where}: id must be 2-64 lowercase letters, digits and dashes, e.g. \"bel-newport-way\"")
        elif zid in seen:
            errors.append(f"{where}: duplicate id")
        else:
            seen.add(zid)
    if "type" in zone and not (isinstance(zone["type"], str) and zone["type"] in TYPES):
        errors.append(f"{where}: type {zone['type']!r} must be one of {sorted(TYPES)}")
    for key, (lo, hi), hint in (("lat", LAT_RANGE, ""), ("lng", LNG_RANGE, " (should be negative, about -122)")):
        if key not in zone:
            continue
        if not number(zone[key]):
            errors.append(f"{where}: {key} {zone[key]!r} must be a number")
        elif not lo <= zone[key] <= hi:
            errors.append(f"{where}: {key} {zone[key]!r} is outside Washington{hint}")
    if "speedLimitMph" in zone and not (whole(zone["speedLimitMph"]) and 5 <= zone["speedLimitMph"] <= 80):
        errors.append(f"{where}: speedLimitMph {zone['speedLimitMph']!r} must be a whole number 5-80")
    if "headings" in zone:
        h = zone["headings"]
        if not (isinstance(h, list) and all(number(x) and 0 <= x < 360 for x in h)):
            errors.append(f"{where}: headings must be a list of directions 0-359 (0 = north, 90 = east); [] = all")
    if "bufferFt" in zone and not (number(zone["bufferFt"]) and 25 <= zone["bufferFt"] <= 500):
        errors.append(
            f"{where}: bufferFt {zone['bufferFt']!r} must be a number 25-500 "
            f"(leave it out for the default {DEFAULT_BUFFER_FT})"
        )
    if "enforced" in zone and not isinstance(zone["enforced"], bool):
        errors.append(f"{where}: enforced {zone['enforced']!r} must be true or false")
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
    errors = [f"unknown top-level field {k!r}" for k in sorted(set(data) - {"zones"})]
    if not data["zones"]:
        errors.append("zones is empty; refusing to publish an empty list")
    seen: set[str] = set()
    for i, zone in enumerate(data["zones"]):
        errors += validate_zone(i, zone, seen)
    return errors


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            owner = dict(pairs).get("id")
            where = f" (in the object with id {owner!r})" if isinstance(owner, str) else ""
            raise SourceError(f"duplicate field {key!r}{where}; each field may appear only once")
        obj[key] = value
    return obj


def _reject_constant(name: str) -> Any:
    raise SourceError(f"{name} is not allowed; numbers must be finite")


def load(path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """Parse and validate a zones file. Returns (data, errors); data is None when it can't be parsed."""
    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text, object_pairs_hook=_reject_duplicate_keys, parse_constant=_reject_constant)
    except FileNotFoundError:
        return None, [f"{path.name} not found at {path}"]
    except UnicodeDecodeError as e:
        return None, [f"{path.name} is not UTF-8 text (byte {e.start})"]
    except json.JSONDecodeError as e:
        return None, [f"{path.name} is not valid JSON: line {e.lineno}, column {e.colno}: {e.msg}"]
    except SourceError as e:
        return None, [f"{path.name}: {e}"]
    errors = validate(data)
    return (data if not errors else None), errors


def to_v1_camera(zone: Zone) -> Zone | None:
    """The v1 camera for a valid zone, or None when old app builds can't represent it.

    Old builds have no schedules, so scheduled zones are left out (they would alert at all hours), as are types
    v1 doesn't know. Old builds show a v1 schoolZone as a school zone camera, so only enforced ones are kept.
    """
    v1_type = V1_TYPES.get(zone["type"])
    if v1_type is None or "schedule" in zone:
        return None
    if zone["type"] == "schoolZone" and zone.get("enforced") is not True:
        return None
    camera: Zone = {"id": zone["id"]}
    if "name" in zone:
        camera["note"] = zone["name"]
    camera.update(
        type=v1_type, lat=zone["lat"], lng=zone["lng"], speedLimitMph=zone["speedLimitMph"], headings=zone["headings"]
    )
    if zone.get("bufferFt", DEFAULT_BUFFER_FT) != DEFAULT_BUFFER_FT:
        camera["detectionRangeFt"] = zone["bufferFt"]
    return camera


def to_v1(zones: list[Zone]) -> list[Zone]:
    return [c for c in map(to_v1_camera, zones) if c is not None]


def to_v2(zones: list[Zone]) -> list[Zone]:
    return [{k: v for k, v in z.items() if k not in UNPUBLISHED_KEYS} for z in zones]


def _write_atomically(path: Path, body: dict[str, Any]) -> None:
    """Write via a temp file + rename. GitHub Pages needs world-readable files, so the published file is 0644 and
    its directory 0755 whatever the umask (mkstemp alone would leave the file 0600)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o755)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(body, indent=1) + "\n")
            os.fchmod(f.fileno(), 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def build_site(data: dict[str, Any], site: Path, version: int) -> tuple[Path, Path, int]:
    """Write v2/zones.json and v1/cameras.json under `site`. `data` must already be valid."""
    header = {
        "version": version,
        "generatedAt": datetime.fromtimestamp(version, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    cameras = to_v1(data["zones"])
    outputs = [
        (site / "v2" / "zones.json", {**header, "zones": to_v2(data["zones"])}),
        (site / "v1" / "cameras.json", {**header, "cameras": cameras}),
    ]
    for path, body in outputs:
        _write_atomically(path, body)
    return outputs[0][0], outputs[1][0], len(cameras)


def commit_time() -> int:
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%ct"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
        return int(out)
    except (subprocess.CalledProcessError, ValueError, FileNotFoundError):
        return int(datetime.now(timezone.utc).timestamp())


def _display(path: Path) -> str:
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate zones.json and build the published site.")
    parser.add_argument("--check", action="store_true", help="validate only; write nothing")
    args = parser.parse_args(argv)

    data, errors = load(SOURCE)
    if errors or data is None:
        print(f"{SOURCE.name} has problems:")
        for e in errors:
            print(f"  - {e}")
        return 1
    count = len(data["zones"])
    if args.check:
        print(f"OK: {count} zones")
        return 0
    version = commit_time()
    v2, v1, v1_count = build_site(data, SITE, version)
    print(f"Wrote {_display(v2)}: version {version}, {count} zones")
    print(f"Wrote {_display(v1)}: version {version}, {v1_count} cameras (derived)")
    if v1_count == 0:
        print("Warning: no zone can be shown by v1 app builds; v1/cameras.json is empty and they keep their last copy")
    return 0


if __name__ == "__main__":
    sys.exit(main())
