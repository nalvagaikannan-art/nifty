import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

from app.api.routes.market import get_mcx_analysis
from app.services import mcx_analysis


def test_mcx_analysis_uses_exact_selected_verified_futures_contract(monkeypatch):
    class FakeAngel:
        async def get_mcx_futures_contracts(self, commodity):
            return [
                {"tradingsymbol": "GOLD27FEB27FUT", "expiry": "2027-02-27", "lot_size": 1},
                {"tradingsymbol": "GOLD29APR27FUT", "expiry": "2027-04-29", "lot_size": 1},
            ]

        get_mcx_futures_candle_data = AsyncMock(
            return_value=[{"timestamp": "2026-12-26T10:00:00+05:30", "close": 70000}]
        )

    fake = FakeAngel()
    seen = {}

    def analyze(candles, contract):
        seen["candles"] = candles
        seen["contract"] = contract
        return {"action": "WAIT", "eligible": False, "reason": "test fixture"}

    monkeypatch.setattr(mcx_analysis, "analyze_mcx_futures", analyze)
    result = asyncio.run(
        get_mcx_analysis("GOLD", "GOLD29APR27FUT", fake)
    )

    assert seen["contract"]["tradingsymbol"] == "GOLD29APR27FUT"
    fake.get_mcx_futures_candle_data.assert_awaited_once_with(
        "GOLD", "FIVE_MINUTE", tradingsymbol="GOLD29APR27FUT"
    )
    assert result["tradingsymbol"] == "GOLD29APR27FUT"
    assert result["contract_expiry"] == "2027-04-29"
    assert result["action"] == "WAIT"


def test_mcx_analysis_rejects_contract_not_in_verified_master():
    class FakeAngel:
        async def get_mcx_futures_contracts(self, commodity):
            return [{"tradingsymbol": "GOLD27FEB27FUT", "expiry": "2027-02-27"}]

        get_mcx_futures_candle_data = AsyncMock()

    fake = FakeAngel()
    result = asyncio.run(get_mcx_analysis("GOLD", "UNVERIFIED-FUT", fake))

    assert result["action"] == "WAIT"
    assert result["eligible"] is False
    assert "not in the active verified contract master" in result["reason"]
    fake.get_mcx_futures_candle_data.assert_not_awaited()


def test_mcx_workspace_exposes_and_uses_selected_contract():
    from pathlib import Path

    template = Path("app/templates/analysis.html").read_text(encoding="utf-8")
    assert 'id="mx-contract-select"' in template
    assert "selectedContract='';" in template
    assert "'<option value=\"\">Select exact contract…</option>'" in template
    assert "if(contracts.length)await refreshQuote()" not in template
    assert "mx-contract-select').addEventListener('change'" in template
    assert "?tradingsymbol='+encodeURIComponent(selectedContract)" in template


def test_mcx_analysis_requires_explicit_contract_selection():
    class FakeAngel:
        async def get_mcx_futures_contracts(self, commodity):
            return [{"tradingsymbol": "GOLD27FEB27FUT", "expiry": "2027-02-27"}]

        get_mcx_futures_candle_data = AsyncMock()

    fake = FakeAngel()
    result = asyncio.run(get_mcx_analysis("GOLD", None, fake))
    assert result["action"] == "WAIT"
    assert result["eligible"] is False
    assert "not in the active verified contract master" in result["reason"]
    fake.get_mcx_futures_candle_data.assert_not_awaited()


def test_mcx_contract_refresh_preserves_only_previous_verified_user_selection():
    template = Path("app/templates/analysis.html").read_text(encoding="utf-8")
    load_start = template.index("async function loadContracts()")
    previous_selection = template.index("const previousContract=selectedContract", load_start)
    reset_selection = template.index("selectedContract='';", load_start)
    contracts_loaded = template.index("contracts=d.contracts||[];", load_start)
    selection_restore = template.index(
        "selectedContract=contracts.some(c=>String(c.tradingsymbol||'')===previousContract)?previousContract:'';",
        load_start,
    )

    assert previous_selection < reset_selection < contracts_loaded < selection_restore
    assert "contracts.some(c=>String(c.tradingsymbol||'')===previousContract)" in template
