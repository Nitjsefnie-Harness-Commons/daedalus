"""What every measured child runs with, so two runs execute the same code."""
import os

# Host state, not tree state. Unset, CPython randomises string hashing per
# process, which changes module-global build order and its cost. A warm
# `__pycache__` makes a child cheaper by the source it would have compiled: two
# runs of one tree (CPython 3.13.14, valgrind 3.24.0) differed by 15,661,819
# instructions of compile on the first child's main thread. Both make one side
# of the baseline subtraction differ from the other, so pin them rather than
# subtract or widen a tolerance.
MEASURED_ENV = {'PYTHONHASHSEED': '0', 'PYTHONDONTWRITEBYTECODE': '1'}

# Not in MEASURED_ENV because its value is a per-environment path: the job
# compiles `scripts/ci/callgrind_boundary.c` and exports where it put it. The
# counted region is the whole child from `exec`, so interpreter startup and its
# import closure's compile sit inside it; with ASLR pinned, adding 15,470
# comment bytes to `tests/_journey_typed.py` moved it by 931,947 instructions.
# A callgrind client request is `asm volatile` inside a GNU statement
# expression, so pure Python cannot issue it: the harness calls the compiled
# helper first in `main()`. Only callgrind is bounded; `perf` counts from
# `exec` regardless.
BOUNDARY_ENV = 'DAEDALUS_CALLGRIND_BOUNDARY'


def boundary_refusal():
    # The parent refuses here because an unset variable is the one state the
    # child cannot refuse: a hand-run journey looks identical to a counted run
    # whose helper failed to build. A sentence, so a failed run names it.
    if os.environ.get(BOUNDARY_ENV):
        return None
    return (f'{BOUNDARY_ENV} names no compiled boundary helper, so a '
            'counted child would keep its interpreter startup and the '
            'compile of its import closure in the recorded count')
