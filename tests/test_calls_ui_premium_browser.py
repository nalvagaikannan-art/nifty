from pathlib import Path
import re
import json

from playwright.sync_api import sync_playwright


TEMPLATE = Path(__file__).resolve().parents[1] / "app/templates/calls.html"


def _call_row(*, premium=True):
    contract = {
        "tradingsymbol": "NIFTY2613026000CE",
        "expiry": "2026-12-30",
        "strike": 26000,
        "type": "CE",
    }
    if premium:
        contract.update({"entry_price": 100, "sl": 80, "t1": 120})
    return {
        "id": "browser-call-1",
        "symbol": "NIFTY",
        "action": "BUY CE",
        "segment": "INDEX_OPTIONS",
        "lifecycle": "CONFIRMED",
        "risk_status": "APPROVED",
        "risk_reason": "Paper review fixture",
        "age_seconds": 10,
        "fresh_entry_allowed": True,
        "timestamp": "2026-12-23T10:00:00+05:30",
        "evidence": {
            "candidate_contract": contract,
            "price_levels": {
                "entry_zone": {"low": 26000, "high": 26020},
                "stop_loss": 25950,
                "target_1": 26100,
            },
        },
        "data_quality": {"market_open": True, "spot_stale": False},
        "outcomes": [],
    }


def _render_call(row):
    source = TEMPLATE.read_text(encoding="utf-8")
    match = re.search(r"<script>\s*(.*?)\s*</script>", source, re.S)
    assert match, "Calls page inline script not found"
    script = match.group(1)

    html = """
    <div id="calls-demo-banner" hidden></div>
    <div id="calls-status"></div>
    <div id="calls-grid"></div>
    <button id="calls-refresh">Refresh</button>
    """
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        try:
            payload = json.dumps({"opportunities": [row], "count": 1})
            page.set_content(html)
            page.evaluate(
                "payload => { window.fetch = async () => ({ok:true, json: async () => payload}); }",
                {"opportunities": [row], "count": 1},
            )
            page.add_script_tag(content=script)
            page.locator(".call-card").wait_for(state="attached")
            return page.locator(".call-card").inner_text()
        finally:
            browser.close()


def test_calls_browser_renders_option_premium_and_separates_underlying_levels():
    rendered = _render_call(_call_row())

    assert "Option Premium Entry" in rendered
    assert "₹100.00" in rendered
    assert "Option Premium SL" in rendered
    assert "₹80.00" in rendered
    assert "Option Premium Target" in rendered
    assert "₹120.00" in rendered
    assert "Underlying index levels (not option premium)" in rendered
    assert "₹26000.00–₹26020.00" in rendered
    assert "Paper review fixture" in rendered


def test_calls_browser_labels_missing_premium_values_without_using_underlying_prices():
    rendered = _render_call(_call_row(premium=False))

    assert "Option Premium Entry" in rendered
    assert "Option Premium SL" in rendered
    assert "Option Premium Target" in rendered
    assert rendered.count("Not recorded") >= 3
    assert "Option premium Entry/SL/Target values are not recorded" in rendered
    assert "Underlying index levels (not option premium)" in rendered



def test_calls_browser_preserves_individually_recorded_premium_levels():
    row = _call_row()
    del row["evidence"]["candidate_contract"]["t1"]

    rendered = _render_call(row)

    assert "Option Premium Entry" in rendered
    assert "₹100.00" in rendered
    assert "Option Premium SL" in rendered
    assert "₹80.00" in rendered
    assert "Option Premium Target" in rendered
    assert rendered.count("Not recorded") == 1
    assert "Option premium Entry/SL/Target values are not recorded" in rendered


def test_calls_browser_uses_next_valid_premium_target_when_t1_is_blank():
    row = _call_row()
    row["evidence"]["candidate_contract"]["t1"] = ""
    row["evidence"]["candidate_contract"]["t2"] = 130

    rendered = _render_call(row)

    assert "Option Premium Target" in rendered
    assert "₹130.00" in rendered

def test_calls_browser_skips_non_positive_premium_targets():
    row = _call_row()
    row["evidence"]["candidate_contract"]["t1"] = 0
    row["evidence"]["candidate_contract"]["t2"] = 130

    rendered = _render_call(row)

    assert "Option Premium Target" in rendered
    assert "₹130.00" in rendered
\n