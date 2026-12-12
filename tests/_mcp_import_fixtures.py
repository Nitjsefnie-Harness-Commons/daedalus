"""On-disk compositions for the import-closure scan, and the readers that drive
it."""
from pathlib import Path

import _mcp_import_closure


def _write_tree(directory, files):
    for name, source in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding='utf-8')


def _assert_scan_refusal(_tmp, source, site, phrase):
    _write_tree(Path(_tmp), {'composition.py': source})
    try:
        _mcp_import_closure.composition_scan_set(
            Path(_tmp) / 'composition.py', _tmp)
    except AssertionError as raised:
        assert site is None or f'composition:{site}' in str(raised), raised
        if site is None:
            assert 'composition:' not in str(raised), raised
        assert phrase in str(raised), raised
    else:
        raise AssertionError('a computed import was silently skipped')


def _scan_verdict(_tmp, files):
    # `names` are repo-local files relative to the tree, so a resolved module
    # is
    # told apart from a silence.
    _write_tree(Path(_tmp), files)
    try:
        scanned = _mcp_import_closure.composition_scan_set(
            Path(_tmp) / 'composition.py', _tmp)
    except AssertionError as refused:
        return 'refused', str(refused)
    return 'clean', sorted(path.relative_to(Path(_tmp)).as_posix()
                           for path in scanned)
