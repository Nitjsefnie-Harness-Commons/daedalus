#!/usr/bin/env python3
"""What authority a page gets through the GM relay: no cookies, web URLs only
(shipped worker in a Node VM)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402
from _stream_fake import (  # noqa: E402
    STRICT_FETCH, assert_gate_clean, require_node, run_gate)
from _worker_chrome_fake import INERT_WORKER_APIS  # noqa: E402
from _worker_sources import (  # noqa: E402
    event_target_stub, import_scripts_stub, STREAM_RESPONSE)

RELAY_HOST = 'https://example.com'
RELAYED = 'POST ' + RELAY_HOST + '/account'


_RELAY_AUTHORITY_HARNESS = event_target_stub() + r"""
const fs = require('fs');
const vm = require('vm');

const [backgroundPath, mode] = process.argv.slice(1);
const messageListeners = [];
const created = [];
let createCalls = 0;
const downloaded = [];
let downloadCalls = 0;
const session = {};
const told = [];

const chrome = {
  storage: {
    local: {
      get: async () => ({
        'daedalus-token': 'relay-token',
        'daedalus-server': '',
      }),
      set: async () => {},
      remove: async () => {},
    },
    session: {
      get: async (key) => ({ [key]: session[key] }),
      set: async (entries) => { Object.assign(session, entries); },
      remove: async (key) => { delete session[key]; },
    },
    onChanged: eventTarget(),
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
    sendMessage: async (...message) => { told.push(message); },
    // Callback-style, as messaging.js calls it. The callback is delivered
    // one microtask after create() returns, as the shipped API delivers its
    // callback asynchronously: a listener that returned before the callback
    // fired only still holds the response channel if it returned true. The
    // real API validates argument types before doing anything, so a
    // non-string url is refused with a synchronous TypeError exactly as the
    // shipped API refuses one.
    create(details, callback) {
      createCalls += 1;
      if (typeof details.url !== 'string') {
        throw new TypeError('url: expected string');
      }
      created.push(details);
      if (mode === 'create-sync-throw') {
        throw new Error('synchronous refusal');
      }
      if (mode === 'create-refused') {
        queueMicrotask(() => {
          chrome.runtime.lastError = { message: 'Tabs cannot be edited' };
          try {
            callback(undefined);
          } finally {
            chrome.runtime.lastError = null;
          }
        });
        return;
      }
      if (mode !== 'open' && mode !== 'open-guard') {
        throw new Error('unmodeled tab-create mode: ' + mode);
      }
      queueMicrotask(() => callback({ id: 100 + created.length }));
    },
  },
""" + INERT_WORKER_APIS + r"""
};
// The third download has ended before anyone could look it up.
Object.assign(chrome.downloads, {
  onChanged: eventTarget([], true),
  download(details) {
    downloadCalls += 1;
    downloaded.push(details);
    if (mode === 'download-sync-throw') throw new Error('Download refused');
    return mode === 'download-refused'
      ? Promise.reject(new Error('Download refused'))
      : Promise.resolve(5000 + downloaded.length);
  },
  search: async ({ id }) => [id === 5003
    ? { id, state: 'interrupted', error: 'SERVER_FAILED' }
    : { id, state: 'in_progress' }],
});

// The shared gate's in-scope contract. The gate answers only what the
// scenario declared and records every request it sees. The page's fetch goes
// out through the gate's own response, which carries the `body`, `headers`,
// `url` and `statusText` the relay reads; the relayed URL is a permitted
// non-bridge origin, so it keys on its full URL and can never collide with a
// bridge route.
const BRIDGE_URL = 'https://bridge.example.com';
const streamFetches = [];
const resultPosts = [];
const nonStreamFetches = [];
const refusedFetches = [];
const badOrigins = [];
function response(status, data) {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: status === 200 ? 'OK' : 'Error',
    url: '',
    headers: { forEach() {} },
    body: {
      getReader: () => ({
        read: async () => ({ done: true, value: undefined }),
        cancel: async () => {},
      }),
    },
    json: async () => data,
    text: async () => JSON.stringify(data),
  };
}
""" + STREAM_RESPONSE + r"""
const planArg = process.argv[process.argv.length - 1];
const plan = typeof planArg === 'string' ? JSON.parse(planArg) : planArg;
""" + STRICT_FETCH + r"""

const context = vm.createContext({
  chrome,
  // A thin wrapper that DELEGATES to the gate: the answer, the accounting,
  // the refusal and the record are the gate's. The wrapper only notes the
  // credentials mode the relay chose, which the gate's record does not
  // carry, and stamps the answer's own URL back onto it.
  fetch: async (target, init = {}) => {
    const answer = await bridgeFetch(target, init);
    const record = nonStreamFetches[nonStreamFetches.length - 1];
    if (record) {
      record.credentials = init.credentials === undefined
        ? null : init.credentials;
    }
    answer.url = String(target);
    return answer;
  },
  crypto: { randomUUID: () => 'relay-1' },
  AbortController,
  TextDecoder,
  URL,
  performance,
  atob,
  btoa,
  setTimeout: () => 1,
  clearTimeout() {},
  setInterval: () => 1,
  clearInterval() {},
  console: { log() {}, warn() {}, error() {} },
});
""" + import_scripts_stub('context') + r"""

// One message, one answer, as content.js relays for a page. A handler that
// throws instead of answering rejects here, and the rejection is recorded
// rather than hidden: from the page, a callback that throws is
// indistinguishable from an answer that never came. The response channel
// closes when the listener returns unless it kept it open with true, so a
// callback that fires after a falsy return answers nothing — the shipped
// runtime drops it and content.js surfaces a port-closed error, which is
// the rejection the send answers with.
function send(message) {
  return new Promise((resolve, reject) => {
    const responses = [];
    let open = true;
    const respond = (payload) => {
      if (!open) {
        reject(new Error(
          'The message port closed before a response was received'));
        return;
      }
      responses.push(payload);
      if (responses.length === 1) {
        resolve({ answer: payload, responses });
      }
    };
    try {
      for (const listener of messageListeners) {
        if (listener(message, { tab: { id: 7 }, documentId: 'doc' },
          respond) !== true) {
          open = false;
          break;
        }
      }
    } catch (error) {
      reject(error);
    }
  });
}

async function run() {
  vm.runInContext(
    fs.readFileSync(backgroundPath, 'utf8'), context,
    { filename: backgroundPath });
  if (mode === 'fetch') {
    const relayed = await send({
      type: 'fetch', fetchId: 'page-1', url: 'https://example.com/account',
      method: 'POST', headers: {}, body: '{}', responseType: 'text',
    });
    return {
      fetches: nonStreamFetches,
      answer: {
        status: relayed.answer.status === undefined
          ? null : relayed.answer.status,
        error: relayed.answer.error || null,
      },
    };
  }
  if (mode === 'download-ends') {
    for (const reqId of [1, 2, 3]) {
      await send({ type: 'download', reqId, url: 'https://example.com/f' });
    }
    const early = told.splice(0);
    for (const change of [
      { id: 5001, filename: { current: 'f' } },
      { id: 5001, state: { current: 'in_progress' } },
      { id: 9, state: { current: 'complete' } },
      { id: 5002, state: { current: 'interrupted' },
        error: { current: 'NETWORK_FAILED' } },
      { id: 5001, state: { current: 'complete' } },
    ]) {
      chrome.downloads.onChanged.dispatch(change);
      await new Promise(setImmediate);
    }
    return { early, late: told, kept: Object.keys(session) };
  }
  if (mode === 'download-guard' || mode === 'download-refused'
    || mode === 'download-sync-throw' || mode === 'download-scheme') {
    const downloadTargets = mode === 'download-scheme'
      ? [['file:///etc/passwd', 'f.bin'],
        ['javascript:alert(1)', 'f.bin'],
        ['not a url', 'f.bin'],
        ['https://example.com/f', 'f.bin'],
        ['http://example.com/f', 'f-http.bin']]
      : mode === 'download-guard'
        ? [[['https://example.com/f'], 'f.bin'],
          ['https://example.com/f', 'f.bin']]
        : [['https://example.com/f', 'f.bin']];
    const outcomes = [];
    for (const [url, filename] of downloadTargets) {
      try {
        const relayed = await send({ type: 'download', url, filename });
        outcomes.push({
          url,
          downloadId: relayed.answer.downloadId === undefined
            ? null : relayed.answer.downloadId,
          error: relayed.answer.error || null,
          threw: null,
          responses: relayed.responses.length,
        });
      } catch (error) {
        outcomes.push({
          url, downloadId: null, error: null, threw: error.message,
          responses: 0,
        });
      }
    }
    return {
      outcomes,
      downloaded: downloaded.map((details) => details.url),
      downloadedFilenames: downloaded.map((details) => details.filename),
      downloadCalls,
    };
  }
  const requests = mode === 'open-guard'
    ? [
        [['https://example.com/'], true],
        [{ toString: () => 'https://example.com/toString' }, true],
        ['https://example.com/guard', true],
      ]
    : mode === 'create-refused' || mode === 'create-sync-throw'
      ? [['https://example.com/', true]]
      : [['chrome://settings', true], ['javascript:alert(1)', true],
        ['file:///etc/passwd', true], ['not a url', true],
        ['https://example.com/', true],
        ['http://example.com/plain', false], ['http://example.com/omitted']];
  const outcomes = [];
  for (const [url, active] of requests) {
    // A one-element row sends no `active` key: JSON drops an undefined member,
    // so `active: undefined` is not what a page that left it out sends.
    const message = { type: 'openTab', url };
    if (active !== undefined) message.active = active;
    try {
      const relayed = await send(message);
      outcomes.push({
        url,
        tabId: relayed.answer.tabId === undefined
          ? null : relayed.answer.tabId,
        error: relayed.answer.error || null,
        threw: null,
        responses: relayed.responses.length,
      });
    } catch (error) {
      outcomes.push({
        url, tabId: null, error: null, threw: error.message, responses: 0,
      });
    }
  }
  return {
    outcomes,
    created: created.map((details) => details.url),
    createDetails: created.map(
      (details) => ({ url: details.url, active: details.active })),
    createCalls,
  };
}

// Every mode reports the gate's record beside its own answer: only the
// `fetch` mode makes a request, so only its plan declares one, and every
// other mode's empty plan is checked against an empty record.
run().then((result) => {
  result.gate = {
    records: nonStreamFetches,
    refused: refusedFetches,
    badOrigins,
    streamAnswered: streamFetches.map((f) => f.answered),
    contractFaults: gateContractFaults,
  };
  process.stdout.write(JSON.stringify(result));
}).catch((error) => {
  process.stderr.write((error.stack || String(error)) + '\n');
  process.exitCode = 1;
});
"""


def _run_relay_authority(mode):
    plan = {
        'planned': [RELAYED] if mode == 'fetch' else [],
        'relayHosts': [RELAY_HOST],
    }
    outcome = run_gate(require_node(), _RELAY_AUTHORITY_HARNESS,
                       [str(EXTENSION_ROOT / 'background.js'), mode],
                       cwd=ROOT, plan=plan)
    gate = outcome.pop('gate')
    assert_gate_clean(
        contract_faults=gate['contractFaults'],
        records=gate['records'], refused=gate['refused'],
        bad_origins=gate['badOrigins'],
        stream_answered=gate['streamAnswered'],
        planned=list(plan['planned']), planned_stream=[])
    return outcome


def _answer(url, error=None, **opened):
    return {'url': url, **opened, 'error': error, 'threw': None,
            'responses': 1}


def test_a_relayed_page_request_carries_no_cookies(tmp):
    # With host permission for every URL the worker's fetch is same-origin to
    # every host, so default credentials would attach the user's cookies for
    # any page. No page-set flag can opt in: the relay cannot tell a userscript
    # from the site.
    del tmp
    outcome = _run_relay_authority('fetch')
    assert len(outcome['fetches']) == 1, outcome
    request = outcome['fetches'][0]
    assert request['url'] == 'https://example.com/account', request
    # The credentials mode rides the record beside the gate's full-URL key.
    assert request['request'] == RELAYED, request
    assert request['credentials'] == 'omit', request
    assert outcome['answer'] == {'status': 200, 'error': None}, outcome


def test_a_page_can_open_only_web_urls(tmp):
    # `chrome.tabs.create` accepts URLs a page cannot navigate to itself
    # (`chrome://`, `javascript:`). `active` (true, false, omitted) is checked
    # independently of scheme.
    del tmp
    outcome = _run_relay_authority('open')
    by_url = {item['url']: item for item in outcome['outcomes']}
    for url in ('chrome://settings', 'javascript:alert(1)',
                'file:///etc/passwd', 'not a url'):
        refused = by_url[url]
        assert refused['error'], refused
        assert refused['tabId'] is None, refused
        assert refused['threw'] is None, refused
        assert refused['responses'] == 1, refused
    for url, tab_id in (('https://example.com/', 101),
                        ('http://example.com/plain', 102),
                        ('http://example.com/omitted', 103)):
        opened = by_url[url]
        assert opened['error'] is None, opened
        assert opened['tabId'] == tab_id, opened
        assert opened['responses'] == 1, opened
    assert outcome['created'] == [
        'https://example.com/', 'http://example.com/plain',
        'http://example.com/omitted'], outcome
    assert outcome['createDetails'] == [
        {'url': 'https://example.com/', 'active': True},
        {'url': 'http://example.com/plain', 'active': False},
        {'url': 'http://example.com/omitted', 'active': True}], outcome
    assert outcome['createCalls'] == 3, outcome


def test_a_refused_tab_creation_answers_an_error(tmp):
    # Chrome reports a refusal by setting `lastError` and calling back with no
    # tab.
    del tmp
    outcome = _run_relay_authority('create-refused')
    assert outcome['outcomes'] == [_answer(
        'https://example.com/', 'Tabs cannot be edited', tabId=None)], outcome
    assert outcome['created'] == ['https://example.com/'], outcome


def test_a_non_string_url_is_refused_before_tab_creation(tmp):
    # `new URL` stringifies its argument, so a one-element array would pass the
    # protocol gate; the real API then throws a synchronous TypeError.
    del tmp
    outcome = _run_relay_authority('open-guard')
    array_shape, object_shape = outcome['outcomes'][:2]
    for refused in (array_shape, object_shape):
        assert refused['threw'] is None, refused
        assert refused['responses'] == 1, refused
        assert refused['error'], refused
        assert refused['tabId'] is None, refused
    assert outcome['created'] == ['https://example.com/guard'], outcome
    assert outcome['createCalls'] == 1, outcome


def test_a_synchronous_tab_create_refusal_answers_an_error(tmp):
    # Chrome can refuse the call itself, before any callback is scheduled.
    del tmp
    outcome = _run_relay_authority('create-sync-throw')
    assert outcome['outcomes'] == [_answer(
        'https://example.com/', 'synchronous refusal', tabId=None)], outcome
    assert outcome['created'] == ['https://example.com/'], outcome


def test_a_web_url_still_opens_with_one_answer(tmp):
    del tmp
    outcome = _run_relay_authority('open-guard')
    assert outcome['outcomes'][2] == _answer(
        'https://example.com/guard', tabId=101), outcome
    assert outcome['created'] == ['https://example.com/guard'], outcome
    assert outcome['createCalls'] == 1, outcome


def test_a_non_string_url_is_refused_before_download(tmp):
    # The real API throws a synchronous TypeError on a non-string url.
    del tmp
    outcome = _run_relay_authority('download-guard')
    array_shape, control = outcome['outcomes']
    assert array_shape['threw'] is None, array_shape
    assert array_shape['responses'] == 1, array_shape
    assert array_shape['error'] == 'download requires a string URL', (
        array_shape)
    assert array_shape['downloadId'] is None, array_shape
    assert outcome['downloaded'] == ['https://example.com/f'], outcome
    assert outcome['downloadCalls'] == 1, outcome
    assert control == _answer(
        'https://example.com/f', downloadId=5001), outcome


def test_a_refused_download_answers_an_error(tmp):
    # Chrome refuses in the call itself or later.
    del tmp
    for mode in ('download-sync-throw', 'download-refused'):
        outcome = _run_relay_authority(mode)
        assert outcome['outcomes'] == [_answer(
            'https://example.com/f', 'Download refused',
            downloadId=None)], outcome
        assert outcome['downloaded'] == ['https://example.com/f'], outcome


def test_the_end_of_a_download_reaches_the_document_that_asked(tmp):
    del tmp

    def ended(req_id, error):
        return [7, {'type': 'gm-download', 'reqId': req_id, 'error': error},
                {'documentId': 'doc'}]

    assert _run_relay_authority('download-ends') == {
        'early': [ended(3, 'download interrupted: SERVER_FAILED')],
        'late': [ended(2, 'download interrupted: NETWORK_FAILED'),
                 ended(1, None)],
        'kept': []}


def test_a_download_url_outside_the_web_schemes_is_refused(tmp):
    # A download runs with the profile's cookies; each web scheme gets its own
    # control and filename so a gate narrowed to `https:` fails.
    del tmp
    outcome = _run_relay_authority('download-scheme')
    file_refusal, script_refusal, unparseable, https_control, http_control = (
        outcome['outcomes'])
    for refused in (file_refusal, script_refusal, unparseable):
        assert refused['threw'] is None, refused
        assert refused['responses'] == 1, refused
        assert refused['error'] == (
            'download accepts http: and https: URLs only'), refused
        assert refused['downloadId'] is None, refused
    assert outcome['downloaded'] == [
        'https://example.com/f', 'http://example.com/f'], outcome
    assert outcome['downloadedFilenames'] == ['f.bin', 'f-http.bin'], outcome
    assert outcome['downloadCalls'] == 2, outcome
    assert https_control == _answer(
        'https://example.com/f', downloadId=5001), outcome
    assert http_control == _answer(
        'http://example.com/f', downloadId=5002), outcome
