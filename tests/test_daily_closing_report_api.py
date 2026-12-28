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
    assert result["all_index_comparison"]["report_date_ist"] == "2026-12-22"
    assert result["all_index_comparison"]["status"] == "available"
    assert [
        row["symbol"] for row in result["all_index_comparison"]["symbols"]
    ] == ["NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"]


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
    assert result["all_index_comparison"]["status"] == "not_available"
    assert len(result["all_index_comparison"]["symbols"]) == 4


@pytest.mark.asyncio
async def test_latest_daily_closing_report_withholds_future_and_invalid_accuracy(monkeypatch):
    outcomes = [
        {
            "action": action,
            "status": "graded",
            "premium_net_grade": "correct",
        }
        for action in ("BUY CE", "BUY PE")
        for _ in range(5)
    ]

    for report_date in ("2099-12-31", "not-a-date"):
        payload = {
            "report_date_ist": report_date,
            "symbols": {
                symbol: {
                    "status": "ok",
                    "ledger_performance": {
                        "fresh_entry_performance": {
                            "contract_episode_results": outcomes,
                        },
                    },
                }
                for symbol in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX")
            },
        }
        row = SimpleNamespace(
            report_date_ist=report_date,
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
        comparison = result["all_index_comparison"]

        assert comparison["report_age"] in {"future_dated", "date_unavailable"}
        for symbol_row in comparison["symbols"]:
            assert symbol_row["actions"]["BUY CE"]["accuracy_pct"] is None
            assert symbol_row["actions"]["BUY PE"]["accuracy_pct"] is None


def test_accuracy_page_contains_daily_report_panel_and_loader():
    from pathlib import Path
    template = Path("app/templates/accuracy.html").read_text(encoding="utf-8")
    assert 'id="daily-closing-report"' in template
    assert "loadDailyClosingReport()" in template
    assert "/api/accuracy/daily-closing-report/latest" in template
    assert "Historical paper outcomes only; not a current recommendation." in template
    assert 'id="accuracy-all-mode"' in template
    assert 'id="accuracy-single-mode"' in template
    assert 'id="accuracy-all-refresh"' in template
