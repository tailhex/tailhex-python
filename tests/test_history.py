from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timedelta, timezone
from typing import Any, List, Tuple

import pytest

from tailhex import (
    Client,
    HistoryDailyCapError,
    HistoryDepthError,
    HistoryStartError,
    NoDataError,
    PlanLimitError,
    ServiceUnavailableError,
    Track,
)
from tailhex import errors as tailhex_errors
from tailhex import cli

from conftest import FakeApi, fixture, reply
from test_cli import run

KEY = "th_history_test"


def make(api: FakeApi, **kwargs: Any) -> Tuple[Client, List[float]]:
    waits: List[float] = []
    client = Client(KEY, base_url=api.url, **kwargs)
    client._sleep = waits.append
    return client, waits


# ------------------------------------------------------------------ library

def test_trace_days(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5", reply(name="trace_days"))
    client, _ = make(api)
    days = client.trace_days("A33EB5")
    assert api.paths == ["/trace/hex/a33eb5"]
    assert days.hex == "a33eb5" and len(days) == 5 and days.total == 5
    assert (days.first, days.last, days.history_since, days.max_days) == ("2024-01-01", "2026-12-10", "2024-01-01", None)
    assert list(days)[2] == "2025-06-15" and days.limits is not None and days.limits.plan == "free"


def test_trace_day(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5/2026-12-10", reply(name="trace_day"))
    client, _ = make(api)
    track = client.trace("a33eb5", "2026-12-10")
    assert (track.hex, track.registration, track.icao_type, track.description, track.year, track.date) == \
        ("a33eb5", "N308TB", "B38M", "BOEING 737-8", "2023", "2026-12-10")
    assert len(track) == 8 and track.total == 8 and not track.military
    first = track[0]
    assert first.on_ground and first.callsign == "AAL2557" and first.squawk == "3341" and first.category == "A3"
    assert first.time == datetime(2026, 12, 10, 13, 2, tzinfo=timezone.utc)
    climb = track[1]
    assert (climb.altitude, climb.geom_altitude, climb.vertical_rate, climb.ias, climb.roll) == (1800, 1925, 2304, 162, -1.4)
    assert track[3].stale and track[3].source == "mlat" and not track[2].stale
    assert track[4].vertical_rate == -960  # geom_rate when baro_rate is absent
    assert [len(leg) for leg in track.legs()] == [6, 2] and track[6].new_leg
    assert track[7].emergency == "none" and track[7].get("baro_rate") == 1600


@pytest.mark.parametrize("day", [date(2026, 12, 10), datetime(2026, 12, 10, 23, 30),
                                 # 18:00 in New York is 23:00 UTC, still December 10
                                 datetime(2026, 12, 10, 18, 0, tzinfo=timezone(timedelta(hours=-5)))])
def test_trace_day_from_date_objects(api: FakeApi, day: Any) -> None:
    api.add("/trace/hex/a33eb5/2026-12-10", reply(name="trace_day_empty"))
    client, _ = make(api)
    client.trace("a33eb5", day)
    assert api.paths == ["/trace/hex/a33eb5/2026-12-10"]


def test_a_day_without_a_track_is_empty_not_an_error(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5/2024-03-03", reply(name="trace_day_empty"))
    client, _ = make(api)
    track = client.trace("a33eb5", "2024-03-03")
    assert len(track) == 0 and not track and track.legs() == []


def test_flights_by_hex_with_range(api: FakeApi) -> None:
    api.add("/flights/hex/a33eb5?from=2026-12-12&to=2026-12-13", reply(name="flights_hex"))
    client, _ = make(api)
    result = client.flights_by_hex("a33eb5", "2026-12-12", date(2026, 12, 13))
    assert (result.hex, result.registration, result.total, len(result), result.truncated) == \
        ("a33eb5", "N308TB", 2, 2, False)
    newest, older = result[0], result[1]  # newest first
    assert (newest.hex, newest.registration, newest.icao_type, newest.callsign, newest.duration_min, newest.date) == \
        ("a33eb5", "N308TB", "B38M", "AAL1180", 101, "2026-12-12")
    assert newest.origin is not None and (newest.origin.airport, newest.origin.iata, newest.origin.code,
                                          newest.origin.country, newest.origin.match) == ("KORD", "ORD", "ORD", "US", "ground")
    assert newest.destination is not None and newest.destination.match == "approach"
    assert newest.destination.name == "Denver International Airport"
    assert older.first_seen_at == datetime(2026, 12, 12, 13, 1, 30, tzinfo=timezone.utc)
    assert older.last_seen_at == datetime(2026, 12, 12, 15, 14, 10, tzinfo=timezone.utc)
    assert older.origin is not None and older.origin.time_ms == older.first_seen and older.origin.time == older.first_seen_at
    assert older.destination is not None and older.destination.time_ms == older.last_seen
    assert result.coverage is not None and result.coverage.missing == ["2026-12-13"]
    assert (result.coverage.start, result.coverage.end) == ("2026-12-12", "2026-12-13")
    assert result.summary is not None and (result.summary.flights, result.summary.minutes, result.summary.airports) == \
        (2, 234, 3)
    assert result.usual == [] and result.airport is None and result.callsign is None


def test_flights_default_range_sends_no_query(api: FakeApi) -> None:
    api.add("/flights/hex/a33eb5", reply(name="flights_hex"))
    api.add("/flights/registration/N308TB", reply(name="flights_hex"))
    api.add("/flights/registration/N308TB?to=2026-12-13", reply(name="flights_hex"))
    client, _ = make(api)
    client.flights_by_hex("a33eb5")
    client.flights_by_registration("n308tb")
    client.flights_by_registration("N308TB", end="2026-12-13")
    assert api.paths == ["/flights/hex/a33eb5", "/flights/registration/N308TB", "/flights/registration/N308TB?to=2026-12-13"]


def test_flights_window_is_31_days_both_included(api: FakeApi) -> None:
    api.add("/flights/hex/a33eb5?from=2026-11-13&to=2026-12-13", reply(name="flights_hex"))
    client, _ = make(api)
    client.flights_by_hex("a33eb5", "2026-11-13", "2026-12-13")  # 31 days
    with pytest.raises(ValueError, match="at most 31 days"):
        client.flights_by_hex("a33eb5", "2026-11-12", "2026-12-13")  # 32
    with pytest.raises(ValueError, match="must not be before"):
        client.flights_by_registration("N308TB", "2026-12-13", "2026-12-12")
    assert len(api.requests) == 1


def test_a_truncated_flight_list() -> None:
    from tailhex import FlightList
    body = dict(fixture("flights_hex"))
    body["total"] = 812
    result = FlightList.from_json(body)
    assert result.truncated and len(result) == 2 and result.total == 812


def test_flights_by_callsign_and_usual_routes(api: FakeApi) -> None:
    api.add("/flights/callsign/JBU182?days=7", reply(name="flights_callsign"))
    client, _ = make(api)
    result = client.flights_by_callsign("jbu182", days=7)
    assert (result.callsign, result.days, result.total, result.tried) == ("JBU182", 7, 1, [])
    assert result.summary is None and result.coverage is not None and len(result.coverage.missing) == 6
    route = result.usual[0]
    assert (route.origin, route.origin_iata, route.destination, route.destination_iata, route.count, route.last_date) == \
        ("KJFK", "JFK", "KFLL", "FLL", 1, "2026-12-12")
    assert result[0].destination is not None and result[0].destination.match == "low"


def test_flights_by_callsign_nothing_matched(api: FakeApi) -> None:
    api.add("/flights/callsign/B6999", reply(name="flights_callsign_none"))
    client, _ = make(api)
    result = client.flights_by_callsign("B6999")
    assert len(result) == 0 and result.total == 0 and result.tried == ["B6999", "JBU999"] and result.usual == []


def test_flights_at_airport(api: FakeApi) -> None:
    api.add("/flights/airport/KJFK?type=arrivals&date=2026-12-12", reply(name="flights_airport"))
    api.add("/flights/airport/JFK", reply(name="flights_airport"))
    api.add("/flights/airport/US-0001", reply(name="flights_airport"))
    client, _ = make(api)
    result = client.flights_at_airport("kjfk", "arrivals", "2026-12-12")
    assert result.airport is not None and (result.airport.code, result.airport.iata, result.airport.country) == \
        ("KJFK", "JFK", "US")
    assert (result.direction, result.date, result.total) == ("arrivals", "2026-12-12", 2)
    assert result.coverage is None and result.summary is None
    assert [f.last_seen for f in result] == sorted(f.last_seen or 0 for f in result)  # time order
    unseen = result[1]
    assert unseen.origin is None and unseen.registration is None and unseen.callsign is None
    client.flights_at_airport("JFK")
    client.flights_at_airport("us-0001")  # a longer code is passed on
    assert api.paths[-2:] == ["/flights/airport/JFK", "/flights/airport/US-0001"]


@pytest.mark.parametrize("call, message", [
    (lambda c: c.trace_days("a33eb"), "6 hex characters"),
    (lambda c: c.trace_days("a33eb5,add376"), "6 hex characters"),
    (lambda c: c.trace_days("~2a0b3c"), "6 hex characters"),
    (lambda c: c.flights_by_hex("~2a0b3c"), "6 hex characters"),
    (lambda c: c.trace("a33eb5", "2026-13-01"), "not a real date"),
    (lambda c: c.trace("a33eb5", "12/10/2026"), "YYYY-MM-DD"),
    (lambda c: c.flights_by_hex("a33eb5", "2026-12-1"), "YYYY-MM-DD"),
    (lambda c: c.flights_by_callsign("JBU182", days=15), "1 to 14"),
    (lambda c: c.flights_by_callsign("JBU182", days=0), "1 to 14"),
    (lambda c: c.flights_by_callsign("JBU182,AAL2557"), "one callsign"),
    (lambda c: c.flights_at_airport("KJ"), "ICAO"),
    (lambda c: c.flights_at_airport("K/JFK"), "ICAO"),
    (lambda c: c.flights_at_airport("KJFK", "landings"), "departures"),
])
def test_history_values_are_checked_before_any_request(api: FakeApi, call: Any, message: str) -> None:
    client, _ = make(api)
    with pytest.raises(ValueError, match=message):
        call(client)
    assert api.requests == []


def test_history_errors(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5/2023-12-31", reply(400, name="error_400_history_start"))
    api.add("/trace/hex/a33eb5/2024-02-01", reply(403, name="error_403_tracks_depth"))
    api.add("/flights/airport/KJFK?date=2026-11-01", reply(404, name="error_404_no_data"))
    api.add("/flights/airport/ZZZ", reply(404, name="error_404_no_data_airport"))
    client, waits = make(api)
    with pytest.raises(HistoryStartError) as start:
        client.trace("a33eb5", "2023-12-31")
    assert start.value.history_since == "2024-01-01" and start.value.status == 400
    with pytest.raises(HistoryDepthError) as depth:
        client.trace("a33eb5", "2024-02-01")
    assert (depth.value.max_days, depth.value.requested_days, depth.value.upgrade_to) == (30, 400, "crew")
    assert isinstance(depth.value, PlanLimitError)
    with pytest.raises(NoDataError) as nodata:
        client.flights_at_airport("KJFK", day="2026-11-01")
    assert nodata.value.available == {"from": "2026-12-12", "to": "2026-12-12"}
    with pytest.raises(NoDataError) as unknown:
        client.flights_at_airport("ZZZ")
    assert unknown.value.available is None
    assert waits == [] and len(api.requests) == 4


def test_daily_cap_is_never_retried_even_with_retry_after(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5", reply(429, name="error_429_daily_cap", headers={"Retry-After": "3"}))
    client, waits = make(api)
    with pytest.raises(HistoryDailyCapError) as info:
        client.trace_days("a33eb5")
    e = info.value
    assert waits == [] and len(api.requests) == 1
    assert (e.limit_per_day, e.scope, e.resets, e.upgrade_to, e.retry_after) == \
        (1000, "key", "2026-12-14T00:00:00Z", "solo", 3.0)
    assert e.resets_at == datetime(2026, 12, 14, tzinfo=timezone.utc)
    assert e.docs_url == "https://tailhex.com/docs/errors/#429-history-daily-cap" and not e.retryable
    assert e.limits is not None  # the plan headers come with it


def test_history_error_docs_fall_back_to_their_sections(api: FakeApi) -> None:
    for path, status, body, section in (
            ("/trace/hex/a33eb5/2023-12-31", 400, {"msg": "x", "code": "history-start"}, "#400-history-start"),
            ("/trace/hex/a33eb5/2024-01-02", 403, {"msg": "x", "code": "tracks-depth"}, "#403-history-depth"),
            ("/flights/airport/ZZZ", 404, {"msg": "x", "code": "no-data"}, "#404-no-data"),
            ("/trace/hex/a33eb5", 429, {"msg": "x", "code": "history-daily-cap"}, "#429-history-daily-cap"),
            ("/flights/hex/a33eb5", 503, {"msg": "x", "code": "history-unavailable"}, "#503-history")):
        api.add(path, reply(status, body))
    client, _ = make(api, retries=0)
    calls = [lambda: client.trace("a33eb5", "2023-12-31"), lambda: client.trace("a33eb5", "2024-01-02"),
             lambda: client.flights_at_airport("ZZZ"), lambda: client.trace_days("a33eb5"),
             lambda: client.flights_by_hex("a33eb5")]
    sections = ["#400-history-start", "#403-history-depth", "#404-no-data", "#429-history-daily-cap", "#503-history"]
    for call, section in zip(calls, sections):
        with pytest.raises(tailhex_errors.ApiError) as info:
            call()
        assert info.value.docs_url == "https://tailhex.com/docs/errors/" + section


def test_history_unavailable_without_retry_after_is_not_retried(api: FakeApi) -> None:
    api.add("/flights/hex/a33eb5", reply(503, name="error_503_history"))
    client, waits = make(api)
    with pytest.raises(ServiceUnavailableError) as info:
        client.flights_by_hex("a33eb5")
    assert waits == [] and info.value.code == "history-unavailable"
    assert info.value.docs_url == "https://tailhex.com/docs/errors/#503-history"


def test_history_unavailable_with_retry_after_is_retried(api: FakeApi) -> None:
    api.add("/flights/hex/a33eb5", reply(503, name="error_503_history", headers={"Retry-After": "5"}),
            reply(name="flights_hex"))
    client, waits = make(api)
    assert len(client.flights_by_hex("a33eb5")) == 2 and waits == [5.0]


def test_trace_days_cut_to_the_plan() -> None:
    from tailhex import TraceDays
    days = TraceDays.from_json(fixture("trace_days_cut"))
    assert (days.max_days, days.older_dates, days.archive_unavailable, days.first, days.last) == \
        (7, 412, True, "2026-12-09", "2026-12-12")
    full = TraceDays.from_json(fixture("trace_days"))
    assert (full.older_dates, full.archive_unavailable) == (0, False)


def test_track_owner_and_now() -> None:
    track = Track.from_json(fixture("trace_day"))
    assert track.owner is None and track.now == track[-1].time_ms
    operator = Track.from_json({**fixture("trace_day"), "ownOp": "EXAMPLE AIRLINES INC"})  # the Operator plan
    assert operator.owner == "EXAMPLE AIRLINES INC"


# ---------------------------------------------------------------------- CLI

def test_cli_trace_days(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5", reply(name="trace_days"))
    code, out, err, _ = run(api, "trace", "a33eb5")
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0] == "a33eb5: 5 days with a track, 2024-01-01 to 2026-12-10 · history since 2024-01-01"
    assert lines[1] == "2024-01-01  2024-01-02  2025-06-15  2026-12-09  2026-12-10"
    code, out, _, _ = run(api, "trace", "a33eb5", "--limit", "2")
    assert "2026-12-09  2026-12-10" in out and "showing the last 2 of 5 days" in out
    code, out, _, _ = run(api, "trace", "a33eb5", "--json")
    assert json.loads(out) == fixture("trace_days")


def test_cli_trace_day_table(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5/2026-12-10", reply(name="trace_day"))
    code, out, err, _ = run(api, "trace", "a33eb5", "2026-12-10")
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0] == ("a33eb5 N308TB B38M BOEING 737-8 (2023) · 2026-12-10 · 8 points in 2 legs, "
                        "13:02:00-18:05:15 UTC")
    assert lines[1].split() == ["TIME_UTC", "LAT", "LON", "ALT_FT", "GS_KT", "TRK", "VS_FPM", "CALLSIGN", "SQK", "NOTE"]
    assert lines[2].split()[:4] == ["13:02:00", "40.6413", "-73.7781", "ground"]
    assert lines[5].rstrip().endswith("stale") and lines[8].rstrip().endswith("new leg")
    assert lines[-1].startswith("plan free")


def test_cli_trace_day_limit_spreads_and_keeps_leg_starts(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5/2026-12-10", reply(name="trace_day"))
    code, out, _, _ = run(api, "trace", "a33eb5", "2026-12-10", "--limit", "4")
    rows = [ln.split()[0] for ln in out.splitlines()[2:6]]
    assert rows[0] == "13:02:00" and rows[-1] == "18:05:15" and "17:40:00" in rows  # first, last, leg start
    assert "showing 4 of 8 points" in out


def test_cli_trace_wide(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5/2026-12-10", reply(name="trace_day"))
    code, out, _, _ = run(api, "trace", "a33eb5", "2026-12-10", "--wide")
    head = out.splitlines()[1].split()
    for col in ("GEOM_FT", "IAS_KT", "ROLL", "CAT", "SRC"):
        assert col in head


def test_cli_trace_empty_day(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5/2024-03-03", reply(name="trace_day_empty"))
    code, out, _, _ = run(api, "trace", "a33eb5", "2024-03-03")
    assert code == 0 and out.splitlines()[0].endswith("· 2024-03-03 · no track that day")


def test_cli_trace_csv(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5/2026-12-10", reply(name="trace_day"))
    code, out, err, _ = run(api, "trace", "a33eb5", "2026-12-10", "--csv")
    assert code == 0 and err == ""
    rows = list(csv.DictReader(io.StringIO(out)))
    assert len(rows) == 8 and list(rows[0].keys()) == list(cli.CSV_FIELDS)
    assert rows[0]["time_utc"] == "2026-12-10T13:02:00.000Z" and rows[0]["alt_baro"] == "ground"
    assert rows[0]["flight"] == "AAL2557" and rows[0]["new_leg"] == "false"
    assert rows[1]["baro_rate"] == "2304" and rows[1]["ias"] == "162" and rows[1]["roll"] == "-1.4"
    assert rows[3]["stale"] == "true" and rows[6]["new_leg"] == "true" and rows[4]["geom_rate"] == "-960"


def test_cli_trace_geojson(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5/2026-12-10", reply(name="trace_day"))
    code, out, _, _ = run(api, "trace", "a33eb5", "2026-12-10", "--geojson")
    doc = json.loads(out)
    assert doc["type"] == "FeatureCollection" and len(doc["features"]) == 2
    leg1, leg2 = doc["features"]
    assert leg1["geometry"]["type"] == "LineString" and len(leg1["geometry"]["coordinates"]) == 6
    assert leg1["geometry"]["coordinates"][0] == [-73.7781, 40.6413]  # [lon, lat]
    assert leg1["properties"]["start"] == "2026-12-10T13:02:00Z" and leg1["properties"]["callsigns"] == ["AAL2557"]
    assert leg2["properties"]["leg"] == 2 and leg2["properties"]["callsigns"] == ["AAL1180"]


def test_geojson_cuts_at_the_antimeridian_and_single_points() -> None:
    body = {"hex": "abc123", "date": "2026-12-10", "points": [
        {"now": 1, "lat": 21.3, "lon": 179.5}, {"now": 2, "lat": 21.4, "lon": 179.9},
        {"now": 3, "lat": 21.5, "lon": -179.8}, {"now": 4, "lat": 21.6, "lon": -179.4},
        {"now": 5, "lat": 22.0, "lon": -170.0, "new_leg": True},
        {"now": 6, "new_leg": True},
    ]}
    doc = cli.track_geojson(Track.from_json(body))
    assert [f["geometry"]["type"] for f in doc["features"]] == ["MultiLineString", "Point"]
    assert doc["features"][0]["geometry"]["coordinates"] == [[[179.5, 21.3], [179.9, 21.4]],
                                                             [[-179.8, 21.5], [-179.4, 21.6]]]


@pytest.mark.parametrize("argv, text", [
    (["trace", "a33eb5", "--csv"], "go with a date"),
    (["trace", "a33eb5", "2026-12-10", "--csv", "--geojson"], "choose one of"),
    (["trace", "a33eb5", "2026-12-10", "--json", "--csv"], "choose one of"),
    (["trace", "a33eb5", "10/12/2026"], "YYYY-MM-DD"),
    (["flights"], "flights needs a kind"),
    (["flights", "callsign", "JBU182", "--days", "15"], "1 to 14"),
    (["flights", "airport", "KJFK", "--type", "landings"], "invalid choice"),
    (["flights", "hex", "a33eb5", "--from", "yesterday"], "YYYY-MM-DD"),
])
def test_cli_history_usage_errors(api: FakeApi, argv: List[str], text: str) -> None:
    code, out, err, _ = run(api, *argv)
    assert code == cli.EXIT_USAGE and text in err and out == ""
    assert api.requests == []


def test_cli_flights_hex(api: FakeApi) -> None:
    api.add("/flights/hex/a33eb5?from=2026-12-12&to=2026-12-13", reply(name="flights_hex"))
    code, out, err, _ = run(api, "flights", "hex", "a33eb5", "--from", "2026-12-12", "--to", "2026-12-13")
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0] == "2 flights for hex a33eb5 · covers 2026-12-12 to 2026-12-13 · 234 min, 3 airports"
    assert lines[1].split() == ["DATE", "CALLSIGN", "REG", "TYPE", "FROM", "TO", "FIRST_UTC", "LAST_UTC", "MIN"]
    assert lines[2].split() == ["2026-12-12", "AAL1180", "N308TB", "B38M", "ORD", "DEN", "17:38", "19:18", "101"]
    assert lines[3].split() == ["2026-12-12", "AAL2557", "N308TB", "B38M", "JFK", "ORD", "13:01", "15:14", "133"]
    assert "no flight list for: 2026-12-13" in out


def test_cli_flights_truncated(api: FakeApi) -> None:
    body = dict(fixture("flights_hex"))
    body["total"] = 812
    api.add("/flights/hex/a33eb5", reply(body=body))
    code, out, _, _ = run(api, "flights", "hex", "a33eb5")
    assert out.startswith("812 flights for hex a33eb5")
    assert "the API lists the newest 2 of 812 flights: narrow --from/--to for the others" in out


def test_cli_flights_reg_wide_and_json(api: FakeApi) -> None:
    api.add("/flights/registration/N308TB", reply(name="flights_hex"))
    code, out, _, _ = run(api, "flights", "registration", "n308tb", "--wide")
    head = out.splitlines()[1].split()
    assert code == 0 and head[-5:] == ["HEX", "FROM_NAME", "FROM_MATCH", "TO_NAME", "TO_MATCH"]
    assert "approach" in out and "Denver International Airport" in out
    code, out, _, _ = run(api, "flights", "reg", "N308TB", "--json")
    assert json.loads(out) == fixture("flights_hex")


def test_cli_flights_callsign(api: FakeApi) -> None:
    api.add("/flights/callsign/JBU182?days=7", reply(name="flights_callsign"))
    code, out, _, _ = run(api, "flights", "callsign", "JBU182", "--days", "7")
    assert code == 0
    assert out.splitlines()[0] == "1 flight for callsign JBU182, last 7 days · covers 2026-12-07 to 2026-12-13"
    assert "usual routes: JFK-FLL (1, last 2026-12-12)" in out
    assert "no flight list for: 2026-12-07, 2026-12-08, 2026-12-09, 2026-12-10, 2026-12-11 and 1 more" in out


def test_cli_flights_callsign_matched_in_another_form(api: FakeApi) -> None:
    api.add("/flights/callsign/B6182", reply(name="flights_callsign"))
    code, out, _, _ = run(api, "flights", "callsign", "B6182")
    assert out.splitlines()[0].startswith("1 flight for callsign JBU182 (asked B6182), last 7 days")


def test_cli_flights_callsign_nothing_matched(api: FakeApi) -> None:
    api.add("/flights/callsign/B6999", reply(name="flights_callsign_none"))
    code, out, _, _ = run(api, "flights", "callsign", "B6999")
    assert code == 0 and out.startswith("no flights for callsign B6999, last 7 days") and "tried: B6999, JBU999" in out


def test_cli_flights_airport(api: FakeApi) -> None:
    api.add("/flights/airport/KJFK?type=arrivals&date=2026-12-12", reply(name="flights_airport"))
    code, out, _, _ = run(api, "flights", "airport", "KJFK", "--type", "arrivals", "--date", "2026-12-12")
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "2 flights arriving at JFK (John F Kennedy International Airport) on 2026-12-12"
    assert lines[2].split()[1:8] == ["RPA5798", "N223JQ", "E75L", "PHL", "JFK", "10:58", "12:03"]
    assert lines[3].split()[:3] == ["2026-12-12", "JFK", "11:40"]  # no callsign, reg, type or origin


def test_cli_flights_airport_default_day_comes_from_the_answer(api: FakeApi) -> None:
    api.add("/flights/airport/JFK", reply(name="flights_airport"))
    code, out, _, _ = run(api, "flights", "airport", "JFK")
    assert out.splitlines()[0].endswith("on 2026-12-12")


def test_cli_trace_days_cut_to_the_plan(api: FakeApi) -> None:
    api.add("/trace/hex/a33eb5", reply(name="trace_days_cut"))
    code, out, _, _ = run(api, "trace", "a33eb5")
    assert "412 older days are beyond your plan's 7 days" in out
    assert "the list may be incomplete" in out


@pytest.mark.parametrize("path, argv, status, name, code, text", [
    ("/trace/hex/a33eb5", ["trace", "a33eb5"], 429, "error_429_daily_cap", cli.EXIT_PLAN,
     "this key used up the day's 1,000 history requests; history requests are refused until 2026-12-14T00:00:00Z"),
    ("/trace/hex/a33eb5/2024-02-01", ["trace", "a33eb5", "2024-02-01"], 403, "error_403_tracks_depth", cli.EXIT_PLAN,
     "your plan reaches back 30 days, this asked for 400; the crew plan reaches it"),
    ("/trace/hex/a33eb5/2023-12-31", ["trace", "a33eb5", "2023-12-31"], 400, "error_400_history_start",
     cli.EXIT_USAGE, "the history starts on 2024-01-01"),
    ("/flights/airport/KJFK?date=2026-11-01", ["flights", "airport", "KJFK", "--date", "2026-11-01"], 404,
     "error_404_no_data", cli.EXIT_USAGE, "flight lists exist from 2026-12-12 to 2026-12-12"),
    ("/flights/airport/ZZZ", ["flights", "airport", "ZZZ"], 404, "error_404_no_data_airport", cli.EXIT_USAGE,
     "check the airport code"),
    ("/flights/hex/a33eb5", ["flights", "hex", "a33eb5"], 503, "error_503_history", cli.EXIT_RETRY_LATER,
     "history is unavailable right now (HTTP 503): the flight history is not available yet\n"
     "  try again shortly, waiting longer each time (for example 10, 30, then 60 seconds)"),
])
def test_cli_history_errors(api: FakeApi, path: str, argv: List[str], status: int, name: str, code: int,
                            text: str) -> None:
    api.add(path, reply(status, name=name, headers={"Retry-After": "3"} if status == 429 else None))
    rc, out, err, waits = run(api, *argv)
    assert rc == code and out == "" and text in err and waits == []
    assert "docs: https://tailhex.com/docs/errors/#" in err
