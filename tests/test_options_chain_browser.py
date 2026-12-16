import re
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "app" / "templates" / "options.html"
JQUERY = ROOT / "node_modules" / "jquery" / "dist" / "jquery.min.js"

HTML = """
<!doctype html><html><body>
<select id="symbol-select"><option value="NIFTY">NIFTY</option><option value="BANKNIFTY">BANKNIFTY</option></select>
<select id="expiry-select"><option value="">Nearest</option></select>
<div id="underlying-price"></div><div id="expiry-date"></div><div id="pcr-value"></div>
<div id="maxpain-value"></div><div id="ce-max-oi"></div><div id="pe-max-oi"></div>
<div id="chain-status"></div><table id="option-chain-table"><tbody id="option-chain-body"></tbody></table>
</body></html>
"""


def _script():
    scripts = re.findall(r"<script>(.*?)</script>", TEMPLATE.read_text(encoding="utf-8"), re.S)
    assert scripts, "options.html must contain its page script"
    return scripts[-1]


def _page():
    assert JQUERY.exists(), "Install jquery before browser QA"
    playwright = sync_playwright().start()
    browser = playwright.chromium.launch()
    page = browser.new_page()
    page.set_content(HTML)
    page.add_script_tag(path=str(JQUERY))
    page.evaluate("""() => {
        window.__chainRequests = [];
        $.getJSON = function() {
            const d = $.Deferred();
            d.resolve({stocks_available: false, stocks: []});
            return d.promise();
        };
        $.ajax = function(options) {
            const d = $.Deferred();
            const xhr = d.promise();
            xhr.readyState = 1;
            xhr.abort = function() { xhr.readyState = 4; };
            window.__chainRequests.push({deferred: d, xhr, options});
            return xhr;
        };
        Element.prototype.scrollIntoView = function() {};
    }""")
    page.add_script_tag(content=_script())
    page.wait_for_function("() => window.__chainRequests.length >= 1")
    return playwright, browser, page


def _chain(symbol, underlying, pcr=None, max_pain=None, ce_max=0, pe_max=0, ce_ltp=None):
    return {
        "symbol": symbol,
        "expiry": "2026-12-31",
        "all_expiries": ["2026-12-31", "2027-01-28"],
        "underlying_price": underlying,
        "pcr": pcr,
        "max_pain": max_pain,
        "oi_summary": {"ce_max_oi_strike": ce_max, "pe_max_oi_strike": pe_max},
        "data": [{
            "strikePrice": 100,
            "CE": {"openInterest": 0, "totalTradedVolume": None,
                   "impliedVolatility": "", "lastPrice": ce_ltp},
            "PE": {"openInterest": 12, "totalTradedVolume": 3,
                   "impliedVolatility": 0, "lastPrice": 0},
        }],
    }


def test_option_chain_browser_ignores_late_response_from_previous_symbol():
    playwright, browser, page = _page()
    try:
        page.evaluate("""() => {
            currentSymbol = 'BANKNIFTY';
            loadOptionChain(currentSymbol, '');
        }""")
        page.wait_for_function("() => window.__chainRequests.length >= 2")
        page.evaluate("""() => {
            window.__chainRequests[1].deferred.resolve({
                symbol: 'BANKNIFTY', expiry: '2026-12-31', all_expiries: [],
                underlying_price: 52000, pcr: 1.2, max_pain: 51900,
                oi_summary: {}, data: [{strikePrice: 52000, CE: {lastPrice: 21}, PE: {lastPrice: 22}}]
            });
            window.__chainRequests[0].deferred.resolve({
                symbol: 'NIFTY', expiry: '2026-12-31', all_expiries: [],
                underlying_price: 24000, pcr: 0.8, max_pain: 23900,
                oi_summary: {}, data: [{strikePrice: 24000, CE: {lastPrice: 11}, PE: {lastPrice: 12}}]
            });
        }""")
        assert page.locator("#underlying-price").inner_text() == "52,000.00"
        assert page.locator("#pcr-value").inner_text() == "1.200"
        assert "21.00" in page.locator("#option-chain-body").inner_text()
        assert "11.00" not in page.locator("#option-chain-body").inner_text()
    finally:
        browser.close()
        playwright.stop()


def test_option_chain_browser_rejects_mismatched_response_symbol():
    playwright, browser, page = _page()
    try:
        page.evaluate("""() => {
            window.__chainRequests[0].deferred.resolve({
                symbol: 'BANKNIFTY', expiry: '2026-12-31', all_expiries: [],
                underlying_price: 52000, data: [{strikePrice: 52000}]
            });
        }""")
        assert "response symbol does not match" in page.locator("#chain-status").inner_text()
        assert page.locator("#underlying-price").inner_text() == "--"
        assert page.locator("#option-chain-table").is_hidden()
    finally:
        browser.close()
        playwright.stop()


def test_option_chain_browser_preserves_zero_and_marks_missing_values():
    playwright, browser, page = _page()
    try:
        page.evaluate("""() => {
            currentSymbol = 'NIFTY';
            optionChainRequestId = 7;
            renderChain({
                symbol: 'NIFTY', expiry: '2026-12-31', all_expiries: [],
                underlying_price: 0, pcr: 0, max_pain: 0,
                oi_summary: {ce_max_oi_strike: 0, pe_max_oi_strike: null},
                data: [{
                    strikePrice: 0,
                    CE: {openInterest: 0, totalTradedVolume: null, impliedVolatility: '', lastPrice: 0},
                    PE: {openInterest: null, totalTradedVolume: '', impliedVolatility: 0, lastPrice: null}
                }]
            }, 'NIFTY', 7);
        }""")
        assert page.locator("#underlying-price").inner_text() == "0.00"
        assert page.locator("#pcr-value").inner_text() == "0.000"
        assert page.locator("#maxpain-value").inner_text() == "0"
        assert page.locator("#ce-max-oi").inner_text() == "0"
        assert page.locator("#pe-max-oi").inner_text() == "--"
        cells = page.locator("#option-chain-body tr").first.locator("td")
        assert cells.nth(0).inner_text() == "0"
        assert cells.nth(1).inner_text() == "--"
        assert cells.nth(2).inner_text() == "--"
        assert cells.nth(3).inner_text() == "0.00"
        assert cells.nth(4).inner_text() == "0"
        assert cells.nth(5).inner_text() == "--"
        assert cells.nth(6).inner_text() == "0.0"
        # Missing Max OI values must not be coerced to strike zero and highlighted.
        assert cells.nth(0).evaluate("(el) => el.style.color") == ""
        assert cells.nth(8).evaluate("(el) => el.style.color") == ""
    finally:
        browser.close()
        playwright.stop()

@pytest.mark.parametrize(
    "underlying,expected_display",
    [
        (None, "--"),
        ("", "--"),
        (0, "0.00"),
        ("not-a-number", "--"),
    ],
)
def test_option_chain_browser_does_not_mark_atm_without_usable_underlying(underlying, expected_display):
    playwright, browser, page = _page()
    try:
        page.evaluate(
            """(underlying) => {
                currentSymbol = 'NIFTY';
                optionChainRequestId = 9;
                renderChain({
                    symbol: 'NIFTY',
                    expiry: '2026-12-31',
                    all_expiries: [],
                    underlying_price: underlying,
                    pcr: 1,
                    max_pain: 100,
                    oi_summary: {},
                    data: [
                        {strikePrice: 100, CE: {lastPrice: 1}, PE: {lastPrice: 2}},
                        {strikePrice: 200, CE: {lastPrice: 3}, PE: {lastPrice: 4}},
                    ],
                }, 'NIFTY', 9);
            }""",
            underlying,
        )
        assert page.locator("#underlying-price").inner_text() == expected_display
        assert page.locator("#option-chain-body tr.atm-row").count() == 0
    finally:
        browser.close()
        playwright.stop()
