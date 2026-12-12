"""Shared fixtures for the segment-relay suites."""
import functools
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _daedalus_env  # noqa: E402
import _util  # noqa: E402

TOK = 'segtok'

# The override is cleared so an ambient one cannot shadow the token.
BRIDGE_ENV = {'DAEDALUS_TOKEN': TOK, 'DAEDALUS_TOKEN_OVERRIDE': ''}

JOB_HEADER = 'X-Daedalus-Segment-Job'
SEG_HEADER = 'X-Daedalus-Segment-Seg'
TOTAL_HEADER = 'X-Daedalus-Segment-Total'
SIG_HEADER = 'X-Daedalus-Segment-Sig'

# Segments live under <docroot>/segments/, not here; /tmp means something else
# on Windows, so the /tmp assertion skips there.
TMP_SEG_ROOT = Path('/tmp/hls-segments')


def seg_job():
    return 'tt-' + uuid.uuid4().hex[:12]


def mint_job(base, token, job):
    return _util.post_json(base + '/segment-job', {'token': token, 'job': job})


def post_segment(base, job, sig, segment, payload=b'bytes', total='1'):
    return _util.request(
        base + f'/segment?job={job}&seg={segment}&total={total}&sig={sig}',
        'POST', body=payload,
        headers={'Content-Type': 'application/octet-stream'})


def alt(tmp, name):
    configured = Path(tmp) / 'segments'
    passed = Path(tmp) / 'passed-segments'
    assert passed != configured, 'the fixture made the roots equal'
    configured.mkdir(parents=True)
    passed.mkdir(parents=True)
    bridge = _util.ROOT / 'daedalus_bridge'
    return (_util.load(bridge / 'segment_jobs.py', name + '_jobs'),
            _util.load(bridge / 'segment_routes.py', name + '_routes'),
            configured, passed)


def isolated_env(func):
    # `DAEDALUS_DIR` alone stays set because a mutated call site re-derives
    # its root from it.
    @functools.wraps(func)
    def wrapper(tmp):
        with _daedalus_env.isolated({'DAEDALUS_DIR': str(tmp)}):
            return func(tmp)
    return wrapper
