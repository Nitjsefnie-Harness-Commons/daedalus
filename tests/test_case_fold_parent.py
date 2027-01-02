#!/usr/bin/env python3
"""Properties that need a real case-folding parent (`DAEDALUS_CASE_FOLD_ROOT`);
skipped with a reason where there is none."""
import contextlib
import json
import os
import shutil
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _case_fold  # noqa: E402
import _util  # noqa: E402

NAME = _util.token_name('tok')


def _folds(root):
    """Whether this parent folds, per `_case_fold`, which the case-sensitive
    twins share; skips if it cannot be probed."""
    answer = _case_fold.folds(root)
    if answer is None:
        _util.skip(f'{root} will not take a probe file')
    return answer


def _folding_parent(tmp):
    """The `DAEDALUS_CASE_FOLD_ROOT` parent (a vfat image on a case-sensitive
    host), else the host's own filesystem (macOS, Windows legs); skips when
    none folds."""
    named = os.environ.get('DAEDALUS_CASE_FOLD_ROOT')
    if named:
        if not os.path.isdir(named):
            _util.skip(f'DAEDALUS_CASE_FOLD_ROOT={named} is not a directory')
        if not _folds(named):
            _util.skip(f'{named} does not fold case')
        return Path(named)
    if _folds(tmp):
        return Path(tmp)
    _util.skip('this filesystem folds no case, and no case-folding parent is '
               'named by DAEDALUS_CASE_FOLD_ROOT')


@contextlib.contextmanager
def _folding_work(root, name):
    """A work tree on the folding parent, removed on exit: a leftover would
    make the next run skip at exit 0, a green that executes nothing."""
    work = root / name
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    try:
        yield work
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _symlinks(root):
    probe = root / f'daedalus-symlink-probe-{os.getpid()}'
    try:
        probe.symlink_to(root)
    except (OSError, NotImplementedError) as why:
        _util.skip(f'{root} will not hold a symlink: {why}')
    finally:
        try:
            probe.unlink()
        except OSError:
            pass
    return True


@contextlib.contextmanager
def _recording_locks(store):
    """Record each stripe acquisition as (directory, key, lock id); the key is
    the exact half, since two keys can share one of 64 stripes by chance."""
    seen = []
    real_lock_for = store.delivery_lock_for
    real_key_for = store.delivery_stripe_key

    def recording_lock_for(target_dir):
        lock = real_lock_for(target_dir)
        # Asked for here, not remembered: this is the only place a second
        # answer exists.
        seen.append((target_dir, real_key_for(target_dir), id(lock)))
        return lock

    store.delivery_lock_for = recording_lock_for
    try:
        yield seen
    finally:
        store.delivery_lock_for = real_lock_for


def _one_stripe(seen):
    return ([Path(d).name for d, _k, _l in seen],
            len({key for _d, key, _l in seen}),
            len({lock for _d, _k, lock in seen}))


def _load(path, name):
    return _util.load(_util.ROOT / 'daedalus_bridge' / path, name)


def _roots(work):
    res_dir = work / 'results'
    cmd_dir = work / 'commands'
    res_dir.mkdir(parents=True, exist_ok=True)
    cmd_dir.mkdir(parents=True, exist_ok=True)
    return res_dir, cmd_dir


DELIVERY_CAP = 8


def test_the_work_tree_is_created_and_removed_for_every_invocation(tmp):
    """A second run against the same root runs, rather than skipping."""
    root = Path(tmp)
    first = root / 'work'
    with _folding_work(root, 'work') as work:
        (work / 'left-behind').write_text('stale', encoding='utf-8')
    assert first.exists() is False, 'the work tree outlived its invocation'
    # Seeded from outside the helper: a tree the first invocation left is
    # removed by its own `finally`, so staging it inside the block never
    # reaches the entry branch.
    stale = first
    stale.mkdir()
    (stale / 'from-a-crashed-run').write_text('x', encoding='utf-8')
    try:
        with _folding_work(root, 'work') as work:
            assert work.is_dir(), work
            assert list(work.iterdir()) == [], sorted(
                p.name for p in work.iterdir())
    except _util.Skipped as exc:
        # The runner would count a skip and exit 0, losing the folding
        # coverage, so it becomes a failure.
        raise AssertionError(f'the gate skipped a leftover: {exc}') from exc
    assert not stale.exists(), 'a leftover from another run was not cleared'


def test_the_guard_accepts_a_name_the_parent_folds(tmp):
    """A spelling the parent folds onto another one is the same target, not an
    alias to refuse."""
    store = _load('result_store.py', 'fold_guard_accepts')
    parent = _folding_parent(tmp)
    name = Path(tmp).name
    with _folding_work(parent, name) as work:
        res_dir = work / 'results'
        named = f'{_util.token_name("foldtoken")}_Foo'
        on_disk = res_dir / 'deliveries' / named
        on_disk.mkdir(parents=True)
        folded, _folded_file = store.delivery_result_paths(
            res_dir, 'foldtoken', 'foo', '123_1')
        exact, _exact_file = store.delivery_result_paths(
            res_dir, 'foldtoken', 'Foo', '123_1')
        assert os.path.samefile(folded, exact), (folded, exact)
        assert sorted(p.name for p in (res_dir / 'deliveries').iterdir()) == [
            named]


def test_the_guard_still_refuses_a_symlink_the_parent_folds(tmp):
    """A folded name that stands in for a sibling directory is refused.

    Needs a parent that folds and holds symlinks, so it skips on a vfat image.
    Never run on a developer machine; it runs on the macOS and Windows CI legs,
    which rely on ambient symlink privilege (the workflow takes no step for
    it). If a runner lacks it these skip and the aggregate still passes: read
    the leg's `test_case_fold_parent` line, not its exit code. """
    store = _load('result_store.py', 'fold_guard_symlink')
    parent = _folding_parent(tmp)
    name = Path(tmp).name
    with _folding_work(parent, name) as work:
        _symlinks(work)
        res_dir = work / 'results'
        named = _util.token_name('foldalias')
        real = res_dir / 'deliveries' / f'{named}_real'
        real.mkdir(parents=True)
        alias = res_dir / 'deliveries' / f'{named}_Ext'
        alias.symlink_to(real, target_is_directory=True)
        refused = False
        try:
            store.delivery_result_paths(res_dir, 'foldalias', 'ext', '123_1')
        except ValueError:
            refused = True
        assert refused, 'a symlinked alias was accepted'
        assert not list(real.iterdir()), list(real.iterdir())


def test_the_guard_accepts_a_canonicalizing_resolver(tmp):
    """`posixpath.realpath` answers with the caller's spelling, so on a folding
    vfat the exact-case comparison alone would pass and the relaxed branch is
    never reached; `ntpath.realpath` answers with the on-disk spelling. This
    replaces the resolver with one that canonicalises, keyed on the name it was
    asked about.

    Reachable only where a folding parent meets a canonicalising resolver
    (Windows, or a named vfat image): a green Linux or macOS matrix says
    nothing about the relaxed comparison. """
    store = _load('result_store.py', 'fold_guard_canonical')
    parent = _folding_parent(tmp)
    name = Path(tmp).name
    with _folding_work(parent, name) as work:
        res_dir = work / 'results'
        named = _util.token_name('canontok')
        on_disk = res_dir / 'deliveries' / f'{named}_Foo'
        on_disk.mkdir(parents=True)
        real_realpath = os.path.realpath
        asked = {}

        def canonical_realpath(path):
            if os.path.basename(os.fsdecode(path)) == f'{named}_foo':
                asked['name'] = True
            resolved = real_realpath(path)
            name = os.path.basename(resolved)
            if name == f'{named}_foo':
                return resolved[:-len('foo')] + 'Foo'
            return resolved

        os.path.realpath = canonical_realpath
        try:
            try:
                paths = store.delivery_result_paths(
                    res_dir, 'canontok', 'foo', '123_1')
            except ValueError:
                accepted = False
            else:
                accepted = True
        finally:
            os.path.realpath = real_realpath
        assert asked.get('name'), 'the resolver was never asked the case'
        assert accepted, 'the guard refused a name the parent folds'
        assert paths[0].name == f'{named}_Foo', paths[0].name


def test_a_folded_target_is_one_directory_and_one_stripe(tmp):
    """Two spellings of one tab take one directory and one stripe at every
    locking site (POST, delivery read, compatibility consume); `open()` folds
    too, so this needs a real parent."""
    root = _folding_parent(tmp)
    parent = root
    name = Path(tmp).name
    with _folding_work(parent, name) as work:
        routes = _load('result_routes.py', 'fold_routes_one_stripe')
        store = routes.result_store
        res_dir, cmd_dir = _roots(work)
        token = 'realfoldtok'
        named = _util.token_name(token)
        with _recording_locks(store) as seen:
            first = routes.accept_result(
                res_dir, cmd_dir, token,
                {'tabId': 'Foo', 'id': 'one', '_did': '1700000000000_a'},
                DELIVERY_CAP)
            second = routes.accept_result(
                res_dir, cmd_dir, token,
                {'tabId': 'foo', 'id': 'two', '_did': '1700000000000_b'},
                DELIVERY_CAP)
            landed = sorted(path.name for path in (
                res_dir / 'deliveries' / f'{named}_Foo').iterdir())
            read = routes.fetch_result(
                res_dir, token,
                {'tab': ['foo'], 'delivery': ['1700000000000_b']})
            kept = routes.fetch_result(
                res_dir, token,
                {'tab': ['Foo'], 'consume': ['1'],
                 'expected': ['1700000000000_not_this_one']})
            consumed = routes.fetch_result(
                res_dir, token, {'tab': ['foo'], 'consume': ['1']})
        names, keys, stripes = _one_stripe(seen)
        assert first == (200, {'ok': True}), first
        assert second == (200, {'ok': True}), second
        assert read[0] == 200 and read[1].get('id') == 'two', read
        assert kept == (200, {'consumed': False}), kept
        assert consumed[0] == 200 and consumed[1].get('id') == 'two', consumed
        assert not (res_dir / 'deliveries' / f'{named}_Foo' / (
            '1700000000000_b.json')).exists(), 'the consumed copy stayed'
        assert sorted(p.name for p in (res_dir / 'deliveries').iterdir()) == [
            f'{named}_Foo'], sorted(
                p.name for p in (res_dir / 'deliveries').iterdir())
        assert landed == ['1700000000000_a.json', '1700000000000_b.json'], (
            landed)
        # Recorded names come from each caller's resolver, which differs per
        # platform: POSIX `realpath` returns the caller's spelling,
        # `ntpath.realpath` the on-disk one. So assert each name is one of the
        # two spellings, not the two-element set.
        assert names, seen
        assert set(names) <= {f'{named}_Foo', f'{named}_foo'}, names
        assert keys == 1, seen
        assert stripes == 1, seen


class _FrameSink:
    """A wfile stand-in recording frames; `on_first_frame` runs inside the
    first command's write, after it is handed to the writer and before it is
    unlinked, a window a fixture that enqueues up front cannot reproduce."""

    def __init__(self, on_first_frame=None):
        self.frames = []
        self._on_first_frame = on_first_frame
        self._published = False

    def write(self, data):
        text = data.decode('utf-8')
        if text.startswith('event: command\n'):
            self.frames.append(
                json.loads(text.split('\ndata: ', 1)[1].strip()))
            if not self._published:
                self._published = True
                if self._on_first_frame is not None:
                    self._on_first_frame()

    def flush(self):
        pass

    def ids(self):
        return [frame.get('id') for frame in self.frames]

    def tags(self):
        return [frame.get('chromeTab') for frame in self.frames]


def _one_tick(route, sink, cmd_dir, token, tab):
    steps = iter((0.0, 0.0, 0.0, 0.0))
    route._now = lambda: next(steps, 5000.0)
    route.stream_service._unanswered.clear()  # another test's
    targets = route.resolve_targets(cmd_dir, token, tab)
    assert targets is not None, 'the fixture targets were refused'
    route.serve_stream(
        sink, cmd_dir=cmd_dir, token=token, tab=tab, targets=targets,
        killed_event=threading.Event(), command_ttl=90, keepalive=15,
        max_age=3600, client_label='test')


def test_the_extension_queue_the_parent_folds_is_not_a_tabs(tmp):
    """On a folding parent the per-tab scan sees the extension's own queue as a
    tab named `Extension`; a scan comparing against the reserved spelling would
    drain it twice, tagged for a nonexistent tab.

    The second command is published from inside the first frame's write: the
    extension's own drain unlinks after writing and the per-tab scan re-reads
    the directory later in the tick, and a command enqueued up front would be
    drained before the scan ran. Case-sensitive twin: `test_stream_route`,
    where the old and new comparisons agree, so a green there says nothing
    about this branch. """
    route = _load('stream_route.py', 'fold_stream_queue')
    cq = route.command_queue
    parent = _folding_parent(tmp)
    name = Path(tmp).name
    with _folding_work(parent, name) as work:
        cq.enqueue(work, 'tok', 'Extension', {'id': 'queued-for-extension'},
                   command_ttl=90)
        cq.enqueue(work, 'tok', 'realtab', {'id': 'another-tab'},
                   command_ttl=90)
        sink = _FrameSink(on_first_frame=lambda: cq.enqueue(
            work, 'tok', 'Extension', {'id': 'published-mid-tick'},
            command_ttl=90))

        _one_tick(route, sink, work, 'tok', 'extension')

        # The extension's first command is delivered once, untagged, by its own
        # drain; the other tab's once with its own tag.
        assert sorted(zip(sink.ids(), sink.tags())) == [
            ('another-tab', 'realtab'),
            ('queued-for-extension', None)], sink.frames
        # The command published mid-tick must not be delivered: a scan reading
        # the folded name as a tab would tag it 'Extension'.
        assert 'published-mid-tick' not in sink.ids(), sink.ids()
        assert len(list((work / f'{NAME}_Extension').iterdir())) == 1, (
            sorted(p.name for p in (work / f'{NAME}_Extension').iterdir()))


def test_a_folded_symlinked_reserved_queue_is_still_reserved(tmp):
    """A reserved name reached through a symlink is still reserved:
    `same_entry` follows symlinks, which could swallow a tab.

    Needs a parent that folds and holds symlinks; never run on a developer
    machine (see the guard's symlink fixture above). """
    route = _load('stream_route.py', 'fold_stream_symlink')
    parent = _folding_parent(tmp)
    name = Path(tmp).name
    with _folding_work(parent, name) as work:
        _symlinks(work)
        real = work / f'{NAME}_behind_the_link'
        real.mkdir()
        (real / '1700000000000_000001.json').write_text(
            '{"id":"behind-the-link"}', encoding='utf-8')
        alias = work / f'{NAME}_Extension'
        alias.symlink_to(real, target_is_directory=True)
        sink = _FrameSink()

        _one_tick(route, sink, work, 'tok', 'extension')

        # The entry answers to the extension's own name even as a link, so the
        # extension's drain delivers its command once, untagged, and the
        # per-tab scan finds nothing. The case-sensitive twin is where the tag
        # appears.
        assert sink.ids() == ['behind-the-link'], sink.ids()
        assert sink.tags() == [None], sink.tags()
        assert not list(real.iterdir()), 'the owner drain did not take it'
        assert alias.is_symlink()


def test_the_extensions_own_legacy_file_the_parent_folds(tmp):
    """The extension's and the dashboard's own legacy files are their own: a
    folding parent defeats the name comparisons that would deliver them with a
    `chromeTab` tag.

    Case-sensitive twin: `test_stream_service`. On a parent that folds nothing
    the reserved name resolves to no entry, so the old and new comparisons
    agree and restoring the old one leaves that suite green; only this fixture
    separates them. """
    service = _load('stream_service.py', 'fold_stream_legacy')
    parent = _folding_parent(tmp)
    name = Path(tmp).name
    with _folding_work(parent, name) as work:
        tab = work / 'tok_42.json'
        extension = work / 'tok_Extension.json'
        dashboard = work / 'tok_Dashboard.json'
        tab.write_text('{"id":"tab"}', encoding='utf-8')
        extension.write_text('{"id":"extension"}', encoding='utf-8')
        dashboard.write_text('{"id":"dashboard"}', encoding='utf-8')
        frames = []

        delivered = service.drain_legacy_ext(
            work, 'tok', None,
            extension_legacy_name='tok_extension.json',
            command_ttl=100, frame_writer=frames.append)

        assert delivered == 1, delivered
        # Drop the drain's stamped `_did`; the remainder is compared whole, so
        # any other extra key fails.
        undid = [{k: v for k, v in f.items() if k != '_did'} for f in frames]
        assert undid == [{'id': 'tab', 'chromeTab': '42'}], undid
        assert extension.exists(), extension
        assert dashboard.exists(), dashboard


def test_a_folded_symlinked_legacy_file_is_still_reserved(tmp):
    """A reserved legacy name reached through a symlink is still reserved.

    Needs a folding parent that holds symlinks (never run on a developer
    machine); the control is in `test_stream_service`. """
    service = _load('stream_service.py', 'fold_stream_legacy_symlink')
    parent = _folding_parent(tmp)
    name = Path(tmp).name
    with _folding_work(parent, name) as work:
        _symlinks(work)
        real = work / 'tok_42.json'
        real.write_text('{"id":"tab"}', encoding='utf-8')
        alias = work / 'tok_Extension.json'
        alias.symlink_to(real)
        frames = []

        delivered = service.drain_legacy_ext(
            work, 'tok', None,
            extension_legacy_name='tok_extension.json',
            command_ttl=100, frame_writer=frames.append)

        assert delivered == 0, delivered
        assert frames == [], frames
        assert alias.is_symlink() and real.exists()
