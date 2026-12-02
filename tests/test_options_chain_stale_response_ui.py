from pathlib import Path


OPTIONS_TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "templates" / "options.html"


def test_option_chain_requests_abort_previous_inflight_request():
    source = OPTIONS_TEMPLATE.read_text(encoding="utf-8")
    assert "let optionChainRequestId = 0;" in source
    assert "let activeOptionChainRequest = null;" in source
    assert "activeOptionChainRequest.abort();" in source
    assert "activeOptionChainRequest = $.ajax(" in source


def test_option_chain_ignores_stale_or_wrong_symbol_responses():
    source = OPTIONS_TEMPLATE.read_text(encoding="utf-8")
    assert "requestId !== optionChainRequestId" in source
    assert "symbol !== currentSymbol" in source
    assert "chain.symbol || ''" in source
    assert "response symbol does not match selected symbol" in source
    assert "renderChain(chain, symbol, requestId);" in source


def test_option_chain_clears_old_summary_rows_and_expiries_before_loading():
    source = OPTIONS_TEMPLATE.read_text(encoding="utf-8")
    assert "function clearOptionChainDisplay()" in source
    for selector in (
        "#underlying-price", "#expiry-date", "#pcr-value",
        "#maxpain-value", "#ce-max-oi", "#pe-max-oi",
    ):
        assert selector in source
    assert "$('#option-chain-body').empty();" in source
    assert "$('#expiry-select').hide().find('option:not(:first)').remove();" in source
    assert "clearOptionChainDisplay();" in source
