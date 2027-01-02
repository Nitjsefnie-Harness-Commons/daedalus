#!/usr/bin/env python3
"""scripts/gen_gitignore.py: the deny-by-default ignore file, guarded by its
postcondition."""
import contextlib
import io
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _repo import ROOT  # noqa: E402


def _generated(tmp, intercept, name='repo'):
    # None from `intercept` runs Git itself.
    repo = Path(tmp) / name
    repo.mkdir()
    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
    (repo / 'tracked.txt').write_text('published\n', encoding='utf-8')
    subprocess.run(
        ['git', '-C', str(repo), 'add', '-f', 'tracked.txt'], check=True)
    generator = _util.load(
        ROOT / 'scripts' / 'gen_gitignore.py', f'gen_gitignore_{name}')
    real_run = generator.subprocess.run

    def run(args, **kwargs):
        answer = intercept(repo, args, kwargs)
        return real_run(args, **kwargs) if answer is None else answer

    error = io.StringIO()
    with patch.object(generator.subprocess, 'run', run), \
            contextlib.redirect_stderr(error):
        return generator.main(repo), error.getvalue()


def test_gitignore_postcondition_detects_an_ignored_tracked_file(tmp):
    def mutate_before_postcondition(repo, args, _kwargs):
        if 'check-ignore' in args:
            (repo / '.gitignore').write_text('*\n', encoding='utf-8')

    baseline, _ = _generated(tmp, lambda *_call: None, 'baseline')
    assert baseline == 0, (
        'the postcondition rejected the generated tracked-file allow rule')
    result, _ = _generated(tmp, mutate_before_postcondition)
    assert result == 1, (
        'the postcondition accepted a tracked file ignored by the mutation')


def test_gitignore_postcondition_rejects_a_check_it_cannot_read(tmp):
    for status, stderr, told in (
            (128, 'fatal: injected check failure',
             'fatal: injected check failure'),
            (0, '', 'reported matches without naming paths')):
        def answer_check(_repo, args, _kwargs, status=status, stderr=stderr):
            if 'check-ignore' in args:
                return subprocess.CompletedProcess(
                    args, status, stdout='', stderr=stderr)
            return None

        result, error = _generated(tmp, answer_check, f'check-{status}')
        assert result == 1, (status, 'was reported as release-safe')
        assert told in error, (status, 'was hidden from the operator', error)


def _timeout(args, kwargs: dict):
    return subprocess.TimeoutExpired(args, kwargs.get('timeout'))


def test_gitignore_reports_launch_failures_from_both_git_calls(tmp):
    # A Windows code page decodes any byte.
    for name, failure in (
            ('launch', lambda *_call: FileNotFoundError('injected')),
            ('timeout', _timeout),
            ('decoding', lambda *_call: UnicodeDecodeError(
                'utf-8', b'\xff', 0, 1, 'invalid start byte'))):
        for command in ('ls-files', 'check-ignore'):
            def fail(_repo, args, kwargs, failure=failure, command=command):
                if command in args:
                    raise failure(args, kwargs)

            result, error = _generated(tmp, fail, f'{name}-{command}')
            assert result == 1, (name, command)
            assert f'git {command} failed' in error, (command, error)


def test_gitignore_bounds_both_git_calls(tmp):
    timeouts = []
    result, _ = _generated(tmp, lambda _repo, _args, kwargs: timeouts.append(
        kwargs.get('timeout')))
    assert result == 0, result
    assert len(timeouts) == 2, timeouts
    assert all(isinstance(item, (int, float)) and item > 0
               for item in timeouts), timeouts


def test_gitignore_names_a_tracked_path_containing_a_space(tmp):
    # `git ls-files` without `-z` splits on whitespace; the postcondition then
    # checked fragments and passed while the real file stayed ignored.
    repo = Path(tmp) / 'repo'
    repo.mkdir()
    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
    (repo / 'plain.txt').write_text('published\n', encoding='utf-8')
    (repo / 'has space.txt').write_text('published\n', encoding='utf-8')
    subprocess.run(
        ['git', '-C', str(repo), 'add', '-f', 'plain.txt', 'has space.txt'],
        check=True)

    generator = _util.load(
        ROOT / 'scripts' / 'gen_gitignore.py', 'gen_gitignore_space')
    result = generator.main(repo)
    assert result == 0, 'the generator rejected its own space-named allow rule'
    rules = (repo / '.gitignore').read_text(encoding='utf-8').splitlines()
    assert '!/has space.txt' in rules, rules
    ignored = subprocess.run(
        ['git', '-C', str(repo), 'check-ignore', '--no-index', '--',
         'has space.txt'],
        capture_output=True, check=False)
    assert ignored.returncode != 0, (
        'the generated .gitignore still ignores the tracked space-named file')


def test_gitignore_survives_an_undecodable_byte_in_the_repo_path(tmp):
    # argv arrives via surrogateescape, so byte 0xff prints as U+DCFF; under
    # strict encoding no diagnostic may raise UnicodeEncodeError. A subprocess,
    # because the encoding must be set before the interpreter starts.
    _util.require_undecodable_names(tmp)
    repo = os.fsencode(tmp) + b'/\xffrepo'
    os.mkdir(repo)
    subprocess.run(['git', '-C', repo, 'init', '-q'], check=True)
    with open(repo + b'/tracked.txt', 'wb') as handle:
        handle.write(b'published\n')
    subprocess.run(['git', '-C', repo, 'add', '-f', 'tracked.txt'],
                   check=True)

    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8:strict'}
    script = str(ROOT / 'scripts' / 'gen_gitignore.py')
    ok = subprocess.run([sys.executable, script, os.fsdecode(repo)],
                        capture_output=True, text=True, env=env, check=False)
    assert ok.returncode == 0, (ok.returncode, ok.stdout, ok.stderr)

    not_a_repo = os.fsencode(tmp) + b'/\xffplain'
    os.mkdir(not_a_repo)
    fail = subprocess.run(
        [sys.executable, script, os.fsdecode(not_a_repo)],
        capture_output=True, text=True, env=env, check=False)
    assert fail.returncode == 1, (fail.returncode, fail.stdout, fail.stderr)
    assert 'UnicodeEncodeError' not in fail.stderr, fail.stderr
    assert 'FAIL' in fail.stderr, fail.stderr


def test_gitignore_log_safe_never_raises_and_stays_useful(tmp):
    # The standalone script runs without the repository root on its import
    # path, so it keeps a copy of _log_safe; this holds the copy to the shared
    # table.
    del tmp
    generator = _util.load(
        ROOT / 'scripts' / 'gen_gitignore.py', 'gen_gitignore_log_safe')

    for value, expected in _util.log_safe_cases():
        assert generator._log_safe(value) == expected, (
            f'_log_safe({type(value).__name__}) disagrees')
    assert generator._log_safe('plain ascii') == 'plain ascii'
    assert generator._log_safe('héllo — 世界') == 'héllo — 世界'


def test_the_shared_log_safe_contract_table_is_complete(tmp):
    # Every consumer loops over the table, so a truncated one leaves all of
    # them green. Checked by class (through, escaped, fallback), not by count;
    # the fallback rows are named because a row dropped there is invisible to a
    # count.
    del tmp
    fallback = '<unprintable value>'
    buckets = {'through': [], 'escaped': [], 'fallback': []}
    for value, expected in _util.log_safe_cases():
        name = type(value).__name__
        # Classify by the expected text: calling str(value) is what the table
        # makes survivable.
        if expected == fallback:
            key = 'fallback'
        elif '\\' in expected:
            key = 'escaped'
        else:
            key = 'through'
        buckets[key].append(name)
    assert all(buckets.values()), (
        f'a class the table declares has no row left in it: {buckets}')
    assert buckets['fallback'] == [
        'int', 'BrokenStr', 'EvilStr', 'HostileChain', 'EvilRepr'], buckets


def test_gitignore_generator_reports_usage_with_no_arguments(tmp):
    del tmp
    result = subprocess.run(
        [sys.executable, str(ROOT / 'scripts' / 'gen_gitignore.py')],
        capture_output=True, text=True, timeout=60)
    assert result.returncode == 2, (
        result.returncode, result.stdout, result.stderr)
    assert 'ValueError' not in result.stderr, result.stderr
    assert 'usage' in result.stderr.lower(), result.stderr


def test_gitignore_help_flag_prints_usage_and_exits_zero(tmp):
    # git's own failure is usage-shaped, so "says usage" alone would pass
    # against it.
    del tmp
    for flag in ('--help', '-h'):
        result = subprocess.run(
            [sys.executable, str(ROOT / 'scripts' / 'gen_gitignore.py'),
             flag],
            capture_output=True, text=True, timeout=60)
        said = result.stdout + result.stderr
        assert result.returncode == 0, (
            flag, result.returncode, result.stdout, result.stderr)
        assert 'usage' in result.stdout.lower(), (flag, result.stdout)
        assert 'FAIL' not in said, (flag, said)
        assert 'git ls-files' not in said, (flag, said)


# A literal, not read back from the generator. Two files share the root block
# so a derivation that stopped sorting would show.
_LITERAL_TAIL = (
    '\n'
    '\n'
    '# ─── root ───\n'
    '!/a.py\n'
    '!/b.py\n'
    '\n'
    '# ─── d ───\n'
    '!/d/\n'
    '!/d/e.py\n'
)


def test_the_derivation_renders_the_literal_block_layout(tmp):
    # Everything else compares the generator against itself; this alone fails
    # when the derivation is wrong.
    del tmp
    generator = _util.load(
        ROOT / 'scripts' / 'gen_gitignore.py', 'gen_gitignore_literal')
    text = generator.derive(['b.py', 'd/e.py', 'a.py'])
    assert text.endswith(_LITERAL_TAIL), repr(text[-160:])
    assert generator.derive(['a.py', 'b.py']) == generator.derive(
        ['b.py', 'a.py']), 'the derivation kept the order it was handed'


def test_the_derivation_always_carries_the_deny_rule(tmp):
    # `main` and the committed-file control share the HEAD constant, so one
    # that lost its `*` would agree everywhere on a file denying nothing; the
    # check-ignore postcondition cannot see it either (nothing ignored, so
    # `ok`).
    del tmp
    generator = _util.load(
        ROOT / 'scripts' / 'gen_gitignore.py', 'gen_gitignore_deny')
    for tracked in (['a.py'], ['d/e.py', 'a.py'], []):
        rendered = generator.derive(tracked)
        assert '\n*\n' in rendered, repr(rendered[-40:])
        assert rendered.count('\n*\n') == 1, repr(rendered[-40:])
    # A file opening with a bare `*` must not pass.
    assert generator.derive(['a.py']).split('\n')[0] != '*'


def test_the_derivation_launches_nothing_and_ignores_its_input_order(tmp):
    generator = _util.load(
        ROOT / 'scripts' / 'gen_gitignore.py', 'gen_gitignore_pure')
    launched = []

    def refuse(*args, **kwargs):
        launched.append(args)
        raise AssertionError('the derivation launched a process')

    real_run = generator.subprocess.run
    generator.subprocess.run = refuse
    try:
        from_list = generator.derive(['b.py', 'a.py'])
        from_tuple = generator.derive(('b.py', 'a.py'))
        from_set = generator.derive({'b.py', 'a.py'})
    finally:
        generator.subprocess.run = real_run
    assert not launched, launched
    assert from_list == from_tuple == from_set, (
        'the derivation depends on the order or the type it was handed')


def test_main_writes_exactly_what_the_shared_derivation_returns(tmp):
    repo = Path(tmp) / 'repo'
    repo.mkdir()
    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
    (repo / 'tracked.txt').write_text('published\n', encoding='utf-8')
    subprocess.run(
        ['git', '-C', str(repo), 'add', '-f', 'tracked.txt'], check=True)

    generator = _util.load(
        ROOT / 'scripts' / 'gen_gitignore.py', 'gen_gitignore_shared')
    real_derive = getattr(generator, 'derive')
    handed = []
    # Must name the tracked path or main's postcondition refuses the run; the
    # second allow line is a marker the real rendering never produces.
    stub_text = '*\n!/tracked.txt\n!/stub-marker.txt\n'

    def named_only(paths):
        handed.append(sorted(paths))
        return stub_text

    setattr(generator, 'derive', named_only)
    try:
        result = generator.main(repo)
    finally:
        setattr(generator, 'derive', real_derive)

    assert result == 0, result
    assert handed == [['tracked.txt']], handed
    assert (repo / '.gitignore').read_text(encoding='utf-8') == stub_text, (
        'main wrote a file the derivation did not')
