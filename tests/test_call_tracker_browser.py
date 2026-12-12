import json
import re
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "app/templates/call-tracker.html"
JQUERY = ROOT / "node_modules/jquery/dist/jquery.min.js"

HTML = """
<!doctype html>
<html>
<head><base href="http://call-tracker.test/"></head>
<body>
<select id="ct-symbol"><option value="ALL">All</option></select>
<select id="ct-days"><option value="15">15</option></select>
<select id="ct-filter">
  <option value="ALL">All records</option>
  <option value="FRESH">Fresh</option>
  <option value="OTHER">Other</option>
</select>
<button id="ct-notification"></button>
<button id="ct-refresh"></button>
<div id="ct-status"></div>
<div id="ct-total"></div>
<div id="ct-fresh"></div>
<div id="ct-t1"></div>
<div id="ct-stop"></div>
<div id="ct-hold"></div>
<div id="ct-noquote"></div>
<div id="ct-updated"></div>
<div id="opportunity-count"></div>
<select id="op-exchange"><option value="ALL">All</option></select>
<select id="op-segment"><option value="ALL">All</option></select>
<input id="op-symbol">
<select id="op-risk"><option value="ALL">All</option></select>
<table><tbody id="opportunity-rows"></tbody></table>
<table><tbody id="ct-rows"></tbody></table>
</body>
</html>
"""


def _call(call_id, status, evaluation):
    return {
        "id": call_id,
        "timestamp": "2026-12-10T09:30:00",
        "symbol": "NIFTY",
        "action": "BUY",
        "option_type": "CE",
        "strike": 26000,
        "expiry": "2026-12-17",
        "entry_price": 100,
        "levels": {"entry": 100, "SL": 80, "T1": 120, "T2": 140, "T3": 160},
        "fresh_entry_status": status,
        "decision_reason": "Browser regression fixture",
        "evaluation": evaluation,
    }


CALLS = [
    _call("1", "FRESH_ENTRY_ALLOWED", {
        "status": "T1_REACHED",
        "targets_before_stop": ["T1"],
        "targets_touched_anytime": ["T1"],
        "first_barrier": "T1_REACHED",
        "target_times": {},
    }),
    _call("2", "HOLD_EXISTING_DIRECTION", {
        "status": "STOP_LOSS_FIRST",
        "targets_before_stop": [],
        "first_barrier": "STOP_LOSS",
        "stop_loss_at": "2026-12-10T10:00:00",
    }),
    _call("3", "ENTRY_DENIED", {
        "status": "NO_MATCHING_SOURCE_QUOTES",
        "targets_before_stop": [],
    }),
    _call("4", "ENTRY_AUTHORITY_UNKNOWN", {
        "status": "ENTRY_SOURCE_UNKNOWN",
        "targets_before_stop": [],
    }),
]


@pytest.fixture
def browser_page():
    assert TEMPLATE.is_file()
    assert JQUERY.is_file(), f"Missing jQuery fixture: {JQUERY}"

    scripts = re.findall(
        r"<script>(.*?)</script>",
        TEMPLATE.read_text(encoding="utf-8"),
        re.S,
    )
    assert scripts, "Call Tracker inline script not found"
    script = scripts[-1]

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        yield page, script

        browser.close()


def _load(page, script, calls):
    def mock_api(route):
        if "/call-tracker" in route.request.url:
            payload = {
                "count": len(calls),
                "truncated": False,
                "calls": calls,
                "summary": {
                    "records": 999,
                    "fresh_entry_allowed": 999,
                    "holds": 999,
                    "t1_before_stop": 999,
                    "stop_loss_first": 999,
                    "no_matching_quotes": 999,
                },
                "basis": "Mocked browser test data.",
            }
        else:
            payload = {"count": 0, "opportunities": []}

        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    page.route("**/api/accuracy/**", mock_api)
    page.route(
        "http://call-tracker.test/",
        lambda route: route.fulfill(
            status=200,
            content_type="text/html",
            body=HTML,
        ),
    )
    page.goto("http://call-tracker.test/")
    page.add_script_tag(path=str(JQUERY))
    page.evaluate("window.setInterval = function(){ return 1; };")
    page.add_script_tag(content=script)
    page.wait_for_function(
        "document.querySelector('#ct-status').textContent.includes('Loaded')"
    )


def _counter(page, element):
    return page.locator(element).inner_text()


def test_all_records_counters_follow_visible_rows(browser_page):
    page, script = browser_page
    _load(page, script, CALLS)

    assert _counter(page, "#ct-total") == "4"
    assert _counter(page, "#ct-fresh") == "1"
    assert _counter(page, "#ct-hold") == "1"
    assert _counter(page, "#ct-t1") == "1"
    assert _counter(page, "#ct-stop") == "1"
    assert _counter(page, "#ct-noquote") == "2"
    assert page.locator("#ct-rows tr").count() == 4


def test_fresh_filter_recalculates_counters(browser_page):
    page, script = browser_page
    _load(page, script, CALLS)

    page.locator("#ct-filter").select_option("FRESH")

    assert _counter(page, "#ct-total") == "1"
    assert _counter(page, "#ct-fresh") == "1"
    assert _counter(page, "#ct-hold") == "0"
    assert _counter(page, "#ct-t1") == "1"
    assert _counter(page, "#ct-stop") == "0"
    assert _counter(page, "#ct-noquote") == "0"
    assert page.locator("#ct-rows tr").count() == 1


def test_other_filter_recalculates_counters(browser_page):
    page, script = browser_page
    _load(page, script, CALLS)

    page.locator("#ct-filter").select_option("OTHER")

    assert _counter(page, "#ct-total") == "3"
    assert _counter(page, "#ct-fresh") == "0"
    assert _counter(page, "#ct-hold") == "1"
    assert _counter(page, "#ct-t1") == "0"
    assert _counter(page, "#ct-stop") == "1"
    assert _counter(page, "#ct-noquote") == "2"
    assert page.locator("#ct-rows tr").count() == 3


def test_empty_result_resets_all_counters(browser_page):
    page, script = browser_page
    _load(page, script, [])

    for element in (
        "#ct-total", "#ct-fresh", "#ct-hold",
        "#ct-t1", "#ct-stop", "#ct-noquote",
    ):
        assert _counter(page, element) == "0"

    assert page.locator("#ct-rows tr").count() == 1
    assert "பதிவுகள் இல்லை" in page.locator("#ct-rows").inner_text()
