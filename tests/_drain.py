"""A bounded post-kill drain for the child processes the suites start."""

import subprocess
import sys

DRAIN_TIMEOUT_S = 10.0


def kill_and_drain(process, drain_timeout=DRAIN_TIMEOUT_S):
    # communicate() returns when the pipes close, not when the process dies: a
    # grandchild holding them open would block an unbounded drain forever.
    # A timed-out drain returns bytes (or None) whatever the pipe mode, and is
    # reported on stderr, not raised, so a `finally` keeps its original
    # failure.
    process.kill()
    try:
        out, err = process.communicate(timeout=drain_timeout)
        return False, out, err
    except subprocess.TimeoutExpired as failure:
        out, err = failure.stdout, failure.stderr
        for pipe in (process.stdout, process.stderr):
            if pipe is not None:
                pipe.close()
        try:
            process.wait(timeout=drain_timeout)
        except subprocess.TimeoutExpired:
            # The reaping failure is reported below; raising here would
            # replace the failure that reached a finally block.
            pass
        print(f'kill_and_drain: drain did not end within {drain_timeout}s; '
              f'pid {process.pid}, returncode {process.returncode!r}',
              file=sys.stderr)
        return True, out, err
