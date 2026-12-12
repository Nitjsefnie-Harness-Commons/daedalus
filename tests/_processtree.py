"""Terminate a child's whole process tree and report what the kill did."""
# Separate from its callers (`tests/_noderun.py` imports it too): mutual
# import would be a cycle.
import ctypes
import os
import signal
import subprocess
import sys
import time


# A killed process stays in the table until reaped, and a tree kill does not
# land at once, so the receipt polls to its bound.
SETTLE_S = 5
SETTLE_POLL_S = 0.05
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
# The only null-handle code that means there was no such pid.
_ERROR_INVALID_PARAMETER = 87
# `STILL_ACTIVE` (259): the one code `GetExitCodeProcess` reports for running.
_STILL_ACTIVE = 259


def process_is_gone(pid, settle_s=SETTLE_S):
    # POSIX `os.kill(pid, 0)` sends no signal; Windows' form opens the
    # process it asks about, so Windows asks the API instead.
    deadline = time.monotonic() + settle_s
    while True:
        if not _process_is_live(pid):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(SETTLE_POLL_S)


def _process_is_live(pid):
    if sys.platform == 'win32':
        return _windows_is_live(pid)
    try:
        os.kill(pid, 0)
    except PermissionError:
        # It exists and belongs to somebody else, which is alive.
        return True
    except OSError:
        return False
    return True


def _windows_is_live(pid):
    return _open_handle_says_live(_windows_kernel32(), pid)


def _windows_kernel32():
    # `use_last_error=True` makes a null handle's error code retrievable.
    win_dll = getattr(ctypes, 'WinDLL')
    kernel32 = win_dll('kernel32', use_last_error=True)
    # Pointer-sized, or a 64-bit handle truncates to null — see below.
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int,
                                     ctypes.c_ulong)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    return kernel32


def _open_handle_says_live(kernel32, pid):
    # A handle is not a yes: Windows keeps a terminated process's object open
    # while any handle survives (`taskkill /F` leaves one), so the handle is
    # asked through `GetExitCodeProcess`. A null handle is not a no either:
    # ERROR_INVALID_PARAMETER (87) alone means the pid was never there,
    # ERROR_ACCESS_DENIED (5) means running and privileged, and anything else
    # reports live. Live is the default because a receipt that invents a kill
    # is the failure to prevent; an unclassified code only costs a timeout.
    handle = kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ctypes.get_last_error() != _ERROR_INVALID_PARAMETER
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            # Unreadable exit code is no evidence of a kill: report live.
            return True
        return code.value == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def process_group(process):
    # A caller cannot look this up later: a reaped pid has no entry. `None`
    # off POSIX, checked first because Windows has no `os.getpgid`.
    if sys.platform == 'win32':
        return None
    return os.getpgid(process.pid)


def cleanup_process_tree(process, cleanup_timeout):
    try:
        killed = _kill_tree(process, cleanup_timeout)
    except Exception as error:  # pylint: disable=broad-except
        # A cleanup failure must not mask the expiry the caller reports.
        killed = f'process-tree kill raised {error!r}'
    try:
        return _reap(process, killed, cleanup_timeout)
    except Exception as error:  # pylint: disable=broad-except
        return f'{killed}; cleanup reap raised {error!r}'


def _kill_tree(process, cleanup_timeout):
    return kill_process_tree(process.pid, cleanup_timeout)


def kill_process_tree(pid, cleanup_timeout):
    # Takes a pid, not a `Popen`: reaping is `cleanup_process_tree`'s half.
    # On Windows: `CTRL_BREAK_EVENT` to the `CREATE_NEW_PROCESS_GROUP` group,
    # the `process_is_gone` bound as grace, then `taskkill /F /T` regardless.
    if sys.platform == 'win32':
        return _ask_and_insist_windows(pid, cleanup_timeout)
    try:
        process_group = os.getpgid(pid)
    except ProcessLookupError:
        return 'process group was already gone before cleanup'
    except OSError as error:
        return f'process-group lookup failed: {error}'
    try:
        if process_group == os.getpgrp():
            os.kill(pid, signal.SIGKILL)
            return 'direct process kill requested for the current group'
        os.killpg(process_group, signal.SIGKILL)
        return f'process group {process_group} killed'
    except ProcessLookupError:
        return f'process group {process_group} was already gone'
    except OSError as error:
        return f'process-group kill failed: {error}'


def taskkill_argv(pid):
    return ['taskkill', '/F', '/T', '/PID', str(pid)]


def _ask_and_insist_windows(pid, cleanup_timeout):
    # A failed request does not cancel the escalation.
    asked = _ctrl_break(pid)
    stopped = process_is_gone(pid, cleanup_timeout)
    insisted = _taskkill(pid, cleanup_timeout, stopped)
    if asked is not None:
        note = insisted or 'the escalation reached what was still in it'
        return f'{asked}; {note}'
    if stopped:
        note = insisted or 'the escalation reached what was still in it'
        return f'process tree {pid} asked to stop and the tree did; {note}'
    if insisted is not None:
        return (f'process tree {pid} ignored the request, and after '
                f'{cleanup_timeout} s of grace: {insisted}')
    return (f'process tree {pid} ignored the request and was killed by '
            f'taskkill /F after {cleanup_timeout} s of grace')


def _ctrl_break(pid):
    try:
        # A Windows-only `signal` member; POSIX never reaches this line.
        # pylint: disable-next=no-member
        os.kill(pid, signal.CTRL_BREAK_EVENT)
    except ProcessLookupError:
        return f'process tree {pid} was already gone'
    except OSError as error:
        return f'CTRL_BREAK_EVENT failed: {error}'
    return None


def _taskkill(pid, cleanup_timeout, stopped):
    # After an answered request the pid is usually gone already, so a nonzero
    # code says the tree ended at the request; beside a tree that ignored it,
    # the tree may still be running.
    try:
        result = subprocess.run(
            taskkill_argv(pid),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, check=False, timeout=cleanup_timeout)
    except subprocess.TimeoutExpired:
        return (f'taskkill /F gave up after {cleanup_timeout}s, so the '
                'tree may still be running')
    except OSError as error:
        return f'taskkill /F could not run: {error}'
    if result.returncode == 0:
        return None
    if stopped:
        return (f'the escalation found the tree already gone '
                f'(taskkill exited {result.returncode})')
    return (f'taskkill /F exited {result.returncode}, so the tree may '
            'still be running')


def _reap(process, cleanup, cleanup_timeout):
    try:
        process.wait(timeout=cleanup_timeout)
    except subprocess.TimeoutExpired:
        cleanup += '; bounded reap timed out'
    except OSError as error:
        cleanup += f'; bounded reap failed: {error}'
    else:
        return cleanup + '; process reaped'
    try:
        process.kill()
    except ProcessLookupError:
        cleanup += '; fallback process was already gone'
    except OSError as error:
        cleanup += f'; fallback process kill failed: {error}'
    else:
        cleanup += '; fallback process kill requested'
    try:
        process.wait(timeout=cleanup_timeout)
    except subprocess.TimeoutExpired:
        return cleanup + '; process reap still timed out'
    except OSError as error:
        return cleanup + f'; process reap failed: {error}'
    return cleanup + '; process reaped after fallback'
