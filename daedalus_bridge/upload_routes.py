"""The upload namespace and the routes that read or write it."""
import base64
import itertools
import os
import pathlib
import shutil
import time

from daedalus_bridge.route_answer import FileAnswer
from daedalus_bridge import atomic_file, path_safety


# One table for what /upload accepts, what /screenshot finds on disk and the
# content type served; separate lists could store a file that /screenshot
# then reports absent.
SCREENSHOT_TYPES = {
    'png': 'image/png',
    'jpeg': 'image/jpeg',
    'jpg': 'image/jpeg',
    'webp': 'image/webp',
}

# One bridge process owns a data root, so a per-process counter suffices.
_name_counter = itertools.count(1)


def screenshot_mime(fmt):
    mime_map = {**SCREENSHOT_TYPES,
                'json': 'application/json', 'txt': 'text/plain'}
    return mime_map.get(fmt, 'application/octet-stream')


def _reserved_name(name):
    return name.casefold().endswith('.tmp')


def stored_uploads(token_dir, upload_id):
    """Every stored file, newest id first and by name within an id.

    os.scandir, not iterdir: the kernel already reports file or directory,
    while pathlib stats each entry. Deciding which entries exist is split from
    describing them so a caller can count everything and stat only what it
    returns. The order must stay stable between requests for pages to mean
    anything.
    """
    if upload_id:
        id_dirs = [path_safety.under(
            token_dir, upload_id, secret=token_dir.name)]
    else:
        try:
            with os.scandir(token_dir) as entries:
                dirs = list(entries)
        except OSError:
            # The token directory can disappear after the route's check.
            return
        dated_dirs = []
        for entry in dirs:
            try:
                if not entry.is_dir():
                    continue
                mtime = os.stat(entry.path).st_mtime
            except OSError:
                # Deletion can race with sorting.
                continue
            dated_dirs.append((pathlib.Path(entry.path), mtime))
        dated_dirs.sort(key=lambda item: item[1], reverse=True)
        id_dirs = [path for path, _mtime in dated_dirs]
    for id_dir in id_dirs:
        try:
            with os.scandir(id_dir) as entries:
                files = list(entries)
        except OSError:
            # Deletion can race with scanning.
            continue
        files.sort(key=lambda entry: entry.name)
        for entry in files:
            try:
                is_file = entry.is_file()
            except OSError:
                # Deletion can race with the type check.
                continue
            if is_file and not _reserved_name(entry.name):
                yield id_dir.name, entry


def list_uploads(upload_dir, token, params):
    """With limit or offset, returns {items, total, limit, offset}; without
    either, a bare array (back-compat)."""
    upload_id = params.get('id', [''])[0]
    limit_p = params.get('limit', [None])[0]
    offset_p = params.get('offset', [None])[0]
    if upload_id and path_safety.unsafe_component(upload_id):
        return 400, {'error': 'invalid path component'}
    # Before the directory is looked at: a malformed query must answer the
    # same whether or not anything has been uploaded.
    paged = limit_p is not None or offset_p is not None
    lim, off = 200, 0
    if paged:
        try:
            lim = int(limit_p) if limit_p is not None else 200
            off = int(offset_p) if offset_p is not None else 0
        except ValueError:
            return 400, {'error': 'invalid limit/offset'}
        lim = max(1, min(lim, 1000))
        off = max(0, off)
    try:
        token_dir = path_safety.under(upload_dir, token, secret=token)
    except ValueError:
        return 400, {'error': 'invalid path component'}
    try:
        token_exists = token_dir.is_dir()
    except OSError:
        # Deletion can race with the directory check.
        token_exists = False
    if not token_exists:
        if paged:
            return 200, {'items': [], 'total': 0,
                         'limit': lim, 'offset': off}
        return 200, []
    # Every stored file is counted (`total` gives the page count); only the
    # page's files are statted, a syscall each.
    window = range(off, off + lim) if paged else None
    results = []
    total = 0
    # stored_uploads re-roots the id under the token directory; refuse an
    # escape as a delete does, not die mid-response.
    try:
        for index, (id_name, entry) in enumerate(
                stored_uploads(token_dir, upload_id)):
            total += 1
            if window is not None and index not in window:
                continue
            try:
                info = os.stat(entry.path)
            except OSError:
                # Deletion can race with pagination.
                continue
            results.append({
                'id': id_name,
                'filename': entry.name,
                'size': info.st_size,
                'mtime': int(info.st_mtime),
                'path': f'{id_name}/{entry.name}',
            })
    except ValueError:
        return 400, {'error': 'invalid path component'}
    if paged:
        return 200, {'items': results, 'total': total,
                     'limit': lim, 'offset': off}
    return 200, results


def store_upload(upload_dir, body):
    """Body: {token, id, data (base64), filename (optional)}.
    Without filename, stored as <token>/<id>/<ms>_<n>.<format>; with it, as
    <token>/<id>/<filename>.
    """
    token = body.get('token', '')
    upload_id = body.get('id', '')
    data_b64 = body.get('data', '')
    filename = body.get('filename', '')
    fmt = body.get('format', 'png')
    # isinstance first: `[] in SCREENSHOT_TYPES` raises TypeError, which would
    # drop the connection instead of answering 400.
    if not isinstance(fmt, str) or fmt not in SCREENSHOT_TYPES:
        return 400, {'error': 'unsupported format'}
    if not upload_id:
        return 400, {'error': 'missing id'}
    if not data_b64:
        return 400, {'error': 'missing data'}
    for val in (token, upload_id, filename):
        if path_safety.unsafe_component(val):
            return 400, {'error': 'invalid path component'}
    # The listing hides `.tmp`; accepted uploads must remain visible.
    if _reserved_name(filename):
        return 400, {'error': 'invalid path component'}
    try:
        raw = base64.b64decode(data_b64, validate=True)
    except Exception:
        return 400, {'error': 'invalid base64'}
    try:
        dest_dir = path_safety.under(
            upload_dir, token, upload_id, secret=token)
        if filename:
            dest = path_safety.under(dest_dir, filename, secret=token)
        else:
            ts = int(time.time() * 1000)
            dest = path_safety.under(
                dest_dir, f'{ts:013d}_{next(_name_counter):06d}.{fmt}',
                secret=token)
    except ValueError:
        return 400, {'error': 'invalid path component'}
    # Same-named writers must not share a temp.
    tmp = dest.with_name(f'.{dest.name}.{next(_name_counter)}.tmp')
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        atomic_file.write_bytes_retrying(tmp, raw)
        atomic_file.replace_atomically(tmp, dest)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            # Cleanup failure must not mask the storage failure.
            pass
        return 500, {'error': 'upload storage failure'}
    size = len(raw)
    del raw  # drop the decoded copy before responding
    # as_posix, not str: str() yields backslashes on Windows, and the wire
    # format must match the listing's forward slashes. Relative to the token
    # directory: the extension forwards this path into the result it posts.
    rel = dest.relative_to(dest.parent.parent).as_posix()
    print(f'[UPLOAD] {rel} ({size} bytes)', flush=True)
    return 200, {'ok': True, 'path': rel, 'size': size}


def delete_upload(upload_dir, body):
    """{token, id, filename} deletes one file, {token, id} one id's files and
    {token} every upload for the token.
    """
    token = body['token']
    upload_id = body.get('id', '')
    filename = body.get('filename', '')
    for val in (upload_id, filename):
        if path_safety.unsafe_component(val):
            return 400, {'error': 'invalid path component'}
    if _reserved_name(filename):
        return 400, {'error': 'invalid path component'}
    # Without an id a filename would fall through to the branch that removes
    # the token's whole namespace and answer success.
    if filename and not upload_id:
        return 400, {'error': 'filename requires id'}
    # `under`, not a join: this removes trees, so where the path ended up
    # matters, not how each component looked.
    try:
        if filename and upload_id:
            target = path_safety.under(
                upload_dir, token, upload_id, filename, secret=token)
            if not target.is_file():
                return 404, {'error': 'file not found'}
            target.unlink()
            print(f'[DELETE] {upload_id}/{filename}', flush=True)
        elif upload_id:
            target = path_safety.under(
                upload_dir, token, upload_id, secret=token)
            if not target.is_dir():
                return 404, {'error': 'id not found'}
            shutil.rmtree(target)
            print(f'[DELETE] {upload_id}/', flush=True)
        else:
            target = path_safety.under(upload_dir, token, secret=token)
            if not target.is_dir():
                return 404, {'error': 'token not found'}
            shutil.rmtree(target)
            print(f'[DELETE] token={token[:8]}/', flush=True)
    except ValueError:
        return 400, {'error': 'invalid path component'}
    except OSError:
        return 500, {'error': 'upload delete failure'}
    return 200, {'ok': True}


def _format_of(path):
    return path.suffix.lstrip('.').lower()


def _stored_file(upload_dir, token, parts, missing):
    """Callers have checked each component; this checks the join, because a
    symlink inside the namespace is made of harmless components. An unknown
    suffix is served as bytes, not refused: browsers download any upload that
    way.
    """
    try:
        target = path_safety.under(upload_dir, token, *parts, secret=token)
    except ValueError:
        return 400, {'error': 'invalid path component'}
    if not target.is_file():
        return 404, {'error': missing}
    return FileAnswer(target, screenshot_mime(_format_of(target)))


def named_file(upload_dir, token, named):
    """The selector is exactly `<id>/<file>`, relative to the credential's
    namespace, as the listing's `path` gives it. The credential travels in the
    Authorization: Bearer header; a token-led selector answers 400 so clients
    are not taught to put it in the query, which a proxy access log records.
    """
    parts = named.split('/')
    if len(parts) != 2 or not all(parts):
        return 400, {'error': 'path must be <id>/<file>'}
    if any(path_safety.unsafe_component(part) for part in parts):
        return 400, {'error': 'invalid path component'}
    if _reserved_name(parts[1]):
        return 400, {'error': 'invalid path component'}
    return _stored_file(upload_dir, token, parts, 'file not found')


def named_upload(upload_dir, token, named):
    """Serve exactly the screenshot a result named, not the newest in its id:
    ids are reused (`_ss` is the default), so the newest file belongs to
    whichever invocation finished last.

    `named` is the upload answer's `path`: `<id>/<file>`, or the legacy
    token-led `<token>/<id>/<file>` that results stored under earlier bridges
    keep using. The leading token must still be the caller's own. Only a
    screenshot type is answered.
    """
    parts = named.split('/')
    if any(path_safety.unsafe_component(part) for part in parts):
        return 400, {'error': 'invalid path component'}
    if len(parts) < 2:
        return 400, {'error': 'path must be <id>/<file>'}
    if len(parts) == 2:
        answer = _stored_file(upload_dir, token, parts, 'no screenshot')
    elif parts[0] != token:
        return 404, {'error': 'no screenshot'}
    else:
        answer = _stored_file(upload_dir, token, parts[1:], 'no screenshot')
    if not isinstance(answer, FileAnswer):
        return answer
    if _format_of(answer.path) not in SCREENSHOT_TYPES:
        return 404, {'error': 'no screenshot'}
    return answer


def latest_screenshot(upload_dir, token, params):
    """Without an id, the latest across all of the token's ids."""
    upload_id = params.get('id', [''])[0]
    if upload_id and path_safety.unsafe_component(upload_id):
        return 400, {'error': 'invalid path component'}
    try:
        token_dir = path_safety.under(upload_dir, token, secret=token)
    except ValueError:
        return 400, {'error': 'invalid path component'}
    try:
        if not token_dir.is_dir():
            return 404, {'error': 'no uploads'}
        search_dirs = ([token_dir / upload_id] if upload_id
                       else sorted(token_dir.iterdir()))
    except OSError:
        # Deletion can race with the token scan.
        return 404, {'error': 'no uploads'}
    latest = None
    latest_mtime = 0
    for d in search_dirs:
        try:
            if not d.is_dir():
                if not token_dir.is_dir():
                    return 404, {'error': 'no uploads'}
                continue
            files = list(d.iterdir())
        except OSError:
            # Deletion can race with the id scan.
            continue
        for f in files:
            if _format_of(f) in SCREENSHOT_TYPES:
                try:
                    mtime = f.stat().st_mtime
                except OSError:
                    # Deletion can race with screenshot selection.
                    continue
                if latest is None or mtime > latest_mtime:
                    latest = f
                    latest_mtime = mtime
    if not latest:
        return 404, {'error': 'no screenshot'}
    return FileAnswer(latest, screenshot_mime(_format_of(latest)))
