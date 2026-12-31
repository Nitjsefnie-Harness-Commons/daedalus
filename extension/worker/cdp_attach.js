/* exported cdpClaimAttachment, cdpForgetAttachment */

// Chrome allows one debugger per tab; a second `attach` is refused with `Another
// debugger is already attached`. The claim record and `ready` are written
// synchronously, so a same-turn second caller joins the first's `ready`, and a refused
// attach fails every joiner with the one error.
const _cdpClaims = new Map();

// A tab stays held until the detach PROMISE settles, so a claim in that window chains
// behind it rather than being refused.
const _cdpDetaching = new Map();

function cdpClaimAttachment(tabId, { keep } = {}) {
  const held = _cdpClaims.get(tabId);
  if (held) {
    held.refs += 1;
    // Absent leaves a kept session kept; only an explicit false ends it.
    if (keep !== undefined) held.keep = keep;
    return _cdpClaimHandle(held);
  }
  const entry = {
    tabId, refs: 1, keep: keep === true, ready: null, live: false,
  };
  entry.ready = _cdpAttach(tabId);
  // Registered before the caller can await, so `live` is set before any release. A refused
  // attach drops the record so the next command can retry.
  entry.ready.then(
    () => { entry.live = true; },
    () => {
      if (_cdpClaims.get(tabId) === entry) _cdpClaims.delete(tabId);
    });
  _cdpClaims.set(tabId, entry);
  return _cdpClaimHandle(entry);
}

// Each joiner owns one share, counted per HANDLE. This guard is defence in depth against a
// double release (no shipped call site does one); the entry guard in `_cdpRelease` carries
// the property.
function _cdpClaimHandle(entry) {
  let released = false;
  return {
    ready: entry.ready,
    release() {
      if (released) return null;
      released = true;
      return _cdpRelease(entry);
    },
  };
}

// An attachment outlives the worker that made it. No claim is held here, so an attached tab is
// either an earlier worker's, which our detach ends, or another program's, which it cannot.
async function _cdpAttachOnce(tabId) {
  try {
    return await chrome.debugger.attach({ tabId }, '1.3');
  } catch (error) {
    try {
      await chrome.debugger.detach({ tabId });
    } catch (_) {
      throw error;
    }
    return chrome.debugger.attach({ tabId }, '1.3');
  }
}

function _cdpAttach(tabId) {
  const attach = () => _cdpAttachOnce(tabId);
  const settling = _cdpDetaching.get(tabId);
  if (!settling) return attach();
  return settling.then(attach, attach);
}

function _cdpRelease(entry) {
  entry.refs -= 1;
  if (entry.refs > 0 || entry.keep) return null;
  // A stale release, after `cdpForgetAttachment` dropped this entry and a newer claim
  // re-attached, must not detach the newer attachment.
  if (_cdpClaims.get(entry.tabId) !== entry) return null;
  _cdpClaims.delete(entry.tabId);
  // Attach not yet settled: nothing is installed, and detaching an unattached tab is a
  // refusal that lands on whatever runs next.
  if (!entry.live) return null;
  let settle;
  // Recorded before the call: a claim arriving while `detach` is on the stack must find it.
  const settling = new Promise((resolve) => { settle = resolve; });
  _cdpDetaching.set(entry.tabId, settling);
  // Refusals are logged, not swallowed. Settling is unconditional: a joining claim chains
  // onto this promise and must never hang.
  try {
    chrome.debugger.detach({ tabId: entry.tabId })
      .then(settle, (error) => { _cdpRefused(entry.tabId, error); settle(); });
  } catch (error) {
    _cdpRefused(entry.tabId, error);
    settle();
  }
  settling.then(() => {
    if (_cdpDetaching.get(entry.tabId) === settling) {
      _cdpDetaching.delete(entry.tabId);
    }
  });
  return settling;
}

// `detach` is false where Chrome has already detached us; asking again is a refusal.
// Open question: dropping `_cdpDetaching` here lets a later claim attach into a window
// Chrome may still hold. That needs `chrome.debugger.onDetach` to fire during one of our
// detaches, which its documented reasons (`canceled_by_user`, `target_closed`,
// `replaced_with_chrome_devtools`) do not cover.
function cdpForgetAttachment(tabId, { detach } = {}) {
  const held = _cdpClaims.get(tabId);
  _cdpClaims.delete(tabId);
  _cdpDetaching.delete(tabId);
  if (!detach || !held) return;
  try {
    chrome.debugger.detach({ tabId })
      .catch((error) => { _cdpRefused(tabId, error); });
  } catch (error) {
    _cdpRefused(tabId, error);
  }
}

// The message is Chrome's, so it carries no bridge data to redact.
function _cdpRefused(tabId, error) {
  console.warn('[Daedalus] debugger detach refused on tab ' + tabId + ': '
               + ((error && error.message) || String(error)));
}
