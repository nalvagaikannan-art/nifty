from pathlib import Path


ANALYSIS = Path(__file__).resolve().parents[1] / "app" / "templates" / "analysis.html"


def test_analysis_symbol_or_expiry_change_resets_previous_snapshot_before_queueing():
    source = ANALYSIS.read_text(encoding="utf-8")
    assert "var analysisDisplayedKey = curSym + '|';" in source
    assert "function resetAnalysisForSymbol(symbol, displayKey)" in source
    load_start = source.index("function loadAll(sym, force, expiry)")
    load_end = source.index("// SAFETY UI GUARD:", load_start)
    load = source[load_start:load_end]
    reset_call = load.index("resetAnalysisForSymbol(sym, requestedDisplayKey)")
    queue_check = load.index("if(analysisLoadInFlight)")
    assert reset_call < queue_check
    assert "requestedDisplayKey = sym + '|' + expiry" in load


def test_analysis_reset_clears_prior_symbol_metrics_and_hides_prior_recommendations():
    source = ANALYSIS.read_text(encoding="utf-8")
    start = source.index("function resetAnalysisForSymbol(symbol, displayKey)")
    end = source.index("function renderRecommendedOption(rec)", start)
    reset = source[start:end]
    for selector in (
        "#bull-val", "#bear-val", "#sig-conf", "#tf-5", "#a-pcr",
        "#ai-reason", "#analysis-data-summary", "#v2-dashboard",
        "#strikes-grid", "#rec-option-card", "#signal-history-body",
        "#status-banners", "#live-position-status",
    ):
        assert selector in reset
