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
global.ltRefreshFnoStockScan = () => Promise.resolve();
const snapshots = [];
const items = [];
const resolvers = {};
global.ltRenderAllSignalBoard = rows => snapshots.push(rows.map(x => ({
  symbol: x.symbol, pending: !!x.pending, error: !!x.error, hasData: !!x.data
})));
global.fetch = url => {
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
