from pathlib import Path
import os
import signal
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "app/templates/dashboard.html"


def _all_index_function():
    source = TEMPLATE.read_text(encoding="utf-8")
    start = source.index(
        "function ltRefreshAllSignals(forceRefresh, refreshToken, onItem){"
    )
    end = source.index("\n\n// BUG FIX: a transient failure", start)
    return source[start:end]


def _run_browser_case():
    from playwright.sync_api import sync_playwright
    function = _all_index_function()

    harness = """
      var ltSym = 'NIFTY';
      var LT_SIGNAL_SYMBOLS = ['NIFTY','BANKNIFTY','FINNIFTY','SENSEX'];
      var ltAllSignalSeq = 0;
      var ltRefreshFnoStockScan = function(){};
      window.__snapshots = [];
      window.__items = [];
      window.__resolve = {};
      window.__fetchCalls = [];
      window.__pageErrors = [];

      window.addEventListener('error', function(event){
        window.__pageErrors.push(String(event.message || event.error || 'unknown'));
      });

      var nativeSetTimeout = window.setTimeout.bind(window);
      var nativeClearTimeout = window.clearTimeout.bind(window);
      var timeoutCallbacks = {};
      var nextTimeoutId = 1;
      window.setTimeout = function(fn, ms){
        // Keep the production 25-second timeout deterministic in this test.
        // The test triggers only the still-pending SENSEX timeout explicitly.
        if(ms === 25000){
          var id = nextTimeoutId++;
          timeoutCallbacks[id] = fn;
          return id;
        }
        return nativeSetTimeout(fn, ms);
      };
      window.clearTimeout = function(id){
        delete timeoutCallbacks[id];
        nativeClearTimeout(id);
      };
      window.__firePendingTimeouts = function(){
        Object.keys(timeoutCallbacks).forEach(function(id){
          var callback = timeoutCallbacks[id];
          delete timeoutCallbacks[id];
          callback();
        });
      };

      window.fetch = function(url){
        // ltRefreshAllSignals also starts the independent F&O stock scan.
        // Keep that unrelated request deterministic and out of index counts.
        if(url.indexOf('/api/market/fno-stock-scan') === 0){
          return Promise.resolve({
            ok:true,
            json:function(){return Promise.resolve({rows:[],quoted_count:0,universe_count:0,missing_count:0});}
          });
        }
        var symbol = url.split('/').pop().split('?')[0];
        window.__fetchCalls.push(symbol);
        return new Promise(function(resolve){
          // Expose the native Promise resolver directly; this avoids testing
          // an extra wrapper closure instead of the request lifecycle.
          window.__resolve[symbol] = resolve;
        });
      };

      var ltRenderAllSignalBoard = function(items){
        window.__snapshots.push(items.map(function(item){
          return {
            symbol:item.symbol,
            pending:!!item.pending,
            error:!!item.error,
            hasData:!!item.data
          };
        }));
      };
    """

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        try:
            page.set_content("<!doctype html><html><body></body></html>")
            page.add_script_tag(content=harness)
            page.add_script_tag(content=function)

            page.evaluate("""
              window.__promise = ltRefreshAllSignals(false, '', function(item){
                window.__items.push({
                  symbol:item.symbol,
                  pending:!!item.pending,
                  error:!!item.error,
                  message:item.message || '',
                  hasData:!!item.data
                });
              });
            """)

            initial = page.evaluate("window.__snapshots[0]")
            assert [x["symbol"] for x in initial] == [
                "NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"
            ]
            assert all(x["pending"] for x in initial)

            # Confirm every mock fetch has installed its resolver.
            page.wait_for_function(
                "() => ['NIFTY','BANKNIFTY','FINNIFTY','SENSEX'].every("
                "s => typeof window.__resolve[s] === 'function')"
            )
            assert page.evaluate("window.__fetchCalls") == [
                "NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"
            ]

            # Resolve NIFTY alone. Other cards must remain pending.
            page.evaluate("window.__resolve.NIFTY({ok:true,json:function(){return Promise.resolve({symbol:'NIFTY',signal_action:'WAIT'});}})")
            try:
                page.wait_for_function(
                    "() => window.__items.some(x => x.symbol === 'NIFTY' && x.hasData)",
                    timeout=5000,
                )
            except Exception:
                raise AssertionError({
                    "fetch_calls": page.evaluate("window.__fetchCalls"),
                    "items": page.evaluate("window.__items"),
                    "snapshots": page.evaluate("window.__snapshots"),
                    "page_errors": page.evaluate("window.__pageErrors"),
                })

            snapshot = page.evaluate("window.__snapshots[window.__snapshots.length - 1]")
            by_symbol = {x["symbol"]: x for x in snapshot}
            assert by_symbol["NIFTY"]["hasData"] is True
            assert by_symbol["BANKNIFTY"]["pending"] is True
            assert by_symbol["FINNIFTY"]["pending"] is True
            assert by_symbol["SENSEX"]["pending"] is True

            # Resolve BANKNIFTY and FINNIFTY independently.
            page.evaluate("window.__resolve.BANKNIFTY({ok:true,json:function(){return Promise.resolve({symbol:'BANKNIFTY',signal_action:'WAIT'});}})")
            page.evaluate("window.__resolve.FINNIFTY({ok:true,json:function(){return Promise.resolve({symbol:'FINNIFTY',signal_action:'WAIT'});}})")

            page.wait_for_function(
                "() => window.__items.filter(x => x.hasData).length === 3"
            )

            # SENSEX remains unresolved. Fire only its pending production
            # timeout after the other three requests have cleared theirs.
            page.evaluate("window.__firePendingTimeouts()")
            page.wait_for_function(
                "() => window.__items.some(x => x.symbol === 'SENSEX' && x.error)",
                timeout=5000,
            )

            # Wait for Promise.all and every per-symbol completion handler.
            page.evaluate("async () => await window.__promise")

            items = page.evaluate("window.__items")
            assert {x["symbol"] for x in items} == {
                "NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"
            }

            for symbol in ("NIFTY", "BANKNIFTY", "FINNIFTY"):
                item = next(x for x in items if x["symbol"] == symbol)
                assert item["hasData"] is True
                assert item["error"] is False

            sensex = next(x for x in items if x["symbol"] == "SENSEX")
            assert sensex["error"] is True
            assert "timed out" in sensex["message"].lower()

        finally:
            browser.close()



def test_dashboard_index_cards_update_independently_and_timeout_isolated():
    # Isolate Playwright's driver/greenlet lifecycle from async tests and other
    # Sync API contexts in the main pytest process.
    command = [sys.executable, str(Path(__file__).resolve()), "--run-browser-case"]
    process = subprocess.Popen(
        command, cwd=str(ROOT), stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, start_new_session=True,
    )
    try:
        output, _ = process.communicate(timeout=90)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        output, _ = process.communicate()
        raise AssertionError(
            "Isolated Dashboard Playwright test exceeded 90 seconds.\\n" + output
        )
    assert process.returncode == 0, output


if __name__ == "__main__" and "--run-browser-case" in sys.argv:
    _run_browser_case()
