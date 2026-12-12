/* exported registerTab, registerAllTabs */
/* global config, configured, bridgeHeaders */

// fetch resolves normally for 401, 413 and 500, so error handling is centralised
// here. Returns the parsed answer, or null when refused or never arrived.
async function registryPost(path, payload) {
  try {
    const resp = await fetch(config.serverUrl + path, {
      method: 'POST',
      headers: bridgeHeaders(config.token),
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

chrome.tabs.onRemoved.addListener((tabId) => {
  if (configured()) {
    registryPost('/unregister', { token: config.token, tabId: String(tabId) });
    scheduleRegisterAllTabs();
  }
});

// Coalesces burst syncs: each is a full tab-list POST, and N opened tabs fire
// onCreated N times. The 30s heartbeat re-syncs, so a sync lost to worker
// shutdown self-corrects.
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
