#!/usr/bin/env python3
"""The block-rules panel's form and buttons, run over the real api.js and
_util.js in a Node DOM."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dashsection_wave1 as shared  # noqa: E402
from _dashsection import section_runner  # noqa: E402

SECTION = ('sections/block-rules.js',)

ANSWER_RULES = "answer('list-block-rules', { result: RULES });\n"
ANSWER_UNBLOCK = "answer('unblock-requests', { result: {} });\n"
ANSWER_BLOCK = "answer('block-requests', { result: { ruleId: 42 } });\n"
ANSWER_EMPTY = "answer('list-block-rules', { result: [] });\n"
ANSWER_NO_RULE = "answer('block-requests', { result: {} });\n"
ANSWER_REJECTED = "answer('block-requests', { error: 'rule rejected' });\n"

RULES = (
    "const RULES = [{ id: 7, condition: { urlFilter: '*/ads/*' } },\n"
    "  { id: 8, condition: { urlFilter: '*/pixel/*', tabIds: [3, 4] } },\n"
    "  { id: 9 }];\n"
)

REFUSED = "drive.route('/command', { status: 503, error: 'bridge down' });\n"


def scenario(body, *, setup='', answers=(), plan=shared.COMMAND):
    # `setup` lands first because the answer table is written in the scope
    # `setup` defines.
    return ('(async () => {\n' + shared.SEED + shared.PRELUDE
            + shared.open_section(SECTION[0]) + setup + plan
            + shared.results(*answers)
            + 'const sub = new El("span");\n'
            + 'drive.selector("#s06 [data-sub]", sub);\n'
            + shared.MOUNT + shared.SETTLE + body
            + '})().catch(leave);\n')


_run = section_runner(scenario, SECTION, plan=shared.COMMAND, setup='')


def test_the_mount_lists_rules_and_carries_no_field_of_its_own(_tmp):
    # A `tabId` defaulted onto the list command would scope the list itself to
    # one tab.
    report = _run('sectionReport({ sub: sub.textContent,\n'
                  '  head: headers(container.find("[data-role=list]")),\n'
                  '  rows: rowTexts(container.find("[data-role=list]")) });\n',
                  setup=RULES, answers=(ANSWER_RULES,))
    assert shared.types(report) == ['list-block-rules'], report
    body = shared.commands(report)[0]
    assert sorted(body) == ['id', 'tab', 'token', 'type'], report
    assert body['tab'] == 'extension', report
    assert report['sub'] == '3 active', report
    assert report['head'] == ['id', 'pattern', 'tabs', ''], report
    assert [row[:3] for row in report['rows'][1:]] == [
        ['7', '*/ads/*', 'all'],
        ['8', '*/pixel/*', '3,4'],
        ['9', '', 'all'],
    ], report
    assert report['unplanned'] == [], report


def test_the_counter_is_written_before_the_empty_check(_tmp):
    report = _run('sectionReport({ sub: sub.textContent,\n'
                  '  list: container.find("[data-role=list]")'
                  '.textContent });\n',
                  answers=(ANSWER_EMPTY,))
    assert report['sub'] == '0 active', report
    assert report['list'] == 'no active block rules.', report


def test_the_refresh_button_re_sends_the_same_bare_command(_tmp):
    report = _run('button("refresh").click();\n'
                  'await bounded(settle(), "after the refresh",'
                  ' _dashnodeStepTimeoutMs);\n'
                  'sectionReport({ sub: sub.textContent });\n',
                  setup=RULES, answers=(ANSWER_RULES,))
    assert shared.types(report) == ['list-block-rules', 'list-block-rules'], \
        report
    assert sorted(shared.commands(report)[1]) == [
        'id', 'tab', 'token', 'type'], report
    assert report['sub'] == '3 active', report


def test_a_result_that_is_not_an_array_renders_the_empty_state(_tmp):
    report = _run('sectionReport({ sub: sub.textContent,\n'
                  '  list: container.find("[data-role=list]")'
                  '.textContent });\n',
                  answers=("answer('list-block-rules',"
                           " { result: { not: 'an array' } });\n",))
    assert report['sub'] == '0 active', report
    assert report['list'] == 'no active block rules.', report


def test_adding_a_rule_sends_the_trimmed_pattern_and_the_typed_tab_id(
        _tmp):
    # A typed `0` is a tab id and must be sent despite being falsy.
    report = _run('container.find("[data-role=pat]").value = "  */ads/*  ";\n'
                  'container.find("[data-role=tid]").value = "0";\n'
                  'button("ADD").click();\n'
                  'await bounded(settle(), "after the add",'
                  ' _dashnodeStepTimeoutMs);\n'
                  'sectionReport({ toasts: toasts(),\n'
                  '  sub: sub.textContent });\n',
                  setup=RULES,
                  answers=(ANSWER_RULES, ANSWER_BLOCK))
    assert shared.types(report) == ['list-block-rules', 'block-requests',
                                    'list-block-rules'], report
    added = shared.commands(report)[1]
    assert added['pattern'] == '*/ads/*', report
    assert added.get('tabId') == 0, report
    assert added['type'] == 'block-requests', report
    assert report['toasts'] == [{'type': 'ok', 'text': 'added rule 42'}], \
        report
    assert report['sub'] == '3 active', report
    assert report['unplanned'] == [], report


def test_adding_with_the_tab_id_input_blank_omits_the_field(_tmp):
    # A blank tab id means all tabs, expressed by the field's absence; a
    # `tabId: 0` default would aim at one tab.
    report = _run('container.find("[data-role=pat]").value = "*/ads/*";\n'
                  'container.find("[data-role=tid]").value = "";\n'
                  'button("ADD").click();\n'
                  'await bounded(settle(), "after the add",'
                  ' _dashnodeStepTimeoutMs);\n'
                  'sectionReport({ toasts: toasts() });\n',
                  setup=RULES,
                  answers=(ANSWER_RULES, ANSWER_NO_RULE))
    added = shared.commands(report)[1]
    assert added['pattern'] == '*/ads/*', report
    assert 'tabId' not in added, report
    assert report['toasts'] == [{'type': 'ok', 'text': 'added rule'
                                 ' undefined'}], report


def test_an_empty_pattern_toasts_and_sends_nothing(_tmp):
    # The guard is on the trimmed pattern, so spaces alone count as empty.
    report = _run('container.find("[data-role=pat]").value = "   ";\n'
                  'container.find("[data-role=tid]").value = "5";\n'
                  'button("ADD").click();\n'
                  'await bounded(settle(), "after the refused add",'
                  ' _dashnodeStepTimeoutMs);\n'
                  'sectionReport({ toasts: toasts(),\n'
                  '  sub: sub.textContent });\n',
                  setup=RULES,
                  answers=(ANSWER_RULES, ANSWER_NO_RULE))
    assert shared.types(report) == ['list-block-rules'], report
    assert report['toasts'] == [{'type': 'warn',
                                 'text': 'pattern required'}], report
    assert len(report['requests']) == 3, report
    assert report['sub'] == '3 active', report


def test_a_failed_bridge_renders_the_error_pane(_tmp):
    # One `catch` wraps all of `sectionLoad()`, so the rows are gone and the
    # counter never moved.
    report = _run('const list = container.find("[data-role=list]");\n'
                  'sectionReport({ sub: sub.textContent,\n'
                  + '  list: list.textContent,\n'
                  + '  pane: list.all().some((el) => '
                    'hasClass(el, "pane err")) });\n',
                  answers=(ANSWER_EMPTY,), plan=REFUSED)
    assert report['pane'] is True, report
    assert report['list'] == 'HTTP 503: bridge down', report
    assert report['sub'] == '', report
    # A refused PUT never opens a command window, so no poll was made.
    assert shared.legs(report)['poll'] == [], report
    assert report['unplanned'] == [], report


def test_a_failed_add_toasts_and_does_not_reload(_tmp):
    # A reload after a rejected rule would erase the rules or blank the host.
    report = _run('const list = container.find("[data-role=list]");\n'
                  'const before = list.textContent;\n'
                  'container.find("[data-role=pat]").value = "*/ads/*";\n'
                  'button("ADD").click();\n'
                  'await bounded(settle(), "after the failed add",'
                  ' _dashnodeStepTimeoutMs);\n'
                  'sectionReport({ toasts: toasts(), before,\n'
                  '  after: list.textContent, sub: sub.textContent });\n',
                  setup=RULES,
                  answers=(ANSWER_RULES, ANSWER_REJECTED))
    assert shared.types(report) == ['list-block-rules',
                                    'block-requests'], report
    assert report['toasts'] == [{'type': 'err',
                                 'text': 'rule rejected'}], report
    assert report['after'] == report['before'], report
    assert report['sub'] == '3 active', report


def test_a_rows_remove_names_the_rule_it_is_on(_tmp):
    report = _run('const list = container.find("[data-role=list]");\n'
                  'const rows = list.all().filter((el) => el.tag === "tr");\n'
                  'const second = rows[2];\n'
                  + 'const del = second.all().find(\n'
                  + '  (el) => el.tag === "button");\n'
                  'del.click();\n'
                  'await bounded(settle(), "after the row remove",'
                  ' _dashnodeStepTimeoutMs);\n'
                  'sectionReport({ toasts: toasts(),\n'
                  '  sub: sub.textContent });\n',
                  setup=RULES,
                  answers=(ANSWER_RULES, ANSWER_UNBLOCK))
    assert shared.types(report) == ['list-block-rules', 'unblock-requests',
                                    'list-block-rules'], report
    removed = shared.commands(report)[1]
    assert removed['type'] == 'unblock-requests', report
    assert removed['ruleId'] == 8, report
    assert report['toasts'] == [{'type': 'ok', 'text': 'removed'}], report
    assert report['sub'] == '3 active', report


def test_remove_all_arms_before_it_sends_and_omits_the_rule_id(_tmp):
    # Omitting `ruleId` selects every rule server-side, so a defaulted id would
    # remove one rule behind an all button.
    report = _run('const clear = button("remove all");\n'
                  'clear.click();\n'
                  'await bounded(settle(), "after the arming click",'
                  ' _dashnodeStepTimeoutMs);\n'
                  'const armed = { text: clear.textContent,\n'
                  '  has: clear.classList.contains("armed"),\n'
                  '  sent: REQUESTS.length };\n'
                  'clear.click();\n'
                  'await bounded(settle(), "after the confirmed click",'
                  ' _dashnodeStepTimeoutMs);\n'
                  'sectionReport({ armed, toasts: toasts() });\n',
                  setup=RULES,
                  answers=(ANSWER_RULES, ANSWER_UNBLOCK))
    assert report['armed']['text'] == 'confirm remove all', report
    assert report['armed']['has'] is True, report
    # Only the mount's three legs: the first click must not send the bulk
    # command.
    assert report['armed']['sent'] == 3, report
    assert shared.types(report) == ['list-block-rules', 'unblock-requests',
                                    'list-block-rules'], report
    bulk = shared.commands(report)[1]
    assert bulk['type'] == 'unblock-requests', report
    assert 'ruleId' not in bulk, report
    assert report['toasts'] == [{'type': 'ok', 'text': 'all removed'}], report
