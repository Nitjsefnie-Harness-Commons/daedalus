"""HTTP transport for the bridge handler (`RequestMixin`); route modules return
answers and never touch the socket."""
import ctypes, ctypes.util
import hmac, json, os, shutil
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

from daedalus_cli import SEGMENT_SIG_HEADER, ambiguous_request_carrier
from daedalus_cli.transport import token as _configured_token
from daedalus_bridge import path_safety
from daedalus_bridge.route_answer import BytesAnswer, FileAnswer
from daedalus_bridge import json_body as _json_body
from daedalus_bridge.config import (
    MAX_BODY_SIZE, MAX_JSON_DEPTH, MAX_UNAUTHENTICATED_BODY,
)
from daedalus_bridge.env_config import REFUSED_BODY_DRAIN
from daedalus_bridge.log_safe import log_safe


# ThreadingMixIn spawns a thread per request; glibc otherwise creates up to
# 8*nproc arenas
# and never returns their freed memory, which left RSS at a ~900MB high-water
# mark.
# Only trim after payloads larger than this.
TRIM_THRESHOLD = 256 * 1024
_TUNING_NOTE = None
try:
    _LIBC = ctypes.CDLL(
        ctypes.util.find_library('c') or 'libc.so.6', use_errno=True)
    _LIBC.mallopt(-8, 2)  # M_ARENA_MAX = -8: cap concurrent arenas at 2
except Exception as _e:  # non-glibc / unavailable
    _LIBC = None
    _TUNING_NOTE = f'[Daedalus] malloc tuning unavailable: {log_safe(_e)}'


def malloc_tuning_note():
    # Reported by the entry point, not at import, so importing writes nothing
    # to stdout.
    return _TUNING_NOTE


def malloc_trim():
    if _LIBC is not None:
        try:
            _LIBC.malloc_trim(0)
        except Exception:
            # An optimisation with no fallback; the bridge keeps serving.
            pass


UNDECLARED_BODY_DRAIN_SECONDS = 0.25


class RequestMixin(BaseHTTPRequestHandler):
    # Derives from BaseHTTPRequestHandler so a type checker can verify the
    # request state
    # the methods read; it overrides nothing the framework defines.

    def _request_target(self):
        # An absolute-form target like `GET http://[ HTTP/1.1` makes urlparse
        # raise; answer
        # 400 instead of closing with no response bytes.
        try:
            return urlparse(self.path)
        except ValueError:
            self._json(400, {'error': 'invalid request target'})
            return None

    def _parse_query(self, query):
        params = parse_qs(query, keep_blank_values=True)
        duplicate = ambiguous_request_carrier(
            key for key, values in params.items() for _value in values)
        if duplicate is not None:
            self._json(400, {'error': f'duplicate {duplicate}'})
            return None
        return params

    def _query_bridge_token(self, params):
        credentials = params.get('token', [])
        return credentials[0] if credentials else ''

    def _authorization_bearer(self):
        # Returns (present, token): `present` is whether an Authorization
        # header was sent,
        # and an empty Bearer value is a failing credential, not an absent one.
        # None once
        # answered.
        duplicate = ambiguous_request_carrier(
            name.encode('latin-1', 'replace')
            for name in self.headers.keys() if name.lower() == 'authorization')
        if duplicate is not None:
            self._json(400, {'error': 'duplicate Authorization header'})
            return None
        header = self.headers.get('Authorization', '')
        if not header:
            return False, ''
        if not header.lower().startswith('bearer '):
            self._json(401, {'error': 'missing Bearer token'})
            return None
        return True, header[7:].strip()

    def _bridge_token(self, params):
        # Request targets are kept by proxy logs and browser tooling, so a
        # token in one is
        # durably recorded; the header avoids that. The query form stays
        # because removing it
        # would break deployed callers. Using both requires agreement, as a
        # body token does.
        carrier = self._authorization_bearer()
        if carrier is None:
            return None
        present, header_token = carrier
        query = self._query_bridge_token(params)
        if not present:
            return query if self._require_bridge_token(query) else None
        if query and query != header_token:
            self._json(400, {'error': 'conflicting token'})
            return None
        return (header_token
                if self._require_bridge_token(header_token) else None)

    def _segment_capability(self, params):
        # A sig is as reusable as the bridge token for its job's lifetime, so
        # it follows the
        # same rules: header decides, both carriers must agree, and the query
        # form stays
        # because deployed relay scripts use it.
        duplicate = ambiguous_request_carrier(
            name.encode('latin-1', 'replace') for name in self.headers.keys()
            if name.lower() == SEGMENT_SIG_HEADER.lower())
        if duplicate is not None:
            self._json(400, {'error': 'duplicate segment capability header'})
            return None
        header = self.headers.get(SEGMENT_SIG_HEADER, '')
        query = params.get('sig', [''])[0]
        if not header:
            return query
        if query and query != header:
            self._json(400, {'error': 'conflicting sig'})
            return None
        return header

    def _require_bridge_token(self, token):
        if path_safety.bad_token(token):
            self._json(400, {'error': 'bad token'})
            return False
        try:
            authorized = _configured_token()
        except SystemExit:
            authorized = ''
        if (not isinstance(authorized, str) or not authorized
                or not hmac.compare_digest(
                    token.encode('utf-8', 'surrogatepass'),
                    authorized.encode('utf-8', 'surrogatepass'))):
            self._json(401, {'error': 'unauthorized'})
            return False
        return True

    def _authenticate_before_body(self, clen):
        # Returns the header-authenticated token, '' when there is no header
        # and the body is
        # small enough to decide it, or None once answered. A body token cannot
        # be checked
        # without reading the body, so the header settles it first and an
        # unauthenticated
        # body is never received and parsed on its way to a 401. The body-token
        # form still
        # works below MAX_UNAUTHENTICATED_BODY.
        carrier = self._authorization_bearer()
        if carrier is None:
            return None
        present, token = carrier
        if not present:
            if clen > MAX_UNAUTHENTICATED_BODY:
                # Naming the size would tell an unauthenticated caller the
                # bound.
                self._json(401, {'error': 'unauthorized'})
                return None
            return ''
        return token if self._require_bridge_token(token) else None

    def _body_token(self, body, authenticated):
        # A header-authenticated request need not repeat the token, so it is
        # put back into
        # the body for handlers that route on it; a repeated one must agree.
        token = body.get('token', '')
        if authenticated:
            if token and token != authenticated:
                self._json(400, {'error': 'conflicting token'})
                return None
            body['token'] = authenticated
            return authenticated
        return token if self._require_bridge_token(token) else None

    def _drain_refused_body(self, clen):
        # Closing a socket with unread data sends RST, which discards the
        # unread 413 at the
        # client, so the refusal arrives as a connection reset. Bounded because
        # the cap exists
        # so a huge body is never read into this process; past the bound the
        # early close stands.
        remaining = min(clen, REFUSED_BODY_DRAIN)
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 8192))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            # A socket that errors here cannot receive the refusal anyway.
            pass

    def _drain_undeclared_body(self):
        # Same RST hazard as _drain_refused_body; with no declared length the
        # read is bounded
        # by the byte cap and a short timeout.
        try:
            original = self.connection.gettimeout()
        except OSError:
            return
        try:
            self.connection.settimeout(UNDECLARED_BODY_DRAIN_SECONDS)
            self.rfile.read(REFUSED_BODY_DRAIN)
        except (OSError, ValueError):
            # Nothing is read out of this body, so a failure costs nothing.
            pass
        finally:
            try:
                self.connection.settimeout(original)
            except OSError:
                # The connection is closing either way.
                pass

    def _declared_body_length(self):
        # Every verb that reads a body gates on this. Returns the byte count to
        # read, or None
        # once answered. 411 for no declaration: defaulting to zero stored an
        # empty .ts on the
        # raw segment route and answered success. 400 for a negative value:
        # rfile.read(-1)
        # reads to EOF. 413 over MAX_BODY_SIZE.
        declared = self.headers.get('Content-Length')
        if declared is None:
            self._drain_undeclared_body()
            return self._json(411, {'error': 'Content-Length required'})
        try:
            clen = int(declared)
        except ValueError:
            self._drain_undeclared_body()
            self._json(400, {'error': 'invalid Content-Length'})
            return None
        if clen < 0:
            self._drain_undeclared_body()
            self._json(400, {'error': 'invalid Content-Length'})
            return None
        if clen > MAX_BODY_SIZE:
            self._drain_refused_body(clen)
            # Bytes past the drain bound die with the socket. That holds only
            # while
            # protocol_version is the HTTP/1.0 default (close_connection true);
            # with
            # keep-alive the drain must become total or leftovers parse as the
            # next request.
            self._json(413, {'error': 'request body too large'})
            return None
        return clen

    def _read_body(self, clen):
        # A peer that declares a length and stops sending gets 408 instead of
        # parking its
        # worker. Fewer bytes than declared (early send-side close) is refused
        # 400.
        try:
            raw = self.rfile.read(clen)
        except TimeoutError:
            self._json(408, {'error': 'request body timed out'})
            return None
        if len(raw) != clen:
            self._json(
                400, {'error': 'request body shorter than Content-Length'})
            return None
        return raw

    def _load_json_object(self, clen):
        raw = self._read_body(clen)
        if raw is None:
            return None
        if _json_body.json_nests_deeper_than(raw, MAX_JSON_DEPTH):
            self._json(400, {'error': 'JSON body too deeply nested'})
            return None
        try:
            body = json.loads(raw, object_pairs_hook=_json_body.JSONObject)
        except RecursionError:
            # Only reachable where the interpreter's recursion limit is below
            # MAX_JSON_DEPTH.
            self._json(400, {'error': 'JSON body too deeply nested'})
            return None
        except (json.JSONDecodeError, ValueError):
            self._json(400, {'error': 'invalid JSON body'})
            return None
        if not isinstance(body, _json_body.JSONObject):
            self._json(400, {'error': 'JSON body must be an object'})
            return None
        if body.duplicate_carrier is not None:
            self._json(
                400, {'error': f'duplicate {body.duplicate_carrier}'})
            return None
        return body

    def _json(self, code, data):
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self._cors()
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def _cors(self):
        pass  # no CORS headers here by design -- see "Deployment" in README.md

    def answer(self, result):
        # A route returns a value and never touches the socket, so None is a
        # bug refused here,
        # not served as an empty 200.
        # NamedTuples are tuples: these precede the tuple branch.
        if isinstance(result, FileAnswer):
            return self.send_file(result.path, result.mime)
        if isinstance(result, BytesAnswer):
            self.send_response(200)
            self.send_header('Content-Type', result.mime)
            self.send_header('Content-Length', str(len(result.data)))
            self.send_header('Cache-Control', 'no-cache')
            for name, value in result.headers:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(result.data)
            return None
        if isinstance(result, tuple):
            return self._json(*result)
        raise TypeError(
            'route answer must be a (status, payload) pair, a FileAnswer '
            f'or a BytesAnswer, not {type(result).__name__}')

    def send_file(self, path, mime):
        try:
            fh = open(path, 'rb')
        except OSError:
            # Deletion can race with opening the selected file.
            self._json(404, {'error': 'file not found'})
            return
        with fh:
            size = os.fstat(fh.fileno()).st_size
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(size))
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            shutil.copyfileobj(fh, self.wfile, 256 * 1024)
        if size > TRIM_THRESHOLD:
            malloc_trim()
