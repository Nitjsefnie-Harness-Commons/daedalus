"""Copied-tree fixtures for the version checker suites; not itself a suite."""
import re
import shutil
import subprocess
import sys
from pathlib import Path

import _util
from _repo import ROOT


def _copy_versioned_tree(dest):
    checker = _util.load(ROOT / 'scripts' / 'check_versions.py',
                         'check_versions_ro')
    rel_paths = {p for p, _, _ in checker.SITES}
    rel_paths.add('scripts/check_versions.py')
    rel_paths.add('scripts/version_regions.py')
    rel_paths.add('scripts/version_html_context.py')
    for rel in rel_paths:
        src = ROOT / rel
        dst = Path(dest) / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    return checker


def _versioned_git_tree(tmp):
    # `read_source` reaches the index and a revision through `git show`, so
    # only a real repository exercises those branches.
    copy_root = Path(tmp) / 'tree'
    checker = _copy_versioned_tree(copy_root)
    for argv in (['git', 'init', '-q'],
                 ['git', 'config', 'user.email', 'tests@example.invalid'],
                 ['git', 'config', 'user.name', 'Tests'],
                 ['git', 'add', '-A'],
                 ['git', 'commit', '-qm', 'versioned tree']):
        subprocess.run(
            argv, cwd=str(copy_root), env=_util.child_coverage('scrub'),
            capture_output=True, text=True, check=True)
    return copy_root, checker


def _break_one_site(copy_root, replacement='0.0.0-drift', quote='"'):
    init_copy = copy_root / 'daedalus_cli' / '__init__.py'
    text = init_copy.read_text(encoding='utf-8')
    new_text, n = re.subn(r'__version__\s*=\s*"[^"]+"',
                          f'__version__ = {quote}{replacement}{quote}', text)
    assert n == 1, text
    init_copy.write_text(new_text, encoding='utf-8')


def _duplicate_the_package_version(copy_root, second_value='0.22.0.2',
                                   quote="'"):
    # Valid, unremarkable shape (#228): a checker that reports the first regex
    # match misses that the file now binds another value; `quote` adds the #319
    # spelling.
    init_copy = copy_root / 'daedalus_cli' / '__init__.py'
    text = init_copy.read_text(encoding='utf-8')
    assignment = f'\n__version__ = {quote}{second_value}{quote}\n'
    init_copy.write_text(text + assignment, encoding='utf-8')


def _duplicate_the_page_js_version(copy_root, second_value='9.9.9', quote='"'):
    # #247: a different quote style is equally valid JS, so a pattern that
    # knows one quote cannot see it; `quote` also takes a backtick.
    page_copy = copy_root / 'extension' / 'page.js'
    text = page_copy.read_text(encoding='utf-8')
    page_copy.write_text(
        text + '\nconst _dup = { info: { script: { version: '
        f'{quote}{second_value}{quote} }} }} }};\n',
        encoding='utf-8')


def _run_checker(copy_root, *args):
    # `cwd` decides whether coverage measures the run: its relative `source`
    # resolves against the process directory, so a copy run from the repo root
    # is silently absent from the report.
    return subprocess.run(
        [sys.executable, str(copy_root / 'scripts' / 'check_versions.py'),
         *args],
        cwd=str(copy_root),
        env=_util.child_coverage('keep', cwd=copy_root),
        capture_output=True, text=True, timeout=60)
