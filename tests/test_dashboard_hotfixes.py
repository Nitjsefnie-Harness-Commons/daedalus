#!/usr/bin/env python3
"""The hotfix panel's form and edit buttons, run in a Node DOM."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dashnode  # noqa: E402
from _repo import ROOT  # noqa: E402

_DOM = _dashnode.DOM

_HOTFIX_HARNESS = _DOM + r"""
(async () => {
const SCOPE = '*://*.example.com/*';
const commands = [];
let listed = { version: '1.0', fixes: [
  { id: 'scoped', ts: 1750000000000, code: 'console.log(1)', match: SCOPE,
    lastRun: 1750000000000, lastError: 'broken fix',
    lastErrorAt: 1750000000000 },
  { id: 'bare', ts: 1750000000000, code: 'console.log(2)' },
] };
let envelope;
globalThis.fetch = async (target, init = {}) => {
  if (target === '/command') {
    const command = JSON.parse(init.body);
    commands.push(command);
    const answers = {
      'list-hotfixes': () => listed,
      'store-hotfix': () => ({ stored: command.fixId, total: 1,
        permanent: command.permanent,
        match: command.match || (command.clearScope ? null : SCOPE) }),
    };
    envelope = {
      id: command.id, deliveryId: 'delivery-' + commands.length,
      resultGeneration: 'generation-' + commands.length,
      result: answers[command.type](), error: null, world: 'extension',
    };
    return jsonResponse({ ok: true, did: envelope.deliveryId });
  }
  if (target.startsWith('/result?')) {
    return jsonResponse({ ...envelope, consumed: true });
  }
  throw new Error('unexpected request ' + target);
};
phase('dashboard module import started');
const { mount } = await bounded(
  import(pathToFileURL(process.argv[1]).href),
  'dashboard module import', _dashnodeStepTimeoutMs,
);
phase('dashboard module imported');
phase('dashboard call started');
const container = new El('div');
mount(container, { on() {} });
function rowFor(id) {
  return container.find('[data-role=list]').all().find(
    (el) => el.tag === 'tr' && el.textContent.includes(id));
}
function scopeCell(id) {
  return rowFor(id).all().find((el) => el.tag === 'td' && el.className
    .includes('scope'));
}
function clickEdit(id) {
  rowFor(id).byText('edit').click();
}
// An armed button answers its first click by arming and un-arming itself on
// a timer, so a click is what a browser's pending timer would not allow. The
// callbacks held back are reported: a button that armed nothing scheduled
// nothing, and a control that does not arm is not the one under test.
function clickArmed(id, label) {
  const immediate = globalThis.setTimeout;
  const held = [];
  globalThis.setTimeout = (callback) => { held.push(callback); return 0; };
  const button = rowFor(id).byText(label);
  button.click();
  globalThis.setTimeout = immediate;
  // A control that answers the first click did not arm, and it is not the
  // control under test. Stop here, naming it, rather than let the run
  // escalate through the outer backstop and report a timeout instead.
  if (!held.length) {
    throw new Error(label + ' armed nothing: the control is not armed');
  }
  button.click();
  return held;
}
function form() {
  return {
    match: container.find('[data-role=match]').value,
    id: container.find('[data-role=id]').value,
  };
}
await bounded(settle(), 'initial load', _dashnodeStepTimeoutMs);
const rendered = {
  rows: [rowFor('scoped').textContent, rowFor('bare').textContent],
  scoped: scopeCell('scoped').textContent,
  bare: scopeCell('bare').textContent,
};
const headers = container.find('[data-role=list]').all()
  .filter((el) => el.tag === 'th')
  .map((el) => el.textContent.trim());
const rowLabels = {};
for (const id of ['scoped', 'bare']) {
  rowLabels[id] = rowFor(id).all()
    .filter((el) => el.tag === 'button').map((el) => el.textContent);
}
clickEdit('scoped');
await bounded(settle(), 'edit a scoped fix', _dashnodeStepTimeoutMs);
const scopedForm = form();
container.find('[data-role=store]').click();
await bounded(settle(), 'store an edited fix', _dashnodeStepTimeoutMs);
listed = { version: '1.0', fixes: [
  { id: 'bare', ts: 1750000000000, code: 'console.log(2)' },
] };
container.find('[data-role=refresh]').click();
await bounded(settle(), 'refresh onto an unscoped fix',
               _dashnodeStepTimeoutMs);
clickEdit('bare');
await bounded(settle(), 'edit an unscoped fix', _dashnodeStepTimeoutMs);
const bareForm = form();
container.find('[data-role=store]').click();
await bounded(settle(), 'store an unscoped fix', _dashnodeStepTimeoutMs);
listed = { version: '1.0', fixes: [
  { id: 'scoped', ts: 1750000000000, code: 'console.log(1)', match: SCOPE },
] };
container.find('[data-role=refresh]').click();
await bounded(settle(), 'refresh onto the scoped fix again',
               _dashnodeStepTimeoutMs);
const armedTimers = clickArmed('scoped', 'clear scope');
await bounded(settle(), 'clear a scope', _dashnodeStepTimeoutMs);
clickEdit('scoped');
container.find('[data-role=match]').value = '';
container.find('[data-role=store]').click();
await bounded(settle(), 'store an emptied scope', _dashnodeStepTimeoutMs);
container.find('[data-role=id]').value = 'typed';
container.find('[data-role=store]').click();
await bounded(settle(), 'store a typed id', _dashnodeStepTimeoutMs);
const said = document.body.all().filter(
  (el) => el.className.startsWith('chip ')).map((el) => el.textContent);
phase('dashboard call settled');
process.stdout.write(JSON.stringify({
  rendered, headers, said, rowLabels, armedTimers, scopedForm, bareForm,
  commands: commands.filter((c) => c.type === 'store-hotfix'),
}));
phase('dashboard harness finished');
})().catch(leave);
"""


def _hotfix_scope(_tmp):
    harness = _dashnode.DashboardNodeHarness(
        _HOTFIX_HARNESS, bounded_steps=11, module=True, arguments=(
            ROOT / 'dashboard' / 'sections' / 'hotfixes.js',))
    return json.loads(_dashnode.run_dashboard_node(harness).stdout)


def test_the_hotfix_edit_action_keeps_the_scope_the_operator_set(_tmp):
    # An edit that does not refill the scope silently widens the fix to every
    # site.
    seen = _hotfix_scope(_tmp)

    assert seen['scopedForm']['id'] == 'scoped', seen
    assert seen['commands'][0]['fixId'] == 'scoped', seen
    assert seen['scopedForm']['match'] == '*://*.example.com/*', seen
    assert seen['commands'][0]['match'] == '*://*.example.com/*', seen


def test_a_hotfix_stored_without_a_scope_reads_as_having_none(_tmp):
    # Without the unscoped row, the first test would pass against a panel that
    # shows the same thing either way.
    seen = _hotfix_scope(_tmp)

    assert seen['rendered']['scoped'] == '*://*.example.com/*', seen
    assert seen['rendered']['bare'] == '—', seen
    assert seen['bareForm']['match'] == '', seen
    # Absent travels as absent: the extension refuses an empty pattern as
    # unparseable.
    assert 'match' not in seen['commands'][1], seen


def test_the_row_removes_a_scope_without_rewriting_the_code(_tmp):
    # The command carries the code the row shows, because a store refuses a fix
    # with none.
    seen = _hotfix_scope(_tmp)

    clear = seen['commands'][2]
    assert 'clear scope' in seen['rowLabels']['scoped'], seen
    # One arming click, so one un-arming callback; the second click ran the
    # handler.
    assert len(seen['armedTimers']) == 1, seen
    assert 'clear scope' not in seen['rowLabels']['bare'], seen
    assert clear['fixId'] == 'scoped', seen
    assert clear['code'] == 'console.log(1)', seen
    assert clear['clearScope'] is True, seen
    # Absent means "keep", so the panel must send clearScope or the extension
    # keeps the scope.
    assert 'match' not in clear, seen
    assert seen['commands'][0]['match'] == '*://*.example.com/*', seen
    assert 'match' not in seen['commands'][1], seen


def test_an_emptied_scope_is_removed_and_a_kept_one_is_named(_tmp):
    seen = _hotfix_scope(_tmp)

    emptied, typed = seen['commands'][3:]
    assert emptied['clearScope'] is True, seen
    assert 'match' not in emptied, seen
    assert seen['said'][-2] == 'stored scoped', seen
    # Nothing loaded says what an id typed by hand had for a scope.
    assert 'clearScope' not in typed, seen
    assert seen['said'][-1].startswith(
        'stored typed; its scope *://*.example.com/* stays'), seen


def test_the_scope_column_carries_a_header(_tmp):
    # Every other control reads the scope by its cell class, which a header row
    # lacks, so only this pins the `scope` <th>.
    seen = _hotfix_scope(_tmp)

    assert 'scope' in seen['headers'], seen


def test_a_row_shows_the_last_error_of_its_fix(_tmp):
    scoped, bare = _hotfix_scope(_tmp)['rendered']['rows']
    assert ': broken fix' in scoped, scoped
    assert 'error' not in bare, bare
