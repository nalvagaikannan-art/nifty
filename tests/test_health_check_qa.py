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
