// Hotfix that records every request the page makes.
//   daedalus store-hotfix request-log --file examples/request-log-hotfix.js --permanent
//   daedalus exec log 'JSON.stringify(window.__requestLog.slice(-20))'
// Install it MAIN world: a content-script world has its own fetch and XMLHttpRequest,
// so patching them there records nothing of the page's own calls.
// Install it at document_start: a page that stashes `const f = window.fetch` first
// bypasses a later patch.
// Install it permanent so it survives extension reloads.
// The log is capped and holds metadata only, never response bodies.

(function () {
  const LIMIT = 500;
  if (window.__requestLog) return;
  const log = window.__requestLog = [];

  function record(entry) {
    log.push(entry);
    if (log.length > LIMIT) log.splice(0, log.length - LIMIT);
  }

  // Wrap rather than replace; the rejection is rethrown so a failing request still fails.
  const nativeFetch = window.fetch;
  if (typeof nativeFetch === 'function') {
    window.fetch = function (input, init) {
      const url = typeof input === 'string' ? input : (input && input.url) || '';
      const method = (init && init.method)
        || (input && input.method) || 'GET';
      const started = Date.now();
      const entry = { kind: 'fetch', method, url, started };
      record(entry);
      return nativeFetch.apply(this, arguments).then(
        (resp) => {
          entry.status = resp.status;
          entry.ms = Date.now() - started;
          return resp;
        },
        (err) => {
          entry.error = String((err && err.message) || err);
          entry.ms = Date.now() - started;
          throw err;
        });
    };
  }

  // XMLHttpRequest is invisible to a fetch-only patch. loadend fires for success,
  // failure and abort alike.
  const proto = window.XMLHttpRequest && window.XMLHttpRequest.prototype;
  if (proto) {
    const open = proto.open;
    const send = proto.send;
    proto.open = function (method, url) {
      this.__logEntry = { kind: 'xhr', method: method, url: String(url) };
      return open.apply(this, arguments);
    };
    proto.send = function () {
      const entry = this.__logEntry;
      if (entry) {
        entry.started = Date.now();
        record(entry);
        this.addEventListener('loadend', () => {
          entry.status = this.status;
          entry.ms = Date.now() - entry.started;
        });
      }
      return send.apply(this, arguments);
    };
  }
})();
