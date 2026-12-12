"""Run a Node program from a closed, automatically cleaned file."""
# Neutral module: `tests/_boundary_env.py` and `tests/_stream_fake.py` both
# import it and must not import each other (import cycle).
import contextlib
import json
import subprocess
import sys
from pathlib import Path

import _teardown
import _util
from _processtree import cleanup_process_tree

# A hang detector, not a health margin: a tight bound only measures how busy
# the runner is. Samples are the freeze control's observed times; the 10x
# multiple lets a runner ten times slower still pass.
SLOWEST_CORRECT_CHILD_SAMPLES = (10.57, 10.58, 10.63, 10.70)
SLOWEST_CORRECT_CHILD_S = max(SLOWEST_CORRECT_CHILD_SAMPLES)
HANG_DETECTOR_MULTIPLE = 10
CHILD_DEADLINE_S = round(SLOWEST_CORRECT_CHILD_S * HANG_DETECTOR_MULTIPLE)
CLEANUP_FRACTION = 0.05
CLEANUP_DEADLINE_S = round(CHILD_DEADLINE_S * CLEANUP_FRACTION)


class _Scratch:
    # Never a context manager over TemporaryDirectory: a file another process
    # still holds is not deletable on Windows, and its removal error would
    # replace the caller's classified one. The outcome goes to `outcomes`.

    def __init__(self, prefix, outcomes):
        self._owned = _teardown.OwnedTemporaryDirectory(prefix)
        self._path = self._name = Path(self._owned.name)
        self._outcomes = outcomes

    def __enter__(self):
        return self._name

    def close(self):
        # Idempotent: the expiry handler and `__exit__` both call it.
        if self._path is None:
            return
        try:
            self._owned.cleanup()
        except OSError as failure:
            self._outcomes.append(
                f'; the scratch directory {self._path.name} was not fully '
                f'removed ({type(failure).__name__}: {failure}), which on '
                f'Windows is a surviving child still holding a file open')
        self._path = None

    def __exit__(self, *_exc):
        self.close()
        return False


class ChildDeadlineExceeded(Exception):
    # Named so a reader can tell "killed at the detector" from "killed by the
    # suite ceiling".

    def __init__(self, argv, deadline_s, stdout, stderr, cleanup,
                 unlinked=''):
        self.argv = argv
        self.deadline_s = deadline_s
        self.stdout = stdout
        self.stderr = stderr
        self.cleanup_diagnostic = cleanup
        self.unlinked = unlinked
        super().__init__(
            f'a Node child did not finish within {deadline_s}s and was '
            f'killed; the suite ceiling is a weaker backstop, but it now '
            f'sends the request to the suite\'s whole process group and '
            f'escalates on that group, so this child does not survive '
            f'it.\n'
            f'  child: {_child_label(argv)}\n'
            f'  deadline: {deadline_s}s\n'
            f'  cleanup: {cleanup}{unlinked}\n'
            f'  stdout: {stdout[:2000]!r}\n'
            f'  stderr: {stderr[:2000]!r}')


_LABEL_WIDTH = 60


def _child_label(argv):
    # Element 1 is basenamed only when not a flag: a program launch names the
    # written file there, while `node -e <source>` would name a fragment.
    parts = []
    for index, part in enumerate(argv):
        text = str(part)
        if index == 1 and not text.startswith('-'):
            text = Path(text).name or text
        parts.append(text[:_LABEL_WIDTH])
    return ' '.join(parts)


def run_node_program(node, program, arguments, cwd, payload=None):
    # The prologue splices the written file out of `process.argv` and pushes
    # `payload` last, where the harnesses read their plan from.
    unlinked = []
    directory_scratch = _Scratch('daedalus-node-', unlinked)
    with directory_scratch as directory:
        program_path = Path(directory) / 'program.js'
        prologue = 'process.argv.splice(1, 1);'
        if payload is not None:
            prologue += f' process.argv.push({json.dumps(payload)});'
        prologue += '\n'
        program_path.write_text(
            prologue + program, encoding='utf-8')
        return _launch_child(
            [node, str(program_path), *arguments], cwd, unlinked,
            (directory_scratch,))


def run_node_argv(node, arguments, cwd, stdin_data=None, environment=None):
    # `arguments` is the argv tail, which the program launch's prologue would
    # mangle (`['--check', path]`, `['-e', source]`). stdin is DEVNULL when
    # `stdin_data` is None.
    return _launch_child(
        [node, *arguments], cwd, [], stdin_data=stdin_data,
        environment=environment)


def _launch_child(argv, cwd, unlinked, before_report=(), stdin_data=None,
                  environment=None):
    # The bound spans the child's own execution only: a serialisation gate
    # before the launch must stay outside it.
    # Popen rather than `subprocess.run`, so expiry carries partial output and
    # a bounded cleanup (a `run` would leave a grandchild alive). On Windows
    # cleanup is CTRL_BREAK_EVENT then `taskkill /F /T` on the group that
    # CREATE_NEW_PROCESS_GROUP creates; see `tests/_processtree.py`.
    # `before_report` and `unlinked` are closed after cleanup, before the
    # report.
    output_scratch = _Scratch('daedalus-node-out-', unlinked)
    with output_scratch as output:
        stdout_path = Path(output) / 'stdout'
        stderr_path = Path(output) / 'stderr'
        # Files, not pipes: an undrained pipe blocks a child that was only
        # talking, and so does a pipe fed after the launch.
        stdin_path = None
        if stdin_data is not None:
            stdin_path = Path(output) / 'stdin'
            stdin_path.write_text(stdin_data, encoding='utf-8')
        with contextlib.ExitStack() as opened:
            stdout = opened.enter_context(stdout_path.open('wb'))
            stderr = opened.enter_context(stderr_path.open('wb'))
            process = subprocess.Popen(
                argv, cwd=cwd,
                env=_util.child_coverage('scrub', environment),
                stdin=(subprocess.DEVNULL if stdin_path is None
                       else opened.enter_context(stdin_path.open('rb'))),
                stdout=stdout, stderr=stderr,
                start_new_session=sys.platform != 'win32',
                creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP
                               if sys.platform.startswith('win') else 0))
            try:
                returncode = process.wait(timeout=CHILD_DEADLINE_S)
            except subprocess.TimeoutExpired:
                # Read before the kill: on Windows a file another process
                # holds open may not be readable afterwards, and a
                # PermissionError would replace the classified error.
                stdout.flush()
                stderr.flush()
                stdout = _read_stream(stdout_path)
                stderr = _read_stream(stderr_path)
                cleanup = cleanup_process_tree(
                    process, CLEANUP_DEADLINE_S)
                for scratch in (output_scratch, *before_report):
                    scratch.close()
                raise ChildDeadlineExceeded(
                    argv, CHILD_DEADLINE_S, stdout, stderr, cleanup,
                    ''.join(unlinked)) from None
        return subprocess.CompletedProcess(
            argv, returncode, _read_stream(stdout_path),
            _read_stream(stderr_path))


def _read_stream(path):
    return path.read_text(encoding='utf-8', errors='replace')
