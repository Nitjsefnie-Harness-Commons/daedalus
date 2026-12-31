#!/usr/bin/env python3
"""What a script answers, alike on every channel that can run it."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _deliveries import real_eval  # noqa: E402
from _noderun import run_node_program  # noqa: E402
from _realbrowser import (BrowserEnvironmentSkipped,  # noqa: E402
                          eval_page_server, real_extension_page)
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402
from _stream_fake import require_node  # noqa: E402

REQUIRES = 'Chromium and Node'
ALLOWED_SKIPS = (BrowserEnvironmentSkipped,)
NO_REASON = 'the script failed without a reason'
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

# `main` calls the injected function; `relay` and `blob` post to page.js, the
# latter on a page whose policy leaves only its script element.
_PROGRAM = r"""
const fs = require('fs');
const vm = require('vm');
const [root, codesText] = process.argv.slice(1);
function load(file, globals) {
  const context = vm.createContext({ performance, setTimeout, ...globals });
  context.window = context;
  vm.runInContext(fs.readFileSync(root + file, 'utf8'), context,
    { filename: root + file });
  return context;
}
const main = load('/worker/evaluate.js', {});
function relay(forbidden) {
  const listeners = [];
  let answered;
  const context = load('/page.js', {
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
    for (const code of JSON.parse(codesText)) {
      const { r = null, e = null } = await run(code);
      out[name].push([code, r, e]);
    }
  }
  const detached = main._executeMainWorldEval(
    'new Promise(() => {})', false, true);
  out.detached = typeof detached.then;
  process.stdout.write(JSON.stringify(out), () => process.exit(0));
})();
"""


def test_a_script_answers_alike_in_the_page_and_through_the_relay(tmp):
    del tmp
    done = run_node_program(
        require_node(), _PROGRAM, [str(EXTENSION_ROOT)], cwd=ROOT,
        payload=json.dumps([code for code, _value, _error in CASES]))
    assert done.returncode == 0, (done.returncode, done.stderr)
    out = json.loads(done.stdout)
    # A hotfix's promise runs on without holding the fixes after it.
    assert out.pop('detached') == 'undefined', out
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
