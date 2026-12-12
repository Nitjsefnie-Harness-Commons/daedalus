"""MCP authentication middleware and request-carrier validation."""
import json

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from daedalus_cli import ambiguous_request_carrier
from daedalus_mcp import request_guard


class BearerAuth(BaseHTTPMiddleware):
    def __init__(self, app, max_body_size):
        super().__init__(app)
        self.max_body_size = max_body_size

    async def dispatch(self, request, call_next):
        refusal = request_guard.early_refusal(
            request, self.max_body_size)
        if refusal is not None:
            await request_guard.drain_refused_body(request)
            return refusal

        raw = await _read_body(request, self.max_body_size)
        if raw is None:
            return JSONResponse(
                {'error': 'request body too large'}, status_code=413)
        duplicate = ambiguous_json_carrier(raw)
        if duplicate is not None:
            return JSONResponse(
                {'error': f'duplicate {duplicate}'}, status_code=400)

        return await call_next(request)


async def _read_body(request, max_body_size):
    """Read a request body, refusing an undeclared one mid-read.

    A declared body was already bounded by the early refusal. An undeclared
    one is bounded by the stream: the read stops at the first chunk that
    crosses the limit. No drain runs here, because the total size is unknown.
    The manual request._body cache is load-bearing: Starlette's
    _CachedRequest.wrapped_receive replays _body to the inner app, while
    consuming request.stream() alone would hand it an empty body.
    """
    if request.headers.get('content-length') is not None:
        return await request.body()
    chunks = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_body_size:
            return None
        chunks.append(chunk)
    request._body = b''.join(chunks)
    return request._body


class CarrierJSONObject(dict):
    """A parsed JSON object that keeps the pairs it was built from.

    A duplicate key collapses into one dict entry, so the pair list is the
    only record of it, and the repeated `job` argument check reads it. Equality
    includes the pairs for that reason; against a plain dict it is unchanged.

    `__ne__` is overridden too: dict defines its own, so `!=` would otherwise
    ignore the pairs. It checks for NotImplemented, which is truthy, rather
    than negating it.
    """

    def __init__(self, pairs):
        super().__init__(pairs)
        self.pairs = pairs

    def __eq__(self, other):
        if isinstance(other, CarrierJSONObject):
            return super().__eq__(other) and self.pairs == other.pairs
        return super().__eq__(other)

    def __ne__(self, other):
        equal = self.__eq__(other)
        if equal is NotImplemented:
            return equal
        return not equal


def job_carrier_names(request_body):
    names = []
    if not isinstance(request_body, CarrierJSONObject):
        return names
    for key, params in request_body.pairs:
        if (key != 'params'
                or not isinstance(params, CarrierJSONObject)
                or params.get('name') not in (
                    'segment_job', 'segment_status')):
            continue
        for param_key, arguments in params.pairs:
            if (param_key == 'arguments'
                    and isinstance(arguments, CarrierJSONObject)):
                names.extend(key for key, _value in arguments.pairs
                             if key == 'job')
    return names


def ambiguous_json_carrier(raw):
    try:
        body = json.loads(raw, object_pairs_hook=CarrierJSONObject)
    except (json.JSONDecodeError, RecursionError, ValueError):
        return None
    requests = body if isinstance(body, list) else (body,)
    for request_body in requests:
        duplicate = ambiguous_request_carrier(
            job_carrier_names(request_body))
        if duplicate is not None:
            return duplicate
    return None
