"""Fault-injection controls for test-side command queue readers."""
import ast
import contextlib
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _cmdqueue  # noqa: E402

# These bound runaways, never virtual pacing or sleep multiplicity.
_RUNAWAY_ELAPSED = _cmdqueue.POLL_DELAY * 1000
_RUNAWAY_WALL = 5.0
_NO_PROGRESS_LIMIT = 200_000
_QUEUE_PROBES = ('is_dir', 'glob')
_PROBES_PER_ATTEMPT = 2
_POLL_HEADROOM = 4


def _poll_budget(timeout):
    """The poll ceiling a correct reader spends on `timeout`, with headroom.

    Backstop for a reader that stops calling the virtual clock, which its
    guards cannot see. `_queueread.POLL_DELAY` aliases this module's.
    """
    # The `ceil` is float-sensitive (`3 * POLL_DELAY / POLL_DELAY` ceils to 4),
    # always
    # toward more headroom. Up to Python 3.12 one `glob` is two probes (a
    # selector
    # calls `parent.is_dir()`), one on 3.13: never assert a glob call count.
    attempts = math.ceil(timeout / _cmdqueue.POLL_DELAY)
    return _PROBES_PER_ATTEMPT * _POLL_HEADROOM * attempts


@contextlib.contextmanager
def _bounded_polls(max_polls, what=None):
    """Refuse the queue probe that would pass `max_polls` polls.

    The patch is process-wide: a reader reaching the queue through another API
    (`os.listdir`, `iterdir`) spends nothing and hangs, and a probe from
    outside
    the reader spends its budget. No suite pins the uncounted direction.
    `what` names the wait in a traceback.
    """
    originals = {name: getattr(Path, name) for name in _QUEUE_PROBES}
    spent = [0]
    where = '' if what is None else f' [{what}]'

    def counted(original):
        def probe(candidate, *args, **kwargs):
            if spent[0] >= max_polls:
                raise AssertionError(
                    f'queue reader reached its poll ceiling of {max_polls} '
                    f'probes, counting {" and ".join(_QUEUE_PROBES)} one '
                    f'each, and was still polling{where}')
            spent[0] += 1
            return original(candidate, *args, **kwargs)
        return probe

    for name, original in originals.items():
        setattr(Path, name, counted(original))
    try:
        yield spent
    finally:
        for name, original in originals.items():
            setattr(Path, name, original)


def _assert_slept_its_attempt_budget(events, attempts, poll_delay):
    """The wait spent (attempts - 1) intervals; the cadence across passes is
    not pinned."""
    total = sum(seconds for kind, seconds in events if kind == 'sleep')
    expected = (attempts - 1) * poll_delay
    assert abs(total - expected) < 1e-9, (attempts, total, expected, events)


def _scope_map(tree):
    """Map every node to the lexical scope that encloses it.

    A scope node maps to the scope ENCLOSING it, so a chain walk ends at the
    Module.
    """
    scope_by_node = {}

    class ScopeMap(ast.NodeVisitor):
        def __init__(self):
            self.scope = None

        def visit_scope(self, node):
            scope_by_node[node] = self.scope
            previous, self.scope = self.scope, node
            super().generic_visit(node)
            self.scope = previous

        visit_Module = visit_scope
        visit_ClassDef = visit_scope
        visit_FunctionDef = visit_scope
        visit_AsyncFunctionDef = visit_scope
        visit_Lambda = visit_scope

        def generic_visit(self, node):
            scope_by_node[node] = self.scope
            super().generic_visit(node)

    ScopeMap().visit(tree)
    return scope_by_node


def _callee_name(node):
    """The final identifier a call or value resolves to, or None."""
    func = node.func if isinstance(node, ast.Call) else node
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Subscript):
        return _callee_name(func.value)
    return None


class _ModuleDefault:
    """An omitted wall budget, read from `_RUNAWAY_WALL` as it then stands.

    A default bound in the signature would freeze the constant at import.
    """


@contextlib.contextmanager
def _virtual_cmdqueue_clock(
        max_sleeps=None,
        wall_budget: float | None | _ModuleDefault = _ModuleDefault()):
    """`wall_budget`: omitted takes the module's value at run time, a number is
    the caller's, None is no ceiling."""
    budget = _RUNAWAY_WALL if isinstance(wall_budget, _ModuleDefault) \
        else wall_budget
    if budget is not None and (not math.isfinite(budget) or budget < 0):
        raise ValueError('wall budget must be non-negative and finite')
    original = _cmdqueue.time
    # An opted-out clock reads no real time, not even for this start mark.
    wall_started = 0.0 if budget is None else original.perf_counter()
    # A large power-of-two origin exposes sleeps too small to move the clock.
    origin = _cmdqueue.POLL_DELAY * (1 << 24)
    elapsed = [0.0]
    correction = [0.0]
    events = []
    sleep_count = [0]
    no_progress_count = [0]

    def accumulated(seconds):
        if seconds == 0:
            return elapsed[0], correction[0]
        adjusted = seconds - correction[0]
        advanced = elapsed[0] + adjusted
        next_correction = (advanced - elapsed[0]) - adjusted
        return advanced, next_correction

    def check_wall_bound():
        if budget is None:
            return
        wall_elapsed = original.perf_counter() - wall_started
        if wall_elapsed >= budget:
            raise AssertionError(
                'virtual clock wall-time bound reached after '
                f'{wall_elapsed:.3f}s (limit {budget:.3f}s)')

    class Clock:
        def monotonic(self):
            check_wall_bound()
            return origin + elapsed[0]

        perf_counter = monotonic

        def sleep(self, seconds):
            if not math.isfinite(seconds) or seconds < 0:
                raise ValueError(
                    'sleep length must be non-negative and finite')
            if max_sleeps is not None:
                if sleep_count[0] >= max_sleeps:
                    raise AssertionError(
                        f'virtual clock exceeded {max_sleeps} sleeps')
            check_wall_bound()
            advanced, next_correction = accumulated(seconds)
            if advanced >= _RUNAWAY_ELAPSED:
                raise AssertionError(
                    'virtual clock elapsed guard reached '
                    f'{advanced:.3f}s from its origin')
            progressed = origin + advanced != origin + elapsed[0]
            if not progressed and no_progress_count[0] >= _NO_PROGRESS_LIMIT:
                raise AssertionError(
                    'virtual clock made no progress for '
                    f'{_NO_PROGRESS_LIMIT} sleeps')
            if max_sleeps is not None:
                sleep_count[0] += 1
            no_progress_count[0] = 0 if progressed else (
                no_progress_count[0] + 1)
            events.append(('sleep', seconds))
            elapsed[0] = advanced
            correction[0] = next_correction

    clock = Clock()
    _cmdqueue.time = clock
    try:
        yield clock, events, origin
    finally:
        _cmdqueue.time = original
