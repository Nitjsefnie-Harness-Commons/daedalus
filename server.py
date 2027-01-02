#!/usr/bin/env python3
"""Daedalus debug server: SSE command bridge and tab registry."""
import re, socket, sys
import threading, time
from http.server import HTTPServer
from socketserver import TCPServer, ThreadingMixIn

from daedalus_cli.output import configure_stdio
from daedalus_bridge import command_queue, parent_watch
from daedalus_bridge import data_root_lock
from daedalus_bridge.log_safe import log_safe
from daedalus_bridge import mcp_bootstrap
from daedalus_bridge import result_routes, result_store
from daedalus_bridge import segment_jobs, segment_retention
from daedalus_bridge import segment_routes
from daedalus_bridge import static_routes
from daedalus_bridge import stream_route
from daedalus_bridge import stream_service
from daedalus_bridge import tab_registry
from daedalus_bridge import token_names
from daedalus_bridge import upload_routes
from daedalus_bridge.config import (
    BASE, CMD_DIR, CMD_TTL, DASHBOARD_DIR, MAX_DELIVERY_RESULTS,
    MAX_REQUEST_WORKERS, MAX_SEGMENT_INDEX, MAX_SEGMENT_JOB_SIZE,
    MAX_SEGMENTS_PER_JOB, PORT, REQUEST_TIMEOUT,
    RES_DIR, SEG_DIR, SEGMENT_JOB_RETENTION, STREAM_KEEPALIVE,
    STREAM_MAX_AGE, UPLOAD_DIR,
)
from daedalus_bridge import http_transport
from daedalus_bridge.http_transport import RequestMixin
from daedalus_bridge import path_safety

# Under a C locale a logged result id with an accent would kill the handler
# thread mid-request.
configure_stdio()

_server_start_ts = time.time()


class _WorkerCount:
    """Live request workers and the cap on them; count and lock are one object
    so no call site takes one without the other."""

    def __init__(self, cap):
        self._cap = cap
        self._lock = threading.Lock()
        self._live = 0

    def admit(self):
        # True means a slot was taken and the caller owes a release.
        with self._lock:
            if self._live >= self._cap:
                return False
            self._live += 1
            return True

    def release(self):
        with self._lock:
            self._live -= 1


_workers = _WorkerCount(MAX_REQUEST_WORKERS)


# Windows reads SO_REUSEADDR as consent to share a live listener's port, so a
# second bridge on another data root could bind it past the data-root lock. One
# patchable name; tests/test_exclusive_bind.py drives both arms.
WIN32 = sys.platform == 'win32'


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True

    def process_request(self, request, client_address):
        # Runs in the accept loop before a thread exists, since a
        # spawned-then-refused thread already costs what the cap bounds.
        # Refusal is a close, not a 503: writing one would block the accept
        # loop.
        if not _workers.admit():
            print(f'[HTTP] REFUSED at worker cap {MAX_REQUEST_WORKERS}',
                  flush=True)
            return self.shutdown_request(request)
        try:
            return super().process_request(request, client_address)
        except BaseException:
            # Nothing will run the release below, and a leaked count would
            # tighten the cap permanently.
            _workers.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            _workers.release()

    def server_bind(self):
        # HTTPServer.server_bind calls socket.getfqdn after the socket listens;
        # where reverse lookup is slow the Listening line, the only readiness
        # signal, arrives minutes late. This handler never reads server_name,
        # so record the bind host. The port is assigned as the stdlib assigns
        # it.
        if WIN32:
            self.allow_reuse_address = False
            self.socket.setsockopt(
                socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = port


# The id an extension makes once per installation.
BROWSER_HEADER = 'X-Daedalus-Browser'
OTHER_BROWSER = ('the token is in use by another browser; this one connects '
                 'within two minutes after that one is closed')


class Handler(RequestMixin):
    # Per socket operation, covering request line, headers and body: a transfer
    # that keeps progressing is never cut short.
    timeout = REQUEST_TIMEOUT

    def _serves_this_browser(self, token):
        if stream_service.admits(token, self.headers.get(BROWSER_HEADER, '')):
            return True
        self._json(409, {'error': OTHER_BROWSER})
        return False

    def do_GET(self):
        parsed = self._request_target()
        if parsed is None:
            return None
        params = self._parse_query(parsed.query)
        if params is None:
            return None

        if parsed.path == '/result':
            token = self._bridge_token(params)
            if token is None:
                return None
            return self.answer(
                result_routes.fetch_result(RES_DIR, token, params))

        if parsed.path == '/screenshot':
            token = self._bridge_token(params)
            if token is None:
                return None
            named = params.get('path', [''])[0]
            if named:
                return self.answer(
                    upload_routes.named_upload(UPLOAD_DIR, token, named))
            return self.answer(
                upload_routes.latest_screenshot(UPLOAD_DIR, token, params))

        if parsed.path == '/upload':
            token = self._bridge_token(params)
            if token is None:
                return None
            named = params.get('path', [''])[0]
            if named:
                return self.answer(
                    upload_routes.named_file(UPLOAD_DIR, token, named))
            return self.answer(
                upload_routes.list_uploads(UPLOAD_DIR, token, params))

        if parsed.path == '/tabs':
            token = self._bridge_token(params)
            if token is None:
                return None
            if (BROWSER_HEADER in self.headers
                    and not self._serves_this_browser(token)):
                return None
            status, tabs = tab_registry.list_tabs(token)
            if params.get('browser', [''])[0] == '1':
                return self.answer((status, {
                    'browser': stream_service.browser_state(token),
                    'tabs': tabs}))
            return self.answer((status, tabs))

        if parsed.path == '/segment-job':
            token = self._bridge_token(params)
            if token is None:
                return None
            return self.answer(
                segment_routes.lookup_job(SEG_DIR, token, params))

        if parsed.path == '/segment-status':
            sig = self._segment_capability(params)
            if sig is None:
                return None
            return self.answer(
                segment_routes.segment_status(SEG_DIR, params, sig))

        if parsed.path == '/health':
            return self._handle_health()

        if (parsed.path == '/dashboard'
                or parsed.path.startswith('/dashboard/')):
            return self.answer(static_routes.dashboard_asset(
                DASHBOARD_DIR, parsed.path))

        if parsed.path != '/stream':
            return self._json(404, {'error': 'not found'})
        token = self._bridge_token(params)
        tab = params.get('tab', [''])[0]
        if token is None:
            print('[STREAM] REJECTED unauthorized token', flush=True)
            return None
        if tab and path_safety.unsafe_component(tab):
            print(f'[STREAM] REJECTED unsafe tab: {tab!r}', flush=True)
            return self._json(400, {'error': 'invalid path component'})
        targets = stream_route.resolve_targets(CMD_DIR, token, tab)
        if targets is None:
            return self._json(400, {'error': 'invalid path component'})
        # Registers this stream and kills the old one for the same tab. Tabless
        # streams register too, or /health cannot see them.
        registered = stream_service.register(
            token, tab, self.headers.get(BROWSER_HEADER, ''))
        if registered is None:
            return self._json(409, {'error': OTHER_BROWSER})
        stream_id, killed_event = registered
        # A header flush to a departed peer raises before the stream loop, so
        # every exit must unregister.
        try:
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Cache-Control', 'no-cache')
            # MUST be 'close': send_header reads it, and 'keep-alive' leaves
            # the socket open after the stream ends, so the client sees silence
            # not EOF and its reconnect waits out a watchdog (measured ~25s
            # direct, several times that via a proxy).
            self.send_header('Connection', 'close')
            self.send_header('X-Accel-Buffering', 'no')
            self.end_headers()
            stream_route.serve_stream(
                self.wfile, cmd_dir=CMD_DIR, token=token, tab=tab,
                targets=targets, killed_event=killed_event,
                command_ttl=CMD_TTL, keepalive=STREAM_KEEPALIVE,
                max_age=STREAM_MAX_AGE,
                client_label=self.client_address[0])
        finally:
            stream_service.unregister(stream_id, killed_event)
        return None

    def do_POST(self):
        clen = self._declared_body_length()
        if clen is None:
            return None
        try:
            return self._dispatch_post(clen)
        finally:
            if clen > http_transport.TRIM_THRESHOLD:
                http_transport.malloc_trim()

    def _dispatch_post(self, clen):
        content_type = self.headers.get('Content-Type', '')
        parsed = self._request_target()
        if parsed is None:
            # An unread body turns the close into an RST that discards the
            # written 400.
            return self._drain_refused_body(clen)
        if (parsed.path == '/segment'
                and ('octet-stream' in content_type
                     or 'application/json' not in content_type)):
            # Authorization rides in the query and headers, so a refusal is
            # decided before the body is read.
            params = self._parse_query(parsed.query)
            if params is None:
                # Drained, not read: closing on unread bytes sends RST and
                # discards the answer.
                return self._drain_refused_body(clen)
            sig = self._segment_capability(params)
            if sig is None:
                return self._drain_refused_body(clen)
            params = segment_routes.header_params(self.headers, params)
            if isinstance(params, tuple):
                self.answer(params)
                return self._drain_refused_body(clen)
            admitted = segment_routes.admit_segment(SEG_DIR, params, sig)
            if not isinstance(admitted, segment_routes.Admission):
                self.answer(admitted)
                return self._drain_refused_body(clen)
            raw = self._read_body(clen)
            if raw is None:
                return None
            return self.answer(segment_routes.store_segment(raw, admitted))
        authenticated = self._authenticate_before_body(clen)
        if authenticated is None:
            return self._drain_refused_body(clen)
        body = self._load_json_object(clen)
        if body is None:
            return None
        token = self._body_token(body, authenticated)
        if token is None:
            return None

        if (self.path in ('/register', '/sync-tabs', '/unregister')
                and not self._serves_this_browser(token)):
            return None
        if self.path == '/register':
            return self.answer(tab_registry.refresh(CMD_DIR, token, body))

        elif self.path == '/sync-tabs':
            return self.answer(tab_registry.replace(CMD_DIR, token, body))

        elif self.path == '/unregister':
            return self.answer(tab_registry.remove(CMD_DIR, token, body))

        elif self.path == '/poll':
            return self.answer(
                stream_service.poll_legacy(CMD_DIR, token))

        elif self.path == '/upload':
            return self.answer(
                upload_routes.store_upload(UPLOAD_DIR, body))

        elif self.path == '/segment-job':
            return self.answer(segment_jobs.mint_job(
                SEG_DIR, token, body,
                segment_jobs.JobQuotas(
                    MAX_SEGMENT_INDEX, MAX_SEGMENTS_PER_JOB,
                    MAX_SEGMENT_JOB_SIZE)))

        elif self.path == '/result':
            return self.answer(result_routes.accept_result(
                RES_DIR, CMD_DIR, token, body, MAX_DELIVERY_RESULTS))

        return self._json(404, {'error': 'not found'})

    def do_DELETE(self):
        clen = self._declared_body_length()
        if clen is None:
            return None
        authenticated = self._authenticate_before_body(clen)
        if authenticated is None:
            return self._drain_refused_body(clen)
        body = self._load_json_object(clen)
        if body is None:
            return None
        if self._body_token(body, authenticated) is None:
            return None
        if self.path == '/upload':
            return self.answer(
                upload_routes.delete_upload(UPLOAD_DIR, body))
        return self._json(404, {'error': 'not found'})

    def do_PUT(self):
        clen = self._declared_body_length()
        if clen is None:
            return None
        parsed = self._request_target()
        if parsed is None:
            return self._drain_refused_body(clen)
        if parsed.path == '/command':
            return self._handle_put_command(clen)
        self._json(404, {'error': 'not found'})
        # Closing on the unread body would send RST and discard the 404.
        return self._drain_refused_body(clen)

    def _handle_put_command(self, clen):
        authenticated = self._authenticate_before_body(clen)
        if authenticated is None:
            return self._drain_refused_body(clen)
        body = self._load_json_object(clen)
        if body is None:
            return None
        token = self._body_token(body, authenticated)
        if token is None:
            return None
        tab = str(body.get('tab', ''))
        cmd_id = body.get('id', '')
        code = body.get('code', '')
        cmd_type = body.get('type', '')
        if tab and path_safety.unsafe_component(tab):
            return self._json(400, {'error': 'invalid path component'})
        if not cmd_id or (not code and not cmd_type):
            return self._json(400, {'error': 'missing id or code/type'})
        if tab and not cmd_type and not re.fullmatch('[1-9][0-9]*', tab):
            return self._json(400, {
                'error': f'tab is not a Chrome tab id, a number: {tab!r}'})
        # token and tab are routing and never reach the client, so a browser
        # target must travel as `tabId`; as `tab` it is stripped and the active
        # tab is hit.
        cmd = {k: v for k, v in body.items() if k not in ('token', 'tab')}
        try:
            did, duplicate = command_queue.enqueue(
                CMD_DIR, token, tab, cmd, command_ttl=CMD_TTL)
        except UnicodeEncodeError:
            # A lone surrogate fails the queue-file encode. Must precede except
            # ValueError, its base class.
            return self._json(400, {'error': 'command is not encodable'})
        except ValueError:
            return self._json(400, {'error': 'invalid path component'})
        except OSError:
            return self._json(500, {'error': 'command storage failure'})
        target = (f'tab={tab}' if tab
                  else 'broadcast' if cmd_type else 'active tab')
        print(
            f'[PUT-CMD] {target} id={log_safe(cmd_id)} did={did}',
            flush=True)
        # The dict _publish wrote under this `did`, so the caller need not read
        # the queue back; a coalesced answer names the live file, whose name is
        # that `did`.
        answer = {'ok': True, 'target': target, 'did': did,
                  'browser': stream_service.browser_state(token),
                  'command': {**cmd, '_did': did}}
        if duplicate:
            answer['duplicate'] = True
        return self._json(200, answer)

    def _handle_health(self):
        now = time.time()
        live_streams, stream_tabs = stream_service.snapshot()
        tokens, tabs = tab_registry.counts()
        last_delivery_at = stream_service.last_delivery_at()
        return self._json(200, {
            'ok': True,
            'uptime_s': round(now - _server_start_ts, 1),
            'active_streams': live_streams,
            'stream_tabs': stream_tabs,
            'registry': {'tokens': tokens, 'tabs': tabs},
            'last_delivery_s_ago': (
                round(now - last_delivery_at, 1)
                if last_delivery_at else None),
            'cmd_ttl_s': CMD_TTL,
            'stream_max_age_s': STREAM_MAX_AGE,
            'mcp': mcp_bootstrap.state(),
        })

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def log_message(self, format, *args):  # noqa: A002 — match base signature
        del format, args  # silence per-request access logging


if __name__ == '__main__':
    _tuning_note = http_transport.malloc_tuning_note()
    if _tuning_note:
        print(_tuning_note, flush=True)
    parent_watch.start()
    for directory in (CMD_DIR, RES_DIR, UPLOAD_DIR, SEG_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    # The lock precedes the gc threads: a refused process deletes nothing.
    try:
        bridge_lock = data_root_lock.acquire(BASE)
    except data_root_lock.DataRootInUse:
        print(f'[Daedalus] data root already in use: {log_safe(BASE)}',
              flush=True)
        sys.exit(1)
    for directory, folders in (
            (CMD_DIR, True), (RES_DIR, False), (UPLOAD_DIR, True),
            (result_store.delivery_root(RES_DIR), True)):
        token_names.rename_led_by_token(directory, folders)
    threading.Thread(
        target=command_queue.gc_loop, args=(CMD_DIR, CMD_TTL),
        name='command-gc', daemon=True).start()
    threading.Thread(
        target=segment_retention.gc_loop,
        args=(SEG_DIR, SEGMENT_JOB_RETENTION),
        name='segment-gc', daemon=True).start()
    httpd = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    bridge_port = httpd.server_address[1]
    mcp_bootstrap.start(bridge_port)
    # ASCII only: this is the sole readiness signal, and a console code page
    # that cannot encode a character (cp437 has no em dash) raises, so callers
    # would time out.
    print(f'[Daedalus] Listening on 127.0.0.1:{bridge_port} - '
          f'base={log_safe(BASE)}', flush=True)
    httpd.serve_forever()
