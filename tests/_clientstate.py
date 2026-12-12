"""What each same-id client was doing when the overlap harness gave up."""
import subprocess


# A grandchild can hold a killed client's pipes; the bound is its own constant
# so
# tuning another timeout cannot weaken it.
_KILLED_CLIENT_PIPE_RELEASE_S = 20


def _output_text(value):
    if value is None:
        return ''
    if isinstance(value, bytes):
        return value.decode('utf-8', 'replace').strip()
    return value.strip()


def client_states(processes, grace: float | None,
                  killed_pipe_release: float =
                  _KILLED_CLIENT_PIPE_RELEASE_S):
    """What each same-id client was doing when the harness gave up.

    `grace=None` waits unboundedly. A client still running at expiry is killed;
    even a second drain timeout is recorded in its state, not raised.
    A killed client records no `returncode`: the status read after the kill is
    the kill's own (`TerminateProcess(handle, 1)` on Windows, -9 on POSIX).
    """
    states = {}
    for owner, proc in processes.items():
        killed = False
        drain_timed_out = False
        try:
            out, err = proc.communicate(timeout=grace)
        except subprocess.TimeoutExpired:
            killed = True
            proc.kill()
            try:
                out, err = proc.communicate(timeout=killed_pipe_release)
            except subprocess.TimeoutExpired as failure:
                drain_timed_out = True
                out, err = failure.stdout, failure.stderr
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stderr is not None:
                    proc.stderr.close()
                try:
                    proc.wait(timeout=killed_pipe_release)
                except subprocess.TimeoutExpired:
                    # Keep the recorded drain failure.
                    pass
        states[owner] = {
            'stillRunning': killed,
            'returncode': None if killed else proc.returncode,
            'stdout': _output_text(out),
            'stderr': _output_text(err),
            'drainTimedOut': drain_timed_out,
        }
    return states


def assert_clients_exited(states, posted):
    """Raise at most one diagnostic assertion for any failed client."""
    running = [owner for owner, state in states.items()
               if state['stillRunning']]
    if running:
        raise AssertionError(
            f'clients still running after grace: {running}; '
            f'harness posted: {posted}; client states: {states}')
    nonzero = [owner for owner, state in states.items()
               if state['returncode'] not in (None, 0)]
    if nonzero:
        silent = [owner for owner in nonzero
                  if not states[owner]['stdout']
                  and not states[owner]['stderr']]
        if silent and len(silent) == len(nonzero):
            label = 'clients exited non-zero with no output'
            owners = silent
        else:
            label = 'clients exited non-zero'
            owners = nonzero
        raise AssertionError(
            f'{label}: {owners}; '
            f'harness posted: {posted}; client states: {states}')
