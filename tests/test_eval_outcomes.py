#!/usr/bin/env python3
"""What a script answers, alike on every channel that can run it."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _deliveries import real_eval, real_ext_command  # noqa: E402
from _noderun import run_node_program  # noqa: E402
from _realbrowser import (BrowserEnvironmentSkipped,  # noqa: E402
                          eval_page_server, real_extension_page)
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402
from _stream_fake import require_node  # noqa: E402

REQUIRES = 'Chromium and Node'
ALLOWED_SKIPS = (BrowserEnvironmentSkipped,)
NO_REASON = 'the script failed without a reason'
BROWSER_PAGE = ('The tab shows chrome://version/, a page of the browser'
                ' itself, which Chrome closes to extensions: ')
CASES = (
    ('Promise.resolve(5)', 5, None),
    ('return Promise.resolve(5)', 5, None),
    ('const five = await Promise.resolve(5);\nreturn five  // it', 5, None),
    ('const five = 5;\nreturn five  // it', 5, None),
    ('return 5  // it', 5, None),
    ('return Promise.reject("refused")', None, 'refused'),
    ('await Promise.reject(0)', None, '0'),
    ('await Promise.reject()', None, NO_REASON),
    ('await Promise.reject("")', None, NO_REASON),
    ('(() => { throw undefined; })()', None, NO_REASON),
)

# `page.js` names no value, so these run on the other two channels alone.
NO_FORM = ', which has no JSON form'
NAMED: tuple = (
    ('new TypeError("x")', {'note': 'the error "TypeError: x"' + NO_FORM}),
    ('NaN', {'note': 'the number NaN' + NO_FORM}),
    ('10n', {'note': 'the bigint 10' + NO_FORM}),
    ('() => 1', {'note': 'a function' + NO_FORM}),
    ('let u = 1; (async () => { await 0; return u; })()', {'result': 1}),
    # The page's own channel cannot answer the value, and says so.
    ('const five = await 5; five', {'cdp': {'result': 5}, 'page-main': {
        'note': 'undefined; a script with `await` outside a function answers '
                'only what it returns on this page'}}),
)
ANSWERS: tuple = NAMED + (
    ('document.title; // return, await', {'result': 'TITLE'}),
    ('let t = "await"; (() => { return t; })()', {'result': 'await'}),
    ('if (true) return 7', {'result': 7}),
    ('null', {'result': None}),
    ('undefined', {}),
    ('new Date(0)', {'result': '1970-01-01T00:00:00.000Z'}),
    ('new Uint8Array(1)', {'result': {'0': 0}}),
    ('[{}]', {'result': [{}]}),
    ('document.body', {'note': 'a <body> element' + NO_FORM}),
    ('document', {'note': 'a value of type HTMLDocument' + NO_FORM}),
    ('document.querySelectorAll("body")',
     {'note': 'a value of type NodeList' + NO_FORM}),
    ('Promise.resolve(new Map([[1, 2]]))',
     {'note': 'a value of type Map' + NO_FORM}),
    # A page that replaced its document keeps the relay of its GM calls.
    ('await GM.setValue("k", 5)', {'cdp': {}, 'page-main': {}}),
    ('document.open(); document.write("<p>n</p>"); document.close(); 1',
     {'result': 1}),
    ('await GM.getValue("k")', {'result': 5}),
)

# `main` calls the injected function; `relay` and `blob` post to page.js, the
# latter on a page whose policy leaves only its script element.
_PROGRAM = r"""
const fs = require('fs');
const vm = require('vm');
const [root, payload] = process.argv.slice(1);
const { codes, named } = JSON.parse(payload);
function load(files, globals) {
  const context = vm.createContext({ performance, setTimeout, clearTimeout,
    MutationObserver: class { observe() {} }, ...globals });
  context.window = context;
  for (const file of files) {
    vm.runInContext(fs.readFileSync(root + file, 'utf8'), context,
      { filename: root + file });
  }
  return context;
}
const event = { addListener() {} };
let held;
let posted;
// Its one tab is a page of the browser, which Chrome will not load again.
const main = load(['config', 'registry', 'cdp', 'evaluate'].map(
  (name) => `/worker/${name}.js`), {
  DEFAULT_SERVER: '', _stamp() {}, _timingFor() {}, bridgeHeaders() {},
  fetch: async (_url, init) => {
    posted = JSON.parse(init.body);
    return { ok: true };
  },
  chrome: {
    storage: { onChanged: event },
    tabs: { onUpdated: event, onCreated: event, onRemoved: event,
      onReplaced: event,
      get: async () => ({ discarded: true, url: 'chrome://version/' }),
      reload: async () => { throw new Error('no reload'); } },
    debugger: { sendCommand: async (_target, _method, params) => {
      main.held = held;
      return { result: { value: vm.runInContext(
        `(${params.functionDeclaration}).call(held)`, main) } };
    } },
  },
});
// The remote object the debugger answers for a script's value.
function viaCdp(code) {
  held = vm.runInContext(code, main);
  const type = typeof held;
  return main._cdpSettle(7, type === 'number' || type === 'bigint'
    ? { type, unserializableValue: held + (type === 'bigint' ? 'n' : '') }
    : { type, objectId: 'held' });
}
function relay(forbidden) {
  const listeners = [];
  let answered;
  const context = load(['/page.js'], {
    addEventListener: (_type, listener) => listeners.push(listener),
    postMessage: (message) => answered?.(message),
    Blob: class { constructor(parts) { this.text = parts.join(''); } },
    URL: { createObjectURL: (blob) => blob, revokeObjectURL() {} },
    document: {
      addEventListener() {}, removeEventListener() {},
      createElement: () => ({ remove() {} }),
      head: { appendChild: (script) => {
        vm.runInContext(script.src.text, context);
        script.onload();
      } },
    },
  });
  if (forbidden) {
    vm.runInContext("eval = Function = function () {"
      + " throw new EvalError('unsafe-eval'); };", context);
  }
  return (code) => new Promise((resolve) => {
    answered = resolve;
    const data = { direction: 'daedalus-eval', relayId: 'r', code };
    const source = vm.runInContext('window', context);
    for (const listener of listeners) listener({ source, data });
  });
}
(async () => {
  const runs = { main: (code) => main._executeMainWorldEval(code),
    relay: relay(false), blob: relay(true) };
  const out = {};
  for (const [name, run] of Object.entries(runs)) {
    out[name] = [];
    for (const code of codes) {
      const { r = null, e = null } = await run(code);
      out[name].push([code, r, e]);
    }
  }
  const detached = main._executeMainWorldEval(
    'new Promise(() => {})', false, true);
  out.detached = typeof detached.then;
  out.named = { 'page-main': [], cdp: [] };
  for (const code of named) {
    const { r = null, note = null } = await runs.main(code);
    out.named['page-main'].push([r, note]);
    // The debugger itself waits for a promise.
    if (!code.includes('await')) {
      const { value = null, note: told } = await viaCdp(code);
      out.named.cdp.push([value, told]);
    }
  }
  await main.handleEval({ code: '1', chromeTab: 7, _execution:
    main._executionContext({ id: 'browser' }) });
  out.error = posted.error;
  process.stdout.write(JSON.stringify(out), () => process.exit(0));
})();
"""


def test_a_script_answers_alike_in_the_page_and_through_the_relay(tmp):
    del tmp
    done = run_node_program(
        require_node(), _PROGRAM, [str(EXTENSION_ROOT)], cwd=ROOT,
        payload=json.dumps({'codes': [case[0] for case in CASES],
                            'named': [code for code, _told in NAMED]}))
    assert done.returncode == 0, (done.returncode, done.stderr)
    out = json.loads(done.stdout)
    # A hotfix's promise runs on without holding the fixes after it.
    assert out.pop('detached') == 'undefined', out
    assert out.pop('error') == BROWSER_PAGE + 'no reload', out
    for channel, answers in out.pop('named').items():
        told = [answer.get(channel, answer) for code, answer in NAMED
                if channel == 'page-main' or 'await' not in code]
        assert answers == [[answer.get('result'), answer.get('note')]
                           for answer in told], (channel, answers)
    for channel, answers in out.items():
        assert answers == [list(case) for case in CASES], (channel, answers)


def test_a_script_answers_alike_on_a_page_with_a_strict_policy(tmp):
    for path, world in (('/plain.html', 'page-main'), ('/strict.html', 'cdp')):
        token = 'outcometok'
        root = Path(tmp) / world
        root.mkdir()
        with _util.bridge(root, env={
                'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
                'DAEDALUS_MCP_PORT': '0'}) as (bridge, _docroot), \
                eval_page_server() as pages, \
                real_extension_page(root, bridge, token,
                                    pages + path) as (_node, _page, tab):
            for code, value, error in CASES:
                answer = real_eval(bridge, token, tab, 'outcome', code)
                assert answer.get('world') == world, answer
                if error is None:
                    assert answer.get('error') is None, (code, answer)
                    assert answer.get('result') == value, (code, answer)
                elif error != NO_REASON or world != 'cdp':
                    assert error == answer['error'], (code, answer)
                else:
                    assert answer['error'].startswith('Uncaught'), answer
            title = real_eval(
                bridge, token, tab, 'outcome', 'document.title')['result']
            for code, expected in ANSWERS:
                answer = real_eval(bridge, token, tab, 'outcome', code)
                told = {key: answer[key] for key in ('result', 'note')
                        if key in answer}
                expected = expected.get(world, expected)
                if expected.get('result') == 'TITLE':
                    expected = {'result': title}
                assert answer['error'] is None, (code, answer)
                assert told == expected, (code, world, answer)


def test_an_error_on_a_page_of_the_browser_names_it(tmp):
    token = 'browserpagetok'
    with _util.bridge(tmp, env={
            'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
            'DAEDALUS_MCP_PORT': '0'}) as (bridge, _docroot), \
            eval_page_server() as pages, \
            real_extension_page(tmp, bridge, token, pages + '/plain.html'):
        def run(kind, **fields):
            return real_ext_command(
                bridge, token, 'page', {'type': kind, **fields})
        tab = run('open-tab', url='chrome://version')['result']['tabId']
        for answer in (real_eval(bridge, token, tab, 'page', '1'),
                       run('screenshot', tabId=tab)):
            assert answer['error'].startswith(BROWSER_PAGE), answer
