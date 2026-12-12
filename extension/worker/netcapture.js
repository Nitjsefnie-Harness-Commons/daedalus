/* exported handleNetCapture */
/* exported handleNetCaptureStop, handleNetCaptureGet */
/* global cdpClaimAttachment, cdpForgetAttachment, postResult */

// Network capture (CDP).

// The claim holds the attachment while the capture runs; stop releases it.
const _netCaptures = {}; // tabId → { requests, maxRequests, claim }

// The buffer lives in the service worker, so its size is a memory budget. The
// limit is validated: -1 would evict the only event on arrival, 1e9 would
// buffer everything.
const NET_CAPTURE_DEFAULT = 1000;
const NET_CAPTURE_MAX = 20000;

function _netCaptureLimit(value) {
  if (value === undefined || value === null || value === '') return NET_CAPTURE_DEFAULT;
  const limit = Number(value);
  if (!Number.isInteger(limit) || limit < 1) {
    throw new Error(`maxRequests must be an integer from 1 to ${NET_CAPTURE_MAX}`);
  }
  return Math.min(limit, NET_CAPTURE_MAX);
}

function _netEventHandler(source, method, params) {
  const tabId = source.tabId;
  const cap = _netCaptures[tabId];
  if (!cap) return;

  if (method === 'Network.requestWillBeSent') {
    const entry = {
      requestId: params.requestId,
      url: params.request.url,
      method: params.request.method,
      headers: params.request.headers,
      postData: params.request.postData || null,
      type: params.type || '',
      frameId: params.frameId || '',
      ts: params.wallTime || (params.timestamp ? params.timestamp * 1000 : Date.now()),
      initiator: params.initiator ? (params.initiator.url || params.initiator.type || '') : '',
    };
    cap.requests.push(entry);
  } else if (method === 'Network.responseReceived') {
    const entry = cap.requests.find(r => r.requestId === params.requestId);
    if (entry) {
      entry.status = params.response.status;
      entry.statusText = params.response.statusText || '';
      entry.responseHeaders = params.response.headers || {};
      entry.mimeType = params.response.mimeType || '';
      entry.responseUrl = params.response.url || '';
    }
  } else if (method === 'Network.loadingFinished') {
    const entry = cap.requests.find(r => r.requestId === params.requestId);
    if (entry) {
      entry.done = true;
      entry.encodedLength = params.encodedDataLength || 0;
    }
  }

  if (cap.requests.length > cap.maxRequests) {
    cap.requests.shift();
  }
}

async function handleNetCapture(cmd) {
  try {
    let chromeTabId = cmd.tabId;
    if (!chromeTabId) {
      const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!active) return postResult(cmd._execution, null, 'No active tab', 'extension');
      chromeTabId = active.id;
    }
    chromeTabId = typeof chromeTabId === 'number' ? chromeTabId : parseInt(chromeTabId);
    // Validated before attaching a debugger; a bad limit throws to the catch.
    const limit = _netCaptureLimit(cmd.maxRequests);

    if (_netCaptures[chromeTabId]) {
      return postResult(cmd._execution, { already: true, tabId: chromeTabId, buffered: _netCaptures[chromeTabId].requests.length }, null, 'extension');
    }

    // Published only after attach and Network.enable succeed; otherwise the
    // next call answers `already: true` over an unattached tab, and a failed
    // Network.enable leaks the attachment. The claim can only join a kept CDP
    // session's.
    let claim = null;
    try {
      claim = cdpClaimAttachment(chromeTabId);
      await claim.ready;
      // A joined attachment still needs the domain enabled for this capture.
      await chrome.debugger.sendCommand({ tabId: chromeTabId }, 'Network.enable', {});
    } catch (e) {
      if (claim) await claim.release();
      return postResult(cmd._execution, null, e.message, 'extension');
    }
    _netCaptures[chromeTabId] = {
      requests: [], maxRequests: limit, claim,
    };
    await postResult(cmd._execution, { capturing: true, tabId: chromeTabId }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleNetCaptureStop(cmd) {
  try {
    let chromeTabId = cmd.tabId;
    if (!chromeTabId) {
      const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!active) return postResult(cmd._execution, null, 'No active tab', 'extension');
      chromeTabId = active.id;
    }
    chromeTabId = typeof chromeTabId === 'number' ? chromeTabId : parseInt(chromeTabId);

    const cap = _netCaptures[chromeTabId];
    if (!cap) return postResult(cmd._execution, { stopped: false, reason: 'not capturing' }, null, 'extension');

    if (cmd.bodies) {
      for (const entry of cap.requests) {
        if (entry.done && !entry.body) {
          try {
            const resp = await chrome.debugger.sendCommand({ tabId: chromeTabId }, 'Network.getResponseBody', { requestId: entry.requestId });
            entry.body = resp.body;
            entry.bodyBase64 = resp.base64Encoded || false;
          } catch (_) {}
        }
      }
    }

    const requests = cap.requests.slice();
    delete _netCaptures[chromeTabId];
    // A kept CDP session on the same tab keeps the attachment.
    if (cap.claim) await cap.claim.release();
    await postResult(cmd._execution, { stopped: true, tabId: chromeTabId, count: requests.length, requests }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleNetCaptureGet(cmd) {
  try {
    let chromeTabId = cmd.tabId;
    if (!chromeTabId) {
      const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!active) return postResult(cmd._execution, null, 'No active tab', 'extension');
      chromeTabId = active.id;
    }
    chromeTabId = typeof chromeTabId === 'number' ? chromeTabId : parseInt(chromeTabId);

    const cap = _netCaptures[chromeTabId];
    if (!cap) return postResult(cmd._execution, null, 'Not capturing on this tab', 'extension');

    let requests = cap.requests;
    if (cmd.filter) {
      const pat = new RegExp(cmd.filter, 'i');
      requests = requests.filter(r => pat.test(r.url) || pat.test(r.type));
    }

    if (cmd.bodies) {
      for (const entry of requests) {
        if (entry.done && !entry.body) {
          try {
            const resp = await chrome.debugger.sendCommand({ tabId: chromeTabId }, 'Network.getResponseBody', { requestId: entry.requestId });
            entry.body = resp.body;
            entry.bodyBase64 = resp.base64Encoded || false;
          } catch (_) {}
        }
      }
    }

    await postResult(cmd._execution, { tabId: chromeTabId, count: requests.length, requests }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

chrome.debugger.onEvent.addListener(_netEventHandler);

// One attachment serves capture and kept sessions, so the claim decides
// whether there is anything to give back.
chrome.tabs.onRemoved.addListener((tabId) => {
  delete _netCaptures[tabId];
  cdpForgetAttachment(tabId, { detach: true });
});

// Chrome detached us (DevTools opened, target crashed): drop the capture so it
// stops answering `already: true`; there is nothing left to detach.
chrome.debugger.onDetach.addListener((source) => {
  if (source && source.tabId != null) {
    delete _netCaptures[source.tabId];
    cdpForgetAttachment(source.tabId, { detach: false });
  }
});
