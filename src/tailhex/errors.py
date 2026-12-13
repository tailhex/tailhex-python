"""Exceptions, one per error the API documents. Every one of them is a ``TailhexError``.

Error answers are JSON with ``msg`` and, for most errors, ``help``: a link to the matching
section of https://tailhex.com/docs/errors/. ``docs_url`` on every ``ApiError`` is that
link, or the documented section when the answer carries none.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional

from .models import Limits

ERRORS_URL = "https://tailhex.com/docs/errors/"
PLANS_URL = "https://tailhex.com/pricing/"


class TailhexError(Exception):
    """Base class of the errors raised by this package."""


class TransportError(TailhexError):
    """No usable HTTP answer: network error, timeout, TLS error, or a body that is not JSON."""


class ApiError(TailhexError):
    """The API answered with an error status.

    Attributes:
        status: the HTTP status code.
        message: the API's ``msg``.
        code: the API's machine-readable ``code`` when the body has one
            (``addon-required``, ``busy``, ``plan-priority``, ``history-daily-cap``, ...).
        docs_url: what the error means and what to do.
        body: the JSON body (empty if it was not JSON).
        headers: the answer's headers.
        limits: the ``X-Tailhex-*`` headers of the answer, when present.
    """

    #: The section of https://tailhex.com/docs/errors/ for this error.
    section: Optional[str] = None
    #: True when sending the same request later can succeed.
    retryable = False

    def __init__(self, message: str, *, status: Optional[int] = None,
                 body: Optional[Mapping[str, Any]] = None,
                 headers: Optional[Mapping[str, str]] = None,
                 limits: Optional[Limits] = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.body: Dict[str, Any] = dict(body or {})
        self.headers: Dict[str, str] = dict(headers or {})
        self.limits = limits

    @property
    def code(self) -> Optional[str]:
        code = self.body.get("code")
        return code if isinstance(code, str) else None

    @property
    def docs_url(self) -> str:
        url = self.body.get("help")
        if isinstance(url, str) and url.startswith("https://"):
            return url
        return self._fallback_url()

    def _fallback_url(self) -> str:
        """The documented link when the answer carries no ``help``."""
        section = self._section()
        return f"{ERRORS_URL}#{section}" if section else ERRORS_URL

    def _section(self) -> Optional[str]:
        return self.section

    def __str__(self) -> str:
        head = self.message if self.status is None else f"HTTP {self.status}: {self.message}"
        return f"{head} ({self.docs_url})"


class BadRequestError(ApiError):
    """400: a value in the path is not valid (for example a squawk that is not 4 octal digits).

    Sending the same request again gets the same answer.
    """

    section = "400"


class AuthError(ApiError):
    """401: no API key, or a key Tailhex does not know. Also raised before any request when
    no key is configured. Tailhex keys start with ``th_``."""

    section = "401"


class NotFoundError(ApiError):
    """404: the path is not one of the API routes.

    A lookup with no match is not a 404: it is a 200 with an empty list.
    """

    section = "404"


class PlanLimitError(ApiError):
    """A limit of the key's plan (403 or 429). Refused requests are not counted or billed.

    ``plans_url`` links to the plans.
    """

    section = "429"

    @property
    def plans_url(self) -> str:
        plans = self.body.get("plans")
        return plans if isinstance(plans, str) and plans.startswith("https://") else PLANS_URL

    @property
    def upgrade_to(self) -> Optional[str]:
        """The plan that would allow the request, when the API names one."""
        plan = self.body.get("upgrade_to")
        return plan if isinstance(plan, str) else None


class RadiusError(PlanLimitError):
    """403: the radius is larger than the plan allows; ``max_radius_nm`` is the plan's limit."""

    section = "403-radius"

    @property
    def max_radius_nm(self) -> Optional[float]:
        return _number(self.body.get("max_radius_nm"))


class AddonRequiredError(PlanLimitError):
    """403: ``/ladd`` and ``/pia`` need the LADD/PIA add-on (Crew and Operator plans).

    Without the add-on, LADD and PIA aircraft are also left out of every other answer;
    that is not an error.
    """

    section = "403-addon"

    @property
    def addon(self) -> Optional[str]:
        addon = self.body.get("addon")
        return addon if isinstance(addon, str) else None


class RateLimitError(PlanLimitError):
    """429: more requests in a minute than the plan allows. Wait ``retry_after`` seconds.

    The client already waited and retried (see ``Client(retries=...)``) before raising this.
    """

    section = "429"
    retryable = True

    @property
    def retry_after(self) -> Optional[float]:
        return retry_after(self.headers)

    @property
    def limit_per_min(self) -> Optional[int]:
        value = self.body.get("limit_per_min")
        return value if isinstance(value, int) and not isinstance(value, bool) else None


class QuotaExceededError(PlanLimitError):
    """429: the key used up its monthly requests; refused until ``resets`` (a date).

    Never retried: the same request fails until the next calendar month or a plan change.
    """

    section = "429"

    @property
    def quota_month(self) -> Optional[int]:
        value = self.body.get("quota_month")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    @property
    def resets(self) -> Optional[str]:
        value = self.body.get("resets")
        return value if isinstance(value, str) else None


class ServiceUnavailableError(ApiError):
    """503: busy (``code == "busy"``) or deferred by plan priority (``code == "plan-priority"``).

    Not counted against the monthly quota. The client already waited ``Retry-After`` and
    retried before raising this.
    """

    retryable = True

    def _section(self) -> Optional[str]:
        return {"plan-priority": "503-plan-priority", "history-unavailable": "503-history"}.get(
            self.code or "", "503-busy")


    @property
    def retry_after(self) -> Optional[float]:
        header_value = retry_after(self.headers)
        if header_value is not None:
            return header_value
        return _number(self.body.get("retry_after_s"))


class HistoryStartError(BadRequestError):
    """400 ``history-start``: a date (``date``, ``from`` or ``to``) before the first day of the
    history (``history_since``, 2024-01-01)."""

    section = "400-history-start"

    @property
    def history_since(self) -> Optional[str]:
        value = self.body.get("history_since")
        return value if isinstance(value, str) else None


class NoDataError(NotFoundError):
    """404 ``no-data``: no flight list for the date asked, or an unknown airport code.

    In the date case ``available`` holds the range that exists: ``{"from": ..., "to": ...}``.
    """

    section = "404-no-data"

    @property
    def available(self) -> Optional[Dict[str, Any]]:
        value = self.body.get("available")
        return dict(value) if isinstance(value, Mapping) else None


class HistoryDepthError(PlanLimitError):
    """403 ``tracks-depth`` / ``flights-depth``: older than the key's plan reaches.

    ``max_days`` is how far back the plan reaches, ``requested_days`` how far back the
    request asked, ``upgrade_to`` (when present) the cheapest plan that would answer.
    """

    section = "403-history-depth"

    @property
    def max_days(self) -> Optional[int]:
        return _whole(self.body.get("max_days"))

    @property
    def requested_days(self) -> Optional[int]:
        return _whole(self.body.get("requested_days"))


class HistoryDailyCapError(PlanLimitError):
    """429 ``history-daily-cap``: the Free plan's history requests for the UTC day are used up.

    ``scope`` says which count ran out: ``"key"`` (this key) or ``"ip"`` (the Free keys of
    the client's IP address). ``resets`` is the next 00:00 UTC (``"YYYY-MM-DDTHH:MM:SSZ"``,
    also ``resets_at``); ``retry_after`` the seconds until then. Never retried by the client.
    """

    section = "429-history-daily-cap"

    @property
    def limit_per_day(self) -> Optional[int]:
        return _whole(self.body.get("limit_per_day"))

    @property
    def scope(self) -> Optional[str]:
        value = self.body.get("scope")
        return value if isinstance(value, str) else None

    @property
    def resets(self) -> Optional[str]:
        value = self.body.get("resets")
        return value if isinstance(value, str) else None

    @property
    def resets_at(self) -> Optional[datetime]:
        """``resets`` as an aware UTC ``datetime``."""
        if not self.resets:
            return None
        try:
            return datetime.strptime(self.resets, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    @property
    def retry_after(self) -> Optional[float]:
        return retry_after(self.headers)


class ServerError(ApiError):
    """Another 5xx: a temporary problem on the API's side. Retried with backoff before raising."""

    section = "5xx"
    retryable = True


def _whole(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def header(headers: Mapping[str, str], name: str) -> Optional[str]:
    """A header by name, ignoring case."""
    name = name.lower()
    for key, value in headers.items():
        if key.lower() == name:
            return value
    return None


def retry_after(headers: Mapping[str, str]) -> Optional[float]:
    """``Retry-After`` in seconds, or None when absent or not a number of seconds."""
    value = header(headers, "Retry-After")
    if value is None:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None  # an HTTP date: the API sends seconds, so this is not worth parsing
    return seconds if seconds >= 0 else None


def is_monthly_quota(body: Mapping[str, Any]) -> bool:
    """A 429 body for the monthly quota (``quota_month`` / ``resets``), not the per-minute limit."""
    return "quota_month" in body or "resets" in body


def parse_body(raw: bytes) -> Optional[Dict[str, Any]]:
    try:
        body = json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, ValueError):
        return None
    return body if isinstance(body, dict) else None


def error_from_response(status: int, headers: Mapping[str, str], raw: bytes,
                        limits: Optional[Limits] = None) -> ApiError:
    """The exception for an error answer."""
    body = parse_body(raw)
    if body is None:
        head = raw[:4096].lower()
        if b"<html" in head or b"<!doctype" in head:
            message = ("an HTML page instead of JSON: the request was stopped before it reached the API "
                       "(a proxy, a firewall or the API's edge)")
        else:
            message = raw[:200].decode("utf-8", "replace").strip() or "empty answer"
        body = {}
    else:
        msg = body.get("msg")
        message = msg if isinstance(msg, str) and msg else f"HTTP {status}"
    kwargs: Dict[str, Any] = {"status": status, "body": body, "headers": headers, "limits": limits}
    code = body.get("code")
    if status == 400:
        if code == "history-start":
            return HistoryStartError(message, **kwargs)
        return BadRequestError(message, **kwargs)
    if status == 401:
        return AuthError(message, **kwargs)
    if status == 403:
        if code in ("tracks-depth", "flights-depth"):
            return HistoryDepthError(message, **kwargs)
        if code == "addon-required" or "addon" in body:
            return AddonRequiredError(message, **kwargs)
        if "max_radius_nm" in body:
            return RadiusError(message, **kwargs)
        return ApiError(message, **kwargs)
    if status == 404:
        if code == "no-data":
            return NoDataError(message, **kwargs)
        return NotFoundError(message, **kwargs)
    if status == 429:
        # Before the monthly quota: the daily cap's body also has "resets".
        if code == "history-daily-cap":
            return HistoryDailyCapError(message, **kwargs)
        if is_monthly_quota(body):
            return QuotaExceededError(message, **kwargs)
        return RateLimitError(message, **kwargs)
    if status == 503:
        return ServiceUnavailableError(message, **kwargs)
    if 500 <= status < 600:
        return ServerError(message, **kwargs)
    return ApiError(message, **kwargs)
