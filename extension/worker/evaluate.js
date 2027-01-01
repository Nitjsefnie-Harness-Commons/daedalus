/* exported _takeEvalRelay, _canUseMainWorldEval, _raceMainWorldEval */
/* exported _executeMainWorldEval, _asFunctionBody, handleEval */
/* global cdpClaimAttachment, _releaseCdpObjects */
/* global _cdpError, _cdpSettle, postResult, _stamp, _copyStamps, _wakeTab */
/* global _tabUntil, _watchTab */

const _evalRelays = new Map();
const _EVAL_RELAY_MAX = 1000;
const _EVAL_RELAY_TTL_MS = 300000;

function _removeEvalRelay(relayId) {
  const pending = _evalRelays.get(relayId);
  if (!pending) return null;
  _evalRelays.delete(relayId);
  clearTimeout(pending.timeoutId);
  return pending;
}

function _expireEvalRelay(relayId) {
  const pending = _removeEvalRelay(relayId);
  if (!pending) return;
  postResult(
    pending.execution, null,
    `Eval relay timed out after ${_EVAL_RELAY_TTL_MS} ms`, pending.tabId);
}

function _registerEvalRelay(execution, tabId) {
  if (_evalRelays.size >= _EVAL_RELAY_MAX) return null;
  let relayId;
  do { relayId = crypto.randomUUID(); } while (_evalRelays.has(relayId));
  const timeoutId = setTimeout(
    () => _expireEvalRelay(relayId), _EVAL_RELAY_TTL_MS);
  _evalRelays.set(relayId, Object.freeze({ execution, tabId, timeoutId }));
  return relayId;
}

function _takeEvalRelay(relayId, tabId) {
  if (typeof relayId !== 'string') return null;
  const pending = _evalRelays.get(relayId);
  if (!pending || pending.tabId !== tabId) return null;
  _removeEvalRelay(relayId);
  return pending.execution;
}

// The V8 inspector compiles without the page's `eval` / `Function` bindings, and REPL mode
// supplies top-level await. That does not make the value trustworthy: page code and promise
// machinery can still choose it.
// Returns true once a result is posted, false only before submitted source runs.
async function _evalViaCdp(cmd, chromeTabId, pageSilent, documentId) {
  const timing = cmd._execution.timing;
  _stamp(timing, 'sw_cdp_attach');
  const claim = cdpClaimAttachment(chromeTabId);
  try {
    await claim.ready;
  } catch (_) {
    return false;
  }
  _stamp(timing, 'sw_cdp_ready');
  const finish = async (val, err, note) => {
    _stamp(timing, 'sw_cdp_eval_done');
    try {
      await postResult(
        cmd._execution, val, err, String(chromeTabId),
        { world: 'cdp', ...(note ? { note } : {}) });
    } catch (_) {}
    return true;
  };
  const notRun = (detail) => finish(
    null, `CDP eval failed: ${detail}; the code was not run`);
  const evaluate = (params) => chrome.debugger.sendCommand(
    { tabId: chromeTabId }, 'Runtime.evaluate', params);
  try {
    if (pageSilent) {
      // A blocked page would run submitted source once its dialog closes, after this
      // command had already failed, so a constant asks first.
      try {
        await _raceMainWorldEval(
          evaluate({ expression: '1' }), 'page check', _PAGE_CHECK_TIMEOUT_MS);
      } catch (error) {
        return await notRun(
          error.unanswered ? _PAGE_SILENT : error.message || String(error));
      }
    }
    let expression = cmd.code;
    try {
      if (/\breturn\b/.test(cmd.code)) {
        // Nothing runs past the throw: a SyntaxError is a bare `return`. Without a
        // successful probe, assume one.
        let bare = true;
        let probe;
        try {
          probe = await _raceMainWorldEval(evaluate({
            expression: 'throw 0;' + cmd.code, replMode: true }), 'shape probe');
          bare = /^SyntaxError/.test(_cdpError(probe));
        } catch (error) {
          if (error.unanswered) return await notRun(_PAGE_SILENT);
        } finally {
          _releaseCdpObjects(chromeTabId, probe);
        }
        if (bare) expression = _asFunctionBody(cmd.code);
      }
    } catch (_) {
      // A non-string code value can fail the checks above; nothing is dispatched yet.
      return false;
    }
    // Dispatch may start the source, so every outcome from here is terminal: returning false
    // could run its side effects twice.
    let val;
    let err;
    let note;
    let dispatched;
    let evaluated;
    try {
      dispatched = evaluate(
        { expression, replMode: true, awaitPromise: false });
      evaluated = await _raceMainWorldEval(dispatched, 'CDP eval');
      err = _cdpError(evaluated);
      if (!err) {
        const settled = await _cdpSettle(chromeTabId, evaluated.result);
        ({ value: val, error: err, note } = settled);
      } else {
        _releaseCdpObjects(chromeTabId, evaluated);
      }
    } catch (error) {
      const message = error.message || String(error);
      // Reported just before the new document takes the old one's place.
      if (/navigated or closed/.test(message)) {
        await _tabUntil(chromeTabId, (tab) => !tab.pendingUrl, 1000);
      }
      err = 'CDP eval failed: ' + (!/timed out/.test(message)
        && await _leftDocument(chromeTabId, documentId) || message);
      if (error.unanswered) err += ': ' + _PAGE_SILENT;
      if (!evaluated) {
        dispatched?.then(
          (late) => _releaseCdpObjects(chromeTabId, late), () => {});
      }
    }
    return await finish(val, err, note);
  } finally {
    await claim.release();
  }
}

// Says where the tab went when the document a script ran in is gone, else null. Ids are
// compared because Chrome still injects into a document it keeps for the back button.
async function _leftDocument(tabId, documentId) {
  if (!documentId) return null;
  try {
    const [frame] = await _raceMainWorldEval(chrome.scripting.executeScript({
      target: { tabId },
      world: 'MAIN',
      injectImmediately: true,
      func: () => {},
    }), 'document check', _PAGE_CHECK_TIMEOUT_MS);
    if (frame.documentId === documentId) return null;
  } catch (error) {
    if (error.unanswered) return null;
  }
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  return tab ? `the page navigated to ${tab.url} before the script ended`
    : 'the tab was closed before the script ended';
}

// `executeScript` never settles once its document is gone.
function _untilLeft(tabId, documentId) {
  let stop;
  const left = new Promise((_resolve, reject) => {
    stop = _watchTab(tabId, async (_tab, change) => {
      if (change.status !== 'loading') return;
      const where = await _leftDocument(tabId, documentId);
      if (where) reject(new Error(where));
    });
  });
  return { left, stop };
}

function _canUseMainWorldEval(timed) {
  let ok = true;
  try {
    // Constant source probes page CSP before submitted source runs. The page owns `Function`
    // and can influence the answer, which may change the channel but implies no value integrity.
    new Function('return undefined');
  } catch (_) {
    ok = false;
  }
  if (!timed) return ok;
  // A page stamp is best effort: the page owns its clock and may break it.
  const answer = { ok };
  try {
    answer.pg_probe = performance.timeOrigin + performance.now();
  } catch (_) {}
  return answer;
}

// `executeScript` has no abort, so a never-settling MAIN-world promise would hold the worker
// (and, on hotfix replay, every later fix) forever. The guard is worker-side because a
// page-owned `setTimeout` could veto it. The race bounds the wait but does NOT cancel the
// page promise. `what` names the channel that actually ran. The number equals
// `_CDP_PROMISE_TIMEOUT_MS` in worker/cdp.js, but the two are pinned independently
// (tests/test_eval_relay.py, tests/test_starvation_bounds.py) and nothing ties them; the CDP
// bound is a serviced-time sampler, this a plain wall clock.
const _MAIN_WORLD_EVAL_TIMEOUT_MS = 10000;
// Probe and page check together stay under the 10 s the shortest callers wait.
const _PROBE_TIMEOUT_MS = 7000;
const _PAGE_CHECK_TIMEOUT_MS = 2000;
const _PAGE_SILENT = 'the page does not respond; an open JavaScript dialog'
  + ' (alert, confirm or prompt) is a likely cause';

function _raceMainWorldEval(work, what, limitMs = _MAIN_WORLD_EVAL_TIMEOUT_MS) {
  let timerId;
  const guard = new Promise((_resolve, reject) => {
    timerId = setTimeout(() => reject(Object.assign(
      new Error(`${what} timed out after ${limitMs} ms`),
      { unanswered: true })), limitMs);
  });
  return Promise.race([work, guard])
    .finally(() => clearTimeout(timerId));
}

// The source may end in a comment.
function _asFunctionBody(code) {
  return (code.includes('await') ? '(async()=>{' : '(function(){')
    + code + '\n})()';
}

// Injected alone, so it holds all it uses. With `code` null it only carries `value`, which
// is how CDP reads one.
function _executeMainWorldEval(code, timed, detached, value) {
  // Chrome carries only what has a JSON form and drops or empties the rest, so such a value
  // is named in a `note` in place of a result.
  function carry(value) {
    const none = (what) => ({ note: what + ', which has no JSON form' });
    const isNode = (v) => typeof v?.nodeType === 'number' && typeof v.nodeName === 'string';
    const type = typeof value;
    if (type === 'bigint' || (type === 'number' && !Number.isFinite(value))) {
      return none(`the ${type} ${value}`);
    }
    if (type === 'function' || type === 'symbol') return none('a ' + type);
    if (type !== 'object' || value === null) return { r: value };
    if (value.nodeType === 1) return none(`a <${value.nodeName.toLowerCase()}> element`);
    if (typeof value.toJSON === 'function') return { r: value.toJSON() };
    if (ArrayBuffer.isView(value)) return { r: { ...value } };
    const tag = Object.prototype.toString.call(value).slice(8, -1);
    const keys = Object.keys(value);
    const plain = tag === 'Object' || (tag === 'Array' && !keys.length);
    if (!isNode(value) && (plain || !keys.every((key) => isNode(value[key])))) {
      return { r: value };
    }
    return none(/(Error|Exception)$/.test(tag)
      ? `the error "${value}"` : 'a value of type ' + tag);
  }
  if (code === null) return carry(value);
  const now = () => {
    try { return performance.timeOrigin + performance.now(); } catch (_) {}
  };
  const evalStart = timed && now();
  const stamped = (envelope) => {
    if (timed) {
      const evalEnd = now();
      if (evalStart !== undefined) envelope.pg_eval_start = evalStart;
      if (evalEnd !== undefined) envelope.pg_eval_end = evalEnd;
    }
    return envelope;
  };
  const failure = (error) => error?.message || String(error ?? '')
    || 'the script failed without a reason';
  try {
    const started = performance.now();
    const complete = (value) => stamped({
      ...value,
      ms: +(performance.now() - started).toFixed(1),
    });
    const settled = (value, note) => Promise.resolve(value).then(
      (result) => complete(
        note && result === undefined ? { note } : carry(result)),
    ).catch((error) => complete({ e: failure(error) }));
    const answer = (value) => (!detached && typeof value?.then === 'function'
      ? settled(value) : complete(detached ? {} : carry(value)));
    const parses = (source) => {
      try { new Function(source); return true; } catch (_) { return false; }
    };
    const stripped = code.replace(/[\s;]+$/, '');
    const hasAwait = code.includes('await');
    const hasReturn = /\breturn\b/.test(code);
    if (hasAwait || hasReturn) {
      const asExpression = 'return (async()=>{return (' + stripped + '\n)})()';
      if (parses(asExpression)) {
        return hasAwait ? settled((new Function(asExpression))())
          : answer((new Function('return (' + stripped + '\n)'))());
      }
      // A static block takes neither word outside a function of its own, so one that
      // parses holds them only in strings, comments or functions.
      if (!parses('class A{static{' + code + '\n}}')) {
        return hasAwait
          ? settled((new Function('return (async()=>{' + code + '\n})()'))(),
            'undefined; a script with `await` outside a function answers only what it'
              + ' returns on this page')
          : answer((new Function(code))());
      }
      if (hasAwait) return settled(eval(code));
    }
    return answer(eval(code));
  } catch (error) {
    return stamped({ e: failure(error) });
  }
}

async function handleEval(cmd) {
  let chromeTabId = cmd.chromeTab;
  if (!chromeTabId) {
    const [active] = await chrome.tabs.query(
      { active: true, currentWindow: true });
    if (!active) return postResult(
      cmd._execution, null, 'No active tab', cmd.tabId);
    chromeTabId = active.id;
  }
  chromeTabId = typeof chromeTabId === 'number'
    ? chromeTabId : parseInt(chromeTabId);
  try {
    await _wakeTab(chromeTabId, cmd._execution);
  } catch (error) {
    return postResult(
      cmd._execution, null, error.message, String(chromeTabId));
  }

  // Prefer banner-free MAIN-world injection. The constant probe checks whether page CSP
  // permits dynamic compilation; no submitted source has run yet. It is inside the same
  // bound as the injection because a worker waiting on a routing decision serves no later
  // command. A failed or unanswered probe counts as `false`, so CDP is the fallback; after
  // an unanswered one, CDP first checks that the page responds at all.
  const timing = cmd._execution.timing;
  let useMainWorld = false;
  let pageSilent = false;
  let documentId;
  _stamp(timing, 'sw_probe_call');
  try {
    const probe = await _raceMainWorldEval(chrome.scripting.executeScript({
      target: { tabId: chromeTabId },
      world: 'MAIN',
      func: _canUseMainWorldEval,
      ...(timing ? { args: [true] } : {}),
    }), 'MAIN-world probe', _PROBE_TIMEOUT_MS);
    _stamp(timing, 'sw_probe_done');
    const answer = probe[0]?.result;
    documentId = probe[0]?.documentId;
    useMainWorld = timing ? answer?.ok === true : answer === true;
    _copyStamps(timing, answer, ['pg_probe']);
  } catch (error) {
    pageSilent = error?.unanswered === true;
    _stamp(timing, 'sw_probe_failed');
  }

  if (useMainWorld) {
    let results;
    const failMainWorld = async (detail) => postResult(
      cmd._execution, null, 'MAIN-world eval failed: ' + detail,
      String(chromeTabId), { world: 'page-main' });
    _stamp(timing, 'sw_eval_call');
    const { left, stop } = _untilLeft(chromeTabId, documentId);
    try {
      results = await _raceMainWorldEval(Promise.race([
        chrome.scripting.executeScript({
          target: { tabId: chromeTabId },
          world: 'MAIN',
          func: _executeMainWorldEval,
          args: timing ? [cmd.code, true] : [cmd.code],
        }), left]), 'MAIN-world eval');
      _stamp(timing, 'sw_eval_done');
    } catch (error) {
      _stamp(timing, 'sw_eval_failed');
      await failMainWorld(error.message || String(error));
      return;
    } finally {
      stop();
    }
    if (!Array.isArray(results) || results.length === 0) {
      await failMainWorld('no result frame');
      return;
    }
    const frame = results[0];
    if (frame === null || typeof frame !== 'object') {
      await failMainWorld('invalid result frame');
      return;
    }
    if (Object.prototype.hasOwnProperty.call(frame, 'error')) {
      const frameError = frame.error;
      const detail = typeof frameError === 'string'
        ? frameError
        : frameError && frameError.message || String(frameError);
      await failMainWorld(detail);
      return;
    }
    if (!Object.prototype.hasOwnProperty.call(frame, 'result')) {
      await failMainWorld('result frame has no result');
      return;
    }
    const res = frame.result;
    if (res === null || res === undefined) {
      await failMainWorld('no result envelope');
      return;
    }
    // `typeof null === 'object'`: safe only because the guard above already returned on
    // null and undefined.
    const isEnvelope = typeof res === 'object';
    const val = isEnvelope ? res.r : res;
    const err = isEnvelope ? res.e || null : null;
    _copyStamps(timing, res, ['pg_eval_start', 'pg_eval_end']);
    const extra = { world: 'page-main' };
    if (isEnvelope && typeof res.ms === 'number') extra.exec_ms = res.ms;
    if (isEnvelope && typeof res.note === 'string') extra.note = res.note;
    await postResult(
      cmd._execution, val, err, String(chromeTabId), extra);
    return;
  }

  // The probe found no usable injection path, most commonly page CSP. CDP shows Chrome's
  // debugger banner. Once CDP dispatches its result is terminal; only a pre-dispatch
  // attach or shape failure reaches the page relay.
  if (await _evalViaCdp(cmd, chromeTabId, pageSilent, documentId)) return;

  const relayId = _registerEvalRelay(cmd._execution, String(chromeTabId));
  if (!relayId) {
    await postResult(
      cmd._execution, null, 'Eval relay capacity exceeded',
      String(chromeTabId));
    return;
  }
  _stamp(timing, 'sw_relay_send');
  try {
    await chrome.tabs.sendMessage(chromeTabId, {
      type: 'eval',
      id: cmd.id,
      relayId,
      code: cmd.code,
      tabId: String(chromeTabId),
      ...(timing ? { timing: true } : {}),
    });
  } catch (error) {
    _removeEvalRelay(relayId);
    await postResult(
      cmd._execution, null, error.message, String(chromeTabId));
  }
}
