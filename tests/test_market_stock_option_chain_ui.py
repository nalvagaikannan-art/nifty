from pathlib import Path


MARKET_TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "templates" / "market.html"


def test_stock_market_page_exposes_ce_pe_chain_panel_and_expiry_selector():
    source = MARKET_TEMPLATE.read_text(encoding="utf-8")
    assert 'id="stock-option-chain-panel"' in source
    assert 'id="stock-chain-expiry"' in source
    assert 'id="stock-chain-rows"' in source
    assert "loadStockOptionChain(curSym)" in source
    assert "loadStockOptionChain(curSym, this.value)" in source


def test_stock_chain_uses_existing_market_api_and_provider_fields():
    source = MARKET_TEMPLATE.read_text(encoding="utf-8")
    assert "'/api/market/option-chain/'" in source
    for field in ("all_expiries", "underlying_price", "data_source",
                  "live_option_data_source", "live_option_ticks_merged",
                  "strikePrice", "openInterest", "changeinOpenInterest",
                  "totalTradedVolume", "lastPrice"):
        assert field in source


def test_missing_option_values_are_not_fabricated_as_zero():
    source = MARKET_TEMPLATE.read_text(encoding="utf-8")
    assert "return '—';" in source
    assert "DATA UNAVAILABLE — no fallback values displayed" in source
    assert "Number(value)" in source


def test_index_tabs_hide_stock_chain_and_clear_stock_selection():
    source = MARKET_TEMPLATE.read_text(encoding="utf-8")
    assert "hideStockOptionChain();" in source
    assert "$('#market-stock-select').val('');" in source
    assert "stockChainRequestId++;" in source


def test_market_spot_requests_abort_and_ignore_stale_symbol_responses():
    source = MARKET_TEMPLATE.read_text(encoding="utf-8")
    assert "var marketRequestId = 0;" in source
    assert "marketSpotRequest.abort();" in source
    assert "requestId !== marketRequestId || curSym !== requestedSymbol" in source
    assert "resetMarketSpotDisplay();" in source


def test_stock_expiry_selector_clears_and_disables_for_new_symbol_until_loaded():
    source = MARKET_TEMPLATE.read_text(encoding="utf-8")
    assert "$expiry.empty().append($('<option>').val('').text('Loading expiries…'));" in source
    assert "$expiry.prop('disabled', true);" in source
    assert "$expiry.prop('disabled', false);" in source
    assert "$expiry.empty().removeData('symbol');" in source

def test_stock_chain_rejects_response_for_a_different_symbol():
    source = MARKET_TEMPLATE.read_text(encoding="utf-8")
    assert "String(d.symbol || '').toUpperCase() !== String(symbol).toUpperCase()" in source

def test_market_spot_display_preserves_real_zero_and_rejects_missing_values():
    source = MARKET_TEMPLATE.read_text(encoding="utf-8")
    assert "function marketNumber(value, maximumFractionDigits)" in source
    assert "value === null || value === undefined || value === ''" in source
    assert "Number.isFinite(number)" in source
    assert "$('#spot-price').text(marketNumber(spot.price, 2));" in source
    assert "$('#spot-high').text(marketNumber(spot.high, 2));" in source
    assert "$('#spot-low').text(marketNumber(spot.low, 2));" in source
    assert "$('#spot-open').text(marketNumber(spot.open, 2));" in source
    assert "$('#spot-prev').text(marketNumber(spot.prev_close, 2));" in source
    assert "var chg = spot.change_percent !== null && spot.change_percent !== undefined" in source
    assert "? spot.change_percent : spot.change" in source
    assert "$('#spot-change').html(marketPercent(chg));" in source
    assert "function marketPercent(value)" in source
    assert "'/api/analysis/decision/'" in source
    assert "var tech = d.technicals || {};" in source
    assert "HISTORICAL / STALE — no fresh entry; WAIT." in source
    assert "number.toFixed(2) + '%</span>'" in source


def test_market_page_exposes_quality_aware_stock_context_and_full_diagnostics():
    source = MARKET_TEMPLATE.read_text(encoding="utf-8")
    for element_id in (
        "market-pcr", "market-pcr-quality", "market-max-pain",
        "market-vix", "market-vix-quality", "market-bias",
        "market-lifecycle", "market-signal-strength",
    ):
        assert f'id="{element_id}"' in source
    assert "pcrQuality.available === true" in source
    assert "vixQuality.available === true" in source
    assert "oi_change_tracked: d.oi_change_tracked || {}" in source
    assert "expiry_risk: d.expiry_risk || {}" in source
    assert "raw.replaceChildren(pre)" in source
