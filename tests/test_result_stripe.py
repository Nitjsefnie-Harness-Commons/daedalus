#!/usr/bin/env python3
"""The delivery stripe's contract: an entry, or nothing to lock on."""
import errno
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bridge import BRIDGE_ENV, TOK  # noqa: E402
import _util  # noqa: E402
from _util import token_name  # noqa: E402

# Above any delivery count these fixtures store, so eviction never fires.
DELIVERY_CAP = 8


def _load(name):
    return _util.load(
        _util.ROOT / 'daedalus_bridge' / 'result_routes.py', name)


def _roots(tmp):
    res_dir = Path(tmp) / 'results'
    cmd_dir = Path(tmp) / 'commands'
    res_dir.mkdir(parents=True, exist_ok=True)
    cmd_dir.mkdir(parents=True, exist_ok=True)
    return res_dir, cmd_dir


def _slot(res_dir, token, tab=''):
    return res_dir / (token_name(token) + (f'_{tab}' if tab else '') + '.json')


def _delivery(res_dir, token, tab, did):
    key = f'{token_name(token)}_{tab}'
    return res_dir / 'deliveries' / key / f'{did}.json'


def test_a_consume_never_takes_a_stripe_the_writer_will_not(tmp):
    # A consume for a target directory that does not exist yet, arriving while
    # a POST publishes into it. A stripe keyed on a missing directory's name is
    # one the writer never takes, so the consume would take a delivery the POST
    # reported as stored, and the retry is answered `duplicate: True` and never
    # re-publishes. The interleaving is forced: the reader's `stat` reports the
    # entry absent and the writer runs to completion inside that call.
    routes = _load('stripe_transition_consume')
    res_dir, cmd_dir = _roots(tmp)
    token, did = 'transitiontok', '1700000000000_t'
    target = res_dir / 'deliveries' / f'{token_name(token)}_tab'
    delivery_file = _delivery(res_dir, token, 'tab', did)
    assert not target.exists(), 'the fixture needs a target that is not there'
    real_stat = os.stat
    fired = {}
    published = []

    def absent_then_publish(path, *args, **kwargs):
        if os.fsdecode(path) == os.fsdecode(target) and not fired:
            fired['reader'] = True
            published.append(routes.accept_result(
                res_dir, cmd_dir, token,
                {'tabId': 'tab', 'id': 'one', '_did': did}, DELIVERY_CAP))
            raise FileNotFoundError(2, 'injected: the entry is not there yet')
        return real_stat(path, *args, **kwargs)

    os.stat = absent_then_publish
    try:
        answer = routes.fetch_result(
            res_dir, token, {'tab': ['tab'], 'delivery': [did],
                             'consume': ['1']})
    finally:
        os.stat = real_stat
    assert fired.get('reader'), 'the injection never fired'
    assert published == [(200, {'ok': True})], published
    assert delivery_file.exists(), 'a consume took a stored delivery'
    assert answer == (200, {'pending': True}), answer
    retry = routes.fetch_result(
        res_dir, token, {'tab': ['tab'], 'delivery': [did]})
    assert retry[0] == 200 and retry[1].get('id') == 'one', retry


def test_a_compat_consume_of_an_absent_delivery_takes_no_stripe(tmp):
    # A consume with no tab scans the delivery directories for the owner and
    # can find none (evicted, or stored by another process). Then there is no
    # entry to stripe on, and the slot consume, which has its own generation
    # check and runs under the result lock, is all that is left.
    routes = _load('stripe_transition_absent_compat')
    store = routes.result_store
    res_dir, cmd_dir = _roots(tmp)
    token, did = 'absentcompatok', '1700000000000_ac'
    stored = routes.accept_result(
        res_dir, cmd_dir, token,
        {'tabId': 'tab', 'id': 'one', '_did': did}, DELIVERY_CAP)
    delivery_file = _delivery(res_dir, token, 'tab', did)
    assert delivery_file.is_file(), delivery_file
    stripes = []
    real_lock_for = store.delivery_lock_for

    def recording_lock_for(target_dir):
        lock = real_lock_for(target_dir)
        stripes.append((os.path.basename(os.fspath(target_dir)),
                        'refused' if lock is None else id(lock)))
        return lock

    store.delivery_lock_for = recording_lock_for
    try:
        delivery_file.unlink()
        answer = routes.fetch_result(res_dir, token, {'consume': ['1']})
    finally:
        store.delivery_lock_for = real_lock_for
    assert stored == (200, {'ok': True}), stored
    assert answer[0] == 200, answer
    assert not _slot(res_dir, token).exists(), 'the slot was not consumed'
    assert not delivery_file.exists()
    # The scan found no owner, so the stripe is asked for the token's own
    # broadcast target, also absent and so refused. This records the selector's
    # answer; it is not a control on the branch that reads it. It does catch an
    # absent entry being keyed by name instead of refused.
    assert stripes == [(token_name(token), 'refused')], stripes


def test_the_post_creates_the_directory_before_it_asks_for_the_stripe(tmp):
    # `accept_result` must create the directory before asking for the stripe: a
    # POST that asked first would be refused one, leaving the first delivery
    # with no mutual exclusion. On a case-sensitive parent the consequence is
    # not observable, so this records the order itself.
    routes = _load('stripe_transition_post_ordering')
    store = routes.result_store
    res_dir, cmd_dir = _roots(tmp)
    token, did = 'ordertok', '1700000000000_o'
    target = res_dir / 'deliveries' / f'{token_name(token)}_tab'
    assert not target.exists(), 'the fixture needs a target that is not there'
    real_lock_for = store.delivery_lock_for
    seen = []

    def recording_lock_for(target_dir):
        # Asked here, inside the wrapper, so the reading does not move the
        # moment being recorded.
        existed = target_dir.is_dir()
        seen.append((os.fspath(target_dir), existed))
        return real_lock_for(target_dir)

    store.delivery_lock_for = recording_lock_for
    try:
        answer = routes.accept_result(
            res_dir, cmd_dir, token,
            {'tabId': 'tab', 'id': 'one', '_did': did}, DELIVERY_CAP)
    finally:
        store.delivery_lock_for = real_lock_for
    assert answer == (200, {'ok': True}), answer
    assert len(seen) == 1, seen
    named, existed = seen[0]
    assert named == str(target), (named, target)
    assert existed, 'the stripe was asked for before the directory existed'
    assert target.is_dir()


def test_the_post_hands_the_stripe_a_directory_not_a_name(tmp):
    # The argument must be the directory, not a name derived from it. The
    # two-spellings half is pinned in `test_case_fold_parent` and, for a
    # symlinked second name, in `test_delivery_stripes`.
    routes = _load('stripe_transition_call_shape')
    store = routes.result_store
    res_dir, cmd_dir = _roots(tmp)
    token = 'shapetok'
    seen = []
    real_lock_for = store.delivery_lock_for

    def recording_lock_for(target_dir):
        seen.append(target_dir)
        return real_lock_for(target_dir)

    store.delivery_lock_for = recording_lock_for
    try:
        stored = routes.accept_result(
            res_dir, cmd_dir, token,
            {'tabId': 'shapetab', 'id': 'one', '_did': '1700000000000_c'},
            DELIVERY_CAP)
    finally:
        store.delivery_lock_for = real_lock_for
    assert stored == (200, {'ok': True}), stored
    assert len(seen) == 1, seen
    assert isinstance(seen[0], Path), seen
    assert seen[0].name == f'{token_name(token)}_shapetab', seen
    assert seen[0].is_dir(), seen
    keys = {store.delivery_stripe_key(seen[0])}
    assert len(keys) == 1 and None not in keys, keys


def _stat_failure_routes(routes, tmp, errno, exc):
    # A POST has work to refuse and a read has none, so the routes answer the
    # same event differently.
    res_dir, cmd_dir = _roots(tmp)
    # The accepted-delivery record is process-wide, so each case needs its own
    # delivery id or the second case's setup POST reads as a duplicate.
    token, did = f'statfail{errno}tok', f'1700000000000_s{errno}'
    stored = routes.accept_result(
        res_dir, cmd_dir, token,
        {'tabId': 'tab', 'id': 'one', '_did': did}, DELIVERY_CAP)
    delivery_file = _delivery(res_dir, token, 'tab', did)
    assert stored == (200, {'ok': True}), stored
    real_stat = os.stat
    fired = []

    def failing_stat(path, *args, **kwargs):
        # Every delivery target is one level under the deliveries root: the
        # POST's new target, the read's, and the compat path's broadcast
        # directory.
        if os.fsdecode(path).split(os.sep)[-2:-1] == ['deliveries']:
            fired.append(os.fsdecode(path))
            raise exc(errno, 'injected: the parent will not answer')
        return real_stat(path, *args, **kwargs)

    os.stat = failing_stat
    try:
        posted = routes.accept_result(
            res_dir, cmd_dir, token,
            {'tabId': 'other', 'id': 'two',
             '_did': f'1700000000001_s{errno}'},
            DELIVERY_CAP)
        read = routes.fetch_result(
            res_dir, token, {'tab': ['tab'], 'delivery': [did],
                             'consume': ['1']})
        kept = routes.fetch_result(
            res_dir, token, {'tab': ['tab'], 'consume': ['1']})
    finally:
        os.stat = real_stat
    assert fired, 'the injection never fired'
    return posted, read, kept, delivery_file


def test_a_stat_failure_is_answered_not_raised_on_every_route(tmp):
    # `except OSError: return None` in the key function cannot tell a failed
    # stat from one that found nothing. A POST has just created the directory,
    # so that answer means a 500; a read has nothing to do, so `pending`.
    cases = [(errno.EACCES, PermissionError),
             (errno.ENOTDIR, NotADirectoryError),
             (errno.ELOOP, OSError)]
    for index, (number, exc) in enumerate(cases):
        routes = _load(f'stripe_stat_failure_{number}')
        res_dir = Path(tmp) / f'case{index}'
        res_dir.mkdir()
        posted, read, kept, delivery_file = _stat_failure_routes(
            routes, res_dir, number, exc)
        assert posted == (500, {'error': 'result storage failure'}), (
            number, posted)
        assert read == (200, {'pending': True}), (number, read)
        assert kept[0] == 200, (number, kept)
        # The failure refused the consume rather than half doing it.
        assert delivery_file.exists(), number
        assert not _slot(res_dir, f'statfail{number}tok', 'tab').exists() or (
            kept[0] == 200), number


# Fails a stat for any reason other than absence inside the real bridge
# process; every delivery target is one level under the deliveries root.
_STAT_FAILURE_PATCH = """
import os

_real_stat = os.stat


def _failing_stat(path, *args, **kwargs):
    # Only a path is rewritten: `os.scandir` entries are stat'd against a
    # directory descriptor, which is an int and has no spelling to refuse.
    if isinstance(path, (str, bytes, os.PathLike)):
        text = os.fspath(path)
        if os.sep + 'deliveries' + os.sep in text + os.sep:
            raise PermissionError(13, 'injected: the parent will not answer')
    return _real_stat(path, *args, **kwargs)


os.stat = _failing_stat
"""


def test_a_no_tab_read_under_a_stat_failure_answers_pending(tmp):
    # A `delivery=` read with no tab probes the file before it scans, and
    # `Path.exists()` re-raises a stat failure that is not absence (EACCES;
    # ENOTDIR and ELOOP are already absorbed). Both probes must answer "not
    # there": an exception would leave `do_GET` and the client with a closed
    # connection.
    routes = _load('stripe_stat_failure_no_tab')
    res_dir, cmd_dir = _roots(tmp)
    token, did = 'notabstatok', '1700000000000_n'
    stored = routes.accept_result(
        res_dir, cmd_dir, token,
        {'tabId': 'tab', 'id': 'one', '_did': did}, DELIVERY_CAP)
    delivery_file = _delivery(res_dir, token, 'tab', did)
    assert stored == (200, {'ok': True}), stored
    assert delivery_file.is_file(), delivery_file
    real_stat = os.stat
    fired = []

    def failing_stat(path, *args, **kwargs):
        if isinstance(path, (str, bytes, os.PathLike)):
            text = os.fsdecode(path)
            if os.sep + 'deliveries' + os.sep in text + os.sep:
                fired.append(text)
                raise PermissionError(errno.EACCES, 'injected: no answer')
        return real_stat(path, *args, **kwargs)

    os.stat = failing_stat
    try:
        # First the direct probe, then the scan it falls into.
        first = routes.fetch_result(res_dir, token, {'delivery': [did]})
        second = routes.fetch_result(
            res_dir, token, {'delivery': [did], 'consume': ['1']})
    finally:
        os.stat = real_stat
    assert fired, 'the injection never fired'
    assert first == (200, {'pending': True}), first
    assert second == (200, {'pending': True}), second
    assert delivery_file.exists(), 'a refused read still consumed'


def test_a_stat_failure_answers_a_client_instead_of_dropping_it(tmp):
    """The POST owes a client a response even when the stripe is refused.

    The route-level fixtures above call `accept_result` directly. This one
    goes through the real `BaseHTTPRequestHandler` the bridge derives from,
    because the difference the route-level call cannot see is exactly the one
    that matters: an exception the route does not catch escapes `do_POST`,
    which has no catch-all, and the client gets a closed connection instead
    of the 500 the contract promises. `_util.post_json` raises on a dropped
    connection, so this fixture cannot pass by accident.
    """
    patch_dir = Path(tmp) / 'patch'
    patch_dir.mkdir()
    (patch_dir / 'sitecustomize.py').write_text(
        _STAT_FAILURE_PATCH, encoding='utf-8')
    env = {**BRIDGE_ENV, 'PYTHONPATH': str(patch_dir)}
    with _util.bridge(tmp, env=env) as (base, _docroot):
        status, body = _util.post_json(base + '/result', {
            'token': TOK, 'tabId': 'tab', 'id': 'one', 'result': 'x',
            'error': None, 'ts': 1, '_did': 'stat-failure-1'})
    assert status == 500, status
    assert body == {'error': 'result storage failure'}, body
