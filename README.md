# camcatch-data

Speed zones (speed cameras, school zones and other reduced-speed zones) for the
[CamCatch](https://nirvana-technologies-llc.github.io/camcatch-data/) iOS app.
The app downloads them at launch and at each drive start, and keeps the last good copy if the site is unreachable.

Published at:
- https://nirvana-technologies-llc.github.io/camcatch-data/v2/zones.json (current app builds)
- https://nirvana-technologies-llc.github.io/camcatch-data/v1/cameras.json (older app builds; generated, see below)

## Editing zones

1. Open [`zones.json`](zones.json) on github.com and click the pencil (Edit).
2. Change, add or remove a line (one zone per line), then **Commit changes**.
3. The **Validate and publish** action checks the file and publishes it (about a minute, plus up to 10 minutes of
   CDN caching). If the check fails, nothing is published and the action log says what's wrong.
4. Apps pick up the new list the next time they open or start a drive.

`zones.json` is the only file to edit. Unknown fields are rejected, so a typo fails the check instead of being
silently ignored.

### Zone fields

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Unique, 2-64 lowercase letters, digits and dashes, e.g. `bel-newport-way`. Never reuse or change an id. |
| `type` | yes | `speedCamera`, `schoolZone`, `parkZone`, `hospitalZone`, `workZone` or `reducedSpeed`. |
| `lat`, `lng` | yes | The point where the limit applies (the sign or the camera). Washington only; `lng` is negative, about -122. |
| `headings` | yes | Directions of travel the zone applies to, in degrees 0-359: 0 = northbound, 90 = eastbound, 180 = southbound, 270 = westbound. `[]` = all directions. Example for a zone that applies both ways on a north-south road: `[0, 180]`. |
| `speedLimitMph` | yes | Limit in the zone, whole number 5-80. |
| `bufferFt` | no | Location-error buffer around the point, 25-500 ft. Leave it out for the default (100 ft). |
| `name` | no | Spoken and shown in the app, e.g. `Newport Way` or `School zone · Somerset Elementary`. |
| `enforced` | no | `true` for camera-enforced zones (shown as a badge). |
| `schedule` | no | When the zone is active; see below. Without it the zone is always active. |
| `source` | no | Where the data came from (text, e.g. a URL). Kept in this repo only; not published. |
| `verifiedAt` | no | Date the zone was last checked, `YYYY-MM-DD`. Kept in this repo only; not published. |

Example line:

```json
{"id": "bel-newport-way", "type": "speedCamera", "name": "Newport Way", "lat": 47.570359, "lng": -122.150065, "headings": [], "speedLimitMph": 30, "enforced": true},
```

### Schedules

```json
"schedule": {
  "timeZone": "America/Los_Angeles",
  "windows": [{"days": [1, 2, 3, 4, 5], "start": "07:00", "end": "09:30"},
              {"days": [1, 2, 3, 4, 5], "start": "14:00", "end": "16:30"}],
  "validFrom": "2026-09-01", "validUntil": "2027-06-20"
}
```

| Field | Required | Meaning |
|---|---|---|
| `timeZone` | yes | IANA time zone name, normally `America/Los_Angeles`. |
| `windows` | yes | One or more times of the week when the zone is active. |
| `windows[].days` | yes | Weekdays, 1 = Monday ... 7 = Sunday, e.g. `[1, 2, 3, 4, 5]` for school days. For a window that runs past midnight, these are the days it **starts** on. |
| `windows[].start`, `windows[].end` | yes | 24-hour local time `HH:MM`. The window includes `start` and ends just before `end` (`[start, end)`). They must differ; an end before the start runs past midnight (e.g. `22:00`-`05:00`). A whole day is `"00:00"`-`"23:59"` (the final minute, 23:59-24:00, is not covered). |
| `validFrom`, `validUntil` | no | First and last day (`YYYY-MM-DD`, inclusive) the schedule applies, e.g. a school year or a construction period. |

In a single-line zone, write the schedule inline: `..., "speedLimitMph": 20, "schedule": {"timeZone": ...}}`.

## How v1 (cameras.json) is derived

Older app builds read `v1/cameras.json`. The build generates it from `zones.json` (there is no separate file to
edit):

- `speedCamera` becomes type `fixed`. `schoolZone` stays `schoolZone` only when `enforced` is `true`, because older
  builds show a v1 school zone as a "School zone camera"; other school zones are left out.
- `name` becomes `note`; `bufferFt` becomes `detectionRangeFt` (only when it isn't the default 100). In v1,
  `detectionRangeFt` means "how far before the point it starts measuring"; v2's buffer extends on both sides of the
  point. The defaults match at 100 ft, so carrying the value over is intended.
- `id`, `lat`, `lng`, `speedLimitMph` and `headings` are copied; `enforced`, `source` and `verifiedAt` are dropped.
- Zones with a `schedule`, and types v1 doesn't know (`parkZone`, `hospitalZone`, `workZone`, `reducedSpeed`),
  are left out: older builds can't tell when a zone is active and would alert at all hours.

`source` and `verifiedAt` are not published in either file. Both files carry the same `version` (the commit time,
so it always increases) and `generatedAt`.

## Checking locally (optional)

```sh
python3 scripts/build.py --check                 # validate zones.json
python3 -m unittest discover -s tests -v         # tests: every validation rule, v1 output
python3 scripts/build.py                         # write site/v2/zones.json and site/v1/cameras.json
```
