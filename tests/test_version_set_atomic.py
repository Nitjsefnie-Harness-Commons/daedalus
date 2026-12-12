#!/usr/bin/env python3
"""--set is none or all: a run that aborts partway rewrites nothing."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _version_contract import (  # noqa: E402
    _copy_versioned_tree,
    _duplicate_the_page_js_version,
    _run_checker,
)


def test_check_versions_set_writes_every_site_or_none(tmp):
    spellings = (['--set', '1.2.3'], ['--set=1.2.3'])
    for i, argv in enumerate(spellings):
        dirty_root = Path(tmp) / f'dirty{i}' / 'tree'
        checker = _copy_versioned_tree(dirty_root)
        _duplicate_the_page_js_version(dirty_root, quote="'")
        before = {p: (dirty_root / p).read_bytes()
                  for p, _, _ in checker.SITES}
        aborted = _run_checker(dirty_root, *argv)
        assert aborted.returncode != 0, (
            argv, aborted.returncode, aborted.stdout, aborted.stderr)
        assert 'FAIL' in aborted.stderr, (argv, aborted.stderr)
        assert 'matches 2 times' in aborted.stderr, (argv, aborted.stderr)
        # `set <path> ->` output waits for planning to finish, so an abort
        # leaves it unprinted.
        assert not any(line.startswith('set ')
                       for line in aborted.stdout.splitlines()), (
            argv, aborted.stdout)
        for path, body in before.items():
            assert (dirty_root / path).read_bytes() == body, (argv, path)

    # Positive control: without the duplicate every site is still written.
    successful = (*spellings, ['--set', '9.9.9.1'])
    for i, argv in enumerate(successful):
        clean_root = Path(tmp) / f'clean{i}' / 'tree'
        checker = _copy_versioned_tree(clean_root)
        clean = _run_checker(clean_root, *argv)
        assert clean.returncode == 0, (argv, clean.returncode, clean.stderr)
        for path, desc, pattern in checker.SITES:
            site_text = (clean_root / path).read_text(encoding='utf-8')
            site = re.search(pattern, site_text)
            if argv == ['--set', '9.9.9.1']:
                assert site, (path, desc)
                assert site.group('v') == '9.9.9.1', (
                    path, desc, site.group('v'))
            else:
                assert site and site.group('v') == '1.2.3', (argv, path, desc)
