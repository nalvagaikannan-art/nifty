from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import deps
from app.api.routes import mcx


IST = ZoneInfo("Asia/Kolkata")


class FakeAngelSession:
    def __init__(self):
        self.catalog_calls = 0
        self.contract_calls = []
        self.quote_calls = []
        self.candle_calls = []
        self.probe_calls = []

    async def get_mcx_commodity_catalog(self):
        self.catalog_calls += 1
        return {
            "exchange": "MCX",
            "source": "angel_one_instrument_master",
            "available": True,
            "commodities": [{"commodity": "GOLD", "futures_contracts": 1,
                             "options_contracts": 2, "options_available": True}],
        }

    async def get_mcx_futures_contracts(self, commodity):
        self.contract_calls.append(commodity)
        return [{
            "exchange": "MCX", "token": "123", "name": commodity,
            "tradingsymbol": f"{commodity}31DEC26FUT", "expiry": "2026-12-31",
            "tick_size": 1.0, "lot_size": 1, "instrumenttype": "FUTCOM",
        }]

    async def get_mcx_futures_ltp(self, commodity, tradingsymbol=None):
        self.quote_calls.append((commodity, tradingsymbol))
        return {
            "tradingsymbol": f"{commodity}31DEC26FUT",
            "ltp": 1000.0, "source": "angel_one_mcx_ltp",
        }

    async def get_mcx_futures_candle_data(self, commodity, interval, tradingsymbol=None):
        self.candle_calls.append((commodity, interval, tradingsymbol))
        now = datetime.now(IST)
        rows, price = [], 1000.0
        for i in range(40):
            previous = price
            price += 1.0
            rows.append({
                "timestamp": (now - timedelta(minutes=5 * (39 - i))).isoformat(),
                "open": previous, "high": price + 0.5,
                "low": previous - 0.5, "close": price, "volume": 100,
            })
        return rows

    async def probe_mcx_optfut_quotes(self, commodity):
        self.probe_calls.append(commodity)
        return {
            "available": True, "exchange": "MCX", "commodity": commodity,
            "mode": "READ_ONLY_QUOTE_PROBE", "request_count": 1,
            "order_api_called": False, "quotes": [],
        }


@pytest.fixture
async def client():
    session = FakeAngelSession()
    app = FastAPI()
    app.include_router(mcx.router, prefix="/api/mcx")
    app.dependency_overrides[deps.get_angel_session] = lambda: session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http, session


async def test_catalog_uses_verified_angel_instrument_master(client):
    http, session = client
    response = await http.get("/api/mcx/catalog")
    assert response.status_code == 200
    assert response.json()["source"] == "angel_one_instrument_master"
    assert response.json()["commodities"][0]["commodity"] == "GOLD"
    assert session.catalog_calls == 1


async def test_futures_contracts_are_returned_from_server_resolver(client):
    http, session = client
    response = await http.get("/api/mcx/futures/GOLD/contracts")
    assert response.status_code == 200
    payload = response.json()
    assert payload["available"] is True
    assert payload["contracts"][0]["tradingsymbol"] == "GOLD31DEC26FUT"
    assert session.contract_calls == ["GOLD"]


async def test_futures_analysis_uses_live_contract_quote_and_five_minute_candles(client):
    http, session = client
    response = await http.get("/api/mcx/futures/GOLD/analysis")
    assert response.status_code == 200
    payload = response.json()
    assert payload["exchange"] == "MCX"
    assert payload["contract"]["tradingsymbol"] == "GOLD31DEC26FUT"
    assert payload["quote"]["source"] == "angel_one_mcx_ltp"
    assert payload["candle_count"] == 40
    assert payload["analysis"]["source"] == "angel_one_mcx_candles"
    assert payload["execution_enabled"] is False
    assert payload["mode"] == "ANALYSIS_ONLY"
    assert session.quote_calls == [("GOLD", "GOLD31DEC26FUT")]
    assert session.candle_calls == [("GOLD", "FIVE_MINUTE", "GOLD31DEC26FUT")]


async def test_selected_contract_is_verified_and_used_for_quote_and_candles(client):
    http, session = client
    response = await http.get(
        "/api/mcx/futures/GOLD/analysis?contract_symbol=GOLD31DEC26FUT"
    )
    assert response.status_code == 200
    assert response.json()["contract"]["tradingsymbol"] == "GOLD31DEC26FUT"
    assert session.quote_calls == [("GOLD", "GOLD31DEC26FUT")]
    assert session.candle_calls == [("GOLD", "FIVE_MINUTE", "GOLD31DEC26FUT")]


async def test_unverified_selected_contract_is_rejected(client):
    http, session = client
    response = await http.get(
        "/api/mcx/futures/GOLD/analysis?contract_symbol=GOLD01JAN99FUT"
    )
    assert response.status_code == 404
    assert session.quote_calls == []
    assert session.candle_calls == []


async def test_option_quote_probe_is_read_only(client):
    http, session = client
    response = await http.get("/api/mcx/options/GOLD/quote-probe")
    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "READ_ONLY_QUOTE_PROBE"
    assert payload["order_api_called"] is False
    assert session.probe_calls == ["GOLD"]


@pytest.mark.parametrize("path", [
    "/api/mcx/futures/../contracts",
    "/api/mcx/futures/GOLD%2FCRUDE/contracts",
    "/api/mcx/options/GOLD%2FCRUDE/quote-probe",
])
async def test_invalid_commodity_path_is_rejected(client, path):
    http, _ = client
    response = await http.get(path)
    assert response.status_code in (400, 404)


async def test_directional_mcx_analysis_is_saved_as_opportunity_not_trade(client, monkeypatch):
    http, _ = client
    saved = []

    async def capture(**payload):
        saved.append(payload)
        return {"id": 1, "duplicate": False}

    monkeypatch.setattr(mcx, "record_opportunity", capture)
    monkeypatch.setattr(mcx, "analyze_mcx_futures", lambda candles, contract: {
        "action": "LONG_FUTURES",
        "eligible": True,
        "reason": "test trend confirmation",
        "source": "angel_one_mcx_candles",
        "last_candle_at": datetime.now(IST).isoformat(),
        "candle_age_seconds": 30,
        "ltp_reference": 1000.0,
        "rsi14": 60,
        "ema9": 1001,
        "ema21": 999,
        "atr14": 4,
        "risk_reward": 2,
        "stop_reference": 994,
        "target_reference": 1012,
        "execution_enabled": False,
    })
    response = await http.get("/api/mcx/futures/GOLD/analysis")
    assert response.status_code == 200
    assert len(saved) == 1
    assert saved[0]["exchange"] == "MCX"
    assert saved[0]["instrument_type"] == "FUTCOM"
    assert saved[0]["instrument_token"] == "123"
    assert saved[0]["direction"] == "LONG"
    assert saved[0]["opportunity_action"] == "BUY FUTURES"
    assert saved[0]["risk_status"] == "UNASSESSED"
    assert response.json()["execution_enabled"] is False
