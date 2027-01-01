/* exported handleScreenshot */
/* global bridgeHeaders, postResult, _raceMainWorldEval, _serializer, _wakeTab */

// Chrome allows two captures a second, by its own clock.
const _CAPTURE_SPACING_MS = 1050;
const _CAPTURE_TIMEOUT_MS = 8000;
const _PAINT_TIMEOUT_MS = 1000;
let _capturedAt = [];

async function _paceCapture() {
  const due = _capturedAt[1] + _CAPTURE_SPACING_MS - Date.now();
  if (!(due > 0)) return;
  await new Promise((resolve) => setTimeout(
    resolve, Math.min(due, _CAPTURE_SPACING_MS)));
}

// A tab just brought forward shows its last frame until it paints.
async function _painted(tabId) {
  try {
    await _raceMainWorldEval(chrome.scripting.executeScript({
      target: { tabId },
      func: () => new Promise((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
      }),
    }), 'paint', _PAINT_TIMEOUT_MS);
  } catch (_) {}
}

function _captureWindow(windowId, options) {
  _capturedAt = [Date.now(), _capturedAt[0]];
  return _raceMainWorldEval(
    chrome.tabs.captureVisibleTab(windowId, options),
    'The capture of a window that may be minimized or hidden',
    _CAPTURE_TIMEOUT_MS);
}

async function handleScreenshot(cmd) {
  try {
    let chromeTabId = cmd.tabId;
    if (!chromeTabId || chromeTabId === 'extension') {
      const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!active) return postResult(cmd._execution, null, 'No active tab', 'extension');
      chromeTabId = active.id;
    }
    chromeTabId = typeof chromeTabId === 'number' ? chromeTabId : parseInt(chromeTabId);
    await _wakeTab(chromeTabId, cmd._execution);
    let tab;
    const fmt = cmd.format || 'png';
    // captureVisibleTab captures the window's ACTIVE tab, so the target is brought
    // forward and the previous tab restored. Serialized: interleaved captures would
    // restore each other's tab.
    const dataUrl = await _captureQueue(async () => {
      await _paceCapture();
      // Read in turn: an earlier capture may have had the tab in front.
      tab = await chrome.tabs.get(chromeTabId);
      const { state } = await chrome.windows.get(tab.windowId);
      if (state === 'minimized') {
        throw new Error('The window of this tab is minimized; restore it first');
      }
      let restore = null;
      if (!tab.active) {
        const [previous] = await chrome.tabs.query({
          active: true, windowId: tab.windowId,
        });
        if (previous && previous.id !== tab.id) restore = previous.id;
        await chrome.tabs.update(tab.id, { active: true });
      }
      try {
        if (!tab.active) await _painted(tab.id);
        return await _captureWindow(tab.windowId, {
          format: fmt,
          quality: cmd.quality || 80,
        });
      } finally {
        if (restore !== null) await chrome.tabs.update(restore, { active: true });
      }
    });
    const base64 = dataUrl.replace(/^data:image\/\w+;base64,/, '');
    const uploadResp = await fetch(cmd._execution.resultRoute.serverUrl + '/upload', {
      method: 'POST',
      headers: bridgeHeaders(cmd._execution.resultRoute.token),
      body: JSON.stringify({
        token: cmd._execution.resultRoute.token,
        id: cmd.id,
        data: base64,
        format: fmt,
      }),
    });
    let uploadResult = null;
    try {
      uploadResult = await uploadResp.json();
    } catch (_) {}
    // A rejected upload stored nothing; success would give `error: null` with no path.
    if (!uploadResp.ok) {
      const detail = (uploadResult && uploadResult.error)
        || 'HTTP ' + uploadResp.status;
      await postResult(
        cmd._execution, null, 'Screenshot upload failed: ' + detail,
        'extension');
      return;
    }
    await postResult(cmd._execution, {
      path: uploadResult && uploadResult.path,
      size: uploadResult && uploadResult.size,
      format: fmt, tabUrl: tab.url, tabTitle: tab.title,
    }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

// Captures activate the tab they photograph, so they cannot overlap.
const _captureQueue = _serializer();
