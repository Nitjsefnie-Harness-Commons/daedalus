#!/usr/bin/env python3
"""Control: committed `.gitignore` == derive(sorted(git ls-files))."""
import difflib
import subprocess
import sys
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _repo import ROOT  # noqa: E402

# The comparison is this strict only because the suite runs on every pull
# request into main (required `Aggregate workflow checks`, job `suites`), so a
# branch that adds a tracked file without regenerating is red before it can
# merge. Run post-merge or on the default branch only, the same check turns
# "branch forgot" into "main is red and nobody is looking".
#
# Neither this control nor the generator's `check-ignore` postcondition covers
# the `*` deny rule: with it deleted nothing is ignored, the postcondition
# answers `ok`, and both sides derive from the same `HEAD` constant.
# `test_the_derivation_always_carries_the_deny_rule` in
# `tests/test_gitignore_generator.py` pins it as a literal.
#
# The tracked set is `git ls-files`, which reads the index, as the generator
# does; the other side is the working-tree file, so an uncommitted
# regeneration or hand edit is red.
ARTIFACT = '.gitignore'
REMEDY = 'python3 scripts/gen_gitignore.py .'
PREFIX = '!/'
DIFF_LINES = 24
NAMED_LINES = 5
Verdict = namedtuple('Verdict', 'status detail scope')


class Refusal(Exception):
    """No comparison was possible; the text names the cause."""


def git_read(root, *args):
    return subprocess.run(
        ['git', '-C', str(root), *args], capture_output=True, check=True,
        text=True, errors='surrogateescape').stdout


def paths(text):
    return {path for path in text.split('\0') if path}


def normalise(text):
    # Windows checkouts hand the LF blob back as CRLF; only the named paths
    # matter. A test feeds a string, since no POSIX checkout produces CRLF.
    return text.replace('\r\n', '\n')


def generator():
    # `derive` is the one definition of the text; the control calls it rather
    # than reimplementing it.
    return _util.load(ROOT / 'scripts' / 'gen_gitignore.py',
                      'gen_gitignore_control')


def named_path(line):
    if line.startswith(PREFIX) and not line.endswith('/'):
        return line[len(PREFIX):]
    return None


def counts(tracked):
    # Message text only: no test asserts it, so a constant here would pass.
    return (f'{len(tracked)} tracked path(s) checked, and the derivation '
            'ran over exactly those')


def difference(actual, expected, tracked):
    lines = actual.split('\n')
    unlisted = [p for p in sorted(tracked) if f'{PREFIX}{p}' not in lines]
    named = {named_path(line) for line in lines}
    known = set(tracked)
    ghosts = sorted(p for p in named if p and p not in known)
    body = list(difflib.unified_diff(
        lines, expected.split('\n'), fromfile='committed',
        tofile='derive(git ls-files)', lineterm='', n=1))[2:]
    report = '\n'.join(body[:DIFF_LINES])
    if len(body) > DIFF_LINES:
        report += f'\n... and {len(body) - DIFF_LINES} more diff lines'
    if unlisted:
        report += ('\ntracked but not named: '
                   + ', '.join(unlisted[:NAMED_LINES]))
    if ghosts:
        report += ('\nnamed but not tracked: '
                   + ', '.join(ghosts[:NAMED_LINES]))
    return f'{report}\nrepair: {REMEDY}'


def read_failure(failure):
    detail = getattr(failure, 'stderr', '') or ''
    return (f'a git read failed, so no comparison was made: {failure}'
            + (f'\n{detail.strip()}' if detail.strip() else ''))


def control(root):
    # Resolved first: a temp root is a symlink on macOS and a short name on
    # Windows, and an unresolved join never matches.
    root = Path(root).resolve()
    try:
        return _decide(root)
    except Refusal as refusal:
        return Verdict('refused', str(refusal), frozenset())
    except (OSError, subprocess.SubprocessError) as failure:
        return Verdict('refused', read_failure(failure), frozenset())


def _decide(root):
    tracked = sorted(paths(git_read(root, 'ls-files', '-z')))
    if not tracked:
        raise Refusal(
            'git ls-files returned no tracked path: the tracked set is '
            'unreadable rather than empty, and an empty set would leave '
            'this comparing the committed file against the derivation of '
            'nothing')
    path = Path(root) / ARTIFACT
    summary = counts(tracked)
    if not path.is_file():
        detail = (f'{summary}\nno {ARTIFACT} in the working tree, so '
                  'nothing re-admits the tracked paths\n'
                  f'repair: {REMEDY}')
        return Verdict('red', detail, frozenset(tracked))
    # surrogateescape: a UnicodeDecodeError would escape the entry point,
    # which catches only OSError and SubprocessError.
    actual = normalise(path.read_text(encoding='utf-8',
                                      errors='surrogateescape'))
    expected = generator().derive(tracked)
    if actual == expected:
        return Verdict('green', summary, frozenset(tracked))
    return Verdict('red',
                   f'{summary}\n{difference(actual, expected, tracked)}',
                   frozenset(tracked))
