"""Shared fixtures for the repository-contract suites."""
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402

ROOT = _util.ROOT
EXTENSION_ROOT = ROOT / 'extension'


def declared_version():
    source = (EXTENSION_ROOT / 'background.js').read_text(encoding='utf-8')
    match = re.search(r"const VERSION = '([^']+)'", source)
    assert match, 'background.js declares no VERSION'
    return match.group(1)


def iter_tree_files(root):
    # `root` is a parameter so the scanner self-test can point at a throwaway
    # repository; a fixed global would scan this tree and pass.
    listed = subprocess.run(
        ['git', '-C', str(root), 'ls-files', '-z'], capture_output=True,
        check=True)
    paths = [path for path in listed.stdout.split(b'\0') if path]
    assert paths, 'Git returned no tracked release paths'
    for path in paths:
        yield root / os.fsdecode(path)
