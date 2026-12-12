"""Bridge startup paths and environment-derived settings."""
import os
import pathlib

from daedalus_bridge.env_config import (CMD_TTL_DEFAULT, env_int,
                                        env_positive_float)


if 'DAEDALUS_DIR' not in os.environ:
    raise SystemExit('DAEDALUS_DIR env var required (e.g. /srv/daedalus)')
if 'DAEDALUS_PORT' not in os.environ:
    raise SystemExit('DAEDALUS_PORT env var required (e.g. 8081)')


BASE = pathlib.Path(os.environ['DAEDALUS_DIR'])
CMD_DIR = BASE / 'commands'
RES_DIR = BASE / 'results'
UPLOAD_DIR = BASE / 'uploads'
SEG_DIR = BASE / 'segments'
DASHBOARD_DIR = pathlib.Path(__file__).resolve().parent.parent / 'dashboard'
# 0 lets the kernel pick a free port; the startup line prints the one bound,
# so no deployment has to choose a number another process could take first.
PORT = env_int('DAEDALUS_PORT', 0, 0, 65535)


# Only a last-resort ceiling on a wedged connection: liveness is policed by
# the keepalive write (a dead peer raises on the next one) and by
# replacement-on-reconnect, not by a rollover timer.
STREAM_MAX_AGE = env_positive_float('DAEDALUS_STREAM_MAX_AGE', 3600)
STREAM_KEEPALIVE = env_positive_float('DAEDALUS_STREAM_KEEPALIVE', 15)
MAX_BODY_SIZE = env_int('DAEDALUS_MAX_BODY_SIZE', 64 * 1024 * 1024, 0)

# Separate from the in-memory retry-dedup bound: a delivery may be evicted
# from disk while its id remains remembered as accepted.
MAX_DELIVERY_RESULTS = env_int(
    'DAEDALUS_MAX_DELIVERY_RESULTS', 1024, 0)

# Without a bound, the nesting depth enforced is the interpreter's recursion
# limit, which differs across interpreters. It is checked against the raw
# bytes before json.loads builds anything, and sits far below any recursion
# limit.
MAX_JSON_DEPTH = env_int('DAEDALUS_MAX_JSON_DEPTH', 100, 1, 500)

# A body token cannot be checked without reading the body, so a request
# nobody has authenticated must not cost up to MAX_BODY_SIZE on its way to a
# 401. The Bearer header decides first; this sizes the window in which the
# older body-token form still works.
MAX_UNAUTHENTICATED_BODY = env_int(
    'DAEDALUS_MAX_UNAUTHENTICATED_BODY', 64 * 1024, 0)


# Bounds each read and write, not the request as a whole, so an upload that
# keeps arriving is never cut off. Without it a peer that declared a body and
# stopped sending held its worker indefinitely.
REQUEST_TIMEOUT = env_positive_float('DAEDALUS_REQUEST_TIMEOUT', 60)

# The deadline bounds how long one worker lives, not how fast they arrive.
MAX_REQUEST_WORKERS = env_int(
    'DAEDALUS_MAX_REQUEST_WORKERS', 256, 1, 4096)
# Copied into each trusted job record when its capability is minted, so a
# page-visible job signature cannot alter them per request.
MAX_SEGMENT_INDEX = env_int('DAEDALUS_MAX_SEGMENT_INDEX', 99999, 0)
MAX_SEGMENTS_PER_JOB = env_int(
    'DAEDALUS_MAX_SEGMENTS_PER_JOB', 10000, 0)
MAX_SEGMENT_JOB_SIZE = env_int(
    'DAEDALUS_MAX_SEGMENT_JOB_SIZE', 4 * 1024 * 1024 * 1024, 0)
# Idle seconds (no mint or segment write) before a job is removed.
SEGMENT_JOB_RETENTION = env_positive_float(
    'DAEDALUS_SEGMENT_JOB_RETENTION', 7 * 24 * 3600)

# Expires command files no SSE reader claims; consumers are stream delivery
# and GC, and the queue lifecycle is in daedalus_bridge.command_queue.
CMD_TTL = env_positive_float('DAEDALUS_CMD_TTL', CMD_TTL_DEFAULT)
