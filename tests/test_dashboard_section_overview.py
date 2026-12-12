#!/usr/bin/env python3
"""The overview panel (counters, clear button, SSE event log), mounted in Node.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dashsection_wave1 as shared  # noqa: E402
from _dashsection import section_runner  # noqa: E402

SECTION = ('sections/overview.js',)

# Assigned in `setup`, so the mount reads `sessionStart` from it.
CLOCK = "Date.now = () => 1750000000000;\n"

TABS = ("const TABS = [{ tabId: 11, title: 'first tab',\n"
        "  url: 'https://one.example.com/one' },\n"
        "  { tabId: 22, title: '', url: 'https://two.example.com/two' }];\n")
TABS_PLAN = "drive.route('/tabs', { json: TABS });\n"
TABS_FAILING = ("drive.route('/tabs',"
                " { status: 500, json: { error: 'tabs unavailable' } });\n")

# The page's status line is outside the section's container
# (`dashboard/index.html:115`). A selector the grammar declines is refused
# and the refusal swallowed, leaving the cell on its markup's `0`.
STATUS_LINE = ("const statusLine = new El('div');\n"
               "const statusCells = (count) => {\n"
               "  const made = [];\n"
               "  for (let i = 0; i < count; i += 1) {\n"
               "    const cell = new El('span');\n"
               "    cell.className = 'sl-meta';\n"
               "    cell.dataset.meta = 'tab-count';\n"
               "    cell.textContent = '0';\n"
               "    statusLine.appendChild(cell);\n"
               "    made.push(cell);\n"
               "  }\n"
               "  document.body.appendChild(statusLine);\n"
               "  return made;\n"
               "};\n")

META_ONE = STATUS_LINE + "const meta = statusCells(1)[0];\n"
META_TWO = STATUS_LINE + "const [metaA, metaB] = statusCells(2);\n"

# A row is `[timestamp, type, body]`; the timestamp depends on the zone, so
# readers skip it. A missing cell reads `null`, so a row the section did not
# build fails as a diff rather than a TypeError three readers deep.
READERS = ("const logEl = container.find('[data-role=log]');\n"
           "const stat = (key) => container.find('[data-stat=' + key + ']');\n"
           "const cell = (row, at) => (row.children[at]\n"
           "  ? row.children[at].textContent : null);\n"
           "const bodies = () => logEl.children.map((row) => cell(row, 2));\n"
           "const types = () => logEl.children.map((row) => cell(row, 1));\n")


def scenario(body, *, setup=CLOCK + TABS + META_ONE + TABS_PLAN,
             answers=(), plan=shared.COMMAND):
    return ('(async () => {\n' + shared.SEED + shared.PRELUDE
            + shared.open_section(SECTION[0]) + setup + plan
            + shared.results(*answers)
            + shared.MOUNT + READERS + shared.SETTLE + body
            + '})().catch(leave);\n')


_run = section_runner(scenario, SECTION, plan=shared.COMMAND,
                      setup=CLOCK + TABS + META_ONE + TABS_PLAN)


def test_the_mount_shows_the_placeholder_over_two_zeroed_clocks(_tmp):
    """`renderRate` appends the suffix as a child, so `0ev/min` is what ships.
    """
    report = _run('sectionReport({ rows: logEl.children.length,\n'
                  '  text: logEl.textContent,\n'
                  '  session: stat("session").textContent,\n'
                  '  rate: stat("rate").textContent,\n'
                  '  last: stat("last").textContent,\n'
                  '  tabs: stat("tabs").textContent });\n')
    assert report['unplanned'] == [], report
    assert report['rows'] == 1, report
    assert report['text'] == 'waiting for events…', report
    assert report['session'] == '00:00', report
    assert report['rate'] == '0ev/min', report
    assert report['last'] == '—', report
    assert report['tabs'] == '2', report


def test_the_mount_writes_the_tab_count_onto_the_stat_and_the_meta_bar(_tmp):
    """The status line starts on its markup's `0`, so the `2` is the section's
    write.
    """
    report = _run('sectionReport({ tabs: stat("tabs").textContent,\n'
                  '  meta: meta.textContent,\n'
                  '  targets: REQUESTS.map((r) => r.target) });\n')
    assert report['unplanned'] == [], report
    assert report['targets'] == ['/tabs'], report
    assert report['tabs'] == '2', report
    assert report['meta'] == '2', report


def test_without_a_token_the_refresh_writes_the_dash_and_asks_nothing(_tmp):
    """The stat holds the mount's count, so the dash is this write, not the
    default.
    """
    report = _run('const before = { tabs: stat("tabs").textContent,\n'
                  '  meta: meta.textContent, targets: REQUESTS.length };\n'
                  'localStorage.removeItem("daedalus-token");\n'
                  'drive.fire(1);\n'
                  'await bounded(settle(), "after the tokenless refresh",'
                  ' _dashnodeStepTimeoutMs);\n'
                  'sectionReport({ before,\n'
                  '  tabs: stat("tabs").textContent,\n'
                  '  meta: meta.textContent,\n'
                  '  targets: REQUESTS.length });\n',
                  setup=CLOCK + TABS + META_ONE + TABS_PLAN)
    assert report['unplanned'] == [], report
    assert report['before'] == {'tabs': '2', 'meta': '2', 'targets': 1}, \
        report
    assert report['tabs'] == '—', report
    assert report['meta'] == '2', report
    assert report['targets'] == 1, report


def test_a_refused_tab_list_writes_the_dash_and_leaves_the_meta_bar_alone(
        _tmp):
    """The meta-bar query sits below the `await` that threw, so the status line
    keeps the event's count. Rendered, not logged, hence the recorder.
    """
    report = _run('const before = { tabs: stat("tabs").textContent,\n'
                  '  meta: meta.textContent, targets: REQUESTS.length };\n'
                  'bus.emit({ type: "tabs-synced", count: 4 });\n'
                  'const synced = { tabs: stat("tabs").textContent,\n'
                  '  meta: meta.textContent };\n'
                  'drive.fire(1);\n'
                  'await bounded(settle(), "after the refused refresh",'
                  ' _dashnodeStepTimeoutMs);\n'
                  'sectionReport({ before, synced,\n'
                  '  tabs: stat("tabs").textContent,\n'
                  '  meta: meta.textContent, errors: ERRORS,\n'
                  '  targets: REQUESTS.map((r) => r.target) });\n',
                  setup=CLOCK + TABS + META_ONE + TABS_FAILING)
    assert report['unplanned'] == [], report
    assert report['before'] == {'tabs': '—', 'meta': '0', 'targets': 1}, report
    assert report['synced'] == {'tabs': '4', 'meta': '4'}, report
    assert report['tabs'] == '—', report
    assert report['meta'] == '4', report
    assert report['targets'] == ['/tabs', '/tabs'], report
    assert report['errors'] == [], report


def test_a_result_names_its_channel_its_ids_and_whether_it_failed(_tmp):
    """A falsy `tabId` or `resultId`, zero included, is a placeholder; an
    unknown world passes through.
    """
    report = _run('bus.emit({ type: "result", world: "cdp", ok: true,\n'
                  '  tabId: 5, resultId: "r-9" });\n'
                  'bus.emit({ type: "result", ok: false });\n'
                  'bus.emit({ type: "result", world: "page-main", ok: true,\n'
                  '  tabId: 0, resultId: "" });\n'
                  'bus.emit({ type: "result",\n'
                  '  world: "page:one.example.com",\n'
                  '  ok: true, tabId: 7, resultId: "r-1" });\n'
                  'sectionReport({ types: types(), bodies: bodies(),\n'
                  '  rate: stat("rate").textContent,\n'
                  '  last: stat("last").textContent });\n')
    assert report['unplanned'] == [], report
    assert report['types'] == ['result'] * 4, report
    assert report['bodies'] == [
        'tab=7  id=r-1  channel=page:one.example.com  ok',
        'tab=·  id=·  channel=page-main  ok',
        'tab=·  id=·  channel=·  err',
        'tab=5  id=r-9  channel=cdp  ok',
    ], report
    assert report['last'] == 'result', report
    assert report['rate'] == '4ev/min', report


def test_a_tab_update_names_its_title_then_its_url_then_neither(_tmp):
    report = _run('bus.emit({ type: "tab-updated", tabId: 3,\n'
                  '  title: "A page", url: "https://one.example.com/one" });\n'
                  'bus.emit({ type: "tab-updated", tabId: 4, title: "",\n'
                  '  url: "https://two.example.com/two" });\n'
                  'bus.emit({ type: "tab-updated", tabId: 5, title: "",\n'
                  '  url: "" });\n'
                  'bus.emit({ type: "tab-updated", tabId: 6,\n'
                  '  title: "T".repeat(100), url: "" });\n'
                  'sectionReport({ types: types(), bodies: bodies(),\n'
                  '  rate: stat("rate").textContent });\n')
    assert report['unplanned'] == [], report
    assert report['types'] == ['tab-updated'] * 4, report
    assert report['bodies'] == [
        '6 · ' + 'T' * 79 + '…',
        '5 · ',
        '4 · https://two.example.com/two',
        '3 · A page',
    ], report
    assert report['rate'] == '4ev/min', report


def test_the_first_event_clears_the_placeholder_and_stacks_newest_first(
        _tmp):
    """An unnamed type falls through to `JSON.stringify`, which keeps a later
    bus section readable here first.
    """
    report = _run('const before = { rows: logEl.children.length,\n'
                  '  text: logEl.textContent };\n'
                  'bus.emit({ type: "tab-unregistered", tabId: 4 });\n'
                  'const afterFirst = { rows: logEl.children.length,\n'
                  '  text: logEl.textContent };\n'
                  'bus.emit({ type: "tabs-synced", count: 3 });\n'
                  'bus.emit({ type: "whatever", n: 1 });\n'
                  'sectionReport({ before, afterFirst, types: types(),\n'
                  '  bodies: bodies(), last: stat("last").textContent });\n')
    assert report['unplanned'] == [], report
    assert report['before'] == {'rows': 1, 'text': 'waiting for events…'}, \
        report
    # The placeholder is gone, not merely covered.
    assert report['afterFirst'] == {
        'rows': 1,
        'text': _stamp(1750000000000) + 'tab-unregistered4 removed',
    }, report
    assert report['types'] == [
        'whatever', 'tabs-synced', 'tab-unregistered'], report
    assert report['bodies'] == ['{"type":"whatever","n":1}',
                                '3 tab(s) registered',
                                '4 removed'], report
    assert report['last'] == 'whatever', report


def test_the_log_keeps_two_hundred_rows_while_the_rate_keeps_all_of_them(
        _tmp):
    """A cap shared with the rate would read `200ev/min`; one applied at push
    time would leave the sixth event, not the 205th.
    """
    report = _run('for (let i = 1; i <= 205; i += 1) {\n'
                  '  bus.emit({ type: "tab-updated", tabId: i,\n'
                  '    title: "tab " + i });\n'
                  '}\n'
                  'sectionReport({ rows: logEl.children.length,\n'
                  '  newest: bodies()[0], oldest: bodies()[199],\n'
                  '  rate: stat("rate").textContent });\n')
    assert report['unplanned'] == [], report
    assert report['rows'] == 200, report
    assert report['newest'] == '205 · tab 205', report
    assert report['oldest'] == '6 · tab 6', report
    assert report['rate'] == '205ev/min', report


def test_the_clear_button_empties_the_log_and_leaves_the_rate_alone(_tmp):
    """The rate window is a separate array and survives the clear; the
    `hasEvents` reset lets the next event remove the `cleared.` row.
    """
    report = _run('bus.emit({ type: "tab-unregistered", tabId: 4 });\n'
                  'bus.emit({ type: "tab-unregistered", tabId: 5 });\n'
                  'const filled = { rows: logEl.children.length,\n'
                  '  rate: stat("rate").textContent };\n'
                  'button("clear").click();\n'
                  'const cleared = { rows: logEl.children.length,\n'
                  '  text: logEl.textContent,\n'
                  '  rate: stat("rate").textContent };\n'
                  'bus.emit({ type: "tab-unregistered", tabId: 6 });\n'
                  'sectionReport({ filled, cleared, types: types(),\n'
                  '  bodies: bodies(), rate: stat("rate").textContent,\n'
                  '  clicks: CLICKS.length });\n')
    assert report['unplanned'] == [], report
    assert report['filled'] == {'rows': 2, 'rate': '2ev/min'}, report
    assert report['cleared'] == {'rows': 1, 'text': 'cleared.',
                                 'rate': '2ev/min'}, report
    assert report['types'] == ['tab-unregistered'], report
    assert report['bodies'] == ['6 removed'], report
    assert report['rate'] == '3ev/min', report
    assert report['clicks'] == 1, report


def test_an_internal_event_is_dropped_whole_and_the_next_one_is_not(_tmp):
    """The `tabs-synced` branch is the arm a shallow assertion misses: it would
    overwrite the tab count the mount spent a fetch on.
    """
    report = _run('bus.emit({ type: "tab-updated", tabId: 1,\n'
                  '  title: "hidden", __internal: true });\n'
                  'const afterInternal = { rows: logEl.children.length,\n'
                  '  text: logEl.textContent,\n'
                  '  rate: stat("rate").textContent,\n'
                  '  last: stat("last").textContent };\n'
                  'bus.emit({ type: "tab-updated", tabId: 2,\n'
                  '  title: "shown" });\n'
                  'bus.emit({ type: "tabs-synced", count: 8,\n'
                  '  __internal: true });\n'
                  'sectionReport({ afterInternal, types: types(),\n'
                  '  bodies: bodies(), rate: stat("rate").textContent,\n'
                  '  tabs: stat("tabs").textContent,\n'
                  '  meta: meta.textContent,\n'
                  '  errors: ERRORS,\n'
                  '  last: stat("last").textContent });\n')
    assert report['unplanned'] == [], report
    assert report['afterInternal'] == {
        'rows': 1,
        'text': 'waiting for events…',
        'rate': '0ev/min',
        'last': '—'}, report
    assert report['types'] == ['tab-updated'], report
    assert report['bodies'] == ['2 · shown'], report
    assert report['rate'] == '1ev/min', report
    assert report['tabs'] == '2', report
    assert report['meta'] == '2', report
    assert report['last'] == 'tab-updated', report
    # A guard that refused by throwing is invisible above; only the recorder
    # sees it.
    assert report['errors'] == [], report


def test_a_synced_event_rewrites_the_stat_and_every_meta_count(_tmp):
    report = _run('bus.emit({ type: "tabs-synced", count: 4 });\n'
                  'sectionReport({ tabs: stat("tabs").textContent,\n'
                  '  a: metaA.textContent, b: metaB.textContent,\n'
                  '  body: bodies()[0] });\n',
                  setup=TABS + META_TWO + TABS_PLAN)
    assert report['unplanned'] == [], report
    assert report['tabs'] == '4', report
    assert report['a'] == '4', report
    assert report['b'] == '4', report
    assert report['body'] == '4 tab(s) registered', report


def test_the_rate_window_evicts_on_a_new_event_and_on_its_own_trim(_tmp):
    """The window is filtered in two places: the late event at t+70s reaches
    only `bumpRate`'s filter, and only the trims reach the interval's.

    The 59/60 pairs are the boundary, reached by driving the clock.
    """
    report = _run('Date.now = () => 1750000000000;\n'
                  'bus.emit({ type: "tab-updated", tabId: 1,\n'
                  '  title: "one" });\n'
                  'const afterOne = stat("rate").textContent;\n'
                  'Date.now = () => 1750000030000;\n'
                  'bus.emit({ type: "tab-updated", tabId: 2,\n'
                  '  title: "two" });\n'
                  'const afterTwo = stat("rate").textContent;\n'
                  'Date.now = () => 1750000070000;\n'
                  'bus.emit({ type: "tab-updated", tabId: 3, title: "x" });\n'
                  'const afterLate = stat("rate").textContent;\n'
                  'Date.now = () => 1750000089000;\n'
                  'drive.fire(3);\n'
                  'const kept = stat("rate").textContent;\n'
                  'Date.now = () => 1750000090000;\n'
                  'drive.fire(3);\n'
                  'const dropped = stat("rate").textContent;\n'
                  'Date.now = () => 1750000130000;\n'
                  'drive.fire(3);\n'
                  'sectionReport({ afterOne, afterTwo, afterLate, kept,\n'
                  '  dropped, empty: stat("rate").textContent,\n'
                  '  rows: logEl.children.length });\n')
    assert report['unplanned'] == [], report
    assert report['afterOne'] == '1ev/min', report
    assert report['afterTwo'] == '2ev/min', report
    assert report['afterLate'] == '2ev/min', report
    assert report['kept'] == '2ev/min', report
    assert report['dropped'] == '1ev/min', report
    assert report['empty'] == '0ev/min', report
    # The window ages the rate, not the log.
    assert report['rows'] == 3, report


def test_the_mount_parks_exactly_the_three_intervals_it_names(_tmp):
    """The periods are asserted because the interval id carries none.

    3725 s renders `62:05`, which a clock wrapped at an hour would not.
    """
    report = _run('const before = { tabs: stat("tabs").textContent,\n'
                  '  session: stat("session").textContent,\n'
                  '  rate: stat("rate").textContent,\n'
                  '  requests: REQUESTS.length };\n'
                  'Date.now = () => 1750000065000;\n'
                  'drive.fire(1);\n'
                  'await bounded(settle(), "after the tab refresh",'
                  ' _dashnodeStepTimeoutMs);\n'
                  'const afterTabs = { tabs: stat("tabs").textContent,\n'
                  '  session: stat("session").textContent,\n'
                  '  rate: stat("rate").textContent,\n'
                  '  requests: REQUESTS.length };\n'
                  'Date.now = () => 1750000060000;\n'
                  'drive.fire(2);\n'
                  'const oneMinute = stat("session").textContent;\n'
                  'Date.now = () => 1750003725000;\n'
                  'drive.fire(2);\n'
                  'sectionReport({ timers: drive.live(),\n'
                  '  delays: drive.delays(), before, afterTabs,\n'
                  '  oneMinute, over: stat("session").textContent,\n'
                  '  meta: meta.textContent });\n')
    assert report['unplanned'] == [], report
    assert report['timers'] == [1, 2, 3], report
    assert report['delays'] == [8000, 1000, 2000], report
    assert report['before'] == {'tabs': '2', 'session': '00:00',
                                'rate': '0ev/min', 'requests': 1}, report
    assert report['afterTabs'] == {'tabs': '2', 'session': '00:00',
                                   'rate': '0ev/min', 'requests': 2}, report
    assert report['oneMinute'] == '01:00', report
    assert report['over'] == '62:05', report
    assert report['meta'] == '2', report


def test_a_row_stamps_the_clock_the_event_arrived_on(_tmp):
    """The stamp is read at the push, not at the mount."""
    report = _run('Date.now = () => 1750000000000;\n'
                  'bus.emit({ type: "tab-unregistered", tabId: 4 });\n'
                  'const first = logEl.children[0].children[0].textContent;\n'
                  'Date.now = () => 1750003661000;\n'
                  'bus.emit({ type: "tab-unregistered", tabId: 5 });\n'
                  'sectionReport({ first,\n'
                  '  second: logEl.children[0].children[0].textContent,\n'
                  '  order: bodies() });\n')
    assert report['unplanned'] == [], report
    assert report['first'] == _stamp(1750000000000), report
    assert report['second'] == _stamp(1750003661000), report
    assert report['order'] == ['5 removed', '4 removed'], report


def _stamp(ms):
    """`fmtTime` renders in the host's zone, so the expectation is computed in
    it.
    """
    return time.strftime('%H:%M:%S', time.localtime(ms / 1000))
