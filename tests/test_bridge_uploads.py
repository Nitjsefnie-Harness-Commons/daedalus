#!/usr/bin/env python3
"""Stored files: uploads, screenshots and deletion; most assertions are
refusals."""
import base64
import http.client
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _bridge import BRIDGE_ENV, NAME, PNG, TOK  # noqa: E402


def test_upload_list_screenshot_delete(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        payload = {'token': TOK, 'id': 'up1',
                   'data': base64.b64encode(PNG).decode()}
        status, body = _util.post_json(base + '/upload', payload)
        assert status == 200, (status, body)
        assert body['ok'] is True and body['size'] == len(PNG)
        assert (body['path'].startswith('up1/')
                and body['path'].endswith('.png'))
        stored = Path(docroot) / 'uploads' / NAME / body['path']
        assert stored.is_file() and stored.read_bytes() == PNG

        text = b'hello upload'
        payload = {'token': TOK, 'id': 'up1', 'filename': 'note.txt',
                   'data': base64.b64encode(text).decode()}
        status, body = _util.post_json(base + '/upload', payload)
        assert status == 200, (status, body)
        assert (Path(docroot) / 'uploads' / NAME / 'up1' / 'note.txt'
                ).read_bytes() == text

        status, body = _util.get_json(base + f'/upload?token={TOK}')
        assert status == 200 and isinstance(body, list) and len(body) == 2, (
            body)
        names = {e['filename'] for e in body}
        assert names == {'note.txt', stored.name}, names
        entry = next(e for e in body if e['filename'] == 'note.txt')
        assert entry['id'] == 'up1' and entry['size'] == len(text)
        assert entry['path'] == 'up1/note.txt'
        assert isinstance(entry['mtime'], int)

        status, body = _util.get_json(base + f'/upload?token={TOK}&id=up1')
        assert status == 200 and len(body) == 2, body
        status, body = _util.get_json(base + f'/upload?token={TOK}&id=missing')
        assert status == 200 and body == [], body

        status, body = _util.get_json(base + f'/upload?token={TOK}&limit=1')
        assert status == 200, (status, body)
        assert (body['total'] == 2 and body['limit'] == 1
                and body['offset'] == 0)
        assert len(body['items']) == 1
        status, body = _util.get_json(base + f'/upload?token={TOK}&limit=x')
        assert status == 400, status

        status, raw = _util.get(base + f'/screenshot?token={TOK}&id=up1')
        assert status == 200 and raw == PNG, (status, raw[:40])
        status, raw = _util.get(base + f'/screenshot?token={TOK}')
        assert status == 200 and raw == PNG, (status, raw[:40])

        status, body = _util.request(base + '/upload', 'DELETE',
                                     body={'token': TOK, 'id': 'up1',
                                           'filename': 'note.txt'})
        assert status == 200, (status, body)
        assert not (Path(docroot) / 'uploads' / NAME / 'up1' / 'note.txt'
                    ).exists()
        status, body = _util.request(base + '/upload', 'DELETE',
                                     body={'token': TOK, 'id': 'up1'})
        assert status == 200, (status, body)
        assert not (Path(docroot) / 'uploads' / NAME / 'up1').exists()
        status, body = _util.get_json(base + f'/screenshot?token={TOK}')
        assert status == 404, (status, body)
        status, body = _util.request(
            base + '/upload', 'DELETE', body={'token': TOK})
        assert status == 200, (status, body)
        assert not (Path(docroot) / 'uploads' / NAME).exists()
        status, body = _util.request(
            base + '/upload', 'DELETE', body={'token': TOK})
        assert status == 404, (status, body)


def test_upload_validation_and_traversal(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        docroot = Path(docroot)
        good = base64.b64encode(b'x').decode()
        status, body = _util.post_json(
            base + '/upload', {'token': TOK, 'data': good})
        assert status == 400 and body['error'] == 'missing id', (status, body)
        status, body = _util.post_json(
            base + '/upload', {'token': TOK, 'id': 'u'})
        assert status == 400 and body['error'] == 'missing data', (
            status, body)
        status, body = _util.post_json(base + '/upload',
                                       {'token': TOK, 'id': 'u', 'data': 'a'})
        assert status == 400 and body['error'] == 'invalid base64', (
            status, body)

        escapes = [
            {'id': '../x', 'data': good},
            {'id': 'a\\b', 'data': good},
            {'id': 'a/b', 'data': good},
            {'id': 'u', 'data': good, 'filename': '../evil.txt'},
            {'id': 'u', 'data': good, 'filename': '..\\evil.txt'},
            {'id': 'u', 'data': good, 'filename': 'sub/f.txt'},
        ]
        for fields in escapes:
            status, body = _util.post_json(
                base + '/upload', {'token': TOK, **fields})
            assert status == 400, (fields, status, body)
            assert body['error'] == 'invalid path component', body
        # Token traversal is rejected at dispatch, before the handler.
        status, body = _util.post_json(base + '/upload',
                                       {'token': 'a/b', 'id': 'u',
                                        'data': good})
        assert status == 400 and body['error'] == 'bad token', (status, body)

        # tmp held only docroot/ before the test and must still: nothing
        # written outside it.
        assert os.listdir(tmp) == ['docroot'], os.listdir(tmp)
        uploads = docroot / 'uploads'
        created = [str(p.relative_to(uploads)) for p in uploads.rglob('*')] \
            if uploads.is_dir() else []
        assert created == [], created


def test_upload_path_component_byte_boundaries(tmp):
    """Upload ids and filenames are capped by encoded bytes, not characters."""
    data = base64.b64encode(b'edge').decode()
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        status, body = _util.post_json(
            base + '/upload', {'token': TOK, 'id': 'i' * 256,
                               'filename': 'edge.bin', 'data': data})
        assert status == 400, (status, body)

        boundary_id = 'i' * 240
        status, body = _util.post_json(
            base + '/upload', {'token': TOK, 'id': boundary_id,
                               'filename': 'edge.bin', 'data': data})
        assert status == 200, (status, body)
        assert (docroot / 'uploads' / NAME / boundary_id
                / 'edge.bin').is_file()

        boundary_filename = 'é' * 120
        status, body = _util.post_json(
            base + '/upload', {'token': TOK, 'id': 'encoded-boundary',
                               'filename': boundary_filename, 'data': data})
        assert status == 200, (status, body)
        assert (docroot / 'uploads' / NAME / 'encoded-boundary'
                / boundary_filename).is_file()

        for fields in (
                {'id': 'i' * 241, 'filename': 'edge.bin'},
                {'id': 'encoded-over', 'filename': 'é' * 121}):
            status, body = _util.post_json(
                base + '/upload', {'token': TOK, **fields, 'data': data})
            assert status == 400, (fields, status, body)


def test_delete_upload_path_component_byte_boundaries(tmp):
    data = base64.b64encode(b'edge').decode()
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        status, body = _util.request(
            base + '/upload', 'DELETE',
            body={'token': TOK, 'id': 'i' * 256})
        assert status == 400, (status, body)

        boundary_id = 'i' * 240
        status, body = _util.post_json(
            base + '/upload', {'token': TOK, 'id': boundary_id,
                               'filename': 'edge.bin', 'data': data})
        assert status == 200, (status, body)
        status, body = _util.request(
            base + '/upload', 'DELETE',
            body={'token': TOK, 'id': boundary_id})
        assert status == 200, (status, body)

        boundary_filename = 'f' * 240
        status, body = _util.post_json(
            base + '/upload', {'token': TOK, 'id': 'delete-file',
                               'filename': boundary_filename, 'data': data})
        assert status == 200, (status, body)
        status, body = _util.request(
            base + '/upload', 'DELETE',
            body={'token': TOK, 'id': 'delete-file',
                  'filename': boundary_filename})
        assert status == 200, (status, body)

        for fields in (
                {'id': 'i' * 241},
                {'id': 'delete-file', 'filename': 'f' * 241}):
            status, body = _util.request(
                base + '/upload', 'DELETE', body={'token': TOK, **fields})
            assert status == 400, (fields, status, body)


def test_delete_upload_validation(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        for fields in ({'id': '../x'}, {'id': 'u', 'filename': 'a\\b'},
                       {'id': 'u', 'filename': 'a/b'}):
            status, body = _util.request(base + '/upload', 'DELETE',
                                         body={'token': TOK, **fields})
            assert status == 400, (fields, status, body)
            assert json.loads(body)['error'] == 'invalid path component'
        status, body = _util.request(base + '/upload', 'DELETE',
                                     body={'token': TOK, 'id': 'ghost'})
        assert status == 404, (status, body)
        assert json.loads(body)['error'] == 'id not found'
        assert os.listdir(tmp) == ['docroot'], os.listdir(tmp)
        uploads = Path(docroot) / 'uploads'
        assert list(uploads.iterdir()) == [], list(uploads.iterdir())


def test_a_filename_without_an_id_deletes_nothing(tmp):
    """Naming only a filename must not fall through to deleting the token's
    whole namespace."""
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        for upload_id, name in (('alpha', 'one.txt'), ('beta', 'two.txt')):
            status, body = _util.post_json(base + '/upload', {
                'token': TOK, 'id': upload_id, 'filename': name,
                'data': base64.b64encode(b'keep me').decode()})
            assert status == 200, (status, body)

        status, body = _util.request(
            base + '/upload', 'DELETE',
            body={'token': TOK, 'filename': 'one.txt'})
        assert status == 400, (status, body)

        root = Path(docroot) / 'uploads' / NAME
        assert (root / 'alpha' / 'one.txt').is_file(), sorted(root.rglob('*'))
        assert (root / 'beta' / 'two.txt').is_file(), sorted(root.rglob('*'))


def test_an_unhashable_upload_format_is_refused_not_dropped(tmp):
    """`[] in SCREENSHOT_TYPES` raises TypeError, which killed the request
    thread instead of answering 400."""
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        for value in ([], {}, ['png'], 5, None, True):
            status, body = _util.post_json(base + '/upload', {
                'token': TOK, 'id': 'fmt', 'filename': 'shot.png',
                'data': base64.b64encode(PNG).decode(), 'format': value})
            assert status == 400, (value, status, body)
            assert body == {'error': 'unsupported format'}, (value, body)
        # Health check: no request thread was lost.
        status, body = _util.get_json(base + '/health')
        assert status == 200 and body['ok'] is True, (status, body)


def test_an_upload_path_that_escapes_through_a_symlink_is_refused(tmp):
    """`unsafe_component` checks one string's shape, so a symlink out of the
    token directory passes it; the containment check on the result must
    refuse."""
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        status, _ = _util.post_json(base + '/upload', {
            'token': TOK, 'id': 'real', 'filename': 'keep.txt',
            'data': base64.b64encode(b'inside').decode()})
        assert status == 200, status

        outside = Path(docroot) / 'outside'
        outside.mkdir()
        secret = outside / 'secret.txt'
        secret.write_text('do not delete me', encoding='utf-8')
        token_dir = Path(docroot) / 'uploads' / NAME
        try:
            (token_dir / 'escape').symlink_to(
                outside, target_is_directory=True)
        except (OSError, NotImplementedError) as why:
            _util.skip(f'this filesystem will not hold a symlink: {why}')

        status, raw = _util.request(
            base + '/upload', 'DELETE',
            body=json.dumps({'token': TOK, 'id': 'escape',
                             'filename': 'secret.txt'}).encode(),
            headers={'Content-Type': 'application/json'})
        assert (status, json.loads(raw).get('error')) == (
            400, 'invalid path component'), (status, raw)
        assert secret.is_file(), 'the file outside the namespace was removed'
        assert secret.read_text(encoding='utf-8') == 'do not delete me'

        # The ordinary path still works, so the guard is not simply refusing.
        status, raw = _util.request(
            base + '/upload', 'DELETE',
            body=json.dumps({'token': TOK, 'id': 'real',
                             'filename': 'keep.txt'}).encode(),
            headers={'Content-Type': 'application/json'})
        assert status == 200, (status, raw)


def test_upload_pagination_bounds_the_work_not_only_the_answer(tmp):
    """A page of one must not stat every file in the namespace."""
    # sitecustomize counts every os.stat under uploads, measuring what the
    # handler did.
    fault_dir = Path(tmp) / 'stat-counter'
    fault_dir.mkdir()
    counts = Path(tmp) / 'stat-calls'
    (fault_dir / 'sitecustomize.py').write_text(
        'import os\n'
        '_real = os.stat\n'
        '_log = open(os.environ["STAT_LOG"], "ab", buffering=0)\n'
        'def _counted(path, *args, **kwargs):\n'
        '    try:\n'
        '        if "uploads" in os.fspath(path):\n'
        '            _log.write(b".")\n'
        '    except TypeError:\n'
        '        pass\n'
        '    return _real(path, *args, **kwargs)\n'
        'os.stat = _counted\n',
        encoding='utf-8')
    env = {**BRIDGE_ENV,
           'PYTHONPATH': str(fault_dir), 'STAT_LOG': str(counts)}
    ids, per_id = 4, 15
    with _util.bridge(tmp, env=env) as (base, _docroot):
        for id_index in range(ids):
            for file_index in range(per_id):
                status, _ = _util.post_json(base + '/upload', {
                    'token': TOK, 'id': f'batch{id_index}',
                    'filename': f'file{file_index}.txt',
                    'data': base64.b64encode(b'x').decode()})
                assert status == 200, status

        before = counts.stat().st_size
        query = urllib.parse.urlencode({'token': TOK, 'limit': 1, 'offset': 0})
        status, body = _util.get_json(f'{base}/upload?{query}')
        after = counts.stat().st_size
    assert status == 200, (status, body)
    assert body['total'] == ids * per_id, body
    assert len(body['items']) == 1, body

    stats = after - before
    # One per id directory to order them, one for the file being described.
    assert stats <= ids + 4, (
        f'listing one upload cost {stats} stats over {ids * per_id} files')


def test_upload_pagination_is_validated_before_the_directory_is_looked_at(tmp):
    """limit and offset are parsed before the missing-directory shortcut, so
    malformed values are refused on an empty data root too."""
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        malformed = base + '/upload?' + urllib.parse.urlencode(
            {'token': TOK, 'limit': 'not-an-int'})
        status, body = _util.get_json(malformed)
        assert status == 400, (status, body)

        status, body = _util.get_json(
            base + '/upload?' + urllib.parse.urlencode(
                {'token': TOK, 'limit': 17, 'offset': 9, 'id': 'absent'}))
        assert status == 200, (status, body)
        assert body == {'items': [], 'total': 0, 'limit': 17, 'offset': 9}, (
            body)

        status, _ = _util.post_json(base + '/upload', {
            'token': TOK, 'id': 'up1',
            'data': base64.b64encode(PNG).decode()})
        assert status == 200, status
        status, body = _util.get_json(malformed)
        assert status == 400, (status, body)


def test_a_screenshot_path_serves_the_file_that_result_named(tmp):
    """Screenshot ids are reused (`_ss` is the default), so the newest file
    under an id may belong to another capture; a named path must serve its
    own."""
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        for name, payload in (('capture-a.png', PNG + b'-A'),
                              ('capture-b.png', PNG + b'-B')):
            status, body = _util.post_json(base + '/upload', {
                'token': TOK, 'id': '_ss', 'filename': name,
                'data': base64.b64encode(payload).decode()})
            assert status == 200, (status, body)
            assert body['path'] == f'_ss/{name}', body
        # Explicit mtimes: a same-millisecond tie would be decided by directory
        # order.
        shot_dir = docroot / 'uploads' / NAME / '_ss'
        os.utime(shot_dir / 'capture-a.png', (1_700_000_000, 1_700_000_000))
        os.utime(shot_dir / 'capture-b.png', (1_700_000_100, 1_700_000_100))

        status, newest = _util.get(base + f'/screenshot?token={TOK}&id=_ss')
        assert status == 200 and newest == PNG + b'-B', (status, newest[:32])
        for name, payload in (('capture-a.png', PNG + b'-A'),
                              ('capture-b.png', PNG + b'-B')):
            named = urllib.parse.urlencode(
                {'token': TOK, 'path': f'_ss/{name}'})
            status, served = _util.get(f'{base}/screenshot?{named}')
            assert status == 200 and served == payload, (
                name, status, served[:32])
        # Token-led form that stored results can still carry.
        legacy = urllib.parse.urlencode(
            {'token': TOK, 'path': f'{TOK}/_ss/capture-a.png'})
        status, served = _util.get(f'{base}/screenshot?{legacy}')
        assert status == 200 and served == PNG + b'-A', (status, served[:32])


def test_a_screenshot_path_cannot_leave_its_own_token(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        status, body = _util.post_json(base + '/upload', {
            'token': TOK, 'id': 'mine', 'filename': 'shot.png',
            'data': base64.b64encode(PNG).decode()})
        assert status == 200, (status, body)
        (docroot / 'uploads' / 'othertok' / 'theirs').mkdir(parents=True)
        (docroot / 'uploads' / 'othertok' / 'theirs' / 'shot.png').write_bytes(
            PNG + b'-THEIRS')
        (docroot / 'uploads' / NAME / 'mine' / 'notes.txt').write_bytes(b't')

        for path, expected in (
                ('../othertok/theirs/shot.png', 400),
                (f'{TOK}/../othertok/theirs/shot.png', 400),
                ('othertok/theirs/shot.png', 404),
                (f'{TOK}/mine/notes.txt', 404),
                (f'{TOK}/mine/absent.png', 404)):
            query = urllib.parse.urlencode({'token': TOK, 'path': path})
            status, body = _util.get(f'{base}/screenshot?{query}')
            assert status == expected, (path, status, body[:120])


def test_every_accepted_screenshot_format_can_be_served_back(tmp):
    """The upload route and /screenshot discovery share one suffix list; walk
    every accepted format."""
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        for index, fmt in enumerate(('png', 'jpeg', 'jpg', 'webp')):
            upload_id = f'shot{index}'
            status, body = _util.post_json(base + '/upload', {
                'token': TOK, 'id': upload_id,
                'data': base64.b64encode(PNG).decode(), 'format': fmt})
            assert status == 200, (fmt, status, body)
            query = urllib.parse.urlencode({'token': TOK, 'id': upload_id})
            request = urllib.request.Request(base + '/screenshot?' + query)
            with urllib.request.urlopen(request, timeout=10) as reply:
                served = reply.read()
                content_type = reply.headers.get('Content-Type')
            assert served == PNG, (fmt, len(served))
            assert content_type and content_type.startswith('image/'), (
                fmt, content_type)


def test_result_upload_delete_filesystem_errors_are_answered(tmp):
    fault_dir = Path(tmp) / 'path-fault-injection'
    fault_dir.mkdir()
    (fault_dir / 'sitecustomize.py').write_text(
        'import pathlib\n'
        'import shutil\n'
        '_real_write_bytes = pathlib.Path.write_bytes\n'
        'def _fail_storage_write(path, data):\n'
        '    if path.parent.name == "results":\n'
        '        raise OSError("injected result write failure")\n'
        '    if path.name.startswith(".fault.bin."):\n'
        '        raise OSError("injected upload write failure")\n'
        '    return _real_write_bytes(path, data)\n'
        'pathlib.Path.write_bytes = _fail_storage_write\n'
        '_real_rmtree = shutil.rmtree\n'
        'def _fail_upload_delete(path, *args, **kwargs):\n'
        '    if pathlib.Path(path).name == "delete-fault":\n'
        '        raise OSError("injected upload delete failure")\n'
        '    return _real_rmtree(path, *args, **kwargs)\n'
        'shutil.rmtree = _fail_upload_delete\n',
        encoding='utf-8')
    data = base64.b64encode(b'edge').decode()
    with _util.bridge(
            tmp, env={**BRIDGE_ENV,
                      'PYTHONPATH': str(fault_dir)}) as (base, docroot):
        delete_dir = docroot / 'uploads' / NAME / 'delete-fault'
        delete_dir.mkdir(parents=True)
        (delete_dir / 'kept.bin').write_bytes(b'kept')

        calls = (
            lambda: _util.post_json(
                base + '/result',
                {'token': TOK, 'tabId': 'ordinary-tab', 'id': 'fault',
                 'result': 'x'}),
            lambda: _util.post_json(
                base + '/upload',
                {'token': TOK, 'id': 'ordinary-id', 'filename': 'fault.bin',
                 'data': data}),
            lambda: _util.request(
                base + '/upload', 'DELETE',
                body={'token': TOK, 'id': 'delete-fault'}),
        )
        statuses = []
        for call in calls:
            try:
                statuses.append(call()[0])
            except http.client.RemoteDisconnected:
                statuses.append('dropped')

        status, health = _util.get_json(base + '/health')
        assert status == 200 and health['ok'] is True, (status, health)
        assert statuses == [500, 500, 500], statuses
        assert delete_dir.is_dir() and (delete_dir / 'kept.bin').is_file()


def _fetch(url, headers):
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:
            return (reply.status, reply.read(),
                    reply.headers.get('Content-Type'))
    except urllib.error.HTTPError as refusal:
        return (refusal.code, refusal.read(),
                refusal.headers.get('Content-Type'))


def test_an_upload_path_serves_that_file_to_a_header_credential(tmp):
    """The selector is relative to the Bearer credential's namespace, so the
    token never enters a request target (browser history, proxy logs)."""
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        text = b'plain words'
        files = (('note.txt', text, 'text/plain'),
                 ('shot.png', PNG, 'image/png'),
                 ('blob.bin', b'\x00\x01', 'application/octet-stream'))
        for name, payload, _mime in files:
            status, body = _util.post_json(base + '/upload', {
                'token': TOK, 'id': 'dl', 'filename': name,
                'data': base64.b64encode(payload).decode()})
            assert status == 200, (name, status, body)
        # Another namespace holds the same `<id>/<file>`: the caller's file
        # must answer.
        theirs = docroot / 'uploads' / 'othertok' / 'dl'
        theirs.mkdir(parents=True)
        (theirs / 'note.txt').write_bytes(b'theirs')
        bearer = {'Authorization': f'Bearer {TOK}'}
        for name, payload, mime in files:
            query = urllib.parse.urlencode({'path': f'dl/{name}'})
            status, served, content_type = _fetch(
                f'{base}/upload?{query}', bearer)
            assert (status, served) == (200, payload), (
                name, status, served[:64])
            assert content_type == mime, (name, content_type)

        query = urllib.parse.urlencode(
            {'path': 'dl/note.txt', 'id': 'dl', 'limit': 1})
        status, served, content_type = _fetch(
            f'{base}/upload?{query}', bearer)
        assert (status, served, content_type) == (
            200, text, 'text/plain'), (status, served[:64], content_type)

        # A token-led path is refused: a request target carrying the token is
        # what this route exists to end.
        for path, expected in (
                ('../othertok/dl/note.txt', 400),
                ('dl/absent.txt', 404),
                (f'{TOK}/dl/note.txt', 400),
                ('othertok/dl/note.txt', 400),
                ('note.txt', 400)):
            query = urllib.parse.urlencode({'path': path})
            status, body, _ = _fetch(f'{base}/upload?{query}', bearer)
            assert status == expected, (path, status, body[:120])

        status, body = _util.get_json(base + f'/upload?token={TOK}&id=dl')
        assert status == 200 and len(body) == 3, (status, body)


def test_the_credential_stays_inside_the_bridge(tmp):
    """POST /upload logs the token-free path; stored results (slot file and
    delivery copy) omit the token."""
    served = []
    with _util.bridge(tmp, env=BRIDGE_ENV, output=served) as (base, docroot):
        status, body = _util.post_json(base + '/upload', {
            'token': TOK, 'id': 'shot',
            'data': base64.b64encode(PNG).decode()})
        assert status == 200, (status, body)
        assert body['path'].startswith('shot/'), body
        result = {'token': TOK, 'tabId': 't1', 'id': 'x', 'result': '1',
                  'error': None, 'ts': 1, '_did': 'cred-e2e-1'}
        status, body = _util.post_json(base + '/result', result)
        assert status == 200 and body == {'ok': True}, (status, body)

        res_dir = Path(docroot) / 'results'
        stored = json.loads(
            (res_dir / f'{NAME}_t1.json').read_text(encoding='utf-8'))
        delivery = json.loads(
            (res_dir / 'deliveries' / f'{NAME}_t1' / 'cred-e2e-1.json')
            .read_text(encoding='utf-8'))
        assert 'token' not in stored, stored
        assert 'token' not in delivery, delivery
        assert not [line for line in served if TOK in line], served
