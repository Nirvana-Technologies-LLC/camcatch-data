"""Tests for scripts/build.py. Run from the repo root: python3 -m unittest discover -s tests -v"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(ROOT / "scripts"))

import build  # noqa: E402

# Each bad_*.json fixture breaks exactly one rule; the single error must contain this text.
EXPECTED_ERRORS = {
    "bad_not_json": "is not valid JSON: line 2",
    "bad_top_level_list": 'top level must be {"zones": [...]}',
    "bad_top_level_unknown_field": "unknown top-level field 'version'",
    "bad_empty_zones": "zones is empty",
    "bad_zone_not_object": "zone #1: must be an object",
    "bad_unknown_field": "zone #1 (test-zone): unknown field 'speed' (typo?)",
    "bad_legacy_detection_range": "unknown field 'detectionRangeFt' (renamed to 'bufferFt')",
    "bad_legacy_note": "unknown field 'note' (renamed to 'name')",
    "bad_missing_speed_limit": "missing 'speedLimitMph'",
    "bad_missing_headings": "missing 'headings'",
    "bad_type_legacy_fixed": "type 'fixed' must be one of",
    "bad_type_unknown": "type 'redLight' must be one of",
    "bad_id_uppercase": "id must be 2-64 lowercase letters, digits and dashes",
    "bad_id_too_short": "id must be 2-64 lowercase letters, digits and dashes",
    "bad_duplicate_id": "zone #2 (test-zone): duplicate id",
    "bad_lat_outside_wa": "lat 40.7 is outside Washington",
    "bad_lng_positive": "lng 122.15 is outside Washington",
    "bad_speed_limit_too_high": "speedLimitMph must be a whole number 5-80",
    "bad_speed_limit_fraction": "speedLimitMph must be a whole number 5-80",
    "bad_heading_360": "headings must be a list of directions 0-359",
    "bad_heading_not_number": "headings must be a list of directions 0-359",
    "bad_buffer_too_small": "bufferFt must be a number 25-500",
    "bad_buffer_too_large": "bufferFt must be a number 25-500",
    "bad_enforced_not_bool": "enforced must be true or false",
    "bad_name_empty": "name must be non-empty text",
    "bad_source_not_text": "source must be non-empty text",
    "bad_verified_at_not_date": "verifiedAt 'last week' must be a date YYYY-MM-DD",
    "bad_schedule_not_object": "schedule must be an object",
    "bad_schedule_missing_time_zone": "schedule: missing 'timeZone'",
    "bad_schedule_missing_windows": "schedule: missing 'windows'",
    "bad_schedule_time_zone_not_iana": "timeZone 'Pacific Time' is not an IANA time zone",
    "bad_schedule_time_zone_unknown": "timeZone 'America/Atlantis' is not an IANA time zone",
    "bad_schedule_unknown_field": "schedule: unknown field 'holidays'",
    "bad_schedule_windows_empty": "windows must be a non-empty list",
    "bad_window_not_object": "schedule window #1 must be an object",
    "bad_window_unknown_field": "schedule window #1: unknown field 'label'",
    "bad_window_missing_end": "schedule window #1: missing 'end'",
    "bad_window_day_zero": "days must be a non-empty list of distinct weekdays 1-7",
    "bad_window_day_eight": "days must be a non-empty list of distinct weekdays 1-7",
    "bad_window_days_empty": "days must be a non-empty list of distinct weekdays 1-7",
    "bad_window_days_duplicate": "days must be a non-empty list of distinct weekdays 1-7",
    "bad_window_time_no_leading_zero": "start '7:00' must be a 24-hour time HH:MM",
    "bad_window_time_24": "end '24:00' must be a 24-hour time HH:MM",
    "bad_window_time_minutes": "start '12:60' must be a 24-hour time HH:MM",
    "bad_window_start_equals_end": "start and end are both 08:00",
    "bad_valid_from_not_date": "validFrom '09/01/2026' must be a date YYYY-MM-DD",
    "bad_valid_until_impossible_date": "validUntil '2027-02-30' must be a date YYYY-MM-DD",
    "bad_valid_from_after_until": "validFrom 2027-06-20 is after validUntil 2026-09-01",
}


def strip_header(published: dict) -> dict:
    return {k: v for k, v in published.items() if k not in ("version", "generatedAt")}


class NegativeFixtureTests(unittest.TestCase):
    def test_every_bad_fixture_has_an_expectation(self):
        on_disk = {p.stem for p in FIXTURES.glob("bad_*.json")}
        self.assertEqual(on_disk, set(EXPECTED_ERRORS))

    def test_each_bad_fixture_fails_with_one_clear_error(self):
        for name, expected in sorted(EXPECTED_ERRORS.items()):
            if name == "bad_schedule_time_zone_unknown" and not build.known_time_zones():
                continue  # needs a tz database to tell real zones from look-alikes
            with self.subTest(fixture=name):
                _, errors = build.load(FIXTURES / f"{name}.json")
                self.assertEqual(len(errors), 1, f"expected exactly one error, got {errors}")
                self.assertIn(expected, errors[0])


class ValidFileTests(unittest.TestCase):
    def test_repo_zones_json_is_valid(self):
        _, errors = build.load(build.SOURCE)
        self.assertEqual(errors, [])

    def test_all_types_and_optional_fields_are_accepted(self):
        data, errors = build.load(FIXTURES / "valid_all_types.json")
        self.assertEqual(errors, [])
        self.assertEqual({z["type"] for z in data["zones"]}, build.TYPES)

    def test_check_flag_validates_without_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = build.SITE
            build.SITE = Path(tmp)
            try:
                with redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(build.main(["--check"]), 0)
            finally:
                build.SITE = original
            self.assertTrue(out.getvalue().startswith("OK: "), out.getvalue())
            self.assertEqual(list(Path(tmp).iterdir()), [])


class V1DerivationTests(unittest.TestCase):
    def test_v1_output_equals_current_main_output(self):
        """site/v1/cameras.json built from zones.json matches what main published from cameras.json."""
        data, errors = build.load(build.SOURCE)
        self.assertEqual(errors, [])
        with tempfile.TemporaryDirectory() as tmp:
            _, v1_path, _ = build.build_site(data, Path(tmp), 1796691330)
            generated = json.loads(v1_path.read_text())
        expected = json.loads((FIXTURES / "v1_cameras_main.json").read_text())
        self.assertEqual(strip_header(generated), strip_header(expected))
        # Same key order too, so the file reads the same.
        self.assertEqual([list(c) for c in generated["cameras"]], [list(c) for c in expected["cameras"]])

    def test_v1_maps_types_buffers_and_skips_what_old_builds_cannot_show(self):
        data, _ = build.load(FIXTURES / "valid_all_types.json")
        cameras = {c["id"]: c for c in build.to_v1(data["zones"])}
        self.assertEqual(set(cameras), {"cam-default-buffer", "cam-explicit-default", "cam-wide-buffer", "school-always"})
        self.assertEqual(cameras["cam-default-buffer"], {
            "id": "cam-default-buffer", "note": "Camera", "type": "fixed", "lat": 47.57, "lng": -122.15,
            "speedLimitMph": 30, "headings": [0, 180],
        })
        self.assertNotIn("detectionRangeFt", cameras["cam-explicit-default"])
        self.assertEqual(cameras["cam-wide-buffer"]["detectionRangeFt"], 250)
        self.assertNotIn("note", cameras["cam-wide-buffer"])
        self.assertEqual(cameras["school-always"]["type"], "schoolZone")


class BuildSiteTests(unittest.TestCase):
    def test_writes_v2_and_v1_with_same_version(self):
        data, _ = build.load(build.SOURCE)
        with tempfile.TemporaryDirectory() as tmp:
            v2_path, v1_path, v1_count = build.build_site(data, Path(tmp), 1796691330)
            v2 = json.loads(v2_path.read_text())
            v1 = json.loads(v1_path.read_text())
        self.assertEqual(v2_path.relative_to(tmp).as_posix(), "v2/zones.json")
        self.assertEqual(v1_path.relative_to(tmp).as_posix(), "v1/cameras.json")
        self.assertEqual(v2, {"version": 1796691330, "generatedAt": "2026-12-08T00:55:30Z", "zones": data["zones"]})
        self.assertEqual((v1["version"], v1["generatedAt"]), (v2["version"], v2["generatedAt"]))
        self.assertEqual(v1_count, len(data["zones"]))


if __name__ == "__main__":
    unittest.main()
