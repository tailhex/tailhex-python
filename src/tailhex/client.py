"""The client: one ``Client`` with a method per API route. Standard library only.

Every route is a GET under ``https://api.tailhex.com/api/aircraft/v2/``. The live routes
answer ``{"ac": [...], "msg", "now", "total", "ctime", "ptime"}`` (``AircraftList``); the
history routes answer a day list (``TraceDays``), a day's track (``Track``) or a flight list
(``FlightList``).

Adding a route: a model in ``models.py`` for its answer, a method here that builds the path
and calls ``self._get()``, a command in ``cli.py``, a fixture and tests. Only routes that are
live belong here.
"""

from __future__ import annotations

import gzip
import http.client
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple, Union

from ._version import __version__
from .errors import (
    ApiError,
    AuthError,
    RateLimitError,
    ServerError,
    ServiceUnavailableError,
    TransportError,
    error_from_response,
    header,
    retry_after,
)
from .models import AircraftList, FlightList, Limits, TraceDays, Track

BASE_URL = "https://api.tailhex.com/api/aircraft/v2"
#: The environment variable read when no key is passed.
API_KEY_ENV = "TAILHEX_API_KEY"
#: Where to request a Free key.
KEY_URL = "https://tailhex.com/api/#key"
#: The header the key goes in (the API also accepts X-Api-Key and X-RapidAPI-Key).
KEY_HEADER = "api-auth"
USER_AGENT = f"tailhex-python/{__version__}"
DEFAULT_TIMEOUT = 30.0
#: The most comma-separated values one lookup request accepts.
MAX_VALUES_PER_REQUEST = 100
#: The ICAO address used by ``usage()``: valid, never assigned, so the answer is empty.
_EMPTY_LOOKUP = "000000"

Number = Union[int, float]
#: A UTC day: a ``date``, a ``datetime`` (converted to UTC) or ``"YYYY-MM-DD"``.
Day = Union[date, datetime, str]
Values = Union[str, int, Iterable[Union[str, int]]]
#: Called before each retry with (retry number from 1, seconds to wait, reason).
RetryHook = Callable[[int, float, str], None]

_HEX = re.compile(r"~?[0-9a-f]{6}")
_SQUAWK = re.compile(r"[0-7]{4}")
_TYPE = re.compile(r"[A-Z0-9]{2,4}")
_TEXT = re.compile(r"[A-Z0-9][A-Z0-9-]{0,15}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_HISTORY_HEX = re.compile(r"[0-9a-f]{6}")
#: IATA (3 characters) or ICAO (4); a longer code is passed on for the API to decide.
_AIRPORT = re.compile(r"[A-Z0-9]{3}|[A-Z0-9][A-Z0-9-]{3,9}")
#: The most days ``from``-``to`` may cover in one flight-list request (both days included).
MAX_FLIGHT_DAYS = 31
#: The directions of ``flights_at_airport()``.
DIRECTIONS = ("departures", "arrivals")


@dataclass(frozen=True)
class Response:
    """A successful answer as received: parsed JSON, headers and the plan's limits."""

    data: Any
    headers: Dict[str, str] = field(repr=False)
    limits: Optional[Limits]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: the key header would go with it."""

    def redirect_request(self, req: urllib.request.Request, fp: Any, code: int, msg: str,
                         headers: Any, newurl: str) -> Optional[urllib.request.Request]:
        return None


def _send(opener: urllib.request.OpenerDirector, url: str, headers: Mapping[str, str],
          timeout: float) -> Tuple[int, Dict[str, str], bytes]:
    """One GET: (status, headers, decoded body), for error statuses too."""
    request = urllib.request.Request(url, headers=dict(headers), method="GET")
    where = url.split("?")[0]
    try:
        with opener.open(request, timeout=timeout) as response:
            status, resp_headers, raw = response.status, dict(response.headers.items()), response.read()
    except urllib.error.HTTPError as e:
        status, resp_headers = e.code, dict(e.headers.items()) if e.headers else {}
        try:
            raw = e.read()
        except (OSError, http.client.HTTPException):
            raw = b""
        finally:
            e.close()
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        reason = getattr(e, "reason", None) or e
        raise TransportError(f"GET {where}: {reason}") from e
    if (header(resp_headers, "Content-Encoding") or "").lower() == "gzip":
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError) as e:
            raise TransportError(f"GET {where}: unreadable gzip body") from e
    return status, resp_headers, raw


class Client:
    """A client for the Tailhex API (``https://api.tailhex.com/api/aircraft/v2``).

    >>> from tailhex import Client
    >>> client = Client()  # the key from TAILHEX_API_KEY
    >>> for a in client.near(40.6413, -73.7781, 10):  # 10 nm around New York JFK
    ...     print(a.callsign, a.registration, a.icao_type, a.altitude, a.distance_nm)

    Args:
        api_key: the key (it starts with ``th_``); by default the ``TAILHEX_API_KEY``
            environment variable. A Free key: https://tailhex.com/api/#key
        base_url: the API's base URL.
        timeout: seconds to wait for each answer.
        retries: how many times to send a request again after a 429 per-minute limit, a 503
            or another 5xx, or a network error. 0 never retries. Other 4xx are never retried,
            and neither is the monthly quota.
        backoff: the first wait in seconds when the answer has no ``Retry-After``; it
            doubles at each retry (1, 2, 4, 8 by default). ``Retry-After`` is always honoured.
        max_retry_wait: never wait longer than this many seconds for one retry: a longer
            ``Retry-After`` raises at once, with ``retry_after`` on the exception.
        user_agent: your app's name and version, e.g. ``"my-app/1.0"``; it goes before
            ``tailhex-python/<version>`` in the User-Agent header.
        on_retry: called before each retry with (retry number, seconds to wait, reason).

    Every method sends one request (a lookup with more than 100 values, one per 100) and
    raises a ``TailhexError`` subclass on failure. ``limits`` holds the plan and usage
    reported by the last answer.
    """

    def __init__(self, api_key: Optional[str] = None, *, base_url: str = BASE_URL,
                 timeout: float = DEFAULT_TIMEOUT, retries: int = 3, backoff: float = 1.0,
                 max_retry_wait: float = 60.0, user_agent: Optional[str] = None,
                 on_retry: Optional[RetryHook] = None) -> None:
        key = (api_key if api_key is not None else os.environ.get(API_KEY_ENV, "")).strip()
        if not key:
            raise AuthError(f"no API key: pass Client(api_key=...) or set {API_KEY_ENV}. "
                            f"A Free key takes an email address: {KEY_URL}")
        if retries < 0:
            raise ValueError("retries must be 0 or more")
        self._api_key = key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff
        self.max_retry_wait = max_retry_wait
        self.user_agent = f"{user_agent.strip()} {USER_AGENT}" if user_agent and user_agent.strip() else USER_AGENT
        self.on_retry = on_retry
        #: The plan and usage reported by the last answer (``X-Tailhex-*`` headers).
        self.limits: Optional[Limits] = None
        self._opener = urllib.request.build_opener(_NoRedirect)
        self._sleep: Callable[[float], None] = time.sleep

    def __repr__(self) -> str:
        return f"Client(base_url={self.base_url!r})"

    # ------------------------------------------------------------ geographic

    def near(self, lat: Number, lon: Number, radius_nm: Number) -> AircraftList:
        """Every aircraft within ``radius_nm`` nautical miles of a point.

        ``/lat/{lat}/lon/{lon}/dist/{nm}``. Each aircraft has ``distance_nm`` and ``bearing``
        from the point. The largest radius depends on the plan (Free 250 nm, Solo 500 nm,
        Crew and Operator no limit); above it the API answers ``RadiusError``.
        """
        lat_s, lon_s, nm = _point(lat, lon, radius_nm)
        return self._aircraft(f"/lat/{lat_s}/lon/{lon_s}/dist/{nm}")

    def point(self, lat: Number, lon: Number, radius_nm: Number) -> AircraftList:
        """The same answer as ``near()``, from the ``/point/{lat}/{lon}/{nm}`` route."""
        lat_s, lon_s, nm = _point(lat, lon, radius_nm)
        return self._aircraft(f"/point/{lat_s}/{lon_s}/{nm}")

    def closest(self, lat: Number, lon: Number, radius_nm: Number) -> AircraftList:
        """Only the aircraft closest to a point, within ``radius_nm``: ``.first``, or an empty list.

        ``/closest/{lat}/{lon}/{nm}``.
        """
        lat_s, lon_s, nm = _point(lat, lon, radius_nm)
        return self._aircraft(f"/closest/{lat_s}/{lon_s}/{nm}")

    # --------------------------------------------------------------- lookups

    def by_hex(self, *hexes: Values) -> AircraftList:
        """Aircraft by ICAO hex address, e.g. ``by_hex("a33eb5")`` or ``by_hex("a33eb5", "add376")``.

        ``/hex/{hex}[,...]``. An aircraft not seen now comes with its last known position
        if it was seen in the last 48 hours. No match: an empty list.
        """
        return self._lookup("hex", _hex_values(hexes))

    def by_icao(self, *hexes: Values) -> AircraftList:
        """Like ``by_hex()``, from the ``/icao/{hex}[,...]`` route."""
        return self._lookup("icao", _hex_values(hexes))

    def by_callsign(self, *callsigns: Values) -> AircraftList:
        """Aircraft by callsign as broadcast, e.g. ``"JBU182"`` (case and spaces ignored)."""
        return self._lookup("callsign", _text_values(callsigns, "callsign"))

    def by_registration(self, *registrations: Values) -> AircraftList:
        """Aircraft by registration, e.g. the tail number (N-number) ``"N990JL"``."""
        return self._lookup("registration", _text_values(registrations, "registration"))

    def by_squawk(self, *codes: Values) -> AircraftList:
        """Aircraft squawking a transponder code, e.g. ``7700`` (emergency), ``7600``, ``7500``."""
        return self._lookup("sqk", _squawk_values(codes))

    def by_type(self, *designators: Values) -> AircraftList:
        """Aircraft of an ICAO type designator, e.g. ``"B738"``, ``"B38M"``, ``"C172"``."""
        return self._lookup("type", _type_values(designators))

    # ------------------------------------------------------------ categories

    def military(self) -> AircraftList:
        """Aircraft flagged as military (``/mil``)."""
        return self._aircraft("/mil")

    def pia(self) -> AircraftList:
        """Aircraft on the FAA PIA program (``/pia``). Needs the LADD/PIA add-on, else ``AddonRequiredError``."""
        return self._aircraft("/pia")

    def ladd(self) -> AircraftList:
        """Aircraft on the FAA LADD program (``/ladd``). Needs the LADD/PIA add-on, else ``AddonRequiredError``."""
        return self._aircraft("/ladd")

    # --------------------------------------------------------------- history
    #
    # Tracks go back to 2024-01-01; flight lists start on 2026-12-12. Only a 200 counts as a
    # request; on the Free plan, history requests also have a daily cap (HistoryDailyCapError,
    # never retried).

    def trace_days(self, hex_address: str) -> TraceDays:
        """The UTC days with a recorded track for one aircraft (``trace/hex/{hex}``)."""
        return TraceDays.from_json(*self._object(f"/trace/hex/{_history_hex(hex_address)}"))

    def trace(self, hex_address: str, day: Day) -> Track:
        """One aircraft's track for one UTC day (``trace/hex/{hex}/{YYYY-MM-DD}``).

        A day without a track is an empty ``Track``, not an error. A day before the history
        starts raises ``HistoryStartError``.
        """
        return Track.from_json(*self._object(f"/trace/hex/{_history_hex(hex_address)}/{_day(day, 'day')}"))

    def flights_by_hex(self, hex_address: str, start: Optional[Day] = None,
                       end: Optional[Day] = None) -> FlightList:
        """One aircraft's flights, newest first (``flights/hex/{hex}?from=&to=``).

        ``start`` and ``end`` are both included, at most 31 days apart. Only ``end``: the 7
        days ending there; only ``start``: 7 days from there; neither: the last 7 days with a
        flight list. The answer lists the newest 500 flights (``total`` counts them all).
        """
        return self._flights(f"/flights/hex/{_history_hex(hex_address)}", _window(start, end))

    def flights_by_registration(self, registration: str, start: Optional[Day] = None,
                                end: Optional[Day] = None) -> FlightList:
        """The same as ``flights_by_hex()``, by registration, e.g. ``"N990JL"``
        (``flights/registration/{reg}?from=&to=``)."""
        reg = _one(_text_values((registration,), "registration"), "registration")
        return self._flights(f"/flights/registration/{urllib.parse.quote(reg, safe='')}", _window(start, end))

    def flights_by_callsign(self, callsign: str, days: Optional[int] = None) -> FlightList:
        """A callsign's flights over the last ``days`` days (1-14, default 7), newest first, with
        its ``usual`` routes (``flights/callsign/{callsign}?days=``). An airline's IATA flight
        number (``"B6182"``) is also tried in its ICAO form; ``callsign`` on the answer is the
        form that matched, ``tried`` the forms tried when none did."""
        cs = _one(_text_values((callsign,), "callsign"), "callsign")
        if days is not None and (isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 14):
            raise ValueError(f"days must be a whole number from 1 to 14, not {days!r}")
        return self._flights(f"/flights/callsign/{urllib.parse.quote(cs, safe='')}",
                             {"days": None if days is None else str(days)})

    def flights_at_airport(self, airport: str, direction: Optional[str] = None,
                           day: Optional[Day] = None) -> FlightList:
        """One UTC day's departures or arrivals at an airport, in time order
        (``flights/airport/{code}?type=&date=``).

        ``airport`` is an ICAO (``KJFK``) or IATA (``JFK``) code; ``direction`` is
        ``"departures"`` (the API's default) or ``"arrivals"``; ``day`` defaults to the last day
        with a flight list. An unknown code, or a day without a flight list, raises ``NoDataError``.
        """
        code = "".join(str(airport).split()).upper()
        if not _AIRPORT.fullmatch(code):
            raise ValueError(f"an airport is an ICAO (KJFK) or IATA (JFK) code, not {airport!r}")
        if direction is not None and direction not in DIRECTIONS:
            raise ValueError(f"direction is 'departures' or 'arrivals', not {direction!r}")
        return self._flights(f"/flights/airport/{code}", {"type": direction, "date": _opt_day(day, "day")})

    # ----------------------------------------------------------------- other

    def usage(self) -> Limits:
        """The key's plan and this month's usage, from one request that matches no aircraft.

        The request counts as one against the monthly quota.
        """
        answer = self._get(f"/icao/{_EMPTY_LOOKUP}")
        if answer.limits is None:
            raise ApiError("the answer carried no X-Tailhex-* headers", status=200, headers=answer.headers)
        return answer.limits

    def get(self, path: str) -> Response:
        """A GET on any path under the base URL, e.g. ``get("/mil")``: the parsed JSON and limits.

        For routes this version does not wrap yet. Errors and retries as in the other methods.
        """
        return self._get("/" + path.lstrip("/"))

    # ------------------------------------------------------------- internals

    def _object(self, path: str, params: Optional[Mapping[str, Optional[str]]] = None
                ) -> Tuple[Dict[str, Any], Optional[Limits]]:
        """A GET whose answer must be a JSON object: (the object, that answer's limits)."""
        answer = self._get(path, params)
        if not isinstance(answer.data, dict):
            raise ApiError(f"unexpected answer: a JSON object was expected, got {type(answer.data).__name__}",
                           status=200, headers=answer.headers, limits=answer.limits)
        return answer.data, answer.limits

    def _aircraft(self, path: str) -> AircraftList:
        return AircraftList.from_json(*self._object(path))

    def _flights(self, path: str, params: Mapping[str, Optional[str]]) -> FlightList:
        return FlightList.from_json(*self._object(path, params))

    def _lookup(self, route: str, values: List[str]) -> AircraftList:
        parts = []
        for start in range(0, len(values), MAX_VALUES_PER_REQUEST):
            chunk = values[start:start + MAX_VALUES_PER_REQUEST]
            parts.append(self._aircraft(f"/{route}/" + ",".join(urllib.parse.quote(v, safe="") for v in chunk)))
        return AircraftList.merge(parts)

    def _retry_delay(self, error: ApiError, attempt: int) -> Optional[float]:
        """Seconds to wait before sending again, or None to raise now."""
        backoff = self.backoff * (2 ** attempt)
        if isinstance(error, ServiceUnavailableError) and error.code == "history-unavailable" \
                and error.retry_after is None:
            return None  # sent without a Retry-After: "try again shortly", the caller's call
        if isinstance(error, (RateLimitError, ServiceUnavailableError)):
            delay = error.retry_after if error.retry_after is not None else backoff
        elif isinstance(error, ServerError):
            delay = max(backoff, retry_after(error.headers) or 0.0)
        else:
            return None  # 400, 401, 403, 404, the monthly quota: the same request fails again
        return delay if delay <= self.max_retry_wait else None

    def _wait(self, attempt: int, delay: float, reason: str) -> None:
        if self.on_retry is not None:
            self.on_retry(attempt + 1, delay, reason)
        if delay > 0:
            self._sleep(delay)

    def _get(self, path: str, params: Optional[Mapping[str, Optional[str]]] = None) -> Response:
        url = self.base_url + path
        query = {k: v for k, v in (params or {}).items() if v is not None}
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {
            KEY_HEADER: self._api_key,
            "User-Agent": self.user_agent,
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        }
        attempt = 0
        while True:
            try:
                status, resp_headers, raw = _send(self._opener, url, headers, self.timeout)
            except TransportError as exc:
                delay = self.backoff * (2 ** attempt)
                if attempt >= self.retries or delay > self.max_retry_wait:
                    raise
                self._wait(attempt, delay, str(exc))
                attempt += 1
                continue
            limits = Limits.from_headers(resp_headers)
            if limits is not None:
                self.limits = limits
            if 200 <= status < 300:
                return Response(_json(raw, path), resp_headers, limits)
            error = error_from_response(status, resp_headers, raw, limits)
            delay_or_none = self._retry_delay(error, attempt) if attempt < self.retries else None
            if delay_or_none is None:
                raise error
            self._wait(attempt, delay_or_none, f"HTTP {status}: {error.message}")
            attempt += 1


# ------------------------------------------------------------------ helpers

def _json(raw: bytes, path: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise TransportError(f"GET {path}: the answer is not JSON: {raw[:120]!r}") from e


def _fmt(value: Number, name: str) -> str:
    """A number for a URL path: no exponent, at most 6 decimals."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, not {value!r}")
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number, not {value!r}")
    if float(value).is_integer():
        return str(int(value))
    return ("%.6f" % value).rstrip("0").rstrip(".")


def _point(lat: Number, lon: Number, radius_nm: Number) -> Tuple[str, str, str]:
    lat_s, lon_s, nm = _fmt(lat, "lat"), _fmt(lon, "lon"), _fmt(radius_nm, "radius_nm")
    if not -90 <= float(lat) <= 90:
        raise ValueError(f"lat must be within -90..90, not {lat!r}")
    if not -180 <= float(lon) <= 180:
        raise ValueError(f"lon must be within -180..180, not {lon!r}")
    if not float(radius_nm) > 0:
        raise ValueError(f"radius_nm must be above 0 nautical miles, not {radius_nm!r}")
    if nm == "0":
        raise ValueError(f"radius_nm is too small: {radius_nm!r} rounds to 0")
    return lat_s, lon_s, nm


def _flatten(values: Tuple[Values, ...]) -> List[str]:
    """Strings from str, int and iterable arguments; a string may hold comma-separated values."""
    out: List[str] = []
    for value in values:
        items: Iterable[Union[str, int]]
        if isinstance(value, (str, int)):
            items = [value]
        else:
            items = value
        for item in items:
            if isinstance(item, bool):
                raise TypeError(f"not a lookup value: {item!r}")
            if isinstance(item, int):
                out.append(str(item))
                continue
            out.extend(part.strip() for part in str(item).split(",") if part.strip())
    return out


def _one(values: List[str], what: str) -> str:
    if len(values) != 1:
        raise ValueError(f"one {what}, not {len(values)}")
    return values[0]


def _history_hex(value: str) -> str:
    """One ICAO address of 6 hex digits (the history routes take no non-ICAO ``~`` address)."""
    text = str(value).strip().lower()
    if not _HISTORY_HEX.fullmatch(text):
        raise ValueError(f"an ICAO hex address is 6 hex characters, e.g. a33eb5, not {value!r}")
    return text


def _window(start: Optional["Day"], end: Optional["Day"]) -> Dict[str, Optional[str]]:
    """``from``/``to`` of a flight list, checked as the API checks them (both days included)."""
    first, last = _opt_day(start, "start"), _opt_day(end, "end")
    if first and last:
        span = (date.fromisoformat(last) - date.fromisoformat(first)).days + 1
        if span < 1:
            raise ValueError(f"end ({last}) must not be before start ({first})")
        if span > MAX_FLIGHT_DAYS:
            raise ValueError(f"at most {MAX_FLIGHT_DAYS} days per request, both days included, not {span}")
    return {"from": first, "to": last}


def _day(value: Day, name: str) -> str:
    """A UTC day as ``YYYY-MM-DD``."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not _DAY.fullmatch(text):
        raise ValueError(f"{name} must be a date or YYYY-MM-DD, not {value!r}")
    try:
        date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{name} is not a real date: {value!r}") from None
    return text


def _opt_day(value: Optional[Day], name: str) -> Optional[str]:
    return None if value is None else _day(value, name)


def _require(values: List[str], what: str) -> List[str]:
    if not values:
        raise ValueError(f"at least one {what} is needed")
    return values


def _hex_values(values: Tuple[Values, ...]) -> List[str]:
    out = [v.lower() for v in _flatten(values)]
    for v in out:
        if not _HEX.fullmatch(v):
            raise ValueError(f"an ICAO hex address is 6 hex characters, e.g. a33eb5, not {v!r}")
    return _require(out, "ICAO hex address")


def _squawk_values(values: Tuple[Values, ...]) -> List[str]:
    out = []
    for value in values:
        if isinstance(value, int) and not isinstance(value, bool):
            value = f"{value:04d}"
        out.extend(_flatten((value,)))
    for v in out:
        if not _SQUAWK.fullmatch(v):
            raise ValueError(f"a squawk is 4 octal digits (0-7), e.g. 7700, not {v!r}")
    return _require(out, "squawk code")


def _type_values(values: Tuple[Values, ...]) -> List[str]:
    out = [v.upper() for v in _flatten(values)]
    for v in out:
        if not _TYPE.fullmatch(v):
            raise ValueError(f"an ICAO type designator is 2-4 letters or digits, e.g. B738, not {v!r}")
    return _require(out, "ICAO type designator")


def _text_values(values: Tuple[Values, ...], what: str) -> List[str]:
    out = [v.upper().replace(" ", "") for v in _flatten(values)]
    for v in out:
        if not _TEXT.fullmatch(v):
            raise ValueError(f"a {what} is letters, digits and hyphens (up to 16), not {v!r}")
    return _require(out, what)
