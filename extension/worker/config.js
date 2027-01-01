/* exported config, loadConfig, configured, _executionContext, postResult, _browserPages */
/* global DEFAULT_SERVER, _loadSeenDids, stopStream, startStream */
/* global bridgeHeaders, _timingFor, _stamp */

let config = { token: '', serverUrl: DEFAULT_SERVER, browserId: '' };

// Memoized so boot and the heartbeat alarm cannot race to auto-generate two tokens. The
// memo is never cleared on success: onChanged updates config in place, and a token
// CLEARED to '' means "not configured" and must not be regenerated into a new
// browser-control credential behind the operator.
let _configPromise = null;

function loadConfig() {
  if (!_configPromise) {
    _configPromise = _loadConfigOnce();
    // Drop the memo on rejection so a later caller retries.
    _configPromise.catch(() => { _configPromise = null; });
  }
  return _configPromise;
}

async function _loadConfigOnce() {
  const stored = await chrome.storage.local.get([
    'daedalus-token', 'daedalus-server', 'daedalus-browser',
  ]);
  config.token = stored['daedalus-token'] || '';
  config.serverUrl = stored['daedalus-server'] || DEFAULT_SERVER;
  if (!config.serverUrl) {
    console.warn('[Daedalus] No server URL configured — open the extension '
      + 'options and set the bridge URL. Nothing will connect until then.');
  }
  // The bridge serves one browser per token and tells two apart by this.
  config.browserId = stored['daedalus-browser'];
  if (!config.browserId) {
    config.browserId = crypto.randomUUID();
    await chrome.storage.local.set({ 'daedalus-browser': config.browserId });
  }
  // Before any stream delivers a command, so a restarted worker knows what was already spent.
  await _loadSeenDids();
  if (!config.token) {
    config.token = crypto.randomUUID();
    await chrome.storage.local.set({ 'daedalus-token': config.token });
    // The token is a reusable browser-control credential: keep it out of the log.
    console.log('[Daedalus] Generated a token; read it in the extension '
      + 'options page.');
  }
  return config;
}

chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== 'local') return;
  // Reconnect only for these two keys: other writes (GM.setValue, hotfixes) would
  // drop in-flight commands.
  let reconnect = false;
  if (changes['daedalus-token']) {
    config.token = changes['daedalus-token'].newValue || '';
    reconnect = true;
  }
  if (changes['daedalus-server']) {
    config.serverUrl = changes['daedalus-server'].newValue || DEFAULT_SERVER;
    reconnect = true;
  }
  if (reconnect) {
    stopStream();
    if (config.token) startStream();
  }
});

function _executionContext(cmd) {
  const execution = {
    id: cmd.id,
    deliveryId: typeof cmd._did === 'string' ? cmd._did : '',
    resultRoute: Object.freeze({
      token: config.token,
      serverUrl: config.serverUrl,
    }),
  };
  const timing = _timingFor(cmd);
  if (timing) execution.timing = timing;
  return Object.freeze(execution);
}

// By execution, the address of a tab closed to extensions.
const _browserPages = new WeakMap();

async function postResult(execution, result, error, tabId, extra = {}) {
  if (error && _browserPages.has(execution)) {
    error = `The tab shows ${_browserPages.get(execution)}, a page of the browser itself,`
      + ` which Chrome closes to extensions: ${error}`;
  }
  const payload = {
    token: execution.resultRoute.token,
    tabId: tabId || 'extension',
    id: execution.id,
    error: error || null,
    ts: Date.now(),
    result,
    world: extra.world || 'extension',
    ...extra,
  };
  if (execution.deliveryId) payload._did = execution.deliveryId;
  if (execution.timing) {
    payload._timing = { ...execution.timing };
    _stamp(payload._timing, 'sw_post');
  }
  // The command already ran, so retry transient failures rather than make the caller time out.
  const body = JSON.stringify(payload);
  let lastStatus = 0;
  for (let attempt = 0; attempt < 3; attempt++) {
    let resp = null;
    try {
      resp = await fetch(execution.resultRoute.serverUrl + '/result', {
        method: 'POST',
        headers: bridgeHeaders(execution.resultRoute.token),
        body,
      });
    } catch (e) {
      lastStatus = 0;
      if (attempt === 2) console.error('[Daedalus] Result POST failed:', e);
    }
    if (resp) {
      if (resp.ok) return;
      lastStatus = resp.status;
      if (resp.status === 413 || resp.status === 400) {
        await _postRefusal(execution, payload, body, resp);
        return;
      }
      // Other 4xx are credential or routing problems no retry fixes.
      if (resp.status < 500) {
        console.error('[Daedalus] Result POST for command ' + execution.id
          + (execution.deliveryId
            ? ' (delivery ' + execution.deliveryId + ')'
            : '')
          + ' refused: HTTP ' + resp.status);
        return;
      }
    }
    await new Promise(r => setTimeout(r, 300 * (attempt + 1)));
  }
  // lastStatus is 0 after a network error, which already logged itself.
  if (lastStatus) {
    console.error('[Daedalus] Result POST for command ' + execution.id
      + ' gave up after 3 attempts: HTTP ' + lastStatus);
  }
}

// The bridge refused what the result holds, so the caller gets a small terminal error
// instead of timing out. One POST, never retried or recursive.
async function _postRefusal(execution, refused, body, resp) {
  let error;
  if (resp.status === 413) {
    error = {
      message: 'result too large',
      size: new TextEncoder().encode(body).length,
    };
  } else {
    const answer = await resp.json().catch(() => null);
    error = {
      message: 'the bridge refused the result: '
        + (answer?.error || 'HTTP ' + resp.status),
    };
  }
  const substitute = { ...refused, result: null, ts: Date.now(), error };
  try {
    const resp = await fetch(execution.resultRoute.serverUrl + '/result', {
      method: 'POST',
      headers: bridgeHeaders(execution.resultRoute.token),
      body: JSON.stringify(substitute),
    });
    if (!resp.ok) {
      console.error('[Daedalus] Substitute result POST for command '
        + execution.id + ' refused: HTTP ' + resp.status);
    }
  } catch (e) {
    console.error('[Daedalus] Substitute result POST failed:', e);
  }
}

// The token is always generated; the URL is not. Checking only the token would make an
// unconfigured install issue a relative request per tab event.
function configured() {
  return Boolean(config.token && config.serverUrl);
}
