"""Delivery id for legacy command files: st_dev, st_ino and a per-process count
of this drain's removals of the name."""
import threading

# st_ctime_ns is no component: reading a file moves it on macOS. The generation
# is the only
# way a new file can reuse a name's inode. It resets on restart and past the
# bound
# (see `stream_service`'s docstring); {name: generation}.
_generations = {}
_GENERATION_LIMIT = 4096
_lock = threading.Lock()


def _trim():
    while len(_generations) > _GENERATION_LIMIT:
        del _generations[next(iter(_generations))]


def stamp(data, name, ident):
    # A publisher's non-empty string `_did` is kept (the extension tests `_did`
    # for truth).
    # The id uses only characters the delivery-result path accepts.
    if isinstance(data.get('_did'), str) and data['_did']:
        return
    device, inode = ident[0], ident[1]
    data['_did'] = f'legacy-{device}-{inode}-{_generation(name)}'


def _generation(name):
    with _lock:
        return _generations.get(name, 0)


def vacated(name):
    # The unlink is the one event after which a new file can hold the name's
    # old inode.
    with _lock:
        _generations[name] = _generations.get(name, 0) + 1
        _trim()
