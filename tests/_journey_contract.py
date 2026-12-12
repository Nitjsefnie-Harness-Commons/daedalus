"""Loaders, documents and fixtures shared by the journey-budget suites."""
import contextlib
import io
import json

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402

ROOT = _util.ROOT
POLICY_SOURCE = ROOT / 'scripts' / 'ci' / 'journey_budget.py'
ARTIFACT = ROOT / '.github' / 'journey-budget.json'

# Minted per run or per store, so a rendering holding one has no stable sha.
# The command id and the `ts` the journey posts are fixed inputs, pinned by
# value in the test that reads them back.
PER_RUN = ('did', '_did', 'deliveryId', 'resultGeneration', 'roundtrip_ms',
           'age')


# Its python decides the signature gate's derivation.
IDENTITY = {'python': '3.15.1 (main, Oct 21 2026, 14:53:25) [GCC 13.3.0]',
            'valgrind_version': 'valgrind-3.22.0',
            'runner_image': 'ubuntu24 20261023.334.3'}


def policy():
    return _util.load(POLICY_SOURCE, 'journey_budget_contract')


def threads():
    source = ROOT / 'scripts' / 'ci' / 'journey_threads.py'
    return _util.load(source, 'journey_threads_contract')


def counters():
    source = ROOT / 'scripts' / 'ci' / 'journey_counters.py'
    return _util.load(source, 'journey_counters_contract')


def residual():
    source = ROOT / 'scripts' / 'ci' / 'journey_residual.py'
    return _util.load(source, 'journey_residual_contract')


def summaries():
    # Not named `report`: another tests module owns that name.
    source = ROOT / 'scripts' / 'ci' / 'journey_report.py'
    return _util.load(source, 'journey_report_contract')


def journeys():
    sys.path.insert(0, str(ROOT / 'tests'))
    try:
        import _journeys  # the module under test, by its own name
    finally:
        sys.path.pop(0)
    return _journeys


def callgrind_profile(directory, name, slot, thread, ir, signature=(),
                      pid=4242, cmd=None):
    # `cmd` is the PROCESS command line, which the classifier reads first.
    path = Path(directory) / f'callgrind.{name}.{slot}'
    body = ''.join(f'fn=({index}) {symbol}\n1 12\n'
                   for index, symbol in enumerate(signature, start=1))
    cmd = cmd or f'python3 tests/_journeys.py --journey {name}'
    path.write_text(
        f'version: 1\ncreator: callgrind-3.24.0\npid: {pid}\npart: 1\n'
        f'cmd: {cmd}\n'
        f'events: Ir\nthread: {thread}\n{body}1 {ir}\n\nsummary: {ir}\n',
        encoding='utf-8')
    return path


# Spelled as a real profile spells them. The classifier reads the PROCESS
# before any symbol, so one cmd for every row would test a different gate.
HARNESS_CMD = 'python3 tests/_journeys.py --journey mcp-exec --root .'
BRIDGE_CMD = 'python3 server.py'


def bridge_profile(main, request=0, imported=0, served=0):
    # `main` and `request` are the journey's process; `imported` and `served`
    # the bridge's. A zero role is omitted: a thread below `REQUEST_FROM` is
    # a refusal about the profile's SHAPE, a different test.
    policy = threads()
    rows = [{'pid': 1, 'thread': 1, 'ir': main, 'cmd': HARNESS_CMD,
             'names': frozenset()}]
    if request:
        rows.append({'pid': 1, 'thread': 2, 'ir': request,
                     'cmd': HARNESS_CMD, 'names': frozenset()})
    for thread, (role, ir) in enumerate(
            ((policy.IMPORT, imported), (policy.SERVE, served)), start=3):
        if not ir:
            continue
        # `serve` is what no signature claims, so it has no table entry.
        rows.append({'pid': 2, 'thread': thread, 'ir': ir, 'cmd': BRIDGE_CMD,
                     'names': frozenset(policy.SIGNATURES.get(role, ()))})
    return rows


def budget_document(**overrides):
    document = {
        'schema_version': 1,
        'counter': 'perf-instructions',
        'tolerance_pct': 10,
        'journeys': {name: 1000 for name in journeys().NAMES},
    }
    document.update(overrides)
    return document


def line_endings(data):
    # No `.gitattributes`: a Windows runner's `core.autocrlf` yields CRLF
    # while `render()` writes LF.
    return data.replace(b'\r\n', b'\n')


def measurements_file(path, document, **over):
    names = journeys().NAMES
    report = {'rounds': 1, 'python': sys.version, 'shas': fixture_shas(),
              'toolchain': dict(over.get('toolchain', IDENTITY)),
              'excluded_threads': {name: list(threads().excluded_for(name))
                                   for name in names},
              'counters': {'perf-instructions': {
                  'available': True, 'startup_only': 0,
                  'journeys': {name: {'min': 5000, 'max': 5000,
                                      'median': 5000, 'spread': 0,
                                      'raw': 5000}
                               for name in names}}}}
    Path(path).write_text(json.dumps(report), encoding='utf-8')
    return path


def fixture_shas():
    # A LIST per journey: a measurement carries one sha per round.
    import hashlib
    return {name: [hashlib.sha256(name.encode('utf-8')).hexdigest()]
            for name in journeys().NAMES}


def recorded_document(**over):
    # An un-recorded gate value is a refusal, so a test of the budget needs
    # every one present.
    policy = threads()
    document = budget_document(
        toolchain=dict(IDENTITY),
        excluded_threads={name: list(policy.excluded_for(name))
                          for name in journeys().NAMES},
        thread_signatures={
            role: list(names) for role, names in
            policy.signatures_for(IDENTITY['python']).items()},
        shas={name: seen[0]
              for name, seen in fixture_shas().items()})
    document.update(over)
    return document


def recorded_maps():
    # The fourth gate, the SIGNATURES, is derived from the measurement's
    # own toolchain rather than carried.
    policy = threads()
    return {'shas': fixture_shas(),
            'toolchain': dict(IDENTITY),
            'excluded_threads': {name: list(policy.excluded_for(name))
                                 for name in journeys().NAMES}}


def measured_report(counts, **maps):
    # A journey absent from `counts` is what a runner whose counter refused
    # it reports.
    report = {'rounds': 3, 'python': sys.version, **recorded_maps(), **maps}
    report['counters'] = {'perf-instructions': {
        'available': True, 'startup_only': 0,
        'journeys': {name: {'min': seen, 'max': seen, 'median': seen,
                            'spread': 0, 'raw': seen}
                     for name, seen in counts.items()}}}
    return report


@contextlib.contextmanager
def environment(name, value):
    # `None` unsets it. The name is an argument so no shared literal is the
    # source of a control's expectation.
    saved = os.environ.get(name)
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value
    try:
        yield
    finally:
        os.environ.pop(name, None)
        if saved is not None:
            os.environ[name] = saved


# Spelled here a third time, apart from the two modules that read it, so a
# rename in either one fails a control instead of the two agreeing by
# construction.
BOUNDARY_ENV = 'DAEDALUS_CALLGRIND_BOUNDARY'


def boundary_loader(*, fails=False, **symbol):
    # `served` and `zeroed` are separate records: pinning only the load
    # passes a module that loads the helper and never zeroes anything.
    served, zeroed = [], []

    def load(path):
        served.append(path)

        def zero():
            zeroed.append(path)
            if fails:
                raise OSError('the client request would not issue')

        return SimpleNamespace(**{name: zero for name in symbol})

    load.served = served
    load.zeroed = zeroed
    return load


def boundary_set(path='/cgzero.so'):
    # The boundary is a precondition of the callgrind counter. Nothing here
    # loads the path.
    return environment(BOUNDARY_ENV, path)


class _Spawned(Exception):
    """Stops `main()` at the spawn, so a failed refusal reads as this."""


def _bridge_spy(spawned):
    def bridge(*_args, **_kwargs):
        spawned.append(True)
        raise _Spawned

    return bridge


def boundary_probe(boundary, loader, establish, call=None):
    # Returns `(code, said, spawned)`. One record, so an absence assertion
    # over the spawner is paired with proof the probe can reach it.
    # `loader` is planted as the subject's own `CDLL`; `call` defaults to
    # the boundary, and `main` drives the real call site.
    spawned = []
    subject = sys.modules[establish.__module__]
    with contextlib.redirect_stderr(io.StringIO()) as said:
        with contextlib.ExitStack() as stack:
            stack.enter_context(environment(BOUNDARY_ENV, boundary))
            stack.enter_context(planting(subject, CDLL=loader))
            stack.enter_context(planting(_util, bridge=_bridge_spy(spawned)))
            try:
                (call or establish)()
            except _Spawned:
                pass
            except SystemExit as refusal:
                return refusal.code, said.getvalue(), spawned
    return 0, said.getvalue(), spawned


def counted_run(counters, name, root, workdir,
                boundary: str | None = '/cgzero.so'):
    # The spawn is answered, not performed: a real one is a whole journey
    # under valgrind. `None` is the UNSET case the refusal exists for.
    argv = []
    with environment(BOUNDARY_ENV, boundary), planting(
            counters,
            shutil=SimpleNamespace(which=lambda tool: f'/usr/bin/{tool}'),
            _run=lambda run: (argv.append(run), (None, '', 'answered'))[1]):
        value, why = counters._callgrind(name, root, workdir)
    return value, why, argv


@contextlib.contextmanager
def summary_file(tmp, name='step-summary.md'):
    # Controls read the FILE a run's reader meets, not a stand-in collector.
    path = Path(tmp) / name
    saved = os.environ.get('GITHUB_STEP_SUMMARY')
    os.environ['GITHUB_STEP_SUMMARY'] = str(path)
    try:
        yield path
    finally:
        os.environ.pop('GITHUB_STEP_SUMMARY', None)
        if saved is not None:
            os.environ['GITHUB_STEP_SUMMARY'] = saved


def _report_file(tmp, toolchain_over, maps):
    report = {'rounds': 1, 'python': sys.version, 'counters': {}}
    report.update(maps)
    for field, value in toolchain_over.items():
        report[field] = value
    target = Path(tmp) / f'counts-{len(list(Path(tmp).glob("counts*")))}.json'
    target.write_text(json.dumps(report), encoding='utf-8')
    return target


def artifact():
    source = ROOT / 'scripts' / 'ci' / 'journey_artifact.py'
    return _util.load(source, 'journey_artifact_contract')


def fixture_report():
    shas = fixture_shas()
    names = journeys().NAMES
    return {'selected_counter': 'valgrind-callgrind',
            'toolchain': dict(IDENTITY),
            'excluded_threads': {name: list(threads().excluded_for(name))
                                 for name in names},
            'thread_signatures': {
                role: list(names)
                for role, names in threads().signatures_for(
                    IDENTITY['python']).items()},
            'shas': shas,
            'counters': {'valgrind-callgrind': {
                'available': True, 'startup_only': 0,
                'journeys': {name: {'min': 900, 'max': 1000,
                                    'median': 950, 'spread': 100,
                                    'raw': 950}
                             for name in names}}}}


def never_recorded_gates():
    # (recorded field, subject its refusal is printed under)
    return (('toolchain', 'toolchain'),
            ('excluded_threads', 'excluded threads'),
            ('thread_signatures', 'thread signatures'),
            ('shas', 'journey shas'))


def probe():
    return {'python': '3.13.0 (main)', 'perf_event_paranoid': 4,
            'perf_path': '/usr/bin/perf',
            'perf_stat': {'event': 'instructions:u', 'returncode': 0,
                          'counts': True, 'stderr': ''},
            'valgrind_path': '/usr/bin/valgrind',
            'valgrind_version': 'valgrind-3.22',
            'strace_path': '/usr/bin/strace', 'strace_usable': True,
            'selected': 'perf-instructions'}


def counter_facts():
    found = dict(probe())
    found['perf_stat'] = {'event': 'instructions:u', 'returncode': 0,
                          'counts': False, 'stderr': 'not permitted'}
    return found


def launch_refusal(argv):
    # POSIX names the missing program (`No such file or directory:
    # '<program>'`);
    # Windows answers `[WinError 2] ...` and never names it. Returns None, not
    # an assertion, when `argv` starts, so None == None cannot pass a control.
    try:
        subprocess.run(argv, capture_output=True, text=True, check=False)
    except OSError as error:
        return str(error)
    return None


@contextlib.contextmanager
def planting(module, **attributes):
    # `setattr`, because a type checker knows nothing of a `_util.load`
    # module's attributes. The module outlives the test, so the restore
    # matters.
    missing = object()
    saved = {name: getattr(module, name, missing)
             for name in attributes}
    try:
        for name, value in attributes.items():
            setattr(module, name, value)
        yield module
    finally:
        for name, value in saved.items():
            if value is missing:
                delattr(module, name)
            else:
                setattr(module, name, value)


def artifact_shapes():
    # Rows are `(document, fragment)`; the fragment is the exact refusal. A
    # table here because the suite that reads it is at its size ceiling.
    name = journeys().NAMES[0]

    def over(field, value):
        shaped = budget_document()
        shaped[field] = value
        return shaped

    def dropped(name):
        # `budget_of` answers None for it before reading a tolerance.
        shaped = budget_document()
        shaped['journeys'][name] = None
        shaped['tolerances'] = {name: 1.0}
        return shaped

    return (
        ('not an object', 'must be an object'),
        (over('toolchain', []), 'toolchain must be an object'),
        (over('toolchain', {'': 'x'}), 'unknown toolchain field'),
        (over('toolchain', {'python': '  '}), 'non-empty string or null'),
        (over('excluded_threads', 'none'),
         'excluded_threads must be an object'),
        (over('excluded_threads', {'no-such-journey': ['front-end-import']}),
         'names a journey with no count'),
        (over('excluded_threads', {name: 'front-end-import'}),
         'excluded_threads names no thread'),
        (over('excluded_threads', {name: ['front-end-import',
                                          'front-end-import']}),
         'repeats a role'),
        (over('excluded_threads', {name: ['no-such-role']}),
         'unknown excluded thread role'),
        # `main` and `request` are the journey's OWN process: excluding
        # either drops the work the count measures. The refusal names the
        # journey because the document holds one list per journey.
        (over('excluded_threads', {name: ['front-end-import',
                                          'uvicorn-serve', 'request']}),
         f'a journey may not exclude its own work: request for {name}'),
        (over('excluded_threads', {name: ['main']}),
         f'a journey may not exclude its own work: main for {name}'),
        (over('thread_bands', 'big'), 'thread_bands must be an object'),
        (over('thread_bands', {'no-such-band': 1}), 'unknown thread band'),
        (over('thread_bands', {'front-end-import': 0}),
         'a thread band must be a positive integer'),
        # `main` is read from a thread's POSITION, not its total.
        (over('thread_bands', {'main': 1_000}),
         'a thread band cannot be a role read from position: main'),
        (over('thread_signatures', 'big'),
         'thread_signatures must be an object'),
        (over('thread_signatures', {'request': ['a_symbol']}),
         'unknown thread signature'),
        (over('thread_signatures', {'front-end-import': []}),
         'names no symbol for front-end-import'),
        (over('thread_signatures', {'front-end-import': ['a', 'a']}),
         'repeats a symbol'),
        (over('thread_signatures', {'front-end-import': ['  ']}),
         'a signature symbol is a non-empty string'),
        (over('shas', 'one'), 'shas must be an object'),
        (over('shas', {'no-such-journey': 'a' * 64}),
         'shas names a journey with no count'),
        (over('shas', {name: 'abc'}), '64 lowercase hex characters'),
        (over('shas', {name: '  '}), 'a recorded sha is a non-empty string'),
        # Passes a length check that strips and a hex check that does not.
        (over('shas', {name: f'  {"a" * 64}  '}),
         '64 lowercase hex characters'),
        (over('counter', 'wall-clock'), 'unknown counter'),
        (over('tolerance_pct', -1), 'must be a nonnegative number'),
        # Each refusal must name the JOURNEY: the document holds one bound
        # per journey.
        (over('tolerances', 'wide'), 'tolerances must be an object'),
        (over('tolerances', {'no-such-journey': 1.0}),
         'tolerances names a journey with no count'),
        (over('tolerances', {name: -0.5}),
         f'a journey tolerance must be a nonnegative number: {name} = -0.5'),
        (over('tolerances', {name: 'wide'}),
         f'a journey tolerance must be a nonnegative number: {name} = '),
        (over('tolerances', {name: True}),
         f'a journey tolerance must be a nonnegative number: {name} = True'),
        (dropped(name),
         'a tolerance for a journey the budget does not hold decides nothing'),
        (over('journeys', []), 'journeys must be an object'),
        (over('journeys', {name: 'many'}),
         'a recorded count must be a nonnegative integer'),
        (over('schema_version', 2), 'unsupported schema_version'),
    )


def unreadable_artifacts(tmp):
    broken = Path(tmp) / 'broken.json'
    broken.write_text('{not json', encoding='utf-8')
    return ((Path(tmp) / 'absent.json', 'cannot read'),
            (broken, 'invalid journey budget JSON'))
