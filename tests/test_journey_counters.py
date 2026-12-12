#!/usr/bin/env python3
"""Contracts for how a journey is counted."""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _journey_contract  # noqa: E402
from _journey_contract import (  # noqa: E402
    ROOT,
    boundary_set, counter_facts,
    journeys, launch_refusal, planting,
)


def test_the_probe_decides_which_counter_by_measurement(tmp):
    del tmp
    counters = _journey_contract.counters()
    blind = {'perf_path': '/usr/bin/perf', 'perf_stat': {'counts': False},
             'valgrind_path': '/usr/bin/valgrind', 'strace_path': None,
             'strace_usable': False}
    assert counters._selected(blind) == 'valgrind-callgrind'
    blind['valgrind_path'] = None
    assert counters._selected(blind) is None
    blind['strace_path'] = '/usr/bin/strace'
    blind['strace_usable'] = True
    assert counters._usable('syscalls', blind) is True
    blind['strace_usable'] = False
    assert counters._usable('syscalls', blind) is False
    assert counters._usable('no-such-counter', blind) is False
    assert counters._usable('perf-instructions', blind) is False
    blind['perf_stat'] = {'counts': True}
    assert counters._selected(blind) == 'perf-instructions'


def test_the_identity_is_what_the_runner_reports_about_itself(tmp):
    del tmp
    counters = _journey_contract.counters()
    found = {'python': '3.13.0 (main)', 'valgrind_version': 'valgrind-3.22',
             'perf_event_paranoid': 4, 'perf_path': None, 'perf_stat': None,
             'valgrind_path': None, 'strace_path': None,
             'strace_usable': False}
    saved = {name: os.environ.get(name)
             for name in ('ImageOS', 'ImageVersion')}
    try:
        for name in saved:
            os.environ.pop(name, None)
        assert counters._runner_image() is None
        os.environ['ImageOS'] = 'ubuntu24'
        os.environ['ImageVersion'] = '20260920.314.1'
        assert counters._runner_image() == 'ubuntu24 20260920.314.1'
        assert counters.toolchain(found)['runner_image'] == (
            'ubuntu24 20260920.314.1')
        assert counters.toolchain(found)['python'] == '3.13.0 (main)'
    finally:
        for name, value in saved.items():
            os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value
    assert isinstance(counters._paranoid(), (int, type(None)))


def test_a_journey_record_is_read_behind_its_marker(tmp):
    del tmp
    counters = _journey_contract.counters()
    # The bridge's output shares the stream, so the record is searched for.
    record = 'noise\n' + counters.MARKER + '{"journey": "x", "sha256": "y"}\n'
    assert counters.journey_record(record) == {'journey': 'x', 'sha256': 'y'}
    assert counters.journey_record('the bridge said something\n') is None
    assert counters.journey_record('') is None
    assert counters.child_argv('mcp-exec', '/r')[0] == sys.executable


def test_the_measurement_carries_the_median_the_check_compares(tmp):
    del tmp
    counters = _journey_contract.counters()
    names = journeys().NAMES
    seen = []

    def answering(name, root, workdir):
        del root, workdir
        seen.append(name)
        # Rising, because a constant nets every journey a negative residual,
        # which is its own refusal.
        return 1000 * len(seen), None

    # `syscalls`: a counter the probe would not use is reported unavailable
    # without being run.
    with planting(counters,
                  shapes=lambda names, root, rounds: (
                      {name: ['shape-' + name] for name in names}, None),
                  COUNTERS=('syscalls',),
                  COUNTERS_BY_NAME={'syscalls': (answering, True)}):
        report = counters.measure(root=ROOT, rounds=2,
                                  found=counter_facts())
    assert seen[0] == 'startup-only', seen
    assert seen.count('startup-only') == 1, seen
    # The bridge baseline is a constant, so it runs once per counter.
    assert seen[1] == 'bridge-only', seen
    assert seen.count('bridge-only') == 1, seen
    assert len(seen) == 2 + 2 * len(names), seen
    assert report['shape_failure'] is None
    assert report['shas'] == {name: ['shape-' + name] for name in names}
    counts = counters.counts_of(report, 'syscalls')
    # An even number of rounds has a median halfway between two.
    assert all(isinstance(value, (int, float)) and value > 0
               for value in counts.values()), counts
    row = report['counters']['syscalls']['journeys'][names[0]]
    assert row['spread'] == row['max'] - row['min'], row
    # Only the net count is the budget; the raw total carries the child's fixed
    # background.
    counter = report['counters']['syscalls']
    startup = counter['startup_only']
    bridge = counter['bridge_only'][names[0]]
    assert len(row['raw']) == 2, row
    # `startup` is not subtracted: the bridge-only child has already paid it.
    assert row['net'] == [value - bridge for value in row['raw']], row
    assert startup > 0, counter
    assert row['min'] == min(row['net']) and row['max'] == max(row['net'])
    assert report['excluded_threads']['mcp-exec'] == ['front-end-import']
    assert report['excluded_threads']['dashboard-fanout'] == [
        'front-end-import', 'uvicorn-serve']


def test_a_journey_that_prints_no_record_stops_the_measurement(tmp):
    del tmp
    counters = _journey_contract.counters()
    with planting(counters,
                  shapes=lambda names, root, rounds: (
                      None, 'the dashboard-fanout journey printed no record '
                      '(returncode 1): boom')):
        report = counters.measure(root=ROOT, rounds=1,
                                  found=counter_facts())
    assert 'printed no record' in report['shape_failure']
    assert report['counters'] == {}


def test_the_step_summary_is_written_only_where_there_is_one_to_write(tmp):
    counters = _journey_contract.counters()
    saved = os.environ.get('GITHUB_STEP_SUMMARY')
    try:
        os.environ.pop('GITHUB_STEP_SUMMARY', None)
        counters.write_summary(['nothing to write'])
        target = Path(tmp) / 'summary.md'
        os.environ['GITHUB_STEP_SUMMARY'] = str(target)
        counters.write_summary(['a line', 'another'])
        counters.write_summary([])
        assert target.read_text(encoding='utf-8') == 'a line\nanother\n'
    finally:
        os.environ.pop('GITHUB_STEP_SUMMARY', None)
        if saved is not None:
            os.environ['GITHUB_STEP_SUMMARY'] = saved


def test_a_counter_that_stops_mid_measurement_stops_the_measurement(tmp):
    del tmp
    # Rows already produced must not be reported: a partial set of counts
    # cannot be compared by a gate.
    counters = _journey_contract.counters()
    names = journeys().NAMES
    answered = []

    def flaky(name, root, workdir):
        del root, workdir
        answered.append(name)
        if len(answered) > 1 + len(names):
            return None, 'this runner stopped counting'
        return 1000, None

    with planting(counters,
                  shapes=lambda names, root, rounds: (
                      {name: ['s'] for name in names}, None),
                  COUNTERS=('syscalls',),
                  COUNTERS_BY_NAME={'syscalls': (flaky, True)}):
        report = counters.measure(root=ROOT, rounds=2,
                                  found=counter_facts())
    row = report['counters']['syscalls']
    assert row['available'] is False, row
    assert 'stopped counting' in row['why'], row
    assert 'journeys' not in row, row

    counters = _journey_contract.counters()
    with planting(counters,
                  shapes=lambda names, root, rounds: (
                      {name: ['s'] for name in names}, None),
                  COUNTERS=('syscalls',),
                  COUNTERS_BY_NAME={
                      'syscalls': (lambda name, root, workdir: (
                          None, 'this runner will not count this'), True)}):
        report = counters.measure(root=ROOT, rounds=1,
                                  found=counter_facts())
    row = report['counters']['syscalls']
    assert row['available'] is False, row
    assert 'will not count' in row['why'], row


def test_a_counter_that_will_not_start_is_reported_before_it_is_run(tmp):
    del tmp
    counters = _journey_contract.counters()
    names = journeys().NAMES
    ran = []

    def answering(name, root, workdir):
        del root, workdir
        ran.append(name)
        # Rising, because a constant nets every journey a negative residual,
        # which is its own refusal.
        return 1000 * len(ran), None

    found = counter_facts()
    found['valgrind_path'] = None
    with planting(counters,
                  shapes=lambda names, root, rounds: (
                      {name: ['s'] for name in names}, None),
                  COUNTERS=('syscalls', 'valgrind-callgrind'),
                  COUNTERS_BY_NAME={
                      'syscalls': (answering, True),
                      'valgrind-callgrind': (answering, True)}):
        report = counters.measure(root=ROOT, rounds=1, found=found)
    assert ran and set(ran) <= {'startup-only', 'bridge-only', *names}, ran
    row = report['counters']['valgrind-callgrind']
    assert row == {
        'available': False,
        'why': 'the probe did not find this counter usable here'}, row
    assert report['counters']['syscalls']['available'] is True


def test_perf_counts_are_read_from_both_of_the_shapes_it_prints(tmp):
    del tmp
    # perf exits 0 whether or not it counted, so its text is the only evidence.
    counters = _journey_contract.counters()
    machine = '1234567000123,,instructions:u,1000000,100.00,\n'
    assert counters._perf_instruction_count(machine) == 1234567000123
    text = '  1,234,567,000      instructions:u      99.99      '
    assert counters._perf_instruction_count(text) == 1234567000
    assert counters._perf_instruction_count('not permitted\n') is None
    assert counters._perf_instruction_count('') is None


def test_a_perf_run_that_printed_no_count_says_so(tmp):
    # perf exits 0 whether or not it counted. A None count with no reason would
    # reach `_row` and raise `TypeError` on `None - None`.
    counters = _journey_contract.counters()
    with planting(counters,
                  _run=lambda argv: (0, '', 'perf: not permitted')):
        value, why = counters._perf('mcp-exec', ROOT, Path(tmp))
    assert value is None, value
    assert why is not None, 'a None with no reason reaches _row and aborts'
    assert why['returncode'] == 0, why
    assert 'perf printed no instruction count' in why['stderr'], why
    (Path(tmp) / 'strace.mcp-exec.txt').write_text(
        'nothing a total can be read from\n', encoding='utf-8')
    with planting(counters, _run=lambda argv: (0, '', '')):
        value, why = counters._syscalls('mcp-exec', ROOT, tmp)
    assert value is None, value
    assert 'no summary to read a total from' in why['stderr'], why


def _toolbox(**present):
    return SimpleNamespace(which=present.get)


def _profile(directory, name, slot, thread, ir, signature=(), pid=4242,
             cmd=None):
    return _journey_contract.callgrind_profile(
        directory, name, slot, thread, ir, signature, pid=pid, cmd=cmd)


def test_every_measured_child_runs_with_the_two_settings_a_count_depends_on(
        tmp):
    del tmp
    # Hash randomisation and a warm `__pycache__` make one side of the
    # subtraction differ from the other, so they are set on every traced child.
    # A real child runs here: a planted launcher would prove nothing about what
    # the interpreter reads.
    counters = _journey_contract.counters()
    env = _journey_contract.counters().journey_child_env.MEASURED_ENV
    assert env == {'PYTHONHASHSEED': '0',
                   'PYTHONDONTWRITEBYTECODE': '1'}, env
    program = ('import json, os, sys;'
               ' json.dump({name: os.environ.get(name)'
               ' for name in sys.argv[1:]}, sys.stdout)')
    code, out, err = counters._run(
        [sys.executable, '-c', program, *sorted(env)])
    assert code == 0, err
    seen = json.loads(out)
    assert seen == env, seen
    # Seed 0 must give a fixed hash order, not merely be set.
    seen_order = []
    for _ in range(2):
        code, out, err = counters._run(
            [sys.executable, '-c',
             'import sys; sys.stdout.write(repr(sorted({str(i) for i in'
             ' range(1000)}, key=hash))[:40])'])
        assert code == 0, err
        seen_order.append(out)
    assert seen_order[0] == seen_order[1], seen_order


def test_a_child_that_cannot_start_is_an_answer_not_an_exception(tmp):
    del tmp
    # The refusal is the platform's own (a Windows one names no program), so it
    # is compared with the platform's answer for the same argv.
    counters = _journey_contract.counters()
    code, out, err = counters._run(
        [sys.executable, '-c', 'import sys; sys.stderr.write("e")'])
    assert (code, out, err) == (0, '', 'e'), (code, out, err)
    code, _out, _err = counters._run(
        [sys.executable, '-c', 'raise SystemExit(3)'])
    assert code == 3, ('the returncode every counter refuses on must be '
                       "the child's own, not a normalised zero")
    absent = str(ROOT / 'tests' / 'no-counter-binary-here')
    code, out, err = counters._run([absent])
    assert code is None, code
    assert out == '', out
    assert err == launch_refusal([absent]), (
        'a launch that never happened must report the refusal the platform '
        f'gave it verbatim, not a normalised one: {err!r}')


def test_the_probe_says_what_each_tool_is_and_which_counter_gates(tmp):
    del tmp
    counters = _journey_contract.counters()
    asked = []

    def answering(argv):
        asked.append(list(argv))
        if argv[1] == 'stat':
            return 0, '', '7,,instructions:u,4242,100.00,\n'
        if argv[1] == '--version':
            return 0, 'valgrind-3.24.0\n', ''
        return 0, '', ''

    with planting(counters,
                  shutil=_toolbox(perf='/usr/bin/perf',
                                  valgrind='/usr/bin/valgrind',
                                  strace='/usr/bin/strace'),
                  _run=answering):
        found = counters.facts()
    assert found['perf_path'] == '/usr/bin/perf', found
    assert found['perf_stat'] == {
        'event': 'instructions:u', 'returncode': 0, 'counts': True,
        'stderr': '7,,instructions:u,4242,100.00,'}, found['perf_stat']
    assert found['valgrind_path'] == '/usr/bin/valgrind', found
    assert found['valgrind_version'] == 'valgrind-3.24.0', found
    assert found['strace_path'] == '/usr/bin/strace', found
    assert found['strace_usable'] is True, found
    assert found['python'] == sys.version, found
    assert found['selected'] == 'perf-instructions', found
    assert [argv[1] for argv in asked] == ['stat', '--version', '-c'], asked


def test_a_probe_that_finds_no_tool_gates_on_nothing_and_says_so(tmp):
    del tmp
    counters = _journey_contract.counters()
    asked = []

    def launched(argv):
        asked.append(argv)

    with planting(counters, shutil=_toolbox(), _run=launched):
        found = counters.facts()
    assert asked == [], 'a tool the probe never found was launched anyway'
    assert found['perf_path'] is None, found
    assert found['perf_stat'] is None, found
    assert found['valgrind_path'] is None, found
    assert found['valgrind_version'] is None, found
    assert found['strace_path'] is None, found
    assert found['strace_usable'] is False, found
    assert found['selected'] is None, found
    assert isinstance(found['perf_event_paranoid'], (int, type(None))), found


def test_every_probe_answer_is_read_from_what_the_tool_printed(tmp):
    del tmp
    # perf exits 0 whether or not it counted, so its stderr is what is read.
    counters = _journey_contract.counters()

    def answering(argv):
        if argv[1] == '-c':
            return 1, '', 'strace: -c failed\n'
        return 0, '\n', 'not permitted\n'

    with planting(counters,
                  shutil=_toolbox(perf='/usr/bin/perf',
                                  valgrind='/usr/bin/valgrind',
                                  strace='/usr/bin/strace'),
                  _run=answering):
        found = counters.facts()
    assert found['perf_stat']['returncode'] == 0, found['perf_stat']
    assert found['perf_stat']['counts'] is False, (
        'perf reported no count and the probe still counted with it')
    assert 'not permitted' in found['perf_stat']['stderr'], found['perf_stat']
    assert found['valgrind_version'] is None, (
        'a valgrind that printed no version is no version, not an empty one')
    assert found['strace_usable'] is False, found
    assert found['selected'] == 'valgrind-callgrind', found


def test_the_shape_is_a_plain_run_of_each_journey(tmp):
    del tmp
    counters = _journey_contract.counters()
    names = journeys().NAMES
    shas = {name: name[::-1] * 4 for name in names}
    asked = []

    def answering(argv):
        asked.append(list(argv))
        name = argv[argv.index('--journey') + 1]
        return 0, (f'the bridge said something\n{counters.MARKER}'
                   f'{{"sha256": "{shas[name]}"}}\n'), ''

    with planting(counters, _run=answering):
        seen, failure = counters.shapes(names, ROOT, 2)
    assert failure is None, failure
    assert seen == {name: [shas[name], shas[name]] for name in names}, seen
    assert len(asked) == 2 * len(names), asked
    assert all(Path(argv[1]).name == '_journeys.py' for argv in asked), asked
    assert all(argv[-1] == str(ROOT) for argv in asked), asked
    loud = 'the bridge refused, and said so at length: ' + 'x' * 500
    with planting(counters, _run=lambda argv: (1, '', loud)):
        seen, failure = counters.shapes(names, ROOT, 1)
    assert seen is None, seen
    assert failure == (f'the {names[0]} journey printed no record '
                       f'(returncode 1): {loud[-400:]}'), (
        'a refusal must name the journey and carry the tail of what it '
        f'said: {failure}')


def test_a_callgrind_round_counts_the_last_one_not_the_sum_of_them(tmp):
    # Rounds share a workdir and prefix, so one that did not clear the previous
    # round's files would report a count growing with the round.
    counters = _journey_contract.counters()
    threads = _journey_contract.threads()
    _profile(tmp, 'mcp-exec', 9, 1, 5_000_000)
    asked = []

    def answering(argv):
        asked.append(list(argv))
        _profile(tmp, 'mcp-exec', 0, 1, 9_000)
        # The front end's thread is the BRIDGE's, hence two command lines: the
        # classifier reads the process before the symbol, so an import declared
        # on the harness child would be the journey's own work.
        _profile(tmp, 'mcp-exec', 1, 4, 2_000_000_000,
                 threads.SIGNATURES[threads.IMPORT], pid=4243,
                 cmd=_journey_contract.BRIDGE_CMD)
        return 0, '', ''

    with boundary_set(), planting(
            counters, shutil=_toolbox(valgrind='/usr/bin/valgrind'),
            _run=answering):
        kept, why = counters.kept_for(
            counters._callgrind('mcp-exec', ROOT, tmp)[0], 'mcp-exec')
    assert why is None, why
    assert kept == 9_000, f'the previous round was summed in: {kept}'
    assert asked[0][:2] == ['/usr/bin/valgrind', '--tool=callgrind'], asked
    tail = Path(tmp) / 'callgrind.mcp-exec.%p'
    out_file = next(part for part in asked[0] if '--callgrind-out-file='
                    in part)
    assert out_file == f'--callgrind-out-file={tail}', out_file


def test_a_callgrind_child_that_failed_is_reported_in_its_own_words(tmp):
    counters = _journey_contract.counters()
    loud = 'valgrind could not start, and said so at length: ' + 'y' * 500
    with boundary_set(), planting(
            counters, shutil=_toolbox(valgrind='/usr/bin/valgrind'),
            _run=lambda argv: (255, '', loud)):
        kept, why = counters._callgrind('mcp-exec', ROOT, tmp)
    assert kept is None, kept
    assert why == {'returncode': 255, 'stderr': loud[-400:]}, why


def test_a_profile_the_gate_cannot_read_comes_back_as_a_sentence(tmp):
    # An unreadable profile has no returncode, so it carries a sentence.
    counters = _journey_contract.counters()
    _profile(tmp, 'mcp-exec', 0, 1, 900)
    with boundary_set(), planting(
            counters, shutil=_toolbox(valgrind='/usr/bin/valgrind'),
            _run=lambda argv: (0, '', '')):
        kept, why = counters.kept_for(
            counters._callgrind('mcp-exec', ROOT, tmp)[0], 'mcp-exec')
    assert kept is None, kept
    assert isinstance(why, str), why
    assert "'front-end-import'" in why, (
        'the sentence must name the role the profile has no thread for: '
        f'{why}')


def test_a_perf_run_that_failed_and_one_that_counted_are_told_apart(tmp):
    # `-x,` makes perf's output machine-readable.
    counters = _journey_contract.counters()
    asked = []

    def failed(argv):
        asked.append(list(argv))
        return 255, '', 'perf: no permission'

    def counted(argv):
        asked.append(list(argv))
        return 0, '', '4242,,instructions:u,100.00,\n'

    with planting(counters, shutil=_toolbox(perf='/usr/bin/perf'),
                  _run=failed):
        value, why = counters._perf('mcp-exec', ROOT, Path(tmp))
    assert value is None, value
    assert why == {'returncode': 255, 'stderr': 'perf: no permission'}, why
    assert asked[0][:6] == ['/usr/bin/perf', 'stat', '-e', 'instructions:u',
                            '-x,', '--'], asked
    with planting(counters, shutil=_toolbox(perf='/usr/bin/perf'),
                  _run=counted):
        value, why = counters._perf('mcp-exec', ROOT, Path(tmp))
    assert (value, why) == (4242, None), (value, why)


def test_a_strace_run_that_wrote_no_readable_summary_is_refused(tmp):
    counters = _journey_contract.counters()
    asked = []

    def failed(argv):
        asked.append(list(argv))
        return 1, '', 'strace: cannot start'

    with planting(counters, shutil=_toolbox(strace='/usr/bin/strace'),
                  _run=failed):
        value, why = counters._syscalls('mcp-exec', ROOT, tmp)
    assert value is None, value
    assert why == {'returncode': 1, 'stderr': 'strace: cannot start'}, why
    assert '-o' in asked[0] and '--' in asked[0], asked[0]
    summary = Path(tmp) / 'strace.mcp-exec.txt'
    summary.mkdir()  # unreadable even to root
    with planting(counters, shutil=_toolbox(strace='/usr/bin/strace'),
                  _run=lambda argv: (0, '', '')):
        value, why = counters._syscalls('mcp-exec', ROOT, tmp)
    assert value is None, value
    assert why['returncode'] == 0, why
    assert 'strace.mcp-exec.txt' in why['stderr'], why
    summary.rmdir()
    summary.write_text(
        ' 0.00    0.000000           0        12       0 futex\n'
        ' 0.00    0.000123          61        2       1 poll\n'
        '100.00    0.000123          54        14      1 total\n',
        encoding='utf-8')
    with planting(counters, shutil=_toolbox(strace='/usr/bin/strace'),
                  _run=lambda argv: (0, '', '')):
        value, why = counters._syscalls('mcp-exec', ROOT, tmp)
    assert (value, why) == (14, None), (value, why)
