#!/usr/bin/env python3
"""Boot's loadConfig runs at most one generation at a time."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402
from _stream_fake import (  # noqa: E402
    STRICT_FETCH, assert_gate_clean, require_node, run_gate)
from _worker_chrome_fake import INERT_WORKER_APIS  # noqa: E402
from _worker_sources import (  # noqa: E402
    DELAY_STUB, RESPONSE_STUB, event_target_stub, import_scripts_stub)

BRIDGE = 'https://bridge.example.com'
SYNC = 'POST /sync-tabs'


_HARNESS = (event_target_stub() + r"""
const fs = require('fs');
const vm = require('vm');

const [backgroundPath, plan] = process.argv.slice(1);

const messageListeners = [];
const alarmListeners = [];
const storageListeners = [];
const storageStore = { 'daedalus-server': '__BRIDGE__' };
// A hold on boot's FIRST storage read — the config get for
// ['daedalus-token', 'daedalus-server']. Holding it parks boot's generation
// with config.token still '', the window a restart's alarm lands in. One
// loadConfig generation issues exactly one config get, so configGets counts
// generations.
let configHold = null;
let configGets = 0;
let tokenWrites = 0;
let uuidCalls = 0;
const mintedTokens = [];
const createdAlarms = [];
const warnings = [];
const keepAliveArms = [];

// Settle boot's held config read with a FRESH-INSTALL result: no
// 'daedalus-token' key, so config.js's `|| ''` leaves config.token empty and
// the `!config.token` branch is reachable.
function openConfig() {
  if (configHold) {
    configHold.resolve({});
    configHold = null;
  }
}

function copy(v) {
  return v === undefined ? undefined : JSON.parse(JSON.stringify(v));
}

""" + RESPONSE_STUB + r"""
// The shared gate's in-scope contract. The gate answers only what the
// scenario declared and records every request it sees.
const BRIDGE_URL = '__BRIDGE__';
const streamFetches = [];
const resultPosts = [];
const nonStreamFetches = [];
const refusedFetches = [];
const badOrigins = [];
// The stream stays unanswered, as a live SSE connection does: the fetch
// never settles, so a boot that reaches startStream cannot spin on the
// retry loop (a 503 would, forever).
function streamResponse() {
  return new Promise(() => {});
}
""" + STRICT_FETCH + r"""

const chrome = {
  storage: {
    local: {
      get: async (keys) => {
        const wanted = [].concat(keys);
        if (wanted.includes('daedalus-token')) {
          configGets += 1;
          // Hold only the FIRST config get (boot's); a second generation's
          // get resolves immediately, modelling a fast independent read.
          if (plan.holdConfig && !configHold) {
            return new Promise((resolve) => { configHold = { resolve }; });
          }
          // holdIfNotHeld parks every config get AFTER boot's first, so a
          // planted extra generation is caught mid-read rather than racing a
          // resolved one, while boot itself still completes.
          if (plan.holdIfNotHeld && configGets > 1 && !configHold) {
            return new Promise((resolve) => { configHold = { resolve }; });
          }
          if (plan.failConfigAlways
            || (plan.failConfigFirst && configGets === 1)) {
            throw new Error('config read failed');
          }
        }
        const out = {};
        for (const key of wanted) {
          if (key in storageStore
            && !(plan.noToken && key === 'daedalus-token')) {
            out[key] = copy(storageStore[key]);
          }
        }
        return out;
      },
      set: async (entries) => {
        for (const key of Object.keys(entries)) {
          if (key === 'daedalus-token') tokenWrites += 1;
          storageStore[key] = copy(entries[key]);
        }
      },
      remove: async (keys) => {
        for (const key of [].concat(keys)) delete storageStore[key];
      },
    },
    onChanged: eventTarget(storageListeners),
  },
  tabs: {
    onUpdated: eventTarget(),
    onCreated: eventTarget(), onReplaced: eventTarget(),
    onRemoved: eventTarget(),
    query(_q, cb) {
      if (cb) { cb([]); return undefined; }
      return Promise.resolve([]);
    },
    get: async (tabId) => ({ id: tabId, url: '', title: '' }),
    sendMessage: async () => {},
    create(_d, cb) { cb({ id: 101 }); },
  },
""" + INERT_WORKER_APIS + r"""
};
chrome.alarms.onAlarm = eventTarget(alarmListeners);
chrome.alarms.create = (name, opts) => {
  createdAlarms.push({
    name,
    periodInMinutes: opts ? opts.periodInMinutes : null,
  });
};
chrome.runtime.onConnect = eventTarget();

const context = vm.createContext({
  chrome,
  fetch: bridgeFetch,
  crypto: { randomUUID: () => {
    uuidCalls += 1;
    const minted = 'relay-' + uuidCalls;
    mintedTokens.push(minted);
    return minted;
  } },
  Date: { now: () => 0 },
  AbortController,
  TextDecoder,
  TextEncoder,
  URL,
  performance,
  atob,
  btoa,
  setTimeout: (cb) => { setImmediate(cb); return 0; },
  clearTimeout() {},
  setInterval: (cb, ms) => { keepAliveArms.push(ms); return 0; },
  clearInterval() {},
  console: { log() {}, warn(...args) { warnings.push(String(args[0])); },
    error() {} },
});
""" + import_scripts_stub('context') + r"""
""" + DELAY_STUB + r"""
async function settle() {
  for (let i = 0; i < 25; i++) await delay();
}

async function run() {
  vm.runInContext(
    fs.readFileSync(backgroundPath, 'utf8'), context,
    { filename: backgroundPath });
  await settle();
  const outcome = {};
  if (plan.scenario === 'boot-generation') {
    // A worker restart's alarm reaches loadConfig while boot's own read is
    // held open and config.token is still ''.
    for (const listener of alarmListeners) {
      listener({ name: 'daedalus-heartbeat' });
    }
    await settle();
    openConfig();
    await settle();
    // The memo outlives the in-flight window: a fresh generation would mint a
    // second token. Never awaited across the vm boundary, where a host await
    // does not drive a pending promise.
    vm.runInContext('globalThis.__recalled = loadConfig();', context);
    await settle();
    outcome.configGets = configGets;
    outcome.tokenWrites = tokenWrites;
    outcome.mintedTokens = mintedTokens.slice();
    outcome.finalToken = vm.runInContext('config.token', context);
  } else if (plan.scenario === 'config-retry') {
    // The memo must not cache boot's rejection.
    const getsAfterFail = configGets;
    vm.runInContext('globalThis.__recalled = loadConfig();', context);
    await settle();
    outcome.getsAfterFailed = configGets - getsAfterFail;
    outcome.tokenWrites = tokenWrites;
    outcome.finalToken = vm.runInContext('config.token', context);
    outcome.createdAlarms = createdAlarms.slice();
  } else if (plan.scenario === 'heartbeat-failed-read') {
    // Chrome discards what an onAlarm listener returns, so nothing downstream
    // of its await can handle the second rejection.
    for (const listener of alarmListeners) {
      listener({ name: 'daedalus-heartbeat' });
    }
    await settle();
    outcome.configGets = configGets;
    outcome.uuidCalls = uuidCalls;
    outcome.createdAlarms = createdAlarms.slice();
    outcome.keepAliveArms = keepAliveArms.slice();
    outcome.warnings = warnings.slice();
    outcome.finalToken = vm.runInContext('config.token', context);
  } else if (plan.scenario === 'boot-success') {
    outcome.createdAlarms = createdAlarms.slice();
    outcome.mintedTokens = mintedTokens.slice();
    outcome.finalToken = vm.runInContext('config.token', context);
  } else if (plan.scenario === 'token-cleared') {
    // Saving an empty token field writes '' through onChanged, so a heartbeat
    // tick finds no token and calls loadConfig; the memo must answer it. The
    // call counter proves that the tick got there, and holdIfNotHeld parks the
    // extra read a fresh generation would make.
    vm.runInContext(
      'globalThis.countedLoadConfig = loadConfig;'
      + 'globalThis.loadConfigCalls = 0;'
      + 'globalThis.loadConfig = function () {'
      + '  globalThis.loadConfigCalls += 1;'
      + '  return globalThis.countedLoadConfig();'
      + '};',
      context);
    await chrome.storage.local.set({ 'daedalus-token': '' });
    for (const listener of storageListeners) {
      listener({ 'daedalus-token': { newValue: '' } }, 'local');
    }
    const getsBeforeTick = configGets;
    for (const listener of alarmListeners) {
      listener({ name: 'daedalus-heartbeat' });
    }
    await settle();
    outcome.loadConfigCalls = vm.runInContext(
      'globalThis.loadConfigCalls', context);
    outcome.getsAfterClear = configGets - getsBeforeTick;
    // Let a parked extra generation reach its token branch.
    openConfig();
    await settle();
    outcome.mintedTokens = mintedTokens.slice();
    outcome.storedToken = storageStore['daedalus-token'];
    outcome.finalToken = vm.runInContext('config.token', context);
  }
  return Object.assign(outcome, {
    records: nonStreamFetches,
    refused: refusedFetches,
    badOrigins,
    streamAnswered: streamFetches.map((f) => f.answered),
    contractFaults: gateContractFaults,
  });
}

run().then((result) => {
  process.stdout.write(JSON.stringify(result));
}).catch((error) => {
  process.stderr.write((error.stack || String(error)) + '\n');
  process.exitCode = 1;
});
""").replace('__BRIDGE__', BRIDGE)

# Declared bridge requests per scenario: a boot past its config read opens the
# stream and syncs tabs; a failed or held read makes no request at all.
SCENARIO_PLANS = {
    'boot-generation': ((), ()),
    'config-retry': ((), ()),
    'heartbeat-failed-read': ((), ()),
    'token-cleared': ((SYNC,), (503,)),
    'boot-success': ((SYNC,), (503,)),
}


def _run(plan):
    planned, planned_stream = SCENARIO_PLANS[plan['scenario']]
    outcome = run_gate(
        require_node(), _HARNESS,
        [str(EXTENSION_ROOT / 'background.js')], cwd=ROOT,
        plan=dict(plan, planned=list(planned)))
    assert_gate_clean(
        contract_faults=outcome['contractFaults'],
        records=outcome['records'], refused=outcome['refused'],
        bad_origins=outcome['badOrigins'],
        stream_answered=outcome['streamAnswered'],
        planned=list(planned), planned_stream=list(planned_stream))
    return outcome


def test_a_heartbeat_alarm_during_the_config_read_joins_boot(tmp):
    # On a worker restart the alarm survives the MV3 kill and reaches
    # loadConfig while boot's generation is parked on its first storage read.
    del tmp
    outcome = _run({'scenario': 'boot-generation', 'holdConfig': True,
                    'noToken': True})
    assert outcome['configGets'] == 1, outcome
    assert outcome['mintedTokens'] == ['relay-1', 'relay-2'], outcome
    assert outcome['tokenWrites'] == 1, outcome
    assert outcome['finalToken'] == 'relay-2', outcome


def test_a_failed_config_generation_does_not_poison_a_later_caller(tmp):
    # A cached rejected promise would leave every later caller joining a
    # failure that can never be retried: the memo must clear on rejection.
    del tmp
    outcome = _run({'scenario': 'config-retry', 'failConfigFirst': True,
                    'noToken': True})
    assert outcome['getsAfterFailed'] == 1, outcome
    assert outcome['tokenWrites'] == 1, outcome
    assert outcome['finalToken'] == 'relay-2', outcome
    # The alarm is the only retry path, so a failed boot arms it too.
    assert outcome['createdAlarms'] == [
        {'name': 'daedalus-heartbeat', 'periodInMinutes': 0.5}], outcome


def test_a_failed_heartbeat_config_read_is_reported_and_skips_the_tick(tmp):
    # Chrome discards an onAlarm listener's return value, so an unhandled
    # rejection would only surface as service-worker console noise.
    del tmp
    outcome = _run({'scenario': 'heartbeat-failed-read',
                    'failConfigFirst': True, 'failConfigAlways': True})
    # Boot's failed read plus the heartbeat's own fresh read.
    assert outcome['configGets'] == 2, outcome
    assert outcome['uuidCalls'] == 0, outcome
    assert outcome['finalToken'] == '', outcome
    # A catch that falls through instead of returning would arm keep-alive.
    assert outcome['createdAlarms'] == [
        {'name': 'daedalus-heartbeat', 'periodInMinutes': 0.5}], outcome
    assert outcome['keepAliveArms'] == [], outcome
    assert outcome['warnings'] == [
        '[Daedalus] boot config read failed; heartbeat will retry',
        '[Daedalus] heartbeat config read failed; next tick will retry',
    ], outcome


def test_a_cleared_token_stays_cleared_and_is_not_re_minted(tmp):
    # Clearing is a deliberate operator action: a fresh generation on the next
    # tick would mint a new browser-control credential behind them.
    del tmp
    outcome = _run({'scenario': 'token-cleared', 'holdIfNotHeld': True})
    assert outcome['storedToken'] == '', outcome
    assert outcome['finalToken'] == '', outcome
    # Boot's own call predates the wrap, so the count is the tick's alone.
    assert outcome['loadConfigCalls'] == 1, outcome
    assert outcome['getsAfterClear'] == 0, outcome
    assert outcome['mintedTokens'] == ['relay-1', 'relay-2'], outcome


def test_a_successful_boot_arms_the_heartbeat(tmp):
    # Arming in boot's .finally also covers the success path, which restarts
    # the stream after a worker kill; arming only in .catch passes the rest.
    del tmp
    outcome = _run({'scenario': 'boot-success', 'noToken': True})
    assert outcome['createdAlarms'] == [
        {'name': 'daedalus-heartbeat', 'periodInMinutes': 0.5}], outcome
    # The browser's id, then the token, on a resolved read only.
    assert outcome['mintedTokens'] == ['relay-1', 'relay-2'], outcome
