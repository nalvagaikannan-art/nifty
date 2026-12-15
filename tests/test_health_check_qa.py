import importlib.util
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "health_check.py"
SPEC = importlib.util.spec_from_file_location("health_check_qa", SCRIPT)
health = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(health)


def payload(source="angel_one_websocket", market_open=True,
            exchange_timestamp=100000):
    return {
        "symbol": "NIFTY",
        "price": 25000,
        "data_source": source,
        "timestamp": "2026-12-04T10:00:00+05:30",
        "market_open": market_open,
        "exchange_timestamp": exchange_timestamp,
    }


def test_fresh_websocket_data_passes():
    result = health.evaluate_payload(
        "NIFTY", payload(), now_epoch=100.0
    )
    assert result["overall_status"] == "PASS"
    assert result["exchange_freshness"] == "FRESH"


def test_stale_websocket_data_fails():
    result = health.evaluate_payload(
        "NIFTY", payload(exchange_timestamp=80000), now_epoch=100.0
    )
    assert result["overall_status"] == "FAIL"
    assert result["exchange_freshness"] == "STALE"


def test_rest_data_is_unverified_not_exchange_fresh():
    result = health.evaluate_payload(
        "NIFTY", payload(source="angel_one"), now_epoch=100.0
    )
    assert result["overall_status"] == "WARN"
    assert result["exchange_freshness"] == "UNVERIFIED"


def test_closed_market_does_not_require_exchange_freshness():
    result = health.evaluate_payload(
        "NIFTY", payload(market_open=False), now_epoch=100.0
    )
    assert result["overall_status"] == "PASS"
    assert result["exchange_freshness"] == "NOT_APPLICABLE"


def test_unknown_market_state_is_warn_and_safe_closed_default():
    data = payload()
    data.pop("market_open")
    result = health.evaluate_payload("NIFTY", data, now_epoch=100.0)

    assert result["overall_status"] == "WARN"
    assert result["market_open"] is False
    assert result["market_open_known"] is False


def test_symbol_mismatch_fails():
    data = payload()
    data["symbol"] = "BANKNIFTY"

    result = health.evaluate_payload("NIFTY", data, now_epoch=100.0)
    assert result["overall_status"] == "FAIL"
    assert "symbol_mismatch" in result["error"]


def test_invalid_price_fails():
    data = payload()
    data["price"] = float("nan")

    result = health.evaluate_payload("NIFTY", data, now_epoch=100.0)
    assert result["overall_status"] == "FAIL"


def test_run_checks_keeps_symbol_failures_isolated():
    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            import json
            return json.dumps(payload()).encode("utf-8")

    def opener(request, timeout):
        if "BANKNIFTY" in request.full_url:
            raise TimeoutError()
        return FakeResponse()

    result = health.run_checks(
        "http://fixture.invalid",
        symbols=("NIFTY", "BANKNIFTY"),
        opener=opener,
        now_epoch=100.0,
    )

    assert result["overall_status"] == "FAIL"
    assert result["symbols_checked"] == 2
    assert result["results"][0]["overall_status"] == "PASS"
    assert result["results"][1]["overall_status"] == "FAIL"
    assert result["exit_code"] == 2


# App authentication regression coverage
import base64
from starlette.requests import Request
from starlette.responses import Response
from app.middleware import auth as app_auth


def _auth_request(authorization=None, path="/dashboard"):
    headers = []
    if authorization is not None:
        headers.append((b"authorization", authorization.encode("ascii")))
    return Request({
        "type": "http", "http_version": "1.1", "method": "GET",
        "scheme": "https", "path": path, "raw_path": path.encode(),
        "query_string": b"", "headers": headers,
        "client": ("127.0.0.1", 12345), "server": ("testserver", 443),
    })


def _auth_response(status_code):
    return Response(status_code=status_code)


async def _auth_response_200(request):
    return _auth_response(200)


async def _auth_response_204(request):
    return _auth_response(204)


@pytest.mark.asyncio
async def test_auth_health_probe_is_public(monkeypatch):
    monkeypatch.setattr(app_auth.settings, "app_auth_username", "user")
    monkeypatch.setattr(app_auth.settings, "app_auth_password", "secret")
    middleware = app_auth.AppAuthMiddleware(app=lambda scope, receive, send: None)
    response = await middleware.dispatch(_auth_request(path="/healthz"), _auth_response_200)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_auth_production_fails_closed_without_credentials(monkeypatch):
    monkeypatch.setattr(app_auth.settings, "env", "production")
    monkeypatch.setattr(app_auth.settings, "app_auth_username", None)
    monkeypatch.setattr(app_auth.settings, "app_auth_password", None)
    middleware = app_auth.AppAuthMiddleware(app=lambda scope, receive, send: None)
    response = await middleware.dispatch(_auth_request(), lambda request: _auth_response(200))
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_auth_requires_basic_credentials_and_accepts_valid_pair(monkeypatch):
    monkeypatch.setattr(app_auth.settings, "app_auth_username", "user")
    monkeypatch.setattr(app_auth.settings, "app_auth_password", "secret")
    middleware = app_auth.AppAuthMiddleware(app=lambda scope, receive, send: None)

    missing = await middleware.dispatch(_auth_request(), lambda request: _auth_response(200))
    assert missing.status_code == 401
    assert missing.headers["www-authenticate"].startswith("Basic ")

    token = base64.b64encode(b"user:secret").decode("ascii")
    valid = await middleware.dispatch(
        _auth_request(authorization=f"Basic {token}"),
        _auth_response_204,
    )
    assert valid.status_code == 204


@pytest.mark.asyncio
@pytest.mark.parametrize("authorization", [
    "Bearer token",
    "Basic invalid-base64!",
    "Basic " + base64.b64encode(b"user:wrong").decode("ascii"),
    "Basic " + base64.b64encode(b"missing-separator").decode("ascii"),
])
async def test_auth_rejects_invalid_credentials(monkeypatch, authorization):
    monkeypatch.setattr(app_auth.settings, "app_auth_username", "user")
    monkeypatch.setattr(app_auth.settings, "app_auth_password", "secret")
    middleware = app_auth.AppAuthMiddleware(app=lambda scope, receive, send: None)
    response = await middleware.dispatch(
        _auth_request(authorization=authorization),
        lambda request: _auth_response(200),
    )
    assert response.status_code == 401


def test_basic_auth_header_requires_both_credentials():
    assert health.basic_auth_header() is None
    assert health.basic_auth_header("qa-user", "qa-secret").startswith("Basic ")
    with pytest.raises(ValueError):
        health.basic_auth_header("qa-user", None)
    with pytest.raises(ValueError):
        health.basic_auth_header(None, "qa-secret")


def test_probe_symbol_sends_basic_auth_header():
    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            import json
            return json.dumps(payload()).encode("utf-8")

    captured = {}

    def opener(request, timeout):
        captured["authorization"] = request.get_header("Authorization")
        return FakeResponse()

    header = health.basic_auth_header("qa-user", "qa-secret")
    result = health.probe_symbol(
        "http://fixture.invalid",
        "NIFTY",
        opener=opener,
        now_epoch=100.0,
        authorization=header,
    )

    assert captured["authorization"] == header
    assert result["http_status"] == 200
    assert result["api_status"] == "PASS"


def test_probe_symbol_omits_auth_header_when_not_configured():
    captured = {}

    def opener(request, timeout):
        captured["authorization"] = request.get_header("Authorization")
        raise TimeoutError()

    health.probe_symbol(
        "http://fixture.invalid",
        "NIFTY",
        opener=opener,
    )

    assert captured["authorization"] is None
