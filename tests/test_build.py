"""Tests for scripts/build.py. Run from the repo root: python3 -m unittest discover -s tests -v

Only test_repo_zones_json_is_valid reads the real zones.json; everything else uses fixtures, so ordinary data
edits never break the tests.
"""
from __future__ import annotations

import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(ROOT / "scripts"))

import build  # noqa: E402

VERSION = 1796691330  # 2026-12-08T00:55:30Z
# Copy of zones.json when v2 was introduced: the 5 Bellevue cameras that main published as v1.
ZONES_MAIN = FIXTURES / "zones_main.json"

# Each bad_*.json fixture breaks exactly one rule; the single error must contain this text.
EXPECTED_ERRORS = {
    "bad_not_json": "is not valid JSON: line 2",
    "bad_duplicate_key": "duplicate field 'speedLimitMph' (in the object with id 'test-zone')",
    "bad_lat_nan": "NaN is not allowed; numbers must be finite",
    "bad_lng_infinity": "-Infinity is not allowed; numbers must be finite",
    "bad_top_level_list": 'top level must be {"zones": [...]}',
    "bad_top_level_unknown_field": "unknown top-level field 'version'",
    "bad_empty_zones": "zones is empty",
    "bad_zone_not_object": "zone #1: must be an object",
    "bad_unknown_field": "zone #1 ('test-zone'): unknown field 'speed' (typo?)",
    "bad_legacy_detection_range": "unknown field 'detectionRangeFt' (renamed to 'bufferFt')",
    "bad_legacy_note": "unknown field 'note' (renamed to 'name')",
    "bad_missing_id": "zone #1: missing 'id'",
    "bad_missing_type": "missing 'type'",
    "bad_missing_lat": "missing 'lat'",
    "bad_missing_lng": "missing 'lng'",
    "bad_missing_speed_limit": "missing 'speedLimitMph'",
    "bad_missing_headings": "missing 'headings'",
    "bad_type_legacy_fixed": "type 'fixed' must be one of",
    "bad_type_unknown": "type 'redLight' must be one of",
    "bad_type_list": "type ['speedCamera'] must be one of",
    "bad_type_object": "type {'name': 'speedCamera'} must be one of",
    "bad_id_uppercase": "id must be 2-64 lowercase letters, digits and dashes",
    "bad_id_too_short": "id must be 2-64 lowercase letters, digits and dashes",
    "bad_id_trailing_newline": "id must be 2-64 lowercase letters, digits and dashes",
    "bad_duplicate_id": "zone #2 ('test-zone'): duplicate id",
    "bad_lat_outside_wa": "lat 40.7 is outside Washington",
    "bad_lat_bool": "lat True must be a number",
    "bad_lat_overflow": "lat inf must be a number",
    "bad_lng_positive": "lng 122.15 is outside Washington",
    "bad_speed_limit_too_high": "speedLimitMph 100 must be a whole number 5-80",
    "bad_speed_limit_fraction": "speedLimitMph 30.5 must be a whole number 5-80",
    "bad_speed_limit_bool": "speedLimitMph True must be a whole number 5-80",
    "bad_heading_360": "headings must be a list of directions 0-359",
    "bad_heading_not_number": "headings must be a list of directions 0-359",
    "bad_headings_not_list": "headings must be a list of directions 0-359",
    "bad_buffer_too_small": "bufferFt 10 must be a number 25-500",
    "bad_buffer_too_large": "bufferFt 600 must be a number 25-500",
    "bad_enforced_not_bool": "enforced 'yes' must be true or false",
    "bad_name_empty": "name must be non-empty text",
    "bad_source_not_text": "source must be non-empty text",
    "bad_verified_at_not_date": "verifiedAt 'last week' must be a date YYYY-MM-DD",
    "bad_schedule_not_object": "schedule must be an object",
    "bad_schedule_missing_time_zone": "schedule: missing 'timeZone'",
    "bad_schedule_missing_windows": "schedule: missing 'windows'",
    "bad_schedule_time_zone_not_iana": "timeZone 'Pacific Time' is not an IANA time zone",
    "bad_schedule_time_zone_trailing_newline": "timeZone 'UTC\\n' is not an IANA time zone",
    "bad_schedule_unknown_field": "schedule: unknown field 'holidays'",
    "bad_schedule_windows_empty": "windows must be a non-empty list",
    "bad_window_not_object": "schedule window #1 must be an object",
    "bad_window_unknown_field": "schedule window #1: unknown field 'label'",
    "bad_window_missing_end": "schedule window #1: missing 'end'",
    "bad_window_day_zero": "days must be a non-empty list of distinct weekdays 1-7",
    "bad_window_day_eight": "days must be a non-empty list of distinct weekdays 1-7",
    "bad_window_days_empty": "days must be a non-empty list of distinct weekdays 1-7",
    "bad_window_days_duplicate": "days must be a non-empty list of distinct weekdays 1-7",
    "bad_window_days_bool": "days must be a non-empty list of distinct weekdays 1-7",
    "bad_window_time_no_leading_zero": "start '7:00' must be a 24-hour time HH:MM",
    "bad_window_time_trailing_newline": "start '07:00\\n' must be a 24-hour time HH:MM",
    "bad_window_time_24": "end '24:00' must be a 24-hour time HH:MM",
    "bad_window_time_minutes": "start '12:60' must be a 24-hour time HH:MM",
    "bad_window_start_equals_end": "start and end are both 08:00",
    "bad_valid_from_not_date": "validFrom '09/01/2026' must be a date YYYY-MM-DD",
    "bad_valid_from_trailing_newline": "validFrom '2026-09-01\\n' must be a date YYYY-MM-DD",
    "bad_valid_until_impossible_date": "validUntil '2027-02-30' must be a date YYYY-MM-DD",
    "bad_valid_from_after_until": "validFrom 2027-06-20 is after validUntil 2026-09-01",
}
# Needs a tz database to tell a real zone from a look-alike, so it has its own test.
UNKNOWN_TIME_ZONE = ("bad_schedule_time_zone_unknown", "timeZone 'America/Atlantis' is not an IANA time zone")


def strip_header(published: dict) -> dict:
    return {k: v for k, v in published.items() if k not in ("version", "generatedAt")}


def load_valid(path: Path) -> dict:
    data, errors = build.load(path)
    assert not errors and data is not None, errors
    return data


class NegativeFixtureTests(unittest.TestCase):
    def assert_one_error(self, name: str, expected: str) -> None:
        data, errors = build.load(FIXTURES / f"{name}.json")
        self.assertIsNone(data)
        self.assertEqual(len(errors), 1, f"expected exactly one error, got {errors}")
        self.assertIn(expected, errors[0])

    def test_every_bad_fixture_has_an_expectation(self):
        on_disk = {p.stem for p in FIXTURES.glob("bad_*.json")}
        self.assertEqual(on_disk, set(EXPECTED_ERRORS) | {UNKNOWN_TIME_ZONE[0]})

    def test_each_bad_fixture_fails_with_one_clear_error(self):
        for name, expected in sorted(EXPECTED_ERRORS.items()):
            with self.subTest(fixture=name):
                self.assert_one_error(name, expected)

    def test_unknown_time_zone_is_rejected(self):
        if not build.known_time_zones():
            self.skipTest("no tz database on this machine")
        self.assert_one_error(*UNKNOWN_TIME_ZONE)

    def test_missing_file_is_a_clean_error(self):
        data, errors = build.load(FIXTURES / "does_not_exist.json")
        self.assertIsNone(data)
        self.assertEqual(len(errors), 1)
        self.assertIn("does_not_exist.json not found", errors[0])

    def test_non_utf8_file_is_a_clean_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "zones.json"
            path.write_bytes(b'{"zones": ["\xff"]}')
            _, errors = build.load(path)
        self.assertEqual(errors, ["zones.json is not UTF-8 text (byte 12)"])


class ValidFileTests(unittest.TestCase):
    def test_repo_zones_json_is_valid(self):
        """The only test that reads the real zones.json."""
        _, errors = build.load(build.SOURCE)
        self.assertEqual(errors, [])

    def test_all_types_and_optional_fields_are_accepted(self):
        data = load_valid(FIXTURES / "valid_all_types.json")
        self.assertEqual({z["type"] for z in data["zones"]}, build.TYPES)


class V1DerivationTests(unittest.TestCase):
    def test_v1_output_equals_current_main_output(self):
        """v1/cameras.json built from the 5 cameras matches what main published from cameras.json."""
        data = load_valid(ZONES_MAIN)
        with tempfile.TemporaryDirectory() as tmp:
            _, v1_path, _ = build.build_site(data, Path(tmp), VERSION)
            generated = json.loads(v1_path.read_text(encoding="utf-8"))
        expected = json.loads((FIXTURES / "v1_cameras_main.json").read_text(encoding="utf-8"))
        self.assertEqual(strip_header(generated), strip_header(expected))
        # Same key order too, so the file reads the same.
        self.assertEqual([list(c) for c in generated["cameras"]], [list(c) for c in expected["cameras"]])

    def test_v1_maps_types_buffers_and_skips_what_old_builds_cannot_show(self):
        data = load_valid(FIXTURES / "valid_all_types.json")
        cameras = {c["id"]: c for c in build.to_v1(data["zones"])}
        # Left out: unenforced school zone (old builds call it a camera), scheduled zones, types v1 doesn't know.
        self.assertEqual(set(cameras), {"cam-default-buffer", "cam-explicit-default", "cam-wide-buffer", "school-camera"})
        self.assertEqual(cameras["cam-default-buffer"], {
            "id": "cam-default-buffer", "note": "Camera", "type": "fixed", "lat": 47.57, "lng": -122.15,
            "speedLimitMph": 30, "headings": [0, 180],
        })
        self.assertNotIn("detectionRangeFt", cameras["cam-explicit-default"])
        self.assertEqual(cameras["cam-wide-buffer"]["detectionRangeFt"], 250)
        self.assertNotIn("note", cameras["cam-wide-buffer"])
        self.assertEqual(cameras["school-camera"]["type"], "schoolZone")


class BuildSiteTests(unittest.TestCase):
    def test_writes_v2_and_v1_with_same_version(self):
        data = load_valid(ZONES_MAIN)
        with tempfile.TemporaryDirectory() as tmp:
            v2_path, v1_path, v1_count = build.build_site(data, Path(tmp), VERSION)
            v2 = json.loads(v2_path.read_text(encoding="utf-8"))
            v1 = json.loads(v1_path.read_text(encoding="utf-8"))
            leftovers = [p.name for p in Path(tmp).rglob("*.tmp")]
        self.assertEqual(v2_path.relative_to(tmp).as_posix(), "v2/zones.json")
        self.assertEqual(v1_path.relative_to(tmp).as_posix(), "v1/cameras.json")
        self.assertEqual(v2, {"version": VERSION, "generatedAt": "2026-12-08T00:55:30Z", "zones": data["zones"]})
        self.assertEqual((v1["version"], v1["generatedAt"]), (v2["version"], v2["generatedAt"]))
        self.assertEqual(v1_count, 5)
        self.assertEqual(leftovers, [])

    def test_published_files_are_world_readable(self):
        """GitHub Pages rejects files others can't read (deployment_perms_error); mkstemp alone makes them 0600."""
        data = load_valid(ZONES_MAIN)
        old_umask = os.umask(0o077)  # strictest likely umask: nothing for group/others by default
        try:
            with tempfile.TemporaryDirectory() as tmp:
                v2_path, v1_path, _ = build.build_site(data, Path(tmp) / "site", VERSION)
                for path in (v2_path, v1_path):
                    mode = path.stat().st_mode
                    with self.subTest(path=path.name):
                        self.assertEqual(stat.S_IMODE(mode), 0o644)
                        self.assertTrue(mode & stat.S_IRGRP and mode & stat.S_IROTH)
                    with self.subTest(directory=path.parent.name):
                        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o755)
        finally:
            os.umask(old_umask)

    def test_v2_output_omits_provenance_fields(self):
        data = load_valid(FIXTURES / "valid_all_types.json")
        source_zone = next(z for z in data["zones"] if z["id"] == "cam-default-buffer")
        self.assertIn("source", source_zone)
        self.assertIn("verifiedAt", source_zone)
        with tempfile.TemporaryDirectory() as tmp:
            v2_path, _, _ = build.build_site(data, Path(tmp), VERSION)
            zones = json.loads(v2_path.read_text(encoding="utf-8"))["zones"]
        self.assertEqual(len(zones), len(data["zones"]))
        for zone in zones:
            self.assertFalse({"source", "verifiedAt"} & set(zone), zone["id"])
        published = next(z for z in zones if z["id"] == "cam-default-buffer")
        self.assertEqual(published, {k: v for k, v in source_zone.items() if k not in ("source", "verifiedAt")})


class MainTests(unittest.TestCase):
    def run_main(self, source: Path, argv: list[str]) -> tuple[int, str, Path]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        site = Path(tmp.name)
        with mock.patch.object(build, "SOURCE", source), mock.patch.object(build, "SITE", site), \
                mock.patch.object(build, "commit_time", return_value=VERSION), redirect_stdout(io.StringIO()) as out:
            code = build.main(argv)
        return code, out.getvalue(), site

    def test_check_flag_validates_without_writing(self):
        code, out, site = self.run_main(ZONES_MAIN, ["--check"])
        self.assertEqual((code, out), (0, "OK: 5 zones\n"))
        self.assertEqual(list(site.iterdir()), [])

    def test_build_writes_both_files(self):
        code, out, site = self.run_main(ZONES_MAIN, [])
        self.assertEqual(code, 0)
        self.assertIn("5 zones", out)
        self.assertIn("5 cameras (derived)", out)
        self.assertNotIn("Warning", out)
        self.assertEqual(json.loads((site / "v2" / "zones.json").read_text(encoding="utf-8"))["version"], VERSION)
        self.assertEqual(len(json.loads((site / "v1" / "cameras.json").read_text(encoding="utf-8"))["cameras"]), 5)

    def test_build_warns_when_v1_is_empty(self):
        code, out, site = self.run_main(FIXTURES / "valid_no_v1.json", [])
        self.assertEqual(code, 0)
        self.assertIn("0 cameras (derived)", out)
        self.assertIn("Warning: no zone can be shown by v1 app builds", out)
        self.assertEqual(json.loads((site / "v1" / "cameras.json").read_text(encoding="utf-8"))["cameras"], [])

    def test_invalid_source_fails_and_writes_nothing(self):
        code, out, site = self.run_main(FIXTURES / "bad_type_unknown.json", [])
        self.assertEqual(code, 1)
        self.assertIn("has problems", out)
        self.assertEqual(list(site.iterdir()), [])

    def test_unknown_argument_is_rejected(self):
        with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit) as exit_:
            build.main(["--chek"])
        self.assertEqual(exit_.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
