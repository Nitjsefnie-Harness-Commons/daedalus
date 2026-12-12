/* exported handleScreenshot */
/* global bridgeHeaders, postResult, _serializer */

async function handleScreenshot(cmd) {
  try {
    let chromeTabId = cmd.tabId;
    if (!chromeTabId || chromeTabId === 'extension') {
      const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!active) return postResult(cmd._execution, null, 'No active tab', 'extension');
      chromeTabId = active.id;
    }
    const tab = await chrome.tabs.get(typeof chromeTabId === 'number' ? chromeTabId : parseInt(chromeTabId));
    const fmt = cmd.format || 'png';
    // captureVisibleTab captures the window's ACTIVE tab, so the target is brought
    // forward and the previous tab restored. Serialized: interleaved captures would
    // restore each other's tab.
    const dataUrl = await _captureQueue(async () => {
      let restore = null;
      if (!tab.active) {
        const [previous] = await chrome.tabs.query({
          active: true, windowId: tab.windowId,
        });
        if (previous && previous.id !== tab.id) restore = previous.id;
        await chrome.tabs.update(tab.id, { active: true });
      }
      try {
        return await chrome.tabs.captureVisibleTab(tab.windowId, {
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
    // A rejected upload stored nothing; reporting success would give `error: null` with no path.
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
