from pathlib import Path
import json
import re

from playwright.sync_api import sync_playwright

from app.services.all_index_accuracy import build_all_index_accuracy_comparison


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
    if payload.get("status") == "available":
        payload["all_index_comparison"] = build_all_index_accuracy_comparison(
            payload.get("report"),
            report_date_ist=payload.get("report_date_ist"),
            today_ist="2026-12-28",
        )
    elif payload.get("status") == "not_available":
        payload["all_index_comparison"] = build_all_index_accuracy_comparison(
            None,
            today_ist="2026-12-28",
        )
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
                "status_html": page.locator("#daily-closing-report-status").inner_html(),
                "content": page.locator("#daily-closing-report-content").inner_text(),
                "html": page.locator("#daily-closing-report-content").inner_html(),
                "visible": page.locator("#daily-closing-report-content").is_visible(),
            }
        finally:
            browser.close()


def test_daily_closing_report_browser_renders_four_index_historical_comparison():
    payload = {
        "status": "available",
        "report_date_ist": "2026-12-22",
        "report": {
            "generated_at_ist": "2026-12-22 15:45",
            "data_basis": {
                "session_study_days": 30,
                "ledger_performance_days": 15,
                "ledger_horizon_minutes": 60,
            },
            "symbols": {
                symbol: {
                    "status": "ok",
                    "data_coverage": {"market_data_rows": 12},
                    "ledger_performance": {
                        "fresh_entry_performance": {
                            "contract_episode_results": [
                                {
                                    "action": "BUY CE",
                                    "status": "graded",
                                    "premium_net_grade": (
                                        "wrong" if index == 0 else "correct"
                                    ),
                                }
                                for index in range(5 if symbol == "NIFTY" else 4)
                            ],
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
    assert "BANKNIFTY" in rendered["content"]
    assert "FINNIFTY" in rendered["content"]
    assert "SENSEX" in rendered["content"]
    assert "Report date (IST): 2026-12-22" in rendered["status"]
    assert "OLDER REPORT" in rendered["status"]
    assert "Session Study 30d" in rendered["status"]
    assert "Ledger 15d" in rendered["status"]
    assert "60m horizon" in rendered["status"]
    assert "80.0% · n=5" in rendered["content"]
    assert "Insufficient data · n=4" in rendered["content"]
    assert "No pooled index denominator" in rendered["content"]
    assert rendered["visible"] is True


def test_daily_closing_report_browser_shows_empty_state_without_stale_content():
    rendered = _render_report({
        "status": "not_available",
        "message": "No daily closing report has been saved yet.",
    })

    assert rendered["status"].startswith(
        "No daily closing report has been saved yet."
    )
    assert all(
        symbol in rendered["content"]
        for symbol in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX")
    )
    assert "Unavailable" in rendered["content"]
    assert "—" in rendered["content"]
    assert rendered["visible"] is True


def test_daily_closing_report_browser_escapes_untrusted_report_text():
    payload = {
        "status": "available",
        "report_date_ist": "2026-12-22",
        "report": {
            "generated_at_ist": "<img src=x onerror=alert(1)>",
            "symbols": {
                "NIFTY": {
                    "status": "<script>bad()</script>",
                    "ledger_performance": {
                        "fresh_entry_performance": {
                            "contract_episode_results": [],
                        }
                    },
                },
            },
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
    assert "<img" not in rendered["status_html"]
    assert "<script>" not in rendered["html"]
    assert "&lt;script&gt;bad()&lt;/script&gt;" in rendered["html"]
    assert "<img" not in rendered["content"]


def test_accuracy_all_index_comparison_refresh_uses_one_report_request():
    source = TEMPLATE.read_text(encoding="utf-8")
    scripts = re.findall(r"<script>\s*(.*?)\s*</script>", source, re.S)
    assert scripts
    html = """<!doctype html><html><body>
      <button id="accuracy-all-mode"></button>
      <button id="accuracy-single-mode"></button>
      <button id="accuracy-all-refresh"></button>
      <div id="accuracy-single-controls" hidden></div>
      <div id="accuracy-single-index-view" hidden></div>
      <div id="daily-closing-report">
        <div id="daily-closing-report-status"></div>
        <div id="daily-closing-report-content"></div>
      </div>
      <select id="symbol-select"><option value="NIFTY">NIFTY</option></select>
      <select id="days-select"><option value="15">15</option></select>
    </body></html>"""
    response = {
        "status": "available",
        "report_date_ist": "2026-12-27",
        "report": {"report_date_ist": "2026-12-27"},
        "all_index_comparison": {
            "status": "available",
            "report_date_ist": "2026-12-27",
            "generated_at_ist": "2026-12-27T16:00:00+05:30",
            "report_age": "older",
            "data_basis": {},
            "minimum_samples_per_symbol_action": 5,
            "symbols": [],
        },
    }

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        try:
            requests = []

            def serve_report(route):
                requests.append(route.request.url)
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(response),
                )

            page.route("**/accuracy", lambda route: route.fulfill(
                status=200, content_type="text/html", body=html
            ))
            page.route("**/api/accuracy/**", lambda route: route.fulfill(
                status=500, content_type="application/json", body="{}"
            ))
            page.route(
                "**/api/accuracy/daily-closing-report/latest",
                serve_report,
            )
            page.goto("http://accuracy-all.test/accuracy")
            page.add_script_tag(path=str(JQUERY))
            page.add_script_tag(content=scripts[0])
            page.wait_for_function(
                "document.querySelector('#daily-closing-report-status').textContent.includes('2026-12-27')"
            )
            assert len(requests) == 1
            assert page.locator("#accuracy-single-index-view").is_hidden()

            page.locator("#accuracy-all-refresh").click()
            page.wait_for_timeout(50)
            assert len(requests) == 2
            assert all("/daily-closing-report/latest" in url for url in requests)
        finally:
            browser.close()


def test_accuracy_fno_symbols_retry_is_success_gated_and_deduplicated():
    source = TEMPLATE.read_text(encoding="utf-8")
    script_match = re.search(r"<script>\s*(.*?)\s*</script>", source, re.S)
    assert script_match
    script = script_match.group(1)
    marker = "function loadFnoAccuracySymbols() {"
    assert marker in script
    loader = script.split(marker, 1)[1].split("\n}\n\n", 1)[0]
    loader = (
        "let fnoAccuracySymbolsLoaded = false;\n"
        "let fnoAccuracySymbolsLoading = false;\n"
        + marker + loader + "\n}"
    )

    html = """<!doctype html><html><body>
      <select id="symbol-select">
        <option value="NIFTY">NIFTY</option>
      </select>
    </body></html>"""

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        try:
            page.set_content(html)
            page.add_script_tag(path=str(JQUERY))
            page.evaluate("""() => {
                window.__fnoSymbolRequests = [];
                $.getJSON = function(url) {
                    const deferred = $.Deferred();
                    window.__fnoSymbolRequests.push({url, deferred});
                    return deferred.promise();
                };
            }""")
            page.add_script_tag(content=loader)

            page.evaluate("loadFnoAccuracySymbols(); loadFnoAccuracySymbols();")
            assert page.evaluate("window.__fnoSymbolRequests.length") == 1

            page.evaluate("""() => {
                window.__fnoSymbolRequests[0].deferred.reject({status: 500});
            }""")
            page.wait_for_timeout(20)

            page.evaluate("loadFnoAccuracySymbols(); loadFnoAccuracySymbols();")
            assert page.evaluate("window.__fnoSymbolRequests.length") == 2

            page.evaluate("""() => {
                window.__fnoSymbolRequests[1].deferred.resolve({
                    stocks_available: true,
                    stocks: ["RELIANCE", "SBIN"]
                });
            }""")
            page.wait_for_function(
                "() => document.querySelectorAll('#symbol-select optgroup option').length === 2"
            )

            page.evaluate("loadFnoAccuracySymbols();")
            assert page.evaluate("window.__fnoSymbolRequests.length") == 2
            assert page.locator(
                "#symbol-select optgroup[data-fno-stocks='1'] option[value='RELIANCE']"
            ).count() == 1
            assert page.locator(
                "#symbol-select optgroup[data-fno-stocks='1'] option[value='SBIN']"
            ).count() == 1
        finally:
            browser.close()
