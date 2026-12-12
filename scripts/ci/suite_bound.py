#!/usr/bin/env python3
"""One per-suite wall-clock bound, read by `tests/conftest.py`."""
import math
import os

# Kept here, not in a test module: a number two files each hold is two
# premises, and widening one leaves the other bounding the old value.
DEFAULT_SUITE_TIMEOUT_S = 900
TIMEOUT_ENV = 'DAEDALUS_SUITE_TIMEOUT'
# One number for every bounded teardown step: a cleanup that waits for ever
# hands the hang back through the error path meant to report it.
CLEANUP_TIMEOUT_S = 10


def suite_timeout():
    # A non-finite or non-positive value is refused, not clamped:
    # `float('inf')` passes a `<= 0` test, and an infinite bound never expires.
    raw = os.environ.get(TIMEOUT_ENV)
    if raw is None:
        # Cast, so the record reads the same number whether the bound came
        # from the environment or from the constant above.
        return float(DEFAULT_SUITE_TIMEOUT_S)
    try:
        timeout = float(raw)
    except ValueError:
        raise SystemExit(
            f'{TIMEOUT_ENV}: not a number: {raw!r}') from None
    if not math.isfinite(timeout) or timeout <= 0:
        raise SystemExit(
            f'{TIMEOUT_ENV}: must be a finite positive number; '
            f'got {raw!r}')
    return timeout


def timeout_record(name, bound, returncode, cleanup=''):
    # Names the suite: a group of output is the only place a reader learns
    # which concurrent child wedged.
    record = (f'SUITE TIMED OUT after {bound} s (returncode {returncode!r})'
              f' in {name}')
    if cleanup:
        record += f'; {cleanup}'
    return record + '; its last lines are above\n'
