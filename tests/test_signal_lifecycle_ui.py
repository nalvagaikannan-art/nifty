from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_template(name):
    return (ROOT / "app" / "templates" / name).read_text()


def test_accuracy_ui_requires_backend_metadata_v2():
    source = read_template("accuracy.html")
    assert "fresh.metadata_version !== 2" in source
    assert "fresh.metadata_version !== 1" not in source


def test_analyzer_displays_canonical_ledger_event_identity():
    source = read_template("analysis.html")
    assert 'id="signal-ledger-event"' in source
    assert "d.ledger_event_id" in source
    assert "d.ledger_key" in source
    assert "d.ledger_duplicate === true" in source


def test_dashboard_displays_ledger_event_identity_without_changing_gate():
    source = read_template("dashboard.html")
    assert "ledgerEventId:" in source
    assert "Saved Ledger Event #" in source
    assert "Paper-entry gate approved" in source
    assert "ANALYSIS ONLY" in source


def test_call_tracker_displays_canonical_ledger_id():
    source = read_template("call-tracker.html")
    assert "Ledger Event #' + c.id" in source
    assert "fmtTime(c.timestamp)" in source


def test_analyzer_retains_existing_risk_approval_guard():
    source = read_template("analysis.html")
    assert "analysisRiskApproved(d)" in source
    assert "d.fresh_entry_allowed === true" in source
    assert "effectiveBest === 'WAIT'" in source


def test_dashboard_signal_board_displays_option_entry_stop_targets_and_reason():
    source = read_template("dashboard.html")
    assert "stopText = premiumPrice(pick.sl)" in source
    assert "target1Text = premiumPrice(pick.t1)" in source
    assert "target2Text = premiumPrice(pick.t2)" in source
    assert "target3Text = premiumPrice(pick.t3)" in source
    assert "priceRow('Option Premium Entry', r.entryText)" in source
    assert "priceRow('Option Premium SL', r.stopText)" in source
    assert "priceRow('Option Premium T1', r.target1Text)" in source
    assert "Reason: ' +" in source
    assert "opportunity_entry_reason" in source
    assert "PAPER_ENTRY_ALLOWED" in source
