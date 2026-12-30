from pathlib import Path

INDEX_TEMPLATES = (
    "dashboard.html", "live.html", "option-view.html", "market.html",
    "options.html", "analysis.html", "accuracy.html", "call-tracker.html",
    "calls.html", "pro.html",
)


def test_index_pages_restore_shared_index_except_page_local_call_tracker():
    for name in INDEX_TEMPLATES:
        if name == "call-tracker.html":
            continue
        content = Path("app/templates", name).read_text(encoding="utf-8")
        assert "NiftyIndexContext" in content, name

    call_tracker = Path("app/templates/call-tracker.html").read_text(encoding="utf-8")
    assert "const initialIndex = 'ALL';" in call_tracker
    assert "NiftyIndexContext" not in call_tracker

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


def test_call_tracker_defaults_to_all_symbols_without_global_index_sync():
    template = Path("app/templates/call-tracker.html").read_text(encoding="utf-8")
    assert '<option value="ALL">ALL INDEX</option>' in template
    assert "const initialIndex = 'ALL';" in template
    assert "NiftyIndexContext" not in template
    assert "if ($symbol.val() !== 'ALL') params.set('symbol', $symbol.val());" in template


def test_calls_api_filters_selected_symbol_before_applying_result_limit():
    route = Path("app/api/routes/calls.py").read_text(encoding="utf-8")
    assert 'symbol: str = Query("ALL"' in route
    assert "statement = statement.where(OpportunityLedger.symbol == selected_symbol)" in route


def test_accuracy_defaults_to_four_index_report_with_separate_single_index_mode():
    template = Path("app/templates/accuracy.html").read_text(encoding="utf-8")
    assert 'id="accuracy-all-mode"' in template
    assert 'id="accuracy-single-mode"' in template
    report_loader = template.split("function loadDailyClosingReport() {", 1)[1]
    report_loader = report_loader.split("\n}\n\n$(document).ready", 1)[0]
    assert "const symbol = currentSymbol;" not in report_loader
    assert "const rows = Array.isArray(comparison.symbols) ? comparison.symbols : [];" in template
    assert "loadDailyClosingReport();" in template


def test_terminal_restores_and_syncs_selected_index_across_tabs():
    terminal = Path("app/templates/terminal.html").read_text(encoding="utf-8")

    assert "const INDEX_CONTEXT_KEY = 'niftyProSelectedIndexV1';" in terminal
    assert "const INDEX_CONTEXT_VALID = ['NIFTY','BANKNIFTY','FINNIFTY','SENSEX'];" in terminal
    assert "let currentSym = readGlobalIndex();" in terminal
    assert "localStorage.setItem(INDEX_CONTEXT_KEY, currentSym)" in terminal
    assert "window.addEventListener('storage'" in terminal
    assert "if(event.key !== INDEX_CONTEXT_KEY) return;" in terminal
    assert "currentSym = next;" in terminal
    assert "loadAll();" in terminal
    assert "b.dataset.sym === currentSym" in terminal
