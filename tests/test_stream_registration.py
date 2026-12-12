#!/usr/bin/env python3
"""A failed header delivery must release the stream registration."""
import io
import os
import sys
from contextlib import contextmanager
from http.client import parse_headers
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402

TOKEN = 'registration-test'


class _DeadPeer:
    def write(self, _data):
        raise BrokenPipeError('the peer is gone')

    def flush(self):
        raise BrokenPipeError('the peer is gone')


@contextmanager
def _server(tmp, name):
    # The window covers the requests, not just the import: the token is read
    # from the environment per request, and an inherited one would get a 401.
    root = Path(tmp) / name
    root.mkdir(parents=True)
    saved = {key: os.environ[key] for key in os.environ
             if key.startswith('DAEDALUS_') or key == 'TOKEN'}
    for key in saved:
        del os.environ[key]
    os.environ.update({
        'DAEDALUS_DIR': str(root),
        'DAEDALUS_PORT': '0',
        'DAEDALUS_TOKEN': TOKEN,
    })
    try:
        yield _util.load(_util.ROOT / 'server.py', name=name)
    finally:
        os.environ.update(saved)
        for key in ('DAEDALUS_DIR', 'DAEDALUS_PORT', 'DAEDALUS_TOKEN'):
            if key not in saved:
                del os.environ[key]


def _request_stream(server, tab):
    handler_path = f'/stream?token={TOKEN}' + (f'&tab={tab}' if tab else '')
    handler = server.Handler.__new__(server.Handler)
    handler.requestline = f'GET {handler_path} HTTP/1.1'
    handler.request_version = 'HTTP/1.1'
    handler.path = handler_path
    handler.headers = parse_headers(io.BytesIO(b'\r\n'))
    handler.client_address = ('127.0.0.1', 0)
    handler.wfile = _DeadPeer()

    try:
        handler.do_GET()
    except BrokenPipeError:
        pass  # the injected dead peer, not the assertion under test


def test_a_failed_header_delivery_releases_a_named_stream(tmp):
    for label, tab in (('named', 'chrome1'), ('tabless', '')):
        with _server(tmp, label) as server:
            _request_stream(server, tab)

            assert server.stream_service.snapshot() == (0, []), (
                'the registration outlived the failed header delivery')
