#!/usr/bin/env python3
"""Every branch of do_cdp, do_close_tab, do_fetch_timings and
do_ext_self_reload."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _cli_dispatch  # noqa: E402
from _cli_handler_wire import _api_put, _ext_cmd, _wait_result  # noqa: E402
import _util  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

from daedalus_cli import commands_browser  # noqa: E402

run_cli = _cli_dispatch.run_cli
run_cli_exit = _cli_dispatch.run_cli_exit

# Spelled out, not read from daedalus_cli.output: an expected value taken from
# the module under test pins nothing.
IN = '←'
TOK = 'clitok'


# Folds only the two spellings `output._output_markers` documents, so any other
# marker fails the comparisons.
def _rendered(out):
    return out.replace('<-', IN)


def _envelope(**over):
    base = {'id': 'x', 'result': {}, 'error': None, 'ts': 1}
    return dict(base, **over)


def test_do_cdp_sends_empty_params_and_neither_option_when_none_given(tmp):
    del tmp
    body = {'id': '_cdp', 'type': 'cdp', 'method': 'Page.captureScreenshot',
            'params': {}, 'token': TOK, 'tab': 'extension'}
    plan = [_api_put(body), _wait_result('_cdp', 'd1', 30)]
    recorded, out = run_cli(
        ['cdp', 'Page.captureScreenshot'],
        [{'did': 'd1'},
         _envelope(id='_cdp', result={'format': 'png'})],
        module=commands_browser, plan=plan, token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert recorded.timeouts == [30], recorded.timeouts
    assert _rendered(out) == f'{IN} _cdp\n{{\n  "format": "png"\n}}\n', \
        repr(out)

    cases = (
        ('Page.navigate', ['-p', '{"url": "https://example.com/"}'],
         {'url': 'https://example.com/'}, {}, {}, f'{IN} _cdp\n{{}}\n'),
        ('Page.enable', ['--chrome-tab', '0'], {}, {'tabId': 0}, {},
         f'{IN} _cdp\n{{}}\n'),
        ('Profiler.enable', ['--keep-session'], {}, {'keep_session': True},
         {}, f'{IN} _cdp\n{{}}\n'),
        ('Profiler.stop', ['--release-session'], {},
         {'release_session': True}, {}, f'{IN} _cdp\n{{}}\n'),
    )
    for method, flags, params, fields, result, expected in cases:
        body = {'id': '_cdp', 'type': 'cdp', 'method': method,
                'params': params, 'token': TOK, 'tab': 'extension', **fields}
        plan = [_api_put(body), _wait_result('_cdp', 'd1', 30)]
        recorded, out = run_cli(
            ['cdp', method, *flags],
            [{'did': 'd1'}, _envelope(id='_cdp', result=result)],
            module=commands_browser, plan=plan, token=TOK)

        assert recorded.api_calls == [('PUT', '/command', body)], \
            recorded.api_calls
        assert recorded.timeouts == [30], recorded.timeouts
        assert _rendered(out) == expected, repr(out)


def test_do_cdp_renders_the_header_cells_the_result_carries(tmp):
    del tmp
    body = {'id': '_cdp', 'type': 'cdp', 'method': 'Runtime.evaluate',
            'params': {}, 'token': TOK, 'tab': 'extension'}
    plan = [_api_put(body), _wait_result('_cdp', 'd1', 30)]
    _recorded, out = run_cli(
        ['cdp', 'Runtime.evaluate'],
        [{'did': 'd1'},
         _envelope(id='_cdp', result='captured', tabId='tab9',
                   world='page:main', exec_ms=5)],
        module=commands_browser, plan=plan, token=TOK)

    assert _rendered(out) == (
        f'{IN} _cdp  tab=tab9  @channel=page:main  5ms\ncaptured\n'), repr(out)


def test_do_cdp_prints_the_whole_envelope_as_json_when_raw(tmp):
    del tmp
    body = {'id': '_cdp', 'type': 'cdp', 'method': 'Page.enable', 'params': {},
            'token': TOK, 'tab': 'extension'}
    plan = [_api_put(body), _wait_result('_cdp', 'd1', 30)]
    _recorded, out = run_cli(
        ['cdp', 'Page.enable', '--raw'],
        [{'did': 'd1'},
         _envelope(id='_cdp', result={'format': 'png'})],
        module=commands_browser, plan=plan, token=TOK)

    assert out == (
        '{\n'
        '  "id": "_cdp",\n'
        '  "result": {\n'
        '    "format": "png"\n'
        '  },\n'
        '  "error": null,\n'
        '  "ts": 1\n'
        '}\n'), repr(out)


def test_do_cdp_exits_when_no_result_arrives(tmp):
    del tmp
    body = {'id': '_cdp', 'type': 'cdp', 'method': 'Page.enable', 'params': {},
            'token': TOK, 'tab': 'extension'}
    plan = [_api_put(body), _wait_result('_cdp', 'd1', 30)]
    code, out = run_cli_exit(['cdp', 'Page.enable'], [{'did': 'd1'}, None],
                             module=commands_browser, plan=plan, token=TOK)

    assert code == 'Timeout (30s)', code
    assert out == '', repr(out)


def test_do_close_tab_sends_several_ids_as_a_list(tmp):
    del tmp
    body = {'id': '_close_tab', 'type': 'close-tab', 'token': TOK,
            'tab': 'extension', 'tabIds': [101, 102, 103]}
    plan = [_api_put(body), _wait_result('_close_tab', 'd2', 10)]
    recorded, out = run_cli(
        ['close-tab', '101', '102', '103'],
        [{'did': 'd2'},
         _envelope(id='_close_tab', result={'closed': [101, 102, 103]})],
        module=commands_browser, plan=plan, token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert out == 'Closed 3 tab(s): [101, 102, 103]\n', repr(out)

    cases = (
        ([101], {'tabId': 101}, {'closed': [101]},
         'Closed 1 tab(s): [101]\n'),
        ([101, 102], {'tabIds': [101, 102]},
         {'errors': [{'id': 102, 'error': 'no such tab'},
                     {'id': 101, 'error': 'busy'}]},
         'Failed tab 102: no such tab\nFailed tab 101: busy\n'),
        ([101, 102], {'tabIds': [101, 102]},
         {'closed': [101], 'errors': [{'id': 102, 'error': 'busy'}]},
         'Closed 1 tab(s): [101]\nFailed tab 102: busy\n'),
        ([101], {'tabId': 101}, {'errors': [{}]}, 'Failed tab ?: \n'),
    )
    for ids, fields, answer, expected in cases:
        body = {'id': '_close_tab', 'type': 'close-tab', 'token': TOK,
                'tab': 'extension', **fields}
        plan = [_api_put(body), _wait_result('_close_tab', 'd2', 10)]
        recorded, out = run_cli(
            ['close-tab', *map(str, ids)],
            [{'did': 'd2'}, _envelope(id='_close_tab', result=answer)],
            module=commands_browser, plan=plan, token=TOK)

        assert recorded.api_calls == [('PUT', '/command', body)], \
            recorded.api_calls
        assert out == expected, repr(out)


def test_do_close_tab_says_so_when_no_tab_was_affected(tmp):
    # Reachable whenever the extension matched nothing; silence would look like
    # a crash.
    del tmp
    body = {'id': '_close_tab', 'type': 'close-tab', 'token': TOK,
            'tab': 'extension', 'tabId': 101}
    plan = [_api_put(body), _wait_result('_close_tab', 'd2', 10)]
    _recorded, out = run_cli(
        ['close-tab', '101'],
        [{'did': 'd2'}, _envelope(id='_close_tab', result={})],
        module=commands_browser, plan=plan, token=TOK)

    assert out == 'No tabs affected\n', repr(out)


def test_do_close_tab_exits_when_no_result_arrives(tmp):
    del tmp
    body = {'id': '_close_tab', 'type': 'close-tab', 'token': TOK,
            'tab': 'extension', 'tabId': 101}
    plan = [_api_put(body), _wait_result('_close_tab', 'd2', 10)]
    code, out = run_cli_exit(['close-tab', '101'], [{'did': 'd2'}, None],
                             module=commands_browser, plan=plan, token=TOK)

    assert code == 'Timeout (10s)', code
    assert out == '', repr(out)


def test_do_close_tab_exits_with_the_error_the_extension_reported(tmp):
    del tmp
    body = {'id': '_close_tab', 'type': 'close-tab', 'token': TOK,
            'tab': 'extension', 'tabId': 101}
    plan = [_api_put(body), _wait_result('_close_tab', 'd2', 10)]
    code, out = run_cli_exit(
        ['close-tab', '101'],
        [{'did': 'd2'},
         {'id': '_close_tab', 'error': 'Extension asleep', 'ts': 1}],
        module=commands_browser, plan=plan, token=TOK)

    assert code == 'Error: Extension asleep', code
    assert out == '', repr(out)


FIRST = {'method': 'GET', 'status': 200, 'bodySize': 1048576,
         'ms_bodyDecode': 1, 'ms_fetch': 11, 'ms_encode': 2, 'ms_total': 14,
         'url': 'https://cdn.example.com/first.ts'}
SECOND = {'method': 'POST', 'status': 206, 'bodySize': 2097152,
          'ms_bodyDecode': 3, 'ms_fetch': 33, 'ms_encode': 4,
          'ms_total': 40, 'url': 'https://cdn.example.com/second.ts'}
ABORTED = {'method': 'GET', 'error': 'net::ERR_ABORTED', 'ms_total': 5,
           'url': 'https://cdn.example.com/bad.ts'}

COLUMNS = 'method status       size   decode    fetch   encode    total  url'
# 49 spaces: the `ERR` cell's padding, the empty size and timer cells, and the
# total's padding.
ERR_GAP = ' ' * 49


def _timings(*entries, count=None, native=False):
    return {'timings': list(entries), 'hasNativeToBase64': native,
            'count': len(entries) if count is None else count}


def test_do_fetch_timings_asks_without_a_reset_and_renders_the_table(tmp):
    # Size is MiB to two decimals: divisor 1024 twice, not 1000; ten wide
    # including the `M`.
    del tmp
    recorded, out = run_cli(
        ['fetch-timings'], [_timings(FIRST, SECOND)],
        module=commands_browser,
        plan=[_ext_cmd('_fetch_timings', 'fetch-timings', {})], token=TOK)

    assert recorded.calls == [('_fetch_timings', 'fetch-timings', {})], \
        recorded.calls
    assert recorded.timeouts == [10], recorded.timeouts
    assert out == (
        'Fetch timings: 2 entries  nativeToBase64=False\n'
        f'{COLUMNS}\n'
        'GET       200      1.00M        1       11        2       14  '
        'https://cdn.example.com/first.ts\n'
        'POST      206      2.00M        3       33        4       40  '
        'https://cdn.example.com/second.ts\n'
        '\n2 successful: total median=27ms mean=27ms '
        'fetch median=22ms encode median=3ms\n'), repr(out)


def test_do_fetch_timings_carries_the_reset_flag_only_when_it_was_given(tmp):
    del tmp
    recorded, out = run_cli(
        ['fetch-timings', '--reset'], [_timings(FIRST)],
        module=commands_browser,
        plan=[_ext_cmd('_fetch_timings', 'fetch-timings', {'reset': True})],
        token=TOK)

    assert recorded.calls == [('_fetch_timings', 'fetch-timings',
                               {'reset': True})], recorded.calls
    assert out == (
        'Fetch timings: 1 entries  nativeToBase64=False\n'
        f'{COLUMNS}\n'
        'GET       200      1.00M        1       11        2       14  '
        'https://cdn.example.com/first.ts\n'
        '\n1 successful: total median=14ms mean=14ms '
        'fetch median=11ms encode median=2ms\n'), repr(out)


def test_do_fetch_timings_prints_the_buffer_as_json_when_raw(tmp):
    # native=True here so the header's two spellings are held apart.
    del tmp
    _recorded, out = run_cli(
        ['fetch-timings', '--raw'],
        [_timings(FIRST, count=7, native=True)],
        module=commands_browser,
        plan=[_ext_cmd('_fetch_timings', 'fetch-timings', {})], token=TOK)

    assert out == (
        'Fetch timings: 7 entries  nativeToBase64=True\n'
        '[\n'
        '  {\n'
        '    "method": "GET",\n'
        '    "status": 200,\n'
        '    "bodySize": 1048576,\n'
        '    "ms_bodyDecode": 1,\n'
        '    "ms_fetch": 11,\n'
        '    "ms_encode": 2,\n'
        '    "ms_total": 14,\n'
        '    "url": "https://cdn.example.com/first.ts"\n'
        '  }\n'
        ']\n'), repr(out)


def test_do_fetch_timings_says_so_when_the_buffer_is_empty(tmp):
    # The early return matters: a median over an empty buffer would crash.
    del tmp
    _recorded, out = run_cli(
        ['fetch-timings'], [_timings()],
        module=commands_browser,
        plan=[_ext_cmd('_fetch_timings', 'fetch-timings', {})], token=TOK)

    assert out == (
        'Fetch timings: 0 entries  nativeToBase64=False\n(empty)\n'), repr(out)


def test_do_fetch_timings_renders_a_failed_entry_in_its_own_columns(tmp):
    del tmp
    _recorded, out = run_cli(
        ['fetch-timings'], [_timings(ABORTED)],
        module=commands_browser,
        plan=[_ext_cmd('_fetch_timings', 'fetch-timings', {})], token=TOK)

    assert out == (
        'Fetch timings: 1 entries  nativeToBase64=False\n'
        f'{COLUMNS}\n'
        f'GET    ERR{ERR_GAP}5  '
        'https://cdn.example.com/bad.ts (net::ERR_ABORTED)\n'), repr(out)

    _recorded, out = run_cli(
        ['fetch-timings'], [_timings(ABORTED, ABORTED)],
        module=commands_browser,
        plan=[_ext_cmd('_fetch_timings', 'fetch-timings', {})], token=TOK)

    row = (f'GET    ERR{ERR_GAP}5  '
           'https://cdn.example.com/bad.ts (net::ERR_ABORTED)\n')
    assert out == (
        'Fetch timings: 2 entries  nativeToBase64=False\n'
        f'{COLUMNS}\n' + row + row), repr(out)


def test_do_fetch_timings_counts_the_whole_buffer_not_the_tail_it_shows(tmp):
    del tmp
    _recorded, out = run_cli(
        ['fetch-timings', '-n', '1'], [_timings(FIRST, SECOND)],
        module=commands_browser,
        plan=[_ext_cmd('_fetch_timings', 'fetch-timings', {})], token=TOK)

    assert out == (
        'Fetch timings: 2 entries  nativeToBase64=False\n'
        f'{COLUMNS}\n'
        'POST      206      2.00M        3       33        4       40  '
        'https://cdn.example.com/second.ts\n'
        '\n2 successful: total median=27ms mean=27ms '
        'fetch median=22ms encode median=3ms\n'), repr(out)


def test_do_ext_self_reload_reports_the_version_it_reloaded_from(tmp):
    del tmp
    recorded, out = run_cli(
        ['ext-self-reload'], [{'version': '2.7.1'}],
        module=commands_browser,
        plan=[_ext_cmd('_ext_reload', 'ext-reload', {})], token=TOK)

    assert recorded.calls == [('_ext_reload', 'ext-reload', {})], \
        recorded.calls
    assert out == ('Extension reloading from v2.7.1 — will reconnect '
                   'SSE automatically\n'), repr(out)

    _recorded, out = run_cli(
        ['ext-self-reload'], [{}],
        module=commands_browser,
        plan=[_ext_cmd('_ext_reload', 'ext-reload', {})], token=TOK)

    assert out == ('Extension reloading from v? — will reconnect '
                   'SSE automatically\n'), repr(out)
