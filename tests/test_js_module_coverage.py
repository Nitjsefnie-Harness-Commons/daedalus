#!/usr/bin/env python3
"""Contracts for the per-module JavaScript coverage ratchet."""
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _ratchet_fixture import (  # noqa: E402
    _captured_main, _document, _git)
from _repo import ROOT  # noqa: E402

sys.path.insert(0, str(ROOT / 'scripts' / 'ci'))
POLICY_SOURCE = ROOT / 'scripts' / 'ci' / 'js_module_coverage.py'
MEMBER = 'js_coverage_baseline'


def _tracked_javascript():
    listed = subprocess.run(
        ['git', '-C', str(ROOT), 'ls-files', '--', 'extension/*.js',
         'dashboard/*.js'], check=True, capture_output=True, text=True,
        env=_util.child_coverage('scrub')).stdout
    return {rel: (ROOT / rel).read_text(encoding='utf-8')
            for rel in listed.split()}


def _policy():
    return _util.load(POLICY_SOURCE, 'js_module_coverage_contract')


def _thresholds():
    return _util.load(ROOT / 'scripts' / 'ci' / 'thresholds.py',
                      'js_module_thresholds_contract')


def _main(policy, argv):
    # An argparse SystemExit would otherwise end the whole suite run early.
    try:
        return _captured_main(policy, argv)
    except SystemExit as error:
        raise AssertionError(
            f'the policy exited {error.code} instead of answering: '
            f'{argv}') from error


def test_the_seed_names_only_tracked_javascript_that_still_has_code(tmp):
    del tmp
    baseline = _thresholds().js_coverage_baseline(_document())
    sources = _tracked_javascript()
    for rel, count in baseline.items():
        assert rel in sources, rel
        assert count > 0, rel
        assert sources[rel].strip(), rel


def test_absent_family_is_valid_for_live_checks(tmp):
    data = _document()
    data.pop(MEMBER, None)
    with patch.dict(globals(), _document=lambda: data):
        test_the_seed_names_only_tracked_javascript_that_still_has_code(tmp)
        test_every_tracked_module_satisfies_the_per_module_policy(tmp)
    assert _policy().violations({'new.js': 1}, {})['unrecorded'] == {
        'new.js': 1}


def test_unrecorded_carries_its_own_remedy_naming_both_actions(tmp):
    # `unrecorded` has no entry to lower (`tightened()` iterates the record),
    # so its remedy
    # must name the reviewed hand edit, in its own constant apart from
    # `grown`'s.
    del tmp
    policy = _policy()
    assert policy.REMEDY_FOR['unrecorded'] == policy.UNRECORDED_REMEDY
    assert policy.UNRECORDED_REMEDY != policy.UNCOVERED_REMEDY
    assert 'at its measured uncovered count' in policy.UNRECORDED_REMEDY
    assert 'reviewed diff' in policy.UNRECORDED_REMEDY
    assert 'never adds one' in policy.UNRECORDED_REMEDY
    assert 'cover the uncovered lines' in policy.UNRECORDED_REMEDY


def test_tightening_still_cannot_add_the_entry_the_remedy_names(tmp):
    # If tightening could add entries, a run on main would admit whatever
    # coverage was measured that day.
    del tmp
    policy = _policy()
    assert policy.tightened({}, {'new.js': 4}) is None
    assert policy.tightened({'a.js': 2}, {'a.js': 2, 'new.js': 4}) is None


def test_the_counts_merge_every_shard_report_of_the_cell(tmp):
    # No report at all counts nothing, so every record reads as missing and the
    # gate refuses.
    policy = _policy()
    assert policy.tracked_uncovered_counts(Path(tmp) / 'absent') == {}
    _report(Path(tmp) / 'reports' / 'shard-1',
            {'a.js': {1: 1, 2: 0, 3: 0}, 'b.js': {1: 0}})
    _report(Path(tmp) / 'reports' / 'shard-2',
            {'a.js': {1: 0, 2: 3, 3: 0}, 'c.js': {4: 2}})
    assert policy.tracked_uncovered_counts(Path(tmp) / 'reports') == {
        'a.js': 1, 'b.js': 1, 'c.js': 0}


def test_violations_reports_each_kind_and_nothing_on_a_clean_pair(tmp):
    # `ok.js` (covered completely, so it measures 0, with no record) is the
    # only case that fails
    # if the `count > 0` guard leaves the `unrecorded` filter; the real gate
    # would then refuse
    # all fifteen fully covered modules.
    del tmp
    policy = _policy()
    baseline = {'a.js': 2, 'b.js': 1, 'gone.js': 3, 'done.js': 1}
    counts = {'a.js': 3, 'b.js': 1, 'done.js': 0,
              'new.js': 1, 'ok.js': 0}
    found = policy.violations(counts, baseline)
    assert found == {
        'grown': {'a.js': (3, 2)},
        'unrecorded': {'new.js': 1},
        'missing': ['gone.js'],
        'graduated': {'done.js': 0},
    }, found
    clean = policy.violations({'a.js': 2, 'b.js': 0}, {'a.js': 2})
    assert not any(clean.values()), clean
    assert sorted(clean) == ['graduated', 'grown', 'missing', 'unrecorded']


def test_every_tracked_module_satisfies_the_per_module_policy(tmp):
    # A suite run has no coverage report, so counts are read back from the
    # record, with 0 for
    # a file that has none. Over the real thirty-eight files this drives the
    # fifteen fully
    # covered modules through `unrecorded` as zero-count entries, which
    # invented fixtures miss.
    # It says nothing about the record's content: `counts` is the record
    # unioned with the tracked
    # set, so nothing can be `missing` or `grown`, and `_baseline` refuses a
    # zero count, so
    # nothing can be `graduated`. Those still catch mutations of the filters
    # (`>` vs `>=`). A wrong
    # recorded count is only catchable in the tests job, where the reports
    # exist.
    del tmp
    policy = _policy()
    baseline = _thresholds().js_coverage_baseline(_document())
    sources = _tracked_javascript()
    counts = dict.fromkeys(sources, 0) | dict(baseline)
    found = policy.violations(counts, baseline)
    assert not found['missing'], found['missing']
    assert not found['graduated'], found['graduated']
    assert not found['unrecorded'], found['unrecorded']
    assert not found['grown'], found['grown']


def test_tightened_lowers_a_file_that_lost_cover(tmp):
    del tmp
    policy = _policy()
    tightened = policy.tightened({'a.js': 9, 'b.js': 4},
                                 {'a.js': 3, 'b.js': 4})
    assert tightened == {'a.js': 3, 'b.js': 4}
    assert tightened is not None


def test_tightening_preserves_an_entry_for_a_file_it_cannot_measure(tmp):
    del tmp
    policy = _policy()
    assert policy.tightened({'gone.js': 4}, {}) is None


def test_main_refuses_and_names_the_file_and_the_remedy(tmp):
    policy = _policy()
    thresholds = _thresholds()
    target = Path(tmp) / 'thresholds.json'
    data = _document()
    data[MEMBER] = {'tabs.js': 1}
    thresholds.write(target, data)
    setattr(policy, 'tracked_uncovered_counts',
            lambda *a, **kw: {'tabs.js': 9})
    status, stdout, stderr = _main(
        policy, [str(Path(tmp) / 'absent'), '--thresholds', str(target)])
    assert status == 1
    assert stdout == ''
    assert 'tabs.js' in stderr, stderr
    assert '9' in stderr and '1' in stderr, stderr
    assert policy.UNCOVERED_REMEDY in stderr, stderr
    assert 'Traceback' not in stderr


def _tighten(policy, target, counts):
    setattr(policy, 'tracked_uncovered_counts',
            lambda *a, **kw: counts)
    return _main(policy, [str(target.parent / 'absent'), '--tighten',
                          '--thresholds', str(target)])


def test_main_tighten_writes_what_it_measured_and_says_so(tmp):
    # Writes a temporary document, never the repository's
    # `.github/ci-thresholds.json`.
    policy, thresholds = _policy(), _thresholds()
    target = Path(tmp) / 'thresholds.json'
    data = _document()
    data[MEMBER] = {'tabs.js': 9, 'done.js': 4}
    thresholds.write(target, data)
    status, stdout, stderr = _tighten(
        policy, target, {'tabs.js': 3, 'done.js': 0})
    assert status == 0, (stdout, stderr)
    assert stdout == 'tightened the per-module coverage baseline\n', stdout
    assert stderr == '', stderr
    assert thresholds.load(target)[MEMBER] == {'tabs.js': 3}, stderr


def test_main_tighten_says_nothing_was_lowered_and_writes_nothing(tmp):
    # Bytes, not the parsed document: an identical rewrite would still move the
    # mtime.
    policy, thresholds = _policy(), _thresholds()
    target = Path(tmp) / 'thresholds.json'
    data = _document()
    data[MEMBER] = {'tabs.js': 9}
    thresholds.write(target, data)
    before = target.read_bytes()
    status, stdout, stderr = _tighten(policy, target, {'tabs.js': 9})
    assert status == 0, (stdout, stderr)
    assert stdout == 'no file lost an uncovered line\n', stdout
    assert stderr == '', stderr
    assert target.read_bytes() == before


def test_main_reports_a_thresholds_document_it_could_not_read(tmp):
    # `repr()` because an `OSError` spells its filename escaped: on Windows
    # backslashes double.
    policy = _policy()
    absent = Path(tmp) / 'no-such-thresholds.json'
    status, stdout, stderr = _main(
        policy, [str(Path(tmp) / 'absent'), '--thresholds', str(absent)])
    assert status == 1
    assert stdout == '', stdout
    assert repr(str(absent)) in stderr, stderr
    assert 'cannot read thresholds' in stderr, stderr
    assert 'Traceback' not in stderr, stderr


def _js_repo(tmp, name, sources, baseline):
    thresholds = _thresholds()
    repo = Path(tmp) / name
    repo.mkdir()
    _git(repo, 'init', '-q')
    _git(repo, 'config', 'user.email', 'tests@example.invalid')
    _git(repo, 'config', 'user.name', 'Tests')
    (repo / 'scripts' / 'ci').mkdir(parents=True)
    for rel in ('thresholds.py', 'thresholds_removed.py',
                'js_module_coverage.py'):
        shutil.copy2(ROOT / 'scripts' / 'ci' / rel,
                     repo / 'scripts' / 'ci' / rel)
    for rel, text in sources.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    (repo / '.github').mkdir()
    data = _document()
    data[MEMBER] = baseline
    target = repo / '.github' / 'ci-thresholds.json'
    thresholds.write(target, data)
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-qm', 'fixture')
    return repo, target


def _report(directory, files):
    directory.mkdir(parents=True, exist_ok=True)
    classes = ''.join(
        f'<class filename="{rel}"><lines>'
        + ''.join(f'<line number="{number}" hits="{count}"/>'
                  for number, count in sorted(hits.items()))
        + '</lines></class>'
        for rel, hits in files.items())
    (directory / 'coverage-javascript.xml').write_text(
        '<coverage><sources><source>.</source></sources><packages>'
        f'<package><classes>{classes}</classes></package>'
        '</packages></coverage>', encoding='utf-8')


def _run_tighten(target, repo):
    return subprocess.run(
        [sys.executable,
         str(repo / 'scripts' / 'ci' / 'js_module_coverage.py'),
         str(repo / 'coverage'), '--tighten', '--root', str(repo),
         '--thresholds', str(target)],
        cwd=str(repo), env=_util.child_coverage('scrub'),
        capture_output=True, text=True, timeout=120)


_SOURCE = 'const value = 1;\nconsole.log(value);\n'


def test_cli_tighten_writes_a_lower_number_and_keeps_the_calibration(tmp):
    thresholds = _thresholds()
    repo, target = _js_repo(
        tmp, 'tighten', {'extension/fixture.js': _SOURCE},
        {'extension/fixture.js': 2})
    _report(repo / 'coverage', {'extension/fixture.js': {1: 1, 2: 0}})
    before = thresholds.load(target)
    result = _run_tighten(target, repo)
    assert result.returncode == 0, (result.stdout, result.stderr)
    after = thresholds.load(target)
    assert after[MEMBER] == {'extension/fixture.js': 1}, after[MEMBER]
    assert after['coverage'] == before['coverage']


def test_cli_tighten_never_writes_a_number_above_the_record(tmp):
    thresholds = _thresholds()
    repo, target = _js_repo(
        tmp, 'no-raise', {'extension/fixture.js': _SOURCE},
        {'extension/fixture.js': 1})
    _report(repo / 'coverage', {})
    before = target.read_bytes()
    result = _run_tighten(target, repo)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert result.stdout == 'no file lost an uncovered line\n', result.stdout
    assert target.read_bytes() == before
    assert thresholds.load(target)[MEMBER] == {'extension/fixture.js': 1}
