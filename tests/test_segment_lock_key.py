#!/usr/bin/env python3
"""What the segment lock's key folds, checked in process with no bridge."""
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402


def _load_store():
    return _util.load(_util.ROOT / 'daedalus_bridge' / 'segment_store.py',
                      name='segkey_store')


def _require_a_discriminating_pair(store, name):
    # The stripe hash is per-process, so unrelated names collide about 1 in 64;
    # a fold control needs a pair that can differ.
    for attempt in range(256):
        other = f'unrelated-{attempt}'
        if store.seg_lock_for(name) is not store.seg_lock_for(other):
            return
    raise AssertionError(
        'no unrelated name landed on a different stripe, so a fold control '
        'here could not distinguish the fold from a hash collision')


def _require_a_distinct_chain_root(store, name):
    for attempt in range(256):
        other = f'unrelated-{attempt}'
        if store._job_chain_root(name) != store._job_chain_root(other):
            return
    raise AssertionError(
        f'no unrelated name landed on a different chain root from {name!r}')


def test_a_dotted_name_and_its_own_name_take_one_stripe(tmp):
    # `a` keeps its record at `a.json`, which is also the directory `a.json`
    # keeps segments in, so the chain owns one path and must be one lock.
    store = _load_store()
    for base in ('a', 'relay-1', 'x.y', '.hidden', '.json', 'seg'):
        first = store.seg_lock_for(base)
        assert first is store.seg_lock_for(base), base
        assert first is store.seg_lock_for(base + '.json'), base
        assert first is store.seg_lock_for(base + '.json.json'), base
        assert first is store.seg_lock_for(base + '.json.json.json'), base
    # Only the record affix is stripped, not any dot: `a.b` keeps its own name.
    # Other bookkeeping names are refused at mint
    # (`test_the_dirty_bookkeeping_name_is_refused_beside_its_job`).
    assert (store.seg_lock_for('a.b')
            is store.seg_lock_for('a.b.json')), 'a.b'
    unrelated = 'relay-2'
    for attempt in range(256):
        unrelated = f'relay-2-{attempt}'
        if store.seg_lock_for(unrelated) is not store.seg_lock_for('relay-1'):
            break
    assert store.seg_lock_for(unrelated) is not store.seg_lock_for(
        'relay-1'), (unrelated, 'two unrelated jobs share one stripe')


def test_job_stripes_come_from_a_table_that_never_grows(tmp):
    # Job names are caller-chosen, so a table keyed by name would leak.
    store = _load_store()
    table = tuple(store.seg_locks)
    assert len(table) == store.SEGMENT_LOCK_STRIPES
    for index in range(10_000):
        lock = store.seg_lock_for(f'job-{index}')
        assert any(lock is original for original in table), index
    assert len(store.seg_locks) == len(table), 'the lock table grew'


def test_normalisation_spellings_take_one_stripe(tmp):
    # Composed and decomposed spellings are one name on a normalising
    # filesystem.
    # Spelled as escapes: an editor or checkout that normalises source to NFC
    # would merge raw literals.
    composed = 'caf\u00e9'
    decomposed = 'cafe\u0301'
    assert composed != decomposed, 'the two literals are one spelling'
    assert unicodedata.is_normalized('NFC', composed), composed
    assert unicodedata.is_normalized('NFD', decomposed), decomposed
    store = _load_store()
    _require_a_discriminating_pair(store, composed)
    assert (store.seg_lock_for(composed)
            is store.seg_lock_for(decomposed)), (
                'the two spellings of one name took two stripes')
    _require_a_discriminating_pair(store, f'{composed}.json')
    assert (store.seg_lock_for(f'{composed}.json')
            is store.seg_lock_for(f'{decomposed}.JSON')), (
                'the spellings split the record chain')
    # Chain roots cannot coincide by hash, unlike stripes.
    _require_a_distinct_chain_root(store, composed)
    assert store._job_chain_root(composed) == store._job_chain_root(
        decomposed)
    _require_a_distinct_chain_root(store, f'{composed}.json')
    assert (store._job_chain_root(f'{composed}.json')
            == store._job_chain_root(f'{decomposed}.JSON'))

    _require_a_discriminating_pair(store, 'Foo')
    assert (store.seg_lock_for('Foo')
            is store.seg_lock_for('foo')), 'case spellings took two stripes'
    _require_a_discriminating_pair(store, 'Foo.json')
    assert (store.seg_lock_for('Foo.json')
            is store.seg_lock_for('foo.JSON')), (
                'case spellings split the record chain')
    _require_a_distinct_chain_root(store, 'Foo')
    assert store._job_chain_root('Foo') == store._job_chain_root('foo')
    _require_a_distinct_chain_root(store, 'Foo.json')
    assert (store._job_chain_root('Foo.json')
            == store._job_chain_root('foo.JSON'))


def test_the_chain_root_is_a_fixpoint(tmp):
    # The final normalise in `_job_chain_root` is redundant only while the
    # strip removes a trailing ASCII affix and the first normalise decomposes;
    # a prefix strip or a composing normalise breaks that.
    store = _load_store()
    names = [f'relay{i}' for i in range(2000)]
    names += ['a.b.c', '', '.', '..json', 'json', '.json', 'A.JSON',
              'straße', 'ﬁle', 'x' * 200, 'relay' + chr(0x301), 'ＦＯＯ',
              'ǅungla', 'İstanbul', 'ǰ.json', 'e' + chr(0x301) + '.json']
    for name in names:
        root = store._job_chain_root(name)
        again = unicodedata.normalize('NFKD', root).casefold()
        assert root == again, (name, root, again)
        assert store.seg_lock_for(name) is store.seg_lock_for(root), name
