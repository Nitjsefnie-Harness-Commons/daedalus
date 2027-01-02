#!/usr/bin/env python3
"""The CDP panel (`dashboard/sections/cdp.js`) mounted in Node and driven."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dashsection_wave1 as shared  # noqa: E402
from _dashsection import section_runner  # noqa: E402

SECTION = ('sections/cdp.js',)

EXTRA = r"""
const pane = () => {
  const el = container.find('[data-role=result]');
  return [el.className, el.textContent];
};
const sent = () => REQUESTS.filter((r) => r.target === '/command')
  .map((r) => r.body);
const methods = () => container.all()
  .filter((el) => el.tag === 'datalist')[0].children.map((o) => o.value);
const polls = () => REQUESTS.filter((r) => r.target.slice(0, 7) === '/result'
  && r.target.indexOf('consume') < 0).length;
"""

TABS = ("const TABS = [{ tabId: 11, title: 'first tab',\n"
        "  url: 'https://one.example.com/one' },\n"
        "  { tabId: 22, title: '', url: 'https://two.example.com/two' }];\n"
        "drive.route('/tabs', { json: TABS });\n")

# No `errorLabel` is passed to `bindTabSelector`, so both failure paths (no
# token, `/tabs` answered with a status) return without touching the select.
NO_TOKEN = "localStorage.removeItem('daedalus-token');\n"
TABS_FAILING = ("const TABS = [{ tabId: 11, title: 'first tab',\n"
                "  url: 'https://one.example.com/one' }];\n"
                "drive.route('/tabs',"
                " { status: 500, json: { error: 'tabs unavailable' } });\n")

METHOD = '"Page.reload"'
METHOD_PADDED = '"  Page.reload  "'
METHOD_BLANK = '""'
PARAMS_BLANK = '""'
PARAMS_OBJECT = '\'{"depth": 3}\''
PARAMS_BROKEN = '"{oops"'
TAB_CHOSEN = '"22"'

ANSWER_TEXT = "answer('cdp', { result: 'frameNavigated' });\n"
ANSWER_OBJECT = ("answer('cdp', { result: { frameId: 'A1',"
                 " loaderId: 'L1' } });\n")
ANSWER_REFUSED = ("answer('cdp',"
                  " { error: 'detached before the reply' });\n")

SETTLED = ('await bounded(settle(), "after the run",'
           ' _dashnodeStepTimeoutMs);\n')

COMMON_METHODS = [
    'Page.captureScreenshot', 'Page.reload', 'Page.navigate',
    'Runtime.evaluate', 'Runtime.enable', 'DOM.getDocument',
    'DOM.querySelector', 'Network.enable', 'Network.getCookies',
    'Network.setCookie', 'Network.getResponseBody', 'Target.getTargets',
    'Emulation.setDeviceMetricsOverride',
    'Emulation.clearDeviceMetricsOverride', 'Input.dispatchMouseEvent',
    'Input.dispatchKeyEvent',
]


def _set(role, literal):
    return ('container.find("[data-role=' + role + ']").value = '
            + literal + ';\n')


def _press(method=None, params=None, tab=None):
    # Defaults resolve at call time so a case reads as the values it means.
    method = METHOD if method is None else method
    params = PARAMS_BLANK if params is None else params
    chosen = '' if tab is None else _set('tab', tab)
    return (_set('method', method) + _set('params', params) + chosen
            + 'button("RUN").click();\n')


# The loop spends its whole budget and gives up; the poll count is the budget.
NEVER_ANSWERED = ("drive.route('/result?tab=extension',"
                  " { pending: true });\n")


def scenario(body, *, setup=None, answers=(), plan=shared.COMMAND,
             by_type=True):
    # `setup` lands first: the answer table is written in the scope it defines.
    table = shared.results(*answers) if by_type else ''
    return ('(async () => {\n' + shared.SEED + shared.PRELUDE + EXTRA
            + shared.open_section(SECTION[0])
            + (TABS if setup is None else setup) + plan + table
            + shared.MOUNT + shared.SETTLE + body
            + '})().catch(leave);\n')


_run = section_runner(
    scenario, SECTION, plan=shared.COMMAND, setup=None, by_type=True)


def test_the_mount_offers_the_tabs_and_leaves_the_pane_empty(_tmp):
    # A mount that sent a CDP command would take the tab's one debugger
    # attachment (`extension/worker/cdp.js:25`) before the operator asked.
    report = _run('sectionReport({ pane: pane(), sent: sent(),'
                  ' options: container.find("[data-role=tab]")'
                  '.options.map((o) => o.textContent) });\n')
    assert report['pane'] == ['pane empty', 'no result yet.'], report
    assert report['sent'] == [], report
    assert report['options'] == ['(active tab)', '11  first tab',
                                 '22  https://two.example.com/two'], report
    assert report['unplanned'] == [], report


def test_the_tab_list_says_nothing_when_there_is_no_token(_tmp):
    # Without an `errorLabel` the select keeps the markup's `(active tab)`.
    report = _run('sectionReport({ options: container.find("[data-role=tab]")'
                  '.options.map((o) => o.textContent),\n'
                  '  pane: pane() });\n', setup=TABS + NO_TOKEN)
    assert report['options'] == ['(active tab)'], report
    assert report['pane'] == ['pane empty', 'no result yet.'], report
    assert report['unplanned'] == [], report


def test_the_tab_list_says_nothing_when_the_bridge_refuses_it(_tmp):
    # The press shows the panel still runs: an omitted tab is the active tab.
    report = _run(_press() + SETTLED + 'sectionReport({ options:'
                  ' container.find("[data-role=tab]")'
                  '.options.map((o) => o.textContent),\n'
                  '  pane: pane() });\n',
                  setup=TABS_FAILING, answers=(ANSWER_TEXT,))
    assert report['options'] == ['(active tab)'], report
    assert report['pane'][0] == 'pane flash', report
    assert report['unplanned'] == [], report


def test_the_datalist_carries_the_sixteen_common_methods_in_order(_tmp):
    # The browser offers options in DOM order, so order is part of the pin.
    report = _run('sectionReport({ methods: methods() });\n')
    assert report['methods'] == COMMON_METHODS, report


def test_the_five_result_pane_states_are_distinguishable(_tmp):
    # Invalid-JSON and runtime-error share `pane err`; only the prefix tells
    # them apart, so the prefix is asserted and not the engine's message.
    initial = _run('sectionReport({ pane: pane() });\n',
                   answers=(ANSWER_TEXT,))
    flying = _run(
        _press() + 'sectionReport({ pane: pane(), sent: sent() });\n',
        answers=(ANSWER_TEXT,))
    worked = _run(_press() + SETTLED + 'sectionReport({ pane: pane() });\n',
                  answers=(ANSWER_TEXT,))
    broken = _run(_press(params=PARAMS_BROKEN) + SETTLED
                  + 'sectionReport({ pane: pane() });\n',
                  answers=(ANSWER_TEXT,))
    refused = _run(_press() + SETTLED + 'sectionReport({ pane: pane() });\n',
                   answers=(ANSWER_REFUSED,))
    assert initial['pane'] == ['pane empty', 'no result yet.'], initial
    assert flying['pane'] == ['pane', 'running…'], flying
    assert worked['pane'] == ['pane flash', 'frameNavigated'], worked
    assert broken['pane'][0] == 'pane err', broken
    assert broken['pane'][1].startswith('invalid params JSON: '), broken
    assert refused['pane'] == ['pane err', 'detached before the reply'], \
        refused


def test_a_call_sends_the_trimmed_method_and_an_empty_params_object(_tmp):
    # An empty box is `{}`, not an absent member: "no arguments" versus
    # "nothing to send" on the bridge.
    report = _run(_press(METHOD_PADDED) + SETTLED
                  + 'sectionReport({ sent: sent(), pane: pane() });\n',
                  answers=(ANSWER_TEXT,))
    first = report['sent'][0]
    assert first['type'] == 'cdp', report
    assert first['method'] == 'Page.reload', report
    assert first['params'] == {}, report
    assert 'params' in first, report
    assert 'tabId' not in first, report
    assert report['pane'][0] == 'pane flash', report
    assert report['unplanned'] == [], report


def test_a_params_box_that_holds_json_reaches_the_command_parsed(_tmp):
    report = _run(_press(params=PARAMS_OBJECT) + SETTLED
                  + 'sectionReport({ sent: sent(), pane: pane() });\n',
                  answers=(ANSWER_TEXT,))
    assert report['sent'][0]['params'] == {'depth': 3}, report
    assert report['pane'][0] == 'pane flash', report


def test_a_chosen_tab_arrives_as_the_string_the_select_holds(_tmp):
    # Unlike `net-capture.js` and `css-injector.js`, this panel does not wrap
    # the value in `Number()`; the worker parses the string
    # (`extension/worker/cdp.js:17-18`), so the type is what is asserted.
    report = _run(_press(tab=TAB_CHOSEN) + SETTLED
                  + 'sectionReport({ sent: sent() });\n',
                  answers=(ANSWER_TEXT,))
    first = report['sent'][0]
    assert first['tabId'] == '22', report
    assert isinstance(first['tabId'], str), report


def test_a_blank_method_toasts_method_required_and_sends_nothing(_tmp):
    # The guard returns before params are read, so a stale result stays.
    report = _run(_press() + SETTLED + _press(method=METHOD_BLANK) + SETTLED
                  + 'sectionReport({ pane: pane(), toasts: toasts(),'
                    ' sent: sent().length });\n', answers=(ANSWER_TEXT,))
    assert report['toasts'] == [{'type': 'warn',
                                 'text': 'method required'}], report
    assert report['pane'] == ['pane flash', 'frameNavigated'], report
    assert report['sent'] == 1, report


def test_params_that_will_not_parse_render_the_invalid_state_and_send_nothing(
        _tmp):
    # Only the prefix is asserted: the rest is the engine's `JSON.parse`
    # message, which this suite does not state.
    report = _run(_press(params=PARAMS_BROKEN) + SETTLED
                  + 'sectionReport({ pane: pane(), sent: sent(),'
                    ' toasts: toasts() });\n', answers=(ANSWER_TEXT,))
    assert report['sent'] == [], report
    assert report['toasts'] == [], report
    assert report['pane'][0] == 'pane err', report
    assert report['pane'][1].startswith('invalid params JSON: '), report
    assert len(report['pane'][1]) > len('invalid params JSON: '), report


def test_a_bridge_failure_renders_the_pane_and_toasts_nothing(_tmp):
    # `toasts() == []` is the pin: a module that also toasted would still
    # render this pane.
    report = _run(_press() + SETTLED + 'sectionReport({ pane: pane(),'
                  ' toasts: toasts() });\n', answers=(ANSWER_REFUSED,))
    assert report['pane'] == ['pane err', 'detached before the reply'], \
        report
    assert report['toasts'] == [], report


def test_a_string_answer_reaches_the_pane_unquoted(_tmp):
    report = _run(_press() + SETTLED + 'sectionReport({ pane: pane() });\n',
                  answers=(ANSWER_TEXT,))
    assert report['pane'] == ['pane flash', 'frameNavigated'], report
    assert '"' not in report['pane'][1], report


def test_an_object_answer_reaches_the_pane_indented(_tmp):
    report = _run(_press() + SETTLED + 'sectionReport({ pane: pane() });\n',
                  answers=(ANSWER_OBJECT,))
    assert report['pane'] == ['pane flash', '{\n'
                              '  "frameId": "A1",\n'
                              '  "loaderId": "L1"\n'
                              '}'], report


def test_a_call_that_never_answers_gives_up_at_twenty_seconds(_tmp):
    # `cdp.js:70` passes `{ timeout: 20000 }`. The message names the budget
    # exactly, so it is the pin; the poll count is only an upper bound because
    # a slow runner reaches the deadline early. A fifteen-second default would
    # fail the message but not the count.
    report = _run(_press() + SETTLED
                  + 'sectionReport({ polls: polls(), pane: pane(),'
                    ' toasts: toasts() });\n',
                  plan=NEVER_ANSWERED + shared.COMMAND, by_type=False)
    assert report['pane'][1].startswith(
        'Timeout (20000ms) waiting for _cdp_1_'), report
    assert 'may still run' in report['pane'][1], report
    assert report['polls'] <= 20000 // shared.POLL_CADENCE_MS, report
    assert report['pane'][0] == 'pane err', report
    assert report['toasts'] == [], report
    assert report['unplanned'] == [], report


def test_a_bus_tab_event_repopulates_the_select_and_keeps_the_choice(_tmp):
    # Counting the `/tabs` fetches separates a registered listener from none.
    report = _run('container.find("[data-role=tab]").value = "11";\n'
                  'const before = REQUESTS.length;\n'
                  'bus.emit({ type: "tabs-synced" });\n' + SETTLED
                  + 'sectionReport({ before, after: REQUESTS.length,\n'
                    '  chosen: container.find("[data-role=tab]").value,\n'
                    '  options: container.find("[data-role=tab]")'
                    '.options.map((o) => o.textContent) });\n')
    assert report['after'] - report['before'] == 1, report
    assert report['chosen'] == '11', report
    assert report['options'] == ['(active tab)', '11  first tab',
                                 '22  https://two.example.com/two'], report
    assert report['unplanned'] == [], report


def test_a_call_for_a_closed_tab_is_not_sent(_tmp):
    report = _run(_set('tab', '"11"') + 'TABS.shift();\n'
                  'bus.emit({ type: "tab-unregistered" });\n' + SETTLED
                  + _press() + SETTLED
                  + 'sectionReport({ pane: pane(), sent: sent() });\n',
                  answers=(ANSWER_TEXT,))
    assert report['sent'] == [], report
    assert report['pane'] == [
        'pane err', 'The chosen tab is closed. Choose again.'], report
