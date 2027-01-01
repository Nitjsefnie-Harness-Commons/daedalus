/* exported registerTab, registerAllTabs, _watchTab, _tabUntil, _wakeTab */
/* global config, configured, bridgeHeaders, _browserPages, _raceMainWorldEval */

// fetch resolves normally for 401, 413 and 500, so error handling is centralised
// here. Returns the parsed answer, or null when refused or never arrived.
async function registryPost(path, payload) {
  try {
    const resp = await fetch(config.serverUrl + path, {
      method: 'POST',
      headers: bridgeHeaders(config.token, config.browserId),
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      let detail = '';
      try { detail = (await resp.text()).slice(0, 200); } catch (_) {}
      console.error(
        `[Daedalus] ${path} refused: HTTP ${resp.status} ${detail}`);
      return null;
    }
    try { return await resp.json(); } catch (_) { return {}; }
  } catch (e) {
    console.error(`[Daedalus] ${path} failed:`, (e && e.message) || e);
    return null;
  }
}

async function registerTab(chromeTabId) {
  if (!configured()) return;
  let tab;
  try {
    tab = await chrome.tabs.get(chromeTabId);
  } catch (_) {
    return;  // the tab went away between the event and this call
  }
  const answer = await registryPost('/register', {
    token: config.token,
    tabId: String(chromeTabId),
    url: tab.url || '',
    title: tab.title || '',
  });
  // /register is update-only: `updated: false` means the server has no such
  // tab, and a full sync supplies it.
  if (answer && answer.updated === false) scheduleRegisterAllTabs();
}

const _registerTimers = new Map();
function scheduleRegisterTab(chromeTabId) {
  if (_registerTimers.has(chromeTabId)) return;
  _registerTimers.set(chromeTabId, setTimeout(() => {
    _registerTimers.delete(chromeTabId);
    registerTab(chromeTabId);
  }, 250));
}

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (configured() && (changeInfo.url || changeInfo.title)) {
    scheduleRegisterTab(tabId);
  }
});

chrome.tabs.onCreated.addListener((tab) => {
  if (configured() && tab.id) scheduleRegisterAllTabs();
});

function unregisterTab(tabId) {
  if (configured()) {
    // Immediate removal + full sync to ensure clean state
    registryPost('/unregister', { token: config.token, tabId: String(tabId) });
    scheduleRegisterAllTabs();
  }
}

chrome.tabs.onRemoved.addListener((tabId) => unregisterTab(tabId));

// A Chrome may give a tab it discards a new id.
chrome.tabs.onReplaced.addListener((_added, removed) => unregisterTab(removed));

// Calls `onUpdate` with each change of the tab, until the returned function is called.
function _watchTab(tabId, onUpdate) {
  const listener = (id, change, tab) => {
    if (id === tabId) onUpdate(tab, change);
  };
  chrome.tabs.onUpdated.addListener(listener);
  return () => chrome.tabs.onUpdated.removeListener(listener);
}

// Answers false when no change shows the tab `ready` within the bound.
async function _tabUntil(tabId, ready, limitMs) {
  let stop;
  const reached = new Promise((resolve) => {
    stop = _watchTab(tabId, (tab) => { if (ready(tab)) resolve(true); });
  });
  try {
    return await _raceMainWorldEval(reached, 'tab change', limitMs);
  } catch (_) {
    return false;
  } finally {
    stop();
  }
}

const _WAKE_TIMEOUT_MS = 5000;

// A tab Chrome discarded to save memory has no page until it is loaded again. One still
// loading at the bound is left to the command, which reports what it meets.
async function _wakeTab(tabId, execution) {
  const { discarded, url, pendingUrl } = await chrome.tabs.get(tabId);
  if (/^(chrome|chrome-untrusted|devtools|edge|brave|opera|vivaldi):/.test(url || pendingUrl)) {
    _browserPages.set(execution, url || pendingUrl);
  }
  if (!discarded) return;
  await chrome.tabs.reload(tabId);
  await _tabUntil(tabId, (tab) => tab.status === 'complete', _WAKE_TIMEOUT_MS);
}

// ─── Register all tabs ───

// Coalesce burst syncs. Opening N tabs fires onCreated N times, and each sync
// is a chrome.tabs.query plus a POST carrying the ENTIRE tab list: a
// 10-url open_tabs would otherwise make 10 full-registry uploads racing the
// result POST on the same service-worker event loop. The 30s heartbeat
// re-syncs anyway, so losing a coalesced trailing sync to a worker shutdown
// is self-correcting.
let _syncTimer = null;
function scheduleRegisterAllTabs() {
  if (_syncTimer) return;
  _syncTimer = setTimeout(() => {
    _syncTimer = null;
    registerAllTabs();
  }, 250);
}

function registerAllTabs() {
  if (!configured()) return;
  chrome.tabs.query({}, (tabs) => {
    const tabList = tabs
      .filter(t => t.id)
      .map(t => ({
        tabId: String(t.id), url: t.url || '', title: t.title || '',
      }));
    // Replaces the whole server registry, dropping ghost tabs.
    registryPost('/sync-tabs', { token: config.token, tabs: tabList });
  });
}
