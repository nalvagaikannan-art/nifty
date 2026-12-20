import base64
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from fastapi.testclient import TestClient

from app.api.routes import calls as calls_routes
from app.config import settings
from app.middleware.auth import AppAuthMiddleware


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return self

    def all(self):
        return self.rows


class FakeSession:
    def __init__(self, rows):
        self.results = [FakeResult(rows), FakeResult([])]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def execute(self, statement):
        return self.results.pop(0)


def make_row(**overrides):
    values = {
        "id": 1,
        "timestamp": datetime.now(timezone.utc).replace(tzinfo=None),
        "exchange": "NSE",
        "segment": "INDEX",
        "symbol": "NIFTY",
        "instrument_type": "OPTION",
        "direction": "BULLISH",
        "opportunity_action": "BUY CE",
        "quality_score": 80,
        "confidence": 80,
        "reference_price": 25000,
        "expiry": None,
        "strike": 25000,
        "option_type": "CE",
        "tradingsymbol": "NIFTY",
        "lifecycle": "CONFIRMED",
        "risk_status": "APPROVED",
        "risk_reason": None,
        "data_source": "test",
        "data_quality": {"market_open": True, "spot_stale": False},
        "evidence": {
            "fresh_entry_allowed": True,
            "candidate_contract_available": True,
            "candidate_contract": {
                "symbol": "NIFTY", "type": "CE", "expiry": "2026-12-24",
                "strike": 25000, "entry_price": 150, "sl": 120,
                "t1": 180, "t2": 210, "t3": 240, "rr": 2.0,
                "lot_size": 65,
            },
            "price_levels": {
                "entry_zone": {"low": 24980, "high": 25020},
                "target_1": 25100, "target_2": 25200,
                "stop_loss": 24900, "invalidation_level": 24880,
                "basis": "test",
            },
        },
        "invalidation": {},
    }
    values.update(overrides)
    return SimpleNamespace(**values)


async def fetch_snapshot(monkeypatch, row):
    rows = row if isinstance(row, list) else ([row] if row else [])
    monkeypatch.setattr(
        calls_routes, "AsyncSessionLocal",
        lambda: FakeSession(rows)
    )
    app = FastAPI()
    app.include_router(calls_routes.router, prefix="/api/calls")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.get("/api/calls/snapshot")


@pytest.mark.asyncio
async def test_calls_snapshot_returns_empty_read_only_snapshot(monkeypatch):
    response = await fetch_snapshot(monkeypatch, None)
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 0
    assert data["opportunities"] == []
    assert "not calibrated" in data["note"].lower()


@pytest.mark.asyncio
async def test_calls_snapshot_allows_only_fully_valid_entry(monkeypatch):
    response = await fetch_snapshot(monkeypatch, make_row())
    assert response.status_code == 200
    assert response.json()["opportunities"][0]["fresh_entry_allowed"] is True


@pytest.mark.parametrize("overrides", [
    {"evidence": {"fresh_entry_allowed": True}},
    {"evidence": {
        "fresh_entry_allowed": True,
        "candidate_contract_available": True,
        "candidate_contract": {"symbol": "NIFTY"},
    }},
    {"evidence": {
        "fresh_entry_allowed": True,
        "candidate_contract_available": True,
        "candidate_contract": {},
        "price_levels": {},
    }},
    {"evidence": {
        "fresh_entry_allowed": True,
        "candidate_contract_available": True,
        "candidate_contract": {
            "symbol": "NIFTY", "type": "PE", "expiry": "2026-12-24",
            "strike": 25000, "entry_price": 150, "sl": 120,
            "t1": 180, "t2": 210, "t3": 240, "rr": 2.0,
            "lot_size": 65,
        },
        "price_levels": {
            "entry_zone": {"low": 24980, "high": 25020},
            "target_1": 25100, "target_2": 25200,
            "stop_loss": 24900, "invalidation_level": 24880,
        },
    }},
    {"evidence": {
        "fresh_entry_allowed": True,
        "candidate_contract_available": True,
        "candidate_contract": {
            "symbol": "NIFTY", "type": "CE", "expiry": "2026-12-24",
            "strike": 25000, "entry_price": 150, "sl": 160,
            "t1": 180, "t2": 210, "t3": 240, "rr": 2.0,
            "lot_size": 65,
        },
        "price_levels": {
            "entry_zone": {"low": 24980, "high": 25020},
            "target_1": 25100, "target_2": 25200,
            "stop_loss": 24900, "invalidation_level": 24880,
        },
    }},
    {"data_quality": {"market_open": False, "spot_stale": False}},
    {"data_quality": {"market_open": True, "spot_stale": True}},
    {"opportunity_action": "SELL PE"},
    {"lifecycle": "WATCH"},
    {"risk_status": "UNASSESSED"},
    {"timestamp": datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=10)},
    {"timestamp": datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=1)},
])
@pytest.mark.asyncio
async def test_calls_snapshot_never_upgrades_invalid_entry(monkeypatch, overrides):
    response = await fetch_snapshot(monkeypatch, make_row(**overrides))
    assert response.status_code == 200
    assert response.json()["opportunities"][0]["fresh_entry_allowed"] is False


def test_calls_snapshot_requires_basic_auth(monkeypatch):
    monkeypatch.setattr(
        calls_routes, "AsyncSessionLocal",
        lambda: FakeSession([])
    )
    monkeypatch.setattr(settings, "env", "production")
    monkeypatch.setattr(settings, "app_auth_username", "qa-user")
    monkeypatch.setattr(settings, "app_auth_password", "qa-secret")

    app = FastAPI()
    app.add_middleware(AppAuthMiddleware)
    app.include_router(calls_routes.router, prefix="/api/calls")

    with TestClient(app) as client:
        denied = client.get("/api/calls/snapshot")
        assert denied.status_code == 401
        assert denied.headers["www-authenticate"].startswith("Basic")

        token = base64.b64encode(b"qa-user:qa-secret").decode()
        allowed = client.get(
            "/api/calls/snapshot",
            headers={"Authorization": f"Basic {token}"},
        )
        assert allowed.status_code == 200
        assert allowed.json()["count"] == 0


@pytest.mark.asyncio
async def test_calls_snapshot_selects_latest_observation_for_symbol(monkeypatch):
    older = make_row(
        id=1,
        timestamp=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=2),
    )
    newer = make_row(
        id=2,
        timestamp=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1),
        quality_score=95,
    )

    response = await fetch_snapshot(monkeypatch, [newer, older])

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["opportunities"][0]["quality_score"] == 95
