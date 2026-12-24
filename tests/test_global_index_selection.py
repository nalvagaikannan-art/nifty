from pathlib import Path

INDEX_TEMPLATES = (
    "dashboard.html", "live.html", "option-view.html", "market.html",
    "options.html", "analysis.html", "accuracy.html", "call-tracker.html",
    "calls.html", "pro.html",
)


def test_index_pages_restore_and_persist_the_shared_index():
    for name in INDEX_TEMPLATES:
        content = Path("app/templates", name).read_text(encoding="utf-8")
        assert "NiftyIndexContext" in content, name

    base = Path("app/templates/base.html").read_text(encoding="utf-8")
    assert 'src="/static/js/index-context.js"' in base
    terminal = Path("app/templates/terminal.html").read_text(encoding="utf-8")
    assert "niftyProSelectedIndexV1" in terminal


def test_shared_index_context_defaults_to_nifty_and_persists_four_indices():
    helper = Path("app/static/js/index-context.js").read_text(encoding="utf-8")
    assert "|| 'NIFTY'" in helper
    assert "localStorage.setItem" in helper
    for symbol in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"):
        assert symbol in helper


def test_call_tracker_no_longer_defaults_to_all_symbols():
    template = Path("app/templates/call-tracker.html").read_text(encoding="utf-8")
    assert 'option value="ALL">All 4 symbols' not in template
    assert "NiftyIndexContext.get()" in template


def test_calls_api_filters_selected_symbol_before_applying_result_limit():
    route = Path("app/api/routes/calls.py").read_text(encoding="utf-8")
    assert 'symbol: str = Query("ALL"' in route
    assert "statement = statement.where(OpportunityLedger.symbol == selected_symbol)" in route


def test_accuracy_daily_report_uses_only_the_selected_global_index():
    template = Path("app/templates/accuracy.html").read_text(encoding="utf-8")
    assert "const symbol = currentSymbol;" in template
    assert "best.symbol === currentSymbol" in template
    assert "loadDailyClosingReport();" in template
