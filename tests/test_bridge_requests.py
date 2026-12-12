#!/usr/bin/env python3
"""What the bridge does with a request before any route sees it."""
import http.client
import io
import json
import select
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _daedalus_env  # noqa: E402
import _util  # noqa: E402
from _bridge import (BRIDGE_ENV, TOK, raw_request, read_answer,  # noqa: E402
                     stalled_request)
from _segments import JOB_HEADER, SIG_HEADER, mint_job, seg_job  # noqa: E402

JSON_ROUTES = (('POST', '/result'), ('PUT', '/command'), ('DELETE', '/upload'))


def answer_json(resp):
    return json.loads(resp.split(b'\r\n\r\n', 1)[1])


def test_unknown_paths_404(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        status, body = _util.get_json(base + '/nope')
        assert status == 404 and body['error'] == 'not found', (status, body)
        status, body = _util.post_json(base + '/nope', {'token': TOK})
        assert status == 404, (status, body)
        status, body = _util.request(
            base + '/nope', 'PUT', body={'token': TOK})
        assert status == 404, status
        status, body = _util.request(
            base + '/nope', 'DELETE', body={'token': TOK})
        assert status == 404, status
        status, body = _util.request(
            base + '/result', 'POST', body=b'{not json')
        assert status == 400, status
        assert json.loads(body)['error'] == 'invalid JSON body'
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        payload = b'x' * 8192
        status, body = _util.request(
            base + '/nope', 'PUT', body=payload,
            headers={'Content-Type': 'application/octet-stream'})
        assert status == 404, (status, body)
        assert json.loads(body)['error'] == 'not found', body

        status, body = _util.get_json(base + '/health')
        assert status == 200 and body['ok'] is True, (status, body)


def test_a_malformed_absolute_form_target_is_refused_not_dropped(tmp):
    # `GET http://[ HTTP/1.1` makes urlparse raise ValueError; uncaught, the
    # client saw the connection close with zero response bytes.
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        for method in ('GET', 'POST', 'PUT'):
            resp = raw_request(
                base,
                (f'{method} http://[ HTTP/1.1\r\nHost: x\r\n'
                 'Content-Type: application/json\r\n'
                 'Content-Length: 0\r\n\r\n').encode())
            assert resp.startswith(b'HTTP/1.0 400'), (
                f'{method} did not answer 400: {resp[:80]!r}')
            assert answer_json(resp) == {
                'error': 'invalid request target'}, resp
        health_status, health = _util.get_json(base + '/health')
        assert health_status == 200 and health['ok'] is True, (
            health_status, health)


def test_every_pre_body_refusal_drains_to_the_bound(tmp):
    with _daedalus_env.isolated({'DAEDALUS_DIR': tmp, 'DAEDALUS_PORT': '0'}):
        server = _util.load(_util.ROOT / 'server.py', 'drain_server')
    bound = 64 * 1024
    refusals = (
        ('POST', 'http://[', (), 'invalid request target'),
        ('PUT', 'http://[', (), 'invalid request target'),
        ('PUT', '/nope', (), 'not found'),
        ('POST', '/result', (('Content-Length', str(64 * 1024 * 1024 + 1)),),
         'request body too large'),
        ('POST', '/segment?sig=a&sig=b', (), 'duplicate sig'),
        ('POST', '/segment', ((SIG_HEADER, 'a'), (SIG_HEADER, 'b')),
         'duplicate segment capability header'),
        ('POST', '/segment?sig=a', ((JOB_HEADER, 'j'), (JOB_HEADER, 'j')),
         f'duplicate {JOB_HEADER} header'),
        ('POST', '/segment?sig=a', (), 'missing job or seg'),
        *((method, path, (), 'unauthorized') for method, path in JSON_ROUTES))
    replies = []
    for verb, target, carriers, error in refusals:
        handler = server.Handler.__new__(server.Handler)
        handler.headers = http.client.HTTPMessage()
        for name, value in (*carriers, ('Content-Length', str(bound + 1))):
            if not (name == 'Content-Length' and name in handler.headers):
                handler.headers[name] = value
        handler.path = handler.requestline = target
        handler.request_version, handler.wfile = 'HTTP/1.0', io.BytesIO()
        # One byte past the bound, so a read beyond the drain fails too.
        handler.rfile = io.BytesIO(bytes(bound + 1))
        getattr(handler, 'do_' + verb)()
        replies.append((verb, target, error, handler.rfile.tell(),
                        answer_json(handler.wfile.getvalue())))
    assert all(read == bound and body == {'error': error}
               for _verb, _target, error, read, body in replies), replies


def test_request_body_cap_applies_to_every_body_reader(tmp):
    segment_job = seg_job()
    with _util.bridge(
            tmp, env={**BRIDGE_ENV, 'DAEDALUS_MAX_BODY_SIZE': '8'}
    ) as (base, docroot):
        cases = (
            ('POST', '/result', {'Content-Type': 'application/json'}),
            ('POST', f'/segment?job={segment_job}&seg=1&total=1',
             {'Content-Type': 'application/octet-stream'}),
            ('DELETE', '/upload', {'Content-Type': 'application/json'}),
            ('PUT', '/command', {'Content-Type': 'application/json'}),
        )
        for method, path, headers in cases:
            status, body = _util.request(
                base + path, method, body=b'x' * 9, headers=headers)
            assert status == 413, (method, path, status, body)
        assert not (Path(docroot) / 'segments' / segment_job).exists(), \
            'oversized segment body was written'


def test_a_negative_content_length_does_not_bypass_the_body_cap(tmp):
    job = seg_job()
    with _util.bridge(
            tmp, env={**BRIDGE_ENV, 'DAEDALUS_MAX_BODY_SIZE': '4096'}
    ) as (base, docroot):
        _, minted = mint_job(base, TOK, job)
        over_cap = b'x' * 8192
        resp = raw_request(
            base,
            (f'POST /segment?job={job}&seg=1&total=1'
             f'&sig={minted["sig"]} HTTP/1.0\r\n'
             'Host: x\r\nContent-Type: application/octet-stream\r\n'
             'Content-Length: -1\r\n\r\n').encode() + over_cap)
        assert resp.startswith(b'HTTP/1.0 400'), resp[:120]
        assert answer_json(resp) == {'error': 'invalid Content-Length'}, resp
        written = list((Path(docroot) / 'segments' / job).rglob('*'))
        assert written == [], (
            f'a negative Content-Length still wrote: {written}')
        resp = raw_request(
            base,
            b'POST /result HTTP/1.0\r\nHost: x\r\n'
            b'Content-Type: application/json\r\n'
            b'Content-Length: -1\r\n\r\n'
            b'{"token": "httptok", "id": "x", "result": 1}')
        assert resp.startswith(b'HTTP/1.0 400'), resp[:120]
        assert answer_json(resp) == {'error': 'invalid Content-Length'}, resp

    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        for method, path in JSON_ROUTES:
            resp = raw_request(
                base,
                (f'{method} {path} HTTP/1.0\r\nHost: x\r\n'
                 'Content-Type: application/json\r\n'
                 'Content-Length: notanumber\r\n\r\n{}').encode())
            assert resp.startswith(b'HTTP/1.0 400'), (
                f'{method} {path} did not answer 400: {resp[:80]!r}')
            assert answer_json(resp) == {
                'error': 'invalid Content-Length'}, resp

    payload = b'x' * 16384
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        for declared in ('notanumber', '-1'):
            resp, reset = _refused_exchange(
                base,
                (f'POST /result HTTP/1.0\r\nHost: x\r\n'
                 'Content-Type: application/json\r\n'
                 f'Content-Length: {declared}\r\n\r\n').encode() + payload)
            assert resp.startswith(b'HTTP/1.0 400'), (
                declared, reset, resp[:120])
            assert answer_json(resp) == {
                'error': 'invalid Content-Length'}, (declared, reset, resp)
        status, health = _util.get_json(base + '/health')
        assert status == 200 and health['ok'] is True, (status, health)


def _refused_exchange(base, request_bytes):
    # Unlike raw_request, which treats a reset as the end of the answer, this
    # returns the reset so tests can show it as failure context.
    port = int(base.rsplit(':', 1)[1])
    chunks = []
    reset = None
    with socket.create_connection(('127.0.0.1', port), timeout=10) as sock:
        try:
            sock.sendall(request_bytes)
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            # A reset during the send is expected; what arrived is still read.
            pass
        sock.settimeout(3)
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                break
            except ConnectionError as exc:
                reset = exc
                break
            if not chunk:
                break
            chunks.append(chunk)
    return b''.join(chunks), reset


def test_an_incomplete_body_never_holds_a_request_worker(tmp):
    # The peer authenticates: an unauthenticated one never reaches the body
    # read, so this deadline is what bounds the stalled-body case.
    with _util.bridge(
            tmp, env={**BRIDGE_ENV,
                      'DAEDALUS_REQUEST_TIMEOUT': '2'}) as (base, _docroot):
        sock = stalled_request(base)
        try:
            started = time.time()
            answer = read_answer(sock, 30)
            elapsed = time.time() - started
        finally:
            sock.close()
        assert answer.startswith(b'HTTP/1.0 408'), answer[:120]
        assert elapsed < 20, elapsed
        status, body = _util.get_json(base + '/health')
        assert status == 200 and body['ok'] is True, (status, body)


_SHORT_ERROR = {'error': 'request body shorter than Content-Length'}


def _segment_post(base, job, declared, sent):
    # The write side is half-closed after the send, so the bridge's read hits
    # EOF instead of stalling to the request deadline.
    sig = mint_job(base, TOK, job)[1]['sig']
    resp = raw_request(
        base,
        (f'POST /segment?job={job}&seg=0&total=1&sig={sig} HTTP/1.0\r\n'
         'Host: x\r\nContent-Type: application/octet-stream\r\n'
         f'Content-Length: {declared}\r\n\r\n').encode() + sent)
    return resp, sig


def test_a_short_segment_body_is_answered_a_bad_request(tmp):
    job = seg_job()
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        resp, _sig = _segment_post(base, job, 1000, b'0123456789')
        assert resp.startswith(b'HTTP/1.0 400'), resp[:120]
        assert answer_json(resp) == _SHORT_ERROR, resp


def test_a_short_segment_body_publishes_nothing(tmp):
    job = seg_job()
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        _segment_post(base, job, 1000, b'0123456789')
        seg_dir = Path(docroot) / 'segments' / job
        assert sorted(path.name for path in seg_dir.iterdir()) == [], (
            'the short body was published')


def test_a_short_segment_body_is_not_reported_done(tmp):
    job = seg_job()
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        _resp, sig = _segment_post(base, job, 1000, b'0123456789')
        status, payload = _util.get_json(
            base + f'/segment-status?job={job}&sig={sig}')
        assert (status, payload) == (200, {'done': [], 'count': 0}), payload


def test_a_short_segment_body_leaves_the_job_record_at_zero(tmp):
    job = seg_job()
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        _segment_post(base, job, 1000, b'0123456789')
        record = json.loads(
            (Path(docroot) / 'segments' / f'{job}.json').read_text(
                encoding='utf-8'))
        assert (record['stored_count'], record['stored_bytes']) == (0, 0), (
            record)


def test_a_complete_segment_body_still_stores(tmp):
    for body in (b'ab' * 500, b''):
        job = seg_job()
        with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
            resp, sig = _segment_post(base, job, len(body), body)
            assert resp.startswith(b'HTTP/1.0 200'), resp[:120]
            assert answer_json(resp) == {'ok': True}, resp
            stored = Path(docroot) / 'segments' / job / '000000.ts'
            assert stored.read_bytes() == body
            status, payload = _util.get_json(
                base + f'/segment-status?job={job}&sig={sig}')
            assert (status, payload) == (
                200, {'done': [0], 'count': 1}), payload


def test_a_short_json_body_is_refused_before_parsing(tmp):
    for identity, complete in (('short-body', False),
                               ('complete-prefix', True)):
        with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
            body = json.dumps(
                {'token': TOK, 'id': identity, 'result': {'n': 1}}).encode()
            resp = raw_request(
                base,
                b'POST /result HTTP/1.0\r\nHost: x\r\n'
                b'Content-Type: application/json\r\n'
                b'Content-Length: '
                + str(len(body) + int(complete)).encode() + b'\r\n\r\n'
                + (body if complete else body[:8]))
            assert resp.startswith(b'HTTP/1.0 400'), resp[:120]
            assert answer_json(resp) == _SHORT_ERROR, resp
            status, slot = _util.get_json(base + '/result?token=' + TOK)
            assert (status, slot) == (200, {'pending': True}), (status, slot)


def _settled(socks, timeout, grace=1.0):
    # `timeout` is for the first settlement, the rest get `grace` after it:
    # "held" only means "nothing arrived in a while", and waiting per socket
    # would cost that wait once per connection.
    pending, closed, answered = list(socks), [], []
    deadline = time.time() + timeout
    while pending:
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        ready, _, _ = select.select(pending, [], [], remaining)
        if not ready:
            break
        for sock in ready:
            pending.remove(sock)
            try:
                data = sock.recv(65536)
            except ConnectionError:
                data = b''
            (answered if data else closed).append(sock)
        deadline = min(deadline, time.time() + grace)
    return closed, answered, pending


def test_request_workers_are_capped_rather_than_grown_per_connection(tmp):
    # Which connection is refused is not fixed: the fixture's /health worker
    # may still hold a slot when the first arrives, so the second is refused.
    # The asserts therefore ask only that someone is refused and the rest held.
    with _util.bridge(
            tmp, env={**BRIDGE_ENV, 'DAEDALUS_MAX_REQUEST_WORKERS': '2',
                      'DAEDALUS_REQUEST_TIMEOUT': '30'}) as (base, _docroot):
        opened = [stalled_request(base) for _ in range(3)]
        try:
            closed, answered, held = _settled(opened, 10)
            assert not answered, 'a stalled body was answered, not held'
            assert closed, 'no connection was refused at the worker cap'
            assert held, 'the cap refused every connection'
        finally:
            for sock in opened:
                sock.close()
        deadline = time.time() + 10
        while True:
            try:
                status, body = _util.get_json(base + '/health')
            except OSError as exc:  # the last worker may not be released yet
                status, body = 0, exc
            if status == 200:
                break
            assert time.time() < deadline, (status, body)
        assert body['ok'] is True, body


def test_recursive_json_is_refused_on_every_body_verb_before_authentication(
        tmp):
    payload = (b'{"token":"wrongtoken","value":'
               + b'[' * 10000 + b'0' + b']' * 10000 + b'}')
    assert len(payload) == 20032
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        replies = []
        for method, path in JSON_ROUTES:
            try:
                status, raw = _util.request(
                    base + path, method, body=payload,
                    headers={'Content-Type': 'application/json'})
                error = json.loads(raw).get('error')
            except http.client.RemoteDisconnected:
                status, error = 'dropped', None
            replies.append((method, path, status, error))
            health_status, health = _util.get_json(base + '/health')
            assert health_status == 200 and health['ok'] is True, (
                method, path, health_status, health)

        expected = (400, 'JSON body too deeply nested')
        assert all((status, error) == expected
                   for _method, _path, status, error in replies), replies

    with _util.bridge(
            tmp, env={**BRIDGE_ENV, 'DAEDALUS_MAX_JSON_DEPTH': '4'}
    ) as (base, _d):
        # depth 4 counting the object itself: {"token": [[[0]]]}
        at_limit = (b'{"token":"wrongtoken","value":'
                    + b'[' * 3 + b'0' + b']' * 3 + b'}')
        status, raw = _util.request(
            base + '/result', 'POST', body=at_limit,
            headers={'Content-Type': 'application/json'})
        assert (status, json.loads(raw).get('error')) == (
            401, 'unauthorized'), (status, raw)

        past_limit = (b'{"token":"wrongtoken","value":'
                      + b'[' * 4 + b'0' + b']' * 4 + b'}')
        status, raw = _util.request(
            base + '/result', 'POST', body=past_limit,
            headers={'Content-Type': 'application/json'})
        assert (status, json.loads(raw).get('error')) == (
            400, 'JSON body too deeply nested'), (status, raw)


def test_json_scalars_arrays_and_null_are_refused_on_every_body_verb(tmp):
    values = (('scalar', 1), ('array', []), ('null', None))
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        replies = []
        for shape, value in values:
            encoded = json.dumps(value).encode()
            for method, path in JSON_ROUTES:
                try:
                    status, raw = _util.request(
                        base + path, method, body=encoded,
                        headers={'Content-Type': 'application/json'})
                    error = json.loads(raw).get('error')
                except http.client.RemoteDisconnected:
                    status, error = 'dropped', None
                replies.append((shape, method, status, error))
                health_status, health = _util.get_json(base + '/health')
                assert health_status == 200 and health['ok'] is True, (
                    shape, method, health_status, health)

        assert all(
            status == 400 and error == 'JSON body must be an object'
            for _shape, _method, status, error in replies), replies
