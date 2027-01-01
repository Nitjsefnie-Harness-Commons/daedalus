#!/usr/bin/env python3
"""The worker stream connector's retry backoff, auth-refusal stop and ledger
gate."""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _boundary_env import run_node_program  # noqa: E402
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402
from _stream_fake import STRICT_FETCH  # noqa: E402
from _worker_chrome_fake import INERT_WORKER_APIS  # noqa: E402
from _worker_sources import (  # noqa: E402
    COPY_STUB, DELAY_STUB, RESPONSE_STUB, event_target_stub,
    import_scripts_stub)

TOKEN = 'tok-1'
BRIDGE = 'https://bridge.example.com'
NEW_TOKEN = 'tok-2'
NEW_BRIDGE = 'https://other.example.com'
# A CONNECTED stream re-registers the tab list (as do boot and the heartbeat
# alarm), and a dispatched command posts its result.
SYNC = 'POST /sync-tabs'
RESULT = 'POST /result'
TWO = [SYNC, SYNC]


_STREAM_HARNESS = event_target_stub() + r"""
const fs = require('fs');
const vm = require('vm');

const [backgroundPath, plan] = process.argv.slice(1);
const BRIDGE_URL = 'https://bridge.example.com';

const messageListeners = [];
const alarmListeners = [];
const changeListeners = [];
const connectListeners = [];
const streamFetches = [];
const resultPosts = [];
const nonStreamFetches = [];
const refusedFetches = [];
const badOrigins = [];
const timeoutTimers = [];
const intervalTimers = [];
let nextTimerId = 0;
let clockNow = 0;
const storageStore = {
  'daedalus-token': 'tok-1',
  'daedalus-server': 'https://bridge.example.com',
  'daedalus-seen-dids': ['did-old'],
};
let ledgerHold = null;

function openLedger() {
  if (ledgerHold) {
    ledgerHold.resolve({
      'daedalus-seen-dids': copy(storageStore['daedalus-seen-dids']),
    });
  }
}

""" + COPY_STUB + RESPONSE_STUB + r"""
function streaming(read) {
  return { ok: true, status: 200, body: { getReader: () => ({ read }) } };
}

function chunked(chunks) {
  return streaming(async () => (chunks.length
    ? { done: false, value: new TextEncoder().encode(chunks.shift()) }
    : { done: true, value: undefined }));
}

function streamResponse(answer) {
  if (answer === 'silent') return streaming(() => new Promise(() => {}));
  if (answer === 'ok-data') return chunked([': ping']);
  if (answer === 'kill') {
    return streaming(() => Promise.reject(new TypeError('killed')));
  }
  if (answer === 'ledger-commands') {
    return chunked([['cmd-old', 'did-old'], ['cmd-new', 'did-new']].map(
      ([id, did]) => 'event: command\ndata: '
        + JSON.stringify({ id, type: 'no-such-type', _did: did }) + '\n\n'));
  }
  if (answer === 'ok') return chunked([]);
  return { ok: false, status: answer, body: null };
}

""" + STRICT_FETCH + r"""
const chrome = {
  storage: {
    local: {
      get: async (keys) => {
        const wanted = [].concat(keys);
        if (plan.holdLedger && wanted.includes('daedalus-seen-dids')) {
          return new Promise((resolve) => { ledgerHold = { resolve }; });
        }
        if (plan.failLedger && wanted.includes('daedalus-seen-dids')) {
          throw new Error('ledger read failed');
        }
        const out = {};
        for (const key of wanted) {
          if (key in storageStore
            && !(plan.noLedger && key === 'daedalus-seen-dids')) {
            out[key] = copy(storageStore[key]);
          }
        }
        return out;
      },
      set: async (entries) => {
        for (const key of Object.keys(entries)) {
          storageStore[key] = copy(entries[key]);
        }
      },
      remove: async (keys) => {
        for (const key of [].concat(keys)) delete storageStore[key];
      },
    },
    onChanged: eventTarget(changeListeners),
  },
  tabs: {
    onUpdated: eventTarget(),
    onCreated: eventTarget(), onReplaced: eventTarget(),
    onRemoved: eventTarget(),
    query(_query, callback) {
      if (callback) {
        callback([]);
        return undefined;
      }
      return Promise.resolve([]);
    },
    get: async (tabId) => ({ id: tabId, url: '', title: '' }),
    sendMessage: async () => {},
    create(_details, callback) { callback({ id: 101 }); },
  },
""" + INERT_WORKER_APIS + r"""
};
chrome.alarms.onAlarm = eventTarget(alarmListeners);
chrome.runtime.onConnect = eventTarget(connectListeners);

function scheduleTimeout(callback, ms) {
  const timer = { id: ++nextTimerId, callback, delay: ms };
  timeoutTimers.push(timer);
  return timer.id;
}

function scheduleInterval(callback, ms) {
  const timer = {
    id: ++nextTimerId, callback, delay: ms, cleared: false,
  };
  intervalTimers.push(timer);
  return timer.id;
}

function clearScheduledInterval(id) {
  const timer = intervalTimers.find((item) => item.id === id);
  if (timer) timer.cleared = true;
}

const context = vm.createContext({
  chrome,
  fetch: bridgeFetch,
  crypto: { randomUUID: () => 'relay-1' },
  Date: { now: () => clockNow },
  AbortController,
  TextDecoder,
  TextEncoder,
  URL,
  performance,
  atob,
  btoa,
  setTimeout: scheduleTimeout,
  clearTimeout() {},
  setInterval: scheduleInterval,
  clearInterval: clearScheduledInterval,
  console: { log() {}, warn() {}, error() {} },
});
""" + import_scripts_stub('context') + r"""
""" + DELAY_STUB + r"""
async function waitFor(predicate, label) {
  for (let attempt = 0; attempt < 2000; attempt++) {
    if (predicate()) return;
    await delay();
  }
  throw new Error('timed out waiting for ' + label);
}

function store(key, newValue) {
  for (const listener of changeListeners) {
    listener({ [key]: { oldValue: null, newValue } }, 'local');
  }
}

async function settle() {
  for (let i = 0; i < 25; i++) await delay();
}

async function nextRetryTimer() {
  await waitFor(() => timeoutTimers.length > 0, 'retry timer');
  const timer = timeoutTimers.shift();
  timer.callback();
  return timer.delay;
}

async function run() {
  vm.runInContext(
    fs.readFileSync(backgroundPath, 'utf8'), context,
    { filename: backgroundPath });
  await settle();
  const outcome = {};
  if (plan.scenario === 'delays') {
    outcome.delays = [];
    while (outcome.delays.length < plan.rounds) {
      outcome.delays.push(await nextRetryTimer());
    }
  } else if (plan.scenario === 'stop') {
    await settle();
    outcome.fetches = streamFetches.length;
    outcome.pendingTimers = timeoutTimers.length;
    const before = streamFetches.length;
    for (const listener of alarmListeners) {
      listener({ name: 'daedalus-heartbeat' });
    }
    await settle();
    outcome.fetchesAfterHeartbeat = streamFetches.length - before;
    outcome.intervals = intervalTimers.map((item) => ({
      delay: item.delay, cleared: item.cleared,
    }));
  } else if (plan.scenario === 'resume') {
    await settle();
    outcome.bootFetches = streamFetches.length;
    store(plan.field, plan.value);
    await waitFor(
      () => streamFetches.length > outcome.bootFetches, 'resumed fetch');
    outcome.resumedAuth = streamFetches[outcome.bootFetches].auth;
    await settle();
    outcome.pending = timeoutTimers.map((item) => item.delay);
  } else if (plan.scenario === 'reopen') {
    await settle();
    outcome.bootFetches = streamFetches.length;
    let seen = streamFetches.length;
    for (const value of plan.changes) {
      store('daedalus-token', value);
      seen += 1;
      await waitFor(() => streamFetches.length >= seen, 'changed fetch');
      await settle();
    }
    outcome.returnedAuth = streamFetches[seen - 1].auth;
  } else if (plan.scenario === 'watchdog') {
    const before = streamFetches.length;
    clockNow = 31000;
    const watchdog = intervalTimers.find((item) => item.delay === 5000);
    watchdog.callback();
    outcome.fetchesAfterWatchdog = streamFetches.length - before;
    await settle();
    outcome.scheduled = timeoutTimers.map((item) => item.delay);
  } else if (plan.scenario === 'ledger-window') {
    if (plan.trigger === 'connect') {
      for (const listener of connectListeners) {
        listener({
          name: 'keepalive',
          onMessage: eventTarget(),
          onDisconnect: eventTarget(),
        });
      }
    }
    if (plan.trigger === 'alarm') {
      for (const listener of alarmListeners) {
        listener({ name: 'daedalus-heartbeat' });
      }
    }
    await settle();
    outcome.windowFetches = streamFetches.length;
    openLedger();
    await waitFor(() => streamFetches.length >= 1, 'boot fetch');
    await settle();
    outcome.totalFetches = streamFetches.length;
    if (plan.deliver === 'commands') {
      await waitFor(() => resultPosts.length >= 1, 'dispatched result');
      await settle();
      outcome.dispatchedDids = resultPosts.map((item) => item.did);
    }
    if (plan.trigger === 'token-change') {
      const before = streamFetches.length;
      store(plan.field, plan.value);
      await waitFor(() => streamFetches.length > before, 'resumed fetch');
      outcome.resumedAuth = streamFetches[before].auth;
    }
  } else if (plan.scenario === 'boot-ledger') {
    await settle();
    outcome.fetches = streamFetches.length;
  }
  outcome.answered = streamFetches.map((item) => item.answered);
  outcome.nonStream = nonStreamFetches.map((item) => item.request);
  outcome.refused = refusedFetches;
  outcome.badOrigins = badOrigins;
  return outcome;
}

run().then((result) => {
  process.stdout.write(JSON.stringify(result));
}).catch((error) => {
  process.stderr.write((error.stack || String(error)) + '\n');
  process.exitCode = 1;
});
"""


def _drive(plan):
    node = shutil.which('node')
    assert node, 'node is required to execute the worker'
    result = run_node_program(
        node, _STREAM_HARNESS, [str(EXTENSION_ROOT / 'background.js')],
        cwd=ROOT, payload=plan)
    assert result.returncode == 0, (
        result.returncode, result.stdout, result.stderr)
    return json.loads(result.stdout)


def _run(plan):
    # `badOrigins` alone catches an undeclared origin (the multiset check is
    # blind to it). `refused` adds no coverage beyond the multiset check; it
    # only names the offending route in the failure.
    outcome = _drive(plan)
    assert outcome['badOrigins'] == [], (
        'bridge origin(s) the scenario did not permit:',
        outcome['badOrigins'], outcome)
    assert outcome['refused'] == [], (
        'bridge request(s) seen more often than the scenario declared:',
        outcome['refused'], outcome)
    assert sorted(outcome['nonStream']) == sorted(plan.get('planned', [])), (
        'non-stream requests differ from the scenario declaration:',
        outcome['nonStream'], plan.get('planned', []))
    return outcome


def test_each_way_a_stream_ends_has_its_retry_delays(tmp):
    del tmp
    capped = [1000, 2000, 4000, 8000, 16000, 32000, 60000]
    for statuses, syncs, delays in (
            ([503] * 7, 1, capped),
            # A connected stream resets the backoff; another browser on the
            # token (409) is asked about again like any other failure.
            ([409, 'ok', 503], 2, [1000, 1000, 1000]),
            (['ok', 'kill', 'kill'], 4, [1000, 2000, 2000]),
            (['ok-data', 503], 2, [1000, 1000]),
            (['down'] * 6, 1, capped[1:])):
        outcome = _run({'scenario': 'delays', 'statuses': statuses,
                        'rounds': len(delays), 'planned': [SYNC] * syncs})
        assert outcome['delays'] == delays, (statuses, outcome)


def test_an_auth_refusal_stops_the_reconnect_and_its_watchdog(tmp):
    del tmp
    for status in (401, 400):
        outcome = _run({'scenario': 'stop', 'statuses': [status],
                        'planned': TWO})
        assert outcome['answered'] == [status], (status, outcome)
        assert outcome['fetches'] == 1, (status, outcome)
        assert outcome['pendingTimers'] == 0, (status, outcome)
        assert outcome['fetchesAfterHeartbeat'] == 0, (status, outcome)
        assert outcome['intervals'] == [
            {'delay': 20000, 'cleared': False},
            {'delay': 5000, 'cleared': True}], (status, outcome)


def test_a_silent_stream_reconnects_through_the_backoff(tmp):
    del tmp
    outcome = _run({'scenario': 'watchdog', 'statuses': ['silent'],
                    'planned': TWO})
    assert outcome['fetchesAfterWatchdog'] == 0, outcome
    assert outcome['scheduled'] == [1000], outcome


def test_a_new_token_or_bridge_url_resumes_connecting(tmp):
    del tmp
    for field, value, token, hosts in (
            ('daedalus-token', NEW_TOKEN, NEW_TOKEN, [BRIDGE]),
            ('daedalus-server', NEW_BRIDGE, TOKEN, [BRIDGE, NEW_BRIDGE])):
        outcome = _run({'scenario': 'resume', 'statuses': [401, 'ok'],
                        'field': field, 'value': value,
                        'planned': TWO, 'hosts': hosts})
        assert outcome['bootFetches'] == 1, outcome
        assert outcome['answered'] == [401, 'ok'], outcome
        assert outcome['resumedAuth'] == 'Bearer ' + token, outcome
        assert outcome['pending'] == [1000], outcome


def test_a_connected_stream_reopens_the_stopped_pair(tmp):
    del tmp
    outcome = _run({'scenario': 'reopen',
                    'statuses': [401, 'ok', 503],
                    'changes': [NEW_TOKEN, TOKEN],
                    'planned': TWO})
    assert outcome['bootFetches'] == 1, outcome
    assert outcome['answered'] == [401, 'ok', 503], outcome
    assert outcome['returnedAuth'] == 'Bearer ' + TOKEN, outcome


def test_nothing_during_the_ledger_read_starts_a_stream(tmp):
    # A stream opened in the window would dispatch against an empty dedup
    # ledger, and boot would then open a second one over it.
    del tmp
    for trigger, syncs in (('connect', 2), ('alarm', 3)):
        outcome = _run({'scenario': 'ledger-window', 'trigger': trigger,
                        'holdLedger': True, 'statuses': ['silent'],
                        'planned': [SYNC] * syncs})
        assert outcome['windowFetches'] == 0, (trigger, outcome)
        assert outcome['totalFetches'] == 1, (trigger, outcome)


def test_boot_opens_the_stream_once_with_the_ledger_loaded(tmp):
    del tmp
    outcome = _run({'scenario': 'ledger-window', 'holdLedger': True,
                    'deliver': 'commands',
                    'statuses': ['ledger-commands'],
                    'planned': [SYNC, SYNC, RESULT]})
    assert outcome['windowFetches'] == 0, outcome
    assert outcome['totalFetches'] == 1, outcome
    assert outcome['dispatchedDids'] == ['did-new'], outcome


def test_a_failed_or_absent_ledger_still_opens_the_stream(tmp):
    # The gate closes on an unread ledger only: the in-memory one still
    # dedups, and a fresh install has no row at all.
    del tmp
    for why in ('failLedger', 'noLedger'):
        outcome = _run({'scenario': 'boot-ledger', why: True,
                        'statuses': ['silent'], 'planned': TWO})
        assert outcome['fetches'] == 1, (why, outcome)


def test_a_post_boot_token_change_still_reconnects_after_the_gate(tmp):
    del tmp
    outcome = _run({'scenario': 'ledger-window', 'trigger': 'token-change',
                    'holdLedger': True, 'statuses': ['silent'],
                    'field': 'daedalus-token', 'value': NEW_TOKEN,
                    'planned': TWO})
    assert outcome['windowFetches'] == 0, outcome
    assert outcome['totalFetches'] == 1, outcome
    assert outcome['resumedAuth'] == 'Bearer ' + NEW_TOKEN, outcome
