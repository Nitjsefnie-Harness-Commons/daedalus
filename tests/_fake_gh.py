"""An executable double for `gh`, and the environment that puts it on PATH."""

import contextlib
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WINDOWS = sys.platform.startswith('win')

# Naming any one of these makes an answer a spec; naming none makes it a 200
# body.
RESPONSE = frozenset({'status', 'headers', 'body'})
OUTCOME = frozenset({'exit', 'stderr', 'stdout'})

REASONS = {200: 'OK', 400: 'Bad Request', 403: 'Forbidden',
           404: 'Not Found', 429: 'Too Many Requests',
           500: 'Internal Server Error'}

# A REST path arrives as the final argument, GraphQL on stdin; fragments match
# either,
# so one answers file serves this tree and a base commit's scripts.
GRAPHQL_MARK = 'graphql'

# The variable a watcher publishes its poll index under, logged with every
# request.
POLL_MARK = 'DAEDALUS_WATCHER_POLL'

# A path whose existence releases held calls.
GATE = 'DAEDALUS_FAKE_GH_GATE'
# Hold entries and releases go here, not in the call log, where they would
# count as calls.
RELEASES = 'DAEDALUS_FAKE_GH_RELEASES'


def _hold():
    # Logged before this runs, so a reader can see a call entered and still
    # open.
    # No bound, by design: a bound would turn the hold into a guess expiring
    # silently.
    # The client's GH_TIMEOUT and the caller's `finally` open the gate; a
    # caller
    # SIGKILLed outright leaves the fake here for the life of the box.
    path = os.environ.get(GATE)
    if path is None:
        return
    # Recorded once inside the wait: above the loop it would not prove the call
    # is
    # held, and per poll it would stop being a count.
    entered = False
    while not os.path.exists(path):
        if not entered:
            _recorded('entered', path)
            entered = True
        time.sleep(0.02)
    _recorded('release', path)


def _recorded(stage, path):
    # Absent when no record was named, so a fake that is not holding writes
    # nothing.
    log = os.environ.get(RELEASES)
    if log is None:
        return
    _logged(log, {'t': time.time(), 'gate': path, 'stage': stage})


def _self_test(launcher):
    done = subprocess.run([str(launcher), '--self-test'], capture_output=True,
                          text=True, timeout=60)
    if done.returncode != 0 or 'fake gh ready' not in done.stdout:
        raise AssertionError(
            f'the fake gh launcher does not run on this platform: '
            f'rc={done.returncode} out={done.stdout!r} err={done.stderr!r}')


def _write_atomic(path, text):
    # One step, so a poll never reads half an answer.
    tmp = path.with_name(path.name + '.new')
    tmp.write_text(text, encoding='utf-8')
    os.replace(tmp, path)


def _load_answers(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def _logged(log, entry):
    with open(log, 'a', encoding='utf-8') as handle:
        handle.write(json.dumps(entry) + '\n')


def _entries(log):
    # A torn last line is ignored.
    if not os.path.exists(log):
        return []
    out = []
    with open(log, encoding='utf-8') as handle:
        for line in handle:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def _fixture(answers, request):
    # A list answer is successive pages, consumed in order with the last
    # repeated;
    # counting logged calls needs no counter that could race between watcher
    # processes. The count is taken before this call is logged.
    for fragment, answer in answers.items():
        if fragment in request:
            if isinstance(answer, list):
                prior = sum(1 for entry in _entries(os.environ[
                    'DAEDALUS_FAKE_GH_LOG'])
                    if entry.get('fragment') == fragment)
                return fragment, answer[min(prior, len(answer) - 1)]
            return fragment, answer
    return None, None


class Unmodelled(Exception):
    """A fixture asked for a shape this fake will not invent."""


def _response(answer):
    # `exit` and `stderr` are what `gh` leaves behind; `stdout` replaces the
    # rendered response outright. A wrong field type is refused by name.
    spec = (answer if isinstance(answer, dict)
            and set(answer) & (RESPONSE | OUTCOME)
            else {'body': answer})
    out = {'status': 200, 'headers': {}, 'body': '',
           'exit': None, 'stderr': None, 'stdout': None}
    for name, kind in (('status', int), ('headers', dict),
                       ('exit', int), ('stderr', str), ('stdout', str)):
        if name in spec and not isinstance(spec[name], kind):
            raise Unmodelled(f'the {name} field is {spec[name]!r}, '
                             f'which is not {kind.__name__}')
        if name in spec:
            out[name] = spec[name]
    out['body'] = spec.get('body', '')
    return out


def _render(status, headers, text):
    if status not in REASONS:
        raise Unmodelled(f'there is no reason phrase for HTTP {status}, so a '
                         'status line written for one would be a guess')
    lines = [f'HTTP/2.0 {status} {REASONS[status]}']
    for name, value in headers.items():
        lines.append(f'{name}: {value}')
    return '\r\n'.join(lines) + '\r\n\r\n' + text


def main(argv):
    if argv[:1] == ['--self-test']:
        print('fake gh ready')
        return 0
    request = (sys.stdin.read() if GRAPHQL_MARK in argv
               else (argv[-1] if argv else ''))
    answers = _load_answers(os.environ['DAEDALUS_FAKE_GH_ANSWERS'])
    fragment, response = _fixture(answers, request)
    _logged(os.environ['DAEDALUS_FAKE_GH_LOG'],
            {'t': time.time(), 'argv': list(argv), 'request': request,
             'fragment': fragment, 'poll': os.environ.get(POLL_MARK),
             'pid': os.getpid()})
    if response is None:
        # Refused before the hold: nothing would open its gate.
        sys.stderr.write(f'fake gh: no fixture carries {request[:200]!r}\n')
        return 1
    _hold()
    try:
        return _respond(response, argv)
    except Unmodelled as exc:
        sys.stderr.write(f'fake gh: this fake does not model {exc}\n')
        return 2


def _respond(response, argv):
    # `gh` exits 1 on any error status and writes `gh: ... (HTTP NNN)` to
    # stderr; a
    # suite overrides that with `exit` and `stderr` because a throttled GraphQL
    # query is a 200 that exits 1 over a limit.
    spec = _response(response)
    status = spec['status']
    text = (spec['body'] if isinstance(spec['body'], str)
            else json.dumps(spec['body']))
    # Headers only when asked: base scripts never ask and cannot parse them.
    if '-i' in argv or '--include' in argv:
        text = (spec['stdout'] if spec['stdout'] is not None
                else _render(status, spec['headers'], text))
    elif spec['stdout'] is not None:
        raise Unmodelled('a stdout it was handed, on a call that asked for no '
                         'header block: answering the rendered response '
                         'instead would ignore it')
    if os.environ.get('DAEDALUS_FAKE_GH_CRLF'):
        # What a Windows text stream does to a response that already spells its
        # line endings.
        text = text.replace('\n', '\r\n')
    if text:
        sys.stdout.write(text + '\n')
    if spec['stderr'] is not None:
        sys.stderr.write(spec['stderr'])
    elif status >= 400:
        sys.stderr.write(f'gh: {text.strip()[:200]} (HTTP {status})\n')
    return spec['exit'] if spec['exit'] is not None else int(status >= 400)


class FakeGh:
    # The launcher is proved executable at install, so a suite never learns
    # about a
    # platform difference from a watcher that could not start.

    def __init__(self, directory, answers=None, gate=False):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.answers_path = self.dir / 'answers.json'
        self.log = self.dir / 'calls.jsonl'
        self.gate_path = self.dir / 'gate'
        self.releases_path = self.dir / 'releases.jsonl'
        self.holding = bool(gate)
        if self.holding:
            # Only where a hold is asked for: truncating a record a live held
            # process
            # appends to is a reset, and instances that never hold need neither
            # file.
            self.gate_path.unlink(missing_ok=True)
            self.releases_path.write_text('', encoding='utf-8')
        self.launcher = self.dir / ('gh.bat' if WINDOWS else 'gh')
        # Copied beside the launcher so it holds no absolute path into this
        # tree.
        shutil.copy(HERE / '_fake_gh.py', self.dir / '_fake_gh.py')
        if WINDOWS:
            self.launcher.write_text(
                '@echo off\r\n'
                f'"{sys.executable}" "%~dp0_fake_gh.py" %*\r\n',
                encoding='utf-8')
        else:
            self.launcher.write_text(
                '#!/bin/sh\n'
                'here=$(cd -- "$(dirname -- "$0")" && pwd)\n'
                f'exec "{sys.executable}" "$here/_fake_gh.py" "$@"\n',
                encoding='utf-8')
            self.launcher.chmod(self.launcher.stat().st_mode
                                | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        self.log.write_text('', encoding='utf-8')
        self.write_answers(answers or {})
        _self_test(self.launcher)

    def write_answers(self, answers):
        _write_atomic(self.answers_path, json.dumps(answers, indent=1))

    def env(self, base=None):
        env = dict(os.environ if base is None else base)
        env['PATH'] = str(self.dir) + os.pathsep + env.get('PATH', '')
        env['DAEDALUS_GH'] = str(self.launcher)
        env['DAEDALUS_FAKE_GH_LOG'] = str(self.log)
        env['DAEDALUS_FAKE_GH_ANSWERS'] = str(self.answers_path)
        if self.holding:
            env[GATE] = str(self.gate_path)
            env[RELEASES] = str(self.releases_path)
        return env

    def releases(self):
        return [entry for entry in self.stages()
                if entry['stage'] == 'release']

    def entered(self):
        # Counted apart from releases: a case that only counts releases reads
        # the
        # same whether the hold ran for it or not.
        return [entry for entry in self.stages()
                if entry['stage'] == 'entered']

    def stages(self):
        return _entries(self.releases_path)

    def open_gate(self):
        # A path appearing releases calls already waiting and all after, with
        # nothing to pair.
        self.gate_path.write_text('', encoding='utf-8')

    @contextlib.contextmanager
    def activate(self):
        mine = self.env()
        saved = {name: os.environ.get(name) for name in mine}
        os.environ.update(mine)
        try:
            yield
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

    def calls(self, fragment=None):
        found = _entries(self.log)
        if fragment is None:
            return found
        return [entry for entry in found if entry.get('fragment') == fragment]

    def clear(self):
        self.log.write_text('', encoding='utf-8')


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
