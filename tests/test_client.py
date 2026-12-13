from __future__ import annotations

import socket
from datetime import datetime, timezone
from typing import Any, List, Tuple

import pytest

import tailhex
from tailhex import (
    AddonRequiredError,
    ApiError,
    AuthError,
    BadRequestError,
    Client,
    NotFoundError,
    PlanLimitError,
    QuotaExceededError,
    RadiusError,
    RateLimitError,
    ServerError,
    ServiceUnavailableError,
    TransportError,
)

from conftest import FakeApi, fixture, reply

KEY = "th_test_0123456789"


def make(api: FakeApi, **kwargs: Any) -> Tuple[Client, List[float]]:
    waits: List[float] = []
    client = Client(KEY, base_url=api.url, **kwargs)
    client._sleep = waits.append  # never really wait in tests
    return client, waits


# ------------------------------------------------------------------ requests

def test_near_sends_key_user_agent_and_parses(api: FakeApi) -> None:
    api.add("/lat/40.6413/lon/-73.7781/dist/25", reply(name="near_jfk"))
    client, _ = make(api)
    result = client.near(40.6413, -73.7781, 25)

    headers = api.last["headers"]
    assert headers["api-auth"] == KEY
    assert "x-api-key" not in headers
    assert headers["user-agent"] == f"tailhex-python/{tailhex.__version__}"
    assert headers["accept"] == "application/json"
    assert headers["accept-encoding"] == "gzip"

    assert len(result) == 3 and result.total == 3 and result.msg == "No error"
    assert result.now == 1797117744001 and result.ctime == 1797117744001 and result.ptime == 3
    assert result.now_datetime == datetime.fromtimestamp(1797117744.001, tz=timezone.utc)
    jbu = next(a for a in result if a.callsign == "JBU182")
    assert (jbu.hex, jbu.registration, jbu.icao_type, jbu.description, jbu.year) == \
        ("add376", "N990JL", "A321", "AIRBUS A321-231", "2017")
    assert (jbu.altitude, jbu.ground_speed, jbu.track, jbu.source) == (0, 134, 211, "other")
    assert (jbu.distance_nm, jbu.bearing, jbu.seen, jbu.seen_pos) == (1.415, 66.2, 33, 33.001)
    assert jbu.raw["flight"] == "JBU182" and result.raw["total"] == 3


def test_user_agent_names_the_app_first(api: FakeApi) -> None:
    api.add("/mil", reply(name="empty"))
    client, _ = make(api, user_agent="fleet-board/2.1")
    client.military()
    assert api.last["headers"]["user-agent"] == f"fleet-board/2.1 tailhex-python/{tailhex.__version__}"


@pytest.mark.parametrize("call, path", [
    (lambda c: c.near(33.9416, -118.4085, 10), "/lat/33.9416/lon/-118.4085/dist/10"),
    (lambda c: c.point(41.9742, -87.9073, 12.5), "/point/41.9742/-87.9073/12.5"),
    (lambda c: c.closest(47.4502, -122.3088, 5), "/closest/47.4502/-122.3088/5"),
    (lambda c: c.near(40.1234567891, -73.0, 0.25), "/lat/40.123457/lon/-73/dist/0.25"),
    (lambda c: c.by_hex("A33EB5"), "/hex/a33eb5"),
    (lambda c: c.by_hex("a33eb5", "add376"), "/hex/a33eb5,add376"),
    (lambda c: c.by_hex(["a33eb5", "add376"]), "/hex/a33eb5,add376"),
    (lambda c: c.by_hex("a33eb5,add376"), "/hex/a33eb5,add376"),
    (lambda c: c.by_hex("~2a0b3c"), "/hex/~2a0b3c"),
    (lambda c: c.by_icao("a33eb5"), "/icao/a33eb5"),
    (lambda c: c.by_callsign("jbu182 ", "AAL 2557"), "/callsign/JBU182,AAL2557"),
    (lambda c: c.by_registration("n990jl"), "/registration/N990JL"),
    (lambda c: c.by_registration("C-FTJP"), "/registration/C-FTJP"),
    (lambda c: c.by_squawk(7700), "/sqk/7700"),
    (lambda c: c.by_squawk(1200, "7600"), "/sqk/1200,7600"),
    (lambda c: c.by_squawk(0), "/sqk/0000"),
    (lambda c: c.by_type("b38m", "C172"), "/type/B38M,C172"),
    (lambda c: c.military(), "/mil"),
    (lambda c: c.pia(), "/pia"),
    (lambda c: c.ladd(), "/ladd"),
])
def test_each_method_calls_its_route(api: FakeApi, call: Any, path: str) -> None:
    api.add(path, reply(name="empty"))
    client, _ = make(api)
    result = call(client)
    assert api.paths == [path]
    assert len(result) == 0 and not result and result.first is None


@pytest.mark.parametrize("call, message", [
    (lambda c: c.near(91, 0, 10), "lat must be within"),
    (lambda c: c.near(0, -181, 10), "lon must be within"),
    (lambda c: c.near(0, 0, 0), "above 0"),
    (lambda c: c.near(0, 0, -5), "above 0"),
    (lambda c: c.near(0, 0, 0.0000001), "rounds to 0"),
    (lambda c: c.near(float("nan"), 0, 10), "finite"),
    (lambda c: c.by_hex("a33eb"), "6 hex characters"),
    (lambda c: c.by_hex("zz3eb5"), "6 hex characters"),
    (lambda c: c.by_hex(), "at least one"),
    (lambda c: c.by_hex(" , "), "at least one"),
    (lambda c: c.by_squawk("7800"), "octal"),
    (lambda c: c.by_squawk(77000), "octal"),
    (lambda c: c.by_type("B7377"), "type designator"),
    (lambda c: c.by_callsign("JBU/182"), "callsign"),
    (lambda c: c.by_registration("N990JL?"), "registration"),
])
def test_invalid_values_raise_before_any_request(api: FakeApi, call: Any, message: str) -> None:
    client, _ = make(api)
    with pytest.raises(ValueError, match=message):
        call(client)
    assert api.requests == []


def test_numbers_must_be_numbers(api: FakeApi) -> None:
    client, _ = make(api)
    with pytest.raises(TypeError):
        client.near("40.6", -73.7, 10)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        client.near(True, -73.7, 10)
    with pytest.raises(TypeError):
        client.by_squawk(True)  # type: ignore[arg-type]


def test_more_than_100_values_go_in_batches_and_merge(api: FakeApi) -> None:
    hexes = [f"a{i:05x}" for i in range(250)]
    batches = [hexes[0:100], hexes[100:200], hexes[200:250]]
    for i, batch in enumerate(batches):
        body = {"ac": [{"hex": h} for h in batch[:2]], "msg": "No error", "now": 1797117744000 + i,
                "total": 2, "ctime": 1797117744000 + i, "ptime": 2}
        api.add("/hex/" + ",".join(batch), reply(body=body, headers={"X-Tailhex-Used-Month": str(1300 + i)}))
    client, _ = make(api)
    result = client.by_hex(hexes)
    assert len(api.requests) == 3
    assert [a.hex for a in result] == [batches[0][0], batches[0][1], batches[1][0], batches[1][1],
                                       batches[2][0], batches[2][1]]
    assert result.total == 6 and result.now == 1797117744002 and result.ptime == 6
    assert result.raw["total"] == 6 and len(result.raw["ac"]) == 6
    assert result.limits is not None and result.limits.used_month == 1302


def test_single_hex_answer_with_the_aircraft_at_the_top_level(api: FakeApi) -> None:
    api.add("/hex/a33eb5", reply(name="hex_single"))
    client, _ = make(api)
    result = client.by_hex("a33eb5")
    assert len(result) == 1 and result.first is not None and result.first.callsign == "AAL2557"
    assert result.raw["hex"] == "a33eb5"


def test_top_level_aircraft_without_ac_is_still_read() -> None:
    body = dict(fixture("hex_single"))
    del body["ac"]
    result = tailhex.AircraftList.from_json(body)
    assert [a.hex for a in result] == ["a33eb5"]


def test_closest_first(api: FakeApi) -> None:
    api.add("/closest/40.6413/-73.7781/25", reply(name="closest_jfk"))
    client, _ = make(api)
    first = client.closest(40.6413, -73.7781, 25).first
    assert first is not None and first.registration == "N990JL" and first.distance_nm == 1.415


def test_gzip_answers_are_decoded(api: FakeApi) -> None:
    api.add("/mil", reply(name="mil", compress=True))
    client, _ = make(api)
    assert len(client.military()) == 2


def test_get_reaches_any_path(api: FakeApi) -> None:
    api.add("/mil", reply(name="mil"))
    client, _ = make(api)
    answer = client.get("mil")
    assert answer.data["total"] == 2 and answer.limits is not None and answer.limits.plan == "free"


# -------------------------------------------------------------------- limits

def test_limits_from_headers_on_the_result_and_the_client(api: FakeApi) -> None:
    api.add("/mil", reply(name="empty", headers={"X-Tailhex-Plan": "crew", "X-Tailhex-Limit-Per-Min": "250",
                                                 "X-Tailhex-Quota-Month": "7500000", "X-Tailhex-Used-Month": "42"}))
    client, _ = make(api)
    assert client.limits is None
    result = client.military()
    for limits in (result.limits, client.limits):
        assert limits is not None
        assert (limits.plan, limits.limit_per_min, limits.quota_month, limits.used_month) == ("crew", 250, 7500000, 42)
        assert limits.remaining_month == 7500000 - 42
        assert limits.used_fraction == pytest.approx(42 / 7500000)
        assert limits.headers["X-Tailhex-Plan"] == "crew"


@pytest.mark.parametrize("sent, plan", [("starter", "solo"), ("pro", "crew"), ("production", "operator"),
                                         ("Operator", "operator"), ("free", "free")])
def test_former_plan_ids_are_mapped(sent: str, plan: str) -> None:
    limits = tailhex.Limits.from_headers({"x-tailhex-plan": sent})
    assert limits is not None and limits.plan == plan


def test_no_plan_headers_no_limits(api: FakeApi) -> None:
    api.add("/mil", reply(name="empty", plan_headers=False))
    client, _ = make(api)
    assert client.military().limits is None


def test_usage_is_one_empty_lookup(api: FakeApi) -> None:
    api.add("/icao/000000", reply(name="empty"))
    client, _ = make(api)
    limits = client.usage()
    assert api.paths == ["/icao/000000"]
    assert (limits.plan, limits.used_month, limits.remaining_month) == ("free", 1234, 200000 - 1234)


def test_usage_without_headers_is_an_error(api: FakeApi) -> None:
    api.add("/icao/000000", reply(name="empty", plan_headers=False))
    client, _ = make(api)
    with pytest.raises(ApiError, match="X-Tailhex"):
        client.usage()


# -------------------------------------------------------------------- errors

@pytest.mark.parametrize("status, name, exc, section", [
    (400, "error_400", BadRequestError, "#400"),
    (401, "error_401", AuthError, "#401"),
    (403, "error_403_radius", RadiusError, "#403-radius"),
    (403, "error_403_addon", AddonRequiredError, "#403-addon"),
    (404, "error_404", NotFoundError, "#404"),
    (429, "error_429_month", QuotaExceededError, "#429"),
])
def test_errors_map_to_exceptions_and_are_never_retried(api: FakeApi, status: int, name: str, exc: type,
                                                       section: str) -> None:
    api.add("/mil", reply(status, name=name))
    client, waits = make(api)
    with pytest.raises(exc) as info:
        client.military()
    error = info.value
    assert len(api.requests) == 1 and waits == []
    assert error.status == status and error.message == fixture(name)["msg"]
    assert error.docs_url.endswith(section)
    assert str(error).startswith(f"HTTP {status}: ") and error.docs_url in str(error)
    assert error.limits is not None and error.limits.plan == "free"
    assert not error.retryable


def test_error_details(api: FakeApi) -> None:
    api.add("/lat/40/lon/-73/dist/400", reply(403, name="error_403_radius"))
    api.add("/ladd", reply(403, name="error_403_addon"))
    api.add("/sqk/7700", reply(429, name="error_429_month"))
    client, _ = make(api)
    with pytest.raises(RadiusError) as radius:
        client.near(40, -73, 400)
    assert radius.value.max_radius_nm == 250 and radius.value.plans_url == "https://tailhex.com/api/#plans"
    assert isinstance(radius.value, PlanLimitError)
    with pytest.raises(AddonRequiredError) as addon:
        client.ladd()
    assert addon.value.code == "addon-required" and addon.value.addon == "ladd_pia"
    with pytest.raises(QuotaExceededError) as quota:
        client.by_squawk(7700)
    assert quota.value.quota_month == 200000 and quota.value.resets == "2027-01-01"


def test_docs_link_falls_back_to_the_documented_section(api: FakeApi) -> None:
    api.add("/mil", reply(400, {"msg": "bad"}))
    client, _ = make(api)
    with pytest.raises(BadRequestError) as info:
        client.military()
    assert info.value.docs_url == "https://tailhex.com/docs/errors/#400"


def test_the_live_401_help_link_is_kept_as_sent(api: FakeApi) -> None:
    api.add("/mil", reply(401, name="error_401", plan_headers=False))
    client, _ = make(api)
    with pytest.raises(AuthError) as info:
        client.military()
    assert info.value.docs_url == fixture("error_401")["help"]
    assert info.value.limits is None


def test_html_error_page_is_explained(api: FakeApi) -> None:
    api.add("/mil", reply(403, raw=b"<!DOCTYPE html><html><body>blocked</body></html>", plan_headers=False))
    client, _ = make(api)
    with pytest.raises(ApiError) as info:
        client.military()
    assert info.value.status == 403 and "HTML page" in info.value.message
    assert type(info.value) is ApiError


def test_a_200_that_is_not_json_is_a_transport_error(api: FakeApi) -> None:
    api.add("/mil", reply(raw=b"not json"))
    client, waits = make(api)
    with pytest.raises(TransportError, match="not JSON"):
        client.military()
    assert waits == []


def test_a_200_that_is_not_an_object(api: FakeApi) -> None:
    api.add("/mil", reply(body=[1, 2]))
    client, _ = make(api)
    with pytest.raises(ApiError, match="JSON object"):
        client.military()


def test_redirects_are_not_followed(api: FakeApi) -> None:
    api.add("/mil", reply(301, raw=b"", headers={"Location": "https://example.com/elsewhere"}, plan_headers=False))
    client, _ = make(api)
    with pytest.raises(ApiError) as info:
        client.military()
    assert info.value.status == 301
    assert len(api.requests) == 1


def test_no_key(api: FakeApi) -> None:
    with pytest.raises(AuthError, match="TAILHEX_API_KEY") as info:
        Client()
    assert info.value.status is None and "https://tailhex.com/api/#key" in info.value.message


def test_key_from_the_environment(api: FakeApi, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAILHEX_API_KEY", "  th_from_env \n")
    api.add("/mil", reply(name="empty"))
    client = Client(base_url=api.url)
    client.military()
    assert api.last["headers"]["api-auth"] == "th_from_env"
    assert "th_from_env" not in repr(client)


# ------------------------------------------------------------------- retries

def test_rate_limit_waits_retry_after_then_succeeds(api: FakeApi) -> None:
    api.add("/mil", reply(429, name="error_429_minute", headers={"Retry-After": "3"}), reply(name="mil"))
    seen: List[Tuple[int, float, str]] = []
    client, waits = make(api, on_retry=lambda n, d, r: seen.append((n, d, r)))
    assert len(client.military()) == 2
    assert waits == [3.0] and len(api.requests) == 2
    assert seen[0][:2] == (1, 3.0) and "429" in seen[0][2]


def test_rate_limit_without_retry_after_backs_off(api: FakeApi) -> None:
    api.add("/mil", reply(429, name="error_429_minute"), reply(429, name="error_429_minute"), reply(name="mil"))
    client, waits = make(api)
    client.military()
    assert waits == [1.0, 2.0]


def test_rate_limit_gives_up_after_the_retries(api: FakeApi) -> None:
    api.add("/mil", reply(429, name="error_429_minute", headers={"Retry-After": "2"}))
    client, waits = make(api, retries=2)
    with pytest.raises(RateLimitError) as info:
        client.military()
    assert waits == [2.0, 2.0] and len(api.requests) == 3
    assert info.value.retry_after == 2.0 and info.value.limit_per_min == 20 and info.value.retryable


def test_retry_after_longer_than_the_cap_raises_at_once(api: FakeApi) -> None:
    api.add("/mil", reply(429, name="error_429_minute", headers={"Retry-After": "120"}))
    client, waits = make(api, max_retry_wait=60)
    with pytest.raises(RateLimitError) as info:
        client.military()
    assert waits == [] and info.value.retry_after == 120.0


def test_no_retries_when_disabled(api: FakeApi) -> None:
    api.add("/mil", reply(503, name="error_503_busy", headers={"Retry-After": "2"}))
    client, waits = make(api, retries=0)
    with pytest.raises(ServiceUnavailableError):
        client.military()
    assert waits == [] and len(api.requests) == 1


def test_monthly_quota_is_never_retried(api: FakeApi) -> None:
    api.add("/mil", reply(429, name="error_429_month", headers={"Retry-After": "1"}))
    client, waits = make(api)
    with pytest.raises(QuotaExceededError):
        client.military()
    assert waits == [] and len(api.requests) == 1


@pytest.mark.parametrize("name, section", [("error_503_busy", "#503-busy"),
                                           ("error_503_priority", "#503-plan-priority")])
def test_503_honours_retry_after(api: FakeApi, name: str, section: str) -> None:
    api.add("/mil", reply(503, name=name, headers={"Retry-After": "4"}), reply(name="mil"))
    client, waits = make(api)
    client.military()
    assert waits == [4.0]
    api.routes.clear()
    api.add("/mil", reply(503, name=name))
    client, waits = make(api, retries=1)
    with pytest.raises(ServiceUnavailableError) as info:
        client.military()
    # Without the header, retry_after_s in the body.
    assert waits == [fixture(name)["retry_after_s"]]
    assert info.value.docs_url.endswith(section) and info.value.code == fixture(name)["code"]


def test_5xx_backs_off_exponentially_and_honours_a_longer_retry_after(api: FakeApi) -> None:
    api.add("/mil", reply(500, name="error_500"), reply(502, raw=b"", headers={"Retry-After": "5"}),
            reply(504, raw=b""), reply(name="mil"))
    client, waits = make(api)
    client.military()
    assert waits == [1.0, 5.0, 4.0]


def test_5xx_gives_up(api: FakeApi) -> None:
    api.add("/mil", reply(500, name="error_500"))
    client, waits = make(api, retries=3, backoff=0.5)
    with pytest.raises(ServerError) as info:
        client.military()
    assert waits == [0.5, 1.0, 2.0] and len(api.requests) == 4
    assert info.value.docs_url == "https://tailhex.com/docs/errors/#5xx"


def test_network_errors_are_retried_then_raised() -> None:
    with socket.socket() as s:  # a port with nothing listening
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    client = Client(KEY, base_url=f"http://127.0.0.1:{port}/api/aircraft/v2", retries=2, timeout=2)
    waits: List[float] = []
    client._sleep = waits.append
    with pytest.raises(TransportError):
        client.military()
    assert waits == [1.0, 2.0]


def test_negative_retries_refused() -> None:
    with pytest.raises(ValueError):
        Client(KEY, retries=-1)
