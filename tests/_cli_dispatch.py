"""One CLI subcommand run through the real parser and DISPATCH, with the wire
faked."""
import contextlib
import io
import os
import socket
import sys
import time

import _cli_parse

from daedalus_cli import commands_content, invoke
from daedalus_cli.cli import DISPATCH

# Census, not a boundary: a module can open a socket without naming anything
# here (`commands_media`'s direct `urllib.request` call did). `_no_socket` is
# the real refusal; a name missing here is a recording gap, never permission to
# dial.
WIRE_NAMES = ('api', 'api_delete', 'api_raw', 'ext_cmd', 'tab', 'token',
              'wait_for_result')

_ABSENT = object()

_HERE = os.path.abspath(__file__)
_STDLIB = os.path.dirname(os.path.abspath(os.__file__))


def _escapee():
    """Where a refused call was made: `file:line in function`.

    Skips this file by path, not by frame count, and the standard library.
    """
    frame = sys._getframe(1)
    while frame is not None:
        path = os.path.abspath(frame.f_code.co_filename)
        if path != _HERE and not path.startswith(_STDLIB):
            return f'{path}:{frame.f_lineno} in {frame.f_code.co_name}'
        frame = frame.f_back
    return 'the standard library alone'


@contextlib.contextmanager
def _no_socket():
    """Refuse every outbound connection while a module is wired; restored
    unconditionally."""
    # Patch `connect`, not socket construction: a name bound before this ran
    # (`from socket import socket`) still dials through the class.
    # On CPython 3.13 `connect` is inherited from `_socket.socket`, so `del`
    # removes
    # our assignment; the `else` covers a prior patch (nested `wired`,
    # monkeypatch).
    # `del` is guarded because an AttributeError in `finally` would hide the
    # failure
    # being unwound.
    inherited = socket.socket.__dict__.get('connect', _ABSENT)

    def refuse(*args):
        del args
        covered = ', '.join(WIRE_NAMES)
        raise AssertionError(
            f'unmodelled socket call: this harness sealed '
            f'socket.socket.connect, and none of the faked transport names\n'
            f'  covered the path from {_escapee()}\n'
            f'  faked: {covered}\n'
            f'  the call is refused rather than sent, so route the handler '
            f'through a name on WIRE_NAMES or add one to it')

    socket.socket.connect = refuse
    try:
        yield
    finally:
        if inherited is _ABSENT:
            try:
                del socket.socket.connect
            except AttributeError:
                pass
        else:
            socket.socket.connect = inherited


class VirtualTime:
    """Fake clock for `do_ping` (ms round trip): `readings` are taken in order,
    the last repeats.

    Other attributes fall through to the real `time` module.
    """

    def __init__(self, readings=()):
        self.readings = list(readings)
        self.now = 0.0
        self.slept = []

    def time(self):
        if self.readings:
            self.now = self.readings.pop(0)
        return self.now

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def __getattr__(self, name):
        return getattr(time, name)


class RecordingExtCmd:
    """Records `ext_cmd` and the `api` / `wait_for_result` shape beside it,
    plus `api_raw` and `api_delete`.

    With a `plan`, each request must be the next declared one, field for field,
    and every declared request must be issued. Without one it is permissive.
    """

    def __init__(self, answers, plan=None, target_tab='', token='clitok',
                 clock=()):
        self.answers = list(answers)
        self.supplied = len(self.answers)
        self.plan = None if plan is None else [dict(e) for e in plan]
        self.target_tab = target_tab
        self.token_value = token
        self.clock = VirtualTime(clock)
        # `calls` keeps the (id, type, fields) shape existing callers unpack.
        self.calls = []
        self.api_calls = []
        self.waits = []
        # Caller-chosen WAIT timeouts only; an `api` deadline rides in its plan
        # entry.
        self.timeouts = []
        self.issued = []

    def __call__(self, cmd_id, cmd_type, timeout=10, **fields):
        self._record({'via': 'ext_cmd', 'id': cmd_id, 'type': cmd_type,
                      'fields': fields, 'timeout': timeout})
        self.calls.append((cmd_id, cmd_type, fields))
        self.timeouts.append(timeout)
        return self._answer()

    def api(self, method, path, body=None, timeout=30, headers=None):
        # `{}` and `None` headers are the same request on the wire, so
        # `headers` is
        # recorded only when sent. `timeout` is always recorded so a changed
        # deadline
        # fails a plan.
        entry = {'via': 'api', 'method': method, 'path': path, 'body': body,
                 'timeout': timeout}
        if headers:
            entry['headers'] = headers
        self._record(entry)
        self.api_calls.append((method, path, body))
        return self._answer()

    def api_raw(self, method, path):
        self._record({'via': 'api_raw', 'method': method, 'path': path})
        return self._answer()

    def api_delete(self, path, body):
        self._record({'via': 'api_delete', 'path': path, 'body': body})
        return self._answer()

    def wait_for_result(self, cmd_id, target_tab, delivery_id, timeout,
                        interval=0.5):
        self._record({'via': 'wait_for_result', 'id': cmd_id,
                      'tab': target_tab, 'delivery': delivery_id,
                      'timeout': timeout, 'interval': interval})
        self.waits.append(
            (cmd_id, target_tab, delivery_id, timeout, interval))
        self.timeouts.append(timeout)
        return self._answer()

    def _record(self, entry):
        self.issued.append(entry)
        if self.plan is None:
            return
        index = len(self.issued) - 1
        if index >= len(self.plan):
            raise AssertionError(
                f'unplanned request {index + 1}: the test planned '
                f'{len(self.plan)}\n  arrived: {entry!r}\n'
                f'  planned: {self.plan!r}')
        expected = self.plan[index]
        if entry != expected:
            raise AssertionError(
                f'request {index + 1} is not the one planned\n'
                f'  arrived: {entry!r}\n  planned: {expected!r}')

    def _answer(self):
        if not self.answers:
            raise AssertionError(
                f'the handler asked for a {len(self.issued)}th answer and the '
                f'test supplied {self.supplied}')
        return self.answers.pop(0)

    def assert_plan_consumed(self):
        """Only reachable when the handler returned; one that exits asserts its
        message instead."""
        if self.plan is None:
            return
        unconsumed = self.plan[len(self.issued):]
        if unconsumed:
            raise AssertionError(
                f'{len(unconsumed)} of {len(self.plan)} planned requests were '
                f'never issued; the handler made {len(self.issued)}\n'
                f'  unconsumed: {unconsumed!r}')


def _fake(name, recorded):
    if name == 'ext_cmd':
        return recorded
    if name == 'tab':
        return lambda: recorded.target_tab
    if name == 'token':
        return lambda: recorded.token_value
    return getattr(recorded, name)


@contextlib.contextmanager
def wired(module, recorded):
    """Install the wire fakes `module` and `invoke` resolve, and seal the
    socket; always restored."""
    targets = [module] if module is invoke else [module, invoke]
    saved = [(module, 'time', getattr(module, 'time', _ABSENT))]
    for target in targets:
        for name in WIRE_NAMES:
            saved.append((target, name, getattr(target, name, _ABSENT)))
    try:
        setattr(module, 'time', recorded.clock)
        for target in targets:
            for name in WIRE_NAMES:
                setattr(target, name, _fake(name, recorded))
        with _no_socket():
            yield module
    finally:
        for target, name, original in reversed(saved):
            if original is _ABSENT:
                delattr(target, name)
            else:
                setattr(target, name, original)


def _dispatch(argv, answers, module, plan, **options):
    """(recorder, stdout, exit code or None). The plan is left unchecked when
    the handler exits."""
    args = _cli_parse.accepted(argv)
    recorded = RecordingExtCmd(answers, plan=plan, **options)
    out = io.StringIO()
    try:
        with wired(module, recorded):
            with contextlib.redirect_stdout(out):
                DISPATCH[args.cmd](args)
    except SystemExit as exit_request:
        return recorded, out.getvalue(), exit_request.code
    return recorded, out.getvalue(), None


def run_cli(argv, answers, module=commands_content, plan=None, **options):
    recorded, out, code = _dispatch(argv, answers, module, plan, **options)
    if code is not None:
        raise SystemExit(code)
    recorded.assert_plan_consumed()
    return recorded, out


def run_cli_exit(argv, answers, module=commands_content, plan=None,
                 **options):
    """`run_cli` for an arm that ends in `sys.exit`: returns (code, stdout).

    Stdout is returned too because the exit message goes to stderr, so the code
    alone cannot tell a handler that printed a row then exited from one that
    printed nothing.
    """
    _recorded, out, code = _dispatch(argv, answers, module, plan, **options)
    if code is None:
        raise AssertionError(
            f'{argv} returned instead of exiting; it printed {out!r}')
    return code, out
