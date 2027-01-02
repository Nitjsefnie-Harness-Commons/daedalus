/* exported handleCloseTab, handleOpenTab, handleOpenTabs, handleFocusTab */
/* exported handleNavigate, handleReload, handleInjectCss, handleRemoveCss */
/* exported handleExtReload, handleFetchTimings */
/* global VERSION, _fetchTimings, _hasNativeToBase64, postResult */
/* global _raceMainWorldEval, _wakeTab */

// Under the 10 s the callers wait.
const _CLOSE_TIMEOUT_MS = 5000;
const _NAVIGATE_TIMEOUT_MS = 8000;

async function handleCloseTab(cmd) {
  if (cmd.tabIds !== undefined && cmd.tabIds !== null
      && !Array.isArray(cmd.tabIds)) {
    return postResult(
      cmd._execution, null, 'tabIds must be an array', 'extension');
  }
  if (!cmd.tabId && !cmd.tabIds) return postResult(cmd._execution, null, 'Missing tabId or tabIds', 'extension');
  let ids = cmd.tabIds || [cmd.tabId];
  ids = ids.map(id => typeof id === 'number' ? id : parseInt(id));
  const closed = [];
  const errors = [];
  // All at once, so that several dialogs share one bound.
  const settled = await Promise.allSettled(ids.map((id) => _raceMainWorldEval(
    chrome.tabs.remove(id), 'the close', _CLOSE_TIMEOUT_MS)));
  settled.forEach(({ status, reason }, i) => {
    if (status === 'fulfilled') {
      closed.push(ids[i]);
    } else {
      errors.push({ id: ids[i], error: reason.unanswered
        ? 'the tab is still open; its page likely asks "Leave site?"'
          + ' in a dialog that holds it'
        : reason.message });
    }
  });
  await postResult(cmd._execution, { closed, errors }, null, 'extension');
}

async function handleFetchTimings(cmd) {
  const timings = _fetchTimings.slice();
  if (cmd.reset) _fetchTimings.length = 0;
  await postResult(cmd._execution, { timings, hasNativeToBase64: _hasNativeToBase64, count: timings.length }, null, 'extension');
}

async function handleExtReload(cmd) {
  // Reload kills the service worker, so the result is posted first and the
  // delay lets that POST complete.
  await postResult(cmd._execution, { reloading: true, version: VERSION }, null, 'extension');
  setTimeout(() => chrome.runtime.reload(), 500);
}

// Chrome takes an address without a scheme for a page of the extension, and the host
// of `localhost:3000` for a scheme.
function _requireScheme(url) {
  if (!/^\s*[a-z][a-z\d+.-]*:(?!\d)/i.test(url)) {
    throw new Error(`The address "${url}" has no scheme such as https:`);
  }
}

async function handleOpenTab(cmd) {
  try {
    if (!cmd.url) return postResult(cmd._execution, null, 'Missing url', 'extension');
    _requireScheme(cmd.url);
    const opts = { url: cmd.url };
    if (cmd.active !== undefined) opts.active = cmd.active;
    if (cmd.pinned) opts.pinned = true;
    if (cmd.windowId) opts.windowId = typeof cmd.windowId === 'number' ? cmd.windowId : parseInt(cmd.windowId);
    const t0 = Date.now();
    const tab = await chrome.tabs.create(opts);
    const create_ms = Date.now() - t0;
    await postResult(cmd._execution, { tabId: tab.id, url: tab.pendingUrl || tab.url, windowId: tab.windowId, create_ms }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleOpenTabs(cmd) {
  try {
    const urls = Array.isArray(cmd.urls) ? cmd.urls : [];
    if (urls.length === 0) return postResult(cmd._execution, null, 'Missing urls', 'extension');
    // Before any tab opens, so that a corrected call opens none twice.
    urls.forEach(_requireScheme);
    const baseOpts = {};
    if (cmd.active !== undefined) baseOpts.active = cmd.active;
    if (cmd.pinned) baseOpts.pinned = true;
    if (cmd.windowId) baseOpts.windowId = typeof cmd.windowId === 'number' ? cmd.windowId : parseInt(cmd.windowId);
    // Every create is dispatched before awaiting any: each resolves in ~150ms,
    // so serial awaits staggered a 6-tab call over ~1s. The IPCs stay ordered,
    // so tab order follows `urls`.
    const t0 = Date.now();
    const settled = await Promise.allSettled(
      urls.map(url => chrome.tabs.create({ ...baseOpts, url }))
    );
    // create_ms is the create phase alone; roundtrip_ms - create_ms is the rest
    // (queue, SSE, registry traffic, the result POST).
    const create_ms = Date.now() - t0;
    const opened = [];
    const errors = [];
    settled.forEach((r, i) => {
      if (r.status === 'fulfilled') {
        const { id, pendingUrl, url, windowId } = r.value;
        opened.push({ tabId: id, url: pendingUrl || url, windowId });
      } else {
        errors.push({ url: urls[i], error: r.reason?.message || String(r.reason) });
      }
    });
    // No per-tab registerTab: onCreated already schedules a full registry sync.
    await postResult(cmd._execution, { opened, errors, create_ms }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleFocusTab(cmd) {
  try {
    if (!cmd.tabId) return postResult(cmd._execution, null, 'Missing tabId', 'extension');
    const tabId = typeof cmd.tabId === 'number' ? cmd.tabId : parseInt(cmd.tabId);
    const tab = await chrome.tabs.update(tabId, { active: true });
    await chrome.windows.update(tab.windowId, { focused: true });
    await postResult(cmd._execution, { tabId: tab.id, windowId: tab.windowId }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

// Answers the `url` of the page that `start` asks for once it has replaced the old one,
// or `pending` at the bound. Throws Chrome's reason for no page.
async function _nextPage(tabId, start) {
  const nav = chrome.webNavigation;
  let begun = false;
  let settle;
  const seen = new Promise((resolve) => { settle = resolve; });
  const inTab = (heed) => (details) => {
    if (details.tabId === tabId && details.frameId === 0) heed(details);
  };
  const listeners = [
    // Starting a page aborts one still on its way.
    [nav.onBeforeNavigate, inTab(() => { begun = true; })],
    [nav.onErrorOccurred, inTab((details) => { if (begun) settle(details); })],
    [nav.onCommitted, inTab(settle)],
    // A change of the fragment alone keeps the page.
    [nav.onReferenceFragmentUpdated, inTab(settle)],
  ];
  for (const [event, listener] of listeners) event.addListener(listener);
  let page;
  try {
    await start();
    page = await _raceMainWorldEval(seen, 'navigation', _NAVIGATE_TIMEOUT_MS)
      .catch(() => null);
  } finally {
    for (const [event, listener] of listeners) event.removeListener(listener);
  }
  if (!page) return { pending: true };
  if (!page.error) return { url: page.url };
  throw new Error(`${page.url} could not be loaded: ${page.error}`
    + (page.error === 'net::ERR_ABORTED'
      ? ' (the address gave no page, such as a download, or the load was stopped)'
      : ''));
}

async function handleNavigate(cmd) {
  try {
    if (!cmd.url) return postResult(cmd._execution, null, 'Missing url', 'extension');
    _requireScheme(cmd.url);
    let tabId = cmd.tabId;
    if (!tabId) {
      const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!active) return postResult(cmd._execution, null, 'No active tab', 'extension');
      tabId = active.id;
    }
    tabId = typeof tabId === 'number' ? tabId : parseInt(tabId);
    const page = await _nextPage(
      tabId, () => chrome.tabs.update(tabId, { url: cmd.url }));
    await postResult(
      cmd._execution, { tabId, url: cmd.url, ...page }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleReload(cmd) {
  try {
    let tabId = cmd.tabId;
    if (!tabId) {
      const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!active) return postResult(cmd._execution, null, 'No active tab', 'extension');
      tabId = active.id;
    }
    tabId = typeof tabId === 'number' ? tabId : parseInt(tabId);
    const bypassCache = !!cmd.bypassCache;
    const page = await _nextPage(
      tabId, () => chrome.tabs.reload(tabId, { bypassCache }));
    await postResult(
      cmd._execution, { tabId, bypassCache, ...page }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleInjectCss(cmd) {
  try {
    if (!cmd.css) return postResult(cmd._execution, null, 'Missing css', 'extension');
    let tabId = cmd.tabId;
    if (!tabId) {
      const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!active) return postResult(cmd._execution, null, 'No active tab', 'extension');
      tabId = active.id;
    }
    tabId = typeof tabId === 'number' ? tabId : parseInt(tabId);
    await _wakeTab(tabId, cmd._execution);
    await chrome.scripting.insertCSS({
      target: { tabId, allFrames: !!cmd.allFrames },
      css: cmd.css,
    });
    await postResult(cmd._execution, { tabId, injected: cmd.css.length }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleRemoveCss(cmd) {
  try {
    if (!cmd.css) return postResult(cmd._execution, null, 'Missing css', 'extension');
    let tabId = cmd.tabId;
    if (!tabId) {
      const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!active) return postResult(cmd._execution, null, 'No active tab', 'extension');
      tabId = active.id;
    }
    tabId = typeof tabId === 'number' ? tabId : parseInt(tabId);
    await _wakeTab(tabId, cmd._execution);
    await chrome.scripting.removeCSS({
      target: { tabId, allFrames: !!cmd.allFrames },
      css: cmd.css,
    });
    await postResult(cmd._execution, { tabId,
      note: 'Chrome does not say whether injected CSS matched this text' }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}
