#!/usr/bin/env python3
"""How much work a journey costs, and which counters this runner allows."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Sibling modules are imported by name so a run from any directory resolves
# them.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import journey_child_env  # noqa: E402  pylint: disable=wrong-import-position
# pylint: disable-next=wrong-import-position
import journey_function_rows  # noqa: E402
import journey_residual  # noqa: E402  pylint: disable=wrong-import-position
import journey_threads  # noqa: E402  pylint: disable=wrong-import-position

# Bound here so a suite that reached `_row` through this module still finds it.
_row = journey_residual.row

ROOT = Path(__file__).resolve().parents[2]
JOURNEYS = ROOT / 'tests' / '_journeys.py'

# Deterministic counts: a warm-up round buys nothing. `--rounds 3` measures the
# run-to-run spread, from which the tolerance is derived once, by hand.
ROUNDS_DEFAULT = 1

# Preference order. No CPU-time counter: `time.process_time` cannot see the
# bridge (a child process) and still varies with the runner's CPU model.
# `instructions:u` because an unqualified `instructions` event needs kernel
# access a hosted runner does not grant; callgrind `Ir` is the fallback.
# `syscalls` is a second signal, reported but never what `counter` names.
COUNTERS = ('perf-instructions', 'valgrind-callgrind', 'syscalls')

GATE_CANDIDATES = ('perf-instructions', 'valgrind-callgrind')

# Same interpreter and imports as a journey child, no bridge, no journey.
# Recorded, never subtracted: `bridge-only` already paid it in full.
STARTUP_NAME = 'startup-only'

# The real bridge spawned as a journey spawns it, doing no journey work. Counts
# are taken net of it: otherwise bridge start-up is 99% of a `screenshot`
# count, and a journey could get an order of magnitude dearer with the gate
# green. Not a journey: `tests/_journeys.py` keeps it out of its journey set
# and printed record.
BRIDGE_NAME = 'bridge-only'

_PARANOID = '/proc/sys/kernel/perf_event_paranoid'
# perf's `-x,` rendering and its default rendering are both produced.
_PERF_COUNT = re.compile(r'^(\d+),[^,]*,instructions')
_PERF_COUNT_TEXT = re.compile(r'^\s*([\d,]+)\s+instructions')
_STRACE_TOTAL = re.compile(r'^\s*\S+\s+\S+\s+\S+\s+(\d+)\s+\S+\s+total\s*$',
                           re.M)

MARKER = '##JOURNEY## '

# What a count depends on that no repository change controls; counts compare
# only against a measurement on the same three.
TOOLCHAIN_FIELDS = ('python', 'valgrind_version', 'runner_image')


def journey_names():
    # Imported by path so this runs from a checkout with nothing installed.
    sys.path.insert(0, str(JOURNEYS.parent))
    try:
        # The pyright config excludes `tests/`, so it cannot resolve this.
        import _journeys  # pyright: ignore[reportMissingImports]
    finally:
        sys.path.pop(0)
    return tuple(_journeys.NAMES)


def _run(argv):
    # No wall-clock bound: a hang surfaces as the suite's or CI job's bound, a
    # better failure than a margin measured on a loaded runner. MEASURED_ENV
    # reaches every traced child, the bridge included.
    environment = {**os.environ, **journey_child_env.MEASURED_ENV}
    try:
        done = subprocess.run(argv, capture_output=True, text=True,
                              check=False, env=environment)
    except (OSError, subprocess.SubprocessError) as error:
        return None, '', str(error)
    return done.returncode, done.stdout, done.stderr


def _paranoid():
    try:
        with open(_PARANOID, encoding='ascii') as handle:
            return int(handle.read().strip())
    except (OSError, ValueError):
        return None


def _perf_instruction_count(stderr):
    # perf exits 0 whether or not it was permitted to count, so the count is
    # read from its output, never inferred from the returncode.
    for line in stderr.splitlines():
        found = _PERF_COUNT.match(line.strip())
        if found:
            return int(found.group(1))
    for line in stderr.splitlines():
        found = _PERF_COUNT_TEXT.match(line)
        if found:
            return int(found.group(1).replace(',', ''))
    return None


def _strace_call_total(text):
    found = _STRACE_TOTAL.findall(text)
    return int(found[-1]) if found else None


def facts():
    # Measured, not assumed: `perf` on PATH is not `perf` permitted to count.
    found = {
        'python': sys.version,
        'perf_event_paranoid': _paranoid(),
        'perf_path': shutil.which('perf'),
        'valgrind_path': shutil.which('valgrind'),
        'strace_path': shutil.which('strace'),
    }
    if found['perf_path']:
        code, _out, err = _run([found['perf_path'], 'stat', '-e',
                                'instructions:u', '--', 'true'])
        found['perf_stat'] = {
            'event': 'instructions:u',
            'returncode': code,
            'counts': _perf_instruction_count(err) is not None,
            'stderr': err.strip(),
        }
    else:
        found['perf_stat'] = None
    if found['valgrind_path']:
        _code, out, _err = _run([found['valgrind_path'], '--version'])
        found['valgrind_version'] = out.strip() or None
    else:
        found['valgrind_version'] = None
    if found['strace_path']:
        code, _out, _err = _run([found['strace_path'], '-c', '-f', '-o',
                                 os.devnull, 'true'])
        found['strace_usable'] = code == 0
    else:
        found['strace_usable'] = False
    found['selected'] = _selected(found)
    return found


def _runner_image():
    # GitHub sets `ImageOS` and `ImageVersion`; off a runner a recorded
    # identity would name one developer's machine, which no CI run reproduces.
    named = [part for part in (os.environ.get('ImageOS'),
                               os.environ.get('ImageVersion')) if part]
    return ' '.join(named) or None


def toolchain(found):
    # Callgrind's `Ir` moves with CPython's patch build, libc or valgrind, so
    # the full interpreter line is recorded rather than `3.13`.
    return {'python': found['python'].splitlines()[0],
            'valgrind_version': found['valgrind_version'],
            'runner_image': _runner_image()}


def _selected(found):
    # None when no candidate is usable; the job still passes in that state.
    for counter in GATE_CANDIDATES:
        if _usable(counter, found):
            return counter
    return None


def _usable(counter, found):
    if counter == 'perf-instructions':
        return bool(found['perf_path']) and bool(
            (found.get('perf_stat') or {}).get('counts'))
    if counter == 'valgrind-callgrind':
        return bool(found['valgrind_path'])
    if counter == 'syscalls':
        return bool(found['strace_path']) and bool(found['strace_usable'])
    return False


def child_argv(name, root):
    return [sys.executable, str(JOURNEYS), '--journey', name,
            '--root', str(root)]


def journey_record(stdout):
    # Bridge output and dependency logs share this stream, hence the marker.
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            return json.loads(line[len(MARKER):])
    return None


def shapes(names, root, rounds):
    # The rendering is the journey's whatever counter counted it, so it is
    # settled once, in the cheapest child.
    shas = {name: [] for name in names}
    for name in names:
        for _round in range(rounds):
            code, out, err = _run(child_argv(name, root))
            record = journey_record(out) if code == 0 else None
            if record is None:
                return None, (f'the {name} journey printed no record '
                              f'(returncode {code}): {err.strip()[-400:]}')
            shas[name].append(record['sha256'])
    return shas, None


def _callgrind(name, root, workdir):
    # Its window is opened by a client request, so it needs the boundary
    # helper.
    refusal = journey_child_env.boundary_refusal()
    if refusal is not None:
        return None, refusal
    prefix = f'callgrind.{name}'
    # Rounds share workdir and prefix; without clearing, earlier rounds' files
    # would be summed into this round's total.
    for stale in Path(workdir).glob(prefix + '.*'):
        stale.unlink()
    argv = [shutil.which('valgrind'), '--tool=callgrind',
            '--trace-children=yes', '--separate-threads=yes',
            f'--callgrind-out-file={Path(workdir) / (prefix + ".%p")}'
            ] + child_argv(name, root)
    code, _out, err = _run(argv)
    if code != 0:
        return None, {'returncode': code, 'stderr': err.strip()[-400:]}
    rows, unread = journey_threads.read(Path(workdir), prefix)
    return {'rows': rows, 'unread': unread}, None


# Bound here for the suites that reach it through this module.
kept_for = journey_threads.kept_for


def _perf(name, root, workdir):
    del workdir
    argv = [shutil.which('perf'), 'stat', '-e', 'instructions:u', '-x,',
            '--'] + child_argv(name, root)
    code, _out, err = _run(argv)
    if code != 0:
        return None, {'returncode': code, 'stderr': err.strip()[-400:]}
    counted = _perf_instruction_count(err)
    # A None with no reason would reach `_row` and raise on `None - None`
    # instead of reporting the counter unavailable.
    if counted is None:
        return None, {'returncode': code,
                      'stderr': 'perf printed no instruction count'}
    return counted, None


def _syscalls(name, root, workdir):
    summary = Path(workdir) / f'strace.{name}.txt'
    argv = [shutil.which('strace'), '-c', '-f', '-o', str(summary),
            '--'] + child_argv(name, root)
    code, _out, err = _run(argv)
    if code != 0:
        return None, {'returncode': code, 'stderr': err.strip()[-400:]}
    try:
        text = summary.read_text(encoding='utf-8', errors='replace')
    except OSError as failure:
        return None, {'returncode': code, 'stderr': str(failure)}
    total = _strace_call_total(text)
    if total is None:
        return None, {'returncode': code,
                      'stderr': 'strace wrote no summary to read a total from'}
    return total, None


# `childed`: whether the counter counts a separate process; only then is a
# startup-only baseline worth subtracting.
COUNTERS_BY_NAME = {
    'perf-instructions': (_perf, True),
    'valgrind-callgrind': (_callgrind, True),
    'syscalls': (_syscalls, True),
}


def measure(root=ROOT, rounds=ROUNDS_DEFAULT, found=None):
    found = facts() if found is None else found
    names = journey_names()
    shas, failure = shapes(names, root, rounds)
    report = {'rounds': rounds, 'python': sys.version, 'shas': shas or {},
              'toolchain': toolchain(found),
              'selected_counter': _selected(found),
              'excluded_threads': {
                  name: list(journey_threads.excluded_for(name))
                  for name in names},
              'shape_failure': failure, 'counters': {}}
    if failure is not None:
        return report
    with tempfile.TemporaryDirectory(prefix='journeybudget_') as workdir:
        for counter in COUNTERS:
            run, childed = COUNTERS_BY_NAME[counter]
            if not _usable(counter, found):
                report['counters'][counter] = {
                    'available': False,
                    'why': 'the probe did not find this counter usable here'}
                continue
            # No bridge to drop, so the startup child keeps its whole profile.
            startup, why = run(STARTUP_NAME, root, workdir)
            if why is None:
                startup, why = kept_for(startup, STARTUP_NAME)
            bridge = None
            if why is None:
                bridge, why = run(BRIDGE_NAME, root, workdir)
            baselines = {}
            if why is None:
                for name in names:
                    baselines[name], why = kept_for(bridge, name)
                    if why is not None:
                        break
            rows = {}
            # Each round is kept as the pair both row sets read, but only when
            # a run will emit rows.
            samples = {} if journey_function_rows.retaining() else None
            if why is None:
                for name in names:
                    counted = []
                    taken = []
                    for _round in range(rounds):
                        measured, why = run(name, root, workdir)
                        if why is None:
                            taken.append((measured,
                                          journey_function_rows.read(
                                              workdir,
                                              f'callgrind.{name}')))
                            value, why = kept_for(measured, name)
                        if why is not None:
                            break
                        counted.append(value)
                    if why is not None:
                        break
                    rows[name] = counted
                    if samples is not None:
                        samples[name] = taken
            refusals = {}
            if why is None:
                verdicts = {}
                for name in names:
                    # A journey that will not separate from the shared
                    # background refuses its own count, not the whole counter.
                    verdict, row_why = _row(
                        name, rows[name],
                        baselines[name] if childed else 0)
                    if row_why is not None:
                        # Absent from `verdicts`, not null: `counts_of` reads
                        # every entry's `median`.
                        refusals[name] = row_why
                        continue
                    verdicts[name] = verdict
            if why is not None:
                report['counters'][counter] = {
                    'available': False, 'why': why}
                continue
            entry = {
                'available': True,
                'gated': counter in GATE_CANDIDATES,
                'startup_only': startup if childed else None,
                # Per journey, because the exclusion list the baseline is read
                # through is the journey's own.
                'bridge_only': baselines if childed else None,
                'journeys': verdicts,
                # Per journey, so a check can tell one it cannot measure from
                # one the counter never counted.
                'refused': refusals}
            # Each key is absent where its row set's switch is off.
            journey_function_rows.wire(entry, bridge, samples)
            report['counters'][counter] = entry
    return report


def counts_of(report, counter):
    entry = report['counters'].get(counter) or {}
    journeys = entry.get('journeys') or {}
    return {name: row.get('median') for name, row in journeys.items()}


def write_summary(lines):
    path = os.environ.get('GITHUB_STEP_SUMMARY')
    if not path or not lines:
        return
    with open(path, 'a', encoding='utf-8') as handle:
        handle.write('\n'.join(lines) + '\n')
