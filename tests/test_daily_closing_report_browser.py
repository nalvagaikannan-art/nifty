from pathlib import Path
import json
import re

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "app/templates/accuracy.html"
JQUERY = ROOT / "node_modules/jquery/dist/jquery.min.js"


def _report_loader():
    source = TEMPLATE.read_text(encoding="utf-8")
    script_match = re.search(r"<script>\s*(.*?)\s*</script>", source, re.S)
    assert script_match, "Accuracy page inline script not found"
    script = script_match.group(1)
    marker = "function loadDailyClosingReport() {"
    assert marker in script, "Daily Closing Report loader not found"
    loader = script.split(marker, 1)[1].split("\n}\n\n$(document).ready", 1)[0]
    return marker + loader + "\n}"


def _render_report(payload, selected_symbol="NIFTY"):
    html = """<!doctype html><html><body>
      <div id="daily-closing-report-status"></div>
      <div id="daily-closing-report-content" style="display:none"></div>
    </body></html>"""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        try:
            page.route(
                "**/accuracy",
                lambda route: route.fulfill(status=200, content_type="text/html", body=html),
            )
            page.route(
                "**/api/accuracy/daily-closing-report/latest",
                lambda route: route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(payload),
                ),
            )
            page.goto("http://example.test/accuracy")
            page.add_script_tag(path=str(JQUERY))
            page.evaluate("symbol => { window.currentSymbol = symbol; }", selected_symbol)
            page.add_script_tag(content=_report_loader())
            page.evaluate("loadDailyClosingReport()")
            return {
                "status": page.locator("#daily-closing-report-status").inner_text(),
                "content": page.locator("#daily-closing-report-content").inner_text(),
                "html": page.locator("#daily-closing-report-content").inner_html(),
                "visible": page.locator("#daily-closing-report-content").is_visible(),
            }
        finally:
            browser.close()


def test_daily_closing_report_browser_renders_selected_index_and_historical_disclaimer():
    payload = {
        "status": "available",
        "report_date_ist": "2026-12-22",
        "report": {
            "generated_at_ist": "2026-12-22 15:45",
            "symbols": {
                symbol: {
                    "status": "ok",
                    "data_coverage": {"market_data_rows": 12},
                    "ledger_performance": {
                        "fresh_entry_performance": {
                            "ledger_rows_fresh_entry_allowed": 3,
                            "ledger_rows_fresh_entry_denied": 2,
                            "ledger_rows_hold_existing_direction": 1,
                        }
                    },
                }
                for symbol in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX")
            },
            "historical_best_call": {
                "best": {
                    "symbol": "NIFTY",
                    "action": "BUY CE",
                    "net_accuracy_pct": 66.7,
                    "sample_count": 9,
                }
            },
        },
        "execution": "read_only_observation; no broker orders",
    }

    rendered = _render_report(payload)
    assert "NIFTY" in rendered["content"]
    assert "BANKNIFTY" not in rendered["content"]
    assert "FINNIFTY" not in rendered["content"]
    assert "SENSEX" not in rendered["content"]
    assert "Report date (IST): 2026-12-22" in rendered["status"]
    assert "approved 3 · denied 2 · HOLD 1" in rendered["content"]
    assert "Historical matured outcomes only; not a current recommendation." in rendered["content"]
    assert "66.7%" in rendered["content"]
    assert rendered["visible"] is True


def test_daily_closing_report_browser_shows_empty_state_without_stale_content():
    rendered = _render_report({
        "status": "not_available",
        "message": "No daily closing report has been saved yet.",
    })

    assert rendered["status"] == "No daily closing report has been saved yet."
    assert rendered["content"] == ""
    assert rendered["visible"] is False


def test_daily_closing_report_browser_escapes_untrusted_report_text():
    payload = {
        "status": "available",
        "report_date_ist": "2026-12-22",
        "report": {
            "generated_at_ist": "<img src=x onerror=alert(1)>",
            "symbols": {},
            "historical_best_call": {
                "best": {
                    "symbol": "<script>bad()</script>",
                    "action": "BUY CE",
                    "net_accuracy_pct": 50,
                    "sample_count": 5,
                }
            },
        },
    }

    rendered = _render_report(payload, selected_symbol="<script>bad()</script>")
    assert "<img" not in rendered["html"]
    assert "<script>" not in rendered["html"]
    assert "&lt;script&gt;bad()&lt;/script&gt;" in rendered["html"]
    assert "<script>bad()</script>" in rendered["content"]
    assert "bad()" in rendered["content"]
