"""Typed results.

Every result keeps the JSON the API sent in ``raw``, with the API's own field names, so a
field this package does not type yet is still one ``get()`` away.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Union

JSON = Dict[str, Any]

#: Barometric altitude in feet, the string ``"ground"``, or ``None`` when unknown.
Altitude = Union[int, float, str, None]

#: ``dbFlags`` bits.
MILITARY = 1
INTERESTING = 2
PIA = 4
LADD = 8

#: Plan ids before the paid plans were renamed (December 2026), and their current id.
LEGACY_PLAN_IDS = {"starter": "solo", "pro": "crew", "production": "operator"}

HEADER_PREFIX = "x-tailhex-"


def _str(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _altitude(value: Any) -> Altitude:
    return "ground" if value == "ground" else _num(value)


def _ms_to_datetime(ms: Optional[int]) -> Optional[datetime]:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)


@dataclass(frozen=True)
class Limits:
    """The key's plan and this month's usage, from the ``X-Tailhex-*`` headers of an answer."""

    plan: Optional[str] = None
    """``X-Tailhex-Plan``: ``free``, ``solo``, ``crew`` or ``operator`` (former ids are mapped)."""
    limit_per_min: Optional[int] = None
    """``X-Tailhex-Limit-Per-Min``: requests per minute allowed on the plan."""
    quota_month: Optional[int] = None
    """``X-Tailhex-Quota-Month``: requests per calendar month allowed on the plan."""
    used_month: Optional[int] = None
    """``X-Tailhex-Used-Month``: requests the key has used this calendar month."""
    headers: Mapping[str, str] = field(default_factory=dict, compare=False, repr=False)
    """Every ``X-Tailhex-*`` header as received."""

    @property
    def remaining_month(self) -> Optional[int]:
        """Requests left this calendar month, when both counters are known."""
        if self.quota_month is None or self.used_month is None:
            return None
        return max(0, self.quota_month - self.used_month)

    @property
    def used_fraction(self) -> Optional[float]:
        """``used_month / quota_month`` (0.0 to 1.0), when both are known."""
        if not self.quota_month or self.used_month is None:
            return None
        return min(1.0, self.used_month / self.quota_month)

    @classmethod
    def from_headers(cls, headers: Mapping[str, str]) -> Optional["Limits"]:
        """The limits in an answer's headers, or ``None`` if it has no ``X-Tailhex-*`` header."""
        ours = {k: v for k, v in headers.items() if k.lower().startswith(HEADER_PREFIX)}
        if not ours:
            return None
        lower = {k.lower(): v.strip() for k, v in ours.items()}

        def number(name: str) -> Optional[int]:
            try:
                return int(lower[HEADER_PREFIX + name])
            except (KeyError, ValueError):
                return None

        plan = (lower.get(HEADER_PREFIX + "plan") or "").lower() or None
        if plan is not None:
            plan = LEGACY_PLAN_IDS.get(plan, plan)
        return cls(
            plan=plan,
            limit_per_min=number("limit-per-min"),
            quota_month=number("quota-month"),
            used_month=number("used-month"),
            headers=ours,
        )


@dataclass(frozen=True)
class Aircraft:
    """One aircraft record in the ADS-B Exchange v2-compatible format.

    The common fields are typed here with readable names; ``raw`` holds every field the
    API sent under its own name (``aircraft.get("nav_altitude_mcp")``).
    Units: feet, knots, feet per minute, degrees, nautical miles, seconds.
    """

    hex: str
    """ICAO 24-bit address, lowercase hex; a leading ``~`` marks a non-ICAO address."""
    callsign: Optional[str]
    """``flight`` without its padding spaces."""
    registration: Optional[str]
    """``r``: for US-registered aircraft, the tail number (N-number) from the FAA registry
    when the position data has none."""
    icao_type: Optional[str]
    """``t``: ICAO type designator, e.g. ``B38M``."""
    description: Optional[str]
    """``desc``: manufacturer and model, e.g. ``BOEING 737-8``."""
    year: Optional[str]
    """``year``: year of manufacture, four digits as text (FAA registry)."""
    owner: Optional[str]
    """``ownOp``: registered owner (FAA registry): Operator plan only, organizations only."""
    lat: Optional[float]
    lon: Optional[float]
    altitude: Altitude
    """``alt_baro``: barometric altitude in feet, or ``"ground"``."""
    geom_altitude: Optional[float]
    """``alt_geom``: geometric altitude in feet."""
    ground_speed: Optional[float]
    """``gs``: knots."""
    track: Optional[float]
    """``track``: degrees true."""
    vertical_rate: Optional[float]
    """``baro_rate`` (or ``geom_rate`` when absent): feet per minute."""
    squawk: Optional[str]
    emergency: Optional[str]
    category: Optional[str]
    """Emitter category, e.g. ``A3``."""
    source: Optional[str]
    """``type``: where the record comes from, e.g. ``adsb_icao``, ``mlat``, ``other``."""
    db_flags: int
    """``dbFlags``: 1 military, 2 interesting, 4 PIA, 8 LADD."""
    seen: Optional[float]
    """Seconds since the last message."""
    seen_pos: Optional[float]
    """Seconds since the last position."""
    distance_nm: Optional[float]
    """``dst``: distance from the point asked for, nautical miles (geographic routes)."""
    bearing: Optional[float]
    """``dir``: bearing from the point asked for, degrees (geographic routes)."""
    raw: JSON = field(repr=False, compare=False)

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "Aircraft":
        flight = _str(data.get("flight"))
        rate = _num(data.get("baro_rate"))
        return cls(
            hex=str(data.get("hex", "")),
            callsign=(flight.strip() or None) if flight else None,
            registration=_str(data.get("r")),
            icao_type=_str(data.get("t")),
            description=_str(data.get("desc")),
            year=_str(data.get("year")),
            owner=_str(data.get("ownOp")),
            lat=_num(data.get("lat")),
            lon=_num(data.get("lon")),
            altitude=_altitude(data.get("alt_baro")),
            geom_altitude=_num(data.get("alt_geom")),
            ground_speed=_num(data.get("gs")),
            track=_num(data.get("track")),
            vertical_rate=rate if rate is not None else _num(data.get("geom_rate")),
            squawk=_str(data.get("squawk")),
            emergency=_str(data.get("emergency")),
            category=_str(data.get("category")),
            source=_str(data.get("type")),
            db_flags=_int(data.get("dbFlags")) or 0,
            seen=_num(data.get("seen")),
            seen_pos=_num(data.get("seen_pos")),
            distance_nm=_num(data.get("dst")),
            bearing=_num(data.get("dir")),
            raw=dict(data),
        )

    @property
    def on_ground(self) -> bool:
        return self.altitude == "ground"

    @property
    def military(self) -> bool:
        return bool(self.db_flags & MILITARY)

    @property
    def interesting(self) -> bool:
        return bool(self.db_flags & INTERESTING)

    @property
    def pia(self) -> bool:
        """On the FAA Privacy ICAO Address program (answers include these only with the add-on)."""
        return bool(self.db_flags & PIA)

    @property
    def ladd(self) -> bool:
        """On the FAA LADD program (answers include these only with the add-on)."""
        return bool(self.db_flags & LADD)

    def get(self, key: str, default: Any = None) -> Any:
        """A field of the raw record, by its API name."""
        return self.raw.get(key, default)


@dataclass(frozen=True)
class AircraftList:
    """An answer: ``{"ac": [...], "msg", "now", "total", "ctime", "ptime"}``.

    Iterate over it, index it or take its ``len()``. ``limits`` holds the plan and usage
    reported with this answer.
    """

    aircraft: List[Aircraft] = field(repr=False)
    msg: Optional[str]
    """``"No error"`` on success."""
    now: Optional[int]
    """Time of the data, milliseconds since the epoch."""
    total: int
    ctime: Optional[int]
    """Time the answer was built, milliseconds since the epoch."""
    ptime: Optional[int]
    """Processing time, milliseconds."""
    limits: Optional[Limits] = field(default=None, compare=False)
    raw: JSON = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_json(cls, data: Mapping[str, Any], limits: Optional[Limits] = None) -> "AircraftList":
        ac = data.get("ac")
        if isinstance(ac, list):
            aircraft = [Aircraft.from_json(a) for a in ac if isinstance(a, Mapping)]
        elif isinstance(data.get("hex"), str):
            # Defensive: a single aircraft at the top level without an "ac" list.
            aircraft = [Aircraft.from_json(data)]
        else:
            aircraft = []
        total = _int(data.get("total"))
        return cls(
            aircraft=aircraft,
            msg=_str(data.get("msg")),
            now=_int(data.get("now")),
            total=total if total is not None else len(aircraft),
            ctime=_int(data.get("ctime")),
            ptime=_int(data.get("ptime")),
            limits=limits,
            raw=dict(data),
        )

    @classmethod
    def merge(cls, parts: Sequence["AircraftList"]) -> "AircraftList":
        """One list from several answers (a lookup sent in batches of 100 values)."""
        if len(parts) == 1:
            return parts[0]
        aircraft = [a for p in parts for a in p.aircraft]
        nows = [p.now for p in parts if p.now is not None]
        ctimes = [p.ctime for p in parts if p.ctime is not None]
        ptimes = [p.ptime for p in parts if p.ptime is not None]
        last = parts[-1] if parts else None
        raw: JSON = {
            "ac": [a.raw for a in aircraft],
            "msg": last.msg if last else None,
            "now": max(nows) if nows else None,
            "total": len(aircraft),
            "ctime": max(ctimes) if ctimes else None,
            "ptime": sum(ptimes) if ptimes else None,
        }
        return cls(
            aircraft=aircraft,
            msg=raw["msg"],
            now=raw["now"],
            total=len(aircraft),
            ctime=raw["ctime"],
            ptime=raw["ptime"],
            limits=last.limits if last else None,
            raw=raw,
        )

    @property
    def now_datetime(self) -> Optional[datetime]:
        """``now`` as an aware ``datetime`` in UTC."""
        return _ms_to_datetime(self.now)

    @property
    def first(self) -> Optional[Aircraft]:
        """The first aircraft, or ``None`` when the answer is empty (e.g. ``closest()``)."""
        return self.aircraft[0] if self.aircraft else None

    def __iter__(self) -> Iterator[Aircraft]:
        return iter(self.aircraft)

    def __len__(self) -> int:
        return len(self.aircraft)

    def __getitem__(self, index: int) -> Aircraft:
        return self.aircraft[index]

    def __bool__(self) -> bool:
        return bool(self.aircraft)


# ------------------------------------------------------------------- history
#
# Tracks (``trace/hex/...``) go back to 2024-01-01; flight lists (``flights/...``) exist
# from 2026-12-12. Field names in ``raw`` are the API's own.


def _strings(value: Any) -> List[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _obj(value: Any) -> JSON:
    return dict(value) if isinstance(value, Mapping) else {}


#: A time as the API sends it in flight lists: milliseconds since the epoch, or a string.
TimeValue = Union[int, float, str, None]


def _time_value(value: Any) -> TimeValue:
    if isinstance(value, bool):
        return None
    return value if isinstance(value, (int, float, str)) else None


def to_datetime(value: TimeValue) -> Optional[datetime]:
    """A time from the API as an aware UTC ``datetime``: milliseconds (or seconds) since the
    epoch, or an ISO 8601 string. ``None`` when it can't be read."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        seconds = value / 1000.0 if abs(value) > 1e11 else float(value)
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class TraceDays:
    """``trace/hex/{hex}``: the UTC days with a recorded track for one aircraft."""

    hex: str
    dates: List[str]
    """``YYYY-MM-DD``, in the order the API sends them (oldest first)."""
    total: int
    max_days: Optional[int]
    """How many days back the key's plan reaches; ``None`` = no limit."""
    history_since: Optional[str]
    """The first day the history covers, e.g. ``"2024-01-01"``."""
    msg: Optional[str]
    now: Optional[int]
    ctime: Optional[int]
    ptime: Optional[int]
    limits: Optional[Limits] = field(default=None, compare=False)
    raw: JSON = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_json(cls, data: Mapping[str, Any], limits: Optional[Limits] = None) -> "TraceDays":
        dates = _strings(data.get("dates"))
        total = _int(data.get("total"))
        return cls(
            hex=str(data.get("hex", "")),
            dates=dates,
            total=total if total is not None else len(dates),
            max_days=_int(data.get("max_days")),
            history_since=_str(data.get("history_since")),
            msg=_str(data.get("msg")),
            now=_int(data.get("now")),
            ctime=_int(data.get("ctime")),
            ptime=_int(data.get("ptime")),
            limits=limits,
            raw=dict(data),
        )

    @property
    def first(self) -> Optional[str]:
        return min(self.dates) if self.dates else None

    @property
    def last(self) -> Optional[str]:
        return max(self.dates) if self.dates else None

    def __iter__(self) -> Iterator[str]:
        return iter(self.dates)

    def __len__(self) -> int:
        return len(self.dates)


@dataclass(frozen=True)
class TrackPoint:
    """One point of a day's track. Units: feet, knots, degrees, feet per minute."""

    time_ms: Optional[int]
    """``now``: milliseconds since the epoch."""
    lat: Optional[float]
    lon: Optional[float]
    altitude: Altitude
    """``alt_baro``: feet, or ``"ground"``."""
    ground_speed: Optional[float]
    track: Optional[float]
    source: Optional[str]
    """``type``: e.g. ``adsb_icao``, ``mlat``."""
    geom_altitude: Optional[float]
    vertical_rate: Optional[float]
    """``baro_rate`` (or ``geom_rate`` when absent)."""
    ias: Optional[float]
    roll: Optional[float]
    callsign: Optional[str]
    squawk: Optional[str]
    category: Optional[str]
    emergency: Optional[str]
    stale: bool
    new_leg: bool
    """True on the first point of a new leg."""
    raw: JSON = field(repr=False, compare=False)

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "TrackPoint":
        flight = _str(data.get("flight"))
        rate = _num(data.get("baro_rate"))
        return cls(
            time_ms=_int(data.get("now")),
            lat=_num(data.get("lat")),
            lon=_num(data.get("lon")),
            altitude=_altitude(data.get("alt_baro")),
            ground_speed=_num(data.get("gs")),
            track=_num(data.get("track")),
            source=_str(data.get("type")),
            geom_altitude=_num(data.get("alt_geom")),
            vertical_rate=rate if rate is not None else _num(data.get("geom_rate")),
            ias=_num(data.get("ias")),
            roll=_num(data.get("roll")),
            callsign=(flight.strip() or None) if flight else None,
            squawk=_str(data.get("squawk")),
            category=_str(data.get("category")),
            emergency=_str(data.get("emergency")),
            stale=data.get("stale") is True,
            new_leg=data.get("new_leg") is True,
            raw=dict(data),
        )

    @property
    def time(self) -> Optional[datetime]:
        return _ms_to_datetime(self.time_ms)

    @property
    def on_ground(self) -> bool:
        return self.altitude == "ground"

    def get(self, key: str, default: Any = None) -> Any:
        return self.raw.get(key, default)


@dataclass(frozen=True)
class Track:
    """``trace/hex/{hex}/{date}``: one aircraft's track for one UTC day.

    A day without a track is an empty ``Track`` (``points == []``), not an error.
    """

    hex: str
    registration: Optional[str]
    icao_type: Optional[str]
    description: Optional[str]
    year: Optional[str]
    db_flags: int
    date: Optional[str]
    points: List[TrackPoint] = field(repr=False)
    total: int
    msg: Optional[str]
    now: Optional[int]
    ctime: Optional[int]
    ptime: Optional[int]
    limits: Optional[Limits] = field(default=None, compare=False)
    raw: JSON = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_json(cls, data: Mapping[str, Any], limits: Optional[Limits] = None) -> "Track":
        pts = data.get("points")
        points = [TrackPoint.from_json(p) for p in pts if isinstance(p, Mapping)] if isinstance(pts, list) else []
        total = _int(data.get("total"))
        return cls(
            hex=str(data.get("hex", "")),
            registration=_str(data.get("r")),
            icao_type=_str(data.get("t")),
            description=_str(data.get("desc")),
            year=_str(data.get("year")),
            db_flags=_int(data.get("dbFlags")) or 0,
            date=_str(data.get("date")),
            points=points,
            total=total if total is not None else len(points),
            msg=_str(data.get("msg")),
            now=_int(data.get("now")),
            ctime=_int(data.get("ctime")),
            ptime=_int(data.get("ptime")),
            limits=limits,
            raw=dict(data),
        )

    @property
    def military(self) -> bool:
        return bool(self.db_flags & MILITARY)

    def legs(self) -> List[List[TrackPoint]]:
        """The points split into legs: a new leg starts at each point with ``new_leg``."""
        legs: List[List[TrackPoint]] = []
        for p in self.points:
            if not legs or p.new_leg:
                legs.append([])
            legs[-1].append(p)
        return legs

    def __iter__(self) -> Iterator[TrackPoint]:
        return iter(self.points)

    def __len__(self) -> int:
        return len(self.points)

    def __getitem__(self, index: int) -> TrackPoint:
        return self.points[index]

    def __bool__(self) -> bool:
        return bool(self.points)


@dataclass(frozen=True)
class Airport:
    """The departure or arrival end of a flight, as the API matched it."""

    airport: Optional[str]
    """ICAO code, e.g. ``KJFK``."""
    iata: Optional[str]
    name: Optional[str]
    country: Optional[str]
    time: TimeValue
    """As sent by the API; ``to_datetime()`` reads milliseconds or ISO 8601."""
    match: Optional[str]
    """How the airport was matched: ``ground``, ``low`` or ``approach``."""
    raw: JSON = field(repr=False, compare=False)

    @classmethod
    def from_json(cls, data: Any) -> Optional["Airport"]:
        if not isinstance(data, Mapping):
            return None
        return cls(
            airport=_str(data.get("airport")),
            iata=_str(data.get("iata")),
            name=_str(data.get("name")),
            country=_str(data.get("country")),
            time=_time_value(data.get("time")),
            match=_str(data.get("match")),
            raw=dict(data),
        )

    @property
    def code(self) -> Optional[str]:
        """The IATA code when there is one, else the ICAO code."""
        return self.iata or self.airport


@dataclass(frozen=True)
class Flight:
    """One flight of a flight list."""

    hex: str
    registration: Optional[str]
    icao_type: Optional[str]
    callsign: Optional[str]
    origin: Optional[Airport]
    """``from``; ``None`` when no departure airport was matched."""
    destination: Optional[Airport]
    """``to``; ``None`` when no arrival airport was matched."""
    first_seen: TimeValue
    last_seen: TimeValue
    duration_min: Optional[float]
    date: Optional[str]
    raw: JSON = field(repr=False, compare=False)

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "Flight":
        flight = _str(data.get("flight"))
        return cls(
            hex=str(data.get("hex", "")),
            registration=_str(data.get("r")),
            icao_type=_str(data.get("t")),
            callsign=(flight.strip() or None) if flight else None,
            origin=Airport.from_json(data.get("from")),
            destination=Airport.from_json(data.get("to")),
            first_seen=_time_value(data.get("first_seen")),
            last_seen=_time_value(data.get("last_seen")),
            duration_min=_num(data.get("duration_min")),
            date=_str(data.get("date")),
            raw=dict(data),
        )

    def get(self, key: str, default: Any = None) -> Any:
        return self.raw.get(key, default)


@dataclass(frozen=True)
class Coverage:
    """The days a flight list covers, and the days inside it with no data."""

    start: Optional[str]
    """``from``."""
    end: Optional[str]
    """``to``."""
    missing: List[str]

    @classmethod
    def from_json(cls, data: Any) -> Optional["Coverage"]:
        if not isinstance(data, Mapping):
            return None
        return cls(start=_str(data.get("from")), end=_str(data.get("to")), missing=_strings(data.get("missing")))


@dataclass(frozen=True)
class FlightList:
    """A ``flights/...`` answer: the flights, what they cover and a summary."""

    flights: List[Flight] = field(repr=False)
    coverage: Optional[Coverage]
    summary: JSON
    """``summary``: ``flights``, ``minutes``, ``airports``, as sent."""
    usual: List[Any]
    """``usual``: the usual routes (``flights/callsign`` only), as sent."""
    msg: Optional[str]
    now: Optional[int]
    limits: Optional[Limits] = field(default=None, compare=False)
    raw: JSON = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_json(cls, data: Mapping[str, Any], limits: Optional[Limits] = None) -> "FlightList":
        items = data.get("flights")
        if not isinstance(items, list):
            # Not "flights": the first list of flight-shaped objects in the answer.
            items = next((v for v in data.values() if isinstance(v, list) and v
                          and all(isinstance(x, Mapping) and "first_seen" in x for x in v)), [])
        usual = data.get("usual")
        return cls(
            flights=[Flight.from_json(f) for f in items if isinstance(f, Mapping)],
            coverage=Coverage.from_json(data.get("coverage")),
            summary=_obj(data.get("summary")),
            usual=list(usual) if isinstance(usual, list) else [],
            msg=_str(data.get("msg")),
            now=_int(data.get("now")),
            limits=limits,
            raw=dict(data),
        )

    def __iter__(self) -> Iterator[Flight]:
        return iter(self.flights)

    def __len__(self) -> int:
        return len(self.flights)

    def __getitem__(self, index: int) -> Flight:
        return self.flights[index]

    def __bool__(self) -> bool:
        return bool(self.flights)
