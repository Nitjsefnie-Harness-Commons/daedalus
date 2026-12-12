"""Marker names and refusal injectors for the collector-TTL handshake."""
import contextlib
import os
from pathlib import Path

import _util

_GC_TRIGGER = '.gc-trigger'
_GC_DONE = '.gc-done'
_GC_DONE_TEMP = '.gc-done.tmp'
_GC_PREFIX = '.gc-'
_GC_REFUSED_PARENT = '.gc-refused-parent.txt'
_GC_REFUSED_CHILD = '.gc-refused-child.txt'

# Queue and command names are `<token>_<tab>` and `<token>.json`, so the prefix
# filter hides no real entry.


def _child_refusal_source(attempts):
    # Zero attempts must leave the generated file byte-identical to before.
    if not attempts:
        return ''
    return (
        'import os\n'
        f'_ATTEMPTS = {attempts!r}\n'
        f'_PREFIX = {_GC_PREFIX!r}\n'
        f'_LOGNAME = {_GC_REFUSED_CHILD!r}\n'
        '_spent = {}\n'
        '_logdir = None\n'
        '_real = {"replace": os.replace,\n'
        '         "unlink": pathlib.Path.unlink,\n'
        '         "read_text": pathlib.Path.read_text,\n'
        '         "write_text": pathlib.Path.write_text}\n'
        'def _refuse(op, target):\n'
        '    _spent[op] = _spent.get(op, 0) + 1\n'
        '    if _spent[op] > _ATTEMPTS:\n'
        '        return\n'
        '    name = os.path.basename(target)\n'
        '    try:\n'
        '        root = _logdir or os.path.dirname(target)\n'
        '        log = os.path.join(root, _LOGNAME)\n'
        '        with open(log, "a", encoding="utf-8") as _handle:\n'
        '            _handle.write(op + " " + name + "\\n")\n'
        '    except OSError:\n'
        '        pass\n'
        '    raise PermissionError(13, "Permission denied", target)\n'
        'def _wrap(op, real_call, name_of):\n'
        '    def call(*args, **kwargs):\n'
        '        target = name_of(args, kwargs)\n'
        '        if (isinstance(target, str)\n'
        '                and os.path.basename(target).startswith(_PREFIX)):\n'
        '            _refuse(op, target)\n'
        '        return real_call(*args, **kwargs)\n'
        '    return call\n'
        'os.replace = _wrap("replace", _real["replace"],\n'
        '                   lambda a, k: str(a[1] if len(a) > 1 else\n'
        '                                        k.get("dst", "")))\n'
        'pathlib.Path.unlink = _wrap("unlink", _real["unlink"],\n'
        '                            lambda a, k: str(a[0]))\n'
        'pathlib.Path.read_text = _wrap("read_text", _real["read_text"],\n'
        '                               lambda a, k: str(a[0]))\n'
        'pathlib.Path.write_text = _wrap("write_text", _real["write_text"],\n'
        '                                lambda a, k: str(a[0]))\n'
        '_real_collect = command_queue.collect_expired\n'
        'def _collect_then_rearm(cmd_dir, ttl):\n'
        '    global _logdir\n'
        '    _logdir = cmd_dir\n'
        '    try:\n'
        '        return _real_collect(cmd_dir, ttl)\n'
        '    finally:\n'
        '        _spent.clear()\n'
        'command_queue.collect_expired = _collect_then_rearm\n')


def _on_demand_command_gc(fault_dir, refusals=0):
    # A wall-clock collector spends the TTL during test setup. The sweep record
    # is filtered by name, not kind: a leftover namespace where a queue
    # directory was must show up in it.
    fault_dir.mkdir()
    (fault_dir / 'sitecustomize.py').write_text(
        'import pathlib\n'
        'import sys\n'
        'import time\n'
        f'sys.path.insert(0, {str(_util.ROOT)!r})\n'
        'from daedalus_bridge import atomic_file\n'
        'from daedalus_bridge import command_queue\n'
        'def gc_loop(cmd_dir, ttl):\n'
        '    root = pathlib.Path(cmd_dir)\n'
        f'    trigger = root / "{_GC_TRIGGER}"\n'
        f'    done = root / "{_GC_DONE}"\n'
        f'    temp = root / "{_GC_DONE_TEMP}"\n'
        '    while True:\n'
        '        while not trigger.exists():\n'
        '            time.sleep(0.01)\n'
        '        atomic_file.unlink_retrying(trigger)\n'
        '        command_queue.collect_expired(cmd_dir, ttl)\n'
        f'        left = sorted(p.name for p in root.iterdir()\n'
        f'                      if not p.name.startswith("{_GC_PREFIX}"))\n'
        '        atomic_file.write_text_retrying(\n'
        '            temp, "\\n".join(left), encoding="utf-8")\n'
        '        atomic_file.replace_atomically(temp, done)\n'
        + _child_refusal_source(refusals)
        + 'command_queue.gc_loop = gc_loop\n',
        encoding='utf-8')
    # A syntax slip would surface as an unnamed handshake timeout; compiling
    # makes it fail naming the file.
    compile((fault_dir / 'sitecustomize.py').read_text(encoding='utf-8'),
            str(fault_dir / 'sitecustomize.py'), 'exec')
    return str(fault_dir)


def _expected_refusal_counts(refusals, sweeps):
    # The parent unlinks the done record on every sweep but the first: none
    # exists until the child has published one.
    every_sweep = sweeps * refusals
    return {
        'parent': {
            ('unlink', _GC_DONE): max(0, sweeps - 1) * refusals,
            ('write_text', _GC_TRIGGER): every_sweep,
            ('read_text', _GC_DONE): every_sweep,
        },
        'child': {
            ('unlink', _GC_TRIGGER): every_sweep,
            ('write_text', _GC_DONE_TEMP): every_sweep,
            ('replace', _GC_DONE): every_sweep,
        },
    }


def _refusal_report(parent_log, child_log):
    # The set fills on the first sweep alone; only the counts expose a deleted
    # re-arm.
    observed, counts = set(), {}
    for side, log in (('parent', parent_log), ('child', child_log)):
        triples = _refusals_logged(log, side)
        observed |= set(triples)
        counted = {}
        for _side, operation, name in triples:
            counted[(operation, name)] = counted.get(
                (operation, name), 0) + 1
        counts[side] = counted
    return observed, counts


def _routed_marker_operations():
    return {
        ('parent', 'unlink', _GC_DONE),
        ('parent', 'write_text', _GC_TRIGGER),
        ('parent', 'read_text', _GC_DONE),
        ('child', 'unlink', _GC_TRIGGER),
        ('child', 'write_text', _GC_DONE_TEMP),
        ('child', 'replace', _GC_DONE),
    }


def _refusals_logged(log, side):
    read = []
    for line in log.read_text(encoding='utf-8').splitlines():
        operation, name = line.split()
        read.append((side, operation, name))
    return read


@contextlib.contextmanager
def _refuse_marker_operations(command_root, attempts):
    # Patches the real os/Path calls, not a stand-in, so the handshake meets
    # the refusal the bridge must survive. Paths outside the marker prefix pass
    # through.
    real = {
        'replace': os.replace,
        'unlink': Path.unlink,
        'read_text': Path.read_text,
        'write_text': Path.write_text,
        'touch': Path.touch,
    }
    spent = {}
    log = command_root / _GC_REFUSED_PARENT

    def refuse(operation, target):
        spent[operation] = spent.get(operation, 0) + 1
        if spent[operation] > attempts:
            if os.path.basename(target) == _GC_TRIGGER:
                # Re-arm on the trigger once its budget is spent, not at a
                # sweep boundary. A first-attempt success would not re-arm, but
                # that is unreachable; the count assertion catches a
                # regression.
                spent.clear()
            return False
        name = os.path.basename(target)
        try:
            with log.open('a', encoding='utf-8') as handle:
                handle.write(f'{operation} {name}\n')
        except OSError:
            pass  # a lost log line must not mask the refusal itself
        raise PermissionError(13, 'Permission denied', target)

    def patched(operation, real_call, target_of):
        def call(*args, **kwargs):
            target = target_of(args, kwargs)
            if isinstance(target, str) and os.path.basename(
                    target).startswith(_GC_PREFIX):
                refuse(operation, target)
            return real_call(*args, **kwargs)
        return call

    os.replace = patched(
        'replace', real['replace'],
        lambda args, kwargs: str(
            args[1] if len(args) > 1 else kwargs.get('dst', '')))
    Path.unlink = patched('unlink', real['unlink'],
                          lambda args, kwargs: str(args[0]))
    Path.read_text = patched('read_text', real['read_text'],
                             lambda args, kwargs: str(args[0]))
    Path.write_text = patched('write_text', real['write_text'],
                              lambda args, kwargs: str(args[0]))
    Path.touch = patched('touch', real['touch'],
                         lambda args, kwargs: str(args[0]))
    try:
        yield log
    finally:
        os.replace = real['replace']
        Path.unlink = real['unlink']
        Path.read_text = real['read_text']
        Path.write_text = real['write_text']
        Path.touch = real['touch']
