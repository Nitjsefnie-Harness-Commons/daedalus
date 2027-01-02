/* exported handleNetCapture */
/* exported handleNetCaptureStop, handleNetCaptureGet */
/* global cdpClaimAttachment, cdpForgetAttachment, postResult, _wakeTab */

// The claim holds the attachment while the capture runs; stop releases it.
const _netCaptures = {}; // tabId → { requests, maxRequests, dropped, claim }

// The buffer lives in the worker, so its size is a memory budget.
const NET_CAPTURE_DEFAULT = 1000;
const NET_CAPTURE_MAX = 20000;

// Session storage outlives the worker, so a capture that ended with it is told from none.
const _CAPTURE_LOST = 'The capture on this tab was lost when the extension'
  + ' worker restarted; start a new one';
const _captureKey = (tabId) => 'daedalus-net-capture-' + tabId;

async function _notCapturing(tabId, otherwise) {
  const key = _captureKey(tabId);
  const stored = await chrome.storage.session.get(key);
  return stored[key] ? _CAPTURE_LOST : otherwise;
}

function _forgetCapture(tabId) {
  delete _netCaptures[tabId];
  return chrome.storage.session.remove(_captureKey(tabId)).catch(() => {});
}

function _netCaptureLimit(value) {
  if (value === undefined || value === null || value === '') return NET_CAPTURE_DEFAULT;
  const limit = Number(value);
  if (!Number.isInteger(limit) || limit < 1) {
    throw new Error(`maxRequests must be an integer from 1 to ${NET_CAPTURE_MAX}`);
  }
  return Math.min(limit, NET_CAPTURE_MAX);
}

// Ended entry → the debugger session with its body. A redirect has none.
const _bodySessions = new WeakMap();

function _setResponse(entry, response) {
  entry.status = response.status;
  entry.statusText = response.statusText || '';
  entry.responseHeaders = response.headers || {};
  entry.mimeType = response.mimeType || '';
  entry.responseUrl = response.url || '';
}

function _setEnded(entry, encodedLength) {
  entry.done = true;
  entry.encodedLength = encodedLength || 0;
}

// A frame from another site has a debugger session of its own, and waits in it until its
// requests are captured.
async function _attachFrames(session, on) {
  // Frame sessions exist from Chrome 125 on.
  if (!(/Chrome\/(\d+)/.exec(navigator.userAgent)?.[1] >= 125)) return;
  await chrome.debugger.sendCommand(session, 'Target.setAutoAttach', {
    autoAttach: on, waitForDebuggerOnStart: on, flatten: true,
    filter: [{ type: 'iframe' }],
  });
}

function _frameAttached(session, capturing) {
  const setup = [];
  if (capturing) {
    setup.push(chrome.debugger.sendCommand(session, 'Network.enable', {}),
      _attachFrames(session, true));
  }
  // Without a capture too, after a worker restart: the frame waits.
  setup.push(chrome.debugger.sendCommand(session, 'Runtime.runIfWaitingForDebugger', {}));
  return Promise.allSettled(setup);
}

function _netEventHandler(source, method, params) {
  const tabId = source.tabId;
  const cap = _netCaptures[tabId];
  if (method === 'Target.attachedToTarget') {
    _frameAttached({ tabId, sessionId: params.sessionId }, cap);
    return;
  }
  if (!cap) return;
  // The hops of a redirect share one id. A frame's document starts in its parent's session.
  const current = () => cap.requests.findLast(r => r.requestId === params.requestId);

  if (method === 'Network.requestWillBeSent') {
    const hop = params.redirectResponse && current();
    if (hop) {
      _setResponse(hop, params.redirectResponse);
      _setEnded(hop, params.redirectResponse.encodedDataLength);
    }
    cap.requests.push({
      requestId: params.requestId,
      url: params.request.url,
      method: params.request.method,
      headers: params.request.headers,
      postData: params.request.postData || null,
      type: params.type || '',
      frameId: params.frameId || '',
      ts: params.wallTime || (params.timestamp ? params.timestamp * 1000 : Date.now()),
      initiator: params.initiator ? (params.initiator.url || params.initiator.type || '') : '',
    });
  } else if (method === 'Network.responseReceived') {
    const entry = current();
    if (entry) _setResponse(entry, params.response);
  } else if (method === 'Network.loadingFinished') {
    const entry = current();
    if (entry) {
      _setEnded(entry, params.encodedDataLength);
      _bodySessions.set(entry, source);
    }
  } else if (method === 'Network.loadingFailed') {
    const entry = current();
    if (entry) {
      _setEnded(entry);
      entry.error = params.errorText || params.blockedReason || 'failed';
    }
  }

  if (cap.requests.length > cap.maxRequests) {
    cap.requests.shift();
    cap.dropped++;
  }
}

function _matching(requests, filter) {
  if (!filter) return requests.slice();
  const pat = new RegExp(filter, 'i');
  return requests.filter(r => pat.test(r.url) || pat.test(r.type));
}

async function _fetchBodies(requests) {
  for (const entry of requests) {
    const session = _bodySessions.get(entry);
    if (!session || entry.body) continue;
    try {
      const resp = await chrome.debugger.sendCommand(
        session, 'Network.getResponseBody', { requestId: entry.requestId });
      entry.body = resp.body;
      entry.bodyBase64 = resp.base64Encoded || false;
    } catch (_) {}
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

    const running = _netCaptures[chromeTabId];
    if (running) {
      return postResult(cmd._execution, {
        already: true, tabId: chromeTabId, buffered: running.requests.length,
        maxRequests: running.maxRequests,
      }, null, 'extension');
    }

    await _wakeTab(chromeTabId, cmd._execution);

    // Published only after attach and Network.enable succeed: earlier, the next
    // call would answer `already: true` over an unattached tab, and a failed
    // Network.enable would leak it. The claim can only join a kept CDP session's.
    let claim = null;
    try {
      claim = cdpClaimAttachment(chromeTabId);
      await claim.ready;
      // A joined attachment still needs the domain enabled for this capture.
      await chrome.debugger.sendCommand({ tabId: chromeTabId }, 'Network.enable', {});
      await chrome.storage.session.set({ [_captureKey(chromeTabId)]: true });
      _netCaptures[chromeTabId] = { requests: [], maxRequests: limit, dropped: 0, claim };
      // Existing frames attach within this call.
      await _attachFrames({ tabId: chromeTabId }, true);
    } catch (e) {
      await _forgetCapture(chromeTabId);
      if (claim) await claim.release();
      return postResult(cmd._execution, null, e.message, 'extension');
    }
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
    if (!cap) {
      const reason = await _notCapturing(chromeTabId, 'not capturing');
      return postResult(cmd._execution, { stopped: false, reason }, null, 'extension');
    }

    // A bad filter throws here, with the capture still running.
    const requests = _matching(cap.requests, cmd.filter);
    if (cmd.bodies) await _fetchBodies(requests);
    await _forgetCapture(chromeTabId);
    // A kept CDP session on the same tab keeps the attachment, but not the frames'.
    await _attachFrames({ tabId: chromeTabId }, false).catch(() => {});
    if (cap.claim) await cap.claim.release();
    await postResult(cmd._execution, { stopped: true, tabId: chromeTabId, count: requests.length, dropped: cap.dropped, requests }, null, 'extension');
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
    if (!cap) {
      const error = await _notCapturing(chromeTabId, 'Not capturing on this tab');
      return postResult(cmd._execution, null, error, 'extension');
    }

    const requests = _matching(cap.requests, cmd.filter);
    if (cmd.bodies) await _fetchBodies(requests);

    await postResult(cmd._execution, { tabId: chromeTabId, count: requests.length, dropped: cap.dropped, requests }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

chrome.debugger.onEvent.addListener(_netEventHandler);

// One attachment serves capture and kept sessions, so the claim decides
// whether there is anything to give back.
chrome.tabs.onRemoved.addListener((tabId) => {
  _forgetCapture(tabId);
  cdpForgetAttachment(tabId, { detach: true });
});

// Chrome detached us (DevTools opened, target crashed): drop the capture so it
// stops answering `already: true`; there is nothing left to detach.
chrome.debugger.onDetach.addListener((source) => {
  if (source && source.tabId != null) {
    _forgetCapture(source.tabId);
    cdpForgetAttachment(source.tabId, { detach: false });
  }
});
