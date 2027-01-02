"""Node VM harness for the MAIN-world settlement-bound controls; an empty
stdout (JSONDecodeError) means the awaited event never happened, not a broken
harness."""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _noderun import run_node_argv  # noqa: E402
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402
from _worker_chrome_fake import INERT_WORKER_APIS  # noqa: E402
from _worker_sources import (  # noqa: E402
    CLOCK_DOUBLES, DELAY_STUB, RESPONSE_STUB, event_target_stub,
    import_scripts_stub, resolve_target_stub)


_MAINWORLD_HARNESS = (
    event_target_stub() + resolve_target_stub()
    + r"""
const fs = require('fs');
const vm = require('vm');

const [backgroundPath, mode, flag = '', page = ''] = process.argv.slice(1);
const postedResults = [];
const postedBodies = [];
const injections = [];
const evalResolvers = {};
const bgConsole = [];
const messageListeners = [];
const deadlineHistory = [];
const cdpDispatches = [];
let hotfixStore = null;
let probeCount = 0;
let injectionSeq = 0;

// Worker-side virtual clock. setTimeout records a deadline the mode steps;
// nothing waits on the wall, so every control below is host-speed
// independent. This is the controlled clock, not a forcing device: a timer
// fires exactly when the stepped clock reaches its deadline, so it models
// real timer semantics rather than manufacturing an interleaving. Every
// arming is recorded by its DELAY, so a control sees which ceiling the
// worker armed: a second one, or a stray timer, is a second entry, where a
// bare count could not tell them apart.
const clock = { now: 0, seq: 0, armed: new Map() };
function fakeSetTimeout(callback, delay) {
  const id = ++clock.seq;
  const ms = Number(delay) || 0;
  deadlineHistory.push(ms);
  clock.armed.set(id, { callback, delay: ms, at: clock.now + ms });
  return id;
}
function fakeClearTimeout(id) { clock.armed.delete(id); }
function advanceClock(targetMs) {
  for (;;) {
    let due = null;
    for (const entry of clock.armed) {
      if (entry[1].at <= targetMs
          && (due === null || entry[1].at < due[1].at)) {
        due = entry;
      }
    }
    if (!due) break;
    clock.armed.delete(due[0]);
    clock.now = Math.max(clock.now, due[1].at);
    due[1].callback();
  }
  clock.now = Math.max(clock.now, targetMs);
}
function nextDeadline() {
  let at = null;
  for (const entry of clock.armed.values()) {
    if (at === null || entry.at < at) at = entry.at;
  }
  return at;
}

""" + RESPONSE_STUB + CLOCK_DOUBLES + r"""
const chrome = {
  storage: {
    session: { get: async () => ({}), set: async () => {} },
    local: {
      // Only the requested keys come back, as the real API answers. A get
      // that returned the whole store would satisfy a hotfix selector
      // reading the wrong key, and every replay control would stay green.
      get: async (keys) => {
        const store = Object.assign({
          'daedalus-token': 'bound-token',
          'daedalus-server': 'test-bridge',
        }, hotfixStore || {});
        const wanted = keys === null || keys === undefined
          ? Object.keys(store) : [].concat(keys);
        const out = {};
        for (const key of wanted) {
          if (key in store) out[key] = store[key];
        }
        return out;
      },
      set: async () => {},
      remove: async () => {},
    },
    onChanged: eventTarget(),
  },
  tabs: {
    onUpdated: eventTarget([], true),
    onCreated: eventTarget(), onReplaced: eventTarget(),
    onRemoved: eventTarget(),
    query: async () => [{ id: 7, url: '', title: 'Page' }],
    get: async (id) => {
      if (tabGone()) throw new Error('No tab with id: ' + id);
      return { id, url: documents[liveDocument].url, title: 'Page' };
    },
    sendMessage: async () => {},
  },
""" + INERT_WORKER_APIS + r"""
};

const PAGE_URL = 'https://page.example.com/';
const documents = { 'doc-7': { id: 'doc-7', url: PAGE_URL, live: true } };
let liveDocument = 'doc-7';
function tabGone() {
  return page === 'gone' || (page === 'closed' && liveDocument === 'doc-8');
}

// The tab's document. Chrome's resolution of an injection target is the
// shared stub — a bare tab id lands on whatever the tab holds at injection
// time, a documentIds target lands on the document it names, and any other
// shape is refused by name — so the two accessors it takes, inlined at the
// one call site rather than named, are all this double contributes.


// The shared double's executeScript is inert and its debugger refuses every
// call; both are replaced here. The live executeScript runs the injected
// function in a page context, so a promise that never settles stays
// un-settled. It models the MAIN world only — an ISOLATED injection would
// compile under a different CSP — so a world it does not model is refused
// rather than silently run in the wrong one.
chrome.scripting.executeScript = async (injection) => {
  injections.push({ ...injection, func: injection.func.name });
  if (tabGone()) throw new Error('No tab with id: 7');
  if (injection.world !== 'MAIN') {
    throw new Error('unmodelled injection world ' + injection.world);
  }
  const doc = resolveTarget(
    injection.target, (id) => documents[id],
    () => documents[liveDocument]);
  if (injection.func.name === '_canUseMainWorldEval') {
    probeCount++;
    if (['replay-probe-hang', 'eval-probe-hang', 'blocked'].includes(mode)
        && probeCount === 1) {
      // The first probe never answers, so the injection after it is never
      // reached: only a bound over the whole operation contains it, and the
      // eval path's own probe is bounded the same way.
      return new Promise(() => {});
    }
    // A page whose CSP refuses dynamic compilation. The probe runs for real
    // everywhere else; this mode needs the answer that routes the fix to
    // CDP, which then has a dispatch to wedge on.
    if (mode === 'replay-cdp-timeout' || mode === 'blocked-later'
        || page === 'csp') {
      return [{ documentId: doc.id, result: false }];
    }
  }
  pageContext.__args = injection.args || [];
  const source = '(' + injection.func.toString() + ')(...__args)';
  // vm-load-exempt: runs the function the extension injected
  const result = await vm.runInContext(source, pageContext);
  delete pageContext.__args;
  return [{ documentId: doc.id, result }];
};

chrome.debugger.attach = async () => {
  if (mode === 'replay-cdp-timeout' || mode === 'eval-probe-hang'
      || mode.startsWith('blocked') || page === 'csp') return;
  throw new Error('cdp unused in bound harness');
};
chrome.debugger.sendCommand = async (target, method, params) => {
  if (mode.startsWith('blocked')) {
    // An open dialog blocks the renderer: from the command named by `page`
    // on, nothing is answered.
    cdpDispatches.push(params.expression || method);
    if (params.expression === '1+1' && page === 'settle') {
      return { result: { objectId: 'held', subtype: 'promise' } };
    }
    return new Promise(() => {});
  }
  if (method !== 'Runtime.evaluate') return {};
  cdpDispatches.push(method);
  if (page === 'csp') {
    return new Promise((_resolve, reject) => {
      evalResolvers.finish = () => reject(
        new Error('Inspected target navigated or closed'));
    });
  }
  // A wedged dispatch is the CDP-routed counterpart of a never-settling
  // page promise: the per-fix bound is what contains it.
  if (mode === 'replay-cdp-timeout') return new Promise(() => {});
  // A plain dispatched value, for the eval whose own probe never answered.
  if (mode === 'eval-probe-hang') {
    return { result: { type: 'number', value: 2 } };
  }
  return {};
};

const context = vm.createContext(countedPerformance({
  chrome,
  fetch: async (target, init = {}) => {
    const url = String(target);
    if (url.includes('/stream?')) {
      // Park the SSE stream at its fetch so its reconnect backoff arms no
      // worker timer the controls could mistake for a settlement bound.
      return new Promise(() => {});
    }
    if (url.endsWith('/result') && init.method === 'POST') {
      postedResults.push(JSON.parse(init.body));
      postedBodies.push(init.body);
      return response(200, { ok: true });
    }
    return response(200, { ok: true });
  },
  crypto: { randomUUID: () => 'bound-' + (++injectionSeq) },
  AbortController,
  TextDecoder,
  URL,
  btoa,
  setTimeout: fakeSetTimeout,
  clearTimeout: fakeClearTimeout,
  setInterval: () => 1,
  clearInterval() {},
  console: {
    log: (...a) => bgConsole.push({ level: 'log', text: a.join(' ') }),
    warn: (...a) => bgConsole.push({ level: 'warn', text: a.join(' ') }),
    error: (...a) => bgConsole.push({ level: 'error', text: a.join(' ') }),
  },
}, flag && workerClock));
""" + import_scripts_stub('context') + r"""
pageClock.poisoned = page === 'poison';
const pageContext = vm.createContext(countedPerformance({
  evalResolvers,
  console: { log() {}, warn() {}, error() {} },
}, flag && pageClock));
""" + DELAY_STUB + r"""
// Attempt-bounded and returns a verdict instead of throwing: a control that
// asserts a bound is absent must report the absence, not hang the child.
async function waitForResult(predicate) {
  for (let attempt = 0; attempt < 1000; attempt++) {
    if (predicate()) return true;
    await delay();
  }
  return predicate();
}

// Steps the clock to the next armed deadline, yielding between steps so a
// settled await can arm the one after it. Replay reports only once every
// fix has settled, and each fix arms only after the one before it.
async function stepUntilSettled(predicate) {
  for (let attempt = 0; attempt < 1000; attempt++) {
    if (predicate()) return true;
    const at = nextDeadline();
    if (at !== null) advanceClock(at);
    await delay();
  }
  return predicate();
}

// What every mode reports: the armings seen, by delay, and whatever is
// still armed once the run has settled. A bound that leaves its own timer
// behind delays an MV3 worker suspend, and arms one more per replayed fix.
function observed() {
  const remaining = [...clock.armed.values()].map((entry) => entry.delay);
  remaining.sort((a, b) => a - b);
  return { deadlines: deadlineHistory.slice(), remaining };
}

// The only surface an operator sees for a replay: handleHotfixReplay
// reports failures to the worker's console and nowhere else.
function replayConsole() {
  return bgConsole.filter((e) => e.text.includes('hotfix')
    || e.text.includes('replayed'));
}
function hotfixStoreFor(fixes) {
  hotfixStore = {
    'daedalus-hotfixes': {
      fixes: fixes.map((f) => Object.assign({ permanent: true }, f)),
    },
  };
}

function postedSummary(items) {
  return items.map((item) => ({
    result: item.result === undefined ? null : item.result,
    error: item.error,
    world: item.world,
    exec_ms: item.exec_ms === undefined ? null : item.exec_ms,
  }));
}

// A timed run (flag `0` or `1`) arrives as an SSE frame, and its zero-delay
// receipt timer fires before the mode steps the clock any further.
function deliver() {
  if (!flag) return vm.runInContext('dispatchCommand(command)', context);
  deliverFrame(context, context.command, flag);
  advanceClock(clock.now);
  return undefined;
}

async function run() {
  vm.runInContext(
    fs.readFileSync(backgroundPath, 'utf8'), context,
    { filename: backgroundPath });
  await vm.runInContext('loadConfig()', context);

  if (mode === 'eval-timeout' || mode === 'eval-probe-hang') {
    context.command = {
      id: '_eval',
      type: 'eval',
      code: mode === 'eval-probe-hang' ? '1+1'
        : 'await new Promise(() => { evalResolvers.started = true; })',
      chromeTab: 7,
      _did: 'did-' + mode,
    };
    deliver();
    // The probe is bounded too, so the injection's own bound is identified
    // by the submitted source having run, not by being the first arming.
    await waitForResult(
      () => mode === 'eval-probe-hang' || Boolean(evalResolvers.started));
    const armed = await waitForResult(
      () => clock.armed.size > 0);
    const postedBeforeClock = postedResults.length;
    const at = nextDeadline();
    if (at !== null) advanceClock(at);
    const got = await waitForResult(
      () => postedResults.length >= 1);
    return {
      armed,
      postedBeforeClock,
      got,
      dispatches: cdpDispatches.length,
      ...observed(),
      posted: postedSummary(postedResults),
    };
  }

  if (mode === 'eval-inside') {
    context.command = {
      id: '_eval',
      type: 'eval',
      code: 'await new Promise((resolve) => {'
        + ' evalResolvers.finish = () => resolve("V"); })',
      chromeTab: 7,
      _did: 'did-eval-inside',
    };
    const execution = deliver();
    // Wait for the submitted promise to exist, so the clock step lands on
    // the injection's bound and the probe's bound is already cleared.
    await waitForResult(
      () => typeof evalResolvers.finish === 'function');
    const armed = await waitForResult(
      () => clock.armed.size > 0);
    // Settle strictly inside the window: a ceiling below this 9000 is
    // crossed here, and the real-value assertion below fails.
    if (armed) advanceClock(9000);
    if (typeof evalResolvers.finish === 'function') evalResolvers.finish();
    const got = await waitForResult(
      () => postedResults.length >= 1);
    await execution;
    return {
      armed,
      got,
      ...observed(),
      posted: postedSummary(postedResults),
    };
  }

  if (mode === 'eval-left') {
    context.command = {
      id: '_eval', type: 'eval', chromeTab: 7,
      code: 'await new Promise((resolve) => {'
        + ' evalResolvers.finish = () => resolve("V"); })',
    };
    deliver();
    await waitForResult(() => Boolean(evalResolvers.finish));
    documents['doc-8'] = { id: 'doc-8', url: PAGE_URL + 'next', live: true };
    if (page !== 'same') liveDocument = 'doc-8';
    chrome.tabs.onUpdated.dispatch(7, { status: 'loading' }, {});
    for (let turn = 0; turn < 20; turn++) await delay();
    evalResolvers.finish?.();
    for (let turn = 0; turn < 20; turn++) await delay();
    chrome.tabs.onUpdated.dispatch(7, { status: 'loading' }, {});
    await waitForResult(() => postedResults.length >= 1);
    return { posted: postedSummary(postedResults) };
  }

  if (mode === 'eval-plain' || mode === 'eval-throws') {
    context.command = {
      id: '_eval', type: 'eval', chromeTab: 7, _did: 'did-' + mode,
      code: mode === 'eval-plain' ? '2 + 2' : 'missing_name',
    };
    deliver();
    await waitForResult(() => postedResults.length >= 1);
    return {};
  }

  if (mode.startsWith('blocked')) {
    context._cdpNow = () => clock.now;
    context.command = {
      id: '_eval', type: 'eval', chromeTab: 7, _did: 'did-' + mode,
      code: page === 'shape' ? 'return 1+1' : '1+1',
    };
    deliver();
    // Everything answerable settles before the clock moves.
    const settled = async () => {
      for (let turn = 0; turn < 20; turn++) await delay();
      return postedResults.length >= 1;
    };
    while (!await settled() && clock.armed.size) advanceClock(nextDeadline());
    return { at: clock.now, sent: cdpDispatches, ...observed(),
      posted: postedSummary(postedResults) };
  }

  if (mode === 'replay-timeout' || mode === 'replay-probe-hang') {
    hotfixStoreFor([
      {
        id: 'fix1',
        code: 'evalResolvers.fix1Ran = true;'
          + (mode === 'replay-timeout' ? ' await new Promise(() => {})' : ''),
      },
      { id: 'fix2', code: 'evalResolvers.fix2Ran = true' },
    ]);
    vm.runInContext(
      "handleHotfixReplay(7, 'doc-7', 'https://page.example.com/',"
      + " 'replay-doc-token')",
      context);
    const armed = await waitForResult(
      () => clock.armed.size > 0);
    const at = nextDeadline();
    if (at !== null) advanceClock(at);
    const reported = await waitForResult(
      () => replayConsole().length > 0);
    return {
      armed,
      reported,
      fix1Ran: Boolean(evalResolvers.fix1Ran),
      ranSecond: Boolean(evalResolvers.fix2Ran),
      ...observed(),
      replay: replayConsole(),
    };
  }

  if (mode === 'replay-cdp-timeout') {
    hotfixStoreFor([
      { id: 'fix1', code: 'await new Promise(() => {})' },
      { id: 'fix2', code: 'await new Promise(() => {})' },
    ]);
    vm.runInContext(
      "handleHotfixReplay(7, 'doc-7', 'https://page.example.com/',"
      + " 'replay-doc-token')",
      context);
    const armed = await waitForResult(
      () => clock.armed.size > 0);
    // Both fixes dispatch through CDP and wedge there, so the second fix's
    // bound is armed only once the first has been refused.
    const reported = await stepUntilSettled(
      () => replayConsole().length > 0);
    return {
      armed,
      reported,
      dispatches: cdpDispatches.length,
      ...observed(),
      replay: replayConsole(),
    };
  }

  if (mode === 'replay-inside') {
    hotfixStoreFor([
      {
        id: 'fix1',
        code: 'await new Promise((resolve) => {'
          + ' evalResolvers.finish1 = () => resolve("ok"); })',
      },
      { id: 'fix2', code: 'evalResolvers.fix2Ran = true' },
    ]);
    vm.runInContext(
      "handleHotfixReplay(7, 'doc-7', 'https://page.example.com/',"
      + " 'replay-doc-token')",
      context);
    const armed = await waitForResult(
      () => clock.armed.size > 0);
    if (armed) advanceClock(9000);
    if (typeof evalResolvers.finish1 === 'function') evalResolvers.finish1();
    const cleared = await waitForResult(
      () => bgConsole.some((e) => e.text.includes('replayed')));
    return {
      armed,
      cleared,
      ranSecond: Boolean(evalResolvers.fix2Ran),
      ...observed(),
      errors: bgConsole.filter(
        (e) => e.level === 'error' && e.text.includes('hotfix')),
      clear: bgConsole.filter((e) => e.text.includes('replayed')),
    };
  }

  throw new Error('unknown harness mode ' + mode);
}

run().then((result) => {
  if (flag) {
    result.timing = { reads: clockReads, injections, bodies: postedBodies };
  }
  process.stdout.write(JSON.stringify(result));
}).catch((error) => {
  process.stderr.write((error.stack || String(error)) + '\n');
  process.exitCode = 1;
});
""")


def _run_bound_child(mode, *timing):
    # The mode bounds itself by attempt count; the wall bound is the shared
    # hang detector, which raises `ChildDeadlineExceeded` with the child's
    # output.
    node = shutil.which('node')
    assert node, 'node is required to execute the MAIN-world bound harness'
    result = run_node_argv(
        node, ['-e', _MAINWORLD_HARNESS,
               str(EXTENSION_ROOT / 'background.js'), mode, *timing],
        ROOT)
    assert result.returncode == 0, (
        result.returncode, result.stdout, result.stderr)
    return json.loads(result.stdout)


def run_timed_eval(mode, flag, page=''):
    return _run_bound_child(mode, flag, page)['timing']


def run_main_world_eval_timeout():
    return _run_bound_child('eval-timeout')


def run_main_world_eval_inside():
    return _run_bound_child('eval-inside')


def run_eval_left(page):
    return _run_bound_child('eval-left', '', page)['posted']


def run_blocked_page_eval(mode, page=''):
    return _run_bound_child(mode, '', page)


def run_main_world_eval_probe_hang():
    return _run_bound_child('eval-probe-hang')


def run_hotfix_replay_timeout():
    return _run_bound_child('replay-timeout')


def run_hotfix_replay_probe_hang():
    return _run_bound_child('replay-probe-hang')


def run_hotfix_replay_cdp_timeout():
    return _run_bound_child('replay-cdp-timeout')


def run_hotfix_replay_inside():
    return _run_bound_child('replay-inside')
