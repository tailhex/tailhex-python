# tailhex: Python client and command line for the Tailhex API

`tailhex` is the Python client and command line for the [Tailhex API](https://tailhex.com/api/): live aircraft positions as JSON in the ADS-B Exchange v2-compatible format, with FAA registry data (tail number, make and model, year) for US-registered aircraft, plus each aircraft's daily tracks and flight lists.

- A library: one `Client` with a method per API route, typed results, the plan's limits on every answer, retries that honor `Retry-After`, one exception per documented error.
- A command line: `tailhex near 40.6413 -73.7781` prints the aircraft around New York JFK as a table; `tailhex trace a33eb5 2026-12-10` prints a day's track; `--json` prints the API's own answer for scripts.
- Python 3.9 or later, standard library only (no dependencies), typed (`py.typed`). No telemetry: the client sends only the requests you ask for.

```bash
pip install tailhex
```

Or run the command without installing it: `pipx run tailhex ...` or `uvx tailhex ...`.

`tailhex --version` prints `tailhex-python 0.1.0 (Tailhex API client)`. If it prints something else, or an error, another program named `tailhex` comes first in your `PATH`: an unrelated tool named tailhex exists in some Linux distributions. Run this package as `python -m tailhex ...` (the same command, every option and exit code included), or install it with `pipx install tailhex` and call it by its full path (`~/.local/bin/tailhex` by default).

## Quickstart (60 seconds)

1. Request a Free key at [tailhex.com/api/#key](https://tailhex.com/api/#key). It takes an email address; the key (it starts with `th_`) is created when you open the emailed link.
2. Save it, then ask for the aircraft around an airport:

```console
$ tailhex login
Tailhex API key (input hidden):
Key saved in /home/you/.config/tailhex/config.json (readable by you only).
Plan        free
Limits      20 requests/minute, 200,000 requests/month
Used        3 this month (0.0%), 199,997 left

$ tailhex near 40.6413 -73.7781
3 aircraft within 25 nm of 40.6413, -73.7781 · data 2026-12-12 23:22:24 UTC
HEX     CALLSIGN  REG     TYPE  ALT_FT  GS_KT  TRK  DIST_NM  DIR  SEEN_S
add376  JBU182    N990JL  A321       0    134  211      1.4   66      33
a1ecfd  RPA5798   N223JQ  E75L    1675    173  192      2.4  198       0
a33eb5  AAL2557   N308TB  B38M    2850    264  118      5.7  174     0.3
plan free · 4 of 200,000 requests used this month
```

3. The same from Python:

```python
from tailhex import Client

client = Client()  # the key from TAILHEX_API_KEY, or Client(api_key="th_...")

# Every aircraft within 10 nautical miles of Los Angeles LAX, right now
for a in client.near(33.9416, -118.4085, 10):
    print(a.callsign, a.registration, a.icao_type, a.altitude, a.distance_nm)

print(client.limits)  # plan and usage this month, from the X-Tailhex-* headers
```

Keep the key out of your code and out of git: an environment variable, a secret store, or the file `tailhex login` writes.

## Command line

```text
tailhex <command> [arguments] [options]
```

| Command | Route | What it prints |
| --- | --- | --- |
| `near LAT LON [--radius NM]` | `/lat/{lat}/lon/{lon}/dist/{nm}` | every aircraft within the radius (default 25 nm), nearest first |
| `closest LAT LON [--radius NM]` | `/closest/{lat}/{lon}/{nm}` | only the aircraft closest to the point |
| `hex HEX...` | `/hex/{hex},...` | aircraft by ICAO hex address; an aircraft not seen now comes with its last known position from the last 48 hours |
| `callsign CALLSIGN...` | `/callsign/{callsign},...` | aircraft by callsign as broadcast |
| `reg REG...` (or `registration`) | `/registration/{reg},...` | aircraft by registration, e.g. a tail number (N-number) |
| `squawk CODE...` (or `sqk`) | `/sqk/{squawk},...` | aircraft squawking a code: 7700 emergency, 7600 radio failure, 7500 hijack |
| `type TYPE...` | `/type/{type},...` | aircraft of an ICAO type designator, e.g. B738, B38M, C172 |
| `mil` | `/mil` | aircraft flagged as military |
| `ladd` | `/ladd` | aircraft on the FAA LADD program (needs the LADD/PIA add-on) |
| `pia` | `/pia` | aircraft on the FAA PIA program (needs the LADD/PIA add-on) |
| `trace HEX` | `/trace/hex/{hex}` | the UTC days with a recorded track for one aircraft (tracks go back to January 1, 2024) |
| `trace HEX DATE` | `/trace/hex/{hex}/{date}` | that day's track: a compact table, or `--csv` / `--geojson` |
| `flights hex HEX [--from D --to D]` | `/flights/hex/{hex}` | one aircraft's flights, newest first: at most 31 days per request (default: the last 7 days with a flight list) |
| `flights reg REG [--from D --to D]` | `/flights/registration/{reg}` | the same by registration |
| `flights callsign CALLSIGN [--days N]` | `/flights/callsign/{callsign}` | a callsign's flights over the last 1 to 14 days (default 7), with its usual routes |
| `flights airport CODE [--type departures\|arrivals] [--date D]` | `/flights/airport/{code}` | an airport's departures (default) or arrivals for one UTC day (default: the last day with a flight list); ICAO or IATA code |
| `login` | one request, to check the key | saves your key in a file only you can read |
| `logout` | none | removes the saved key from this computer |
| `whoami` | one request | where the key comes from, its plan and limits |
| `usage` | one request | requests used this month against the plan |

Lookups take up to 100 values, sent in one request: `tailhex callsign JBU182 AAL2557 RPA5798`. Coordinates are decimal degrees, negative west. `tailhex <command> --help` shows each command's options and examples.

Every data command (`near` to `pia`) takes:

| Option | Meaning |
| --- | --- |
| `--json` | print the API's JSON answer as is, on one line (with `--watch`, one line per refresh) |
| `--limit N` | table rows to show (default 50, `0` for all); `--json` is never cut |
| `--wide` | more columns: latitude, longitude, year, description, registered owner, source |
| `--watch SECONDS` | refresh every SECONDS (at least 1); each refresh is one request. Ctrl-C stops |
| `--count N` | with `--watch`: stop after N refreshes |
| `--timeout SECONDS` | seconds to wait for each answer (default 30) |
| `--retries N` | retries after a 429 rate limit, a 503, a 5xx or a network error (default 3) |

History commands (`trace`, `flights`) take `--json`, `--limit`, `--wide`, `--timeout` and `--retries`; `trace HEX DATE` also takes `--csv` or `--geojson`. They have no `--watch`. See [History](#history) below.

### Output

A table for people, one row per aircraft. Columns that are empty for every row are left out (except with `--wide`). Units: feet, knots, degrees, nautical miles, seconds.

```console
$ tailhex closest 33.9416 -118.4085 --wide
1 aircraft closest to 33.9416, -118.4085 within 25 nm · data 2026-12-12 23:22:50 UTC
HEX     CALLSIGN  REG     TYPE  ALT_FT  GS_KT  TRK  SQK   DIST_NM  DIR    LAT      LON  YEAR  DESC         OWNER                      SRC        SEEN_S
a8b7c6  N123TH    N123TH  C172    3500     98   45  1200      3.2   80  33.95  -118.35  2004  CESSNA 172S  EXAMPLE FLIGHT SCHOOL LLC  adsb_icao     0.4
plan free · 1,234 of 200,000 requests used this month

$ tailhex mil
2 aircraft flagged as military · data 2026-12-12 23:22:40 UTC
HEX     CALLSIGN  TYPE  ALT_FT  GS_KT  TRK  SQK   SEEN_S  FLAGS
ae1234  RCH401    C17   ground     12   90           1.2  mil
ae5678  TOPCAT1   K35R   24000    410  271  7700     0.1  mil,general

$ tailhex squawk 7700
no aircraft for squawk 7700 · data 2026-12-12 23:22:30 UTC
plan free · 1,234 of 200,000 requests used this month
```

`OWNER` (the FAA registered owner) is filled on the Operator plan only, for organizations only. `FLAGS` lists `mil`, `ladd`, `pia` and any emergency the aircraft declares. (The rows above come from the test fixtures, not from live traffic.)

With `--json`, stdout is exactly the API's answer:

```console
$ tailhex reg N990JL --json | jq -c '{n: .total, first: (.ac[0] | {hex, r, t, alt_baro})}'
{"n":1,"first":{"hex":"add376","r":"N990JL","t":"A321","alt_baro":0}}
```

`whoami` and `usage` read the `X-Tailhex-*` headers of one request that matches no aircraft (it counts as one request):

```console
$ tailhex whoami
Key from    TAILHEX_API_KEY
Plan        free
Limits      20 requests/minute, 200,000 requests/month
Used        1,234 this month (0.6%), 198,766 left

$ tailhex usage --json
{"plan":"free","limit_per_min":20,"quota_month":200000,"used_month":1234,"remaining_month":198766,"used_percent":0.62}
```

### The key

The command uses `TAILHEX_API_KEY` when it is set, else the key saved by `tailhex login`. `login` reads the key from a hidden prompt, or from standard input with `--stdin` (for a password manager: `op read op://Private/Tailhex/key | tailhex login --stdin`). It never takes the key as an argument, so the key stays out of your shell history, and it never prints the key back. It checks the key with one request before saving it (`--no-verify` skips the check).

The file is `~/.config/tailhex/config.json` (`$XDG_CONFIG_HOME/tailhex/` if set, `%APPDATA%\tailhex\` on Windows, or the folder in `TAILHEX_CONFIG_DIR`), created with mode 0600 in a 0700 folder. The command warns if the file is readable by other users. `tailhex logout` removes the key from it; to replace the key itself, sign in at [tailhex.com/account/](https://tailhex.com/account/).

### Exit codes

Scripts can rely on these:

| Code | Meaning |
| --- | --- |
| 0 | success, including an empty result |
| 1 | any other error: a 5xx after the retries, an unknown route (404), an unexpected answer |
| 2 | wrong usage: bad arguments, a value the API refused (HTTP 400, including a date before the history starts), or no data for that value (HTTP 404 `no-data`: an unknown airport, a date without a flight list) |
| 3 | no answer: network, DNS, TLS or timeout, after the retries |
| 4 | no API key, or the API refused it (HTTP 401) |
| 5 | a plan limit: radius above the plan (403), LADD/PIA add-on needed (403), history older than the plan reaches (403), monthly quota or the Free plan's daily history cap used up (429) |
| 6 | try again later: per-minute rate limit (429) or API busy (503), after the retries |
| 130 | interrupted (Ctrl-C) |

Errors go to stderr: a message, what to do, and the link to the matching section of [the error docs](https://tailhex.com/docs/errors/). With `--json`, stderr is one JSON object:

```console
$ tailhex near 40.6413 -73.7781 --radius 400 --json
{"error":{"type":"RadiusError","message":"radius above your plan (HTTP 403): ...","exit_code":5,"status":403,"hint":"your plan allows up to 250 nm: use --radius 250 or less. Plans: https://tailhex.com/api/#plans","docs":"https://tailhex.com/docs/errors/#403-radius","details":{"max_radius_nm":250,"plans":"https://tailhex.com/api/#plans"}}}
```

In `--watch`, a temporary failure (429, 503, 5xx, network) is printed and the next refresh tries again; any other error ends the command with its exit code.

## History

Two kinds of history, both under the same key:

- **Tracks**: the positions recorded for one aircraft on one UTC day. They go back to **January 1, 2024**. A day without a track is an empty answer, not an error.
- **Flight lists**: observed flights (recognized from the tracks, not airline schedules) with the airports where they started and ended, by aircraft, callsign or airport. They start on **December 12, 2026** and grow by one day each night.

Dates are UTC days written `YYYY-MM-DD`, never in the future and never before 2024-01-01. Every time in an answer is milliseconds since the epoch.

What counts: only a successful answer (200) counts as a request against the monthly quota; an empty track or an empty flight list is a successful answer. A 400 for an invalid value and a 403 cost nothing. A 404, a 503 and a request for more than 31 days take a slot of the per-minute limit but are not counted in the monthly quota.

On the Free plan, history requests also have a daily cap: 1,000 history requests per UTC day for a key, shared by the Free keys of one IP address. Over it the answer is 429 `history-daily-cap` until 00:00 UTC (exit code 5), which is not counted in the monthly quota; `scope` in the body says which count ran out (`key` or `ip`), `resets` when it starts again, and the `Retry-After` header gives the seconds. The client does not retry it. A plan that reaches back a limited number of days answers 403 (`tracks-depth`, `flights-depth`) for older dates, with `max_days` and `requested_days` in the body; the list of days of `trace HEX` is never refused: it is cut to the plan, and the command says how many older days were left out.

The output below comes from the test fixtures: the values are synthetic, the shapes are real.

```console
$ tailhex trace a33eb5
a33eb5: 5 days with a track, 2024-01-01 to 2026-12-10 · history since 2024-01-01
2024-01-01  2024-01-02  2025-06-15  2026-12-09  2026-12-10
plan free · 1,234 of 200,000 requests used this month

$ tailhex trace a33eb5 2026-12-10 --limit 5
a33eb5 N308TB B38M BOEING 737-8 (2023) · 2026-12-10 · 8 points in 2 legs, 13:02:00-18:05:15 UTC
TIME_UTC      LAT       LON  ALT_FT  GS_KT  TRK  VS_FPM  CALLSIGN  SQK   NOTE
13:02:00  40.6413  -73.7781  ground     12  310          AAL2557   3341
14:20:45   41.602  -84.9917   35000    455  279                          stale
15:11:40  41.9786  -87.9048  ground     22  270
17:40:00   41.979   -87.902  ground      8   90          AAL1180         new leg
18:05:15  41.7012  -86.8811   19000    403  102    1600
showing 5 of 8 points, spread over the day (first, last and leg starts kept): --limit 0 for all, --csv or --geojson to export
plan free · 1,234 of 200,000 requests used this month
```

The track table shows at most `--limit` points (default 50) spread over the day; the first point, the last and the first point of each leg are always among them. A new leg starts at each point the API marks with `new_leg`. `NOTE` marks the start of a new leg, stale positions and declared emergencies. `--wide` adds geometric altitude, indicated airspeed, roll, category and source.

`--csv` writes one row per point, with the API's field names as columns and `time_utc` (ISO 8601) first:

```console
$ tailhex trace a33eb5 2026-12-10 --csv | head -3
time_utc,now,lat,lon,alt_baro,alt_geom,gs,track,baro_rate,geom_rate,ias,roll,flight,squawk,category,emergency,type,stale,new_leg
2026-12-10T13:02:00.000Z,1796907720000,40.6413,-73.7781,ground,,12.0,310.0,,,,,AAL2557,3341,A3,,adsb_icao,false,false
2026-12-10T13:09:30.000Z,1796908170000,40.6672,-73.8304,1800,1925,165.2,312.4,2304,,162,-1.4,AAL2557,,,,adsb_icao,false,false
```

`--geojson` writes a GeoJSON FeatureCollection (RFC 7946) with one Feature per leg: a LineString of `[longitude, latitude]` positions (cut into a MultiLineString where it crosses the antimeridian), with `hex`, `registration`, `type`, `date`, `leg`, `points`, `callsigns`, `start` and `end` as properties. Altitudes and speeds are in `--csv` and `--json`, not in the GeoJSON.

```console
$ tailhex flights reg N308TB
2 flights for registration N308TB · covers 2026-12-12 to 2026-12-13 · 234 min, 3 airports
DATE        CALLSIGN  REG     TYPE  FROM  TO   FIRST_UTC  LAST_UTC  MIN
2026-12-12  AAL1180   N308TB  B38M  ORD   DEN  17:38      19:18     101
2026-12-12  AAL2557   N308TB  B38M  JFK   ORD  13:01      15:14     133
no flight list for: 2026-12-13
plan free · 1,234 of 200,000 requests used this month

$ tailhex flights callsign B6182
1 flight for callsign JBU182 (asked B6182), last 7 days · covers 2026-12-07 to 2026-12-13
DATE        CALLSIGN  REG     TYPE  FROM  TO   FIRST_UTC  LAST_UTC  MIN
2026-12-12  JBU182    N990JL  A321  JFK   FLL  22:12      23:58     106
no flight list for: 2026-12-07, 2026-12-08, 2026-12-09, 2026-12-10, 2026-12-11 and 1 more
usual routes: JFK-FLL (1, last 2026-12-12)
plan free · 1,234 of 200,000 requests used this month

$ tailhex flights airport KJFK --type arrivals --date 2026-12-12
2 flights arriving at JFK (John F Kennedy International Airport) on 2026-12-12
DATE        CALLSIGN  REG     TYPE  FROM  TO   FIRST_UTC  LAST_UTC  MIN
2026-12-12  RPA5798   N223JQ  E75L  PHL   JFK  10:58      12:03      65
2026-12-12                                JFK  11:40      12:31      51
plan free · 1,234 of 200,000 requests used this month
```

How the windows work:

- `flights hex` and `flights reg`: `--from` and `--to` are both included, at most 31 days. Only `--to`: the 7 days ending there; only `--from`: 7 days from there; neither: the last 7 days with a flight list. Newest flight first; the API lists the newest 500 and the first line gives the count of them all.
- `flights callsign`: the last `--days` days (1 to 14, default 7). An airline's IATA flight number (`B6182`) is also tried in its ICAO form (`JBU182`); when nothing matches, the forms tried are listed. `usual routes` are up to 5 routes, most flown first, with how many times and the last day.
- `flights airport`: one UTC day, every flight of that day in time order.

`FROM` and `TO` are the IATA code when there is one, else the ICAO code; empty when that end of the flight was not seen. `FIRST_UTC` and `LAST_UTC` are when the flight was first and last seen. `--wide` adds the hex, the airport names and how each airport was recognized: `ground` (seen on the ground there), `low` (low near the field) or `approach`. "covers" is the window the answer covers, and "no flight list for" lists the days inside it that have no flight list.

Errors specific to history (the API's `help` link is shown with each):

| Answer | `code` | Exit code | What to do |
| --- | --- | --- | --- |
| 400 | `history-start` | 2 | ask for a date from `history_since` (2024-01-01) on |
| 400 | (none) | 2 | fix the hex (6 hex digits), the date (not in the future), `--days` (1 to 14), `--type` or the window (`--to` not before `--from`, at most 31 days) |
| 403 | `tracks-depth`, `flights-depth` | 5 | a date within `max_days` of today (UTC), or the plan in `upgrade_to` |
| 404 | `no-data` | 2 | a date between `available.from` and `available.to`, or a known airport code |
| 429 | `history-daily-cap` | 5 | wait until `resets` (00:00 UTC); paid plans have no daily history cap |
| 503 | `history-unavailable` | 6 | try again shortly, waiting longer each time (for example 10, 30, then 60 seconds) |

## Library

```python
from tailhex import Client

client = Client(user_agent="fleet-board/1.0")  # name your app; it goes before tailhex-python/<version>
```

| Method | Route | Returns |
| --- | --- | --- |
| `near(lat, lon, radius_nm)` | `/lat/{lat}/lon/{lon}/dist/{nm}` | `AircraftList`, each aircraft with `distance_nm` and `bearing` from the point |
| `point(lat, lon, radius_nm)` | `/point/{lat}/{lon}/{nm}` | the same answer as `near()` |
| `closest(lat, lon, radius_nm)` | `/closest/{lat}/{lon}/{nm}` | `AircraftList` with at most one aircraft: `.first` |
| `by_hex(*hexes)` | `/hex/{hex},...` | `AircraftList`; last known position within 48 hours for an aircraft not seen now |
| `by_icao(*hexes)` | `/icao/{hex},...` | `AircraftList` |
| `by_callsign(*callsigns)` | `/callsign/{callsign},...` | `AircraftList` |
| `by_registration(*registrations)` | `/registration/{reg},...` | `AircraftList` |
| `by_squawk(*codes)` | `/sqk/{squawk},...` | `AircraftList`; codes as `7700` or `"7700"` |
| `by_type(*designators)` | `/type/{type},...` | `AircraftList` |
| `military()` | `/mil` | `AircraftList` |
| `ladd()`, `pia()` | `/ladd`, `/pia` | `AircraftList` (LADD/PIA add-on, else `AddonRequiredError`) |
| `trace_days(hex)` | `/trace/hex/{hex}` | `TraceDays`: `dates` (oldest first), `history_since`, `max_days`, `older_dates` |
| `trace(hex, day)` | `/trace/hex/{hex}/{date}` | `Track`: the day's `points` (`TrackPoint`), `legs()`; empty for a day without a track |
| `flights_by_hex(hex, start=None, end=None)` | `/flights/hex/{hex}?from=&to=` | `FlightList` with `hex`, `registration`, `coverage`, `summary`; `start` and `end` both included, at most 31 days |
| `flights_by_registration(reg, start=None, end=None)` | `/flights/registration/{reg}?from=&to=` | the same, by registration |
| `flights_by_callsign(callsign, days=None)` | `/flights/callsign/{callsign}?days=` | `FlightList` with `callsign`, `days`, `coverage`, `usual`, `tried`; `days` is 1 to 14 |
| `flights_at_airport(code, direction=None, day=None)` | `/flights/airport/{code}?type=&date=` | `FlightList` with `airport`, `direction`, `date`; `direction` is `"departures"` or `"arrivals"` |
| `usage()` | `/icao/000000` (matches nothing) | `Limits`: plan and usage, for one request |
| `get(path)` | any path under the base URL | `Response`: parsed JSON, headers and limits, for routes this version does not wrap |

Lookups accept several values, a list, or a comma-separated string: `by_hex("a33eb5", "add376")`, `by_hex(["a33eb5", "add376"])`. One request carries up to 100 values; with more, the client sends one request per 100 (each counts against your quota) and merges the answers. Values are checked before anything is sent: a malformed hex, squawk or type raises `ValueError` without spending a request.

```python
answer = client.by_registration("N990JL")
plane = answer.first
if plane:
    print(plane.hex, plane.callsign, plane.icao_type, plane.description, plane.year)
    print(plane.altitude, plane.ground_speed, plane.track, plane.on_ground)
    print(plane.get("nav_qnh"))  # any field the API sent, by its API name
print(answer.now_datetime, answer.limits.plan if answer.limits else None)
```

`AircraftList` iterates over `Aircraft`, has `len()`, indexing and `.first`, and keeps the answer's `msg`, `now`, `total`, `ctime`, `ptime` (times in milliseconds), `limits` and `raw` (the JSON as received). `Aircraft` has readable names for the common fields: `hex`, `callsign` (`flight` without padding), `registration` (`r`), `icao_type` (`t`), `description` (`desc`), `year`, `owner` (`ownOp`), `lat`, `lon`, `altitude` (`alt_baro`: feet or `"ground"`), `geom_altitude`, `ground_speed` (`gs`, knots), `track`, `vertical_rate`, `squawk`, `emergency`, `category`, `source` (`type`), `db_flags` with `military`, `interesting`, `ladd` and `pia`, `seen`, `seen_pos`, `distance_nm` (`dst`) and `bearing` (`dir`). `raw` holds the whole record.

`client.limits` (and `.limits` on every result and on every API error) is the key's state from the response headers: `plan` (`X-Tailhex-Plan`: `free`, `solo`, `crew` or `operator`), `limit_per_min`, `quota_month`, `used_month`, `remaining_month` and `used_fraction`. The ids the plans had before they were renamed (`starter`, `pro`, `production`) are mapped to the current ones.

History results:

```python
from datetime import date

days = client.trace_days("a33eb5")
track = client.trace("a33eb5", days.last or date(2026, 12, 10))  # a date, a datetime (taken in UTC) or "YYYY-MM-DD"
for leg in track.legs():
    print(leg[0].time, leg[-1].time, len(leg), "points")
for p in track:
    print(p.time, p.lat, p.lon, p.altitude, p.ground_speed, p.vertical_rate, p.new_leg, p.stale)

flights = client.flights_by_registration("N308TB", start="2026-12-12", end="2026-12-13")
print(flights.total, flights.summary.minutes, flights.summary.airports, flights.coverage.missing)
for f in flights:  # newest first
    dep = f.origin.code if f.origin else None       # None: the start of the flight was not seen
    arr = f.destination.code if f.destination else None
    print(f.date, f.callsign, dep, arr, f.duration_min, f.first_seen_at, f.last_seen_at)

for route in client.flights_by_callsign("B6182").usual:
    print(route.origin, route.destination, route.count, route.last_date)
```

`TraceDays` has `dates` (oldest first), `first`, `last`, `total`, `history_since`, `max_days` (`None`: back to `history_since`), `older_dates` (days the plan left out) and `archive_unavailable` (the list may be incomplete: ask again later). `Track` has `hex`, `registration`, `icao_type`, `description`, `year`, `owner` (`ownOp`, on the Operator plan), `db_flags`, `date`, `points`, `total`, `now` (the time of the last point) and `legs()`. `TrackPoint` has `time_ms` (`now`) and `time`, `lat`, `lon`, `altitude` (`alt_baro`: feet or `"ground"`), `ground_speed`, `track`, `source` (`type`), `geom_altitude`, `vertical_rate` (`baro_rate`, else `geom_rate`), `ias`, `roll`, `callsign`, `squawk`, `category`, `emergency`, `stale` and `new_leg` (a new leg starts at that point).

`Flight` has `hex`, `registration` (`r`), `icao_type` (`t`), `callsign` (`flight`), `origin` and `destination` (`from` and `to`: a `FlightEnd` with `airport` (ICAO), `iata`, `code`, `name`, `country`, `time_ms`, `time` and `match`, or `None` when that end was not seen), `first_seen` and `last_seen` (milliseconds since the epoch; `first_seen_at` and `last_seen_at` as UTC datetimes), `duration_min` and `date`. `FlightList` has `flights`, `total` and `truncated` (an aircraft's or a callsign's answer lists the newest 500 flights), and by route: `hex`, `registration`, `coverage` (`start`, `end`, `missing`) and `summary` (`flights`, `minutes`, `airports`); `callsign` (the form that matched), `days`, `coverage`, `usual` (`UsualRoute`: `origin`, `origin_iata`, `destination`, `destination_iata`, `count`, `last_date`) and `tried`; `airport` (`AirportInfo`: `code`, `iata`, `name`, `country`), `direction` and `date`. Every result keeps the JSON as received in `raw`.

### Retries

The client is polite by default:

- 429 per-minute limit and 503 (busy or deferred by plan priority): it waits the `Retry-After` seconds, then sends the request again.
- Other 5xx and network errors: it waits 1, 2, 4 seconds (`backoff` doubles; at least `Retry-After` when the answer has one).
- At most `retries` times (default 3), and never longer than `max_retry_wait` seconds for one wait (default 60): a longer `Retry-After` raises at once.
- Never on another 4xx (400, 401, 403, 404), never on the monthly quota and never on the daily history cap (whatever its `Retry-After` says): the same request would fail again.
- 503 `history-unavailable` comes without a `Retry-After` and is not retried: ask again shortly, waiting longer each time.
- Never follows a redirect, so the key is never sent to another address.

```python
client = Client(retries=5, backoff=0.5, max_retry_wait=30, timeout=10,
                on_retry=lambda n, wait, why: print(f"retry {n} in {wait}s: {why}"))
```

### Errors

Every exception is a `TailhexError`. Every `ApiError` has `status`, `message` (the API's `msg`), `code`, `docs_url` (the `help` link the API sends, or the documented section), `body`, `headers`, `limits` and `retryable`.

| Exception | When | Extra attributes |
| --- | --- | --- |
| `BadRequestError` | 400: a value in the path is not valid | |
| `AuthError` | 401: no key or an unknown key; also raised by `Client()` when there is no key at all | |
| `RadiusError` | 403: the radius is above the plan's | `max_radius_nm`, `plans_url` |
| `AddonRequiredError` | 403: `/ladd` or `/pia` without the LADD/PIA add-on | `addon`, `plans_url` |
| `NotFoundError` | 404: the path is not an API route (a lookup with no match is a 200 with an empty list) | |
| `RateLimitError` | 429: per-minute limit, after the retries | `retry_after`, `limit_per_min` |
| `QuotaExceededError` | 429: the monthly quota is used up | `quota_month`, `resets` |
| `ServiceUnavailableError` | 503: busy or deferred by plan priority, after the retries | `retry_after` |
| `ServerError` | another 5xx, after the retries | |
| `HistoryStartError` | 400 `history-start`: a date before the history starts (a `BadRequestError`) | `history_since` |
| `HistoryDepthError` | 403 `tracks-depth` / `flights-depth`: older than the plan reaches | `max_days`, `requested_days`, `upgrade_to`, `plans_url` |
| `NoDataError` | 404 `no-data`: no flight list for that date, or an unknown airport (a `NotFoundError`) | `available` (`from`, `to`; for a date) |
| `HistoryDailyCapError` | 429 `history-daily-cap`: the Free plan's history requests for the UTC day are used up; never retried | `limit_per_day`, `scope` (`"key"` or `"ip"`), `resets`, `resets_at`, `retry_after`, `upgrade_to`, `plans_url` |
| `TransportError` | no usable answer: network, timeout, TLS, a body that is not JSON | |

`RadiusError`, `AddonRequiredError`, `RateLimitError`, `QuotaExceededError`, `HistoryDepthError` and `HistoryDailyCapError` are also `PlanLimitError`. A 503 `history-unavailable` is a `ServiceUnavailableError` with `code == "history-unavailable"`. Refused requests are not counted and never billed.

```python
from tailhex import Client, QuotaExceededError, RadiusError

client = Client()
try:
    everything = client.near(39.8283, -98.5795, 1500)  # the contiguous US from its center
except RadiusError as e:
    print(f"up to {e.max_radius_nm:g} nm on this plan: {e.plans_url}")
except QuotaExceededError as e:
    print(f"monthly quota used up until {e.resets}")
```

## Limits

From the [pricing page](https://tailhex.com/pricing/) on the day this version was released; the page always has the current values.

| Plan | Price/month | Requests/minute | Requests/month | Search radius | Data refresh | FAA registered owner | LADD/PIA add-on |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Free | $0 | 20 | 200,000 | 250 nm | 1.5 s | no | not available |
| Solo | $15 + tax | 60 | 750,000 | 500 nm | 1.5 s | no | not available |
| Crew | $70 + tax | 250 | 7,500,000 | whole world | 1.0 s | no | optional |
| Operator | $220 + tax | 500 | 15,000,000 | whole world | 0.5 s | yes | optional |

- Commercial use is allowed on every plan, Free included.
- The LADD/PIA add-on is $20/month + tax, on Crew and Operator. Without it, aircraft on the FAA LADD or PIA programs are left out of every answer, and `/ladd` and `/pia` answer 403.
- Over a limit, the request is refused (403 or 429), never billed. The monthly quota follows the calendar month.
- The FAA registry fields (`r`, `desc`, `year`) come on every plan for US-registered aircraft; the registered owner (`ownOp`) on Operator only, for organizations only, never for LADD or PIA aircraft.

## What the data is

- One record per aircraft in the ADS-B Exchange v2-compatible format. An existing ADS-B Exchange v2 client changes only its base URL and key: see [the migration guide](https://tailhex.com/docs/migrate-from-adsbexchange/).
- Units: radius and distances in nautical miles, altitude in feet, speed in knots, times in milliseconds since the epoch (`now`, `ctime`).
- Live positions, plus history: daily tracks back to January 1, 2024, and flight lists from December 12, 2026 (see [History](#history)). `hex` returns the last known position of an aircraft seen within the last 48 hours.

## Configuration

| Variable | Used by | Meaning |
| --- | --- | --- |
| `TAILHEX_API_KEY` | library and command | the API key |
| `TAILHEX_CONFIG_DIR` | command | where `tailhex login` saves the key |
| `TAILHEX_BASE_URL` | command | another base URL, for testing (default `https://api.tailhex.com/api/aircraft/v2`) |

The library reads only `TAILHEX_API_KEY` (or the key you pass); it never reads the command's config file.

## Links

- [Tailhex](https://tailhex.com) · [API overview](https://tailhex.com/api/) · [Quick start](https://tailhex.com/docs/)
- [API reference](https://tailhex.com/docs/reference/) (history: [#history](https://tailhex.com/docs/reference/#history)) · [Errors and what to do](https://tailhex.com/docs/errors/) · [OpenAPI 3.1](https://tailhex.com/openapi.json)
- [Pricing](https://tailhex.com/pricing/) · [FAA registry data](https://tailhex.com/faa-registry/) · [LADD and PIA aircraft](https://tailhex.com/ladd-pia/)
- [Service status](https://tailhex.com/status/) · Support: support@tailhex.com
- [Changelog of this package](https://github.com/tailhex/tailhex-python/blob/main/CHANGELOG.md) · [Issues](https://github.com/tailhex/tailhex-python/issues)

## Development

```bash
python -m pip install -e . pytest mypy
python -m pytest        # local fixtures only: no request leaves your machine
python -m mypy          # strict
TAILHEX_API_KEY=th_... python scripts/smoke.py   # optional: 5 live requests on your key
```

## Licence

The code of this package is [MIT](https://github.com/tailhex/tailhex-python/blob/main/LICENSE), © Titulus GmbH. The licence covers the code, not the data the API returns. Tailhex is a service of Titulus GmbH, Baar, Switzerland.
