"""Shared Node-VM harness for the extension/worker/netcapture.js suite."""
# `chrome.tabs.onRemoved` carries both the registry's and this module's
# listeners, so every dispatch iterates the whole array.
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402
from _stream_fake import (  # noqa: E402
    STRICT_FETCH, assert_gate_clean, require_node, run_gate)
from _worker_sources import (  # noqa: E402
    COPY_STUB, RESPONSE_STUB, STREAM_RESPONSE, chrome_stub, event_target_stub,
    import_scripts_stub)

TOKEN = 'netcapture-token'
SERVER = 'https://net.example.com'

SYNC = 'POST /sync-tabs'
UNREGISTER = 'POST /unregister'
RESULT = 'POST /result'

_PROGRAM = r"""
const fs = require('fs');
const vm = require('vm');

const [backgroundPath, plan] = process.argv.slice(1);
const calls = [];
// chrome_stub's sendCommand bookkeeping pushes to and reassigns both of
// these; the stub's own docstring makes them the caller's to define.
const released = [];
let pendingResolve = null;

""" + COPY_STUB + RESPONSE_STUB + r"""
function record(api, args) {
  calls.push({ api, args: copy(args) });
}

// A plan can name a surface that must fail, so each handler's catch arm is
// reachable. The call is recorded before the failure, never after it.
function maybeReject(table, key) {
  const reject = (table || {})[key];
  if (reject === undefined) return;
  if (typeof reject === 'string') throw new Error(reject);
  throw reject;
}

const DEFAULT_ACTIVE_TABS = [
  { id: 7, windowId: 3, url: 'https://a.example.com' },
];
"""
_PROGRAM += event_target_stub()
_PROGRAM += chrome_stub(f"'{TOKEN}'", f"'{SERVER}'", 'handleDebuggerCommand')
_PROGRAM += r"""
// Scenario deltas over the shared stub: the surfaces it does not model.
chrome.tabs.query = function(query, callback) {
  // Boot's registerAllTabs reads a callback; answering it off the record
  // leaves only the handlers' own promise-form queries in the call log.
  if (typeof callback === 'function') {
    callback([]);
    return undefined;
  }
  record('tabs.query', [query]);
  maybeReject(plan.chromeReject, 'tabs.query');
  const tabs = plan.activeTabs || DEFAULT_ACTIVE_TABS;
  return Promise.resolve(tabs.map((tab) => ({ ...tab })));
};
// Real Chrome holds one debugger attachment per tab, and a protocol call to
// a tab that holds none is refused. Modelling that is what lets a scenario
// say whether an attachment is STILL STANDING, which a recorded detach
// call alone cannot: the double that answers every sendCommand is the one
// that hides a release the module had no right to make.
const attached = new Set();
chrome.debugger.attach = async (target, version) => {
  record('debugger.attach', [target, version]);
  maybeReject(plan.chromeReject, 'debugger.attach');
  attached.add(target.tabId);
};
chrome.debugger.detach = async (target) => {
  if (!attached.has(target.tabId)) throw new Error('Debugger is not attached');
  record('debugger.detach', [target]);
  maybeReject(plan.chromeReject, 'debugger.detach');
  attached.delete(target.tabId);
};

// The answer to a protocol call is the plan's, never the argument's: the
// body map is keyed on the requestId and its values are the scenario's
// text, so a cross-wired entry cannot be satisfied by an echo. A method
// the plan did not model fails loudly rather than answering a quiet `{}`.
const bodyAnswers = plan.bodies || {};
async function handleDebuggerCommand(_target, method, params) {
  record('debugger.sendCommand', [_target, method, params]);
  if (!attached.has(_target.tabId)) {
    throw new Error(
      'Cannot send protocol message: tab ' + _target.tabId
      + ' holds no debugger attachment');
  }
  maybeReject(plan.sendCommandReject, method);
  if (['Network.enable', 'Target.setAutoAttach',
       'Runtime.runIfWaitingForDebugger'].includes(method)) return {};
  // A second modelled method, so a kept session and a capture can tell
  // their two protocol calls apart instead of driving one method twice.
  if (method === 'Runtime.enable') return { modelled: 'Runtime.enable' };
  if (method === 'Network.getResponseBody') {
    const answer = bodyAnswers[params.requestId];
    if (answer === undefined) {
      throw new Error('unmodelled response body: ' + params.requestId);
    }
    if (answer.throw) throw new Error(answer.throw);
    return copy(answer);
  }
  throw new Error('unmodelled debugger method: ' + method);
}

const BRIDGE_URL = 'https://net.example.com';
const streamFetches = [];
const resultPosts = [];
const nonStreamFetches = [];
const refusedFetches = [];
const badOrigins = [];
"""
_PROGRAM += STREAM_RESPONSE
_PROGRAM += STRICT_FETCH
_PROGRAM += r"""
const context = vm.createContext({
  chrome,
  fetch: bridgeFetch,
  crypto: { randomUUID: () => 'net-1' },
  AbortController,
  TextDecoder,
  URL,
  navigator: { userAgent: plan.userAgent || 'Chrome/148.0.0.0' },
  performance,
  atob,
  btoa,
  setTimeout: () => 1,
  clearTimeout() {},
  setInterval: () => 1,
  clearInterval() {},
  console: { log() {}, warn() {}, error() {} },
});
"""
_PROGRAM += import_scripts_stub('context')
_PROGRAM += r"""
function evaluate(expression) {
  // vm-load-exempt: runs a realm expression composed above, not a file
  return vm.runInContext(expression, context);
}

function dispatchTo(target, argument) {
  for (const listener of target.listeners) listener(argument);
}

// What the worker POSTED, snapshotted at post time. Nothing mutates it
// afterwards: the gate's `JSON.parse(init.body)` hands back a fresh object
// graph, so the posted array is already severed from the worker's buffer
// and no scenario step can reach across that boundary.
const answerSnapshots = [];

async function runStep(step) {
  if (step.command !== undefined) {
    context.nextCommand = step.command;
    await vm.runInContext('dispatchCommand(nextCommand)', context);
    answerSnapshots.push(copy(resultPosts[resultPosts.length - 1]));
    return;
  }
  if (step.netEvent !== undefined) {
    for (const listener of chrome.debugger.onEvent.listeners) {
      listener(step.netEvent.source, step.netEvent.method,
               step.netEvent.params);
    }
    return;
  }
  if (step.tabRemoved !== undefined) {
    dispatchTo(chrome.tabs.onRemoved, step.tabRemoved);
    return;
  }
  if (step.debuggerDetached !== undefined) {
    dispatchTo(chrome.debugger.onDetach, step.debuggerDetached);
    return;
  }
  if (step.workerRestart) {
    evaluate('for (const tab in _netCaptures) delete _netCaptures[tab];'
      + ' _cdpClaims.clear()');
    return;
  }
  throw new Error('unmodelled step: ' + Object.keys(step).join(','));
}

async function run() {
  vm.runInContext(
    fs.readFileSync(backgroundPath, 'utf8'), context,
    { filename: backgroundPath });
  await vm.runInContext('loadConfig()', context);
  // The clock the fallback timestamp arm reads is world state, not a value
  // the handler is handed: the handler still computes `Date.now()` itself.
  if (plan.frozenNow !== undefined) {
    evaluate('Date.now = function () { return '
      + Number(plan.frozenNow) + '; };');
  }
  for (const step of plan.steps || []) {
    await runStep(step);
  }
  return {
    calls,
    posted: answerSnapshots,
    // A probe is a realm expression the scenario names, run last: the pure
    // limit reader has no command to reach it through, and a thrown refusal
    // is as much of its answer as a returned value.
    probes: (plan.probes || []).map((expression) => {
      try {
        return { value: copy(evaluate(expression)) };
      } catch (error) {
        return { error: String((error && error.message) || error) };
      }
    }),
    state: {
      captures: evaluate(
        'Object.keys(_netCaptures).sort().map(function (key) {'
        + ' return { tabId: key, maxRequests: _netCaptures[key].maxRequests,'
        + ' requestIds: _netCaptures[key].requests.map('
        + '   function (entry) { return entry.requestId; }) };'
        + ' })'),
      // The kept-session set, read the way tests/_boundary_scenarios.py
      // reads it: a claim whose `keep` is true. A kept record's survival
      // changes nothing Chrome is asked to do, so there is no observable for
      // it — the reasoning is recorded above that function.
      cdpSessions: evaluate(
        'Array.from(_cdpClaims.entries()).filter('
        + 'function (pair) { return pair[1].keep; })'
        + '.map(function (pair) { return String(pair[0]); }).sort()'),
    },
    gate: {
      contractFaults: gateContractFaults,
      records: nonStreamFetches,
      refused: refusedFetches,
      badOrigins,
      streamAnswered: streamFetches.map((fetch) => fetch.answered),
    },
  };
}

run().then((result) => {
  process.stdout.write(JSON.stringify(result));
}).catch((error) => {
  process.stderr.write((error.stack || String(error)) + '\n');
  process.exitCode = 1;
});
"""


def steps_plan(steps, *, plan, posts=None):
    # Derived from the steps, not from what the worker did: each command posts
    # exactly one answer, and a tab closing also drives the registry's
    # unregister.
    commands = sum(1 for step in steps if 'command' in step)
    return dict(plan,
                steps=steps,
                planned=[SYNC]
                + [RESULT] * (commands if posts is None else posts)
                + [UNREGISTER] * sum(1 for step in steps
                                     if 'tabRemoved' in step),
                planned_stream=[503])


def extension_root():
    # DAEDALUS_NETCAPTURE_EXTENSION points a mutation proof at a mutated copy
    # of the worker; read per run, not at import.
    return Path(os.environ.get('DAEDALUS_NETCAPTURE_EXTENSION')
                or EXTENSION_ROOT)


def run_capture(steps, *, root=None, **plan):
    # The gate's verdict is asserted on every run, so an undeclared bridge
    # request cannot pass unnoticed.
    node = require_node()
    background = Path(root or extension_root()) / 'background.js'
    payload = steps_plan(steps, plan=plan)
    outcome = run_gate(node, _PROGRAM, [str(background)], cwd=ROOT,
                       plan=payload)
    assert_gate_clean(
        contract_faults=outcome['gate']['contractFaults'],
        records=outcome['gate']['records'],
        refused=outcome['gate']['refused'],
        bad_origins=outcome['gate']['badOrigins'],
        stream_answered=outcome['gate']['streamAnswered'],
        planned=payload['planned'],
        planned_stream=payload['planned_stream'])
    return outcome


def apis(outcome, *names):
    return [[call['api'], call['args']] for call in outcome['calls']
            if call['api'] in names]


def posted(outcome):
    return [json.dumps(entry, sort_keys=True) for entry in outcome['posted']]


ATTACH = 'debugger.attach'
DETACH = 'debugger.detach'
SEND = 'debugger.sendCommand'
QUERY = 'tabs.query'
ENABLE = 'Network.enable'
AUTO_ATTACH = 'Target.setAutoAttach'
RESUME = 'Runtime.runIfWaitingForDebugger'
BODY = 'Network.getResponseBody'
# Pinned whole, so a reworded or truncated refusal fails on the equality.
BOUND = 'maxRequests must be an integer from 1 to 20000'
# The clock the fallback timestamp arm reads: world state, not a handler input.
FROZEN = 1750000000123

_ids = iter(range(1, 100000))


def frames_call(tab, on=True, **session):
    return [SEND, [{'tabId': tab, **session}, AUTO_ATTACH, {
        'autoAttach': on, 'waitForDebuggerOnStart': on, 'flatten': True,
        'filter': [{'type': 'iframe'}]}]]


def attach_call(tab):
    return [ATTACH, [{'tabId': tab}, '1.3']]


def detach_call(tab):
    return [DETACH, [{'tabId': tab}]]


def send_call(tab, method, params=None):
    return [SEND, [{'tabId': tab}, method,
                   {} if params is None else params]]


def cmd(kind, **fields):
    return {'id': f'c-{kind}-{next(_ids)}', 'type': kind, **fields}


def start(tab=5, **fields):
    return {'command': cmd('net-capture', tabId=tab, **fields)}


def stop(tab=5, **fields):
    return {'command': cmd('net-capture-stop', tabId=tab, **fields)}


def read(tab=5, **fields):
    return {'command': cmd('net-capture-get', tabId=tab, **fields)}


def keep(tab=5):
    return {'command': cmd('cdp', tabId=tab, method='Runtime.enable',
                           keep_session=True)}


def event(tab, method, session=None, **params):
    source = {'tabId': tab, **({'sessionId': session} if session else {})}
    return {'netEvent': {'source': source, 'method': method,
                         'params': params}}


def request(tab, request_id, url, method, headers, post=None, frame=None,
            **params):
    # `method` and `headers` have no default on purpose: a shared default could
    # not tell a module that reads the field from one that hardcodes it.
    # `frame` is left out of the event when None.
    sent = {'url': url, 'method': method, 'headers': headers}
    if post is not None:
        sent['postData'] = post
    if frame is not None:
        params['frameId'] = frame
    return event(tab, 'Network.requestWillBeSent', requestId=request_id,
                 request=sent, **params)


def response(tab, request_id, **fields):
    return event(tab, 'Network.responseReceived', requestId=request_id,
                 response=fields)


def finished(tab, request_id, **params):
    return event(tab, 'Network.loadingFinished', requestId=request_id,
                 **params)


def answers(outcome):
    return [post['result'] for post in outcome['posted']]


def errors(outcome):
    return [post['error'] for post in outcome['posted']]


def channels(outcome):
    # postResult's fourth argument is the tabId; `world` is a separate extra
    # passed only for eval results.
    return [post['tabId'] for post in outcome['posted']]


def worlds(outcome):
    return [post['world'] for post in outcome['posted']]


def entries(outcome, index=-1):
    return answers(outcome)[index]['requests']


def ids(outcome, index=-1):
    return [entry['requestId'] for entry in entries(outcome, index)]


def sent_bodies(outcome):
    return [call['args'][2]['requestId'] for call in outcome['calls']
            if call['api'] == SEND and call['args'][1] == BODY]


def buffered(steps, tab=5, **plan):
    plan.setdefault('frozenNow', FROZEN)
    return entries(run_capture(steps + [read(tab)], **plan))
