# camcatch-data

Camera locations for the [CamCatch](https://nirvana-technologies-llc.github.io/camcatch-data/) iOS app.
The app downloads them at launch and at each drive start, and keeps the last good copy if the site is unreachable.

Published at: https://nirvana-technologies-llc.github.io/camcatch-data/v1/cameras.json

## Editing cameras

1. Open [`cameras.json`](cameras.json) on github.com and click the pencil (Edit).
2. Change, add or remove a line (one camera per line), then **Commit changes**.
3. The **Validate and publish** action checks the file and publishes it (about a minute, plus up to 10 minutes of
   CDN caching). If the check fails, nothing is published and the action log says what's wrong.
4. Apps pick up the new list the next time they open or start a drive.

### Camera fields

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Unique, lowercase with dashes, e.g. `bel-newport-way`. Never reuse or change an id. |
| `note` | no | Name shown in the app, e.g. `Newport Way`. |
| `type` | yes | `fixed`, `schoolZone`, `redLight`, `averageSpeed` or `mobileZone`. |
| `lat`, `lng` | yes | Coordinates (Washington only; `lng` is negative, about -122). |
| `speedLimitMph` | no | Posted limit. Alert turns red above it. |
| `headings` | no | Directions of travel the camera tickets, in degrees: 0 = northbound, 90 = eastbound, 180 = southbound, 270 = westbound. `[]` = all directions. Example for a camera that tickets both ways on a north-south road: `[0, 180]`. |
| `ticketThresholdMph` | no | Tickets start at limit + this (shown as "Ticket at 41+"). |
| `detectionRangeFt` | no | How far before the camera it starts measuring (default 100). |
| `alertDistanceFt` | no | Override the alert distance (normally 30 s before the detection zone). |
| `active` | no | `false` hides the camera without deleting it. |

Check locally before committing (optional): `python3 scripts/build.py --check`
