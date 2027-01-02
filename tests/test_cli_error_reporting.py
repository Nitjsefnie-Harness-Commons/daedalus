#!/usr/bin/env python3
"""The CLI's failure paths: one line, on one stream, never a traceback."""
import base64
import contextlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _drain  # noqa: E402
import _util  # noqa: E402
from _cli_helpers import (BRIDGE_ENV, CLI, cli_env, run_cli,  # noqa: E402
                          _answer_one_ext_command)
from _frontend import html_front_end  # noqa: E402
from _queueread import queued_command  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

from daedalus_cli import transport  # noqa: E402
from daedalus_cli.output import print_result  # noqa: E402

TOK = 'clitok'
NAME = _util.token_name(TOK)


# One malformed argument per handler module, each shaped to end in a traceback
# if unguarded.
MALFORMED_PER_MODULE = (
    ['close-tab', 'x'],
    ['inject-css', '--css', 'a{color:red}', '--chrome-tab', 'x'],
    ['screenshot', '--chrome-tab', 'abc'],
)


def test_a_malformed_argument_refuses_before_anything_is_printed(tmp):
    del tmp
    for argv in MALFORMED_PER_MODULE:
        r = run_cli(argv, cli_env(DAEDALUS_TOKEN=TOK))
        assert r.returncode == 2, (argv, r.returncode, r.stdout, r.stderr)
        assert r.stdout == '', (argv, r.stdout)
        assert 'usage:' in r.stderr, (argv, r.stderr)
        assert 'Traceback' not in r.stderr, (argv, r.stderr)


def test_a_200_with_an_html_body_is_a_connection_failure(tmp):
    # transport.api() decodes every 200's JSON inside its ConnectionFailed
    # handling, so HTML gives the Connection-failed line, not a
    # JSONDecodeError.
    del tmp
    with html_front_end() as base:
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        commands = (
            ['tabs'],                               # api() GET
            ['result', '--raw'],                    # api() GET /result
            ['cookies'],                            # api() PUT /command
            ['uploads', '--delete', '--id', 'x'],   # api_delete()
        )
        for command in commands:
            r = run_cli(command, env)
            assert r.returncode != 0, (command, r.returncode, r.stdout)
            assert 'Connection failed' in r.stderr, (command, r.stderr)
            assert 'Traceback' not in r.stderr, (command, r.stderr)
            assert r.stdout == '', (command, r.stdout)


def test_segment_status_reports_a_200_that_is_no_answer_as_a_failure(tmp):
    del tmp
    for body, declared in ((b'<html><body>sign in</body></html>', None),
                           (b'<html><body>', 400), (b'[1,2]', None)):
        with html_front_end(body=body, declared=declared) as base:
            r = run_cli(['segment-status', 'somejob'],
                        cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK))
        assert r.returncode != 0, (body, r.returncode, r.stdout)
        assert 'Connection failed' in r.stderr, (body, r.stderr)
        assert 'Traceback' not in r.stderr, (body, r.stderr)
        assert r.stdout == '', (body, r.stdout)


TABS = b'[{"tabId": 5, "age": 3, "title": "Interim Tab", "url": "u"}]'
ONE_OPENER = [sys.executable, '-c', (
    'import http.client as c\n'
    'from daedalus_cli.transport import api\n'
    'made = []\n'
    'real = c._create_https_context\n'
    'c._create_https_context = lambda *a: made.append(1) or real(*a)\n'
    'api("GET", "/x"); api("GET", "/x")\n'
    'print(len(made) == 1)')]


def test_missing_css_file_names_the_path_without_a_traceback(tmp):
    missing = str(Path(tmp) / 'missing.css')
    for command in ('inject-css', 'remove-css'):
        r = run_cli([command, '--file', missing], cli_env(DAEDALUS_TOKEN=TOK))
        assert r.returncode == 1 and not r.stdout, (command, r)
        assert len(r.stderr.splitlines()) == 1, (command, r.stderr)
        assert missing in r.stderr, (command, r.stderr)


def test_screenshot_cannot_write_to_a_missing_directory(tmp):
    path = str(Path(tmp) / 'missing' / 'shot.png')
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, root):
        status, upload = _util.post_json(base + '/upload', {
            'token': TOK, 'id': 'shot', 'filename': 'shot.png',
            'data': base64.b64encode(b'capture').decode()})
        assert status == 200, upload
        code, out, err, _ = _answer_one_ext_command(
            base, root, ['screenshot', '--output', path], upload,
            cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK))
    assert code == 1 and 'uploaded:' in out and 'Saved to' not in out, out
    errors = [line for line in err.splitlines()
              if not line.startswith(transport.NO_BROWSER)]
    assert len(errors) == 1 and path in errors[0], err


def test_closed_stdout_is_quiet_at_write_and_at_flush(tmp):
    del tmp
    # Closing the only reader before spawning avoids racing the first write.
    for unbuffered in ('', '1'):
        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        with os.fdopen(write_fd, 'wb') as sink, \
                html_front_end(body=TABS) as url:
            env = cli_env(DAEDALUS_URL=url, DAEDALUS_TOKEN=TOK,
                          PYTHONUNBUFFERED=unbuffered)
            r = subprocess.run(CLI + ['tabs'], cwd=str(_util.ROOT), env=env,
                               stdout=sink, stderr=subprocess.PIPE, timeout=60)
        assert (r.returncode, r.stderr) == (1, b''), (unbuffered, r)


def test_interim_responses_before_the_final_one_are_skipped(tmp):
    # Two interim statuses (103 alone reds); last row: one opener, two
    # requests.
    del tmp
    rows = (
        (CLI + ['tabs'], TABS, 'Interim Tab'),
        (CLI + ['segment-status', 'somejob'],
         b'{"sig": "s", "count": 0, "done": []}', 'Segments: 0\n'),
        (ONE_OPENER, b'[]', 'True\n'),
    )
    for argv, body, shown in rows:
        with html_front_end(body=body, interim=(103, 102)) as base:
            r = subprocess.run(
                argv, cwd=str(_util.ROOT), capture_output=True, text=True,
                env=cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK),
                encoding='utf-8', timeout=60)
        assert (r.returncode, r.stderr) == (0, ''), (argv, r)
        assert shown in r.stdout, (argv, r.stdout)


def test_interim_skipping_is_bounded(tmp):
    # The stand-in then answers, so an unbounded skip would succeed. `101`
    # stays final; a final error after interim ones is still a status.
    del tmp
    bad_gateway = b'{"error": "bad gateway"}'
    rows = (
        ((102,) * 100, 200, TABS, 0, ''),
        ((102,) * 101, 200, TABS, 1,
         'Connection failed: got more than 100 interim responses\n'),
        ((101,), 200, TABS, 1, 'HTTP 101: \n'),
        ((103,), 502, bad_gateway, 1, "HTTP 502: {'error': 'bad gateway'}\n"),
    )
    for interim, status, body, code, stderr in rows:
        with html_front_end(status, body, interim=interim) as base:
            r = run_cli(['tabs'], cli_env(DAEDALUS_URL=base,
                                          DAEDALUS_TOKEN=TOK))
        assert (r.returncode, r.stderr) == (code, stderr), (len(interim), r)


def test_an_error_result_reports_on_stderr_with_stdout_left_for_data(tmp):
    del tmp
    stdout, stderr = io.StringIO(), io.StringIO()
    code = None
    with contextlib.redirect_stdout(stdout), \
            contextlib.redirect_stderr(stderr):
        try:
            print_result(
                {'id': 'job9', 'result': None, 'error': 'boom', 'ts': 1})
        except SystemExit as exit_request:
            code = exit_request.code
    assert code == 1, (code, stdout.getvalue(), stderr.getvalue())
    out, err = stdout.getvalue(), stderr.getvalue()
    assert 'ERROR: boom' in err, err
    assert 'job9' in err, err
    assert out == '', out


def test_cdp_sends_a_chrome_tab_zero_instead_of_dropping_it(tmp):
    # A truthy guard would drop zero and run on the active tab. Real Chrome tab
    # ids are positive, so this pins the guard's shape, not a reachable state.
    bridge_env = {'DAEDALUS_TOKEN': TOK, 'DAEDALUS_TOKEN_OVERRIDE': ''}
    with _util.bridge(tmp, env=bridge_env) as (base, docroot):
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        proc = subprocess.Popen(
            CLI + ['cdp', 'Page.enable', '--chrome-tab', '0'],
            cwd=str(_util.ROOT), env=env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding='utf-8')
        try:
            qdir = Path(docroot) / 'commands' / f'{NAME}_extension'
            queued = queued_command(qdir, 'the cdp command')
        finally:
            _drain.kill_and_drain(proc)
    assert queued.get('tabId') == 0, queued


BAD_GATEWAY_PAGE = b'<html><body>502 upstream is not answering</body></html>'


def test_a_non_json_error_body_reaches_the_operator(tmp):
    # The body is read once for JSON and again for the fallback; a consumed
    # response's second read is empty, leaving a bare "HTTP 502:".
    del tmp
    with html_front_end(502, BAD_GATEWAY_PAGE) as base:
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        commands = (
            ['tabs'],                               # api
            ['uploads', '--delete', '--id', 'x'],   # api_delete
            ['segment-status', 'somejob'],          # the segment-job mint
        )
        for command in commands:
            r = run_cli(command, env)
            assert r.returncode != 0, (command, r.returncode, r.stdout)
            assert 'HTTP 502' in r.stderr, (command, r.stderr)
            assert 'upstream is not answering' in r.stderr, (command, r.stderr)


def test_a_command_that_never_left_is_a_plain_failure(tmp):
    del tmp
    for port in (_util.free_port(), 'x'):  # nothing listens; no port at all
        for command in (['tabs'], ['navigate', '-b', 'https://example.com/']):
            r = run_cli(command, cli_env(
                DAEDALUS_URL=f'http://127.0.0.1:{port}', DAEDALUS_TOKEN=TOK))
            assert r.returncode == 1, (command, r)
            assert r.stderr.startswith('Connection failed: '), (command, r)


def test_a_lost_answer_to_a_command_is_an_unknown_outcome(tmp):
    # Rows: a cut-off body, then a proxy's report that its upstream was lost;
    # the bridge's own error status stays a plain failure.
    del tmp
    for status, body, declared, unknown in (
            (200, b'{"ok"', 40, 'Connection failed: IncompleteRead('),
            (502, b'', 40, 'Connection failed: IncompleteRead('),
            (502, b'', None, 'HTTP 502: '), (504, b'', None, 'HTTP 504: '),
            (500, b'', None, '')):
        with html_front_end(status, body, declared) as base:
            r = run_cli(['navigate', '-b', 'https://example.com/'],
                        cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK))
        assert (r.returncode, r.stdout) == (1, ''), (status, r)
        if unknown:
            assert r.stderr.startswith(
                'Outcome unknown: the answer to the command was lost '
                f'({unknown}'), (status, r)
            assert r.stderr.endswith(
                transport.CHECK_FIRST + '\n'), r
        else:
            assert r.stderr == 'HTTP 500: \n', r


def test_a_command_says_when_no_browser_is_connected(tmp):
    del tmp
    for browser, code, said in (
            ('absent', 1, transport.STILL_QUEUED + '\n'),
            ('reconnecting', 0, transport.NO_BROWSER
             + ' right now; it may be reconnecting.\n'),
            ('contested', 0, transport.CONTESTED + '.\n'),
            ('connected', 0, '')):
        body = json.dumps({'did': 'd1', 'browser': browser}).encode()
        with html_front_end(200, body) as base:
            r = run_cli(['exec', '-b', 'a', '1', '--no-result'],
                        cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK))
        assert (r.returncode, r.stderr) == (code, said), (browser, r)


def test_missing_token_is_an_error(tmp):
    # No DAEDALUS_TOKEN_OVERRIDE and no DAEDALUS_TOKEN: required() must refuse
    # before any HTTP.
    r = run_cli(['tabs'], cli_env(DAEDALUS_URL='http://127.0.0.1:1'))
    assert r.returncode != 0, (r.returncode, r.stdout)
    assert 'DAEDALUS_TOKEN is not set' in r.stderr, r.stderr
