#!/usr/bin/env python3
"""The liveness pipe a watcher child is handed, and what ends it."""
import contextlib
import errno
import os
import signal
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _child_ready  # noqa: E402
import _fake_gh  # noqa: E402
import _util  # noqa: E402
from _watcher_fixtures import RUNS_QUERY, runs_page  # noqa: E402

ROOT = _util.ROOT
SKILL = ROOT / '.claude' / 'skills' / 'changing-daedalus'

# `os.name` is never patched: that would claim a runtime this run is not. A row
# measures the `nt` arms on Windows and the POSIX arms here. Some rows call
# module internals directly, where a stray `os._exit` takes the suite down.

# A ceiling on a hang, not a margin on a result.
LIFETIME = 60

# An unmarked child writes only this: a second line would sit in a pipe that
# row never drains.
ARMED = 'watching'

# `os._exit` runs no atexit hook, so the child saves coverage first or its
# covered lines read as never run.
SAVE = 'DAEDALUS_SAVE_BEFORE_EXIT'

CHILD = '''import os, sys, time
if os.environ.get({save!r}):
    import coverage
    _measure = coverage.Coverage()
    _measure.start()
    _ending_process = os._exit
    def _exit(code):
        _measure.stop()
        _measure.save()
        _ending_process(code)
    os._exit = _exit
sys.path.insert(0, {skill!r})
import gh_client
gh_client.watch_parent()
print({armed!r}, flush=True)
time.sleep(300)
'''

REPORT = ('import os, sys; sys.stdout.write('
          'os.environ.get("DAEDALUS_WATCH_PARENT_FD", ""))')

# `regular` is opened by the child itself: this process's descriptor is not its
# copy.
REFUSER = '''import os, sys
sys.path.insert(0, {skill!r})
import gh_client
name = sys.argv[1]
if name == 'regular':
    name = str(os.open(sys.argv[2], os.O_RDONLY))
os.environ[gh_client.PARENT_WATCH_ENV] = name
gh_client.watch_parent()
print('accepted', flush=True)
'''

# Holds one `gh` call in flight against the fake, so EOF finds a direct child.
GH_POLLER = '''import os, sys, time
sys.path.insert(0, {skill!r})
import gh_client
gh_client.watch_parent()
print({armed!r}, flush=True)
while True:
    try:
        gh_client.graphql(gh_client.RUNS_QUERY)
    except Exception:
        pass
    time.sleep(0.05)
'''

# The poller with `Popen` subclassed to publish the child's pid as the real
# spawn returns, then hold until a gate file appears: the mid-spawn window.
SHIM_POLLER = '''import os, pathlib, subprocess, sys, time
sys.path.insert(0, {skill!r})
_real_popen = subprocess.Popen

class HeldPopen(_real_popen):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        pathlib.Path({pidfile!r} + '.new').write_text(str(self.pid))
        os.replace({pidfile!r} + '.new', {pidfile!r})
        while not os.path.exists({gate!r}):
            time.sleep(0.02)

subprocess.Popen = HeldPopen
import gh_client
gh_client.watch_parent()
print({armed!r}, flush=True)
while True:
    try:
        gh_client.graphql(gh_client.RUNS_QUERY)
    except Exception:
        pass
    time.sleep(0.05)
'''

# `os._exit` flushes nothing, so this line is the only witness the ending ran.
ENDING = 'ending'

# `_exit_at_eof` reads the module global at call time, so the wrap holds.
MARKED_POLLER = '''import os, sys, time
sys.path.insert(0, {skill!r})
import gh_client
_real_end = gh_client._end_inflight

def _marked_end():
    sys.stdout.write({mark!r})
    sys.stdout.flush()
    _real_end()

gh_client._end_inflight = _marked_end
gh_client.watch_parent()
print({armed!r}, flush=True)
while True:
    try:
        gh_client.graphql(gh_client.RUNS_QUERY)
    except Exception:
        pass
    time.sleep(0.05)
'''


def _client():
    return _util.load(SKILL / 'gh_client.py', 'gh_client_lifetime')


def _watcher_child(tmp):
    path = os.path.join(tmp, 'watched_child.py')
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(CHILD.format(skill=str(SKILL), armed=ARMED, save=SAVE))
    return path


def _still_open(descriptor):
    try:
        os.fstat(descriptor)
    except (OSError, ValueError):
        return False
    return True


def _probe_agrees_with_the_pipe():
    # Without this, `not _still_open(n)` also passes when `n` was never open.
    read_fd, write_fd = os.pipe()
    assert _still_open(write_fd), write_fd
    os.close(read_fd)
    os.close(write_fd)
    assert not _still_open(write_fd), write_fd


def _ended(child):
    if child.poll() is None:
        child.kill()
    return child.wait(timeout=LIFETIME)


def _armed_line(child):
    # The first captured line must be ARMED, so a diagnostic printed before
    # arming fails the row. A child a kill cannot end outlives its drain
    # thread.
    drained = _child_ready.drain(child)
    armed = _child_ready.await_line(child, drained, str.strip, LIFETIME)
    if armed != ARMED:
        child.kill()
        raise AssertionError(
            f'the child never armed its watcher within {LIFETIME}s: '
            f'returncode {child.poll()!r}, output {drained!r}')


def test_a_spawn_hands_the_child_the_pipe_and_holds_the_other_end(tmp):
    # `spawn_watched` takes `env` as a replacement, not an addition, so the
    # read-back is two-sided.
    client = _client()
    report = [sys.executable, '-c', REPORT]
    seen = {}
    child, write_fd = client.spawn_watched(
        report, env=dict(os.environ, DAEDALUS_MARK='set'),
        stdout=subprocess.PIPE, text=True)
    try:
        seen['value'] = child.communicate(timeout=LIFETIME)[0]
        assert child.returncode == 0, child.returncode
    finally:
        # In the `finally`: a leaked write end moves the numbers below.
        os.close(write_fd)
        _ended(child)

    handed = int(seen['value'])
    assert handed > 0, seen['value']
    if os.name != 'nt':
        # On Windows this is a HANDLE number, which `fstat` cannot test.
        assert not _still_open(handed), handed

    # `PATH` is the one name left out; the interpreter is absolute.
    assert 'PATH' in os.environ
    scoped = {name: value for name, value in os.environ.items()
              if name != 'PATH'}
    scoped['DAEDALUS_MARK'] = 'set'
    probe = ('import os,sys; sys.stdout.write('
             'os.environ.get("DAEDALUS_MARK", "unset") + "|" + ('
             '"inherited" if "PATH" in os.environ else "clean"))')
    marked, write_fd = client.spawn_watched(
        [sys.executable, '-c', probe],
        env=scoped,
        stdout=subprocess.PIPE, text=True)
    try:
        assert marked.communicate(timeout=LIFETIME)[0] == 'set|clean'
    finally:
        os.close(write_fd)
        _ended(marked)


def test_the_child_ends_when_the_write_end_closes_and_not_before(tmp):
    # A byte down the pipe is not the parent's death and must not end the
    # child; only closing the write end does. The 1 s not-yet window is far
    # longer than ending a process takes.
    client = _client()
    child, write_fd = client.spawn_watched(
        [sys.executable, _watcher_child(tmp)],
        env=dict(os.environ, **{SAVE: '1'}),
        stdout=subprocess.PIPE, text=True)
    closed = False
    try:
        _armed_line(child)
        os.write(write_fd, b'x')
        time.sleep(1.0)
        assert child.poll() is None, 'a byte ended the child'
        os.close(write_fd)
        closed = True
        assert child.wait(timeout=LIFETIME) == 0, child.returncode
    finally:
        if not closed:
            os.close(write_fd)
        _ended(child)


def test_a_spawn_that_could_not_start_leaks_no_descriptor(tmp):
    # The write end is closed before the exception travels, or a caller that
    # carried on would hold a pipe to no process. Pipes are recorded at the
    # module's own `os`, so other descriptors are not read as its leak.
    client = _client()
    _probe_agrees_with_the_pipe()
    absent = os.path.join(tmp, 'gh-that-was-never-installed')
    opened = []

    def recording_pipe():
        opened.append(os.pipe())
        return opened[-1]

    stand_in = {**vars(os), 'pipe': recording_pipe}
    setattr(client, 'os', types.SimpleNamespace(**stand_in))
    try:
        client.spawn_watched([absent])
    except OSError as exc:
        assert exc.errno == errno.ENOENT, exc
    else:
        raise AssertionError('a spawn of nothing returned a child')
    finally:
        setattr(client, 'os', os)
    assert len(opened) == 1, f'{len(opened)} pipes opened, not one'
    read_fd, write_fd = opened[0]
    assert not _still_open(read_fd), 'the failed spawn kept its read end'
    assert not _still_open(write_fd), 'the failed spawn kept its write end'


def test_watch_parent_started_by_hand_leaves_the_process_alone(tmp):
    # `watch_all.py` is the process the other watchers watch: arming there
    # would have it watch itself. With the name unset no thread may start.
    del tmp
    client = _client()
    before = {thread.name for thread in threading.enumerate()}
    client.watch_parent()
    assert {thread.name for thread in threading.enumerate()} == before


def test_a_name_that_is_not_an_inherited_pipe_is_refused(tmp):
    # Each runs in a child: accepting a regular file would start the thread
    # whose `os._exit` would take this process down.
    client = _client()
    plain = os.path.join(tmp, 'not-a-pipe')
    with open(plain, 'w', encoding='utf-8') as handle:
        handle.write('x')
    refuser = os.path.join(tmp, 'refused_watcher.py')
    with open(refuser, 'w', encoding='utf-8') as handle:
        handle.write(REFUSER.format(skill=str(SKILL)))
    for name in ('regular', 'not-a-number', '99999999'):
        done = subprocess.run(
            [sys.executable, refuser, name, plain],
            capture_output=True, text=True, timeout=LIFETIME)
        assert done.returncode != 0, (name, done.stdout)
        assert client.PARENT_WATCH_ENV in done.stderr, (name, done.stderr)


def _poller_child(tmp):
    path = os.path.join(tmp, 'gh_poller.py')
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(GH_POLLER.format(skill=str(SKILL), armed=ARMED))
    return path


def _pid_gone(pid, bound=LIFETIME):
    deadline = time.monotonic() + bound
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def _marked_poller_child(tmp):
    path = os.path.join(tmp, 'marked_poller.py')
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(MARKED_POLLER.format(skill=str(SKILL), armed=ARMED,
                                          mark=ENDING + '\n'))
    return path


def _alive_on_windows(pid):
    # `os.kill(pid, 0)` is no probe on Windows (signal 0 is CTRL_C_EVENT at the
    # caller's console), so ask `OpenProcess`; an unopenable pid is gone.
    import ctypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    kernel32.CloseHandle(handle)
    return True


def test_the_in_flight_gh_ends_with_its_watcher(tmp):
    # Off Windows only: there `gh` is `cmd.exe`, whose python grandchild the
    # direct-child kill does not reach. The pid comes from the fake's call log.
    if os.name == 'nt':
        _util.skip('the gh process on Windows is cmd.exe, and the pid this '
                   'row can learn names its python grandchild instead')
    client = _client()
    fake = _fake_gh.FakeGh(tmp, {RUNS_QUERY: runs_page([])}, gate=True)
    pid = None
    child, write_fd = client.spawn_watched(
        [sys.executable, _poller_child(tmp)],
        env=fake.env(dict(os.environ, **{SAVE: '1'})),
        stdout=subprocess.PIPE, text=True)
    closed = False
    try:
        _armed_line(child)
        deadline = time.monotonic() + LIFETIME
        while not any(entry['stage'] == 'entered'
                      for entry in fake.stages()):
            assert time.monotonic() < deadline, (
                'the gh call never reached the hold')
            time.sleep(0.05)
        pid = fake.calls()[-1]['pid']
        os.close(write_fd)
        closed = True
        assert child.wait(timeout=LIFETIME) == 0, child.returncode
        assert _pid_gone(pid), (
            f'the gh child outlived its watcher: {pid}')
    finally:
        fake.open_gate()
        if pid is not None and not _pid_gone(pid, LIFETIME):
            os.kill(pid, signal.SIGKILL)
        if not closed:
            os.close(write_fd)
        _ended(child)


def test_on_windows_an_eof_ends_a_watcher_blocked_in_a_gh_call(tmp):
    # The wrapper this child installs writes ENDING then calls `_end_inflight`,
    # witnessing the production ending. Not pinned: the gh process's death; the
    # logged pid names the python grandchild under `cmd.exe`, read only so
    # cleanup can end it.
    if os.name != 'nt':
        _util.skip('the POSIX twin test_the_in_flight_gh_ends_with_its_'
                   'watcher proves this; this row is its Windows leg')
    client = _client()
    fake = _fake_gh.FakeGh(tmp, {RUNS_QUERY: runs_page([])}, gate=True)
    pid = None
    child, write_fd = client.spawn_watched(
        [sys.executable, _marked_poller_child(tmp)],
        env=fake.env(dict(os.environ)),
        stdout=subprocess.PIPE, text=True)
    closed = False
    try:
        armed_box = []
        reader = threading.Thread(
            target=lambda: armed_box.append(child.stdout.readline()),
            daemon=True)
        reader.start()
        reader.join(LIFETIME)
        if reader.is_alive():
            child.kill()
            raise AssertionError(
                f'no arm within the {LIFETIME}s bound; '
                f'fake stages={fake.stages()}')
        armed = armed_box[0].strip()
        assert armed == ARMED, (
            f'the child never armed its watcher: {armed!r}')
        deadline = time.monotonic() + LIFETIME
        while not any(entry['stage'] == 'entered'
                      for entry in fake.stages()):
            assert time.monotonic() < deadline, (
                'the gh call never reached the hold')
            time.sleep(0.05)
        pid = fake.calls()[-1]['pid']
        os.close(write_fd)
        closed = True
        try:
            out = child.communicate(timeout=LIFETIME)[0]
        except subprocess.TimeoutExpired as expired:
            child.kill()
            partial = expired.stdout
            if isinstance(partial, bytes):
                partial = partial.decode('utf-8', 'replace')
            raise AssertionError(
                'the watcher outlived the EOF: the ending marker '
                f'seen={ENDING in (partial or "")}, '
                f'fake stages={fake.stages()}') from expired
        captured = armed + (out or '')
        assert child.returncode == 0, child.returncode
        assert ARMED in captured and ENDING in captured, captured
    finally:
        fake.open_gate()
        if pid is not None and _alive_on_windows(pid):
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGTERM)
        if not closed:
            os.close(write_fd)
        _ended(child)


def test_an_ending_without_a_child_in_flight_is_a_no_op(tmp):
    # The ending runs at EOF even between `gh` calls: an empty slot must not
    # raise.
    del tmp
    client = _client()
    with client._INFLIGHT_LOCK:
        client._end_inflight()
    assert client._INFLIGHT is None


def test_an_ending_over_a_child_already_gone_is_a_no_op(tmp):
    # A finished process in the slot: kill sends nothing at a reaped child and
    # wait returns at once.
    del tmp
    client = _client()
    done = subprocess.Popen([sys.executable, '-c', 'pass'])
    done.wait()
    # `setattr`: the module is executed from a path.
    setattr(client, '_INFLIGHT', done)
    with client._INFLIGHT_LOCK:
        client._end_inflight()
    assert client._INFLIGHT is None
    assert done.returncode == 0


def test_the_reap_bound_ends_the_ending_without_the_child(tmp):
    # The reap runs on the thread that must reach `os._exit`, so it is bounded;
    # a real child whose reaping never completes stands in. An unbounded wait
    # would never append to `done`.
    client = _client()
    seen = {}

    class Stuck(subprocess.Popen):
        def wait(self, timeout=None):
            seen['bound'] = timeout
            bound = float(timeout or client.REAP_LIMIT)
            time.sleep(bound)
            raise subprocess.TimeoutExpired(self.args, bound)

    child = Stuck([sys.executable, '-c', 'import time; time.sleep(120)'])
    setattr(client, '_INFLIGHT', child)
    done = []

    def ending():
        with client._INFLIGHT_LOCK:
            client._end_inflight()
        done.append(True)

    worker = threading.Thread(target=ending, daemon=True)
    worker.start()
    worker.join(client.REAP_LIMIT * 2)
    assert done, 'the ending never returned from the reap'
    assert seen['bound'] == client.REAP_LIMIT, seen
    assert client._INFLIGHT is None
    subprocess.Popen.wait(child, timeout=LIFETIME)


def _shim_child(tmp, gate, pidfile):
    path = os.path.join(tmp, 'shimmed_watcher.py')
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(SHIM_POLLER.format(skill=str(SKILL), armed=ARMED,
                                        gate=gate, pidfile=pidfile))
    return path


def test_an_eof_during_the_spawn_waits_out_the_registration(tmp):
    # Popen is shimmed to hold after the real spawn so the write end can close
    # while the slot is empty; the ending must wait out the shim, take the
    # registered child and kill it. Without the lock it reads the empty slot
    # and leaves. The 1 s still-here window is far longer than ending a
    # process.
    if os.name == 'nt':
        _util.skip('the gh process on Windows is cmd.exe, and the pid this '
                   'row can learn names its python grandchild instead')
    client = _client()
    fake = _fake_gh.FakeGh(tmp, {RUNS_QUERY: runs_page([])}, gate=True)
    shim_gate = os.path.join(tmp, 'shim-gate')
    pidfile = os.path.join(tmp, 'shim-pid')
    pid = None
    child, write_fd = client.spawn_watched(
        [sys.executable, _shim_child(tmp, shim_gate, pidfile)],
        env=fake.env(dict(os.environ, **{SAVE: '1'})),
        stdout=subprocess.PIPE, text=True)
    closed = False
    released = False
    try:
        _armed_line(child)
        deadline = time.monotonic() + LIFETIME
        while not os.path.exists(pidfile):
            assert time.monotonic() < deadline, 'the gh never started'
            time.sleep(0.05)
        with open(pidfile, encoding='utf-8') as handle:
            pid = int(handle.read())
        os.close(write_fd)
        closed = True
        time.sleep(1.0)
        if child.poll() is not None:
            raise AssertionError(
                f'the mid-spawn gh outlived its watcher: {pid}')
        with open(shim_gate, 'w', encoding='utf-8') as handle:
            handle.write('go')
        released = True
        assert child.wait(timeout=LIFETIME) == 0, child.returncode
        assert _pid_gone(pid), (
            f'the gh child outlived its watcher: {pid}')
    finally:
        if not released:
            with open(shim_gate, 'w', encoding='utf-8') as handle:
                handle.write('go')
        fake.open_gate()
        if pid is not None and not _pid_gone(pid, LIFETIME):
            os.kill(pid, signal.SIGKILL)
        if not closed:
            os.close(write_fd)
        _ended(child)
