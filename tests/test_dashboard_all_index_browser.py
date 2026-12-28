from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "app/templates/dashboard.html"


def _all_index_function():
    source = TEMPLATE.read_text(encoding="utf-8")
    start = source.index(
        "function ltRefreshAllSignals(forceRefresh, refreshToken, onItem){"
    )
    end = source.index("\n\n// BUG FIX: a transient failure", start)
    return source[start:end]


def test_dashboard_index_cards_update_independently_and_timeout_isolated():
    # Run the production JS function in Node, avoiding a Chromium driver
    # lifecycle while still exercising the actual request orchestration.
    function = _all_index_function()
    harness = r"""
const assert = require('node:assert/strict');
const nativeSetTimeout = global.setTimeout.bind(global);
const pendingTimers = new Map();
let timerId = 0;
global.setTimeout = (fn, ms) => {
  if (ms === 25000) {
    const id = ++timerId;
    pendingTimers.set(id, fn);
    return id;
  }
  return nativeSetTimeout(fn, ms);
};
global.clearTimeout = id => pendingTimers.delete(id);

global.ltSym = 'NIFTY';
global.LT_SIGNAL_SYMBOLS = ['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'SENSEX'];
global.ltAllSignalSeq = 0;
const requestUrls = [];
global.ltRefreshFnoStockScan = () => fetch('/api/market/fno-stock-scan');
const snapshots = [];
const items = [];
const resolvers = {};
global.ltRenderAllSignalBoard = rows => snapshots.push(rows.map(x => ({
  symbol: x.symbol, pending: !!x.pending, error: !!x.error, hasData: !!x.data
})));
global.fetch = url => {
  requestUrls.push(url);
  if (url.startsWith('/api/market/fno-stock-scan')) {
    return Promise.resolve({ok:true, json:() => Promise.resolve({rows:[]})});
  }
  const symbol = url.split('/').pop().split('?')[0];
  return new Promise(resolve => { resolvers[symbol] = resolve; });
};
async function run(){
  const resultPromise = ltRefreshAllSignals(false, '', item => items.push(item));
  assert.deepEqual(snapshots[0].map(x => x.symbol), LT_SIGNAL_SYMBOLS);
  assert.ok(snapshots[0].every(x => x.pending));
  assert.deepEqual(Object.keys(resolvers).sort(), [...LT_SIGNAL_SYMBOLS].sort());
  assert.equal(requestUrls.filter(url => url.includes('/api/strategy/recommend/')).length, 4);
  assert.equal(requestUrls.filter(url => url.includes('/api/market/fno-stock-scan')).length, 1);
  assert.equal(requestUrls.filter(url => url.includes('/api/dashboard/summary')).length, 0);

  const response = symbol => ({
    ok:true,
    json:() => Promise.resolve({symbol, signal_action:'WAIT'})
  });
  resolvers.NIFTY(response('NIFTY'));
  await new Promise(resolve => nativeSetTimeout(resolve, 0));
  let state = Object.fromEntries(snapshots.at(-1).map(x => [x.symbol, x]));
  assert.equal(state.NIFTY.hasData, true);
  assert.equal(state.BANKNIFTY.pending, true);
  assert.equal(state.FINNIFTY.pending, true);
  assert.equal(state.SENSEX.pending, true);

  resolvers.BANKNIFTY(response('BANKNIFTY'));
  resolvers.FINNIFTY(response('FINNIFTY'));
  await new Promise(resolve => nativeSetTimeout(resolve, 0));
  for (const [id, callback] of [...pendingTimers.entries()]) {
    pendingTimers.delete(id);
    callback();
  }
  const results = await resultPromise;
  assert.equal(results.length, 4);
  for (const symbol of ['NIFTY', 'BANKNIFTY', 'FINNIFTY']) {
    const item = items.find(x => x.symbol === symbol);
    assert.ok(item && item.data, symbol + ' should resolve independently');
  }
  const timedOut = items.find(x => x.symbol === 'SENSEX');
  assert.match(timedOut.message, /timed out/i);
  console.log('Dashboard independent index request regression: PASS');
}
run().catch(error => { console.error(error); process.exitCode = 1; });
"""
    completed = subprocess.run(
        ["node", "-e", harness + "\n" + function],
        cwd=str(ROOT),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout
    assert "regression: PASS" in completed.stdout


def test_one_dashboard_refresh_uses_seven_nonduplicated_requests():
    source = TEMPLATE.read_text(encoding="utf-8")

    def function_between(start, end):
        return source[source.index(start):source.index(end, source.index(start))]

    functions = "\n".join((
        function_between("function ltUpdateStatus(){", "\n\nfunction ltLoadSignalHistory"),
        function_between(
            "function ltRefreshAllSignals(forceRefresh, refreshToken, onItem){",
            "\n\n// BUG FIX: a transient failure",
        ),
        function_between("function ltRefresh(forceRefresh){", "\n\n// ── ATM IV ──"),
    ))
    harness = r"""
const assert = require('node:assert/strict');
const requests = [];
const elements = new Map();
global.document = {
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, {
      textContent:'', className:'', dataset:{},
      classList:{add(){},remove(){}}
    });
    return elements.get(id);
  }
};
global.ltLoading = false;
global.ltRefreshSeq = 0;
global.ltAllSignalSeq = 0;
global.ltSym = 'NIFTY';
global.LT_SIGNAL_SYMBOLS = ['NIFTY','BANKNIFTY','FINNIFTY','SENSEX'];
global.ltRenderAllSignalBoard = () => {};
global.ltRefreshFnoStockScan = () => request('/api/market/fno-stock-scan');
global.ltFetchJsonRetry = url => request(url).then(response => response.json());
for (const name of [
  'ltPosUpdateStrategyQuote','ltRenderSignal','ltRenderMetrics','ltRenderSR',
  'ltRenderCompare','ltRenderAdvanced','ltRenderTimeframes','ltRenderWarnings',
  'ltRenderDataHealth','ltPosRender','ltShowWarn','ltRenderTamil','ltRenderReasons'
]) global[name] = () => {};
global.ltNow = () => 'now';
global.ltUpdateWatchlistSelection = () => {};
function request(url) {
  requests.push(url);
  let payload = {};
  if (url === '/api/dashboard/status') payload = {
    ai_provider_configured:true, ai_providers_available:['test'],
    angel_one_connected:false, market_open:false, derivatives_chain_open:false
  };
  else if (url.includes('/api/strategy/recommend/')) {
    payload = {symbol:url.match(/recommend\/([^?]+)/)[1], signal_action:'WAIT'};
  } else if (url.includes('/api/analysis/ai/')) payload = {};
  return Promise.resolve({ok:true, json:() => Promise.resolve(payload)});
}
global.fetch = request;
async function run(){
  ltRefresh(true);
  for (let i=0; i<100 && ltLoading; i++) {
    await new Promise(resolve => setTimeout(resolve, 1));
  }
  assert.equal(ltLoading, false, 'refresh should settle');
  assert.equal(requests.length, 7, requests.join('\n'));
  assert.equal(requests.filter(url => url.includes('/api/strategy/recommend/')).length, 4);
  assert.equal(requests.filter(url => url.includes('/api/analysis/ai/')).length, 1);
  assert.equal(requests.filter(url => url === '/api/dashboard/status').length, 1);
  assert.equal(requests.filter(url => url.includes('/api/market/fno-stock-scan')).length, 1);
  assert.equal(requests.some(url => url.includes('/api/dashboard/summary')), false);
  console.log('Dashboard refresh request-count regression: PASS');
}
run().catch(error => { console.error(error); process.exitCode = 1; });
"""
    completed = subprocess.run(
        ["node", "-e", harness + "\n" + functions],
        cwd=str(ROOT),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout
    assert "request-count regression: PASS" in completed.stdout
