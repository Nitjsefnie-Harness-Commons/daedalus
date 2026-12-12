#!/usr/bin/env python3
"""The fetch-timings panel (`dashboard/sections/fetch-timings.js`) mounted in
Node and driven."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dashsection_wave1 as shared  # noqa: E402
from _dashsection import section_runner  # noqa: E402

SECTION = ('sections/fetch-timings.js',)

EXTRA = r"""
const list = () => container.find('[data-role=list]');
const meta = () => container.find('[data-role=meta]');
const cells = (root) => root.all().filter((el) => el.tag === 'tr')
  .map((tr) => tr.children.map((td) => [td.className, td.textContent]));
const panes = (root) => root.all().filter((el) => el.tag === 'pre')
  .map((el) => [el.className, el.textContent]);
const sent = () => REQUESTS.filter((r) => r.target === '/command')
  .map((r) => r.body);
const withoutToken = () => localStorage.removeItem('daedalus-token');
"""

# The worker records all nine members on the success leg
# (`extension/worker/messaging.js:110`); its error leg (`:136`) sets only
# `url`, `method`, `error`, `ms_total` and `ts`, so an error entry keeps those.
ENTRY = ("const E = (over) => Object.assign({ url:"
         " 'https://one.example.com/asset.js', method: 'GET',"
         " status: 200, bodySize: 2048, ms_bodyDecode: 1.5,"
         " ms_fetch: 12.25, ms_encode: 0.5, ms_total: 14.25,"
         " ts: 1750000000000 }, over || {});\n")

ONE = ENTRY + 'const T = [E({})];\n'
NONE = 'const T = [];\n'
TWO = ENTRY + ("const T = [E({ url: 'https://one.example.com/a.js' }),\n"
               "  E({ url: 'https://one.example.com/b.js' })];\n")
FOUR = ENTRY + ("const T = [10, 20, 30, 40].map((n) => E({ ms_total: n,\n"
                "  url: 'https://one.example.com/' + n + '.js' }));\n")
FAILED = ("const T = [{ url: 'https://one.example.com/x.m3u8',\n"
          "  method: 'GET', error: 'timeout', ms_total: 1200.5,\n"
          "  ts: 1750000000000 }];\n")
MIXED = ENTRY + ("const T = [E({ url: 'https://one.example.com/a.js' }),\n"
                 "  E({ url: 'https://one.example.com/b.js' }),\n"
                 "  { url: 'https://one.example.com/x.m3u8',\n"
                 "    method: 'POST', error: 'aborted', ms_total: 3.5,\n"
                 "    ts: 1750000000000 }];\n")
NO_STATUS = ENTRY + "const T = [E({ status: undefined })];\n"
ZERO_STATUS = ENTRY + "const T = [E({ status: 0 })];\n"

# A 4xx is recorded on the success leg (`messaging.js:113`) with no `error`,
# so the red class is the only sign of failure.
LONG_URL = 'https://one.example.com/' + 'b' * 90 + '.js'
CUT = LONG_URL[:99] + '…'
LONG = (ENTRY + "const U = 'https://one.example.com/' + 'b'.repeat(90)"
        " + '.js';\n")
# 400 is the `>= 400` boundary; 404 shows the branch is not read at the edge
# alone.
OK_AND_404 = LONG + ("const T = [E({ url: U }),\n"
                     "  E({ url: U, status: 400 }),\n"
                     "  E({ url: U, status: 404 })];\n")
LONG_ERROR = ("const U = 'https://one.example.com/' + 'b'.repeat(90)"
              " + '.js';\n"
              "const T = [{ url: U, method: 'GET', error: 'timeout',\n"
              "  ms_total: 5, ts: 1750000000000 }];\n")


def answer(expr, native='true'):
    return ("answer('fetch-timings', { result: { timings: " + expr
            + ", hasNativeToBase64: " + native + " } });\n")


# One answer for every case; the setup decides what `T` holds.
ANSWER = answer('T')
ANSWER_NO_NATIVE = "answer('fetch-timings', { result: { timings: T } });\n"
ANSWER_NULL = "answer('fetch-timings', { result: null });\n"
ANSWER_REFUSED = ("answer('fetch-timings',"
                  " { error: 'buffer unavailable' });\n")

REFUSED_COMMAND = ("drive.route('/command',"
                   " { status: 503, error: 'bridge down' });\n")

SETTLED = ('await bounded(settle(), "after the click",'
           ' _dashnodeStepTimeoutMs);\n')


def scenario(body, *, setup='', answers=(), plan=shared.COMMAND):
    # `setup` lands first: the answer table is written in the scope it defines.
    return ('(async () => {\n' + shared.SEED + shared.PRELUDE + EXTRA
            + shared.open_section(SECTION[0]) + setup + plan
            + shared.results(*answers)
            + 'const sub = new El("span");\n'
            + 'drive.selector("#s08 [data-sub]", sub);\n'
            + shared.MOUNT + shared.SETTLE + body
            + '})().catch(leave);\n')


_run = section_runner(scenario, SECTION, plan=shared.COMMAND, setup='')


def test_the_mount_sends_a_bare_fetch_timings_and_renders_a_row(_tmp):
    # The handler reads only `cmd.reset` and `cmd._execution`
    # (`extension/worker/tabs.js:31-32`), so a defaulted pair added by the
    # panel would be dead members.
    report = _run('sectionReport({ sub: sub.textContent,\n'
                  '  head: headers(list()),\n'
                  '  rows: cells(list()) });\n',
                  setup=ONE, answers=(ANSWER,))
    assert shared.types(report) == ['fetch-timings'], report
    assert sorted(shared.commands(report)[0]) == [
        'id', 'tab', 'token', 'type'], report
    assert report['head'] == ['method', 'status', 'size', 'decode',
                              'fetch', 'encode', 'total', 'url'], report
    assert report['rows'][1] == [
        ['mono', 'GET'], ['mono green', '200'], ['num', '2.0 KB'],
        ['num dim', '1.5'], ['num', '12.25'], ['num dim', '0.5'],
        ['num cyan', '14.25'], ['url', 'https://one.example.com/asset.js'],
    ], report
    assert report['unplanned'] == [], report


def test_a_single_entry_is_counted_in_the_singular(_tmp):
    report = _run('sectionReport({ sub: sub.textContent });\n',
                  setup=ONE, answers=(ANSWER,))
    assert report['sub'] == '1 entry', report


def test_no_entries_and_two_entries_are_both_plural(_tmp):
    # The count is written above the empty-state return.
    empty = _run('sectionReport({ sub: sub.textContent,'
                 '  list: list().textContent });\n',
                 setup=NONE, answers=(ANSWER,))
    assert empty['sub'] == '0 entries', empty
    assert empty['list'] == 'ring buffer empty.', empty
    two = _run('sectionReport({ sub: sub.textContent });\n',
               setup=TWO, answers=(ANSWER,))
    assert two['sub'] == '2 entries', two


def test_rows_are_rendered_in_the_reverse_of_the_buffer_order(_tmp):
    # The worker keeps the newest last (`extension/worker/util.js:88-91`).
    report = _run('sectionReport({ rows: cells(list()).slice(1) });\n',
                  setup=TWO, answers=(ANSWER,))
    assert [row[7][1] for row in report['rows']] == [
        'https://one.example.com/b.js',
        'https://one.example.com/a.js'], report


def test_the_native_flag_turns_the_meta_span_green_or_amber(_tmp):
    # The buffer is all failures, so the meta span holds the flag alone.
    on = _run('sectionReport({ text: meta().textContent,\n'
              '  className: meta().children[1].className });\n',
              setup=FAILED, answers=(answer('T', 'true'),))
    assert on['className'] == 'green', on
    assert on['text'] == 'nativeToBase64 = true', on
    off = _run('sectionReport({ text: meta().textContent,\n'
               '  className: meta().children[1].className });\n',
               setup=FAILED, answers=(answer('T', 'false'),))
    assert off['className'] == 'amber', off
    assert off['text'] == 'nativeToBase64 = false', off


def test_a_result_with_no_native_flag_reads_as_undefined_and_amber(_tmp):
    report = _run('sectionReport({ text: meta().textContent,\n'
                  '  className: meta().children[1].className });\n',
                  setup=FAILED, answers=(ANSWER_NO_NATIVE,))
    assert report['text'] == 'nativeToBase64 = undefined', report
    assert report['className'] == 'amber', report


def test_the_count_is_written_before_a_result_that_is_not_an_object(_tmp):
    # The count is written before the unguarded dereference of `r`, so a null
    # result leaves `0 entries` beside the error.
    report = _run('sectionReport({ sub: sub.textContent,\n'
                  '  pane: panes(list()),\n'
                  '  meta: meta().textContent });\n',
                  setup=ONE, answers=(ANSWER_NULL,))
    assert report['sub'] == '0 entries', report
    assert len(report['pane']) == 1, report
    assert report['pane'][0][0] == 'pane err', report
    assert 'hasNativeToBase64' in report['pane'][0][1], report
    assert report['meta'] == '', report


def test_the_median_of_an_even_count_is_the_upper_middle(_tmp):
    # Four entries report 30 where a true median reports 25.
    report = _run('sectionReport({ text: meta().textContent });\n',
                  setup=FOUR, answers=(ANSWER,))
    assert report['text'] == ('nativeToBase64 = true'
                              '  ·  median 30ms'
                              '  ·  mean 25ms'
                              '  ·  4/4 ok'), report


def test_a_status_cell_reads_green_when_the_status_is_missing_or_zero(_tmp):
    # `e.status >= 400` is false for both; the text is `String(e.status ||
    # '')`.
    missing = _run('sectionReport({ rows: cells(list()).slice(1) });\n',
                   setup=NO_STATUS, answers=(answer('T'),))
    assert missing['rows'][0][1] == ['mono green', ''], missing
    zero = _run('sectionReport({ rows: cells(list()).slice(1) });\n',
                setup=ZERO_STATUS, answers=(answer('T'),))
    assert zero['rows'][0][1] == ['mono green', ''], zero
    assert shared.commands(zero)[0].get('status') is None, zero


def test_an_error_row_renders_four_bare_cells_and_the_error_in_the_url(_tmp):
    # The error leg records none of size, decode, fetch and encode; the
    # reason follows the url behind TWO spaces.
    report = _run('sectionReport({ rows: cells(list()).slice(1) });\n',
                  setup=FAILED, answers=(answer('T'),))
    assert report['rows'] == [[['mono', 'GET'], ['mono red', 'ERR'],
                               ['', ''], ['', ''], ['', ''], ['', ''],
                               ['num', '1200.5'],
                               ['url red', 'https://one.example.com'
                                '/x.m3u8  (timeout)']]], report


def test_entries_that_all_failed_get_no_stats_block(_tmp):
    # A median over an empty array has no value to render.
    report = _run('sectionReport({ text: meta().textContent,'
                  '  rows: cells(list()).slice(1) });\n',
                  setup=FAILED, answers=(answer('T'),))
    assert report['text'] == 'nativeToBase64 = true', report
    assert len(report['rows']) == 1, report


def test_a_success_row_with_a_server_error_status_reads_red(_tmp):
    # A 4xx has no `error` key, so it takes the success branch and the status
    # cell alone says the fetch failed.
    report = _run('sectionReport({ rows: cells(list()).slice(1) });\n',
                  setup=OK_AND_404, answers=(ANSWER,))
    # The buffer is rendered reversed, so the 404 is the row on top.
    assert [row[1] for row in report['rows']] == [
        ['mono red', '404'], ['mono red', '400'], ['mono green', '200']], \
        report
    # Filled timing cells tell a red success row from the error row's bare
    # ones.
    assert report['rows'][1][6] == ['num cyan', '14.25'], report
    assert len(LONG_URL) == 117, LONG_URL


def test_a_url_over_a_hundred_characters_is_cut_in_both_row_kinds(_tmp):
    report = _run('sectionReport({ rows: cells(list()).slice(1) });\n',
                  setup=OK_AND_404, answers=(ANSWER,))
    assert [row[7] for row in report['rows']] == [
        ['url', CUT], ['url', CUT], ['url', CUT]], report
    failed = _run('sectionReport({ rows: cells(list()).slice(1) });\n',
                  setup=LONG_ERROR, answers=(ANSWER,))
    assert failed['rows'][0][7] == [
        'url red', CUT + '  (timeout)'], failed


def test_the_stats_block_counts_the_entries_that_worked(_tmp):
    # An error entry moves the denominator only.
    report = _run('sectionReport({ text: meta().textContent,'
                  '  rows: cells(list()).slice(1) });\n',
                  setup=MIXED, answers=(ANSWER,))
    assert report['text'] == ('nativeToBase64 = true'
                              '  ·  median 14ms'
                              '  ·  mean 14ms'
                              '  ·  2/3 ok'), report
    assert report['rows'][0][7] == [
        'url red',
        'https://one.example.com/x.m3u8  (aborted)'], report


def test_the_meta_span_survives_a_load_that_failed(_tmp):
    # `clear(metaEl)` is only on the success leg, so the previous native-base64
    # verdict stays beside the error; the verdict is still true.
    report = _run('withoutToken();\n'
                  'button("refresh").click();\n' + SETTLED
                  + 'sectionReport({ text: meta().textContent,\n'
                    '  pane: panes(list()) });\n',
                  setup=FAILED, answers=(ANSWER,))
    assert report['text'] == 'nativeToBase64 = true', report
    assert len(report['pane']) == 1, report
    assert report['pane'][0][0] == 'pane err', report
    assert report['pane'][0][1].startswith('No token set'), report
    # The token was gone before the click, so nothing reached the wire.
    assert shared.types(report) == ['fetch-timings'], report


def test_the_refresh_click_sends_no_reset(_tmp):
    # A forwarded click event would turn the argument into a `reset`.
    report = _run('button("refresh").click();\n' + SETTLED
                  + 'sectionReport({});\n',
                  setup=ONE, answers=(ANSWER,))
    first, second = shared.commands(report)
    assert 'reset' not in first, report
    assert 'reset' not in second, report
    assert second['type'] == 'fetch-timings', report


def test_the_reset_arms_on_the_first_click_and_sends_on_the_second(_tmp):
    # The first click sends NOTHING, so the two-click test cannot pass against
    # a handler that ran on the first.
    report = _run('const reset = button("reset buffer");\n'
                  'const before = REQUESTS.length;\n'
                  'reset.click();\n'
                  'const mid = { parked: drive.live().length,\n'
                  '  label: reset.textContent, armed: reset.className,\n'
                  '  requests: REQUESTS.length };\n'
                  'reset.click();\n' + SETTLED
                  + 'sectionReport({ before, mid, sent: sent().map(\n'
                    '  (b) => [b.type, b.reset]) });\n',
                  setup=ONE, answers=(ANSWER,))
    assert report['mid']['parked'] > 0, report
    assert report['mid']['label'] == 'confirm reset', report
    assert 'armed' in report['mid']['armed'], report
    assert report['mid']['requests'] == report['before'], report
    assert report['sent'] == [
        ['fetch-timings', None], ['fetch-timings', True]], report


def test_an_armed_reset_expires_to_disarmed_when_only_its_timer_runs(_tmp):
    # The expiring half of the armed control: the other armed-control tests
    # all answer the arm with a second click.
    report = _run('const reset = button("reset buffer");\n'
                  'const before = REQUESTS.length;\n'
                  'reset.click();\n'
                  'const parked = drive.live();\n'
                  'const armed = { label: reset.textContent,\n'
                  '  classes: reset.className,\n'
                  '  requests: REQUESTS.length };\n'
                  'for (const id of parked) drive.fire(id);\n'
                  'const expired = { label: reset.textContent,\n'
                  '  classes: reset.className,\n'
                  '  requests: REQUESTS.length };\n'
                  'reset.click();\n'
                  'const rearmed = { label: reset.textContent,\n'
                  '  requests: REQUESTS.length };\n'
                  'sectionReport({ before, parked, armed, expired,\n'
                  '  rearmed, sent: sent().map((b) =>\n'
                  '    [b.type, b.reset]) });\n',
                  setup=ONE, answers=(ANSWER,))
    assert report['parked'], report
    assert report['armed']['label'] == 'confirm reset', report
    assert 'armed' in report['armed']['classes'], report
    assert report['expired']['label'] == 'reset buffer', report
    assert 'armed' not in report['expired']['classes'], report
    assert report['expired']['requests'] == report['before'], report
    assert report['rearmed']['label'] == 'confirm reset', report
    assert report['rearmed']['requests'] == report['before'], report
    assert report['sent'] == [['fetch-timings', None]], report


def test_a_reset_that_failed_renders_the_error_pane_and_still_toasts_ok(_tmp):
    # `sectionLoad()` never rejects, so the toast is unconditional. Toast and
    # pane are asserted together: either alone passes a one-sided handler.
    report = _run('const reset = button("reset buffer");\n'
                  'reset.click();\n'
                  'reset.click();\n' + SETTLED
                  + 'sectionReport({ pane: panes(list()),\n'
                    '  toasts: toasts(),\n'
                    '  sent: sent().map((b) => [b.type, b.reset]) });\n',
                  setup=ONE, answers=(ANSWER_REFUSED,))
    assert report['toasts'] == [{'type': 'ok', 'text': 'reset'}], report
    assert len(report['pane']) == 1, report
    assert report['pane'][0][0] == 'pane err', report
    assert report['pane'][0][1] == 'buffer unavailable', report


def test_a_reset_that_worked_toasts_ok_and_leaves_no_pane(_tmp):
    report = _run('const reset = button("reset buffer");\n'
                  'reset.click();\n'
                  'reset.click();\n' + SETTLED
                  + 'sectionReport({ pane: panes(list()),\n'
                    '  toasts: toasts(), rows: cells(list()).length });\n',
                  setup=ONE, answers=(ANSWER,))
    assert report['toasts'] == [{'type': 'ok', 'text': 'reset'}], report
    assert report['pane'] == [], report
    assert report['rows'] == 2, report


def test_a_command_the_bridge_refused_answers_nothing_at_all(_tmp):
    # `api.js:56-58` throws on a non-200, so the result loop is never reached.
    report = _run('sectionReport({ pane: panes(list()) });\n',
                  setup=ONE, answers=(), plan=REFUSED_COMMAND)
    assert shared.types(report) == ['fetch-timings'], report
    assert shared.legs(report)['poll'] == [], report
    assert shared.legs(report)['consume'] == [], report
    assert report['pane'][0][1] == 'HTTP 503: bridge down', report
