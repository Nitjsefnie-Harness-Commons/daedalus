/* exported handleHotfixReplay, handleStoreHotfix, handleClearHotfix */
/* exported handleClearAllHotfixes, handleSetPermanent, handleListHotfixes */
/* global VERSION, _serializer, cdpClaimAttachment */
/* global _cdpError, _releaseCdpObjects */
/* global _canUseMainWorldEval, _executeMainWorldEval, _asFunctionBody */
/* global _raceMainWorldEval, postResult */
/* global storageEntryBytes */
/* global _parseMatch, _scopeRefusal */

// Hotfix system.

const HOTFIX_KEY = 'daedalus-hotfixes';
// In session storage: how each fix last ran since the browser started.
const HOTFIX_RUNS_KEY = 'daedalus-hotfix-runs';
const HOTFIX_ERROR_CHARS = 500;

// Bounds the record in bytes, not fixes: it shares Chrome's 10 MiB `local`
// area with GM storage (GM_TOTAL_QUOTA_BYTES, 5 MiB) and the extension's own
// keys (3 MiB reserve), and a count cap does not bound that.
const HOTFIX_QUOTA_BYTES = 2 * 1024 * 1024;

// Replay runs here, not in the page relay, whose `eval` and blob <script> a
// page CSP forbids. Routing is the same as ordinary eval.
async function _eligibleHotfixes() {
  const data = await chrome.storage.local.get([HOTFIX_KEY]);
  const stored = data[HOTFIX_KEY];
  if (!stored || !Array.isArray(stored.fixes)) return [];
  return stored.fixes.filter(
    f => f && typeof f.code === 'string'
      && (f.permanent === true
        || (f.version ?? stored.version) === VERSION));
}

// Chrome supplies a url on every content-script message, so null means an
// unbindable request.
function _pageUrl(url) {
  if (typeof url !== 'string' || url === '') return null;
  try {
    return new URL(url);
  } catch (_) {
    return null;
  }
}

// What the CDP channel compares. It keeps the port, which distinguishes two
// documents on one host; not `origin`, because `file:` origin is "null".
function _boundIdentity(parsed) {
  return parsed.protocol + '//' + parsed.host + parsed.pathname
    + parsed.search;
}

// What the site scope is matched against. Chrome match patterns ignore the
// port, so a scope naming a host covers its other ports. Both identities drop
// the fragment: a hash change is not a new document.
function _scopedIdentity(parsed) {
  return parsed.protocol + '//' + parsed.hostname + parsed.pathname
    + parsed.search;
}

// A tab id names a tab, not a document. The MAIN-channel calls name the
// request's document and check the answer's documentId. CDP is tab-bound and
// the protocol has no document id, so both its checks (location, token) run
// inside the one evaluation that runs the fix, leaving no window.
//
// `location` is unforgeable but a prerender and the document it replaces share
// it; the token is the fine check. A page can rewrite its own token, which only
// suppresses its own fix. It cannot make a fix run in a document it does not
// hold, even though a same-origin iframe or window.open reference reaches
// another document's DOM, because: the evaluation targets `{tabId}` with no
// `contextId`, so it reads only the TOP-FRAME document, never a planted
// subframe token; and a successor top-frame document is reached only by
// navigating, and its own content script plants its own token, which the
// comparison refuses. The direction is the property, not the secrecy.
const DOCUMENT_GONE = 'the document that asked for this fix is no longer'
  + ' the tab\'s live document';
const PAGE_IDENTITY = 'location.protocol + \'//\' + location.host'
  + ' + location.pathname + location.search';
const DOC_TOKEN_ATTRIBUTE = 'data-daedalus-doc';
const DOC_TOKEN_IDENTITY = 'document.documentElement.getAttribute('
  + JSON.stringify(DOC_TOKEN_ATTRIBUTE) + ')';

async function _replayViaCdp(chromeTabId, identity, docToken, code) {
  // Refused before attaching (no banner); comparing an absent token would pass
  // every document whose attribute is absent.
  if (typeof docToken !== 'string' || docToken === '') {
    return DOCUMENT_GONE + ': the request carried no document token';
  }
  // A capture or kept session may already own the attachment; the claim joins
  // it and release gives back only this replay's share.
  const claim = cdpClaimAttachment(chromeTabId);
  try {
    await claim.ready;
  } catch (error) {
    return 'cdp attach failed: ' + (error && (error.message || String(error)));
  }
  try {
    // Leading statements, not an IIFE, which would move the fix's `var` and
    // function declarations out of global scope and break its top-level `await`.
    const refuse = (read, expected) => 'if (' + read + ' !== '
      + JSON.stringify(expected) + ') throw new Error('
      + JSON.stringify(DOCUMENT_GONE) + ');\n';
    const evaluate = (expression) => chrome.debugger.sendCommand(
      { tabId: chromeTabId }, 'Runtime.evaluate',
      { expression, replMode: true, awaitPromise: false });
    let source = code;
    if (/\breturn\b/.test(code)) {
      // Nothing runs past the throw: a SyntaxError is a bare `return`.
      const probe = await evaluate('throw 0;' + code);
      if (/^SyntaxError/.test(_cdpError(probe))) source = _asFunctionBody(code);
      _releaseCdpObjects(chromeTabId, probe);
    }
    const evaluated = await evaluate(refuse(DOC_TOKEN_IDENTITY, docToken)
      + refuse(PAGE_IDENTITY, identity) + source);
    const failure = _cdpError(evaluated);
    _releaseCdpObjects(chromeTabId, evaluated);
    return failure;
  } catch (error) {
    return error && (error.message || String(error));
  } finally {
    await claim.release();
  }
}

async function _replayHotfix(chromeTabId, documentId, identity, docToken, code,
                             reportChannel) {
  let useMainWorld;
  try {
    const probe = await chrome.scripting.executeScript({
      target: { tabId: chromeTabId, documentIds: [documentId] },
      world: 'MAIN',
      func: _canUseMainWorldEval,
    });
    useMainWorld = probe[0]?.result === true;
  } catch (error) {
    // The asking document is gone. Falling through to CDP would misdeliver:
    // it is tab-bound and would run the fix in whatever document holds the tab.
    return DOCUMENT_GONE + ': '
      + (error && (error.message || String(error)));
  }
  if (useMainWorld) {
    reportChannel('MAIN-world');
    let results;
    try {
      results = await chrome.scripting.executeScript({
        target: { tabId: chromeTabId, documentIds: [documentId] },
        world: 'MAIN',
        func: _executeMainWorldEval,
        args: [code, false, true],
      });
    } catch (error) {
      return error && (error.message || String(error));
    }
    const frame = Array.isArray(results) ? results[0] : null;
    if (!frame || typeof frame !== 'object') return 'no result frame';
    if (frame.documentId !== documentId) {
      return DOCUMENT_GONE + ': the answer was for ' + frame.documentId;
    }
    if (Object.prototype.hasOwnProperty.call(frame, 'error')) {
      const failure = frame.error;
      return typeof failure === 'string'
        ? failure : (failure && failure.message) || String(failure);
    }
    const res = frame.result;
    if (res && typeof res === 'object' && res.e) return res.e;
    return null;
  }
  reportChannel('CDP');
  return _replayViaCdp(chromeTabId, identity, docToken, code);
}

async function _rememberRuns(runs) {
  try {
    await _withHotfixLock(async () => {
      const data = await chrome.storage.session.get([HOTFIX_RUNS_KEY]);
      const kept = data[HOTFIX_RUNS_KEY] || {};
      for (const { fix, failure } of runs) {
        // `of` names the code that ran: storing a fix again gives it a new time.
        const before = kept[fix.id]?.of === fix.ts ? kept[fix.id] : {};
        const at = Date.now();
        kept[fix.id] = { ...before, of: fix.ts, lastRun: at };
        if (failure) {
          Object.assign(kept[fix.id], {
            lastError: String(failure).slice(0, HOTFIX_ERROR_CHARS),
            lastErrorAt: at,
          });
        }
      }
      await chrome.storage.session.set({ [HOTFIX_RUNS_KEY]: kept });
    });
  } catch (error) {
    console.error('[Daedalus] hotfix runs could not be kept:', error);
  }
}

async function handleHotfixReplay(chromeTabId, documentId, senderUrl,
                                   docToken) {
  let fixes;
  try {
    fixes = await _eligibleHotfixes();
  } catch (error) {
    console.error('[Daedalus] hotfix replay could not read the store:', error);
    return;
  }
  if (fixes.length === 0) return;
  // Chrome always supplies document and url, so no real page reaches this.
  const page = _pageUrl(senderUrl);
  if (typeof documentId !== 'string' || documentId === '' || !page) {
    console.error('[Daedalus] hotfix replay on tab ' + chromeTabId
                  + ' ran nothing: the request named no document, or a url'
                  + ' that names no page');
    return;
  }
  const identity = _boundIdentity(page);
  const failures = [];
  const skipped = [];
  const runs = [];
  let ran = 0;
  for (const hf of fixes) {
    const outOfScope = _scopeRefusal(hf, _scopedIdentity(page));
    if (outOfScope) {
      skipped.push(hf.id + ': ' + outOfScope);
      continue;
    }
    let failure;
    // The channel is chosen at run time; a fix wedged in its probe reached none.
    let channel = '';
    try {
      // The time bound covers the whole per-fix operation (routing, probe,
      // inject), so a wedged fix cannot stop the fixes after it.
      failure = await _raceMainWorldEval(
        _replayHotfix(chromeTabId, documentId, identity, docToken,
                      hf.code, (c) => { channel = c; }),
        'hotfix fix');
    } catch (error) {
      const detail = error && (error.message || String(error));
      failure = (channel ? channel + ' ' : '') + detail;
    }
    // A page that went away first says nothing about the fix.
    if (!String(failure).includes(DOCUMENT_GONE)) runs.push({ fix: hf, failure });
    if (failure) failures.push(hf.id + ': ' + failure);
    else ran++;
  }
  if (runs.length > 0) await _rememberRuns(runs);
  // Reported here, not in the page console, which is untrustworthy about why
  // a page refused the fix.
  if (failures.length > 0) {
    console.error('[Daedalus] hotfix replay failed on tab ' + chromeTabId
                  + ': ' + failures.join('; '));
  } else {
    console.log('[Daedalus] replayed ' + ran + ' hotfix(es) on tab '
                + chromeTabId);
  }
  // A fix scoped away on purpose is not an error and is not counted as replayed.
  if (skipped.length > 0) {
    console.log('[Daedalus] skipped ' + skipped.length
                + ' hotfix(es) by site scope on tab ' + chromeTabId
                + ': ' + skipped.join('; '));
  }
}

// Every mutation of the hotfix record takes this lock; otherwise two stores
// read one snapshot, both report success and only the later write survives.
const _withHotfixLock = _serializer();

async function handleStoreHotfix(cmd) {
  try {
    if (!cmd.fixId || !cmd.code) return postResult(
      cmd._execution, null, 'Missing fixId or code', 'extension');
    if (cmd.clearScope !== undefined
        && typeof cmd.clearScope !== 'boolean') {
      return postResult(cmd._execution, null,
        'clearScope must be a boolean, not '
        + JSON.stringify(cmd.clearScope), 'extension');
    }
    const clearing = cmd.clearScope === true;
    const stated = cmd.match !== undefined && cmd.match !== null;
    if (clearing ? stated : (stated && !_parseMatch(cmd.match))) {
      return postResult(cmd._execution, null,
        clearing
          ? 'clearScope asks for the scope to go, so it cannot travel with'
            + ' a match pattern'
          : 'Unusable match pattern: '
            + (typeof cmd.match === 'string' ? cmd.match
              : JSON.stringify(cmd.match)),
        'extension');
    }
    const outcome = await _withHotfixLock(async () => {
      const data = await chrome.storage.local.get([HOTFIX_KEY]);
      const stored = data[HOTFIX_KEY] || { version: VERSION, fixes: [] };
      // Fixes of an older version keep it.
      if (stored.version !== VERSION) {
        for (const fix of stored.fixes) fix.version ??= stored.version;
        stored.version = VERSION;
      }
      const existing = stored.fixes.find(f => f.id === cmd.fixId);
      const permanent = (cmd.permanent === true) ? true
                      : (cmd.permanent === false) ? false
                      : (existing ? existing.permanent === true : false);
      // Carried over like `permanent`: dropping the scope would widen a
      // one-site fix to every site.
      const match = clearing ? undefined
        : (cmd.match === undefined || cmd.match === null)
          ? (existing ? existing.match : undefined) : cmd.match;
      stored.fixes = stored.fixes.filter(f => f.id !== cmd.fixId);
      const entry = {
        id: cmd.fixId, code: cmd.code, ts: Date.now(), permanent,
      };
      if (match) entry.match = match;
      stored.fixes.push(entry);
      // Refuse rather than evict: eviction would destroy persisted code.
      if (storageEntryBytes(HOTFIX_KEY, stored) > HOTFIX_QUOTA_BYTES) {
        throw new Error(
          'hotfix store would exceed the ' + HOTFIX_QUOTA_BYTES
          + '-byte hotfix limit');
      }
      await chrome.storage.local.set({ [HOTFIX_KEY]: stored });
      return {
        stored: cmd.fixId, total: stored.fixes.length, permanent,
        match: match || null,
      };
    });
    await postResult(cmd._execution, outcome, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleClearHotfix(cmd) {
  try {
    if (!cmd.fixId) return postResult(
      cmd._execution, null, 'Missing fixId', 'extension');
    const outcome = await _withHotfixLock(async () => {
      const data = await chrome.storage.local.get([HOTFIX_KEY]);
      const stored = data[HOTFIX_KEY];
      if (!stored) return { cleared: cmd.fixId, found: false };
      // `found` reports the fix, not the record, matching `set-permanent`.
      const before = stored.fixes.length;
      stored.fixes = stored.fixes.filter(f => f.id !== cmd.fixId);
      await chrome.storage.local.set({ [HOTFIX_KEY]: stored });
      return {
        cleared: cmd.fixId, found: stored.fixes.length !== before,
        remaining: stored.fixes.length,
      };
    });
    await postResult(cmd._execution, outcome, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleClearAllHotfixes(cmd) {
  try {
    const outcome = await _withHotfixLock(async () => {
      if (cmd.includePermanent === true) {
        await chrome.storage.local.remove([HOTFIX_KEY]);
        return { cleared: true, includePermanent: true };
      }
      const data = await chrome.storage.local.get([HOTFIX_KEY]);
      const stored = data[HOTFIX_KEY];
      if (!stored) return { cleared: true, kept: 0 };
      const before = stored.fixes.length;
      stored.fixes = stored.fixes.filter(f => f.permanent === true);
      const kept = stored.fixes.length;
      if (kept === 0) {
        await chrome.storage.local.remove([HOTFIX_KEY]);
      } else {
        await chrome.storage.local.set({ [HOTFIX_KEY]: stored });
      }
      return { cleared: true, removed: before - kept, kept };
    });
    await postResult(cmd._execution, outcome, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleSetPermanent(cmd) {
  try {
    if (!cmd.fixId || typeof cmd.permanent !== 'boolean') {
      return postResult(
        cmd._execution, null, 'Missing fixId or permanent (bool)',
        'extension');
    }
    const outcome = await _withHotfixLock(async () => {
      const data = await chrome.storage.local.get([HOTFIX_KEY]);
      const stored = data[HOTFIX_KEY];
      if (!stored) return {
        id: cmd.fixId, permanent: cmd.permanent, found: false,
      };
      const fix = stored.fixes.find(f => f.id === cmd.fixId);
      if (!fix) return {
        id: cmd.fixId, permanent: cmd.permanent, found: false,
      };
      // It goes on until the next version.
      if (fix.permanent && !cmd.permanent) fix.version = VERSION;
      fix.permanent = cmd.permanent;
      await chrome.storage.local.set({ [HOTFIX_KEY]: stored });
      return { id: cmd.fixId, permanent: cmd.permanent, found: true };
    });
    await postResult(cmd._execution, outcome, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleListHotfixes(cmd) {
  try {
    const data = await chrome.storage.local.get([HOTFIX_KEY]);
    const stored = data[HOTFIX_KEY] || { version: VERSION, fixes: [] };
    const session = await chrome.storage.session.get([HOTFIX_RUNS_KEY]);
    const runs = session[HOTFIX_RUNS_KEY] || {};
    for (const fix of stored.fixes) {
      const { of, ...run } = runs[fix.id] || {};
      if (of === fix.ts) Object.assign(fix, run);
    }
    await postResult(cmd._execution, stored, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}
