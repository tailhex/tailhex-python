"""Python client and command line for the Tailhex API: live aircraft positions in the
ADS-B Exchange v2-compatible format, with FAA registry data for US-registered aircraft.

>>> from tailhex import Client
>>> client = Client()  # reads TAILHEX_API_KEY
>>> for a in client.near(40.6413, -73.7781, 10):  # 10 nm around New York JFK
...     print(a.callsign, a.registration, a.icao_type, a.altitude)

Docs: https://tailhex.com/docs/ · a Free key: https://tailhex.com/api/#key
"""

from ._version import __version__
from .client import API_KEY_ENV, BASE_URL, KEY_URL, MAX_VALUES_PER_REQUEST, USER_AGENT, Client, Response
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
    PlanLimitError,
    QuotaExceededError,
    RadiusError,
    RateLimitError,
    ServerError,
    ServiceUnavailableError,
    TailhexError,
    TransportError,
)
from .models import (
    Aircraft,
    AircraftList,
    AirportInfo,
    Coverage,
    Flight,
    FlightEnd,
    FlightList,
    Limits,
    Summary,
    TraceDays,
    Track,
    TrackPoint,
    UsualRoute,
)

__all__ = [
    "API_KEY_ENV",
    "BASE_URL",
    "KEY_URL",
    "MAX_VALUES_PER_REQUEST",
    "USER_AGENT",
    "AddonRequiredError",
    "Aircraft",
    "AircraftList",
    "AirportInfo",
    "ApiError",
    "AuthError",
    "BadRequestError",
    "Client",
    "Coverage",
    "Flight",
    "FlightEnd",
    "FlightList",
    "HistoryDailyCapError",
    "HistoryDepthError",
    "HistoryStartError",
    "Limits",
    "NoDataError",
    "NotFoundError",
    "PlanLimitError",
    "QuotaExceededError",
    "RadiusError",
    "RateLimitError",
    "Response",
    "Summary",
    "ServerError",
    "ServiceUnavailableError",
    "TailhexError",
    "TraceDays",
    "Track",
    "TrackPoint",
    "TransportError",
    "UsualRoute",
    "__version__",
]
