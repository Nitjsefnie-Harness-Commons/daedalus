#!/usr/bin/env python3
"""Rewrite .gitignore as deny-by-default, naming every tracked file."""
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

GIT_TIMEOUT = 30


def _log_safe(value):
    """Render a value safe to print: backslashreplace escapes surrogateescape
    bytes."""
    # Kept identical to daedalus_bridge.log_safe.log_safe; this script runs
    # without the repo root on its import path.
    # Every step is guarded: str(), encode() and decode() can raise on hostile
    # values, and the fallback never interpolates the failed object.
    # except Exception is deliberate: KeyboardInterrupt and SystemExit
    # propagate.
    try:
        rendered = (str(value).encode('utf-8', 'backslashreplace')
                    .decode('utf-8'))
    except Exception:
        return '<unprintable value>'
    # Exact type, not isinstance: a str subclass could carry a hostile
    # __format__.
    if type(rendered) is not str:  # pylint: disable=unidiomatic-typecheck
        return '<unprintable value>'
    return rendered


HEAD = ("""# Deny by default; nothing is tracked unless a rule below names it.
#
# The usual shape of this file is the opposite -- list the junk, let everything
# else through -- and that shape has two failures this one does not. A new kind
# of file matches no rule and is one reflexive `git add` from the history. And
# the deny list is itself published: every path it names announces that such a
# file exists in the working tree, so naming a private file in order to exclude
# it still tells the reader that file exists.
#
# Inverted, a file nobody named does not get committed, and this file describes
# only what ships.
#
# The keep list names FILES, not extensions. This repository keeps its two
# Markdown documents at the root; a `!/**/*.md` rule would also re-admit any
# note dropped into a different directory. Naming files individually """
        """has no gap.
#
# Git will not look inside a directory it has ignored, so each directory below
# is re-opened before its files are named back.
#
# Regenerate after adding files:
#   python3 <this script's path> <repo>
#
# Forgetting to regenerate means the new file is simply not tracked, which
# `git status` shows as nothing to commit -- check that what you added appears
# in the commit.

*
""")


def _git_failure(repo, command, failure):
    print(f'{_log_safe(repo)}: FAIL — git {command} failed:\n'
          f'{_log_safe(failure)}', file=sys.stderr)
    return 1


def _check_ignore(root, tracked):
    """Run `git check-ignore` over the tracked paths, or return the failure."""
    try:
        return subprocess.run(
            ['git', '-C', str(root), 'check-ignore', '-z', '--no-index',
             '--stdin'],
            input='\0'.join(tracked), capture_output=True, text=True,
            timeout=GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError,
            UnicodeDecodeError) as failure:
        return failure


def derive(tracked):
    """The ignore-file text for exactly the tracked paths handed in."""
    # Pure: no process, file or clock. Main and tests/_gitignore_control.py
    # both call it, so the rendering has one copy.
    # The `*` deny rule is part of this output, so the control can check it
    # independently.
    by_dir = defaultdict(list)
    for path in sorted(tracked):
        by_dir[path.rsplit('/', 1)[0] if '/' in path else ''].append(path)

    out = [HEAD]
    for directory in sorted(by_dir):
        out.append('')
        out.append(f'# ─── {directory or "root"} ───')
        if directory:
            parts = directory.split('/')
            for depth in range(1, len(parts) + 1):
                out.append('!/' + '/'.join(parts[:depth]) + '/')
        out += [f'!/{path}' for path in by_dir[directory]]
    return '\n'.join(out) + '\n'


# A new file is denied until named: `git add -f <path>`, then rerun this
# script.
def main(repo):
    root = Path(repo)
    shown = _log_safe(repo)
    try:
        listed = subprocess.run(
            ['git', '-C', str(root), 'ls-files', '-z'], capture_output=True,
            text=True, check=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError,
            UnicodeDecodeError) as failure:
        return _git_failure(repo, 'ls-files', failure)
    # -z + NUL split: otherwise a path containing a space becomes two
    # fragments, and the real file stays ignored while the check passes.
    tracked = [path for path in listed.stdout.split('\0') if path]

    (root / '.gitignore').write_text(derive(tracked), encoding='utf-8')

    ignored = _check_ignore(root, tracked)
    if isinstance(ignored, BaseException):
        return _git_failure(repo, 'check-ignore', ignored)
    if ignored.returncode not in (0, 1):
        detail = ignored.stderr.strip()
        suffix = f':\n{_log_safe(detail)}' if detail else ''
        print(f'{shown}: FAIL — git check-ignore failed{suffix}',
              file=sys.stderr)
        return 1
    matched = '\n'.join(path for path in ignored.stdout.split('\0') if path)
    if ignored.returncode == 0:
        if matched:
            print(f'{shown}: FAIL — tracked files ignored:\n'
                  f'{_log_safe(matched)}')
        else:
            print(f'{shown}: FAIL — git check-ignore reported matches without '
                  'naming paths', file=sys.stderr)
        return 1
    if matched:
        print(f'{shown}: FAIL — git check-ignore reported no matches '
              'but named '
              f'paths:\n{_log_safe(matched)}', file=sys.stderr)
        return 1
    print(f'{shown}: ok — {len(tracked)} tracked files named, none ignored')
    return 0


USAGE = 'usage: {script} <repo> [<repo> ...]'
HELP_FLAGS = ('--help', '-h')


def _run(argv):
    # A flag would reach `git -C` as a repository path, so a help flag prints
    # usage instead. No parser: an argument is a help flag or a repo.
    if any(arg in HELP_FLAGS for arg in argv):
        print(USAGE.format(script=sys.argv[0]))
        return 0
    if not argv:
        print(USAGE.format(script=sys.argv[0]), file=sys.stderr)
        return 2
    return max(main(repo) for repo in argv)


if __name__ == '__main__':
    sys.exit(_run(sys.argv[1:]))
