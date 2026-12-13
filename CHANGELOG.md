# Changelog

All notable changes to this package. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the versions follow [Semantic Versioning](https://semver.org/).

## 0.1.0 - unreleased

First version.

- `Client` with one method per API route: `near`, `point`, `closest`, `by_hex`, `by_icao`, `by_callsign`, `by_registration`, `by_squawk`, `by_type`, `military`, `ladd`, `pia`; `usage()` for the plan and this month's usage; `get()` for any other path.
- Typed results (`AircraftList`, `Aircraft`, `Limits`) that keep the JSON as received in `raw`.
- The `X-Tailhex-*` headers on every result, on the client and on every API error; the former plan ids `starter`, `pro` and `production` are mapped to `solo`, `crew` and `operator`.
- Retries on 429 (per-minute limit), 503 and other 5xx and on network errors, honoring `Retry-After`, with exponential backoff; never on other 4xx or on the monthly quota.
- One exception per documented error, each with the API's `help` link (`docs_url`).
- Lookups with more than 100 values are sent in batches of 100 and merged.
- History: `trace_days()` and `trace()` for an aircraft's daily tracks (back to 2024-01-01), `flights_by_hex()`, `flights_by_registration()`, `flights_by_callsign()` and `flights_at_airport()` for flight lists (from 2026-12-12), with typed results (`TraceDays`, `Track`, `TrackPoint`, `FlightList`, `Flight`, `FlightEnd`, `Coverage`, `Summary`, `UsualRoute`, `AirportInfo`) and their errors (`HistoryStartError`, `HistoryDepthError`, `NoDataError`, `HistoryDailyCapError`; the Free plan's daily history cap is never retried).
- The `tailhex` command: `near`, `closest`, `hex`, `callsign`, `reg`, `squawk`, `type`, `mil`, `ladd`, `pia`, `trace`, `flights`, `login`, `logout`, `whoami`, `usage`; a table by default, `--json` for the API's answer, `--watch` to refresh live commands, `--csv` and `--geojson` for a day's track, exit codes for scripts.
- User-Agent `tailhex-python/<version>` (the command adds `tailhex-cli/<version>` in front). No telemetry.
