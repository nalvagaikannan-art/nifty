import json
import re
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
MARKET_TEMPLATE = ROOT / "app" / "templates" / "market.html"
JQUERY = ROOT / "node_modules" / "jquery" / "dist" / "jquery.min.js"

HTML = """
<!doctype html><html><head><base href="http://localhost/"></head><body>
<button class="sym-tab active" data-sym="NIFTY">NIFTY</button>
<button class="sym-tab" data-sym="BANKNIFTY">BANKNIFTY</button>
<button class="sym-tab" data-sym="FINNIFTY">FINNIFTY</button>
<button class="sym-tab" data-sym="SENSEX">SENSEX</button>
<select id="market-stock-select"><option value="">Stocks</option></select>
<div id="spot-price"></div><div id="spot-change"></div><div id="spot-high"></div>
<div id="spot-low"></div><div id="spot-open"></div><div id="spot-prev"></div>
<div id="tech-rsi"></div><div id="tech-macd"></div><div id="tech-support"></div><div id="tech-resist"></div><div id="tech-ema20"></div><div id="tech-ema50"></div><div id="tech-adx"></div><div id="tech-atr"></div><div id="tech-vwap"></div><div id="tech-supertrend"></div><div id="market-analysis-status"></div>
<div id="market-raw"></div><div id="sector-perf"></div><div id="global-mkt"></div><div id="fii-dii"></div>
<div id="stock-option-chain-panel"><span id="stock-chain-symbol"></span>
<select id="stock-chain-expiry"></select><div id="stock-chain-status"></div>
<div id="stock-chain-summary"></div><table><tbody id="stock-chain-rows"></tbody></table></div>
</body></html>
"""


def _page_payload():
    source = MARKET_TEMPLATE.read_text(encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", source, flags=re.DOTALL)
    assert scripts, "market.html must retain its inline page script"
    return scripts[-1]


def _run_browser(chain_symbol):
    assert JQUERY.exists(), "Install npm jquery before running browser QA"
    chain = {
        "symbol": chain_symbol,
        "expiry": "2026-12-31",
        "all_expiries": ["2026-12-31", "2027-01-28"],
        "underlying_price": 1500.0,
        "data_source": "angel_one",
        "data": [{"strikePrice": 1500, "CE": {"openInterest": 120, "lastPrice": 12.5},
                  "PE": {"openInterest": 90, "lastPrice": 10.0}}],
    }
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        diagnostics = {"page_errors": [], "console_errors": [], "requests": [], "responses": []}
        page.on("pageerror", lambda error: diagnostics["page_errors"].append(str(error)))
        page.on("console", lambda msg: diagnostics["console_errors"].append(msg.text) if msg.type == "error" else None)
        page.on("request", lambda req: diagnostics["requests"].append(req.url) if "/api/" in req.url else None)
        page.on("response", lambda resp: diagnostics["responses"].append({"url": resp.url, "status": resp.status}) if "/api/" in resp.url else None)
        page.route("**/api/**", lambda route: _mock_api(route, chain))
        page.set_content(HTML)
        page.add_script_tag(path=str(JQUERY))
        page.add_script_tag(content=_page_payload())
        try:
            page.locator("#market-stock-select option[value='RELIANCE']").wait_for(state="attached", timeout=5000)
        except Exception as exc:
            raise AssertionError(
                "Stock universe option was not inserted into the DOM. Browser diagnostics: "
                + json.dumps(diagnostics, indent=2)
            ) from exc
        page.locator("#market-stock-select").select_option("RELIANCE")
        page.wait_for_function(
            "() => !document.querySelector('#stock-chain-status').textContent.includes('Loading broker')"
        )
        result = {
            "status": page.locator("#stock-chain-status").inner_text(),
            "expiry_disabled": page.locator("#stock-chain-expiry").is_disabled(),
            "expiry_values": page.locator("#stock-chain-expiry option").all_text_contents(),
            "rows": page.locator("#stock-chain-rows").inner_text(),
        }
        assert diagnostics["page_errors"] == [], (
            "Unexpected browser page errors: " + json.dumps(diagnostics, indent=2)
        )
        assert diagnostics["console_errors"] == [], (
            "Unexpected browser console errors: " + json.dumps(diagnostics, indent=2)
        )
        browser.close()
        return result


def _mock_api(route, chain):
    url = route.request.url
    if url.endswith("/api/market/symbols"):
        payload = {"stocks_available": True, "stocks": ["RELIANCE", "SBIN"]}
    elif "/api/market/option-chain/" in url:
        payload = chain
    elif "/api/analysis/decision/" in url:
        payload = {"symbol": "RELIANCE", "spot": {"price": 1500, "change": 0.5, "change_percent": 0.5,
                   "high": 1510, "low": 1490, "open": 1495, "prev_close": 1492, "market_open": True},
                   "technicals": {}, "support_resistance": {}, "technical_data_source": "placeholder",
                   "data_quality": {"technicals_source": "placeholder"}, "market_open": True}
    elif "/api/market-intel/sector-performance" in url:
        payload = {"sectors": [], "top_sector": {"name": "-", "change_percent": 0},
                   "weak_sector": {"name": "-", "change_percent": 0}, "rotation": "-"}
    elif "/api/market-intel/global-markets" in url:
        payload = {"instruments": {}, "gift_nifty_change_pct": None, "global_change_pct": None}
    elif "/api/market-intel/fii-dii" in url:
        payload = {"source": "unavailable"}
    else:
        payload = {}
    route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))


@pytest.mark.parametrize("chain_symbol,expected", [("RELIANCE", "DATA RECEIVED"),
                                                     ("SBIN", "Option-chain data unavailable")])
def test_market_stock_chain_browser_expiry_and_symbol_guard(chain_symbol, expected):
    result = _run_browser(chain_symbol)
    if chain_symbol == "RELIANCE":
        assert result["status"].startswith(expected)
        assert result["expiry_disabled"] is False
        assert "2026-12-31" in result["expiry_values"]
        assert "1,500" in result["rows"]
    else:
        assert expected in result["status"]
        assert result["expiry_disabled"] is True


def test_market_spot_browser_ignores_late_response_from_previous_symbol():
    assert JQUERY.exists(), "Install npm jquery before running browser QA"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        diagnostics = {"page_errors": [], "console_errors": []}
        page.on("pageerror", lambda error: diagnostics["page_errors"].append(str(error)))
        page.on("console", lambda msg: diagnostics["console_errors"].append(msg.text) if msg.type == "error" else None)
        # Keep unrelated market-intel AJAX calls inside the isolated browser fixture.
        page.route("**/api/**", lambda route: route.fulfill(
            status=200, content_type="application/json", body="{}"
        ))
        page.set_content(HTML)
        page.add_script_tag(path=str(JQUERY))
        page.evaluate("""() => {
            window.__spotRequests = [];
            const originalGet = $.get;
            $.get = function(url, ...args) {
                if (String(url).includes('/api/analysis/decision/')) {
                    const deferred = $.Deferred();
                    const xhr = deferred.promise();
                    xhr.readyState = 1;
                    xhr.abort = function() {}; // Simulate a request already beyond transport cancellation.
                    window.__spotRequests.push({deferred, xhr, url});
                    return xhr;
                }
                return originalGet.call(this, url, ...args);
            };
        }""")
        page.add_script_tag(content=_page_payload())
        page.wait_for_function("() => window.__spotRequests.length >= 1")
        page.evaluate("""() => {
            curSym = 'BANKNIFTY';
            loadMarket(curSym);
        }""")
        page.wait_for_function("() => window.__spotRequests.length >= 2")
        page.evaluate("""() => {
            window.__spotRequests[1].deferred.resolve({
                spot: {price: 22222, change: 1.25, change_percent: 1.25, high: 22300, low: 22000,
                    open: 22100, prev_close: 21950, market_open: true},
                technicals: {rsi: 62.4, macd: {macd: 125.5}, ema20: 22100, ema50: 22000,
                    adx: 22, atr: 100, vwap: 22200, supertrend: 'bullish'},
                support_resistance: {support: [21800], resistance: [22600]},
                technical_data_source: 'historical_daily_close',
                data_quality: {technicals_source: 'historical_daily_close'}, market_open: true
            });
        }""")
        page.wait_for_function("() => document.querySelector('#spot-price').textContent === '22,222'")
        page.evaluate("""() => {
            window.__spotRequests[0].deferred.resolve({
                spot: {price: 11111, change: -2.5, change_percent: -2.5, high: 11200, low: 11000,
                    open: 11150, prev_close: 11300, market_open: true},
                technicals: {}, support_resistance: {}, technical_data_source: 'placeholder',
                data_quality: {technicals_source: 'placeholder'}, market_open: true
            });
        }""")
        # jQuery Deferred resolution invokes the registered callback synchronously.
        # Every spot statistic and technical indicator must remain from BANKNIFTY.
        expected_values = {
            "#spot-price": "22,222",
            "#spot-high": "22,300",
            "#spot-low": "22,000",
            "#spot-open": "22,100",
            "#spot-prev": "21,950",
            "#tech-rsi": "62.4",
            "#tech-macd": "125.5",
            "#tech-support": "21,800",
            "#tech-resist": "22,600",
        }
        for selector, expected in expected_values.items():
            assert page.locator(selector).inner_text() == expected, selector
        assert "1.25%" in page.locator("#spot-change").inner_text()
        assert diagnostics["page_errors"] == [], (
            "Unexpected browser page errors: " + json.dumps(diagnostics, indent=2)
        )
        assert diagnostics["console_errors"] == [], (
            "Unexpected browser console errors: " + json.dumps(diagnostics, indent=2)
        )
        browser.close()



@pytest.mark.parametrize(
    "spot_payload,expected",
    [
        (
            {
                "spot": {"price": 0, "change": 0, "change_percent": 0, "high": 0, "low": 0, "open": 0, "prev_close": 0},
                "technicals": {"rsi": 0, "macd": {"macd": 0}, "ema20": 0, "ema50": 0, "adx": 0, "atr": 0, "vwap": 0},
                "support_resistance": {"support": [0], "resistance": [0]},
                "technical_data_source": "historical_daily_close",
                "data_quality": {"technicals_source": "historical_daily_close"}, "market_open": True,
            },
            {
                "#spot-price": "0", "#spot-change": "▲ 0.00%", "#spot-high": "0",
                "#spot-low": "0", "#spot-open": "0", "#spot-prev": "0",
                "#tech-rsi": "0", "#tech-macd": "0", "#tech-support": "0",
                "#tech-resist": "0",
            },
        ),
        (
            {
                "spot": {"price": None, "change": None, "change_percent": None, "high": None, "open": "", "prev_close": None},
                "technicals": {"rsi": None, "macd": {"macd": ""}, "ema20": None, "ema50": None, "adx": None, "atr": None, "vwap": None},
                "support_resistance": {"support": [None], "resistance": [None]},
                "technical_data_source": "historical_daily_close",
                "data_quality": {"technicals_source": "historical_daily_close"}, "market_open": True,
            },
            {
                "#spot-price": "--", "#spot-change": "--", "#spot-high": "--",
                "#spot-low": "--", "#spot-open": "--", "#spot-prev": "--",
                "#tech-rsi": "--", "#tech-macd": "--", "#tech-support": "--",
                "#tech-resist": "--",
            },
        ),
    ],
    ids=["real-zero-values", "null-empty-and-missing-values"],
)
def test_market_spot_browser_preserves_zero_and_marks_missing(spot_payload, expected):
    assert JQUERY.exists(), "Install npm jquery before running browser QA"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        diagnostics = {"page_errors": [], "console_errors": []}
        page.on("pageerror", lambda error: diagnostics["page_errors"].append(str(error)))
        page.on(
            "console",
            lambda msg: diagnostics["console_errors"].append(msg.text)
            if msg.type == "error" else None,
        )
        page.route(
            "**/api/**",
            lambda route: route.fulfill(
                status=200, content_type="application/json", body="{}"
            ),
        )
        page.set_content(HTML)
        page.add_script_tag(path=str(JQUERY))
        page.evaluate("""() => {
            window.__spotRequests = [];
            const originalGet = $.get;
            $.get = function(url, ...args) {
                if (String(url).includes('/api/analysis/decision/')) {
                    const deferred = $.Deferred();
                    const xhr = deferred.promise();
                    xhr.readyState = 1;
                    xhr.abort = function() {};
                    window.__spotRequests.push({deferred, xhr, url});
                    return xhr;
                }
                return originalGet.call(this, url, ...args);
            };
        }""")
        page.add_script_tag(content=_page_payload())
        page.wait_for_function("() => window.__spotRequests.length >= 1")
        page.evaluate(
            "(payload) => window.__spotRequests[0].deferred.resolve(payload)",
            spot_payload,
        )
        # Wait until the deferred callback has painted every expected field.
        page.wait_for_function(
            """(expected) => Object.entries(expected).every(
                ([selector, value]) =>
                    document.querySelector(selector)?.textContent.trim() === value
            )""",
            arg=expected,
        )
        for selector, value in expected.items():
            actual = page.locator(selector).inner_text()
            assert actual == value, f"{selector}: expected {value!r}, got {actual!r}"
        assert diagnostics["page_errors"] == [], (
            "Unexpected browser page errors: " + json.dumps(diagnostics, indent=2)
        )
        assert diagnostics["console_errors"] == [], (
            "Unexpected browser console errors: " + json.dumps(diagnostics, indent=2)
        )
        browser.close()



def test_market_stock_chain_ignores_late_response_from_previous_stock():
    assert JQUERY.exists(), "Install npm jquery before running browser QA"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        diagnostics = {"page_errors": [], "console_errors": []}
        page.on("pageerror", lambda error: diagnostics["page_errors"].append(str(error)))
        page.on(
            "console",
            lambda msg: diagnostics["console_errors"].append(msg.text)
            if msg.type == "error" else None,
        )
        page.route(
            "**/api/**",
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({
                    "stocks_available": True,
                    "stocks": ["RELIANCE", "SBIN"],
                }) if route.request.url.endswith("/api/market/symbols") else "{}",
            ),
        )
        page.set_content(HTML)
        page.add_script_tag(path=str(JQUERY))
        page.evaluate("""() => {
            window.__stockChainRequests = [];
            const originalGetJSON = $.getJSON;
            $.getJSON = function(url, ...args) {
                if (String(url).includes('/api/market/option-chain/')) {
                    const deferred = $.Deferred();
                    const xhr = deferred.promise();
                    window.__stockChainRequests.push({url, deferred, xhr});
                    return xhr;
                }
                return originalGetJSON.call(this, url, ...args);
            };
        }""")
        page.add_script_tag(content=_page_payload())
        try:
            page.locator("#market-stock-select option[value='RELIANCE']").wait_for(
                state="attached", timeout=5000
            )
            page.locator("#market-stock-select").select_option("RELIANCE")
            page.wait_for_function("() => window.__stockChainRequests.length >= 1")
            page.locator("#market-stock-select").select_option("SBIN")
            page.wait_for_function("() => window.__stockChainRequests.length >= 2")

            page.evaluate("""() => {
                window.__stockChainRequests[1].deferred.resolve({
                    symbol: 'SBIN',
                    expiry: '2026-12-31',
                    all_expiries: ['2026-12-31'],
                    underlying_price: 800,
                    data_source: 'fixture',
                    data: [{
                        strikePrice: 800,
                        CE: {openInterest: 22, lastPrice: 8},
                        PE: {openInterest: 18, lastPrice: 7}
                    }]
                });
            }""")
            page.wait_for_function(
                "() => document.querySelector('#stock-chain-status').textContent.includes('DATA RECEIVED')"
            )
            assert page.locator("#stock-chain-symbol").inner_text() == "SBIN"
            assert "800" in page.locator("#stock-chain-rows").inner_text()

            # Resolve the old RELIANCE request after SBIN has already rendered.
            page.evaluate("""() => {
                window.__stockChainRequests[0].deferred.resolve({
                    symbol: 'RELIANCE',
                    expiry: '2026-12-31',
                    all_expiries: ['2026-12-31'],
                    underlying_price: 1500,
                    data_source: 'fixture',
                    data: [{
                        strikePrice: 1500,
                        CE: {openInterest: 99, lastPrice: 99},
                        PE: {openInterest: 88, lastPrice: 88}
                    }]
                });
            }""")
            assert page.locator("#stock-chain-symbol").inner_text() == "SBIN"
            assert "800" in page.locator("#stock-chain-rows").inner_text()
            assert "1,500" not in page.locator("#stock-chain-rows").inner_text()
            assert diagnostics["page_errors"] == [], (
                "Unexpected browser page errors: " + json.dumps(diagnostics, indent=2)
            )
            assert diagnostics["console_errors"] == [], (
                "Unexpected browser console errors: " + json.dumps(diagnostics, indent=2)
            )
        finally:
            browser.close()



def test_market_stock_chain_ignores_late_failure_from_previous_stock():
    assert JQUERY.exists(), "Install npm jquery before running browser QA"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        diagnostics = {"page_errors": [], "console_errors": []}
        page.on("pageerror", lambda error: diagnostics["page_errors"].append(str(error)))
        page.on(
            "console",
            lambda msg: diagnostics["console_errors"].append(msg.text)
            if msg.type == "error" else None,
        )
        page.route(
            "**/api/**",
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({
                    "stocks_available": True,
                    "stocks": ["RELIANCE", "SBIN"],
                }) if route.request.url.endswith("/api/market/symbols") else "{}",
            ),
        )
        page.set_content(HTML)
        page.add_script_tag(path=str(JQUERY))
        page.evaluate("""() => {
            window.__stockChainRequests = [];
            const originalGetJSON = $.getJSON;
            $.getJSON = function(url, ...args) {
                if (String(url).includes('/api/market/option-chain/')) {
                    const deferred = $.Deferred();
                    const xhr = deferred.promise();
                    window.__stockChainRequests.push({url, deferred, xhr});
                    return xhr;
                }
                return originalGetJSON.call(this, url, ...args);
            };
        }""")
        page.add_script_tag(content=_page_payload())
        try:
            page.locator("#market-stock-select option[value='RELIANCE']").wait_for(
                state="attached", timeout=5000
            )
            page.locator("#market-stock-select").select_option("RELIANCE")
            page.wait_for_function("() => window.__stockChainRequests.length >= 1")
            page.locator("#market-stock-select").select_option("SBIN")
            page.wait_for_function("() => window.__stockChainRequests.length >= 2")

            page.evaluate("""() => {
                window.__stockChainRequests[1].deferred.resolve({
                    symbol: 'SBIN',
                    expiry: '2026-12-31',
                    all_expiries: ['2026-12-31'],
                    underlying_price: 800,
                    data_source: 'fixture',
                    data: [{
                        strikePrice: 800,
                        CE: {openInterest: 22, lastPrice: 8},
                        PE: {openInterest: 18, lastPrice: 7}
                    }]
                });
            }""")
            page.wait_for_function(
                "() => document.querySelector('#stock-chain-status').textContent.includes('DATA RECEIVED')"
            )
            assert page.locator("#stock-chain-symbol").inner_text() == "SBIN"
            assert "800" in page.locator("#stock-chain-rows").inner_text()

            # Reject the old RELIANCE request after SBIN has already rendered.
            page.evaluate("""() => {
                window.__stockChainRequests[0].deferred.reject({
                    responseJSON: {detail: 'Old RELIANCE request failed'}
                });
            }""")
            assert page.locator("#stock-chain-symbol").inner_text() == "SBIN"
            assert "DATA RECEIVED" in page.locator("#stock-chain-status").inner_text()
            assert "800" in page.locator("#stock-chain-rows").inner_text()
            assert "DATA UNAVAILABLE" not in page.locator("#stock-chain-rows").inner_text()
            assert diagnostics["page_errors"] == [], (
                "Unexpected browser page errors: " + json.dumps(diagnostics, indent=2)
            )
            assert diagnostics["console_errors"] == [], (
                "Unexpected browser console errors: " + json.dumps(diagnostics, indent=2)
            )
        finally:
            browser.close()
