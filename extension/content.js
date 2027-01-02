// Daedalus content script: relays page.js messages to the background worker.

// GM storage is served in worker/gm_storage.js, not here: each tab is a separate
// content-script instance, so a write queue kept here would not serialize sibling tabs.
const GM_STORAGE_HANDLERS = new Set([
  'getValue', 'setValue', 'deleteValue', 'listValues',
]);

// In-flight GM.xmlhttpRequest: page request id -> the worker's AbortController id.
// Deleted on settle or cancel, so a late abort is a no-op.
const _fetchIds = {};
// Unique among this frame's fetches, and no capability: an abort can only name an id
// this frame's map holds.
const _fetchIdPrefix = Math.random().toString(36).slice(2);
let _fetchSeq = 0;
// Relay body slices by fetch id; a request no longer held refuses them.
const _slices = new Map();

function _takeSlice(msg) {
  const body = _slices.get(msg.fetchId);
  if (!body) return false;
  body.bytes ||= new Uint8Array(msg.size);
  const binary = atob(msg.data);
  for (let i = 0; i < binary.length; i++) {
    body.bytes[msg.at + i] = binary.charCodeAt(i);
  }
  body.got += binary.length;
  // Re-arms the page's backstop.
  window.postMessage({ direction: 'daedalus-bg-to-page', reqId: body.reqId,
    handler: 'xmlhttpRequest', event: 'slice' }, '*');
  return true;
}

// `document.open` removes the window's listeners and every node.
function _onMessage(listener) {
  const listen = () => window.addEventListener('message', listener);
  listen();
  new MutationObserver(listen).observe(document, { childList: true });
}

_onMessage((e) => {
  if (e.source !== window || !e.data || e.data.direction !== 'daedalus-page-to-bg') return;
  try {
    _relay(e.data);
  } catch (err) {
    window.postMessage({ direction: 'daedalus-bg-to-page', reqId: e.data.reqId,
      handler: e.data.handler, event: 'error',
      error: chrome.runtime && chrome.runtime.id ? err.message
        : 'the Daedalus extension was reloaded; reload the page' }, '*');
  }
});

function _relay(msg) {
  const reqId = msg.reqId;

  if (GM_STORAGE_HANDLERS.has(msg.handler)) {
    // The worker keys on sender.origin, so the page cannot redirect it to another origin's keys.
    chrome.runtime.sendMessage({
      type: 'gm-storage',
      handler: msg.handler,
      key: msg.key,
      value: msg.value,
      defaultValue: msg.defaultValue,
    }, (response) => {
      const err = chrome.runtime.lastError;
      if (err || !response) {
        return window.postMessage({ direction: 'daedalus-bg-to-page', reqId,
          handler: msg.handler,
          error: err ? err.message
            : 'no response from background (service worker dead?)' }, '*');
      }
      const reply = { direction: 'daedalus-bg-to-page', reqId,
                      handler: msg.handler };
      if (response.error) reply.error = response.error;
      else if (msg.handler === 'getValue') reply.value = response.value;
      else if (msg.handler === 'listValues') reply.keys = response.keys;
      window.postMessage(reply, '*');
    });
    return;
  }

  if (msg.handler === 'abortRequest') {
    // The background knows the id minted here, not the page's.
    const fetchId = _fetchIds[msg.target];
    if (fetchId) {
      delete _fetchIds[msg.target];
      _slices.delete(fetchId);
      chrome.runtime.sendMessage({ type: 'abortFetch', fetchId });
    }
    return;
  }

  if (msg.handler === 'xmlhttpRequest') {
    const fetchId = `${_fetchIdPrefix}-${++_fetchSeq}`;
    _fetchIds[reqId] = fetchId;
    _slices.set(fetchId, { reqId, got: 0 });
    chrome.runtime.sendMessage({
      type: 'fetch',
      fetchId,
      url: msg.url,
      method: msg.method,
      headers: msg.headers,
      body: msg.data,
      bodyIsBase64: msg.bodyIsBase64 || false,
      responseType: msg.responseType === 'arraybuffer' ? 'arraybuffer' : 'text',
      timeout: msg.timeout,
      maxResponseBytes: msg.maxResponseBytes,
    }, (resp) => {
      delete _fetchIds[reqId];
      const sliced = _slices.get(fetchId);
      _slices.delete(fetchId);
      const err = chrome.runtime.lastError && chrome.runtime.lastError.message;
      if (!err && resp && resp.chunked) {
        if (!sliced || sliced.got !== resp.chunked) {
          resp = { error: 'relay body arrived incomplete' };
        } else if (msg.responseType === 'arraybuffer') {
          resp.data = sliced.bytes.buffer;
        } else {
          resp.data = new TextDecoder().decode(sliced.bytes);
        }
      }
      if (err || !resp) {
        window.postMessage({ direction: 'daedalus-bg-to-page', reqId, handler: 'xmlhttpRequest', event: 'error',
          error: err || 'no response from background (service worker dead?)' }, '*');
      } else if (resp.error) {
        window.postMessage({ direction: 'daedalus-bg-to-page', reqId, handler: 'xmlhttpRequest',
          event: resp.timedOut ? 'timeout' : 'error', error: resp.error }, '*');
      } else {
        // finalUrl is the post-redirect URL.
        window.postMessage({ direction: 'daedalus-bg-to-page', reqId, handler: 'xmlhttpRequest', event: 'load',
          status: resp.status, statusText: resp.statusText || '',
          data: resp.data, headers: resp.headers,
          finalUrl: resp.finalUrl || msg.url }, '*',
        resp.data instanceof ArrayBuffer ? [resp.data] : []);
      }
    });
  } else if (msg.handler === 'openInTab') {
    chrome.runtime.sendMessage({ type: 'openTab', url: msg.url, active: msg.active }, () => {
      window.postMessage({ direction: 'daedalus-bg-to-page', reqId, handler: 'openInTab' }, '*');
    });
  } else if (msg.handler === 'setClipboard') {
    // Acknowledge only after the write settles: Chromium refuses it without user activation.
    navigator.clipboard.writeText(msg.text).then(() => {
      window.postMessage({ direction: 'daedalus-bg-to-page', reqId, handler: 'setClipboard' }, '*');
    }, (e) => {
      window.postMessage({ direction: 'daedalus-bg-to-page', reqId, handler: 'setClipboard',
        error: (e && e.message) || 'clipboard write refused' }, '*');
    });
  } else if (msg.handler === 'notification') {
    chrome.runtime.sendMessage({ type: 'notification', title: msg.title, text: msg.text });
    window.postMessage({ direction: 'daedalus-bg-to-page', reqId, handler: 'notification' }, '*');
  } else if (msg.handler === 'download') {
    chrome.runtime.sendMessage({ type: 'download', reqId, url: msg.url, filename: msg.name }, (resp) => {
      // A sendMessage that never reaches the worker sets lastError and passes no response,
      // so `resp && resp.error` alone would miss a download that never started.
      const err = chrome.runtime.lastError && chrome.runtime.lastError.message;
      const failure = err || (resp && resp.error)
        || (!resp && 'no response from background (service worker dead?)')
        || (resp.downloadId === undefined && 'background started no download');
      if (failure) _downloadEnded(reqId, failure);
    });
  } else if (msg.handler === 'segmentJob') {
    chrome.runtime.sendMessage({ type: 'segmentJob', job: msg.job }, (resp) => {
      const err = chrome.runtime.lastError && chrome.runtime.lastError.message;
      const failure = err || (resp && resp.error)
        || (!resp && 'no response from background (service worker dead?)')
        || ((typeof resp.sig !== 'string' || !resp.sig) && 'background returned no sig');
      if (failure) {
        window.postMessage({ direction: 'daedalus-bg-to-page', reqId, handler: 'segmentJob', error: failure }, '*');
      } else {
        window.postMessage({ direction: 'daedalus-bg-to-page', reqId, handler: 'segmentJob', sig: resp.sig }, '*');
      }
    });
  }
}

function _downloadEnded(reqId, error) {
  window.postMessage({ direction: 'daedalus-bg-to-page', reqId, handler: 'download',
    ...(error ? { event: 'error', error } : { event: 'load' }) }, '*');
}

function _stamped(timing, name) {
  return { ...timing, [name]: performance.timeOrigin + performance.now() };
}

_onMessage((e) => {
  if (e.source !== window || !e.data || e.data.direction !== 'daedalus-eval-result') return;
  const msg = e.data;
  let result = msg.r;
  let serialized;
  try { serialized = JSON.stringify(result); } catch { serialized = String(result); }
  try { result = JSON.parse(serialized); } catch { result = serialized; }
  chrome.runtime.sendMessage({
    ...(msg.timing ? { timing: _stamped(msg.timing, 'cs_result') } : {}),
    type: 'result', relayId: msg.relayId, result,
    error: msg.e || null, hostname: location.hostname,
    ms: msg.ms,
  });
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg.type === 'gm-slice') {
    sendResponse(_takeSlice(msg));
  } else if (msg.type === 'gm-download') {
    _downloadEnded(msg.reqId, msg.error);
  } else if (msg.type === 'eval') {
    window.postMessage({
      direction: 'daedalus-eval', id: msg.id,
      relayId: msg.relayId, code: msg.code,
      ...(msg.timing ? { timing: _stamped({}, 'cs_recv') } : {}),
    }, '*');
  }
});

// Chrome force-disconnects ports after 5 minutes; messages on the port reset the timer
// and a reconnect at 4 minutes stays ahead of it.

let keepAlivePort = null;
let keepAliveInterval = null;
let keepAliveReconnectTimer = null;

function connectKeepAlive() {
  try {
    const previousPort = keepAlivePort;
    keepAlivePort = null;
    if (keepAliveInterval) { clearInterval(keepAliveInterval); keepAliveInterval = null; }
    if (keepAliveReconnectTimer) {
      clearTimeout(keepAliveReconnectTimer);
      keepAliveReconnectTimer = null;
    }
    if (previousPort) { try { previousPort.disconnect(); } catch (_) {} }

    const port = chrome.runtime.connect({ name: 'keepalive' });
    keepAlivePort = port;
    const interval = setInterval(() => {
      if (keepAlivePort !== port) return;
      try { port.postMessage({ type: 'ping', ts: Date.now() }); }
      catch (_) {}
    }, 20000);
    keepAliveInterval = interval;

    let reconnectTimer;
    port.onDisconnect.addListener(() => {
      if (keepAlivePort !== port) return;
      keepAlivePort = null;
      if (keepAliveInterval === interval) {
        clearInterval(interval);
        keepAliveInterval = null;
      }
      if (keepAliveReconnectTimer === reconnectTimer) {
        clearTimeout(reconnectTimer);
        keepAliveReconnectTimer = null;
      }
      const retryTimer = setTimeout(() => {
        if (keepAliveReconnectTimer !== retryTimer) return;
        keepAliveReconnectTimer = null;
        connectKeepAlive();
      }, 500);
      keepAliveReconnectTimer = retryTimer;
    });
    reconnectTimer = setTimeout(() => {
      if (keepAlivePort !== port || keepAliveReconnectTimer !== reconnectTimer) return;
      keepAliveReconnectTimer = null;
      connectKeepAlive();
    }, 4 * 60 * 1000);
    keepAliveReconnectTimer = reconnectTimer;
  } catch (_) {
    const retryTimer = setTimeout(() => {
      if (keepAliveReconnectTimer !== retryTimer) return;
      keepAliveReconnectTimer = null;
      connectKeepAlive();
    }, 5000);
    keepAliveReconnectTimer = retryTimer;
  }
}

// The background replays hotfixes (MAIN-world injection, or CDP where page CSP forbids
// dynamic compilation); this script can do neither.
// The CDP channel has no document identifier, so two documents at one url in a tab (a
// prerender and the visible one) are indistinguishable. This document therefore plants a
// token in its own DOM and the CDP evaluation reads it back. A page can read and rewrite
// the token, and that is accepted: the evaluation reads the tab's top frame and the asker
// holds no handle to a second top-frame document in its own tab, so a hostile document can
// suppress its own fix but never make one run in a document it does not hold.
// worker/hotfixes.js states the mechanism beside the check itself.
(function replayHotfixes() {
  // crypto.randomUUID is [SecureContext], so absent on plain-http pages; the fallback only
  // has to differ per document, since the binding is directional, not secret.
  const docToken = typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : Date.now().toString(36) + Math.random().toString(36).slice(2);
  // documentElement can be null this early.
  if (!document.documentElement) {
    document.addEventListener('DOMContentLoaded', replayHotfixes,
                               { once: true });
    return;
  }
  document.documentElement.setAttribute('data-daedalus-doc', docToken);
  chrome.runtime.sendMessage({ type: 'replayHotfixes', docToken },
                             () => {
                               // The channel stays open until the replay finishes.
                               document.documentElement.removeAttribute(
                                 'data-daedalus-doc');
                             });
})();

chrome.runtime.sendMessage({ type: 'register' });
connectKeepAlive();
console.log('[Daedalus] Content script loaded on', location.hostname);
