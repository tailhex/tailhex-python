# tailhex: Python client and command line for the Tailhex API

`tailhex` is the Python client and command line for the [Tailhex API](https://tailhex.com/api/): live aircraft positions as JSON in the ADS-B Exchange v2-compatible format, with FAA registry data (tail number, make and model, year) for US-registered aircraft.

- A library: one `Client` with a method per API route, typed results, the plan's limits on every answer, retries that honor `Retry-After`, one exception per documented error.
- A command line: `tailhex near 40.6413 -73.7781` prints the aircraft around New York JFK as a table; `--json` prints the API's own answer for scripts.
- Python 3.9 or later, standard library only (no dependencies), typed (`py.typed`). No telemetry: the client sends only the requests you ask for.

```bash
pip install tailhex
```

Or run the command without installing it: `pipx run tailhex ...` or `uvx tailhex ...`.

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
| 2 | wrong usage: bad arguments, or a value the API refused (HTTP 400) |
| 3 | no answer: network, DNS, TLS or timeout, after the retries |
| 4 | no API key, or the API refused it (HTTP 401) |
| 5 | a plan limit: radius above the plan (403), LADD/PIA add-on needed (403), monthly quota used up (429) |
| 6 | try again later: per-minute rate limit (429) or API busy (503), after the retries |
| 130 | interrupted (Ctrl-C) |

Errors go to stderr: a message, what to do, and the link to the matching section of [the error docs](https://tailhex.com/docs/errors/). With `--json`, stderr is one JSON object:

```console
$ tailhex near 40.6413 -73.7781 --radius 400 --json
{"error":{"type":"RadiusError","message":"radius above your plan (HTTP 403): ...","exit_code":5,"status":403,"hint":"your plan allows up to 250 nm: use --radius 250 or less. Plans: https://tailhex.com/api/#plans","docs":"https://tailhex.com/docs/errors/#403-radius","details":{"max_radius_nm":250,"plans":"https://tailhex.com/api/#plans"}}}
```

In `--watch`, a temporary failure (429, 503, 5xx, network) is printed and the next refresh tries again; any other error ends the command with its exit code.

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

### Retries

The client is polite by default:

- 429 per-minute limit and 503 (busy or deferred by plan priority): it waits the `Retry-After` seconds, then sends the request again.
- Other 5xx and network errors: it waits 1, 2, 4 seconds (`backoff` doubles; at least `Retry-After` when the answer has one).
- At most `retries` times (default 3), and never longer than `max_retry_wait` seconds for one wait (default 60): a longer `Retry-After` raises at once.
- Never on another 4xx (400, 401, 403, 404) and never on the monthly quota: the same request would fail again.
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
| `TransportError` | no usable answer: network, timeout, TLS, a body that is not JSON | |

`RadiusError`, `AddonRequiredError`, `RateLimitError` and `QuotaExceededError` are also `PlanLimitError`. Refused requests are not counted and never billed.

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
- Live positions only. There are no history routes today; `hex` returns the last known position of an aircraft seen within the last 48 hours, nothing older.

## Configuration

| Variable | Used by | Meaning |
| --- | --- | --- |
| `TAILHEX_API_KEY` | library and command | the API key |
| `TAILHEX_CONFIG_DIR` | command | where `tailhex login` saves the key |
| `TAILHEX_BASE_URL` | command | another base URL, for testing (default `https://api.tailhex.com/api/aircraft/v2`) |

The library reads only `TAILHEX_API_KEY` (or the key you pass); it never reads the command's config file.

## Links

- [Tailhex](https://tailhex.com) · [API overview](https://tailhex.com/api/) · [Quick start](https://tailhex.com/docs/)
- [API reference](https://tailhex.com/docs/reference/) · [Errors and what to do](https://tailhex.com/docs/errors/) · [OpenAPI 3.1](https://tailhex.com/openapi.json)
- [Pricing](https://tailhex.com/pricing/) · [FAA registry data](https://tailhex.com/faa-registry/) · [LADD and PIA aircraft](https://tailhex.com/ladd-pia/)
- [Service status](https://tailhex.com/status/) · Support: support@tailhex.com
- [Changelog of this package](https://github.com/tailhex/tailhex-python/blob/main/CHANGELOG.md) · [Issues](https://github.com/tailhex/tailhex-python/issues)

## Development

```bash
python -m pip install -e . pytest mypy
python -m pytest        # local fixtures only: no request leaves your machine
python -m mypy          # strict
TAILHEX_API_KEY=th_... python scripts/smoke.py   # optional: 3 live requests on your key
```

## Licence

The code of this package is [MIT](https://github.com/tailhex/tailhex-python/blob/main/LICENSE), © Titulus GmbH. The licence covers the code, not the data the API returns. Tailhex is a service of Titulus GmbH, Baar, Switzerland.
