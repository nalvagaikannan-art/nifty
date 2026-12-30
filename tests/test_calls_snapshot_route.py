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
    action = str(overrides.get("opportunity_action", "BUY CE")).strip().upper()
    lifecycle = str(overrides.get(
        "lifecycle",
        "CONFIRMED_CALL" if action == "BUY CE" else "CONFIRMED_PUT",
    )).strip().upper()
    option_type = "CE" if action == "BUY CE" else "PE"
    price_levels = (
        {
            "entry_zone": {"low": 24980, "high": 25020},
            "target_1": 25100, "target_2": 25200,
            "stop_loss": 24900, "invalidation_level": 24880,
            "basis": "test",
        }
        if action == "BUY CE"
        else {
            "entry_zone": {"low": 24980, "high": 25020},
            "target_1": 24900, "target_2": 24800,
            "stop_loss": 25100, "invalidation_level": 25120,
            "basis": "test",
        }
    )
    values = {
        "id": 1,
        "timestamp": datetime.now(timezone.utc).replace(tzinfo=None),
        "exchange": "NSE",
        "segment": "INDEX",
        "symbol": "NIFTY",
        "instrument_type": "OPTION",
        "direction": "BULLISH",
        "opportunity_action": action,
        "quality_score": 80,
        "confidence": 80,
        "reference_price": 25000,
        "expiry": "2026-12-24",
        "strike": 25000,
        "option_type": option_type,
        "tradingsymbol": "NIFTY",
        "lifecycle": lifecycle,
        "risk_status": "APPROVED",
        "risk_reason": None,
        "data_source": "test",
        "data_quality": {"market_open": True, "spot_stale": False},
        "evidence": {
            "fresh_entry_allowed": True,
            "risk_assessed_action": action,
            "strategy_decision": {
                "metadata_version": 2,
                "signal_action": action,
                "fresh_entry_allowed": True,
                "lifecycle": lifecycle,
                "entry_risk_authority": None,
            },
            "candidate_contract_available": True,
            "candidate_contract": {
                "symbol": "NIFTY", "type": option_type, "expiry": "2026-12-24",
                "strike": 25000, "entry_price": 150, "sl": 120,
                "t1": 180, "t2": 210, "t3": 240, "rr": 2.0,
                "lot_size": 65,
            },
            "price_levels": price_levels,
        },
        "invalidation": {},
    }
    from app.services.entry_risk_authority import build_entry_risk_authority

    authority = build_entry_risk_authority(
        action=action,
        risk_assessment={
            "allowed": True,
            "lots": 1,
            "quantity": 65,
            "max_loss": 1950,
            "max_risk_amount": 2000,
            "risk_per_lot": 1950,
            "no_trade_reasons": [],
            "reasons": ["Test approval"],
            "warnings": [],
        },
        selected_contract={
            "symbol": "NIFTY",
            "type": option_type,
            "expiry": "2026-12-24",
            "strike": 25000,
            "entry_price": 150,
            "sl": 120,
            "t1": 180,
            "t2": 210,
            "t3": 240,
            "rr": 2,
        },
        trade_levels={
            "option_entry": 150,
            "option_sl": 120,
            "option_t1": 180,
            "option_t2": 210,
            "option_t3": 240,
            "option_rr_ratio": 2,
        },
        lot_size=65,
    )
    values["evidence"]["strategy_decision"]["entry_risk_authority"] = authority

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


@pytest.mark.parametrize(("action", "lifecycle"), [
    ("BUY CE", "CONFIRMED_CALL"),
    ("BUY PE", "CONFIRMED_PUT"),
])
@pytest.mark.asyncio
async def test_calls_snapshot_allows_only_fully_valid_entry(monkeypatch, action, lifecycle):
    response = await fetch_snapshot(
        monkeypatch,
        make_row(opportunity_action=action, lifecycle=lifecycle),
    )
    assert response.status_code == 200
    assert response.json()["opportunities"][0]["fresh_entry_allowed"] is True


@pytest.mark.parametrize(("action", "lifecycle"), [
    ("BUY CE", "CONFIRMED"),
    ("BUY CE", "CONFIRMED_PUT"),
    ("BUY PE", "CONFIRMED"),
    ("BUY PE", "CONFIRMED_CALL"),
])
@pytest.mark.asyncio
async def test_calls_snapshot_rejects_nonmatching_confirmed_lifecycle(
    monkeypatch, action, lifecycle
):
    response = await fetch_snapshot(
        monkeypatch,
        make_row(opportunity_action=action, lifecycle=lifecycle),
    )
    assert response.status_code == 200
    assert response.json()["opportunities"][0]["fresh_entry_allowed"] is False


@pytest.mark.parametrize("mutation", [
    "missing_decision",
    "legacy_version",
    "missing_authority",
    "invalid_authority",
    "action_mismatch",
    "symbol_mismatch",
    "type_mismatch",
    "expiry_mismatch",
    "strike_mismatch",
    "entry_mismatch",
    "stop_mismatch",
    "target_1_mismatch",
    "target_2_mismatch",
    "target_3_mismatch",
    "rr_mismatch",
    "lot_size_mismatch",
])
@pytest.mark.asyncio
async def test_calls_snapshot_fails_closed_without_matching_v2_authority(
    monkeypatch, mutation
):
    row = make_row()
    evidence = row.evidence
    decision = evidence["strategy_decision"]
    if mutation == "missing_decision":
        evidence.pop("strategy_decision")
    elif mutation == "legacy_version":
        decision["metadata_version"] = 1
    elif mutation == "missing_authority":
        decision.pop("entry_risk_authority")
    elif mutation == "invalid_authority":
        decision["entry_risk_authority"]["allowed"] = False
    elif mutation == "action_mismatch":
        decision["signal_action"] = "BUY PE"
    else:
        candidate = evidence["candidate_contract"]
        keys = {
            "symbol_mismatch": ("symbol", "BANKNIFTY"),
            "type_mismatch": ("type", "PE"),
            "expiry_mismatch": ("expiry", "2027-01-28"),
            "strike_mismatch": ("strike", 25100),
            "entry_mismatch": ("entry_price", 151),
            "stop_mismatch": ("sl", 119),
            "target_1_mismatch": ("t1", 181),
            "target_2_mismatch": ("t2", 211),
            "target_3_mismatch": ("t3", 241),
            "rr_mismatch": ("rr", 1.25),
            "lot_size_mismatch": ("lot_size", 30),
        }
        key, value = keys[mutation]
        candidate[key] = value

    response = await fetch_snapshot(monkeypatch, row)
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 1
    assert len(payload["opportunities"]) == 1
    assert payload["opportunities"][0]["fresh_entry_allowed"] is False


@pytest.mark.asyncio
async def test_calls_snapshot_keeps_observation_visible_when_authority_is_missing(monkeypatch):
    row = make_row()
    row.evidence["strategy_decision"].pop("entry_risk_authority")

    response = await fetch_snapshot(monkeypatch, row)

    assert response.status_code == 200
    opportunity = response.json()["opportunities"][0]
    assert opportunity["action"] == "BUY CE"
    assert opportunity["fresh_entry_allowed"] is False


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
