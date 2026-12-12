"""Event-driven waits for a child to be ready, never counting wall-time
iterations."""
# A wait whose iteration count follows wall time is not a measurement: the
# instruction count it adds grows with machine speed, and no tolerance absorbs
# that without absorbing the regression the budget exists to catch. So every
# wait blocks on something the child produced, and the deadline is a bound,
# not a driver.
#
# Nothing here reads the child's stdout: the drain thread owns that stream, so
# the condition hangs on the child rather than on a wrapper type that would
# hand a caller passing a list a different object back.
import re
import threading
import time

# The import is deliberately not part of readiness: it takes seconds natively
# and minutes under an instruction counter, so its bound is separate from the
# bridge's startup one.
MCP_BOUND = re.compile(r'\[MCP\] streamable-http on ')
MCP_FAILED = re.compile(r'\[MCP\] bootstrap failed, so /mcp is not served'
                        r'|\[MCP\] serve crashed')
MCP_READY_TIMEOUT = 900

# Two attributes because they are set together and read together.
ARRIVAL = '_daedalus_drain_arrival'
PUMP = '_daedalus_drain_thread'


class Arrival:
    """The pump's side of the pipe: `count` lines appended so far, `eof` once
    the child closes the stream, so a child that dies before announcing wakes
    a waiter instead of timing it out."""

    def __init__(self):
        self.condition = threading.Condition()
        self.count = 0
        self.eof = False

    def line(self):
        with self.condition:
            self.count += 1
            self.condition.notify_all()

    def end(self):
        with self.condition:
            self.eof = True
            self.condition.notify_all()

    def wait_for(self, beyond, deadline):
        # The predicate is re-read under the lock, so a line landing between
        # the caller's count and this call returns at once.
        with self.condition:
            self.condition.wait_for(
                lambda: self.eof or self.count > beyond,
                timeout=max(0.0, deadline - time.monotonic()))


def drain(proc, collected=None):
    # Fills the caller's own list when one is passed, so every reader of that
    # object still sees it.
    collected = [] if collected is None else collected
    arrival = Arrival()
    setattr(proc, ARRIVAL, arrival)

    def pump():
        try:
            for line in proc.stdout:
                collected.append(line)
                arrival.line()
        finally:
            arrival.end()

    thread = threading.Thread(target=pump, daemon=True,
                              name='bridge-stdout-drain')
    setattr(proc, PUMP, thread)
    thread.start()
    return collected


def arrival_of(proc):
    # A child whose drain this module did not start is refused rather than
    # waited on with a sleep: that is a caller bug, not a slow machine.
    found = getattr(proc, ARRIVAL, None)
    if found is None:
        raise RuntimeError(
            f'pid {proc.pid} has no drain thread, so there is nothing to '
            'wait on; call drain() on it before waiting for its output')
    return found


def mcp_state(lines):
    """`up`, `down`, or None while the front end is still starting.

    The announcement is the signal, not a poll of `/health`: each poll costs a
    connection and a server thread, adding the wall-clock term this module
    removes.
    """
    for line in list(lines):
        if MCP_BOUND.search(line):
            return 'up'
        if MCP_FAILED.search(line):
            return 'down'
    return None


def await_state(proc, drained, timeout=MCP_READY_TIMEOUT):
    # The import is billions of instructions and runs beside whatever the
    # caller measures, so waiting on a LINE keeps iterations equal to lines
    # printed, not to the import's length.
    started = time.monotonic()
    deadline = started + timeout
    arrival = arrival_of(proc)
    seen = 0
    while True:
        pending = drained[seen:]
        seen = len(drained)
        state = mcp_state(pending)
        if state is not None:
            return state
        if proc.poll() is not None:
            raise RuntimeError('the child exited while its front end was '
                               'still starting')
        if time.monotonic() > deadline:
            raise RuntimeError(
                f'the child did not settle its front end in {timeout}s')
        arrival.wait_for(seen, deadline)


def await_line(proc, drained, matches, timeout):
    # Searches every line printed so far, not just the first: a bridge may
    # print platform diagnostics (a mallopt note, a front-end bootstrap failure
    # from its own thread) before the announcement. Returns None on child exit
    # or timeout; the caller renders that with the child's own state.
    started = time.monotonic()
    deadline = started + timeout
    arrival = arrival_of(proc)
    seen = 0
    while True:
        pending = drained[seen:]
        seen = len(drained)
        for line in pending:
            found = matches(line)
            if found is not None:
                return found
        if proc.poll() is not None or time.monotonic() > deadline:
            return None
        arrival.wait_for(seen, deadline)
