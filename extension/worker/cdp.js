/* exported handleCdp, _cdpError */
/* exported _releaseCdpObjects, _cdpSettle */
/* global cdpClaimAttachment, postResult, _executeMainWorldEval, _wakeTab */

async function handleCdp(cmd) {
  if (!cmd.method) return postResult(
    cmd._execution, null, 'Missing CDP method', 'extension');
  try {
    let chromeTabId = cmd.tabId;
    if (!chromeTabId || chromeTabId === 'extension') {
      const [active] = await chrome.tabs.query(
        { active: true, currentWindow: true });
      if (!active) return postResult(
        cmd._execution, null, 'No active tab', 'extension');
      chromeTabId = active.id;
    }
    chromeTabId = typeof chromeTabId === 'number'
      ? chromeTabId : parseInt(chromeTabId);

    await _wakeTab(chromeTabId, cmd._execution);

    // An existing attachment is joined, not attached over, and only this call's share is
    // released. A kept session is the caller's to keep, until `release_session` ends it.
    if (cmd.keep_session && cmd.release_session) return postResult(
      cmd._execution, null,
      'keep_session and release_session exclude each other', 'extension');
    let keep;
    if (cmd.keep_session) keep = true;
    if (cmd.release_session) keep = false;
    const claim = cdpClaimAttachment(chromeTabId, { keep });
    try {
      await claim.ready;
    } catch (e) {
      await postResult(cmd._execution, null, e.message, 'extension');
      return;
    }
    try {
      const result = await chrome.debugger.sendCommand(
        { tabId: chromeTabId }, cmd.method, cmd.params || {});
      await postResult(cmd._execution, result, null, 'extension');
    } finally {
      await claim.release();
    }
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

function _cdpError(response) {
  const exception = response.exceptionDetails?.exception;
  return exception?.description || String(exception?.value ?? '')
    || response.exceptionDetails?.text || null;
}

const _CDP_PROMISE_TIMEOUT_MS = 10000;
const _CDP_SAMPLE_MS = 100;

function _cdpNow() {
  return Date.now();
}

// A blocked page never answers.
function _releaseCdpObjects(chromeTabId, ...values) {
  const objectIds = new Set();
  for (const value of values) {
    const ids = [
      value?.objectId,
      value?.result?.objectId,
      value?.exceptionDetails?.exception?.objectId,
    ];
    for (const objectId of ids) {
      if (objectId) objectIds.add(objectId);
    }
  }
  for (const objectId of objectIds) {
    chrome.debugger.sendCommand(
      { tabId: chromeTabId }, 'Runtime.releaseObject', { objectId })
      .catch(() => {});
  }
}

// The timeout counts serviced time only: each sample adds at most 2x _CDP_SAMPLE_MS, so a
// starved worker is not charged for time it never ran.
function _raceCdpSettlement(work, what, onLateResponse) {
  let sampledAtMs = _cdpNow();
  let accruedMs = 0;
  let timedOut = false;
  let samplerId;
  const guard = new Promise((_resolve, reject) => {
    const sample = () => {
      const nowMs = _cdpNow();
      accruedMs += Math.min(nowMs - sampledAtMs, 2 * _CDP_SAMPLE_MS);
      sampledAtMs = nowMs;
      if (accruedMs >= _CDP_PROMISE_TIMEOUT_MS) {
        timedOut = true;
        reject(new Error(
          `${what} timed out after ${_CDP_PROMISE_TIMEOUT_MS} ms`));
        return;
      }
      samplerId = setTimeout(sample, _CDP_SAMPLE_MS);
    };
    samplerId = setTimeout(sample, _CDP_SAMPLE_MS);
  });
  work.then((lateResponse) => {
    if (timedOut) onLateResponse(lateResponse);
  }, () => {});
  return Promise.race([work, guard]).finally(() => clearTimeout(samplerId));
}

// Reads the value and releases every returned handle. This covers the CDP transport only:
// submitted source may already have routed its value through page-controlled machinery.
async function _cdpSettle(chromeTabId, remote) {
  if (!remote?.objectId) {
    const { r, note } = remote?.unserializableValue
      ? _executeMainWorldEval(null, false, false, remote.type === 'bigint'
        ? BigInt(remote.unserializableValue.slice(0, -1))
        : Number(remote.unserializableValue))
      : { r: remote?.value };
    return { value: r, error: null, note };
  }
  const isPromise = remote.subtype === 'promise';
  const settle = isPromise
    ? ['Runtime.awaitPromise', { promiseObjectId: remote.objectId }]
    : ['Runtime.callFunctionOn',
      { objectId: remote.objectId, returnByValue: true,
        functionDeclaration:
          'function () { "use strict"; return (' + _executeMainWorldEval
            + ')(null, false, false, this); }' }];
  let response;
  const responsePromise = chrome.debugger.sendCommand(
    { tabId: chromeTabId }, ...settle);
  try {
    response = await _raceCdpSettlement(
      responsePromise,
      isPromise ? 'promise settlement' : 'value read',
      (lateResponse) => { _releaseCdpObjects(chromeTabId, lateResponse); });
    const error = _cdpError(response);
    if (isPromise && !error) return await _cdpSettle(chromeTabId, response.result);
    const { r, note } = response.result?.value || {};
    return { value: r, error, note };
  } finally {
    _releaseCdpObjects(chromeTabId, remote, response);
  }
}
