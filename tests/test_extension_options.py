#!/usr/bin/env python3
"""What the options page says about the bridge it is given."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _noderun import run_node_program  # noqa: E402
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402
from _stream_fake import require_node  # noqa: E402

PAGE = r"""
const vm = require('vm');
const [source, status, nextServer] = process.argv.slice(1);
const stored = { 'daedalus-token': 'tok', 'daedalus-browser': 'b1',
  'daedalus-server': 'http://127.0.0.1:1' };
const elements = {};
const element = (id) => (elements[id] ??= {
  value: '', addEventListener(_type, run) { this.click = run; } });
const asked = [];
const local = {
  get(_keys, done) { return done ? done(stored) : Promise.resolve(stored); },
  set(entries, done) { Object.assign(stored, entries); done(); },
};
vm.runInNewContext(require('fs').readFileSync(source, 'utf8'), {
  document: { getElementById: element }, chrome: { storage: { local } },
  fetch: async (url, { headers }) => {
    asked.push([url, headers]);
    if (status === '0') throw new Error('refused');
    return { ok: status === '200', status: Number(status),
      json: async () => [] };
  },
}, { filename: source });
const shown = () => new Promise((done) => setImmediate(
  () => done(elements.status.textContent)));
(async () => {
  const opened = await shown();
  if (nextServer !== undefined) elements.server.value = nextServer;
  elements.save.click();
  console.log(JSON.stringify({ opened, saved: await shown(), asked, stored: stored['daedalus-server'] }));
})();
"""


def test_the_page_says_when_another_browser_has_the_token(_tmp):
    in_use = 'Another browser is connected with this token.'
    for status, opened, saved in (
            (200, 'Token: tok...', 'Connected — token saved'),
            (401, 'Token: tok...', 'The bridge refused this token;'),
            (409, in_use, in_use),
            (503, 'Token: tok...', 'Server unreachable: 503'),
            (0, 'Token: tok...', 'Server unreachable: Error: refused')):
        ran = run_node_program(
            require_node(), PAGE,
            [str(EXTENSION_ROOT / 'options.js'), str(status)], ROOT)
        assert ran.returncode == 0, ran.stderr
        said = json.loads(ran.stdout)
        assert said['opened'].startswith(opened), (status, said)
        assert said['saved'].startswith(saved), (status, said)
        assert said['asked'] == [['http://127.0.0.1:1/tabs', {
            'Authorization': 'Bearer tok', 'X-Daedalus-Browser': 'b1'}]] * 2


def test_missing_scheme_keeps_stored_server(_tmp):
    ran = run_node_program(
        require_node(), PAGE,
        [str(EXTENSION_ROOT / 'options.js'), '200', '127.0.0.1:8081'], ROOT)
    assert ran.returncode == 0, ran.stderr
    said = json.loads(ran.stdout)
    assert said['saved'] == 'The address needs http:// or https://'
    assert said['stored'] == 'http://127.0.0.1:1'
    assert len(said['asked']) == 1
