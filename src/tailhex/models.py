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
