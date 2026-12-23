from pathlib import Path
import re

TEMPLATE = Path("app/templates/calls.html").read_text(encoding="utf-8")


def classify_source():
    match = re.search(
        r"function classify\(row\)\s*\{(.*?)\n  \}\n  function esc",
        TEMPLATE,
        re.S,
    )
    assert match, "classify() function not found"
    return match.group(1)


def test_classify_requires_confirmed_lifecycle_and_fresh_entry():
    source = classify_source()
    required = [
        'lifecycle === "CONFIRMED"',
        "row.fresh_entry_allowed === true",
        "quality.market_open === true",
        "quality.spot_stale !== true",
        '["BUY CE", "BUY PE"].includes(row.action)',
        '"CONFIRMED — PAPER REVIEW ONLY"',
    ]
    for condition in required:
        assert condition in source
    assert source.index('lifecycle.startsWith("HOLD")') < source.index(
        "const confirmedPaperReview"
    )
    assert source.index('lifecycle.startsWith("WATCH")') < source.index(
        "const confirmedPaperReview"
    )
    assert source.index('row.risk_status !== "APPROVED"') < source.index(
        "const confirmedPaperReview"
    )


def test_classify_downgrades_stale_or_invalid_age():
    source = classify_source()
    assert "age < 0 || age > 300" in source
    assert 'return "INSUFFICIENT_DATA"' in source
    assert ': "WAIT"' in source


def test_html_escaping_covers_all_sensitive_characters():
    escape_pattern = '.replace(/[&<>"' + chr(39) + ']/g'
    assert escape_pattern in TEMPLATE
    for entity in ("&amp;", "&lt;", "&gt;", "&quot;", "&#39;"):
        assert entity in TEMPLATE
    assert "${esc(row.symbol)}" in TEMPLATE
    assert "${esc(row.action)}" in TEMPLATE
    assert "${esc(segment)}" in TEMPLATE


def test_demo_banner_and_sell_pe_risk_disclosure():
    assert "DEMO DATA" in TEMPLATE
    assert 'demoBanner.hidden = !demo' in TEMPLATE
    assert 'row.action === "SELL PE"' in TEMPLATE
    assert "Bullish view" in TEMPLATE
    assert "Option-selling risk" in TEMPLATE
    assert "Win probability: Not calibrated" in TEMPLATE


def test_refresh_has_inflight_visibility_and_bounded_backoff_guards():
    assert "let refreshInFlight = false" in TEMPLATE
    assert 'if (document.visibilityState !== "visible" || refreshInFlight) return' in TEMPLATE
    assert "refreshInFlight = true" in TEMPLATE
    assert "refreshInFlight = false" in TEMPLATE
    assert "Math.min(retryDelayMs * 2, MAX_RETRY_MS)" in TEMPLATE
    assert "const MAX_RETRY_MS = 300000" in TEMPLATE
    assert 'document.addEventListener("visibilitychange"' in TEMPLATE
    assert "setInterval(" not in TEMPLATE


def test_calls_page_contains_no_prohibited_status_labels():
    for prohibited in ("ACTIONABLE", "BUY NOW", "SELL NOW"):
        assert prohibited not in TEMPLATE


def test_calls_page_renders_recorded_premium_and_underlying_levels_without_mixing_them():
    assert "premium.entry_price" in TEMPLATE
    assert "premium.sl" in TEMPLATE
    assert "const targetPrice = [premium.t1, premium.t2, premium.t3].find(" in TEMPLATE
    assert "const isRecordedPrice = value => value !== null && value !== undefined" in TEMPLATE
    assert "Number.isFinite(Number(value)) && Number(value) > 0" in TEMPLATE
    assert "priceLevels.entry_zone" in TEMPLATE
    assert "priceLevels.stop_loss" in TEMPLATE
    assert "Underlying index levels (not option premium)" in TEMPLATE
    assert "Option premium Entry/SL/Target values are not recorded" in TEMPLATE
    assert '${esc(row.risk_reason || "No risk explanation recorded.")}' in TEMPLATE
