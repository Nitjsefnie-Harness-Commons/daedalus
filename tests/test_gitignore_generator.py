#!/usr/bin/env python3
"""scripts/gen_gitignore.py: the deny-by-default ignore file, guarded by its
postcondition."""
import contextlib
import io
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _repo import ROOT  # noqa: E402


def test_gitignore_postcondition_detects_an_ignored_tracked_file(tmp):
    repo = Path(tmp) / 'repo'
    repo.mkdir()
    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
    tracked = repo / 'tracked.txt'
    tracked.write_text('published\n', encoding='utf-8')
    subprocess.run(
        ['git', '-C', str(repo), 'add', '-f', 'tracked.txt'], check=True)

    generator = _util.load(
        ROOT / 'scripts' / 'gen_gitignore.py', 'gen_gitignore_mutation')
    baseline = generator.main(repo)
    assert baseline == 0, (
        'the postcondition rejected the generated tracked-file allow rule')
    real_run = generator.subprocess.run

    def mutate_before_postcondition(args, **kwargs):
        if 'check-ignore' in args:
            (repo / '.gitignore').write_text('*\n', encoding='utf-8')
        return real_run(args, **kwargs)

    generator.subprocess.run = mutate_before_postcondition
    try:
        result = generator.main(repo)
    finally:
        generator.subprocess.run = real_run

    assert result == 1, (
        'the postcondition accepted a tracked file ignored by the mutation')


def test_gitignore_postcondition_rejects_a_fatal_check_error(tmp):
    repo = Path(tmp) / 'repo'
    repo.mkdir()
    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
    tracked = repo / 'tracked.txt'
    tracked.write_text('published\n', encoding='utf-8')
    subprocess.run(
        ['git', '-C', str(repo), 'add', '-f', 'tracked.txt'], check=True)

    generator = _util.load(
        ROOT / 'scripts' / 'gen_gitignore.py', 'gen_gitignore_fatal')
    real_run = generator.subprocess.run

    def inject_fatal_check_error(args, **kwargs):
        if 'check-ignore' in args:
            return subprocess.CompletedProcess(
                args, 128, stdout='',
                stderr='fatal: injected check failure')
        return real_run(args, **kwargs)

    generator.subprocess.run = inject_fatal_check_error
    error = io.StringIO()
    try:
        with contextlib.redirect_stderr(error):
            result = generator.main(repo)
    finally:
        generator.subprocess.run = real_run

    assert result != 0, 'a fatal check error was reported as release-safe'
    assert 'fatal: injected check failure' in error.getvalue(), (
        'the fatal check diagnostic was hidden from the operator')


def test_gitignore_rejects_match_status_without_matched_paths(tmp):
    repo = Path(tmp) / 'repo'
    repo.mkdir()
    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
    tracked = repo / 'tracked.txt'
    tracked.write_text('published\n', encoding='utf-8')
    subprocess.run(
        ['git', '-C', str(repo), 'add', '-f', 'tracked.txt'], check=True)

    generator = _util.load(
        ROOT / 'scripts' / 'gen_gitignore.py', 'gen_gitignore_empty_match')
    real_run = generator.subprocess.run

    def inject_empty_match(args, **kwargs):
        if 'check-ignore' in args:
            return subprocess.CompletedProcess(
                args, 0, stdout='', stderr='')
        return real_run(args, **kwargs)

    generator.subprocess.run = inject_empty_match
    error = io.StringIO()
    try:
        with contextlib.redirect_stderr(error):
            result = generator.main(repo)
    finally:
        generator.subprocess.run = real_run

    assert result == 1, 'Git match status without paths was release-safe'
    assert 'reported matches without naming paths' in error.getvalue(), (
        'the inconsistent Git result was hidden from the operator')


def _gitignore_exception_result(tmp, exception_type, failing_command):
    repo = Path(tmp) / f'{exception_type.__name__}-{failing_command}'
    repo.mkdir()
    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
    tracked = repo / 'tracked.txt'
    tracked.write_text('published\n', encoding='utf-8')
    subprocess.run(
        ['git', '-C', str(repo), 'add', '-f', 'tracked.txt'], check=True)

    module_name = f'gen_gitignore_{exception_type.__name__}_{failing_command}'
    generator = _util.load(ROOT / 'scripts' / 'gen_gitignore.py', module_name)
    real_run = generator.subprocess.run

    def inject_exception(args, **kwargs):
        if failing_command in args:
            if exception_type is FileNotFoundError:
                raise FileNotFoundError('injected launch failure')
            raise subprocess.TimeoutExpired(args, kwargs.get('timeout'))
        return real_run(args, **kwargs)

    generator.subprocess.run = inject_exception
    error = io.StringIO()
    result = None
    caught = None
    try:
        with contextlib.redirect_stderr(error):
            result = generator.main(repo)
    except (OSError, subprocess.SubprocessError) as failure:
        caught = failure
    finally:
        generator.subprocess.run = real_run
    return result, caught, error.getvalue()


def test_gitignore_reports_launch_failures_from_both_git_calls(tmp):
    for exception_type in (FileNotFoundError, subprocess.TimeoutExpired,
                           UnicodeDecodeError):
        for command in ('ls-files', 'check-ignore'):
            if exception_type is UnicodeDecodeError:
                result, caught, error = _gitignore_invalid_output_result(
                    tmp, command)
            else:
                result, caught, error = _gitignore_exception_result(
                    tmp, exception_type, command)
            assert caught is None, (command, caught)
            assert result == 1, command
            assert f'git {command} failed' in error, (command, error)


def _gitignore_invalid_output_result(tmp, failing_command):
    repo = Path(tmp) / f'invalid-output-{failing_command}'
    repo.mkdir()
    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
    tracked = repo / 'tracked.txt'
    tracked.write_text('published\n', encoding='utf-8')
    subprocess.run(
        ['git', '-C', str(repo), 'add', '-f', 'tracked.txt'], check=True)

    generator = _util.load(
        ROOT / 'scripts' / 'gen_gitignore.py',
        f'gen_gitignore_invalid_output_{failing_command}')
    real_run = generator.subprocess.run

    def emit_invalid_bytes(args, **kwargs):
        # Raised directly: subprocess decodes with the locale, and a byte
        # undecodable as UTF-8 is an ordinary character under the Windows
        # code page, so a real child would not fail there.
        if failing_command in args:
            raise UnicodeDecodeError(
                'utf-8', b'\xff', 0, 1, 'invalid start byte')
        return real_run(args, **kwargs)

    generator.subprocess.run = emit_invalid_bytes
    error = io.StringIO()
    result = None
    caught = None
    try:
        with contextlib.redirect_stderr(error):
            result = generator.main(repo)
    except UnicodeDecodeError as failure:
        caught = failure
    finally:
        generator.subprocess.run = real_run
    return result, caught, error.getvalue()


def test_gitignore_bounds_both_git_calls(tmp):
    repo = Path(tmp) / 'repo'
    repo.mkdir()
    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
    tracked = repo / 'tracked.txt'
    tracked.write_text('published\n', encoding='utf-8')
    subprocess.run(
        ['git', '-C', str(repo), 'add', '-f', 'tracked.txt'], check=True)

    generator = _util.load(
        ROOT / 'scripts' / 'gen_gitignore.py', 'gen_gitignore_timeouts')
    real_run = generator.subprocess.run
    timeouts = []

    def record_timeout(args, **kwargs):
        timeouts.append(kwargs.get('timeout'))
        return real_run(args, **kwargs)

    generator.subprocess.run = record_timeout
    try:
        result = generator.main(repo)
    finally:
        generator.subprocess.run = real_run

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
