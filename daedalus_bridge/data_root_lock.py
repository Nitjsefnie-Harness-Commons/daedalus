"""Exclusive ownership of a bridge data root by one bridge process."""
import importlib
import os
import pathlib

# Fixed so every bridge on a root agrees on one file.
LOCK_NAME = 'bridge.lock'


class DataRootInUse(OSError):
    """Another process already holds the data root."""


def acquire(data_root):
    # The claim lives on the open handle, so process exit releases it: a
    # crashed bridge leaves a plain file, never a lock. The file stays on
    # release too, because unlinking it would let two processes hold
    # different objects under one name.
    root = pathlib.Path(data_root)
    handle = os.open(str(root / LOCK_NAME), os.O_CREAT | os.O_RDWR)
    try:
        _claim(handle)
    except OSError as error:
        os.close(handle)
        raise DataRootInUse(
            f'data root already in use: {root} ({error})') from error
    return handle


def _claim(handle):
    if os.name == 'nt':
        msvcrt = importlib.import_module('msvcrt')
        os.lseek(handle, 0, os.SEEK_SET)
        msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
        return
    fcntl = importlib.import_module('fcntl')
    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def release(handle):
    os.close(handle)
