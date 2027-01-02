#!/usr/bin/env python3
"""The net-capture panel, mounted in Node over the real api.js and _util.js."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dashsection_wave1 as shared  # noqa: E402
from _dashsection import section_runner  # noqa: E402

SECTION = ('sections/net-capture.js',)

EXTRA = r"""
const status = () => container.find('[data-role=status]');
const list = () => container.find('[data-role=list]');
const said = () => ({ text: status().textContent,
  classes: status().children.map((c) => c.className).filter(Boolean) });
const body = () => list().all().filter((el) => el.tag === 'tbody')[0];
const cells = (root) => root.all().filter((el) => el.tag === 'tr')
  .map((tr) => tr.children.map((td) => [td.className, td.textContent]));
const rows = () => (body() ? cells(body()).slice(0) : []);
const detail = () => (body() ? body().children.filter(
  (tr) => tr.dataset.detail) : []);
const detailText = () => {
  const found = detail();
  return found.length === 0 ? null
    : found[0].children[0].children[0].textContent;
};
const sent = () => REQUESTS.filter((r) => r.target === '/command')
  .map((r) => r.body);
const legs = () => REQUESTS.filter((r) => r.target.slice(0, 7) === '/result'
  && r.target.indexOf('consume') < 0).length;
"""

# The third status is 400 exactly: a 404 would not tell `>=` from `>`. Three
# rows make the detail's position observable (a one-row table inserts and
# appends to the same place); the first carries every member the pane reads.
LONG_URL = 'https://one.example.com/' + 'a' * 120 + '.js'
REQS = ("const LONG = 'https://one.example.com/' + 'a'.repeat(120)"
        " + '.js';\n"
        "const REQS = [{ status: 200, method: 'GET', type: 'Script',\n"
        "  url: LONG, encodedLength: 2048, statusText: 'OK',\n"
        "  mimeType: 'text/javascript', headers: { accept: 'text/html' },\n"
        "  responseHeaders: { 'content-type': 'text/javascript' },\n"
        "  initiator: 'parser', ts: 1750000000000,\n"
        "  body: 'var a = 1;' },\n"
        "  { status: 301, method: 'GET', type: 'Other',\n"
        "    url: 'https://one.example.com/b' },\n"
        "  { status: 400, method: 'POST', type: 'XHR',\n"
        "    url: 'https://one.example.com/c', encodedLength: 512 }];\n")

# The boundary cases count `q` in the pane; no other part of it carries one.
BODY_2000 = ("const D = { status: 200, method: 'GET',\n"
             "  url: 'https://one.example.com/a.js',"
             " body: 'q'.repeat(2000) };\n")
BODY_2001 = BODY_2000.replace("2000) };", "2001) };")
NO_BODY = ("const D = { status: 200, method: 'GET',\n"
           "  url: 'https://one.example.com/a.js' };\n")

EXPECTED_DETAIL = (
    '{\n'
    '  "url": "' + LONG_URL + '",\n'
    '  "method": "GET",\n'
    '  "status": 200,\n'
    '  "statusText": "OK",\n'
    '  "mimeType": "text/javascript",\n'
    '  "requestHeaders": {\n'
    '    "accept": "text/html"\n'
    '  },\n'
    '  "responseHeaders": {\n'
    '    "content-type": "text/javascript"\n'
    '  },\n'
    '  "initiator": "parser",\n'
    '  "ts": 1750000000000,\n'
    '  "bodyBase64": false,\n'
    '  "body": "var a = 1;"\n'
    '}')


TABS = ("const TABS = [{ tabId: 11, title: 'first tab',\n"
        "  url: 'https://one.example.com/one' },\n"
        "  { tabId: 22, title: '', url: 'https://two.example.com/two' }];\n"
        "drive.route('/tabs', { json: TABS });\n")

# Both `bindTabSelector` failure paths return without touching the select: no
# token, and a `/tabs` answered with a status (`api.js:58` throws).
NO_TOKEN = "localStorage.removeItem('daedalus-token');\n"
TABS_FAILING = ("const TABS = [{ tabId: 11, title: 'first tab',\n"
                "  url: 'https://one.example.com/one' }];\n"
                "drive.route('/tabs',"
                " { status: 500, json: { error: 'tabs unavailable' } });\n")

DEFAULT = TABS + REQS


def answer(kind, expr):
    return "answer('" + kind + "', { result: " + expr + " });\n"


ANSWER_START = answer('net-capture', '{ tabId: 11 }')
ANSWER_ALREADY = answer('net-capture',
                        '{ already: true, tabId: 22, buffered: 40 }')
ANSWER_POLL = answer('net-capture-get',
                     '{ count: 3, tabId: 11, requests: REQS }')
ANSWER_POLL_BARE = answer('net-capture-get', '{ tabId: 11, requests: REQS }')
ANSWER_POLL_NONE = answer('net-capture-get',
                          '{ count: 0, tabId: 11, requests: [] }')
ANSWER_ONE = answer('net-capture-get',
                    '{ count: 1, tabId: 11, requests: [D] }')
ANSWER_STOPPED = answer('net-capture-stop',
                        '{ stopped: true, tabId: 11, count: 3,'
                        ' requests: REQS }')
ANSWER_NOT_CAPTURING = answer('net-capture-stop',
                              '{ stopped: false,'
                              " reason: 'no capture running' }")
ANSWER_NOT_CAPTURING_BARE = answer('net-capture-stop', '{ stopped: false }')

REFUSED = "answer('%s', { error: '%s' });\n"


def refusal(kind, message):
    return REFUSED % (kind, message)


# A result leg that never matches: the loop spends its whole budget.
NEVER_ANSWERED = ("drive.route('/result?tab=extension',"
                  " { pending: true });\n")

REFUSE_POLL = refusal('net-capture-get', 'nothing running')
REFUSE_START = refusal('net-capture', 'debugger refused')
REFUSE_STOP = refusal('net-capture-stop', 'detach failed')


SETTLED = ('await bounded(settle(), "after the click",'
           ' _dashnodeStepTimeoutMs);\n')


def scenario(body, *, setup=DEFAULT, answers=(), plan=shared.COMMAND,
             by_type=True):
    # `setup` comes first because the answer table is written in its scope.
    # `by_type=False` is for give-up cases that plan the result leg themselves
    # and would collide with the answer table's route.
    table = shared.results(*answers) if by_type else ''
    return ('(async () => {\n' + shared.SEED + shared.PRELUDE + EXTRA
            + shared.open_section(SECTION[0]) + setup + plan + table
            + 'const sub = new El("span");\n'
            + 'drive.selector("#s07 [data-sub]", sub);\n'
            + shared.MOUNT + shared.SETTLE + body
            + '})().catch(leave);\n')


_run = section_runner(
    scenario, SECTION, plan=shared.COMMAND, setup=DEFAULT, by_type=True)


def _click(label):
    return 'button("' + label + '").click();\n' + SETTLED


MAX_NONE = '""'
MAX_LETTERS = '"lots"'
MAX_ONE = '"1"'
CHOSEN_TAB = '"11"'
FILTER_PADDED = '"  \\\\.m3u8$  "'
BODIES_ON = 'true'


def _set(role, literal):
    member = '.checked = ' if role == 'bodies' else '.value = '
    return ('container.find("[data-role=' + role + ']")' + member
            + literal + ';\n')


def test_the_mount_lists_the_tabs_and_says_it_is_not_capturing(_tmp):
    """Nothing is sent: unlike the timings panel, this one has no automatic
    command. """
    report = _run('sectionReport({ options: container.find("[data-role=tab]")'
                  '.options.map((o) => o.textContent),\n'
                  '  status: said(), sent: sent().length });\n')
    assert report['options'] == ['(active tab)', '11  first tab',
                                 '22  https://two.example.com/two'], report
    assert report['status'] == {'text': 'not capturing.', 'classes': []}, \
        report
    assert report['sent'] == 0, report
    assert report['unplanned'] == [], report


def test_the_tab_list_says_nothing_when_there_is_no_token(_tmp):
    """No `errorLabel` is passed, so the select keeps its shipped option and
    says nothing. """
    report = _run('sectionReport({ options: container.find("[data-role=tab]")'
                  '.options.map((o) => o.textContent),\n'
                  '  status: said() });\n', setup=TABS + NO_TOKEN)
    assert report['options'] == ['(active tab)'], report
    assert report['status'] == {'text': 'not capturing.', 'classes': []}, \
        report
    assert report['unplanned'] == [], report


def test_the_tab_list_says_nothing_when_the_bridge_refuses_it(_tmp):
    """`_util.js:63` renders the error only given an `errorLabel`, so a 500
    shows nowhere. """
    report = _run('sectionReport({ options: container.find("[data-role=tab]")'
                  '.options.map((o) => o.textContent),\n'
                  '  toasts: toasts() });\n', setup=TABS_FAILING)
    assert report['options'] == ['(active tab)'], report
    assert report['toasts'] == [], report
    assert report['unplanned'] == [], report


def test_start_sends_the_max_and_neither_tab_nor_filter(_tmp):
    """The active tab, default depth and no filter are the absence of the keys.
    """
    report = _run(_click('START') + 'sectionReport({ sent: sent(),'
                  ' status: said() });\n',
                  answers=(ANSWER_START,))
    first = report['sent'][0]
    assert first['type'] == 'net-capture', report
    assert first['maxRequests'] == 1000, report
    assert 'tabId' not in first, report
    assert 'filter' not in first, report
    assert 'bodies' not in first, report
    assert report['status'] == {'text': 'capturing on tab 11',
                                'classes': ['cyan']}, report


def test_an_empty_or_unreadable_max_input_becomes_one_thousand(_tmp):
    """`Number(maxInput.value) || 1000` is the whole guard; the control's `min`
    and `max` are never enforced. """
    empty = _run(_set('max', MAX_NONE) + _click('START')
                 + 'sectionReport({ sent: sent() });\n',
                 answers=(ANSWER_START,))
    assert empty['sent'][0]['maxRequests'] == 1000, empty
    letters = _run(_set('max', MAX_LETTERS) + _click('START')
                   + 'sectionReport({ sent: sent() });\n',
                   answers=(ANSWER_START,))
    assert letters['sent'][0]['maxRequests'] == 1000, letters
    small = _run(_set('max', MAX_ONE) + _click('START')
                 + 'sectionReport({ sent: sent() });\n',
                 answers=(ANSWER_START,))
    assert small['sent'][0]['maxRequests'] == 1, small


def test_a_chosen_tab_arrives_as_a_number_and_the_filter_is_trimmed(_tmp):
    """`cdp.js` sends the control's value as a string; this section sends a
    number. """
    report = _run(_set('tab', CHOSEN_TAB) + _set('filter', FILTER_PADDED)
                  + _click('START') + 'sectionReport({ sent: sent() });\n',
                  answers=(ANSWER_START,))
    first = report['sent'][0]
    assert first['tabId'] == 11, report
    assert isinstance(first['tabId'], int), report
    assert first['filter'] == '\\.m3u8$', report


def test_the_bodies_box_rides_on_start_poll_and_stop(_tmp):
    """Only `extension/worker/netcapture.js:128` and `:171` read `bodies`, not
    `handleNetCapture`; this pins that `fields()` sends it. """
    report = _run(_set('bodies', BODIES_ON)
                  + _click('START') + _click('poll') + _click('STOP')
                  + 'sectionReport({ sent: sent() });\n',
                  answers=(ANSWER_START, ANSWER_POLL, ANSWER_STOPPED))
    assert [body['type'] for body in report['sent']] == [
        'net-capture', 'net-capture-get', 'net-capture-stop'], report
    for body in report['sent']:
        assert body.get('bodies') is True, report


def test_the_max_is_on_the_start_command_and_on_nothing_else(_tmp):
    """`extension/worker/netcapture.js:82`, in `handleNetCapture`, is the only
    read of `cmd.maxRequests`. """
    report = _run(_click('START') + _click('poll') + _click('STOP')
                  + 'sectionReport({ sent: sent() });\n',
                  answers=(ANSWER_START, ANSWER_POLL, ANSWER_STOPPED))
    first, second, third = report['sent']
    assert first['maxRequests'] == 1000, report
    assert 'maxRequests' not in second, report
    assert 'maxRequests' not in third, report


def test_start_says_already_capturing_with_the_buffered_depth(_tmp):
    """The reported depth is the only record of what the previous capture
    already holds. """
    report = _run(_click('START') + 'sectionReport({ status: said() });\n',
                  answers=(ANSWER_ALREADY,))
    assert report['status'] == {
        'text': 'already capturing on tab 22 · 40 buffered',
        'classes': ['amber']}, report


def test_poll_says_the_count_and_renders_the_rows(_tmp):
    """The url cell is `truncate` at 140: `slice(0, 139)` plus an ellipsis; a
    cap of 100 would show 40 fewer. """
    report = _run(_click('poll') + 'sectionReport({ status: said(),'
                  ' sub: sub.textContent, rows: rows() });\n',
                  answers=(ANSWER_POLL,))
    assert report['status'] == {'text': '3 request(s) on tab 11',
                                'classes': ['cyan']}, report
    assert report['sub'] == '3 req', report
    assert len(LONG_URL) == 147, LONG_URL
    assert report['rows'][0] == [
        ['mono green', '200'], ['mono', 'GET'], ['dim small', 'Script'],
        ['url', LONG_URL[:139] + '…'], ['num', '2.0 KB']], report
    assert report['unplanned'] == [], report


def test_a_poll_answer_without_a_count_says_undefined(_tmp):
    """`String(r.count)` has no fallback, so a missing count reads `undefined`
    beside a non-empty table. """
    report = _run(_click('poll') + 'sectionReport({ status: said(),'
                  ' sub: sub.textContent });\n',
                  answers=(ANSWER_POLL_BARE,))
    assert report['status']['text'] == 'undefined request(s) on tab 11', \
        report
    assert report['sub'] == '3 req', report


def test_stop_when_it_was_not_capturing_says_the_reason_and_renders_nothing(
        _tmp):
    """`if (!r.stopped)` returns above `render(...)`, so the previous table
    stays. """
    report = _run(_click('poll') + _click('STOP')
                  + 'sectionReport({ status: said(), sub: sub.textContent,'
                    ' rows: rows().length });\n',
                  answers=(ANSWER_POLL, ANSWER_NOT_CAPTURING))
    assert report['status'] == {
        'text': 'no capture running', 'classes': ['dim']}, report
    assert report['rows'] == 3, report
    assert report['sub'] == '3 req', report


def test_a_stop_that_had_no_reason_names_the_default(_tmp):
    report = _run(_click('STOP') + 'sectionReport({ status: said(),'
                  ' rows: rows().length });\n',
                  answers=(ANSWER_NOT_CAPTURING_BARE,))
    assert report['status'] == {'text': 'not capturing', 'classes': ['dim']}, \
        report
    assert report['rows'] == 0, report


def test_stop_says_the_tab_and_what_it_captured(_tmp):
    report = _run(_click('STOP') + 'sectionReport({ status: said(),'
                  ' sub: sub.textContent, rows: rows().length });\n',
                  answers=(ANSWER_STOPPED,))
    assert report['status'] == {
        'text': 'stopped  tab=11  captured=3', 'classes': ['green']}, report
    assert report['sub'] == '3 req', report
    assert report['rows'] == 3, report


def test_a_start_that_never_answers_gives_up_at_fifteen_seconds(_tmp):
    """No `opts` is passed: the budget is the `timeout = 15000` default.

    The message names the budget exactly. The leg count is only an upper bound:
    a slow runner reaches the deadline early. """
    report = _run(_click('START')
                  + 'sectionReport({ polls: legs(), status: said(),'
                    '  toasts: toasts() });\n',
                  plan=NEVER_ANSWERED + shared.COMMAND, by_type=False)
    assert report['toasts'][0]['text'].startswith(
        'Timeout (15000ms) waiting for _net-capture_1_'), report
    assert report['polls'] <= 15000 // shared.POLL_CADENCE_MS, report
    assert report['status'] == {'text': 'not capturing.', 'classes': []}, \
        report
    assert report['toasts'][0]['type'] == 'err', report


def test_a_poll_that_never_answers_gives_up_at_thirty_seconds(_tmp):
    """`net-capture.js:73` passes `{ timeout: 30000 }` itself; the leg count is
    an upper bound. """
    report = _run(_click('poll')
                  + 'sectionReport({ polls: legs(), status: said() });\n',
                  plan=NEVER_ANSWERED + shared.COMMAND, by_type=False)
    assert report['status']['text'].startswith(
        'Timeout (30000ms) waiting for _net-capture-get_1_'), report
    assert report['polls'] <= 30000 // shared.POLL_CADENCE_MS, report
    assert report['status']['classes'] == ['red'], report


def test_a_stop_that_never_answers_gives_up_at_thirty_seconds(_tmp):
    """`net-capture.js:86` passes 30000 too; the stop reports a give-up by
    toast, the poll inline. """
    report = _run(_click('STOP')
                  + 'sectionReport({ polls: legs(), status: said(),'
                    '  toasts: toasts() });\n',
                  plan=NEVER_ANSWERED + shared.COMMAND, by_type=False)
    assert report['toasts'][0]['text'].startswith(
        'Timeout (30000ms) waiting for _net-capture-stop_1_'), report
    assert report['polls'] <= 30000 // shared.POLL_CADENCE_MS, report
    assert report['status'] == {'text': 'not capturing.', 'classes': []}, \
        report


def test_a_failed_poll_is_rendered_inline_in_red(_tmp):
    """Only the poll renders its own failure inline, so no toast is expected.
    """
    report = _run(_click('poll') + 'sectionReport({ status: said(),'
                  ' toasts: toasts() });\n',
                  answers=(REFUSE_POLL,))
    assert report['status'] == {'text': 'nothing running',
                                'classes': ['red']}, report
    assert report['toasts'] == [], report


def test_a_failed_start_toasts_and_leaves_the_status_line_alone(_tmp):
    """The start toasts and never touches `statusEl`; the poll test above is
    its discriminator. """
    report = _run(_click('START') + 'sectionReport({ status: said(),'
                  ' toasts: toasts() });\n',
                  answers=(REFUSE_START,))
    assert report['status'] == {'text': 'not capturing.', 'classes': []}, \
        report
    assert report['toasts'] == [{'type': 'err',
                                 'text': 'debugger refused'}], report


def test_a_failed_stop_toasts_and_leaves_the_status_line_alone(_tmp):
    """Same catch as the start, pinned apart because the stop also has a
    `!r.stopped` branch. """
    report = _run(_click('poll') + _click('STOP')
                  + 'sectionReport({ status: said(), toasts: toasts(),'
                    ' rows: rows().length });\n',
                  answers=(ANSWER_POLL, REFUSE_STOP))
    assert report['status'] == {'text': '3 request(s) on tab 11',
                                'classes': ['cyan']}, report
    assert report['toasts'] == [{'type': 'err', 'text': 'detach failed'}], \
        report
    assert report['rows'] == 3, report


def test_the_status_cell_is_three_way_with_a_hyphen_for_nothing(_tmp):
    """The text is `String(r.status || '-')`; `fetch-timings` renders ''.

    The 400 pins `>=` against `>`; the 301 reaches the middle branch. """
    report = _run(_click('poll') + 'sectionReport({ rows: rows() });\n',
                  answers=(ANSWER_POLL,))
    assert [row[0] for row in report['rows']] == [
        ['mono green', '200'], ['mono amber', '301'], ['mono red', '400']], \
        report
    bare = _run(_click('poll') + 'sectionReport({ rows: rows() });\n',
                setup=TABS + "const BARE = [{}];\n",
                answers=(answer('net-capture-get',
                                '{ count: 1, tabId: 11,'
                                ' requests: BARE }'),))
    assert bare['rows'][0][0] == ['mono green', '-'], bare
    assert bare['rows'][0][4] == ['num', '0 B'], bare


def test_a_poll_with_no_rows_says_so_and_still_counts(_tmp):
    """`render` writes the count before the empty check, so no stale count
    stands. """
    report = _run(_click('poll') + 'sectionReport({ sub: sub.textContent,'
                  ' list: list().textContent,'
                  ' rows: rows().length });\n',
                  answers=(ANSWER_POLL_NONE,))
    assert report['sub'] == '0 req', report
    assert report['list'] == 'no requests captured.', report
    assert report['rows'] == 0, report


def test_clicking_a_row_inserts_the_detail_just_below_it(_tmp):
    """`insertBefore(detail, tr.nextSibling)` lands at index 1; append is last.

    The pane is `td[colspan=5] > pre.pane`; `requestHeaders` is the request's
    `headers`. """
    report = _run(_click('poll') + 'body().children[0].click();\n'
                  + 'sectionReport({ open: detail().length,\n'
                    '  at: body().children.indexOf(detail()[0]),\n'
                    '  order: body().children.map((tr) =>\n'
                    '    tr.dataset.detail ? \'detail\' : tr.children[0]'
                    '.textContent),\n'
                    '  colspan: detail()[0].children[0]'
                    '.getAttribute(\'colspan\'),\n'
                    '  cursor: body().children[0].style.cursor,\n'
                    '  text: detailText() });\n',
                  answers=(ANSWER_POLL,))
    assert report['open'] == 1, report
    assert report['at'] == 1, report
    assert report['order'] == ['200', 'detail', '301', '400'], report
    assert report['colspan'] == '5', report
    assert report['cursor'] == 'pointer', report
    assert report['text'] == EXPECTED_DETAIL, report


def test_clicking_the_same_row_again_closes_the_detail(_tmp):
    """The toggle reads `tr.nextSibling`. The first row is clicked: on the last
    row an append and an insert coincide. """
    report = _run(_click('poll')
                  + 'const row = body().children[0];\n'
                    'row.click();\n'
                    'const open = detail().length;\n'
                    'row.click();\n'
                    'sectionReport({ open, closed: detail().length,\n'
                    '  rows: rows().length, requests: sent().length });\n',
                  answers=(ANSWER_POLL,))
    assert report['open'] == 1, report
    assert report['closed'] == 0, report
    assert report['rows'] == 3, report
    assert report['requests'] == 1, report


def test_a_body_of_exactly_two_thousand_characters_is_not_truncated(_tmp):
    """The comparison is `> 2000`; `>=` would note a truncation on an uncut
    body. """
    report = _run(_click('poll') + 'body().children[0].click();\n'
                  'sectionReport({ text: detailText() });\n',
                  setup=TABS + BODY_2000, answers=(ANSWER_ONE,))
    assert 'truncated' not in report['text'], report
    assert report['text'].count('q') == 2000, report


def test_a_body_of_two_thousand_and_one_characters_is_truncated(_tmp):
    report = _run(_click('poll') + 'body().children[0].click();\n'
                  'sectionReport({ text: detailText() });\n',
                  setup=TABS + BODY_2001, answers=(ANSWER_ONE,))
    assert '…(truncated 1 chars)' in report['text'], report
    assert report['text'].count('q') == 2000, report


def test_a_request_with_no_body_says_which_flag_fetches_one(_tmp):
    """`bodyBase64` is coerced to `false` so `JSON.stringify` keeps the key."""
    report = _run(_click('poll') + 'body().children[0].click();\n'
                  'sectionReport({ text: detailText() });\n',
                  setup=TABS + NO_BODY, answers=(ANSWER_ONE,))
    assert '"bodyBase64": false' in report['text'], report
    assert '"body": "(no body — use bodies=on)"' in report['text'], report


def test_a_capture_of_a_closed_tab_is_not_started(_tmp):
    report = _run(_set('tab', CHOSEN_TAB) + 'TABS.shift();\n'
                  'bus.emit({ type: "tab-unregistered" });\n' + SETTLED
                  + _click('START')
                  + 'sectionReport({ toasts: toasts() });\n',
                  answers=(ANSWER_START,))
    assert shared.commands(report) == [], report
    assert report['toasts'] == [{
        'type': 'err',
        'text': 'The chosen tab is closed. Choose again.'}], report
