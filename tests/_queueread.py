"""Bounded reads of bridge command queue entries for CLI-driving suites."""
# The bridge publishes an entry by renaming its temp over the final name, and
# Windows denies an open that lands while the name is still settling: this is
# the reader half of `daedalus_bridge/atomic_file.py`.
from _cmdqueue import POLL_DELAY as _SHARED_POLL_DELAY, _poll_queue_reads

POLL_DELAY = _SHARED_POLL_DELAY
DEFAULT_TIMEOUT = 15.0


def queued_command(qdir, what, timeout: float = DEFAULT_TIMEOUT, exclude=()):
    # A denial that survives the timeout is raised as itself: a queue no
    # reader can open is not a timeout about a queue that never filled.
    # `exclude` holds entry names, not paths.
    commands, denied = _poll_queue_reads(
        qdir, None, timeout, ignored_names=exclude, retry_vanished=False,
        check_deadline_before_read=False)
    if commands is not None:
        return commands[0]
    if denied is not None:
        raise denied from None
    raise AssertionError(f'timed out waiting for {what}')


def queued_commands(qdir, what, count, timeout: float = DEFAULT_TIMEOUT):
    # A vanished entry is not a refusal and reaches the caller unchanged.
    commands, denied = _poll_queue_reads(
        qdir, count, timeout, retry_vanished=False,
        check_deadline_before_read=False)
    if commands is not None:
        return commands
    if denied is not None:
        raise denied from None
    raise AssertionError(f'timed out waiting for {what}')
