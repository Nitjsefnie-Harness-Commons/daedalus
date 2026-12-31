#!/usr/bin/env python3
"""extension/worker/capture.js: whose picture is taken, and when."""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _noderun import run_node_program  # noqa: E402
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402

# A virtual clock: a timer advances it once every immediate has run.
_CAPTURE = r"""
const fs = require('fs');
const vm = require('vm');
const [root, planText] = process.argv.slice(1);
const plan = JSON.parse(planText);
const tabs = new Map([[1, { id: 1, windowId: 9, active: true }],
  [2, { id: 2, windowId: 9, active: false, discarded: plan.discarded }]]);
const taken = [];
const posted = [];
const timers = new Map();
let now = 1e12;
let painted = 1;
let timerId = 0;
let captures = 0;
const turn = () => new Promise((resolve) => setImmediate(resolve));
const active = () => [...tabs.values()].find((tab) => tab.active);
const context = vm.createContext({
  Date: { now: () => now },
  chrome: {
    windows: { get: async () => ({ state: plan.state || 'normal' }) },
    scripting: { executeScript: async ({ target }) => {
      if (plan.unscriptable) throw new Error('Cannot access the page');
      if (plan.silent) return new Promise(() => {});
      await turn();
      painted = target.tabId;
    } },
    tabs: {
      query: async () => [{ ...active() }],
      get: async (id) => ({ ...tabs.get(id), url: 'tab ' + id, title: '' }),
      update: async (id) => {
        for (const tab of tabs.values()) tab.active = tab.id === id;
        await turn();
      },
      captureVisibleTab: async () => {
        if (captures++ < (plan.hangs || 0)) return new Promise(() => {});
        if (taken.filter((at) => now - at < 1000).length >= 2) {
          throw new Error('MAX_CAPTURE_VISIBLE_TAB_CALLS_PER_SECOND');
        }
        taken.push(now);
        for (let i = 0; i < 5; i++) await turn();
        if (active().discarded) return 'data:image/png;base64,blank';
        return `data:image/png;base64,tab${active().id}/${painted}`;
      },
    },
  },
  fetch: async (_url, init) => ({
    ok: true, status: 200,
    json: async () => ({ path: JSON.parse(init.body).data }),
  }),
  setTimeout: (run, ms) => { timers.set(++timerId, [now + ms, run]);
    return timerId; },
  clearTimeout: (id) => timers.delete(id),
  postResult: async (execution, result, error) => {
    posted[execution.id] = error || `${result.path} ${result.tabUrl}`;
  },
  TextEncoder,
  _wakeTab: async (id) => { tabs.get(id).discarded = false; },
});
for (const name of ['util.js', 'evaluate.js', 'capture.js']) {
  vm.runInContext(fs.readFileSync(root + '/' + name, 'utf8'), context,
    { filename: root + '/' + name });
}
(async () => {
  let open = plan.shots.length;
  for (const [id, tabId] of plan.shots.entries()) {
    context.cmd = { id, tabId, _execution: {
      id, resultRoute: { serverUrl: '', token: 't' } } };
    vm.runInContext('handleScreenshot(cmd)', context).then(() => { open--; });
    for (let i = 0; i < plan.apart; i++) await turn();
  }
  while (open) {
    for (let i = 0; i < 20; i++) await turn();
    const [next] = [...timers].sort((a, b) => a[1][0] - b[1][0]);
    if (!open || !next) continue;
    timers.delete(next[0]);
    now = Math.max(now, next[1][0]);
    next[1][1]();
  }
  process.stdout.write(JSON.stringify(posted));
})();
"""


def _captures(*shots, apart=1, **plan):
    node = shutil.which('node')
    assert node, 'node is required to execute the capture module'
    done = run_node_program(
        node, _CAPTURE, [str(EXTENSION_ROOT / 'worker')], cwd=ROOT,
        payload=json.dumps({'shots': shots, 'apart': apart, **plan}))
    assert done.returncode == 0, (done.returncode, done.stderr)
    return json.loads(done.stdout)


def test_overlapping_captures_of_a_background_tab_all_show_it(tmp):
    # Read before its turn, tab 2 can look active while another capture has it
    # in front.
    del tmp
    for apart in range(1, 9):
        assert _captures(2, 2, apart=apart) == ['tab2/2 tab 2'] * 2, apart


def test_a_discarded_tab_is_loaded_before_its_picture_is_taken(tmp):
    del tmp
    assert _captures(2, discarded=True) == ['tab2/2 tab 2']


def test_captures_in_a_row_keep_to_the_two_a_second_chrome_allows(tmp):
    del tmp
    assert _captures(*[1] * 5) == ['tab1/1 tab 1'] * 5


def test_a_page_that_cannot_report_a_paint_is_captured_as_it_stands(tmp):
    del tmp
    for hold in ('unscriptable', 'silent'):
        assert _captures(2, **{hold: True}) == ['tab2/1 tab 2'], hold


def test_a_capture_that_cannot_end_is_refused_and_later_ones_go_on(tmp):
    del tmp
    first, second = _captures(1, 1, hangs=1)
    assert 'minimized or hidden timed out after 8000 ms' in first, first
    assert second == 'tab1/1 tab 1', second
    assert _captures(2, state='minimized') == [
        'The window of this tab is minimized; restore it first']
