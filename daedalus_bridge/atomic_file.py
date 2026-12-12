"""Atomic filesystem replacement shared by bridge storage owners."""
import os
import time
from typing import Callable, TypeVar


_RETRY_ATTEMPTS = 5
_RETRY_DELAY = 0.02

_Result = TypeVar('_Result')


def _retrying(perform: Callable[[], _Result]) -> _Result:
    # Windows refuses an open, write or replace while any handle is open on
    # the file, even a scanner's, and it clears within milliseconds. Only
    # PermissionError is retried: a read-only volume or full disk will not
    # clear, and waiting would only delay the error that explains it.
    # The sleeps run under the caller's locks, so the wait is bounded at
    # (_RETRY_ATTEMPTS - 1) * _RETRY_DELAY (80 ms). The last attempt stands
    # outside the loop because a refusal to it is the answer.
    for _ in range(_RETRY_ATTEMPTS - 1):
        try:
            return perform()
        except PermissionError:
            time.sleep(_RETRY_DELAY)
    return perform()


def replace_atomically(src, dst):
    _retrying(lambda: os.replace(src, dst))


def write_bytes_retrying(path, data):
    _retrying(lambda: path.write_bytes(data))


def write_text_retrying(path, data, encoding='utf-8'):
    _retrying(lambda: path.write_text(data, encoding=encoding))


def unlink_retrying(path):
    # missing_ok keeps removal idempotent for a caller that checked first.
    _retrying(lambda: path.unlink(missing_ok=True))


def read_text_retrying(path, encoding='utf-8'):
    return _retrying(lambda: path.read_text(encoding=encoding))
