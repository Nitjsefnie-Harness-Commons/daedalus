/* exported sseAbort, _loadSeenDids, startStream, stopStream */
/* exported ensureKeepAlive */
/* global config, bridgeAuth, dispatchCommand, registerAllTabs,
   _stampReceipt */

let sseAbort = null;
let sseBuf = '';
let sseEventType = '';
let sseData = '';
let lastDataTime = 0;
let watchdogTimer = null;
let keepaliveTimer = null;
// Bumped on every (re)start/stop; only the current gen reconnects.
let streamGen = 0;
// Failures back off exponentially; a connected stream resets the count. An
// auth refusal (401/400) is not transient: the refused credential pair is
// recorded and connecting stays idle until it changes. Both are globals, so a
// restarted worker asks once more.
const _STREAM_RETRY_BASE_MS = 1000;
const _STREAM_RETRY_MAX_MS = 60000;
let _streamFailures = 0;
let _authRefusedFor = null;

function _streamCredential() {
  return JSON.stringify([config.serverUrl, config.token]);
}

// Dedup of redelivered command frames by server-assigned delivery id (_did):
// at-least-once delivery can redeliver a command whose socket write succeeded
// but whose unlink failed, and a repeat would double-exec non-idempotent
// commands (open-tab). Legacy frames carry a bridge-derived _did: the file's
// object incarnation plus a name generation that advances only when the bridge
// vacates the name, so a new command under a reused name is not a redelivery.
// The ledger is persisted because an MV3 worker stops when idle and the
// redelivery is exactly a command that outlived one worker.
const _seenDids = new Set();
const _seenDidOrder = [];
const _SEEN_DID_MAX = 1000;
const _SEEN_DID_KEY = 'daedalus-seen-dids';
// No stream opens before the ledger read completes, so a keepalive connect or
// heartbeat alarm cannot outrun boot. A failed read still opens the gate.
let _ledgerReady = false;

async function _loadSeenDids() {
  try {
    const stored = await chrome.storage.local.get([_SEEN_DID_KEY]);
    const saved = stored[_SEEN_DID_KEY];
    if (Array.isArray(saved)) {
      for (const did of saved) {
        if (typeof did === 'string' && !_seenDids.has(did)) {
          _seenDids.add(did);
          _seenDidOrder.push(did);
        }
      }
    }
  } catch (e) {
    console.warn('[Daedalus] Could not read the delivery ledger:', e.message);
  }
  _ledgerReady = true;
}

function _isDuplicateDelivery(did) {
  if (_seenDids.has(did)) return true;
  _seenDids.add(did);
  _seenDidOrder.push(did);
  if (_seenDidOrder.length > _SEEN_DID_MAX) {
    _seenDids.delete(_seenDidOrder.shift());
  }
  // Not awaited: the in-memory check already makes this delivery unique; the
  // write is for the next worker.
  chrome.storage.local.set({ [_SEEN_DID_KEY]: _seenDidOrder.slice() })
    .catch(() => {});
  return false;
}

function parseSSEChunk(text) {
  sseBuf += text;
  const lines = sseBuf.split('\n');
  sseBuf = lines.pop();
  for (const line of lines) {
    if (line.startsWith('event: ')) {
      sseEventType = line.slice(7).trim();
    } else if (line.startsWith('data: ')) {
      sseData = line.slice(6);
    } else if (line === '' && sseData) {
      if (sseEventType === 'command') {
        try {
          const cmd = JSON.parse(sseData);
          _stampReceipt(cmd);
          if (cmd._did && _isDuplicateDelivery(cmd._did)) {
            console.log('[Daedalus] Dedup skip did=' + cmd._did);
          } else {
            console.log('[Daedalus] Command:', cmd.id, cmd.type || 'eval');
            dispatchCommand(cmd);
          }
        } catch (e) {
          console.error('[Daedalus] Parse error:', e);
        }
      }
      sseEventType = '';
      sseData = '';
    } else if (line.startsWith(':')) {
      lastDataTime = Date.now();
    }
  }
}

async function startStream() {
  if (!_ledgerReady) return;
  if (!config.token) return;
  // Without a bridge URL the stream URL is relative and would resolve against
  // chrome-extension://, which the watchdog would retry forever.
  if (!config.serverUrl) return;
  // The storage listener re-enters once the token or server URL changes.
  if (_streamCredential() === _authRefusedFor) return;
  stopStream(); // also bumps streamGen
  const myGen = ++streamGen;

  sseBuf = '';
  sseEventType = '';
  sseData = '';
  lastDataTime = Date.now();

  watchdogTimer = setInterval(() => {
    if (myGen !== streamGen) return;
    if (Date.now() - lastDataTime > 30000) {
      console.warn('[Daedalus] Watchdog: no data in 30s, reconnecting');
      const delay = Math.min(
        _STREAM_RETRY_BASE_MS * 2 ** _streamFailures,
        _STREAM_RETRY_MAX_MS);
      _streamFailures++;
      setTimeout(() => { if (myGen === streamGen) startStream(); }, delay);
    }
  }, 5000);

  // The token is a header, not in the URL, which a proxy log would keep.
  const url = config.serverUrl + '/stream?tab=extension';
  const controller = new AbortController();
  sseAbort = controller;

  try {
    const resp = await fetch(url, {
      signal: controller.signal,
      headers: bridgeAuth(config.token, config.browserId),
    });
    if (!resp.ok || !resp.body) {
      console.error('[Daedalus] Stream failed:', resp.status);
      if (myGen === streamGen) {
        if (resp.status === 401 || resp.status === 400) {
          _authRefusedFor = _streamCredential();
          // Clears the watchdog; the bump silences this generation's reschedule.
          stopStream();
          console.error('[Daedalus] Stream auth refused; not retrying '
            + 'until the token or bridge URL changes');
          return;
        }
        sseAbort = null;
        const delay = Math.min(
          _STREAM_RETRY_BASE_MS * 2 ** _streamFailures,
          _STREAM_RETRY_MAX_MS);
        _streamFailures++;
        setTimeout(() => { if (myGen === streamGen) startStream(); }, delay);
      }
      return;
    }
    if (myGen === streamGen) {
      _streamFailures = 0;
      _authRefusedFor = null;
    }
    registerAllTabs();
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      lastDataTime = Date.now();
      parseSSEChunk(decoder.decode(value, { stream: true }));
    }
  } catch (e) {
    if (e.name !== 'AbortError') {
      console.error('[Daedalus] Stream error:', e);
      _streamFailures++;
    }
  }
  // Only the current generation reschedules, so SSE loops never stack. A clean
  // EOF lands here with the counter at zero, so its retry is the 1 s base.
  if (myGen === streamGen) {
    sseAbort = null;
    const delay = Math.min(
      _STREAM_RETRY_BASE_MS * 2 ** _streamFailures,
      _STREAM_RETRY_MAX_MS);
    setTimeout(() => { if (myGen === streamGen) startStream(); }, delay);
  }
}

function stopStream() {
  streamGen++;
  if (watchdogTimer) { clearInterval(watchdogTimer); watchdogTimer = null; }
  if (sseAbort) { sseAbort.abort(); sseAbort = null; }
}

// Incoming SSE bytes do not reset the worker's ~30s idle timer; a chrome API
// call does, so a cheap one runs every 20s to keep the worker warm. Globals
// reset when the worker is killed, so this is re-armed from boot and the alarm;
// the guard makes that idempotent.
function ensureKeepAlive() {
  if (keepaliveTimer) return;
  keepaliveTimer = setInterval(() => {
    chrome.runtime.getPlatformInfo(() => {});
  }, 20000);
}
