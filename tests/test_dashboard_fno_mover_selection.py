from pathlib import Path


DASHBOARD = Path(__file__).resolve().parents[1] / "app" / "templates" / "dashboard.html"


def test_fno_mover_cards_are_keyboard_accessible_stock_selection_controls():
    source = DASHBOARD.read_text(encoding="utf-8")
    assert '<button type="button" class="lt-all-signal-card wait" data-fno-symbol="' in source
    assert 'aria-label="Select ' in source
    assert "card.addEventListener('click'" in source
    assert "ltSelectFnoStock(card.getAttribute('data-fno-symbol'))" in source


def test_selecting_a_mover_keeps_the_stock_selected_in_dashboard_dropdown():
    source = DASHBOARD.read_text(encoding="utf-8")
    helper_start = source.index("function ltSelectFnoStock(symbol)")
    helper_end = source.index("// ── Symbol selector ──", helper_start)
    helper = source[helper_start:helper_end]
    assert "stockSelect.value = sym" in helper
    assert "ltSetSym(null, sym)" in helper
    selector_start = source.index("function ltSetSym(btn, sym)")
    selector_end = source.index("// ── Refresh ──", selector_start)
    selector = source[selector_start:selector_end]
    assert "return option.value === sym" in selector
    assert "stockSelect.value = hasStockOption ? sym : ''" in selector


def test_fno_scan_status_keeps_quoted_count_interpolation_valid():
    source = DASHBOARD.read_text(encoding="utf-8")
    assert "'Quoted '+Number(data.quoted_count||0)+' / '+Number(data.universe_count||0)" in source
    assert "'Quoted +Number(data.quoted_count" not in source
