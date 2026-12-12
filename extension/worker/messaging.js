/* global _takeEvalRelay, postResult, registerTab, handleHotfixReplay */
/* global readBoundedBody, gmResponseLimit, bytesToBase64, _recordTiming */
/* global mintSegmentSig, handleGmStorage, _stamp, _copyStamps */
/* exported _withRelayPriority */

// Message handler (from content scripts).

// GM.xmlhttpRequest relays by content-script id, queued ones included, so an
// abort reaches the controller while it waits for a slot.
const _fetchControllers = new Map();
const _RELAY_CEILING = 8;
// Bounds retained request bodies behind the active batch.
const _RELAY_QUEUE_LIMIT = 64;
const _relayWaiters = [];
let _relayInFlight = 0;
let _pendingCommands = 0;
let _relayHold = false;

function _drainRelays() {
  while (!_relayHold && _relayInFlight < _RELAY_CEILING
         && _relayWaiters.length) {
    _relayInFlight++;
    _relayWaiters.shift()();
  }
}

function _admitRelay(signal) {
  return new Promise((resolve, reject) => {
    const cancel = () => {
      const index = _relayWaiters.indexOf(start);
      if (index !== -1) _relayWaiters.splice(index, 1);
      reject(signal.reason);
    };
    const start = () => {
      signal.removeEventListener('abort', cancel);
      resolve();
    };
    if (signal.aborted) { cancel(); return; }
    if (_relayWaiters.length >= _RELAY_QUEUE_LIMIT) {
      reject(Error(`fetch relay queue full (${_RELAY_QUEUE_LIMIT} waiting)`));
      return;
    }
    signal.addEventListener('abort', cancel, { once: true });
    _relayWaiters.push(start);
    _drainRelays();
  });
}

// A larger body crosses as base64 slices of whole 3-byte groups, one task
// each, so a command waits behind one slice, not a whole body.
const _RELAY_SLICE_BYTES = 3 * 256 * 1024;

// A page taking no slice in this bound counts as gone, so a frozen tab cannot
// pin a slot and the command hold. Matches the MAIN-world bound; measured page
// lag peaked near 1.7 s.
const _RELAY_SLICE_ACK_MS = 10000;

async function _deliverSlices(sender, fetchId, bytes, entry) {
  // A content script's sender carries documentId from Chrome 106.
  const target = { documentId: sender.documentId };
  for (let at = 0; at < bytes.byteLength; at += _RELAY_SLICE_BYTES) {
    const data = bytesToBase64(bytes.subarray(at, at + _RELAY_SLICE_BYTES));
    let timer;
    const accepted = await Promise.race([
      chrome.tabs.sendMessage(sender.tab.id, {
        type: 'gm-slice', fetchId, at, size: bytes.byteLength, data,
      }, target).catch(() => false),
      new Promise((done) => {
        timer = setTimeout(() => done('late'), _RELAY_SLICE_ACK_MS);
      })]);
    clearTimeout(timer);
    if (accepted === 'late') {
      throw Error(`page took no relay slice in ${_RELAY_SLICE_ACK_MS} ms`);
    }
    if (accepted !== true || entry.cancelled) {
      throw Object.assign(Error('page refused a relay slice'),
        { name: entry.cancelled ? 'AbortError' : 'Error' });
    }
  }
}

async function _withRelayPriority(run) {
  if (_pendingCommands++ === 0) _relayHold = _relayInFlight > 0;
  try {
    return await run();
  } finally {
    if (--_pendingCommands === 0) {
      _relayHold = false;
      _drainRelays();
    }
  }
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.type === 'result') {
    const tabId = sender.tab ? String(sender.tab.id) : '';
    const execution = _takeEvalRelay(msg.relayId, tabId);
    if (!execution) return;
    _stamp(execution.timing, 'sw_relay_result');
    _copyStamps(execution.timing, msg.timing,
      ['cs_recv', 'pg_recv', 'pg_done', 'cs_result']);
    const hostname = typeof msg.hostname === 'string' ? msg.hostname : '';
    const extra = { world: `page:${hostname}` };
    if (typeof msg.ms === 'number') extra.exec_ms = msg.ms;
    postResult(execution, msg.result, msg.error, tabId, extra);
  } else if (msg.type === 'register') {
    if (sender.tab) registerTab(sender.tab.id);
  } else if (msg.type === 'gm-storage') {
    handleGmStorage(msg, sender, sendResponse);
    return true;
  } else if (msg.type === 'replayHotfixes') {
    // documentId and url travel with the request: by replay time the tab's
    // live document may not be the one that asked. `docToken` is the only
    // thing the CDP channel can bind by.
    if (sender.tab) {
      // Held open so the page sees no spurious port-closed warning; the
      // content script's callback runs either way.
      _withRelayPriority(() => handleHotfixReplay(
        sender.tab.id, sender.documentId, sender.url, msg.docToken
      )).finally(() => {
        try { sendResponse(); } catch (_) {}
      });
      return true;
    }
  } else if (msg.type === 'fetch') {
    // Cross-origin relay: a service worker has no CORS.
    const timeoutMs = typeof msg.timeout === 'number' && msg.timeout > 0
      ? msg.timeout : 60000;
    const controller = new AbortController();
    // The entry records cancellation: a timeout and a cancel both arrive as
    // AbortError.
    const fetchEntry = { controller, cancelled: false };
    const fetchId = typeof msg.fetchId === 'string' ? msg.fetchId : '';
    if (fetchId) _fetchControllers.set(fetchId, fetchEntry);
    const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
    const t0 = performance.now();
    let tBodyDecoded, tFetchDone, tEncoded;
    (async () => {
      let admitted = false;
      try {
        await _admitRelay(controller.signal);
        admitted = true;
        if (controller.signal.aborted) throw controller.signal.reason;
        // Never the user's cookies: host permission for every URL makes this
        // fetch same-origin to every host for the credentials check, so the
        // default mode would send the user's sessions. The asker is the site,
        // not a user-installed script, and a page-set opt-in is no boundary.
        const opts = {
          method: msg.method || 'GET',
          headers: msg.headers || {},
          credentials: 'omit',
          signal: controller.signal,
        };
        if (msg.body) {
          if (msg.bodyIsBase64) {
            const binary = atob(msg.body);
            const bytes = new Uint8Array(binary.length);
            for (let i = 0; i < binary.length; i++) {
              bytes[i] = binary.charCodeAt(i);
            }
            opts.body = bytes.buffer;
          } else {
            opts.body = msg.body;
          }
        }
        tBodyDecoded = performance.now();
        const resp = await fetch(msg.url, opts);
        let data;
        const bytes = await readBoundedBody(
          resp, gmResponseLimit(msg.maxResponseBytes));
        tFetchDone = performance.now();
        const bodySize = bytes.byteLength;
        let chunked;
        if (fetchId && sender.tab && bodySize > _RELAY_SLICE_BYTES) {
          chunked = bodySize;
          await _deliverSlices(sender, fetchId, bytes, fetchEntry);
          tEncoded = performance.now();
        } else if (msg.responseType === 'arraybuffer') {
          data = bytesToBase64(bytes);
          tEncoded = performance.now();
        } else {
          // Response.text() always decodes UTF-8, so this is identical.
          data = new TextDecoder().decode(bytes);
          tEncoded = tFetchDone;
        }
        const headers = {};
        resp.headers.forEach((v, k) => { headers[k] = v; });
        clearTimeout(timeoutId);
        if (fetchId) _fetchControllers.delete(fetchId);
        _recordTiming({
          url: msg.url.substring(0, 120),
          method: msg.method || 'GET',
          status: resp.status,
          bodySize,
          ms_bodyDecode: +(tBodyDecoded - t0).toFixed(1),
          ms_fetch: +(tFetchDone - tBodyDecoded).toFixed(1),
          ms_encode: +(tEncoded - tFetchDone).toFixed(1),
          ms_total: +(tEncoded - t0).toFixed(1),
          ts: Date.now(),
        });
        // finalUrl is the response's: after redirects resp.url is where the
        // body came from.
        sendResponse({ status: resp.status, statusText: resp.statusText,
          finalUrl: resp.url, data, headers, ...(chunked && { chunked }) });
      } catch (e) {
        clearTimeout(timeoutId);
        if (fetchId) _fetchControllers.delete(fetchId);
        const isAbort = e.name === 'AbortError';
        const isTooLarge = e.gmTooLarge === true;
        // A cancel and a timeout are the same exception; only the entry
        // tells them apart.
        const isCancel = isAbort && fetchEntry.cancelled;
        // Expiring before admission is a queue wait, not a fetch timeout.
        const isQueued = isAbort && !isCancel && !admitted;
        _recordTiming({
          url: msg.url.substring(0, 120),
          method: msg.method || 'GET',
          error: isCancel ? 'aborted' : isQueued ? 'queue-wait'
            : (isAbort ? 'timeout'
              : (isTooLarge ? 'too-large' : (e.message || 'error'))),
          ms_total: +(performance.now() - t0).toFixed(1),
          ts: Date.now(),
        });
        // Flags travel beside the message so a caller can tell a timeout from
        // a refused size and retry smaller.
        sendResponse({
          error: isCancel ? 'aborted by the caller'
            : isQueued ? 'fetch relay queue wait exceeded'
              : (isAbort ? `fetch timeout after ${timeoutMs}ms` : e.message),
          timedOut: isAbort && !isCancel && !isQueued,
          aborted: isCancel,
          tooLarge: isTooLarge,
        });
      } finally {
        if (admitted) {
          _relayInFlight--;
          // One drain prevents continuous commands from starving GM.
          if (_relayInFlight === 0) _relayHold = false;
          _drainRelays();
        }
      }
    })();
    return true; // async sendResponse
  } else if (msg.type === 'abortFetch') {
    const entry = _fetchControllers.get(msg.fetchId);
    if (entry) {
      _fetchControllers.delete(msg.fetchId);
      entry.cancelled = true;
      entry.controller.abort();
    }
  } else if (msg.type === 'openTab') {
    // Web URLs only: tabs.create reaches chrome: and javascript: targets a
    // page cannot navigate to, and the asker is the site, not a userscript.
    if (typeof msg.url !== 'string') {
      // `new URL` stringifies anything, so the protocol check alone would pass
      // a page-chosen object to tabs.create, which refuses it synchronously.
      sendResponse({ error: 'openInTab requires a string URL' });
      return;
    }
    let protocol = '';
    try { protocol = new URL(msg.url).protocol; } catch { /* not a URL */ }
    if (protocol !== 'http:' && protocol !== 'https:') {
      sendResponse({ error: 'openInTab accepts http: and https: URLs only' });
      return;
    }
    try {
      chrome.tabs.create(
        { url: msg.url, active: msg.active !== false }, (tab) => {
          // A refusal arrives only as lastError, with no tab.
          const refused = chrome.runtime.lastError;
          if (refused || !tab) {
            sendResponse({ error: (refused && refused.message) || 'no tab' });
          } else {
            sendResponse({ tabId: tab.id });
          }
        });
    } catch (e) {
      // A synchronous refusal never reaches the callback.
      sendResponse({ error: (e && e.message) || String(e) });
    }
    return true;
  } else if (msg.type === 'notification') {
    chrome.notifications.create({
      type: 'basic',
      iconUrl: 'data:image/png;base64,'
        + 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9Q'
        + 'DwADhgGAWjR9awAAAABJRU5ErkJggg==',
      title: msg.title || 'Daedalus',
      message: msg.text || '',
    });
  } else if (msg.type === 'download') {
    if (typeof msg.url !== 'string') {
      sendResponse({ error: 'download requires a string URL' });
      return;
    }
    // Web URLs only: a download uses the profile's cookies, so a page-chosen
    // URL reaches content the page could not fetch itself.
    let protocol = '';
    try { protocol = new URL(msg.url).protocol; } catch { /* not a URL */ }
    if (protocol !== 'http:' && protocol !== 'https:') {
      sendResponse({ error: 'download accepts http: and https: URLs only' });
      return;
    }
    try {
      chrome.downloads.download(
        { url: msg.url, filename: msg.filename }, (downloadId) => {
          if (chrome.runtime.lastError) {
            sendResponse({ error: chrome.runtime.lastError.message });
          } else {
            sendResponse({ downloadId });
          }
        });
    } catch (e) {
      sendResponse({ error: (e && e.message) || String(e) });
    }
    return true;
  } else if (msg.type === 'segmentJob') {
    // A failure still answers, so the page can tell a refusal from a dead worker.
    mintSegmentSig(sender, msg.job).then(
      sendResponse,
      (e) => sendResponse({ error: (e && e.message) || String(e) }));
    return true;
  }
});
