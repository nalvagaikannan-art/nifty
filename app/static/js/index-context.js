/* Shared browser-wide index selection for V2 index pages. */
(function (window) {
  'use strict';
  var KEY = 'niftyProSelectedIndexV1';
  var VALID = ['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'SENSEX'];

  function normalize(value) {
    var symbol = String(value || '').trim().toUpperCase();
    return VALID.indexOf(symbol) >= 0 ? symbol : null;
  }
  function read() {
    try { return normalize(window.localStorage.getItem(KEY)) || 'NIFTY'; }
    catch (_) { return 'NIFTY'; }
  }

  var selected = read();

  function set(symbol) {
    var next = normalize(symbol);
    if (!next) return selected;
    selected = next;
    try { window.localStorage.setItem(KEY, selected); } catch (_) {}
    return selected;
  }

  function onStorage(callback) {
    if (typeof callback !== 'function') return;
    window.addEventListener('storage', function (event) {
      if (event.key !== KEY) return;
      var next = normalize(event.newValue);
      if (!next || next === selected) return;
      selected = next;
      callback(selected);
    });
  }

  window.NiftyIndexContext = {
    get: function () { return selected; },
    set: set,
    onStorage: onStorage
  };
})(window);
