from pathlib import Path


DASHBOARD = Path("app/templates/dashboard.html").read_text(encoding="utf-8")


def test_all_index_selector_opens_the_single_four_index_detail_board():
    assert 'id="lt-all-index-select"' in DASHBOARD
    assert 'onclick="ltShowAllIndexView()"' in DASHBOARD
    assert 'id="lt-all-index-board"' in DASHBOARD
    assert "ALL INDEX OVERVIEW" in DASHBOARD
    assert "function ltShowAllIndexView()" in DASHBOARD
    assert "scrollIntoView({behavior:'smooth', block:'start'})" in DASHBOARD

    board_start = DASHBOARD.index('id="lt-all-index-board"')
    board_end = DASHBOARD.index('aria-label="Selected symbol signal history"', board_start)
    board = DASHBOARD[board_start:board_end]
    for symbol in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"):
        assert symbol in board


def test_all_index_cards_show_expanded_details_from_existing_read_only_payload():
    assert "function ltAllSignalDetails(d, row)" in DASHBOARD
    assert '<details class="lt-all-signal-details" open>' in DASHBOARD
    for field in (
        "d.signal_lifecycle",
        "d.fresh_entry_allowed",
        "d.entry_risk_authority",
        "d.spot_data_source",
        "d.spot_stale",
        "d.technicals",
        "d.technicals_daily",
        "d.multi_timeframe",
        "d.market_regime",
        "d.confluence",
        "d.pcr_quality",
        "d.vix_quality",
        "d.option_chain_valid",
        "d.data_completeness_pct",
        "d.warnings",
    ):
        assert field in DASHBOARD, f"ALL INDEX detail view is missing {field}"


def test_all_index_detail_values_are_escaped_and_never_fabricated():
    assert "ltEsc(ltAllDetailText(value))" in DASHBOARD
    assert "return 'Not available';" in DASHBOARD
    assert "Opportunity score (probability அல்ல)" in DASHBOARD
    assert "broker order இல்லை" in DASHBOARD
    assert "ltAllSignalDetails((results.find(function(item){return item.symbol === r.symbol;}) || {}).data || {}, r)" in DASHBOARD


def test_all_index_selector_does_not_change_global_selected_symbol():
    start = DASHBOARD.index("function ltShowAllIndexView()")
    end = DASHBOARD.index("function ltAllDetailText(value)", start)
    handler = DASHBOARD[start:end]
    assert "NiftyIndexContext.set" not in handler
    assert "ltSym =" not in handler



def test_all_index_board_remains_exactly_four_indices_even_when_a_stock_is_selected():
    start = DASHBOARD.index("function ltRefreshAllSignals(")
    end = DASHBOARD.index("function ltFetchJsonRetry(", start)
    refresh = DASHBOARD[start:end]
    assert "var signalSymbols = LT_SIGNAL_SYMBOLS.slice();" in refresh
    assert "signalSymbols.push(ltSym)" not in refresh
    assert "var LT_SIGNAL_SYMBOLS = ['NIFTY','BANKNIFTY','FINNIFTY','SENSEX'];" in DASHBOARD
    assert "button.setAttribute('aria-pressed','true')" in DASHBOARD
    assert "allIndexButton.setAttribute('aria-pressed','false')" in DASHBOARD



def test_all_index_detail_exposes_authority_decision_and_position_risk_snapshot():
    for field in (
        "authority.status",
        "authority.schema_version",
        "authority.allowed",
        "authority.assessed_at",
        "authority.reasons",
        "authority.snapshot.risk_budget",
        "authority.snapshot.lots",
        "authority.snapshot.quantity",
        "authority.snapshot.max_loss",
        "authority.snapshot.risk_per_lot",
        "authority.snapshot.option_rr_ratio",
    ):
        assert field in DASHBOARD, f"Missing Entry Risk Authority detail: {field}"



def test_all_index_detail_includes_risk_approved_contract_and_regime_explanation():
    for field in (
        "authority.snapshot.selected_contract",
        "d.market_regime_no_trade_reason_ta",
        "d.market_regime_reasons_ta",
        "d.signal_reversal_confirmations",
        "d.reversal_type",
        "d.trade_confidence",
        "d.margin",
    ):
        assert field in DASHBOARD, f"Missing detailed index context: {field}"



def test_all_index_nested_detail_objects_are_not_silently_truncated():
    assert "Object.keys(value).map(function(key)" in DASHBOARD
    assert "Object.keys(value).slice(0,8)" not in DASHBOARD
