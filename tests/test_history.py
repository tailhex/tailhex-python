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
    to_datetime,
)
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
    assert len(result) == 2
    f = result[0]
    assert (f.hex, f.registration, f.icao_type, f.callsign, f.duration_min, f.date) == \
        ("a33eb5", "N308TB", "B38M", "AAL2557", 133, "2026-12-12")
    assert f.origin is not None and f.origin.code == "JFK" and f.origin.airport == "KJFK" and f.origin.match == "ground"
    assert f.destination is not None and f.destination.name == "Chicago O'Hare International Airport"
    assert to_datetime(f.first_seen) == datetime(2026, 12, 12, 13, 1, 30, tzinfo=timezone.utc)
    assert result[1].destination is not None and result[1].destination.match == "approach"
    assert result.coverage is not None and result.coverage.missing == ["2026-12-13"]
    assert (result.coverage.start, result.coverage.end) == ("2026-12-12", "2026-12-13")
    assert result.summary == {"flights": 2, "minutes": 234, "airports": 3}


def test_flights_default_range_sends_no_query(api: FakeApi) -> None:
    api.add("/flights/hex/a33eb5", reply(name="flights_hex"))
    api.add("/flights/registration/N990JL", reply(name="flights_callsign"))
    client, _ = make(api)
    client.flights_by_hex("a33eb5")
    client.flights_by_registration("n990jl")
    assert api.paths == ["/flights/hex/a33eb5", "/flights/registration/N990JL"]


def test_flights_by_callsign_and_usual_routes(api: FakeApi) -> None:
    api.add("/flights/callsign/JBU182?days=14", reply(name="flights_callsign"))
    client, _ = make(api)
    result = client.flights_by_callsign("jbu182", days=14)
    assert result[0].destination is None and result.usual == [{"from": "JFK", "to": "FLL", "flights": 6}]


def test_flights_at_airport(api: FakeApi) -> None:
    api.add("/flights/airport/KJFK?type=arrivals&date=2026-12-12", reply(name="flights_airport"))
    api.add("/flights/airport/JFK", reply(name="flights_airport"))
    client, _ = make(api)
    result = client.flights_at_airport("kjfk", "arrivals", "2026-12-12")
    f = result[0]
    assert to_datetime(f.last_seen) == datetime(2026, 12, 12, 12, 3, tzinfo=timezone.utc)
    assert f.destination is not None and f.destination.match == "low"
    client.flights_at_airport("JFK")
    assert api.paths[-1] == "/flights/airport/JFK"


def test_flight_list_under_another_key_is_still_read() -> None:
    body = dict(fixture("flights_hex"))
    body["results"] = body.pop("flights")
    from tailhex import FlightList
    assert len(FlightList.from_json(body)) == 2


@pytest.mark.parametrize("call, message", [
    (lambda c: c.trace_days("a33eb"), "6 hex characters"),
    (lambda c: c.trace_days("a33eb5,add376"), "one ICAO hex address"),
    (lambda c: c.trace("a33eb5", "2026-13-01"), "not a real date"),
    (lambda c: c.trace("a33eb5", "12/10/2026"), "YYYY-MM-DD"),
    (lambda c: c.flights_by_hex("a33eb5", "2026-12-1"), "YYYY-MM-DD"),
    (lambda c: c.flights_by_callsign("JBU182", days=15), "1 to 14"),
    (lambda c: c.flights_by_callsign("JBU182", days=0), "1 to 14"),
    (lambda c: c.flights_by_callsign("JBU182,AAL2557"), "one callsign"),
    (lambda c: c.flights_at_airport("KJFKX"), "ICAO"),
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
        (1000, "ip", "2026-12-14T00:00:00Z", "solo", 3.0)
    assert e.docs_url == "https://tailhex.com/docs/reference/#history" and not e.retryable


def test_history_unavailable_without_retry_after_is_not_retried(api: FakeApi) -> None:
    api.add("/flights/hex/a33eb5", reply(503, name="error_503_history"))
    client, waits = make(api)
    with pytest.raises(ServiceUnavailableError) as info:
        client.flights_by_hex("a33eb5")
    assert waits == [] and info.value.code == "history-unavailable"
    assert info.value.docs_url == "https://tailhex.com/docs/reference/#history"


def test_history_unavailable_with_retry_after_is_retried(api: FakeApi) -> None:
    api.add("/flights/hex/a33eb5", reply(503, name="error_503_history", headers={"Retry-After": "5"}),
            reply(name="flights_hex"))
    client, waits = make(api)
    assert len(client.flights_by_hex("a33eb5")) == 2 and waits == [5.0]


def test_to_datetime() -> None:
    utc = timezone.utc
    assert to_datetime(1797117744001) == datetime.fromtimestamp(1797117744.001, tz=utc)
    assert to_datetime(1797117744) == datetime.fromtimestamp(1797117744, tz=utc)
    assert to_datetime("2026-12-12T10:58:00Z") == datetime(2026, 12, 12, 10, 58, tzinfo=utc)
    assert to_datetime("2026-12-12T05:58:00-05:00") == datetime(2026, 12, 12, 10, 58, tzinfo=utc)
    assert to_datetime("soon") is None and to_datetime(None) is None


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
    assert lines[0] == ("2 flights for hex a33eb5 · covers 2026-12-12 to 2026-12-13 · "
                        "2 flights, 234 min, 3 airports")
    assert lines[1].split() == ["DATE", "CALLSIGN", "REG", "TYPE", "FROM", "TO", "FIRST_UTC", "LAST_UTC", "MIN"]
    assert lines[2].split() == ["2026-12-12", "AAL2557", "N308TB", "B38M", "JFK", "ORD", "13:01", "15:14", "133"]
    assert "no data for: 2026-12-13" in out


def test_cli_flights_reg_wide_and_json(api: FakeApi) -> None:
    api.add("/flights/registration/N308TB", reply(name="flights_hex"))
    code, out, _, _ = run(api, "flights", "registration", "n308tb", "--wide")
    assert code == 0 and "FROM_MATCH" in out and "approach" in out and "Denver International" in out
    code, out, _, _ = run(api, "flights", "reg", "N308TB", "--json")
    assert json.loads(out) == fixture("flights_hex")


def test_cli_flights_callsign(api: FakeApi) -> None:
    api.add("/flights/callsign/JBU182?days=14", reply(name="flights_callsign"))
    code, out, _, _ = run(api, "flights", "callsign", "JBU182", "--days", "14")
    assert code == 0
    assert out.splitlines()[0].startswith("1 flight for callsign JBU182, last 14 days · covers")
    assert "usual routes: JFK-FLL (6)" in out


def test_cli_flights_airport_iso_times(api: FakeApi) -> None:
    api.add("/flights/airport/KJFK?type=arrivals&date=2026-12-12", reply(name="flights_airport"))
    code, out, _, _ = run(api, "flights", "airport", "KJFK", "--type", "arrivals", "--date", "2026-12-12")
    assert code == 0
    assert out.splitlines()[0].startswith("1 flight arriving at KJFK on 2026-12-12 · covers 2026-12-12 ·")
    assert out.splitlines()[2].split()[4:8] == ["PHL", "JFK", "10:58", "12:03"]


@pytest.mark.parametrize("path, argv, status, name, code, text", [
    ("/trace/hex/a33eb5", ["trace", "a33eb5"], 429, "error_429_daily_cap", cli.EXIT_PLAN,
     "1,000 history requests per UTC day (counted per ip); history requests are refused until 2026-12-14"),
    ("/trace/hex/a33eb5/2024-02-01", ["trace", "a33eb5", "2024-02-01"], 403, "error_403_tracks_depth", cli.EXIT_PLAN,
     "your plan reaches back 30 days, this asked for 400; the crew plan reaches it"),
    ("/trace/hex/a33eb5/2023-12-31", ["trace", "a33eb5", "2023-12-31"], 400, "error_400_history_start",
     cli.EXIT_USAGE, "the history starts on 2024-01-01"),
    ("/flights/airport/KJFK?date=2026-11-01", ["flights", "airport", "KJFK", "--date", "2026-11-01"], 404,
     "error_404_no_data", cli.EXIT_USAGE, "flight lists exist from 2026-12-12 to 2026-12-12"),
    ("/flights/airport/ZZZ", ["flights", "airport", "ZZZ"], 404, "error_404_no_data_airport", cli.EXIT_USAGE,
     "check the airport code"),
    ("/flights/hex/a33eb5", ["flights", "hex", "a33eb5"], 503, "error_503_history", cli.EXIT_RETRY_LATER,
     "history is unavailable right now"),
])
def test_cli_history_errors(api: FakeApi, path: str, argv: List[str], status: int, name: str, code: int,
                            text: str) -> None:
    api.add(path, reply(status, name=name, headers={"Retry-After": "3"} if status == 429 else None))
    rc, out, err, waits = run(api, *argv)
    assert rc == code and out == "" and text in err and waits == []
    assert "docs: https://tailhex.com/docs/reference/#history" in err
