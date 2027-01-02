"""Shared fixtures for the bridge HTTP suites."""
import http.client
import json
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402

TOK = 'httptok'
NAME = _util.token_name(TOK)
PNG = b'\x89PNG\r\n\x1a\n' + b'not-really-a-png-but-the-bridge-does-not-care'

# Clears DAEDALUS_TOKEN_OVERRIDE so an ambient override cannot shadow the
# token.
BRIDGE_ENV = {'DAEDALUS_TOKEN': TOK, 'DAEDALUS_TOKEN_OVERRIDE': ''}


def _patch_env(patch_dir, **extra):
    return {**BRIDGE_ENV, 'PYTHONPATH': str(patch_dir), **extra}


def put_command(base, payload):
    return _util.request(base + '/command', 'PUT', body=payload)


def raw_request(base, request_bytes):
    # urllib cannot send a negative or non-numeric Content-Length, so this uses
    # a socket. The write side is half-closed so a handler reading the body to
    # EOF gets it at once instead of waiting on a read timeout.
    port = int(base.rsplit(':', 1)[1])
    chunks = []
    with socket.create_connection(('127.0.0.1', port), timeout=10) as sock:
        try:
            sock.sendall(request_bytes)
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            # The server may refuse and close before the upload finishes; a
            # reset here (ENOTCONN under load) is expected, and an empty read
            # below fails the caller's own assertion.
            pass
        sock.settimeout(3)
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                break
            except ConnectionResetError:
                break  # answered, then reset: the refusal already arrived
            if not chunk:
                break
            chunks.append(chunk)
    return b''.join(chunks)


def stalled_request(base, body_bytes=b'{'):
    # Returns the connected socket for the caller to read and close. The
    # request carries a valid Authorization header because credentials are
    # settled before the body is read: an unauthenticated one would be refused
    # before reaching the read that stalls.
    port = int(base.rsplit(':', 1)[1])
    sock = socket.create_connection(('127.0.0.1', port), timeout=30)
    try:
        sock.sendall(b'POST /result HTTP/1.0\r\n'
                     b'Content-Type: application/json\r\n'
                     b'Authorization: Bearer ' + TOK.encode('ascii') + b'\r\n'
                     b'Content-Length: 1000000\r\n\r\n' + body_bytes)
    except OSError:
        # A refused connection closes with bytes unread, which is a reset, and
        # Windows delivers it during the send. Hand the socket back so the
        # caller's read reports the refusal.
        pass
    return sock


def read_answer(sock, timeout):
    """One answer; b'' where the peer closed without sending one; None where
    nothing arrived inside `timeout`, i.e. the request is still being held.

    A close after unread request bytes arrives as a reset rather than an EOF,
    and Windows spells that abort differently again, so every "closed on me"
    reports the same b''.
    """
    sock.settimeout(timeout)
    chunks = []
    while True:
        try:
            chunk = sock.recv(65536)
        except socket.timeout:
            return b''.join(chunks) if chunks else None
        except ConnectionError:
            break
        if not chunk:
            break
        chunks.append(chunk)
    return b''.join(chunks)


def queue_files(docroot, name):
    qdir = Path(docroot) / 'commands' / name
    if not qdir.is_dir():
        return []
    return sorted(p for p in qdir.iterdir() if p.suffix == '.json')


def stream_response(base, token, tab=None):
    # The 30 s read ceiling only bounds waiting for a frame under load (two
    # suites side by side); it is never what a test asserts.
    port = int(base.rsplit(':', 1)[1])
    path = f'/stream?token={token}'
    if tab is not None:
        path += f'&tab={tab}'
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=30)
    conn.request('GET', path)
    return conn, conn.getresponse()


def read_stream_data(base, token, tab=None, timeout=30):
    # Bounded by next_stream_data's monotonic deadline: keepalives arrive more
    # often than the socket timeout and reset it, so a socket bound alone waits
    # out a lost command for as long as the bridge stays healthy.
    conn, response = stream_response(base, token, tab)
    try:
        assert response.status == 200, response.status
        try:
            return next_stream_data(response, timeout=timeout)
        except AssertionError as failure:
            raise AssertionError(
                f'{failure}: waiting on the stream for '
                f'token={token!r} tab={tab!r}') from failure
    finally:
        response.close()
        conn.close()


def framer(response, served):
    # Attaches the bridge's own log (`served`, the list passed to
    # `_util.bridge(output=...)`) to a timeout: its DELIVERED lines are the
    # only direct evidence for the intermittent #23 "no data frame arrived".
    def frame(what, **kwargs):
        try:
            return next_stream_data(response, **kwargs)
        except AssertionError as failure:
            raise AssertionError(
                f'{what}: {failure}; the bridge said: '
                f'{"".join(served)!r}') from failure

    return frame


# Total ceiling in seconds on repeats one read steps over. It is on the failing
# path only: a healthy stream gets its command within a tick or two. It catches
# a drain that redelivers a legacy file forever instead of writing the queue,
# the regression several suites exist to catch, on a stream that never goes
# quiet enough for a read's own silence bound to fail.
_REDELIVERY_BUDGET_SECONDS = 30


def stub_stream(frames):
    """A response that yields `frames` (raw SSE lines) and then goes quiet like
    a socket, so a reader's rule can be exercised without a bridge."""
    pending = list(frames)

    # Declared classes, not `type(name, (), {})`: the reader walks
    # `response.fp.raw._sock`, and type-built objects lack those attributes.
    class _Socket:
        def __init__(self):
            self.timeout: float | None = None

        def settimeout(self, value):
            self.timeout = value

        def gettimeout(self):
            return self.timeout

    class _Raw:
        def __init__(self):
            self._sock = _Socket()

    class _File:
        def __init__(self):
            self.raw = _Raw()

    class _Stub:
        def __init__(self):
            self.fp = _File()

        def readline(self):
            if pending:
                return pending.pop(0)
            time.sleep(self.fp.raw._sock.gettimeout() or 10)
            raise socket.timeout('the stub carried nothing more')

    return _Stub()


def frame_reader(response, served):
    """Read frames from one stream, skipping redeliveries by `_did`.

    The bridge's drain is at-least-once: a command file it cannot remove is
    delivered again by the next scan. The extension's ledger skips the repeat
    on `_did`, so a reader standing in for it must too, or every read after one
    repeat is a frame out.

    The caller owns the returned reader because its `seen` set must outlive a
    single read. The same set serves `prove_scan`'s two-frame form.

    An empty or non-string `_did` is not a delivery id: the frame is returned
    unrecorded rather than raising. """
    seen = set()

    def read(what):
        repeats = 0
        give_up_at = time.monotonic() + _REDELIVERY_BUDGET_SECONDS
        while True:
            got = framer(response, served)(what)
            did = got.get('_did')
            if isinstance(did, str) and did:
                if did not in seen:
                    seen.add(did)
                    return got
                repeats += 1
                if time.monotonic() > give_up_at:
                    raise AssertionError(
                        f'{what}: {repeats} redeliveries and no new command '
                        f'within {_REDELIVERY_BUDGET_SECONDS} seconds')
            else:
                return got

    return read


def prove_scan(base, read, tag, token, tab=None):
    """Enqueue one command and read back the frame the reader delivered.

    `PUT /command` sets the wake event the stream's idle wait blocks on. ONE
    frame proves only the scan that wrote it: `serve_stream` writes a queue
    frame before it runs the legacy drains (the extension branch's own legacy
    file at `stream_route.py:102`, then the broadcast queue at `:125`, then the
    per-tab and broadcast legacy drains at `:129` and `:149`; a specific-tab
    stream orders its tab queue at `:134` ahead of its legacy drain at `:143`),
    so the first frame arrives mid-scan. TWO frames are the scan's end, which a
    non-deletion assertion needs instead of a sleep. A redelivery in between is
    stepped over.

    That order is asserted by `test_stream_route`'s
    `test_the_extension_stream_delivers_every_queue_it_owns`, which this module
    does not import. The line numbers above are hand-read; if that test is
    renamed or dropped the claim here goes unchecked rather than red. """
    payload = {'token': token, 'id': f'scan-{tag}', 'code': '1'}
    if tab is not None:
        payload['tab'] = tab
    status, _ = put_command(base, payload)
    assert status == 200, status
    delivered = read(f'the {tag} scan command')
    assert delivered.get('id') == f'scan-{tag}', delivered
    return delivered


def next_stream_data(response, timeout=10):
    # The monotonic deadline holds even while keepalive lines keep arriving, so
    # a lost command fails instead of hanging.
    deadline = time.monotonic() + timeout
    stream_socket = response.fp.raw._sock
    original_timeout = stream_socket.gettimeout()
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(
                    f'no data frame arrived within {timeout} seconds')
            stream_socket.settimeout(remaining)
            line = response.readline()
            if not line:
                raise AssertionError('the stream closed before the next frame')
            if line.startswith(b'data: '):
                return json.loads(line[len(b'data: '):])
    except socket.timeout as exc:
        raise AssertionError(
            f'no data frame arrived within {timeout} seconds') from exc
    except (ConnectionError, OSError) as exc:
        raise AssertionError(
            f'the stream died before the next frame: {exc}') from exc
    finally:
        try:
            stream_socket.settimeout(original_timeout)
        except OSError:
            # http.client closed the socket at EOF; this cleanup failure must
            # not displace the diagnosis raised above it.
            pass


def _wait_for_delivery_health(base):
    deadline = time.monotonic() + 5
    while True:
        status, health = _util.get_json(base + '/health')
        assert status == 200, (status, health)
        if health['last_delivery_s_ago'] is not None:
            return health
        assert time.monotonic() < deadline, health
        time.sleep(0.01)


def assert_oversize_stream_matches_enqueue(base):
    token = '123e4567-e89b-12d3-a456-426614174000'
    tab = '1' * 240
    conn, response = stream_response(base, token, tab)
    try:
        stream_status = response.status
        stream_body = response.read() if stream_status != 200 else b''
    finally:
        response.close()
        conn.close()

    enqueue_status, enqueue_body = put_command(
        base, {'token': token, 'tab': tab, 'id': 'overflow', 'code': '1'})
    health_status, health_body = _util.get_json(base + '/health')
    assert (stream_status, enqueue_status, health_status) == (400, 400, 200), (
        stream_status, enqueue_status, health_status)
    assert json.loads(stream_body)['error'] == 'invalid path component', (
        stream_body)
    assert json.loads(enqueue_body)['error'] == 'invalid path component', (
        enqueue_body)
    assert health_body['ok'] is True, health_body
