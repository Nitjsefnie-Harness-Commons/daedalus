"""Parent-capability probes (case folding, links) that fixtures ask before
building."""
import os
from pathlib import Path

import _util


def folds(root):
    # None means the parent will not take a probe file; callers skip on it. The
    # name needs letters: `probe1` and `probe2` differ on a folding parent.
    stem = f'daedalus-fold-probe-aa{os.getpid()}'
    probe = Path(root) / stem
    try:
        probe.write_text('', encoding='utf-8')
    except OSError:
        return None
    try:
        return os.path.exists(str(Path(root) / stem.upper()))
    finally:
        try:
            probe.unlink()
        except OSError:
            pass


def require_case_sensitive(root, what, other_half):
    # `other_half` names where `what` is pinned on a parent that does fold.
    answer = folds(root)
    if answer is None:
        _util.skip(f'{root} will not take a probe file')
    if answer:
        _util.skip(
            f'{root} folds case, so "{what}" cannot be asked of it here; '
            f'that half is pinned in {other_half}')


def require_second_name(root, what, operation, label):
    # `operation` is `os.link` or `os.symlink`: a parent may refuse one and
    # allow the other.
    first = Path(root) / f'daedalus-link-probe-a{os.getpid()}'
    second = Path(root) / f'daedalus-link-probe-b{os.getpid()}'
    try:
        first.write_text('', encoding='utf-8')
        try:
            operation(first, second)
        except OSError as why:
            # The probe's paths are noise in a skip line.
            _util.skip(
                f'{root} cannot {label}, so "{what}" cannot be built here '
                f'({why.strerror or type(why).__name__})')
    finally:
        for probe in (first, second):
            try:
                probe.unlink()
            except OSError:
                pass
