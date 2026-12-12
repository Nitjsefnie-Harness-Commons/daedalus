"""Staging a command candidate (file, hard link, symlink) in a test's temporary
tree."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402


def _load_queue(name):
    return _util.load(
        _util.ROOT / 'daedalus_bridge' / 'command_queue.py', name=name)


def _write_command(path, identifier):
    path.write_text(
        json.dumps({'id': identifier, 'code': '1'}), encoding='utf-8')


def _hard_link(source, destination):
    try:
        os.link(source, destination)
    except (OSError, NotImplementedError):
        _util.skip('this filesystem will not hold a hard link')


def _symlink(link, target):
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        _util.skip('this filesystem will not hold a symlink')
