import pytest
from types import SimpleNamespace

from app.api.routes import accuracy


@pytest.mark.asyncio
async def test_latest_daily_closing_report_returns_saved_payload(monkeypatch):
    payload = {"report_date_ist": "2026-12-22", "symbols": {"NIFTY": {"status": "ok"}}}
    row = SimpleNamespace(
        report_date_ist="2026-12-22",
        created_at=None,
        payload=payload,
    )

    class Result:
        def scalar_one_or_none(self):
            return row

    class Session:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def execute(self, statement):
            return Result()

    monkeypatch.setattr(accuracy, "AsyncSessionLocal", Session)
    result = await accuracy.latest_daily_closing_report()

    assert result["status"] == "available"
    assert result["report_date_ist"] == "2026-12-22"
    assert result["report"] == payload
    assert result["execution"] == "read_only_observation; no broker orders"


@pytest.mark.asyncio
async def test_latest_daily_closing_report_handles_empty_database(monkeypatch):
    class Result:
        def scalar_one_or_none(self):
            return None

    class Session:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def execute(self, statement):
            return Result()

    monkeypatch.setattr(accuracy, "AsyncSessionLocal", Session)
    result = await accuracy.latest_daily_closing_report()

    assert result["status"] == "not_available"
    assert "No daily closing report" in result["message"]


def test_accuracy_page_contains_daily_report_panel_and_loader():
    from pathlib import Path
    template = Path("app/templates/accuracy.html").read_text(encoding="utf-8")
    assert 'id="daily-closing-report"' in template
    assert "loadDailyClosingReport()" in template
    assert "/api/accuracy/daily-closing-report/latest" in template
    assert "Historical matured outcomes only; not a current recommendation." in template
