"""The ``tailhex`` command: the Tailhex API from a terminal or a shell script.

    tailhex near 40.6413 -73.7781            # aircraft within 25 nm of New York JFK
    tailhex reg N990JL --json                # the raw API answer, for jq and scripts
    tailhex --help                           # every command, with examples

A table for people by default, ``--json`` for the API's own JSON. Errors go to stderr
(as JSON with ``--json``) and the exit code says what happened; see ``EXIT_CODES``.
Nothing is sent anywhere but the API requests you ask for.
"""

from __future__ import annotations

import argparse
import csv
import getpass
import io
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, NoReturn, Optional, Sequence, TextIO, Tuple, TypeVar

from ._version import __version__
from .client import API_KEY_ENV, BASE_URL, DIRECTIONS, KEY_URL, MAX_VALUES_PER_REQUEST, Client
from .config import ConfigError, config_path, load_key, readable_by_others, remove_key, save_key
from .errors import (
    AddonRequiredError,
    ApiError,
    AuthError,
    BadRequestError,
    HistoryDailyCapError,
    HistoryDepthError,
    HistoryStartError,
    NoDataError,
    NotFoundError,
    QuotaExceededError,
    RadiusError,
    RateLimitError,
    ServerError,
    ServiceUnavailableError,
    TailhexError,
    TransportError,
)
from .models import (Aircraft, AircraftList, Flight, FlightEnd, FlightList, Limits, TraceDays, Track, TrackPoint,
                     UsualRoute)

BASE_URL_ENV = "TAILHEX_BASE_URL"
ACCOUNT_URL = "https://tailhex.com/account/"
PLANS_URL = "https://tailhex.com/pricing/"
DOCS_URL = "https://tailhex.com/docs/"
CLI_AGENT = f"tailhex-cli/{__version__}"
#: What ``tailhex --version`` prints: unmistakable even where another program is called tailhex.
VERSION_TEXT = f"tailhex-python {__version__} (Tailhex API client)"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_NETWORK = 3
EXIT_AUTH = 4
EXIT_PLAN = 5
EXIT_RETRY_LATER = 6
EXIT_INTERRUPTED = 130

EXIT_CODES: Tuple[Tuple[int, str], ...] = (
    (EXIT_OK, "success (an empty result is a success too)"),
    (EXIT_ERROR, "any other error: a 5xx after retries, an unexpected answer"),
    (EXIT_USAGE, "wrong usage: bad arguments, a value the API refused (HTTP 400), or no data for that value "
                 "(HTTP 404 no-data: an unknown airport, a date without a flight list)"),
    (EXIT_NETWORK, "no answer: network, DNS, TLS or timeout, after retries"),
    (EXIT_AUTH, "no API key, or the API refused it (HTTP 401)"),
    (EXIT_PLAN, "a plan limit: radius above the plan, LADD/PIA add-on needed, history older than the plan "
                "reaches, monthly quota or the Free plan's daily history cap used up"),
    (EXIT_RETRY_LATER, "try again later: per-minute rate limit or API busy (HTTP 429/503), after retries"),
    (EXIT_INTERRUPTED, "interrupted (Ctrl-C)"),
)

DEFAULT_RADIUS_NM = 25.0
DEFAULT_ROWS = 50
MIN_WATCH_S = 1.0


# ---------------------------------------------------------------------------- errors


class CliError(Exception):
    """An error for the person or the script: a message, a hint and an exit code."""

    def __init__(self, message: str, *, exit_code: int = EXIT_ERROR, hint: Optional[str] = None,
                 docs: Optional[str] = None, kind: str = "error", status: Optional[int] = None,
                 code: Optional[str] = None, details: Optional[Mapping[str, Any]] = None) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code
        self.hint = hint
        self.docs = docs
        self.kind = kind
        self.status = status
        self.code = code
        self.details = dict(details or {})

    def as_json(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"type": self.kind, "message": self.message, "exit_code": self.exit_code}
        if self.status is not None:
            out["status"] = self.status
        if self.code:
            out["code"] = self.code
        if self.hint:
            out["hint"] = self.hint
        if self.docs:
            out["docs"] = self.docs
        if self.details:
            out["details"] = self.details
        return {"error": out}

    def as_text(self) -> str:
        lines = [f"tailhex: {self.message}"]
        if self.hint:
            lines.append(f"  {self.hint}")
        if self.docs:
            lines.append(f"  docs: {self.docs}")
        return "\n".join(lines)


def _usage(message: str) -> CliError:
    return CliError(message, exit_code=EXIT_USAGE, kind="usage", hint="tailhex <command> --help")


def _seconds(value: Optional[float]) -> str:
    if value is None:
        return "a few"
    return f"{value:g}"


def from_exception(exc: BaseException, key_source: Optional[str] = None) -> CliError:
    """The CliError for an exception raised by the client."""
    if isinstance(exc, CliError):
        return exc
    if isinstance(exc, ApiError):
        kind = type(exc).__name__
        common: Dict[str, Any] = {"docs": exc.docs_url, "kind": kind, "status": exc.status, "code": exc.code,
                                  "details": {k: v for k, v in exc.body.items() if k not in ("msg", "help", "code")}}
        if isinstance(exc, HistoryDailyCapError):
            per_day = f"the day's {exc.limit_per_day:,} history requests" if exc.limit_per_day else \
                "the day's history requests"
            who = {"key": "this key", "ip": "the Free keys of your IP address"}.get(exc.scope or "", "this key")
            until = f"until {exc.resets}" if exc.resets else "until 00:00 UTC"
            upgrade = f"; the {exc.upgrade_to} plan has no daily history cap" if exc.upgrade_to else ""
            return CliError(f"daily history cap reached (HTTP 429): {exc.message}", exit_code=EXIT_PLAN,
                            hint=f"{who} used up {per_day}; history requests are refused {until} (not counted "
                                 f"against your monthly quota){upgrade}. Plans: {exc.plans_url}", **common)
        if isinstance(exc, HistoryDepthError):
            reach = f"your plan reaches back {exc.max_days} days" if exc.max_days is not None else \
                "your plan does not reach that far back"
            asked = f", this asked for {exc.requested_days}" if exc.requested_days is not None else ""
            upgrade = f"; the {exc.upgrade_to} plan reaches it" if exc.upgrade_to else ""
            return CliError(f"older than your plan reaches (HTTP 403): {exc.message}", exit_code=EXIT_PLAN,
                            hint=f"{reach}{asked}{upgrade}. Plans: {exc.plans_url}", **common)
        if isinstance(exc, HistoryStartError):
            since = exc.history_since or "the first day of the history"
            return CliError(f"before the history starts (HTTP 400): {exc.message}", exit_code=EXIT_USAGE,
                            hint=f"the history starts on {since}", **common)
        if isinstance(exc, NoDataError):
            av = exc.available or {}
            hint = (f"flight lists exist from {av.get('from')} to {av.get('to')}" if av else
                    "check the airport code (ICAO like KJFK, or IATA like JFK) and the date")
            return CliError(f"no data (HTTP 404): {exc.message}", exit_code=EXIT_USAGE, hint=hint, **common)
        if isinstance(exc, AuthError):
            if exc.status is None:
                return CliError("no API key", exit_code=EXIT_AUTH, kind=kind,
                                hint=f"run `tailhex login`, or set {API_KEY_ENV}. A Free key: {KEY_URL}",
                                docs=exc.docs_url)
            source = key_source or "the configured key"
            return CliError(f"the API refused the key from {source} (HTTP 401): {exc.message}",
                            exit_code=EXIT_AUTH,
                            hint="Tailhex keys start with th_. Run `tailhex login` to save a new one; "
                                 f"lost keys are replaced from {ACCOUNT_URL}", **common)
        if isinstance(exc, RadiusError):
            limit = exc.max_radius_nm
            hint = (f"your plan allows up to {limit:g} nm: use --radius {limit:g} or less. Plans: {exc.plans_url}"
                    if limit is not None else f"use a smaller radius. Plans: {exc.plans_url}")
            return CliError(f"radius above your plan (HTTP 403): {exc.message}", exit_code=EXIT_PLAN,
                            hint=hint, **common)
        if isinstance(exc, AddonRequiredError):
            return CliError(f"LADD/PIA add-on needed (HTTP 403): {exc.message}", exit_code=EXIT_PLAN,
                            hint=f"the add-on is available on the Crew and Operator plans: {exc.plans_url}", **common)
        if isinstance(exc, QuotaExceededError):
            until = f" until {exc.resets}" if exc.resets else " until next month"
            return CliError(f"monthly quota used up (HTTP 429): {exc.message}", exit_code=EXIT_PLAN,
                            hint=f"requests are refused{until}. Plans: {exc.plans_url}", **common)
        if isinstance(exc, RateLimitError):
            per_min = f" ({exc.limit_per_min} requests/minute on your plan)" if exc.limit_per_min else ""
            return CliError(f"rate limit{per_min} (HTTP 429): {exc.message}", exit_code=EXIT_RETRY_LATER,
                            hint=f"wait {_seconds(exc.retry_after)} seconds, then go on at a steadier pace", **common)
        if isinstance(exc, ServiceUnavailableError):
            what = {"plan-priority": "deferred by plan priority",
                    "history-unavailable": "history is unavailable right now"}.get(exc.code or "", "the API is busy")
            if exc.code == "history-unavailable" and exc.retry_after is None:
                hint = "try again shortly, waiting longer each time (for example 10, 30, then 60 seconds)"
            else:
                hint = f"try again in {_seconds(exc.retry_after)} seconds"
            return CliError(f"{what} (HTTP 503): {exc.message}", exit_code=EXIT_RETRY_LATER,
                            hint=hint + "; not counted against your monthly quota", **common)
        if isinstance(exc, BadRequestError):
            return CliError(f"the API refused a value (HTTP 400): {exc.message}", exit_code=EXIT_USAGE, **common)
        if isinstance(exc, NotFoundError):
            return CliError(f"unknown route (HTTP 404): {exc.message}", exit_code=EXIT_ERROR,
                            hint="this version of tailhex may be out of date: pip install -U tailhex", **common)
        if isinstance(exc, ServerError):
            return CliError(f"server error (HTTP {exc.status}): {exc.message}", exit_code=EXIT_ERROR,
                            hint="a temporary problem on the API's side: try again shortly", **common)
        status = f" (HTTP {exc.status})" if exc.status is not None else ""
        return CliError(f"{exc.message}{status}", exit_code=EXIT_ERROR, **common)
    if isinstance(exc, TransportError):
        return CliError(f"no answer from the API: {exc}", exit_code=EXIT_NETWORK, kind="TransportError",
                        hint="check the network connection and try again")
    if isinstance(exc, ConfigError):
        return CliError(str(exc), exit_code=EXIT_ERROR, kind="ConfigError")
    if isinstance(exc, (ValueError, TypeError)):
        return _usage(str(exc))
    return CliError(f"{type(exc).__name__}: {exc}", exit_code=EXIT_ERROR, kind="internal",
                    hint="please report it: https://github.com/tailhex/tailhex-python/issues")


# --------------------------------------------------------------------------- context


class Ctx:
    """What every command needs: the arguments, the environment, the streams, the client."""

    def __init__(self, args: argparse.Namespace, env: Mapping[str, str], out: TextIO, err: TextIO,
                 stdin: TextIO) -> None:
        self.args = args
        self.env = env
        self.out = out
        self.err = err
        self.stdin = stdin
        self.json = bool(getattr(args, "json", False))
        self.base_url = (env.get(BASE_URL_ENV) or BASE_URL).rstrip("/")
        self.sleep: Callable[[float], None] = time.sleep
        self.key_source: Optional[str] = None
        self._client: Optional[Client] = None

    @property
    def tty(self) -> bool:
        return bool(getattr(self.out, "isatty", lambda: False)())

    def key(self) -> str:
        env_key = (self.env.get(API_KEY_ENV) or "").strip()
        if env_key:
            self.key_source = API_KEY_ENV
            return env_key
        path = config_path(self.env)
        saved = load_key(self.env)
        if saved:
            self.key_source = str(path)
            if readable_by_others(path):
                self.note(f"warning: {path} is readable by other users; run: chmod 600 {path}")
            return saved
        raise AuthError(f"no API key: run `tailhex login`, or set {API_KEY_ENV}")

    def client(self, key: Optional[str] = None) -> Client:
        if key is not None or self._client is None:
            self._client = Client(
                key if key is not None else self.key(),
                base_url=self.base_url,
                timeout=getattr(self.args, "timeout", 30.0),
                retries=getattr(self.args, "retries", 3),
                user_agent=CLI_AGENT,
                on_retry=self._on_retry,
            )
            self._client._sleep = self.sleep
        return self._client

    def _on_retry(self, attempt: int, delay: float, reason: str) -> None:
        self.note(f"tailhex: {reason}; retry {attempt} in {delay:g} s")

    def note(self, text: str) -> None:
        self.err.write(text + "\n")
        self.err.flush()

    def emit(self, text: str) -> None:
        self.out.write(text if text.endswith("\n") else text + "\n")
        self.out.flush()


# ------------------------------------------------------------------------- rendering


def _num(value: Any, digits: int = 0) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if digits == 0:
        return str(int(round(value)))
    text = f"{value:.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _flags(a: Aircraft) -> str:
    out = [name for name, on in (("mil", a.military), ("ladd", a.ladd), ("pia", a.pia)) if on]
    if a.emergency and a.emergency != "none":
        out.append(a.emergency)
    return ",".join(out)


Column = Tuple[str, Callable[[Aircraft], str], bool]  # header, cell, right-aligned

BASE_COLUMNS: Tuple[Column, ...] = (
    ("HEX", lambda a: a.hex, False),
    ("CALLSIGN", lambda a: a.callsign or "", False),
    ("REG", lambda a: a.registration or "", False),
    ("TYPE", lambda a: a.icao_type or "", False),
    ("ALT_FT", lambda a: _num(a.altitude), True),
    ("GS_KT", lambda a: _num(a.ground_speed), True),
    ("TRK", lambda a: _num(a.track), True),
    ("SQK", lambda a: a.squawk or "", False),
)
GEO_COLUMNS: Tuple[Column, ...] = (
    ("DIST_NM", lambda a: _num(a.distance_nm, 1), True),
    ("DIR", lambda a: _num(a.bearing), True),
)
WIDE_COLUMNS: Tuple[Column, ...] = (
    ("LAT", lambda a: _num(a.lat, 4), True),
    ("LON", lambda a: _num(a.lon, 4), True),
    ("YEAR", lambda a: a.year or "", False),
    ("DESC", lambda a: a.description or "", False),
    ("OWNER", lambda a: a.owner or "", False),
    ("SRC", lambda a: a.source or "", False),
)
SEEN_COLUMN: Column = ("SEEN_S", lambda a: _num(a.seen, 1), True)
FLAGS_COLUMN: Column = ("FLAGS", _flags, False)


T = TypeVar("T")


def grid(items: Sequence[T], columns: Sequence[Tuple[str, Callable[[T], str], bool]], *,
         drop_empty: bool = True, keep: Sequence[str] = ()) -> str:
    """A text table: one row per item; columns empty for every row are left out unless in ``keep``."""
    cols = list(columns)
    if drop_empty:
        cols = [c for c in cols if c[0] in keep or any(c[1](x) for x in items)]
    cells = [[col[1](x) for col in cols] for x in items]
    widths = [max([len(col[0])] + [len(row[i]) for row in cells]) for i, col in enumerate(cols)]

    def line(values: Sequence[str]) -> str:
        parts = [v.rjust(w) if col[2] else v.ljust(w) for v, w, col in zip(values, widths, cols)]
        return "  ".join(parts).rstrip()

    return "\n".join([line([c[0] for c in cols])] + [line(row) for row in cells])


def aircraft_table(aircraft: Sequence[Aircraft], *, geo: bool, wide: bool) -> str:
    columns: List[Column] = list(BASE_COLUMNS)
    if geo:
        columns += GEO_COLUMNS
    if wide:
        columns += WIDE_COLUMNS
    columns.append(SEEN_COLUMN)
    if any(_flags(a) for a in aircraft):
        columns.append(FLAGS_COLUMN)
    # Without --wide, columns empty for every row (e.g. SQK on a list of gliders) are left out.
    return grid(aircraft, columns, drop_empty=not wide, keep=("HEX", "CALLSIGN"))


def _utc(dt: Optional[datetime]) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC") if dt else "unknown"


def _plan_line(limits: Optional[Limits]) -> Optional[str]:
    if limits is None or limits.plan is None:
        return None
    text = f"plan {limits.plan}"
    if limits.used_month is not None and limits.quota_month is not None:
        text += f" · {limits.used_month:,} of {limits.quota_month:,} requests used this month"
    return text


def render_list(result: AircraftList, title: str, *, geo: bool, wide: bool, limit: int) -> str:
    aircraft = list(result.aircraft)
    if geo:
        aircraft.sort(key=lambda a: a.distance_nm if a.distance_nm is not None else math.inf)
    shown = aircraft if limit <= 0 else aircraft[:limit]
    count = len(aircraft)
    head = f"{count} aircraft {title} · data {_utc(result.now_datetime)}" if count else \
        f"no aircraft {title} · data {_utc(result.now_datetime)}"
    lines = [head]
    if shown:
        lines.append(aircraft_table(shown, geo=geo, wide=wide))
    if len(shown) < count:
        lines.append(f"showing {len(shown)} of {count}: --limit N for more, --limit 0 for all")
    plan = _plan_line(result.limits)
    if plan:
        lines.append(plan)
    return "\n".join(lines)


def compact_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


# -------------------------------------------------------------------------- commands


Fetch = Callable[[Client], AircraftList]


def _coord(text: str, name: str, lo: float, hi: float) -> float:
    try:
        value = float(text)
    except ValueError:
        raise _usage(f"{name} must be a number, not {text!r}") from None
    if not (math.isfinite(value) and lo <= value <= hi):
        raise _usage(f"{name} must be within {lo:g}..{hi:g}, not {text}")
    return value


def _radius(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise _usage(f"--radius must be a number of nautical miles, not {text!r}") from None
    if not (math.isfinite(value) and value > 0):
        raise _usage(f"--radius must be above 0 nautical miles, not {text}")
    return value


def _values(values: Sequence[str], what: str) -> List[str]:
    out = [v.strip() for value in values for v in value.split(",") if v.strip()]
    if not out:
        raise _usage(f"give at least one {what}")
    if len(out) > MAX_VALUES_PER_REQUEST:
        raise _usage(f"at most {MAX_VALUES_PER_REQUEST} values per command (one request); "
                     f"for more, use the Python library, which splits them")
    return out


def _fmt(value: float) -> str:
    """A coordinate or radius as typed: no exponent, at most 6 decimals."""
    return str(int(value)) if float(value).is_integer() else ("%.6f" % value).rstrip("0").rstrip(".")


def _geo(route: str, a: argparse.Namespace) -> Tuple[Fetch, str]:
    lat = _coord(a.lat, "latitude", -90, 90)
    lon = _coord(a.lon, "longitude", -180, 180)
    radius = _radius(a.radius)
    where = f"within {_fmt(radius)} nm of {_fmt(lat)}, {_fmt(lon)}"
    if route == "closest":
        return (lambda c: c.closest(lat, lon, radius)), f"closest to {_fmt(lat)}, {_fmt(lon)} within {_fmt(radius)} nm"
    return (lambda c: c.near(lat, lon, radius)), where


def _lookup(method: str, what: str, a: argparse.Namespace) -> Tuple[Fetch, str]:
    values = _values(a.values, what)
    shown = ", ".join(values[:5]) + (f" and {len(values) - 5} more" if len(values) > 5 else "")
    return (lambda c: getattr(c, method)(*values)), f"for {what} {shown}"


def _check_watch(ctx: Ctx) -> Tuple[Optional[float], Optional[int]]:
    watch = getattr(ctx.args, "watch", None)
    count = getattr(ctx.args, "count", None)
    if count is not None and watch is None:
        raise _usage("--count goes with --watch")
    if watch is not None and watch < MIN_WATCH_S:
        raise _usage(f"--watch takes at least {MIN_WATCH_S:g} second")
    return watch, count


def run_list(ctx: Ctx, fetch: Fetch, title: str, *, geo: bool) -> int:
    """Run a data command once, or every --watch seconds."""
    watch, count = _check_watch(ctx)
    client = ctx.client()
    done = 0
    warned = False
    while True:
        try:
            result = fetch(client)
        except (RateLimitError, ServiceUnavailableError, ServerError, TransportError) as exc:
            if watch is None:
                raise
            # In --watch, a temporary failure is reported and the next refresh tries again.
            failure = from_exception(exc, ctx.key_source)
            ctx.note(compact_json(failure.as_json()) if ctx.json else failure.as_text())
        else:
            if ctx.json:
                ctx.emit(compact_json(result.raw))
            else:
                text = render_list(result, title, geo=geo, wide=ctx.args.wide, limit=ctx.args.limit)
                if watch is not None and ctx.tty:
                    text = "\x1b[H\x1b[2J" + text + f"\nevery {watch:g} s · Ctrl-C to stop"
                elif watch is not None and done:
                    text = "\n" + text
                ctx.emit(text)
            limits = result.limits
            if watch is not None and not warned and limits and limits.limit_per_min:
                warned = True
                per_min = 60.0 / watch
                if per_min > limits.limit_per_min:
                    ctx.note(f"warning: one request every {watch:g} s is {per_min:g} a minute; "
                             f"your plan allows {limits.limit_per_min}")
        done += 1
        if watch is None or (count is not None and done >= count):
            return EXIT_OK
        ctx.sleep(watch)


def cmd_near(ctx: Ctx, a: argparse.Namespace) -> int:
    fetch, title = _geo("near", a)
    return run_list(ctx, fetch, title, geo=True)


def cmd_closest(ctx: Ctx, a: argparse.Namespace) -> int:
    fetch, title = _geo("closest", a)
    return run_list(ctx, fetch, title, geo=True)


def _lookup_cmd(method: str, what: str) -> Callable[[Ctx, argparse.Namespace], int]:
    def run(ctx: Ctx, a: argparse.Namespace) -> int:
        fetch, title = _lookup(method, what, a)
        return run_list(ctx, fetch, title, geo=False)
    return run


def _category_cmd(method: str, title: str) -> Callable[[Ctx, argparse.Namespace], int]:
    def run(ctx: Ctx, a: argparse.Namespace) -> int:
        return run_list(ctx, lambda c: getattr(c, method)(), title, geo=False)
    return run


# --------------------------------------------------------------------------- history


def _clock(ms: Optional[int]) -> str:
    """Milliseconds since the epoch as HH:MM:SS (UTC)."""
    if ms is None:
        return ""
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%H:%M:%S")


def _hhmm(ms: Optional[int]) -> str:
    return _clock(ms)[:5]


def render_days(days: TraceDays, limit: int) -> str:
    since = f" · history since {days.history_since}" if days.history_since else ""
    if not days.dates:
        lines = [f"{days.hex}: no day with a track{since}"]
    else:
        lines = [f"{days.hex}: {len(days.dates):,} days with a track, {days.first} to {days.last}{since}"]
        shown = days.dates if limit <= 0 else days.dates[-limit:]
        for i in range(0, len(shown), 7):
            lines.append("  ".join(shown[i:i + 7]))
        if len(shown) < len(days.dates):
            lines.append(f"showing the last {len(shown)} of {len(days.dates):,} days: --limit 0 for all")
    if days.older_dates:
        lines.append(f"{days.older_dates:,} older days are beyond your plan's {days.max_days} days: {PLANS_URL}")
    elif days.max_days is not None:
        lines.append(f"your plan reads tracks back {days.max_days} days")
    if days.archive_unavailable:
        lines.append("older days could not be listed right now: the list may be incomplete, ask again later")
    plan = _plan_line(days.limits)
    if plan:
        lines.append(plan)
    return "\n".join(lines)


def _note(p: TrackPoint) -> str:
    out = []
    if p.new_leg:
        out.append("new leg")
    if p.stale:
        out.append("stale")
    if p.emergency and p.emergency != "none":
        out.append(p.emergency)
    return ",".join(out)


PointColumn = Tuple[str, Callable[[TrackPoint], str], bool]
POINT_COLUMNS: Tuple[PointColumn, ...] = (
    ("TIME_UTC", lambda p: _clock(p.time_ms), False),
    ("LAT", lambda p: _num(p.lat, 4), True),
    ("LON", lambda p: _num(p.lon, 4), True),
    ("ALT_FT", lambda p: _num(p.altitude), True),
    ("GS_KT", lambda p: _num(p.ground_speed), True),
    ("TRK", lambda p: _num(p.track), True),
    ("VS_FPM", lambda p: _num(p.vertical_rate), True),
    ("CALLSIGN", lambda p: p.callsign or "", False),
    ("SQK", lambda p: p.squawk or "", False),
)
POINT_WIDE: Tuple[PointColumn, ...] = (
    ("GEOM_FT", lambda p: _num(p.geom_altitude), True),
    ("IAS_KT", lambda p: _num(p.ias), True),
    ("ROLL", lambda p: _num(p.roll, 1), True),
    ("CAT", lambda p: p.category or "", False),
    ("SRC", lambda p: p.source or "", False),
)
POINT_NOTE: PointColumn = ("NOTE", _note, False)


def sample_points(points: Sequence[TrackPoint], limit: int) -> List[TrackPoint]:
    """At most ``limit`` points spread over the day: the first, the last and each leg's first
    point are kept, the rest evenly spaced. All of them when ``limit`` is 0 or not exceeded."""
    n = len(points)
    if limit <= 0 or n <= limit:
        return list(points)
    keep = {0, n - 1} | {i for i, p in enumerate(points) if p.new_leg}
    if len(keep) >= limit:
        step = (n - 1) / (limit - 1) if limit > 1 else 0
        return [points[round(i * step)] for i in range(limit)]
    room = limit - len(keep)
    step = n / (room + 1)
    keep |= {min(n - 1, int(round(step * (k + 1)))) for k in range(room)}
    return [points[i] for i in sorted(keep)][:limit]


def render_track(track: Track, *, wide: bool, limit: int) -> str:
    ident = " ".join(x for x in (track.hex, track.registration, track.icao_type, track.description) if x)
    if track.year:
        ident += f" ({track.year})"
    if track.owner:
        ident += f", owner {track.owner}"
    day = track.date or "?"
    if not track.points:
        lines = [f"{ident} · {day} · no track that day"]
    else:
        legs = track.legs()
        times = [p.time_ms for p in track.points if p.time_ms is not None]
        span = f", {_clock(min(times))}-{_clock(max(times))} UTC" if times else ""
        lines = [f"{ident} · {day} · {len(track.points):,} points in {len(legs)} "
                 f"{'leg' if len(legs) == 1 else 'legs'}{span}"]
        shown = sample_points(track.points, limit)
        columns: List[PointColumn] = list(POINT_COLUMNS) + (list(POINT_WIDE) if wide else []) + [POINT_NOTE]
        lines.append(grid(shown, columns, drop_empty=not wide, keep=("TIME_UTC",)))
        if len(shown) < len(track.points):
            lines.append(f"showing {len(shown)} of {len(track.points):,} points, spread over the day (first, last "
                         "and leg starts kept): --limit 0 for all, --csv or --geojson to export")
    plan = _plan_line(track.limits)
    if plan:
        lines.append(plan)
    return "\n".join(lines)


CSV_FIELDS = ("time_utc", "now", "lat", "lon", "alt_baro", "alt_geom", "gs", "track", "baro_rate", "geom_rate",
              "ias", "roll", "flight", "squawk", "category", "emergency", "type", "stale", "new_leg")


def track_csv(track: Track) -> str:
    """One row per point, the API's field names as columns (``time_utc`` added, ISO 8601)."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_FIELDS)
    for p in track.points:
        row: List[Any] = []
        for name in CSV_FIELDS:
            if name == "time_utc":
                t = p.time
                row.append(t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z" if t else "")
            elif name in ("stale", "new_leg"):
                row.append("true" if p.raw.get(name) is True else "false")
            elif name == "flight":
                row.append((p.raw.get("flight") or "").strip() if isinstance(p.raw.get("flight"), str) else "")
            else:
                value = p.raw.get(name)
                row.append("" if value is None or isinstance(value, (dict, list)) else value)
        writer.writerow(row)
    return buf.getvalue()


def track_geojson(track: Track) -> Dict[str, Any]:
    """A GeoJSON FeatureCollection (RFC 7946): one Feature per leg, [lon, lat] positions.

    A leg is a LineString, a MultiLineString when it crosses the antimeridian (cut there),
    or a Point when it has a single position. Points without a position are skipped.
    """
    features: List[Dict[str, Any]] = []
    for number, leg in enumerate(track.legs(), start=1):
        located = [p for p in leg if p.lat is not None and p.lon is not None]
        if not located:
            continue
        parts: List[List[List[float]]] = [[]]
        previous: Optional[float] = None
        for p in located:
            assert p.lat is not None and p.lon is not None
            if previous is not None and abs(p.lon - previous) > 180:
                parts.append([])
            parts[-1].append([p.lon, p.lat])
            previous = p.lon
        lines = [part for part in parts if len(part) >= 2]
        geometry: Dict[str, Any]
        if not lines:
            geometry = {"type": "Point", "coordinates": parts[0][0]}
        elif len(lines) == 1:
            geometry = {"type": "LineString", "coordinates": lines[0]}
        else:
            geometry = {"type": "MultiLineString", "coordinates": lines}
        times = [p.time for p in located if p.time is not None]
        callsigns = sorted({p.callsign for p in located if p.callsign})
        features.append({
            "type": "Feature",
            "geometry": geometry,
            "properties": {
                "hex": track.hex, "registration": track.registration, "type": track.icao_type,
                "date": track.date, "leg": number, "points": len(located), "callsigns": callsigns,
                "start": times[0].isoformat().replace("+00:00", "Z") if times else None,
                "end": times[-1].isoformat().replace("+00:00", "Z") if times else None,
            },
        })
    return {"type": "FeatureCollection", "features": features}


def _end_name(e: Optional[FlightEnd]) -> str:
    return (e.name or "") if e else ""


FlightColumn = Tuple[str, Callable[[Flight], str], bool]
FLIGHT_COLUMNS: Tuple[FlightColumn, ...] = (
    ("DATE", lambda f: f.date or "", False),
    ("CALLSIGN", lambda f: f.callsign or "", False),
    ("REG", lambda f: f.registration or "", False),
    ("TYPE", lambda f: f.icao_type or "", False),
    ("FROM", lambda f: (f.origin.code or "") if f.origin else "", False),
    ("TO", lambda f: (f.destination.code or "") if f.destination else "", False),
    ("FIRST_UTC", lambda f: _hhmm(f.first_seen), False),
    ("LAST_UTC", lambda f: _hhmm(f.last_seen), False),
    ("MIN", lambda f: _num(f.duration_min), True),
)
FLIGHT_WIDE: Tuple[FlightColumn, ...] = (
    ("HEX", lambda f: f.hex, False),
    ("FROM_NAME", lambda f: _end_name(f.origin), False),
    ("FROM_MATCH", lambda f: (f.origin.match or "") if f.origin else "", False),
    ("TO_NAME", lambda f: _end_name(f.destination), False),
    ("TO_MATCH", lambda f: (f.destination.match or "") if f.destination else "", False),
)


def _route(u: UsualRoute) -> str:
    last = f", last {u.last_date}" if u.last_date else ""
    return f"{u.origin_iata or u.origin or '?'}-{u.destination_iata or u.destination or '?'} ({u.count}{last})"


def _plural(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def render_flights(result: FlightList, title: str, *, wide: bool, limit: int, narrow: str = "") -> str:
    n = result.total
    head = f"{_plural(n, 'flight', 'flights')} {title}" if n else f"no flights {title}"
    cov = result.coverage
    if cov and cov.start:
        head += f" · covers {cov.start} to {cov.end}" if cov.start != cov.end else f" · covers {cov.start}"
    if result.summary:
        sm = result.summary
        head += (f" · {_plural(sm.minutes, 'min', 'min')}, "
                 f"{_plural(sm.airports, 'airport', 'airports')}")
    lines = [head]
    listed = result.flights
    shown = listed if limit <= 0 else listed[:limit]
    if shown:
        columns = list(FLIGHT_COLUMNS) + (list(FLIGHT_WIDE) if wide else [])
        lines.append(grid(shown, columns, drop_empty=not wide, keep=("DATE", "CALLSIGN")))
    if len(shown) < len(listed):
        lines.append(f"showing {len(shown)} of {len(listed)}: --limit N for more, --limit 0 for all")
    if result.truncated:
        lines.append(f"the API lists the newest {len(listed)} of {n:,} flights{narrow}")
    if cov and cov.missing:
        more = f" and {len(cov.missing) - 5} more" if len(cov.missing) > 5 else ""
        lines.append(f"no flight list for: {', '.join(cov.missing[:5])}{more}")
    if result.tried and not n:
        lines.append("tried: " + ", ".join(result.tried))
    if result.usual:
        lines.append("usual routes: " + ", ".join(_route(u) for u in result.usual))
    plan = _plan_line(result.limits)
    if plan:
        lines.append(plan)
    return "\n".join(lines)


def cmd_trace(ctx: Ctx, a: argparse.Namespace) -> int:
    formats = [name for name in ("json", "geojson", "csv") if getattr(a, name, False)]
    if len(formats) > 1:
        raise _usage("choose one of --json, --geojson and --csv")
    if a.date is None:
        if a.geojson or a.csv:
            raise _usage("--geojson and --csv go with a date: tailhex trace HEX YYYY-MM-DD")
        days = ctx.client().trace_days(a.hex)
        ctx.emit(compact_json(days.raw) if ctx.json else render_days(days, a.limit))
        return EXIT_OK
    track = ctx.client().trace(a.hex, a.date)
    if a.geojson:
        ctx.emit(compact_json(track_geojson(track)))
    elif a.csv:
        ctx.out.write(track_csv(track))
        ctx.out.flush()
    elif ctx.json:
        ctx.emit(compact_json(track.raw))
    else:
        ctx.emit(render_track(track, wide=a.wide, limit=a.limit))
    return EXIT_OK


def _show_flights(ctx: Ctx, a: argparse.Namespace, result: FlightList, title: str, narrow: str = "") -> int:
    ctx.emit(compact_json(result.raw) if ctx.json else
             render_flights(result, title, wide=a.wide, limit=a.limit, narrow=narrow))
    return EXIT_OK


def cmd_flights_hex(ctx: Ctx, a: argparse.Namespace) -> int:
    result = ctx.client().flights_by_hex(a.value, a.since, a.until)
    return _show_flights(ctx, a, result, f"for hex {result.hex or a.value.strip().lower()}",
                         ": narrow --from/--to for the others")


def cmd_flights_reg(ctx: Ctx, a: argparse.Namespace) -> int:
    result = ctx.client().flights_by_registration(a.value, a.since, a.until)
    return _show_flights(ctx, a, result, f"for registration {result.registration or a.value.strip().upper()}",
                         ": narrow --from/--to for the others")


def cmd_flights_callsign(ctx: Ctx, a: argparse.Namespace) -> int:
    result = ctx.client().flights_by_callsign(a.value, a.days)
    asked = "".join(a.value.split()).upper()
    matched = result.callsign or asked
    title = f"for callsign {matched}" + (f" (asked {asked})" if matched != asked else "")
    if result.days:
        title += f", last {result.days} days"
    return _show_flights(ctx, a, result, title, ": fewer --days for the others")


def cmd_flights_airport(ctx: Ctx, a: argparse.Namespace) -> int:
    result = ctx.client().flights_at_airport(a.code, a.type, a.date)
    info = result.airport
    code = (info.iata or info.code) if info else None
    code = code or "".join(a.code.split()).upper()
    name = f" ({info.name})" if info and info.name else ""
    direction = result.direction or a.type or "departures"
    where = f"arriving at {code}{name}" if direction == "arrivals" else f"departing {code}{name}"
    day = result.date or a.date
    return _show_flights(ctx, a, result, where + (f" on {day}" if day else ""))


# --------------------------------------------------------------------------- account


def _read_key(ctx: Ctx) -> str:
    if ctx.args.stdin or not bool(getattr(ctx.stdin, "isatty", lambda: False)()):
        key = ctx.stdin.readline().strip()
    else:
        try:
            key = getpass.getpass("Tailhex API key (input hidden): ", stream=ctx.err).strip()
        except EOFError:
            key = ""
    if not key:
        raise _usage(f"no key given. A Free key: {KEY_URL}")
    if any(c.isspace() for c in key) or len(key) > 256:
        raise _usage("that does not look like an API key (spaces, line breaks or too long)")
    return key


def _limits_out(limits: Limits) -> Dict[str, Any]:
    fraction = limits.used_fraction
    return {
        "plan": limits.plan,
        "limit_per_min": limits.limit_per_min,
        "quota_month": limits.quota_month,
        "used_month": limits.used_month,
        "remaining_month": limits.remaining_month,
        "used_percent": None if fraction is None else round(fraction * 100, 2),
    }


def _limits_text(limits: Limits) -> List[str]:
    lines = [f"Plan        {limits.plan or 'unknown'}"]
    if limits.limit_per_min is not None or limits.quota_month is not None:
        parts = []
        if limits.limit_per_min is not None:
            parts.append(f"{limits.limit_per_min:,} requests/minute")
        if limits.quota_month is not None:
            parts.append(f"{limits.quota_month:,} requests/month")
        lines.append("Limits      " + ", ".join(parts))
    if limits.used_month is not None:
        used = f"Used        {limits.used_month:,} this month"
        if limits.used_fraction is not None:
            used += f" ({limits.used_fraction * 100:.1f}%)"
        if limits.remaining_month is not None:
            used += f", {limits.remaining_month:,} left"
        lines.append(used)
    return lines


def cmd_login(ctx: Ctx, a: argparse.Namespace) -> int:
    key = _read_key(ctx)
    if not key.startswith("th_"):
        ctx.note("warning: Tailhex keys start with th_; a key from another service does not work here")
    limits: Optional[Limits] = None
    if not a.no_verify:
        try:
            limits = ctx.client(key).usage()
        except AuthError as exc:
            raise CliError(f"the API refused this key (HTTP 401): {exc.message}; nothing was saved",
                           exit_code=EXIT_AUTH, kind="AuthError", status=401, docs=exc.docs_url,
                           hint=f"check the key (it starts with th_). A Free key: {KEY_URL}") from None
        except TransportError as exc:
            raise CliError(f"could not check the key: {exc}; nothing was saved", exit_code=EXIT_NETWORK,
                           kind="TransportError", hint="try again, or save it unchecked with --no-verify") from None
        except ApiError as exc:
            # The key was recognised (a limit or a busy API is not a key problem): save it.
            ctx.note(f"note: the key was accepted, but the check answered: {exc.message}")
    path = save_key(ctx.env, key)
    env_wins = bool((ctx.env.get(API_KEY_ENV) or "").strip())
    if ctx.json:
        out: Dict[str, Any] = {"saved": True, "path": str(path), "verified": limits is not None}
        if limits is not None:
            out.update(_limits_out(limits))
        if env_wins:
            out["note"] = f"{API_KEY_ENV} is set and is used instead of the saved key"
        ctx.emit(compact_json(out))
        return EXIT_OK
    lines = [f"Key saved in {path} (readable by you only)."]
    if limits is not None:
        lines += _limits_text(limits)
    else:
        lines.append("Not checked (--no-verify): `tailhex whoami` checks it with one request.")
    if env_wins:
        lines.append(f"Note: {API_KEY_ENV} is set in this shell and is used instead of the saved key.")
    ctx.emit("\n".join(lines))
    return EXIT_OK


def cmd_logout(ctx: Ctx, a: argparse.Namespace) -> int:
    path = config_path(ctx.env)
    removed = remove_key(ctx.env)
    if ctx.json:
        ctx.emit(compact_json({"removed": removed, "path": str(path)}))
        return EXIT_OK
    if removed:
        ctx.emit(f"Removed the saved key from {path}. This only affects this computer; "
                 f"manage the key itself at {ACCOUNT_URL}")
    else:
        ctx.emit(f"No saved key in {path}.")
    if (ctx.env.get(API_KEY_ENV) or "").strip():
        ctx.emit(f"{API_KEY_ENV} is still set in this shell.")
    return EXIT_OK


def cmd_whoami(ctx: Ctx, a: argparse.Namespace) -> int:
    limits = ctx.client().usage()
    source = ctx.key_source or "unknown"
    if ctx.json:
        ctx.emit(compact_json({"key_source": source, **_limits_out(limits)}))
        return EXIT_OK
    ctx.emit("\n".join([f"Key from    {source}"] + _limits_text(limits)))
    return EXIT_OK


def cmd_usage(ctx: Ctx, a: argparse.Namespace) -> int:
    limits = ctx.client().usage()
    if ctx.json:
        ctx.emit(compact_json(_limits_out(limits)))
        return EXIT_OK
    lines = _limits_text(limits)
    if limits.used_fraction is not None and limits.used_fraction >= 0.8:
        lines.append(f"Over 80% of this month's requests are used. Plans: {PLANS_URL}")
    lines.append("This check counts as one request.")
    ctx.emit("\n".join(lines))
    return EXIT_OK


# ---------------------------------------------------------------------------- parser


EXAMPLES = """examples:
  tailhex near 40.6413 -73.7781               aircraft within 25 nm of New York JFK
  tailhex near 33.9416 -118.4085 --radius 10  within 10 nm of Los Angeles LAX
  tailhex closest 41.9742 -87.9073            the one aircraft closest to Chicago O'Hare
  tailhex reg N990JL                          by tail number (N-number)
  tailhex callsign JBU182 AAL2557             by callsign, several in one request
  tailhex hex a33eb5                          by ICAO hex; last known position within 48 h
  tailhex squawk 7700                         aircraft squawking emergency now
  tailhex type B38M --limit 20                Boeing 737-8s in the air, first 20 rows
  tailhex mil --json | jq '.ac | length'      the raw API JSON, for scripts
  tailhex near 47.4502 -122.3088 --watch 10   refresh every 10 s around Seattle-Tacoma
  tailhex trace a33eb5                        the days with a recorded track (since 2024-01-01)
  tailhex trace a33eb5 2026-12-10 --geojson   one day's track, as GeoJSON
  tailhex flights reg N990JL                  an aircraft's flights (lists start 2026-12-12)
  tailhex flights airport KJFK --type arrivals --date 2026-12-12
  tailhex login                               save your key (hidden prompt, file mode 0600)
  tailhex usage                               your plan and this month's requests

The key comes from TAILHEX_API_KEY, else from the file `tailhex login` writes.
Units: nautical miles, feet, knots. Errors go to stderr (JSON with --json).
Exit codes: 0 ok, 1 error, 2 usage, HTTP 400 or no data, 3 network, 4 key missing or refused,
5 plan limit (radius, add-on, history depth, monthly quota, daily history cap),
6 try again later (429/503), 130 Ctrl-C.
Docs: https://tailhex.com/docs/ · a Free key: https://tailhex.com/api/#key"""


COMMAND_EXAMPLES: Dict[str, str] = {
    "near": "  tailhex near 40.6413 -73.7781                  within 25 nm of New York JFK\n"
            "  tailhex near 33.9416 -118.4085 --radius 10     within 10 nm of Los Angeles LAX\n"
            "  tailhex near 47.4502 -122.3088 --watch 10      Seattle-Tacoma, refreshed every 10 s",
    "closest": "  tailhex closest 41.9742 -87.9073               closest to Chicago O'Hare, within 25 nm\n"
               "  tailhex closest 39.8561 -104.6737 --radius 5   closest to Denver International",
    "hex": "  tailhex hex a33eb5\n  tailhex hex a33eb5 add376 --json",
    "callsign": "  tailhex callsign JBU182\n  tailhex callsign JBU182 AAL2557 RPA5798",
    "reg": "  tailhex reg N990JL\n  tailhex reg N990JL N308TB --wide",
    "squawk": "  tailhex squawk 7700                  emergency\n"
              "  tailhex squawk 7500 7600 7700        hijack, radio failure, emergency",
    "type": "  tailhex type B38M --limit 20\n  tailhex type C172 --json | jq '.ac | length'",
    "mil": "  tailhex mil\n  tailhex mil --json | jq -r '.ac[].hex'",
    "login": "  tailhex login                        paste the key at the hidden prompt\n"
             "  op read op://Private/Tailhex/key | tailhex login --stdin",
    "whoami": "  tailhex whoami\n  tailhex whoami --json",
    "trace": "  tailhex trace a33eb5                          days with a track\n"
             "  tailhex trace a33eb5 2026-12-10               that day's track, a compact table\n"
             "  tailhex trace a33eb5 2026-12-10 --csv > a33eb5.csv\n"
             "  tailhex trace a33eb5 2026-12-10 --geojson > a33eb5.geojson",
    "flights": "  tailhex flights hex a33eb5 --from 2026-12-12 --to 2026-12-13\n"
               "  tailhex flights reg N990JL\n"
               "  tailhex flights callsign JBU182 --days 14\n"
               "  tailhex flights airport KJFK --type arrivals --date 2026-12-12",
    "usage": "  tailhex usage\n  tailhex usage --json | jq .remaining_month",
}


class _Parser(argparse.ArgumentParser):
    """argparse with its errors raised as CliError (exit code 2, JSON with --json)."""

    def error(self, message: str) -> NoReturn:
        raise _usage(message)


def _positive_float(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"a number of seconds, not {text!r}") from None
    if not (math.isfinite(value) and value > 0):
        raise argparse.ArgumentTypeError(f"a number of seconds above 0, not {text!r}")
    return value


def _count(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"a whole number, not {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError("at least 1")
    return value


def _rows(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"a whole number, not {text!r}") from None
    if value < 0:
        raise argparse.ArgumentTypeError("0 (all) or more")
    return value


def _days(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"a whole number of days, not {text!r}") from None
    if not 1 <= value <= 14:
        raise argparse.ArgumentTypeError("1 to 14")
    return value


def _flights_usage(ctx: Ctx, a: argparse.Namespace) -> int:
    raise _usage("flights needs a kind: hex, reg, callsign or airport (tailhex flights --help)")


def _retries(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"a whole number, not {text!r}") from None
    if not 0 <= value <= 10:
        raise argparse.ArgumentTypeError("0 to 10")
    return value


def build_parser() -> argparse.ArgumentParser:
    out_opts = _Parser(add_help=False)
    g = out_opts.add_argument_group("output")
    g.add_argument("--json", action="store_true", help="print the API's JSON answer as is, one line per answer")
    g.add_argument("--limit", type=_rows, default=DEFAULT_ROWS, metavar="N",
                   help=f"table rows to show (default {DEFAULT_ROWS}, 0 for all); --json is never cut")
    g.add_argument("--wide", action="store_true", help="more columns: position, year, description, owner, source")
    g.add_argument("--watch", type=_positive_float, metavar="SECONDS",
                   help="refresh every SECONDS (each refresh is one request); Ctrl-C to stop")
    g.add_argument("--count", type=_count, metavar="N", help="with --watch: stop after N refreshes")

    net_opts = _Parser(add_help=False)
    n = net_opts.add_argument_group("connection")
    n.add_argument("--timeout", type=_positive_float, default=30.0, metavar="SECONDS",
                   help="seconds to wait for each answer (default 30)")
    n.add_argument("--retries", type=_retries, default=3, metavar="N",
                   help="retries after a 429 rate limit, 503, 5xx or network error (default 3); "
                        "Retry-After is honoured, other 4xx are never retried")

    json_only = _Parser(add_help=False)
    json_only.add_argument("--json", action="store_true", help="print the result as JSON")

    p = _Parser(prog="tailhex",
                description="Live aircraft positions from the Tailhex API (ADS-B Exchange v2-compatible, "
                            "with FAA registry data for US-registered aircraft).",
                epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=VERSION_TEXT)
    sub = p.add_subparsers(dest="command", metavar="<command>", parser_class=_Parser)

    def add(name: str, func: Callable[[Ctx, argparse.Namespace], int], text: str,
            parents: Sequence[_Parser], aliases: Sequence[str] = ()) -> argparse.ArgumentParser:
        examples = COMMAND_EXAMPLES.get(name)
        sp = sub.add_parser(name, help=text, description=text, parents=list(parents), aliases=list(aliases),
                            epilog=("examples:\n" + examples) if examples else None,
                            formatter_class=argparse.RawDescriptionHelpFormatter)
        sp.set_defaults(func=func)
        return sp

    data = (out_opts, net_opts)
    sp = add("near", cmd_near, "every aircraft within --radius nautical miles of a point, nearest first", data)
    sp.add_argument("lat", help="latitude, decimal degrees (e.g. 40.6413)")
    sp.add_argument("lon", help="longitude, decimal degrees, negative west (e.g. -73.7781)")
    sp.add_argument("--radius", default=_fmt(DEFAULT_RADIUS_NM), metavar="NM",
                    help=f"nautical miles (default {DEFAULT_RADIUS_NM:g}); Free up to 250, Solo 500, Crew and Operator any")
    sp = add("closest", cmd_closest, "only the aircraft closest to a point, within --radius", data)
    sp.add_argument("lat", help="latitude, decimal degrees")
    sp.add_argument("lon", help="longitude, decimal degrees, negative west")
    sp.add_argument("--radius", default=_fmt(DEFAULT_RADIUS_NM), metavar="NM",
                    help=f"nautical miles (default {DEFAULT_RADIUS_NM:g})")
    sp = add("hex", _lookup_cmd("by_hex", "hex"), "aircraft by ICAO hex address; last known position within 48 h", data)
    sp.add_argument("values", nargs="+", metavar="HEX", help="e.g. a33eb5 (up to 100)")
    sp = add("callsign", _lookup_cmd("by_callsign", "callsign"), "aircraft by callsign as broadcast", data)
    sp.add_argument("values", nargs="+", metavar="CALLSIGN", help="e.g. JBU182 (up to 100)")
    sp = add("reg", _lookup_cmd("by_registration", "registration"), "aircraft by registration (tail number)", data,
             aliases=["registration"])
    sp.add_argument("values", nargs="+", metavar="REG", help="e.g. N990JL (up to 100)")
    sp = add("squawk", _lookup_cmd("by_squawk", "squawk"), "aircraft squawking a code (7700, 7600, 7500, ...)", data,
             aliases=["sqk"])
    sp.add_argument("values", nargs="+", metavar="CODE", help="4 octal digits, e.g. 7700 (up to 100)")
    sp = add("type", _lookup_cmd("by_type", "type"), "aircraft of an ICAO type designator (B738, B38M, C172, ...)", data)
    sp.add_argument("values", nargs="+", metavar="TYPE", help="e.g. B38M (up to 100)")
    add("mil", _category_cmd("military", "flagged as military"), "aircraft flagged as military", data)
    add("ladd", _category_cmd("ladd", "on the FAA LADD program"),
        "aircraft on the FAA LADD program (needs the LADD/PIA add-on)", data)
    add("pia", _category_cmd("pia", "on the FAA PIA program"),
        "aircraft on the FAA PIA program (needs the LADD/PIA add-on)", data)

    hist_opts = _Parser(add_help=False)
    h = hist_opts.add_argument_group("output")
    h.add_argument("--json", action="store_true", help="print the API's JSON answer as is, on one line")
    h.add_argument("--limit", type=_rows, default=DEFAULT_ROWS, metavar="N",
                   help=f"table rows to show (default {DEFAULT_ROWS}, 0 for all); --json is never cut")
    h.add_argument("--wide", action="store_true", help="more columns")
    history = (hist_opts, net_opts)

    sp = add("trace", cmd_trace, "an aircraft's days with a track, or one day's track (tracks since 2024-01-01)",
             history)
    sp.add_argument("hex", metavar="HEX", help="ICAO hex address, e.g. a33eb5")
    sp.add_argument("date", nargs="?", metavar="DATE", help="YYYY-MM-DD (UTC): that day's track")
    sp.add_argument("--geojson", action="store_true", help="with DATE: the track as GeoJSON, one Feature per leg")
    sp.add_argument("--csv", action="store_true", help="with DATE: the track as CSV, one row per point")

    fl = add("flights", _flights_usage, "flight lists by hex, registration, callsign or airport "
                                        "(lists start 2026-12-12)", ())
    fsub = fl.add_subparsers(dest="flights_kind", metavar="<kind>", parser_class=_Parser)

    def add_flights(name: str, func: Callable[[Ctx, argparse.Namespace], int], text: str, example: str,
                    aliases: Sequence[str] = ()) -> argparse.ArgumentParser:
        fp = fsub.add_parser(name, help=text, description=text, parents=list(history), aliases=list(aliases),
                             epilog="example:\n  " + example, formatter_class=argparse.RawDescriptionHelpFormatter)
        fp.set_defaults(func=func)
        return fp

    fp = add_flights("hex", cmd_flights_hex, "one aircraft's flights by ICAO hex, newest first (at most 31 days)",
                     "tailhex flights hex a33eb5 --from 2026-12-12 --to 2026-12-13")
    fp.add_argument("value", metavar="HEX")
    fp.add_argument("--from", dest="since", metavar="DATE",
                    help="first day, YYYY-MM-DD, included; alone: 7 days from there")
    fp.add_argument("--to", dest="until", metavar="DATE",
                    help="last day, YYYY-MM-DD, included; alone: the 7 days ending there. "
                         "Neither: the last 7 days with a flight list; at most 31 days")
    fp = add_flights("reg", cmd_flights_reg, "one aircraft's flights by registration (tail number)",
                     "tailhex flights reg N990JL", aliases=["registration"])
    fp.add_argument("value", metavar="REG")
    fp.add_argument("--from", dest="since", metavar="DATE",
                    help="first day, YYYY-MM-DD, included; alone: 7 days from there")
    fp.add_argument("--to", dest="until", metavar="DATE",
                    help="last day, YYYY-MM-DD, included; alone: the 7 days ending there. "
                         "Neither: the last 7 days with a flight list; at most 31 days")
    fp = add_flights("callsign", cmd_flights_callsign, "a callsign's flights over the last days, and its usual routes",
                     "tailhex flights callsign JBU182 --days 14")
    fp.add_argument("value", metavar="CALLSIGN")
    fp.add_argument("--days", type=_days, metavar="N", help="1 to 14 (default 7)")
    fp = add_flights("airport", cmd_flights_airport, "an airport's departures or arrivals for one UTC day",
                     "tailhex flights airport KJFK --type arrivals --date 2026-12-12")
    fp.add_argument("code", metavar="CODE", help="ICAO (KJFK) or IATA (JFK) code")
    fp.add_argument("--type", choices=DIRECTIONS, help="departures (default) or arrivals")
    fp.add_argument("--date", metavar="DATE", help="YYYY-MM-DD, UTC (default: the last day with a flight list)")

    sp = add("login", cmd_login, "save your API key in a file only you can read (input hidden)",
             (json_only, net_opts))
    sp.add_argument("--stdin", action="store_true", help="read the key from standard input (e.g. a password manager)")
    sp.add_argument("--no-verify", action="store_true", help="save without checking the key (no request)")
    add("logout", cmd_logout, "remove the saved key from this computer", (json_only,))
    add("whoami", cmd_whoami, "where the key comes from, its plan and limits (one request)", (json_only, net_opts))
    add("usage", cmd_usage, "requests used this month against your plan (one request)", (json_only, net_opts))
    return p


# ------------------------------------------------------------------------------ main


def main(argv: Optional[Sequence[str]] = None, *, env: Optional[Mapping[str, str]] = None,
         stdout: Optional[TextIO] = None, stderr: Optional[TextIO] = None, stdin: Optional[TextIO] = None,
         sleep: Optional[Callable[[float], None]] = None) -> int:
    """Run the command line; returns the exit code."""
    env = dict(os.environ) if env is None else dict(env)
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    wants_json = "--json" in argv
    try:
        args = parser.parse_args(argv)
    except SystemExit as done:  # --help, --version
        return done.code if isinstance(done.code, int) else EXIT_OK
    except CliError as wrong:
        if "login" in argv and "unrecognized arguments" in wrong.message:
            # Never echo what may be a key back to the terminal.
            wrong = _usage("login takes no key argument (it would stay in the shell history): run "
                           "`tailhex login` and paste the key at the hidden prompt, or pipe it with --stdin")
        err.write((compact_json(wrong.as_json()) if wants_json else wrong.as_text()) + "\n")
        return wrong.exit_code
    if not getattr(args, "command", None):
        out.write(parser.format_help())
        return EXIT_OK
    ctx = Ctx(args, env, out, err, stdin or sys.stdin)
    if sleep is not None:
        ctx.sleep = sleep
    try:
        code: int = args.func(ctx, args)
        return code
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    except (TailhexError, CliError, ConfigError, ValueError, TypeError) as exc:
        failure = from_exception(exc, ctx.key_source)
    except Exception as exc:  # anything else still leaves as one error and an exit code
        failure = from_exception(exc, ctx.key_source)
    err.write((compact_json(failure.as_json()) if ctx.json else failure.as_text()) + "\n")
    err.flush()
    return failure.exit_code


def run() -> NoReturn:
    """The console script."""
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(EXIT_INTERRUPTED)


if __name__ == "__main__":
    run()
