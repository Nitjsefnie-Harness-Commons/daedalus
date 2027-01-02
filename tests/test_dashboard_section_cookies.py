#!/usr/bin/env python3
"""The cookies panel (`dashboard/sections/cookies.js`) mounted in Node and
driven."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dashsection_wave1 as shared  # noqa: E402
from _dashsection import section_runner  # noqa: E402

SECTION = ('sections/cookies.js',)

LIST = (
    "const LIST = [\n"
    "  { name: 'sid', value: 'abc', domain: '.example.com', path: '/',\n"
    "    secure: true, httpOnly: true, sameSite: 'lax' },\n"
    "  { name: 'plain', value: 'v2',\n"
    "  domain: 'cdn.example.com', path: '/sub' },\n"
    "];\n"
)

LISTING = "answer('cookies', { result: LIST });\n"
EMPTY = "answer('cookies', { result: [] });\n"
SET = "answer('set-cookie', { result: {} });\n"
CLEARED = "answer('clear-cookies', { result: { removed: 4 } });\n"
CLEARED_ZERO = "answer('clear-cookies', { result: { removed: 0 } });\n"
DROPPED = "answer('remove-cookie', { result: {} });\n"
GONE = "answer('remove-cookie', { error: 'cookie not found' });\n"
ABSENT = "answer('cookies', { result: null });\n"

SETTLED = ('await bounded(settle(), "after the click",'
           ' _dashnodeStepTimeoutMs);\n')


def scenario(body, *, setup=LIST, answers=(), plan=shared.COMMAND):
    # `setup` lands first: the answer table is written in the scope it defines.
    return ('(async () => {\n' + shared.SEED + shared.PRELUDE
            + shared.open_section(SECTION[0]) + setup + plan
            + shared.results(*answers)
            + 'const sub = new El("span");\n'
            + 'drive.selector("#s04 [data-sub]", sub);\n'
            + shared.MOUNT + body + '})().catch(leave);\n')


_run = section_runner(scenario, SECTION, plan=shared.COMMAND, setup=LIST)


def _list_for(query, how='click'):
    # Enter in the field reaches the command through its own listener.
    return ('container.find("[data-role=q]").value = "' + query + '";\n'
            + ('button("LIST").click();\n' if how == 'click'
               else 'pressEnter(container.find("[data-role=q]"));\n')
            + SETTLED)


def test_a_query_with_a_scheme_is_sent_as_a_url_and_not_a_domain(_tmp):
    # `url` and `domain` are alternatives, so the other key must be absent.
    report = _run(_list_for('https://example.com/app')
                  + 'sectionReport({ sub: sub.textContent,\n'
                    '  host: container.find("[data-role=table-host]")'
                    '.textContent });\n',
                  answers=(LISTING,))
    sent = shared.commands(report)[0]
    assert sent['type'] == 'cookies', report
    assert sent.get('url') == 'https://example.com/app', report
    assert 'domain' not in sent, report
    assert report['sub'] == '2 cookie(s)', report
    assert report['unplanned'] == [], report


def test_a_bare_domain_is_sent_as_a_domain_and_not_a_url(_tmp):
    # Driven through Enter: a listener wired to nothing would pass a click-only
    # case.
    report = _run(_list_for('example.com', how='enter')
                  + 'sectionReport({ rows: rowTexts(container.all()[0]) });\n',
                  answers=(LISTING,))
    sent = shared.commands(report)[0]
    assert sent.get('domain') == 'example.com', report
    assert 'url' not in sent, report
    assert [row[:5] for row in report['rows'][1:]] == [
        ['sid', 'abc', '.example.com', '/', 'S·H·l'],
        ['plain', 'v2', 'cdn.example.com', '/sub', ''],
    ], report


def test_the_flags_cell_joins_what_is_set_with_a_middle_dot(_tmp):
    # The join is U+00B7 with no spaces; `sameSite` shows its first letter.
    report = _run(_list_for('example.com')
                  + 'sectionReport({ rows: rowTexts(container.all()[0]) });\n',
                  answers=(LISTING,))
    flags = [row[4] for row in report['rows'][1:]]
    assert flags == ['S·H·l', ''], report
    assert flags[0].index('·') == 1, report


def test_a_value_longer_than_the_cap_is_truncated_with_an_ellipsis(_tmp):
    # The 140-character cap includes the ellipsis.
    report = _run(_list_for('a.test')
                  + 'sectionReport({ rows: rowTexts(container.all()[0]) });\n',
                  setup='const wide = { name: "wide",'
                        ' value: "x".repeat(141),\n'
                        '  domain: "a.test", path: "/" };\n'
                        'const exact = { name: "exact",'
                        ' value: "y".repeat(140),\n'
                        '  domain: "a.test", path: "/" };\n',
                  answers=("answer('cookies',"
                           " { result: [wide, exact] });\n",))
    cells = report['rows'][1:]
    assert len(cells[0][1]) == 140, report
    assert cells[0][1].endswith('…'), report
    assert cells[0][1].index('…') == 139, report
    assert cells[1][1] == 'y' * 140, report


def test_set_sends_no_flag_field_and_an_untrimmed_value(_tmp):
    # The form sets defaults, so the four flag keys are absent from the body.
    # The value is the one field read raw.
    report = _run('container.find("[data-role=q]").value = "a.test";\n'
                  'container.find("[data-role=su]")'
                  '.value = " https://shop.example.com/ ";\n'
                  'container.find("[data-role=sn]").value = " k ";\n'
                  'container.find("[data-role=sv]").value = "  pad  ";\n'
                  'container.find("[data-role=sp]").value = "";\n'
                  'button("SET").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  answers=(EMPTY, SET))
    sent = shared.commands(report)[0]
    assert sent['type'] == 'set-cookie', report
    assert sent['url'] == 'https://shop.example.com/', report
    assert sent['name'] == 'k', report
    assert sent['value'] == '  pad  ', report
    assert sent['path'] == '/', report
    # A blank domain input is absent, not an empty string.
    assert 'domain' not in sent, report
    for absent in ('httpOnly', 'secure', 'sameSite', 'expirationDate'):
        assert absent not in sent, (absent, report)
    assert report['toasts'] == [{'type': 'ok', 'text': 'set k'}], report


def test_set_sends_the_domain_when_one_was_typed(_tmp):
    # With no query there is no listing to refresh.
    report = _run('container.find("[data-role=su]")'
                  '.value = "https://shop.example.com/";\n'
                  'container.find("[data-role=sn]").value = "k";\n'
                  'container.find("[data-role=sd]").value = "  .a.test  ";\n'
                  'container.find("[data-role=sp]").value = "/deep";\n'
                  'button("SET").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  answers=(SET,))
    sent = shared.commands(report)[0]
    assert sent['domain'] == '.a.test', report
    assert sent['path'] == '/deep', report
    assert shared.types(report) == ['set-cookie'], report
    assert report['toasts'] == [{'type': 'ok', 'text': 'set k'}], report


def test_a_set_without_a_url_or_a_name_sends_nothing(_tmp):
    report = _run('container.find("[data-role=sv]").value = "v";\n'
                  'button("SET").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts() });\n',
                  answers=(SET,))
    assert shared.commands(report) == [], report
    assert report['requests'] == [], report
    assert report['toasts'] == [{'type': 'warn',
                                 'text': 'url + name are required'}], report


def test_an_empty_query_asks_the_bridge_for_nothing(_tmp):
    # The table host keeps its initial hint: nothing was asked, so nothing
    # rendered.
    report = _run('button("LIST").click();\n' + SETTLED
                  + 'sectionReport({ toasts: toasts(), sub: sub.textContent,\n'
                    '  host: container.find("[data-role=table-host]")'
                    '.textContent });\n',
                  answers=(LISTING,))
    assert report['requests'] == [], report
    assert report['sub'] == '', report
    assert report['host'] == 'enter a domain/url and click LIST.', report
    assert report['toasts'] == [{'type': 'warn',
                                 'text': 'enter domain or url'}], report


def test_a_removed_row_reloads_in_silence_and_a_failed_one_toasts(_tmp):
    # On failure the listing is not refetched, so the row does not vanish under
    # an error.
    ok = _run(_list_for('a.test')
              + 'const host = container.find("[data-role=table-host]");\n'
              'const del = button("remove", host);\n'
              'del.click();\n' + SETTLED
              + 'sectionReport({ toasts: toasts(), sub: sub.textContent });\n',
              answers=(LISTING, DROPPED))
    assert shared.types(ok) == ['cookies', 'remove-cookie', 'cookies'], ok
    assert ok['toasts'] == [], ok
    assert ok['sub'] == '2 cookie(s)', ok
    # The url is rebuilt from the cookie: scheme from `secure`, leading dot
    # dropped.
    removed = shared.commands(ok)[1]
    assert removed['type'] == 'remove-cookie', ok
    assert removed['url'] == 'https://example.com/', ok
    assert removed['name'] == 'sid', ok

    bad = _run(_list_for('a.test')
               + 'const host = container.find("[data-role=table-host]");\n'
               + 'const del = button("remove", host);\n'
               + 'del.click();\n' + SETTLED
               + 'sectionReport({ toasts: toasts() });\n',
               answers=(LISTING, GONE))
    assert shared.types(bad) == ['cookies', 'remove-cookie'], bad
    assert bad['toasts'] == [{'type': 'err',
                              'text': 'cookie not found'}], bad


def test_clear_all_arms_before_it_sends_and_reports_the_removed_count(
        _tmp):
    # The toast count is the bridge's `removed`, not the rows shown.
    report = _run('container.find("[data-role=q]").value = "a.test";\n'
                  'const clear = button("clear all");\n'
                  'clear.click();\n' + SETTLED
                  + 'const armed = { text: clear.textContent,\n'
                    '  has: clear.classList.contains("armed"),\n'
                    '  sent: REQUESTS.length };\n'
                  'clear.click();\n' + SETTLED
                  + 'sectionReport({ armed, toasts: toasts() });\n',
                  answers=(EMPTY, CLEARED))
    assert report['armed'] == {'text': 'confirm clear all', 'has': True,
                               'sent': 0}, report
    assert shared.types(report) == ['clear-cookies', 'cookies'], report
    bulk = shared.commands(report)[0]
    assert bulk['domain'] == 'a.test', report
    assert 'url' not in bulk, report
    assert report['toasts'] == [{'type': 'ok', 'text': 'cleared 4'}], report


def test_clear_all_with_an_empty_query_sends_nothing(_tmp):
    report = _run('const clear = button("clear all");\n'
                  'clear.click();\n' + SETTLED
                  + 'const armed = clear.textContent;\n'
                  'clear.click();\n' + SETTLED
                  + 'sectionReport({ armed, toasts: toasts() });\n',
                  answers=(CLEARED_ZERO,))
    assert report['armed'] == 'confirm clear all', report
    assert report['requests'] == [], report
    assert report['toasts'] == [{'type': 'warn',
                                 'text': 'enter domain or url first'}], \
        report


def test_an_absent_result_renders_the_empty_state_with_a_zero_count(_tmp):
    # The counter never singularises: one cookie reads `1 cookie(s)`.
    empty = _run(_list_for('a.test')
                 + 'sectionReport({ sub: sub.textContent,\n'
                   '  host: container.find("[data-role=table-host]")'
                   '.textContent });\n',
                 answers=(ABSENT,))
    assert empty['sub'] == '0 cookie(s)', empty
    assert empty['host'] == 'no cookies.', empty
    one = _run(_list_for('a.test')
               + 'sectionReport({ sub: sub.textContent });\n',
               answers=("answer('cookies',"
                        " { result: [{ name: 'k', value: 'v' }] });\n",))
    assert one['sub'] == '1 cookie(s)', one


def test_a_failed_listing_renders_the_error_pane(_tmp):
    # The previous rows must not stay on screen behind a toast.
    report = _run(_list_for('a.test')
                  + 'const host = container.find("[data-role=table-host]");\n'
                    + 'sectionReport({ sub: sub.textContent,\n'
                    + '  host: host.textContent,\n'
                    + '  pane: host.all().some((el) => '
                      'hasClass(el, "pane err")) });\n',
                  answers=("answer('cookies',"
                           " { error: 'cookie store unavailable' });\n",))
    assert report['pane'] is True, report
    assert report['host'] == 'cookie store unavailable', report
    # The counter is written inside `render`, which never ran.
    assert report['sub'] == '', report
    assert report['unplanned'] == [], report
