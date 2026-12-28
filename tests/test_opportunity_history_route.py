import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.routes import accuracy
from app.services import opportunity_ledger


@pytest.mark.asyncio
async def test_opportunities_endpoint_returns_read_only_history_and_forwards_filters(monkeypatch):
    calls = []

    async def fake_list_opportunities(**kwargs):
        calls.append(kwargs)
        return {
            "days": kwargs["days"],
            "count": 1,
            "opportunities": [
                {"symbol": "NIFTY", "action": "BUY CE", "risk_status": "DENIED"}
            ],
            "note": "Analysis opportunities only. These rows are not orders.",
        }

    monkeypatch.setattr(opportunity_ledger, "list_opportunities", fake_list_opportunities)

    app = FastAPI()
    app.include_router(accuracy.router, prefix="/api/accuracy")

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/accuracy/opportunities",
            params={
                "days": 30, "exchange": "NSE", "segment": "FNO",
                "symbol": "NIFTY", "index_only": "true", "risk_status": "DENIED", "limit": 25,
            },
        )

    assert response.status_code == 200
    assert response.json()["opportunities"][0]["risk_status"] == "DENIED"
    assert "not orders" in response.json()["note"]
    assert calls == [{
        "days": 30, "exchange": "NSE", "segment": "FNO",
        "symbol": "NIFTY", "index_only": True, "risk_status": "DENIED", "limit": 25,
    }]
