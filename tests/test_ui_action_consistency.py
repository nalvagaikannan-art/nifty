from pathlib import Path


def test_analysis_headline_uses_gated_effective_action():
    page = Path("app/templates/analysis.html").read_text(encoding="utf-8")

    assert "var dec = analysisEffectiveStrategy(d);" in page
    assert (
        "var dec = String(d.signal_action || '').toString().toUpperCase().trim();"
        not in page
    )


def test_analysis_effective_action_obeys_entry_and_hard_gates():
    page = Path("app/templates/analysis.html").read_text(encoding="utf-8")
    start = page.index("function analysisEffectiveStrategy(d)")
    end = page.index("\nfunction renderCandidates", start)
    function = page[start:end]

    for token in (
        "d.hard_gated",
        "d.market_regime_no_trade",
        "gate.allowed === false",
        "gate.fresh_entry_allowed === false",
        "lifecycle.startsWith('HOLD_')",
        "lifecycle.startsWith('WATCH_')",
        "d.signal_action",
    ):
        assert token in function, f"Missing action-safety condition: {token}"


def test_dashboard_and_analysis_use_gated_canonical_actions():
    dashboard = Path("app/templates/dashboard.html").read_text(encoding="utf-8")
    analysis = Path("app/templates/analysis.html").read_text(encoding="utf-8")

    assert "function ltEffectiveStrategy(d)" in dashboard
    assert "var best = ltEffectiveStrategy(d);" in dashboard
    assert "function analysisEffectiveStrategy(d)" in analysis
    assert "var dec = analysisEffectiveStrategy(d);" in analysis



def test_dashboard_displays_confirmed_wait_and_lifecycle_evidence():
    page = Path("app/templates/dashboard.html").read_text(encoding="utf-8")
    for token in (
        "CONFIRMED CALL - entry gate still applies",
        "CONFIRMED PUT - entry gate still applies",
        "Candidate:",
        "Confirmations:",
        "signal_reversal_confirmations",
    ):
        assert token in page


def test_dashboard_wait_and_blocked_reasons_use_strategy_gate_reason():
    page = Path("app/templates/dashboard.html").read_text(encoding="utf-8")
    assert "d.v3_gate && d.v3_gate.reason" in page
    assert "d.entry_gate && d.entry_gate.reason" in page
    assert "ltRenderReasons(Object.assign({}, d, ltLastData || {}));" in page
    assert "ltEsc(r)" in page


def test_dashboard_blocked_reasons_do_not_expose_directional_factors():
    page = Path("app/templates/dashboard.html").read_text(encoding="utf-8")
    start = page.index("function ltRenderReasons(d)")
    end = page.index("\\nfunction ltRenderTamil", start)
    fn = page[start:end]
    blocked = fn[fn.index("if(freshEntryBlocked)"):fn.index("var cf = d.confluence")]
    assert "Directional factors are hidden" not in blocked
    assert "blockedReasons.forEach" in blocked
    assert "ltEsc(r)" in blocked


def test_dashboard_entry_safety_semantics_remain_intact():
    page = Path("app/templates/dashboard.html").read_text(encoding="utf-8")
    start = page.index("function ltEffectiveStrategy(d)")
    end = page.index("\\nfunction ltRenderSignal", start)
    fn = page[start:end]
    for token in (
        "lifecycle.startsWith('HOLD_CALL')",
        "lifecycle.startsWith('HOLD_PUT')",
        "lifecycle.startsWith('WATCH_')",
        "d.fresh_entry_allowed === false",
        "gate.fresh_entry_allowed === false",
    ):
        assert token in fn
    assert "return 'WAIT';" in fn


def test_dashboard_specific_wait_reasons_precede_generic_gate_fallback():
    page = Path("app/templates/dashboard.html").read_text(encoding="utf-8")

    wait_start = page.index("var lines = waitR.concat")
    wait_end = page.index("if(!lines.length)", wait_start)
    wait_box = page[wait_start:wait_end]
    assert wait_box.index("waitR.concat") < wait_box.index("gateReason")

    start = page.index("function ltRenderReasons(d)")
    end = page.index("\\nfunction ltRenderTamil", start)
    blocked = page[start:end]
    array_start = blocked.index("var blockedReasons = []")
    array_end = blocked.index(".concat([actionReason, gateReason])", array_start)
    reasons_array = blocked[array_start:array_end]

    assert "Array.isArray(d.wait_reasons)" in reasons_array
    assert "market_regime_no_trade_reason_ta" in reasons_array
    assert reasons_array.index("Array.isArray(d.wait_reasons)") < reasons_array.index("market_regime_no_trade_reason_ta")
    assert "Directional factors are hidden" not in blocked

def test_dashboard_displays_confirmed_wait_and_lifecycle_evidence():
    page = Path("app/templates/dashboard.html").read_text(encoding="utf-8")
    for token in (
        "CONFIRMED CALL - entry gate still applies",
        "CONFIRMED PUT - entry gate still applies",
        "Candidate:",
        "Confirmations:",
        "signal_reversal_confirmations",
    ):
        assert token in page


def test_dashboard_wait_and_blocked_reasons_use_strategy_gate_reason():
    page = Path("app/templates/dashboard.html").read_text(encoding="utf-8")
    assert "d.v3_gate && d.v3_gate.reason" in page
    assert "d.entry_gate && d.entry_gate.reason" in page
    assert "ltRenderReasons(Object.assign({}, d, ltLastData || {}));" in page
    assert "ltEsc(r)" in page


def test_dashboard_blocked_reasons_do_not_expose_directional_factors():
    page = Path("app/templates/dashboard.html").read_text(encoding="utf-8")
    start = page.index("function ltRenderReasons(d)")
    end = page.index("\\nfunction ltRenderTamil", start)
    fn = page[start:end]
    blocked = fn[fn.index("if(freshEntryBlocked)"):fn.index("var cf = d.confluence")]
    assert "Directional factors are hidden" not in blocked
    assert "blockedReasons.forEach" in blocked
    assert "ltEsc(r)" in blocked


def test_dashboard_entry_safety_semantics_remain_intact():
    page = Path("app/templates/dashboard.html").read_text(encoding="utf-8")
    start = page.index("function ltEffectiveStrategy(d)")
    end = page.index("\\nfunction ltRenderSignal", start)
    fn = page[start:end]
    for token in (
        "lifecycle.startsWith('HOLD_CALL')",
        "lifecycle.startsWith('HOLD_PUT')",
        "lifecycle.startsWith('WATCH_')",
        "d.fresh_entry_allowed === false",
        "gate.fresh_entry_allowed === false",
    ):
        assert token in fn
    assert "return 'WAIT';" in fn


def test_dashboard_specific_wait_reasons_precede_generic_gate_fallback():
    page = Path("app/templates/dashboard.html").read_text(encoding="utf-8")

    wait_start = page.index("var lines = waitR.concat")
    wait_end = page.index("if(!lines.length)", wait_start)
    wait_box = page[wait_start:wait_end]
    assert wait_box.index("waitR.concat") < wait_box.index("gateReason")

    start = page.index("function ltRenderReasons(d)")
    end = page.index("\\nfunction ltRenderTamil", start)
    blocked = page[start:end]
    array_start = blocked.index("var blockedReasons = []")
    array_end = blocked.index(".concat([actionReason, gateReason])", array_start)
    reasons_array = blocked[array_start:array_end]

    assert "Array.isArray(d.wait_reasons)" in reasons_array
    assert "market_regime_no_trade_reason_ta" in reasons_array
    assert reasons_array.index("Array.isArray(d.wait_reasons)") < reasons_array.index("market_regime_no_trade_reason_ta")
    assert "Directional factors are hidden" not in blocked

