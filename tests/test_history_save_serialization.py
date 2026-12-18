import asyncio
from datetime import datetime


def test_concurrent_ai_history_saves_serialize_check_and_write(monkeypatch):
    from app.services import history_service as hs

    fixed_now = datetime(2026, 10, 12, 7, 45, 0)
    rows = []

    class FakeResult:
        def scalar_one_or_none(self):
            return rows[-1] if rows else None

        def scalars(self):
            return self

        def all(self):
            return list(rows)

    class FakeSession:
        def __init__(self):
            self.pending = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def execute(self, statement):
            # Yield at DB read boundaries to reproduce overlapping requests.
            await asyncio.sleep(0)
            return FakeResult()

        def add(self, row):
            self.pending.append(row)

        async def commit(self):
            # Yield before commit so concurrent callers can overlap unless
            # the shared save lock protects the complete check-write section.
            await asyncio.sleep(0)
            for row in self.pending:
                row.timestamp = fixed_now
                rows.append(row)
            self.pending.clear()

    monkeypatch.setattr(hs, "AsyncSessionLocal", lambda: FakeSession())
    monkeypatch.setattr(hs, "now_utc_naive", lambda: fixed_now)

    payload = {
        "market_snapshot_timestamp": "2026-10-12T13:15:00+05:30",
        "signal_action": "WAIT",
    }

    async def run_concurrent_saves():
        await asyncio.gather(
            hs.save_analysis_result("NIFTY", "ai", dict(payload)),
            hs.save_analysis_result("NIFTY", "ai", dict(payload)),
        )

    asyncio.run(run_concurrent_saves())

    assert len(rows) == 1, (
        f"expected one persisted row from concurrent saves; got {len(rows)}"
    )
    assert rows[0].symbol == "NIFTY"
    assert rows[0].analysis_type == "ai"
    assert rows[0].result["market_snapshot_timestamp"] == (
        "2026-10-12T13:15:00+05:30"
    )


def test_compact_ai_history_preserves_accuracy_and_risk_fields():
    from app.services.history_service import compact_ai_history_result

    authority = {
        "approved": True,
        "action": "BUY CE",
        "snapshot": {
            "selected_contract": {
                "symbol": "NIFTY",
                "type": "CE",
                "strike": 25000,
            }
        },
    }
    recommendation = {
        "available": True,
        "symbol": "NIFTY",
        "type": "CE",
        "strike": 25000,
        "expiry": "2026-10-15",
        "extra_nested_field": {"preserve": True},
    }
    source = {
        "market_snapshot_timestamp": "2026-10-12T13:15:00+05:30",
        "symbol": "NIFTY",
        "all_reasons": ["bullish"],
        "market_bias": "bullish",
        "max_pain": 25000,
        "technicals": {"atr": 100},
        "vix": 14,
        "preferred_side": "CALL",
        "signal_lifecycle": "CONFIRMED_CALL",
        "signal_active_side": "CALL",
        "confidence": 70,
        "signal_strength": 70,
        "signal_action": "CALL_BUY",
        "best_strategy": "BUY CE",
        "volatility_regime": "normal",
        "metadata_version": 2,
        "fresh_entry_allowed": True,
        "entry_risk_authority": authority,
        "recommended_option": recommendation,
        "large_unused_response": "omit",
    }

    compact = compact_ai_history_result(source)

    assert compact["history_payload_version"] == 1
    assert compact["market_snapshot_timestamp"] == source["market_snapshot_timestamp"]
    assert compact["entry_risk_authority"] == authority
    assert compact["recommended_option"] == recommendation
    assert "large_unused_response" not in compact
    assert "large_unused_response" in source


def test_save_analysis_result_persists_compact_ai_payload(monkeypatch):
    from app.services import history_service as hs

    rows = []

    class FakeResult:
        def scalar_one_or_none(self):
            return None

        def scalars(self):
            return self

        def all(self):
            return []

    class FakeSession:
        def __init__(self):
            self.pending = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def execute(self, statement):
            return FakeResult()

        def add(self, row):
            self.pending.append(row)

        async def commit(self):
            rows.extend(self.pending)
            self.pending.clear()

    monkeypatch.setattr(hs, "AsyncSessionLocal", lambda: FakeSession())

    payload = {
        "market_snapshot_timestamp": "2026-10-12T13:15:00+05:30",
        "symbol": "NIFTY",
        "signal_action": "WAIT",
        "large_unused_response": "must not persist",
    }

    asyncio.run(hs.save_analysis_result("NIFTY", "ai", payload))

    assert len(rows) == 1
    assert rows[0].result["history_payload_version"] == 1
    assert rows[0].result["market_snapshot_timestamp"] == (
        payload["market_snapshot_timestamp"]
    )
    assert "large_unused_response" not in rows[0].result
    assert "large_unused_response" in payload


def test_save_analysis_result_preserves_daily_closing_report_payload(monkeypatch):
    from app.services import history_service as hs

    rows = []

    class FakeResult:
        def scalar_one_or_none(self):
            return None

        def scalars(self):
            return self

        def all(self):
            return []

    class FakeSession:
        def __init__(self):
            self.pending = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def execute(self, statement):
            return FakeResult()

        def add(self, row):
            self.pending.append(row)

        async def commit(self):
            rows.extend(self.pending)
            self.pending.clear()

    monkeypatch.setattr(hs, "AsyncSessionLocal", lambda: FakeSession())

    payload = {
        "report_date": "2026-10-12",
        "summary": {"signals": 10, "accuracy": 75},
        "large_report_section": "must remain intact",
    }

    asyncio.run(
        hs.save_analysis_result("NIFTY", "daily_closing_report", payload)
    )

    assert len(rows) == 1
    assert rows[0].result == payload
