#!/usr/bin/env python3
"""The CSS injector panel (`dashboard/sections/css-injector.js`) mounted in
Node and driven."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dashsection_wave1 as shared  # noqa: E402
from _dashsection import section_runner  # noqa: E402

SECTION = ('sections/css-injector.js',)

TABS = ("const TABS = [{ tabId: 11, title: 'first tab',\n"
        "  url: 'https://one.example.com/one' },\n"
        "  { tabId: 22, title: '', url: 'https://two.example.com/two' }];\n")

SEEDED = TABS + (
    "const SEEDED = [{ css: 'b{--seed:2}', tabId: '', allFrames: false,\n"
    "  ts: 1750000000000 },\n"
    "  { css: 'a{--seed:1}', tabId: '11', allFrames: true,\n"
    "  ts: 1750000000060 }];\n"
    "localStorage.setItem('daedalus-dash-css-sessions',\n"
    "  JSON.stringify(SEEDED));\n"
    "drive.route('/tabs', { json: TABS });\n")

TABS_ONLY = TABS + "drive.route('/tabs', { json: TABS });\n"

# No `errorLabel` is passed to `bindTabSelector`, so both failure paths (no
# token, `/tabs` answered with a status that `api.js:58` throws on) return
# without touching the select.
NO_TOKEN = "localStorage.removeItem('daedalus-token');\n"
TABS_FAILING = ("const TABS = [{ tabId: 11, title: 'first tab',\n"
                "  url: 'https://one.example.com/one' }];\n"
                "drive.route('/tabs',"
                " { status: 500, json: { error: 'tabs unavailable' } });\n")

INJECTED = "answer('inject-css', { result: { injected: 13, tabId: 5 } });\n"
INJECTED_11 = ("answer('inject-css',"
               " { result: { injected: 13, tabId: 11 } });\n")
INJECTED_PLAIN = "answer('inject-css', { result: {} });\n"
INJECTED_9 = "answer('inject-css', { result: { injected: 9, tabId: 0 } });\n"
INJECT_REFUSED = "answer('inject-css', { error: 'cannot access the tab' });\n"
REMOVED = "answer('remove-css', { result: {} });\n"
REMOVED_11 = "answer('remove-css', { result: { tabId: 11 } });\n"
REMOVE_REFUSED = "answer('remove-css', { error: 'removeCSS rejected it' });\n"
REMOVE_NO_CSS = "answer('remove-css', { error: 'no such css' });\n"

SETTLED = ('await bounded(settle(), "after the click",'
           ' _dashnodeStepTimeoutMs);\n')


def scenario(body, *, setup=SEEDED, answers=(), plan=shared.COMMAND):
    # `setup` lands first: the answer table is written in the scope it defines.
    return ('(async () => {\n' + shared.SEED + shared.PRELUDE
            + shared.open_section(SECTION[0]) + setup + plan
            + shared.results(*answers)
            + shared.MOUNT + body + '})().catch(leave);\n')


_run = section_runner(scenario, SECTION, plan=shared.COMMAND, setup=SEEDED)


def _store(report):
    raw = report['storage'].get('daedalus-dash-css-sessions')
    return json.loads(raw) if raw else []


def test_the_tab_list_says_nothing_when_there_is_no_token(_tmp):
    # The `placeholder` append is on the success path, so the markup's own
    # `(active tab)` stays. Nothing is pressed.
    report = _run(SETTLED + 'sectionReport({ options:'
                  ' container.find("[data-role=tab]")'
                  '.options.map((o) => o.textContent),\n'
                  '  toasts: toasts(), requests: REQUESTS.length });\n',
                  setup=TABS_ONLY + NO_TOKEN)
    assert report['options'] == ['(active tab)'], report
    assert report['toasts'] == [], report
    assert report['requests'] == 0, report
    assert report['unplanned'] == [], report


def test_the_tab_list_says_nothing_when_the_bridge_refuses_it(_tmp):
    # What the bridge said is nowhere on the panel. Nothing is pressed.
    report = _run(SETTLED + 'sectionReport({ options:'
                  ' container.find("[data-role=tab]")'
                  '.options.map((o) => o.textContent),\n'
                  '  toasts: toasts() });\n', setup=TABS_FAILING)
    assert report['options'] == ['(active tab)'], report
    assert report['toasts'] == [], report
    assert report['unplanned'] == [], report


def test_the_tab_list_labels_a_tab_with_its_id_and_two_spaces(_tmp):
    # A tab with an empty title is offered by its url.
    report = _run('const sel = container.find("[data-role=tab]");\n'
                  + SETTLED
                  + 'sectionReport({ options: sel.options'
                    '.map((o) => o.textContent),\n'
                  '  values: sel.options.map((o) => o.value),\n'
                  '  chosen: sel.value });\n',
                  setup=TABS_ONLY)
    assert report['options'] == ['(active tab)', '11  first tab',
                                 '22  https://two.example.com/two'], report
    assert report['values'] == ['', '11', '22'], report
    assert report['chosen'] == '', report
    assert report['unplanned'] == [], report


def test_injecting_sends_the_css_and_neither_tab_nor_frames_by_default(_tmp):
    # "Active tab, top frame only" is the absence of both keys.
    report = _run('container.find("[data-role=css]").value = "a{color:red}";\n'
                  'button("INJECT").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  setup=TABS_ONLY, answers=(INJECTED,))
    sent = shared.commands(report)[0]
    assert sent['type'] == 'inject-css', report
    assert sent['css'] == 'a{color:red}', report
    assert 'tabId' not in sent, report
    assert 'allFrames' not in sent, report
    assert report['toasts'] == [
        {'type': 'ok', 'text': 'injected 13 chars → tab 5'}], report


def test_a_selected_tab_and_a_checked_box_reach_the_command(_tmp):
    # The record keeps both so the row's own remove can aim at the same target.
    report = _run('container.find("[data-role=tab]").value = "11";\n'
                  'container.find("[data-role=all]").checked = true;\n'
                  'container.find("[data-role=css]").value = "a{color:red}";\n'
                  'button("INJECT").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  setup=TABS_ONLY, answers=(INJECTED_11,))
    sent = shared.commands(report)[0]
    assert sent['tabId'] == 11, report
    assert sent.get('allFrames') is True, report
    stored = _store(report)[-1]
    assert stored['tabId'] == 11, report
    assert stored['allFrames'] is True, report
    assert sorted(stored) == ['allFrames', 'css', 'tabId', 'ts'], report


def test_a_textarea_holding_only_whitespace_is_refused(_tmp):
    # The guard trims; the sent value does not.
    report = _run('container.find("[data-role=css]").value = "  \\n\\t ";\n'
                  'button("INJECT").click();\n' + SETTLED
                  + 'button("REMOVE").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  setup=SEEDED, answers=(INJECTED_PLAIN, REMOVED))
    assert shared.commands(report) == [], report
    assert report['toasts'] == [
        {'type': 'warn', 'text': 'css is empty'},
        {'type': 'warn', 'text': 'css is empty'}], report
    assert len(_store(report)) == 2, report


def test_the_css_reaches_the_command_with_its_own_whitespace(_tmp):
    report = _run('container.find("[data-role=css]").value ='
                  ' "  a{\\n  color: red; }  ";\n'
                  'button("INJECT").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  setup=TABS_ONLY, answers=(INJECTED_PLAIN,))
    assert shared.commands(report)[0]['css'] == '  a{\n  color: red; }  ', \
        report
    assert _store(report)[-1]['css'] == '  a{\n  color: red; }  ', report


def test_a_failed_inject_keeps_the_record_it_reserved(_tmp):
    # `save()` runs before the command, so the refusal marks the stored record
    # `failed` instead of removing it.
    report = _run('container.find("[data-role=css]").value = "a{color:red}";\n'
                  'button("INJECT").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts(),\n'
                    '  rows: rowTexts(container.all()[0]) });\n',
                  setup=SEEDED, answers=(INJECT_REFUSED,))
    assert report['toasts'] == [{'type': 'err',
                                 'text': 'cannot access the tab'}], report
    # Newest first; the seeded two behind it, unmarked.
    assert [row[3] for row in report['rows'][1:]] == [
        '[failed] a{color:red}', 'a{--seed:1}', 'b{--seed:2}'], report
    # The store keeps insertion order: the reserved record is LAST there.
    stored = _store(report)
    assert [entry['css'] for entry in stored] == [
        'b{--seed:2}', 'a{--seed:1}', 'a{color:red}'], report
    assert stored[-1]['failed'] is True, report


def test_a_concurrent_store_write_survives_the_inject_refusal(_tmp):
    # The marking write re-reads the store. A record another window added
    # mid-flight must survive (it is a live rule's only path to an exact
    # match); one another window removed must not be resurrected.
    report = _run(
        'const KEY = "daedalus-dash-css-sessions";\n'
        'const realFetch = globalThis.fetch;\n'
        'let leg = 0;\n'
        'globalThis.fetch = async (target, init) => {\n'
        '  const r = await realFetch(target, init);\n'
        '  if (String(target).endsWith("/command")) {\n'
        '    leg += 1;\n'
        '    const store = JSON.parse(localStorage.getItem(KEY));\n'
        '    if (leg === 1) {\n'
        '      store.push({ css: "a{--concurrent}", tabId: "",\n'
        '        allFrames: false, ts: 1750000000099 });\n'
        '    } else {\n'
        '      const at = store.findIndex(\n'
        '        (e) => e.css === "a{--second}");\n'
        '      store.splice(at, 1);\n'
        '    }\n'
        '    localStorage.setItem(KEY, JSON.stringify(store));\n'
        '  }\n'
        '  return r;\n'
        '};\n'
        'container.find("[data-role=css]").value = "a{--first}";\n'
        'button("INJECT").click();\n' + SETTLED
        + 'const mid = JSON.parse(localStorage.getItem(KEY));\n'
        'container.find("[data-role=css]").value = "a{--second}";\n'
        'button("INJECT").click();\n' + SETTLED
        + 'sectionReport({ mid, toasts: toasts(),\n'
        '  rows: rowTexts(container.all()[0]),\n'
        '  left: JSON.parse(localStorage.getItem(\n'
        '    "daedalus-dash-css-sessions")) });\n',
        setup=SEEDED, answers=(INJECT_REFUSED,))
    assert shared.types(report) == ['inject-css', 'inject-css'], report
    # Found limb: the concurrent record survives; only the reservation
    # is marked.
    assert [e['css'] for e in report['mid']] == [
        'b{--seed:2}', 'a{--seed:1}', 'a{--first}',
        'a{--concurrent}'], report
    assert report['mid'][2]['failed'] is True, report
    assert 'failed' not in report['mid'][3], report
    # Not-found limb: the concurrent removal stands; no stale write-back.
    assert [e['css'] for e in report['left']] == [
        'b{--seed:2}', 'a{--seed:1}', 'a{--first}',
        'a{--concurrent}'], report
    assert report['left'][2]['failed'] is True, report
    assert [row[3] for row in report['rows'][1:]] == [
        'a{--concurrent}', '[failed] a{--first}', 'a{--seed:1}',
        'b{--seed:2}'], report
    assert [t['text'] for t in report['toasts']] == [
        'cannot access the tab', 'cannot access the tab'], report


def test_a_failed_remove_leaves_the_session_store_alone(_tmp):
    # Unlike the session row's own remove below, the toolbar REMOVE never
    # touches the store.
    report = _run('container.find("[data-role=css]").value = "a{color:red}";\n'
                  'button("REMOVE").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  setup=SEEDED, answers=(REMOVE_NO_CSS,))
    sent = shared.commands(report)[0]
    assert sent['type'] == 'remove-css', report
    assert sent['css'] == 'a{color:red}', report
    assert report['toasts'] == [{'type': 'err', 'text': 'no such css'}], \
        report
    assert len(_store(report)) == 2, report


def test_the_toolbar_remove_takes_the_matching_record_out(_tmp):
    for frames, said, left in (
            ('true', 'removed', ['b{--seed:2}']),
            ('false', 'asked Chrome to remove it; nothing in the list below'
             ' matches', ['b{--seed:2}', 'a{--seed:1}'])):
        report = _store_after(
            'container.find("[data-role=css]").value = "a{--seed:1}";\n'
            'container.find("[data-role=tab]").value = "11";\n'
            f'container.find("[data-role=all]").checked = {frames};\n'
            'button("REMOVE").click();\n' + SETTLED,
            setup=SEEDED, answers=(REMOVED_11,))
        assert [t['text'] for t in report['toasts']] == [said], report
        assert [entry['css'] for entry in report['left']] == left, report


def test_a_session_rows_remove_aims_at_what_the_row_recorded(_tmp):
    # The row rebuilds its fields from the stored entry, not the form. The
    # second click runs on the REBUILT tree, not a detached button.
    report = _run('container.all().filter(\n'
                  '  (el) => el.tag === "button" &&\n'
                  '    el.textContent === "remove")[0].click();\n' + SETTLED
                  + 'button("remove", container).click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  setup=SEEDED, answers=(REMOVED,))
    first, second = shared.commands(report)
    assert first['type'] == 'remove-css', report
    assert first['css'] == 'a{--seed:1}', report
    assert first['tabId'] == 11, report
    assert first.get('allFrames') is True, report
    assert 'tabId' not in second, report
    assert 'allFrames' not in second, report


def test_a_row_remove_that_failed_keeps_the_local_session(_tmp):
    # removeCSS needs an exact match and the record is the only place the
    # string is kept.
    report = _run('const del = button("remove", container);\n'
                  'del.click();\n' + SETTLED
                  + 'const rows = rowTexts(container.all()[0]);\n'
                  + 'sectionReport({ toasts: toasts(), rows,\n'
                    '  live: drive.live().length });\n',
                  setup=SEEDED, answers=(REMOVE_REFUSED,))
    assert shared.types(report) == ['remove-css'], report
    assert report['toasts'] == [{'type': 'err',
                                 'text': 'removeCSS rejected it'}], report
    # The row is still on offer, in the order the store holds it.
    assert [row[3] for row in report['rows'][1:]] == [
        'a{--seed:1}', 'b{--seed:2}'], report
    assert [entry['css'] for entry in _store(report)] == [
        'b{--seed:2}', 'a{--seed:1}'], report
    # The toast's 2600 ms fade is still parked, so the operator can still
    # read what the refused remove said.
    assert report['live'] == 1, report


def test_a_row_remove_that_succeeded_deletes_it_and_says_so(_tmp):
    report = _run('const del = button("remove", container);\n'
                  'del.click();\n' + SETTLED
                  + 'const rows = rowTexts(container.all()[0]);\n'
                  'sectionReport({ toasts: toasts(), rows });\n',
                  setup=SEEDED, answers=(REMOVED_11,))
    assert report['toasts'] == [{'type': 'ok', 'text': 'removed'}], report
    assert [row[3] for row in report['rows'][1:]] == ['b{--seed:2}'], report
    assert len(_store(report)) == 1, report


# A `setItem` that refuses the sessions key, installed after `SEEDED` seeded
# it. `save()` is the only `setItem`, so a key guard is unobservable here.
QUOTA = ("const realSet = localStorage.setItem;\n"
         "localStorage.setItem = (key, value) => {\n"
         "  if (String(key) === 'daedalus-dash-css-sessions') {\n"
         "    const refused = new Error('quota');\n"
         "    refused.name = 'QuotaExceededError';\n"
         "    throw refused;\n"
         "  }\n"
         "  return realSet(key, value);\n"
         "};\n")


def test_a_store_that_refuses_the_write_never_reaches_the_command(_tmp):
    # `save()` runs first and throws. Both the empty wire and the unchanged
    # store are asserted: a handler that injected anyway would pass the first
    # by luck.
    report = _run('container.find("[data-role=css]").value = "a{color:red}";\n'
                  'button("INJECT").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts(),\n'
                    '  rows: rowTexts(container.all()[0]) });\n',
                  setup=SEEDED + QUOTA)
    assert shared.types(report) == [], report
    assert report['toasts'] == [
        {'type': 'err', 'text': 'session not recorded: quota'}], report
    # No half-written record: the two seeded entries, in the order they were
    # seeded, and a table showing exactly those two.
    assert [entry['css'] for entry in _store(report)] == [
        'b{--seed:2}', 'a{--seed:1}'], report
    assert [row[3] for row in report['rows'][1:]] == [
        'a{--seed:1}', 'b{--seed:2}'], report


def test_the_record_is_in_the_store_before_the_command_is_sent(_tmp):
    # Both orders settle to the same store, so only the store as the command
    # leaves the wire tells them apart: three is two seeds plus the
    # reservation.
    body = ('const atSend = [];\n'
            'const realFetch = globalThis.fetch;\n'
            'globalThis.fetch = async (target, init) => {\n'
            '  if (String(target).endsWith("/command")) {\n'
            '    atSend.push(JSON.parse(localStorage.getItem(\n'
            '      "daedalus-dash-css-sessions")).length);\n'
            '  }\n'
            '  return realFetch(target, init);\n'
            '};\n'
            'container.find("[data-role=css]").value = "a{color:red}";\n'
            'button("INJECT").click();\n' + SETTLED
            + 'sectionReport({ atSend, stored: JSON.parse(\n'
              '  localStorage.getItem(\n'
              '  "daedalus-dash-css-sessions")).length });\n')
    report = _run(body, setup=SEEDED, answers=(INJECTED,))
    assert report['atSend'] == [3], report
    assert report['stored'] == 3, report


def test_a_row_remove_the_store_refuses_says_so_and_keeps_the_row(_tmp):
    # `remove-css` already answered, so the failed write costs a record, not a
    # rule: it is toasted and the table is not re-rendered.
    report = _run('button("remove", container).click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts(),\n'
                    '  rows: rowTexts(container.all()[0]) });\n',
                  setup=SEEDED + QUOTA, answers=(REMOVED_11,))
    assert shared.types(report) == ['remove-css'], report
    assert report['toasts'][-1] == {
        'type': 'err',
        'text': 'session not removed: quota'}, report
    assert [entry['css'] for entry in _store(report)] == [
        'b{--seed:2}', 'a{--seed:1}'], report
    assert [row[3] for row in report['rows'][1:]] == [
        'a{--seed:1}', 'b{--seed:2}'], report


def test_a_full_session_list_refuses_the_next_injection(_tmp):
    # The twenty-first injection is refused before anything is sent: an applied
    # but unrecorded rule could only be removed by retyping it. Twenty
    # successes are the other half, against a panel that always refuses.
    body = ('const css = container.find("[data-role=css]");\n'
            'const inject = async () => {\n'
            '  for (let i = 0; i < 21; i += 1) {\n'
            '    css.value = "a{--i:" + i + "}";\n'
            '    button("INJECT").click();\n'
            '    await settle();\n'
            '  }\n'
            '};\n'
            'await bounded(inject(), "twenty-one injections",'
            ' _dashnodeStepTimeoutMs);\n'
            'sectionReport({ rows: rowTexts(container.all()[0]),'
            ' toasts: toasts() });\n')
    report = _run(body, setup=TABS_ONLY, answers=(INJECTED_9,))
    assert shared.types(report).count('inject-css') == 20, report
    assert len(report['toasts']) == 21, report
    assert report['toasts'][-1] == {
        'type': 'warn',
        'text': 'session list full (20) — remove one first'}, report
    previews = [row[3] for row in report['rows'][1:]]
    assert len(previews) == 20, report
    assert previews[0] == 'a{--i:19}' and previews[-1] == 'a{--i:0}', report
    stored = [entry['css'] for entry in _store(report)]
    assert len(stored) == 20, report
    assert stored[0] == 'a{--i:0}' and stored[-1] == 'a{--i:19}', report
    assert 'a{--i:20}' not in stored, report


def test_the_preview_collapses_whitespace_before_it_caps(_tmp):
    # Collapse comes first, so the cap counts the collapsed string; a cap on
    # the raw value would cut inside a run of newlines.
    parts = ['a{color:red}', 'b{color:blue}', 'c{color:green}']
    parts += ['s' + str(i) + '{e:' + str(i) + '}' for i in range(20)]
    raw = '\n\n\t'.join(parts[:3]) + '\n' + '   '.join(parts[3:])
    collapsed = ' '.join(parts)
    plan = (TABS
            + "localStorage.setItem('daedalus-dash-css-sessions',\n"
            "  JSON.stringify([{ css: " + json.dumps(raw) + ",\n"
            "    tabId: '', allFrames: false,\n"
            "    ts: 1750000000000 }]));\n"
            + "drive.route('/tabs', { json: TABS });\n")
    report = _run('sectionReport({ rows: rowTexts(container.all()[0]) });\n',
                  setup=plan)
    preview = report['rows'][1][3]
    assert len(collapsed) > 100, report
    assert preview == collapsed[:99] + '…', report
    assert preview.index('…') == 99, report
    assert '  ' not in preview and '\n' not in preview, report


def test_a_row_renders_the_tab_the_frames_and_a_local_time(_tmp):
    # The time is zone-dependent, so its shape is pinned, not a literal.
    report = _run('sectionReport({ rows: rowTexts(container.all()[0]) });\n',
                  setup=SEEDED)
    rows = report['rows'][1:]
    assert [row[1] for row in rows] == ['11', '—'], report
    assert [row[2] for row in rows] == ['all', 'top'], report
    assert [row[3] for row in rows] == ['a{--seed:1}', 'b{--seed:2}'], report
    stamped = [row[0] for row in rows]
    assert [len(t) for t in stamped] == [8, 8], report
    assert [t[2] for t in stamped] == [':', ':'], report
    assert all(t.replace(':', '').isdigit() for t in stamped), report


def test_the_load_button_refills_the_form_from_the_row(_tmp):
    # `load` is how an operator re-injects the same rule after navigation.
    report = _run(SETTLED + 'button("load", container).click();\n' + SETTLED
                  + 'sectionReport({ css:\n'
                    '  container.find("[data-role=css]").value,\n'
                    '  tab: container.find("[data-role=tab]").value,\n'
                    '  all: container.find("[data-role=all]").checked,\n'
                    '  toasts: toasts() });\n',
                  setup=SEEDED)
    assert report['css'] == 'a{--seed:1}', report
    assert report['tab'] == '11', report
    assert report['all'] is True, report
    assert report['toasts'] == [{'type': 'info', 'text': 'loaded'}], report


def test_a_store_that_will_not_parse_renders_the_empty_state(_tmp):
    # Unreadable JSON reads as an empty list, not an error pane or a crash.
    plan = (TABS + "drive.route('/tabs', { json: TABS });\n"
            + "localStorage.setItem('daedalus-dash-css-sessions',"
            " '{not json');\n")
    report = _run('sectionReport({ sessions:'
                  ' container.find("[data-role=sessions]").textContent });\n',
                  setup=plan)
    assert report['sessions'] == 'none.', report
    assert report['unplanned'] == [], report


def test_a_bus_tab_event_repopulates_the_select_and_keeps_the_choice(_tmp):
    # Counting the `/tabs` fetches separates a registered listener from none.
    report = _run(SETTLED
                  + 'const before = REQUESTS.length;\n'
                    'container.find("[data-role=tab]").value = "11";\n'
                    'bus.emit({ type: "tab-updated" });\n' + SETTLED
                  + 'sectionReport({ before, after: REQUESTS.length,\n'
                    '  chosen: container.find("[data-role=tab]").value,\n'
                    '  options: container.find("[data-role=tab]").options'
                    '.map((o) => o.textContent) });\n',
                  setup=SEEDED)
    # One fetch at the mount, one for the event.
    assert report['after'] - report['before'] == 1, report
    assert report['chosen'] == '11', report
    assert report['options'] == ['(active tab)', '11  first tab',
                                 '22  https://two.example.com/two'], report
    assert report['unplanned'] == [], report


def test_an_internal_bus_event_repopulates_nothing(_tmp):
    report = _run(SETTLED
                  + 'const before = REQUESTS.length;\n'
                    'bus.emit({ type: "tab-updated", __internal: true });\n'
                  + SETTLED
                  + 'sectionReport({ before, after: REQUESTS.length });\n',
                  setup=SEEDED)
    assert report['after'] - report['before'] == 0, report


# Nineteen: one more fits under `STORE_MAX`, a second would not.
NINETEEN = ("localStorage.setItem('daedalus-dash-css-sessions',\n"
            "  JSON.stringify(Array.from({ length: 19 }, (_, i) =>\n"
            "    ({ css: 'a{--n:' + i + '}', tabId: '', allFrames: false,\n"
            "       ts: 1750000000000 + i }))));\n")


def _store_after(js, *, setup, answers=()):
    return _run(js + 'sectionReport({ toasts: toasts(),\n'
                '  rows: rowTexts(container.all()[0]),\n'
                '  left: JSON.parse(localStorage.getItem(\n'
                '    "daedalus-dash-css-sessions")) });\n',
                setup=setup, answers=answers)


def test_two_overlapping_injections_cannot_both_pass_the_cap_check(_tmp):
    # The overlap is the claim: `click()` does not await the handler, so the
    # second INJECT runs the cap check over the first's written record.
    report = _store_after(
        'const css = container.find("[data-role=css]");\n'
        'css.value = "a{--first}";\n'
        'button("INJECT").click();\n'
        'css.value = "a{--second}";\n'
        'button("INJECT").click();\n'
        'await bounded((async () => {\n'
        '  for (let i = 0; i < 8; i += 1) await settle();\n'
        '})(), "both injections settled", _dashnodeStepTimeoutMs);\n',
        setup=TABS_ONLY + NINETEEN, answers=(INJECTED_9,))
    assert shared.types(report) == ['inject-css'], report
    assert len(report['left']) == 20, report
    assert {'type': 'warn',
            'text': 'session list full (20) — remove one first'} \
        in report['toasts'], report


def test_a_row_remove_finds_its_record_after_the_store_moves(_tmp):
    # The record is found by content at click time, and a second window removes
    # it between render and click. A missing `findIndex` is -1, which `splice`
    # takes as LAST, so the `at < 0` guard and the content lookup both die
    # here.
    report = _store_after(
        'const KEY = "daedalus-dash-css-sessions";\n'
        'localStorage.setItem(KEY, JSON.stringify([\n'
        '  { css: "b{--seed:2}", tabId: "", allFrames: false,\n'
        '    ts: 1750000000000 }]));\n'
        'button("remove", container).click();\n' + SETTLED,
        setup=SEEDED, answers=(REMOVED,))
    # The record the row names is gone; the other is still here.
    assert [e['css'] for e in report['left']] == ['b{--seed:2}'], report
    assert [row[3] for row in report['rows'][1:]] == ['b{--seed:2}'], report


def test_a_store_holding_a_valid_non_array_reads_as_an_empty_list(_tmp):
    # `{}` is valid JSON, so it passes the corrupt-store `catch`; without the
    # array check the mount's `.slice` kills the panel at the table.
    report = _store_after(
        'container.find("[data-role=css]").value = "a{color:red}";\n'
        'button("INJECT").click();\n' + SETTLED,
        setup=TABS_ONLY
        + "localStorage.setItem('daedalus-dash-css-sessions', '{}');\n",
        answers=(INJECTED,))
    assert shared.types(report) == ['inject-css'], report
    # One record, and it is the one this click made: the `{}` read as no
    # records rather than as a value with no `length`.
    one = ['a{color:red}']
    assert [e['css'] for e in report['left']] == one, report
    assert [row[3] for row in report['rows'][1:]] == one, report


def test_remove_drops_a_failed_record_and_refuses_a_live_one(_tmp):
    # A failed record has no confirmed live rule, so its remove skips the
    # worker. The live seeded record still goes to the worker first and stays
    # when refused.
    report = _store_after(
        'container.find("[data-role=css]").value = "a{color:red}";\n'
        'button("INJECT").click();\n' + SETTLED
        + 'button("remove", container).click();\n' + SETTLED
        + 'button("remove", container).click();\n' + SETTLED,
        setup=SEEDED, answers=(INJECT_REFUSED, REMOVE_REFUSED))
    # Exactly one remove-css on the wire: the failed record's remove sent
    # nothing, and the live record's remove is that one.
    assert shared.types(report) == ['inject-css', 'remove-css'], report
    assert [t['text'] for t in report['toasts']] == [
        'cannot access the tab', 'removed', 'removeCSS rejected it'], report
    # The failed record is gone -- dropped locally -- while the live one
    # the worker refused is still on offer and still in the store.
    assert [row[3] for row in report['rows'][1:]] == [
        'a{--seed:1}', 'b{--seed:2}'], report
    assert [e['css'] for e in report['left']] == [
        'b{--seed:2}', 'a{--seed:1}'], report


def test_a_rule_for_the_active_tab_is_removed_from_the_tab_it_went_to(_tmp):
    report = _run('container.find("[data-role=css]").value = "a{color:red}";\n'
                  'button("INJECT").click();\n' + SETTLED
                  + 'button("remove", container).click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  setup=TABS_ONLY, answers=(INJECTED, REMOVED))
    injected, removed = shared.commands(report)
    assert 'tabId' not in injected, report
    assert (removed['type'], removed['tabId']) == ('remove-css', 5), report
    assert _store(report) == [], report


def test_a_record_whose_tab_is_closed_can_be_removed(_tmp):
    report = _run('container.all().filter((el) => el.tag === "button"\n'
                  '  && el.textContent === "remove").forEach((el, at) => {\n'
                  '  if (rowTexts(container)[at + 1][1] === "11")'
                  ' el.click(); });\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  answers=("answer('remove-css',"
                           " { error: 'No tab with id: 11.' });\n",))
    assert [entry['tabId'] for entry in _store(report)] == [''], report
    assert [toast['type'] for toast in report['toasts']] == ['ok'], report


CLOSED_TAB = ('container.find("[data-role=tab]").value = "11";\n'
              'TABS.shift();\n'
              'bus.emit({ type: "tab-unregistered" });\n' + SETTLED
              + 'container.find("[data-role=css]").value = "a{}";\n')


def test_a_rule_for_a_closed_tab_is_not_sent(_tmp):
    report = _run(SETTLED + CLOSED_TAB
                  + 'button("INJECT").click();\n' + SETTLED
                  + 'button("REMOVE").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  setup=TABS_ONLY, answers=(INJECTED,))
    assert shared.commands(report) == [], report
    assert report['toasts'] == 2 * [{
        'type': 'err',
        'text': 'The chosen tab is closed. Choose again.'}], report


def test_without_a_browser_an_inject_fails_at_once_and_stays_removable(_tmp):
    report = _run('container.find("[data-role=css]").value = "a{}";\n'
                  'button("INJECT").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  setup=TABS_ONLY, plan=shared.COMMAND.replace(
                      '-1\'', '-1\', browser: \'absent\''))
    assert shared.legs(report)['poll'] == [], report
    assert report['toasts'][0]['text'].startswith(
        'No browser is connected to the bridge'), report
    assert 'failed' not in _store(report)[-1], report


def test_a_result_the_bridge_refused_shows_its_reason(_tmp):
    report = _run('container.find("[data-role=css]").value = "a{}";\n'
                  'button("INJECT").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  setup=TABS_ONLY, answers=(
                      "answer('inject-css',"
                      " { error: { message: 'too deeply nested' } });\n",))
    assert report['toasts'] == [
        {'type': 'err', 'text': 'too deeply nested'}], report
