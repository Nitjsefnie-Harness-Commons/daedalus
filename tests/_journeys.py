"""The user journeys the performance ratchet measures.

Not a suite itself — pytest only collects `test_*.py`. `scripts/ci/
journey_budget.py` drives each one in a fresh child process, so this module
has to be runnable from a `__main__` handed nothing but a journey name and
the repository root.

Each journey drives the REAL bridge through `_util.bridge()`, which spawns
`server.py` and polls `/health`, so what is measured is what a user waits for
rather than how long a test function took. Every input is fixed — token, tab,
command id, code, result payload — because a counter measured over moving
inputs is a counter over the harness.

What a journey RETURNS is its observable rendering, and the harness records
the sha256 of that rendering. A sha is the shape contract: a journey that
starts reporting a different frame, a different event type or a different
result body is no longer the journey the recorded count belongs to, so the
harness refuses to compare rather than re-baselining itself. Delivery ids,
timestamps, uuids and the temp path a bridge was spawned under are excluded
by hand here, at the one place the shapes are known.
"""
import argparse
import asyncio
import hashlib
import json
import os
import sys
import threading
import time
from ctypes import CDLL
from pathlib import Path

# Suites import this with `tests/` on the path but not the root, which
# `daedalus_bridge.env_config` needs.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.append(str(Path(__file__).resolve().parents[1]))
import _bridge  # noqa: E402
import _fanout  # noqa: E402
import _journey_typed  # noqa: E402
import _mcp_load  # noqa: E402
import _teardown  # noqa: E402
import _util  # noqa: E402
from daedalus_bridge.env_config import CMD_TTL_DEFAULT  # noqa: E402

# Each journey is measured in its own child, so no credential is shared between
# two runs.
COMMAND_TOKEN = 'journeycmd'
DASHBOARD_TOKEN = 'journeydash'

COMMAND_TAB = 'journeytab'
DASHBOARD_TAB = 'journeyfan'
DASHBOARD_URL = 'https://journey.example.com/panel'
DASHBOARD_TITLE = 'journey panel'

COMMAND_ID = 'journey-command-1'
COMMAND_CODE = '1 + 1'
COMMAND_RESULT = {'answer': 42, 'label': 'journey'}
COMMAND_WORLD = 'page-main'

MCP_TAB = 'journeymcp'
MCP_COMMAND_ID = 'journey-mcp-1'
MCP_CODE = '2 + 2'
MCP_RESULT = {'answer': 4, 'label': 'journey-mcp'}

# `journey_counters`' own constants. Pseudo-journeys: not in `NAMES`, no shape
# sha, no recorded count.
STARTUP_ONLY = 'startup-only'
BRIDGE_ONLY = 'bridge-only'
BRIDGE_TOKEN = 'journeybase'

# A dashboard session. The extension re-POSTs every open tab to `/sync-tabs`
# every 30 seconds, and each post publishes a `tabs-synced` event to every
# dashboard window, so the fan-out scales with the session's length.
# `scheduleRegisterAllTabs` in `extension/worker/registry.js` names "a 10-url
# open_tabs" as the case its coalescing was written for.
FANOUT_TABS = 10
# `extension/background.js` arms a 0.5-minute heartbeat alarm whose
# `registerAllTabs` posts the whole list: 20 syncs is ten minutes of an open
# panel.
FANOUT_HEARTBEATS = 20
# One `/register` on top: a changed tab publishes a `tab-updated`, the event
# this journey reads its way to.
FANOUT_REGISTRATIONS = 1
# `CMD_TTL_DEFAULT` is the product's command TTL, deliberately not overridden:
# the harness must measure a bridge configured like every other.

# The first drain pass delivers every event, since all are published before the
# subscription opens. The read steps one frame past them at most.
FANOUT_EVENTS = FANOUT_HEARTBEATS + FANOUT_REGISTRATIONS
FANOUT_MAX_FRAMES = FANOUT_EVENTS + 1


def command_round_trip(base, docroot):
    del docroot
    status, raw = _bridge.put_command(base, {
        'token': COMMAND_TOKEN,
        'tab': COMMAND_TAB,
        'id': COMMAND_ID,
        'code': COMMAND_CODE,
    })
    assert status == 200, (status, raw)
    enqueued = json.loads(raw)

    frame = _bridge.read_stream_data(base, COMMAND_TOKEN, COMMAND_TAB)
    assert frame.get('id') == COMMAND_ID, frame
    assert frame.get('code') == COMMAND_CODE, frame
    assert frame.get('_did') == enqueued.get('did'), (frame, enqueued)

    status, raw = _util.post_json(base + '/result', {
        'token': COMMAND_TOKEN,
        'tabId': COMMAND_TAB,
        'id': frame['id'],
        'result': COMMAND_RESULT,
        'error': None,
        'world': COMMAND_WORLD,
        'ts': 1,
        '_did': frame['_did'],
    })
    assert status == 200, (status, raw)

    status, slot = _util.get_json(
        base + '/result?token=' + COMMAND_TOKEN + '&tab=' + COMMAND_TAB)
    assert status == 200, (status, slot)
    assert slot.get('id') == COMMAND_ID, slot
    assert slot.get('result') == COMMAND_RESULT, slot
    assert slot.get('world') == COMMAND_WORLD, slot
    return {
        'journey': 'command-round-trip',
        'enqueued': {'ok': enqueued.get('ok'),
                     'target': enqueued.get('target')},
        'frame': {key: frame[key] for key in ('type', 'id', 'code')
                  if key in frame},
        # resultGeneration, roundtrip_ms and the delivery id are per-run.
        'result': {key: slot[key] for key in
                   ('id', 'tabId', 'result', 'error', 'world', 'ts')
                   if key in slot},
    }


def _load_front_end(base):
    # The load must be off the main thread to be excludable: the classifier
    # reads a main thread as main whatever it executed. The call itself is
    # never excluded.
    box = {}

    def load():
        try:
            box['mod'] = _mcp_load._load_mcp(base)
        except Exception as exc:  # pylint: disable=broad-except
            box['error'] = exc

    worker = threading.Thread(target=load, name='journey-front-end')
    worker.start()
    worker.join()
    if 'error' in box:
        raise box['error']
    return box['mod']


def mcp_exec(base, docroot):
    """Answer one MCP tool call on this thread as the extension would."""
    # The round trip must stay on the MAIN thread: `journey_threads` reads
    # `thread == 1` first whatever it executed, whereas a worker is read by
    # what it ran. The import is the one thing that must not be counted, hence
    # `_load_front_end`.
    del docroot
    mod = _load_front_end(base)
    # The tools read the token from a ContextVar that
    # daedalus_mcp.auth.BearerAuth sets; the journey bypasses that middleware.
    mod._token.set(_mcp_load.TOK)

    async def round_trip():
        sent = await mod.exec(tab_id=MCP_TAB, cmd_id=MCP_COMMAND_ID,
                              code=MCP_CODE, wait=False)
        queued = sent.get('command')
        assert queued, sent
        status, _ = _util.post_json(base + '/result', {
            'token': _mcp_load.TOK, 'tabId': MCP_TAB, 'id': queued['id'],
            'result': MCP_RESULT, 'error': None, 'ts': 1,
            '_did': queued['_did']})
        assert status == 200, status
        return await mod.result(tab_id=MCP_TAB)

    read = asyncio.run(round_trip())
    assert read.get('value') == MCP_RESULT, read
    assert read.get('error') is None, read
    return {
        'journey': 'mcp-exec',
        'queued': {'id': MCP_COMMAND_ID, 'code': MCP_CODE},
        'tool': {'id': read.get('id'), 'tabId': read.get('tabId'),
                 'value': read.get('value'),
                 'error': read.get('error')},
    }


def _read_all(response, wanted):
    # Reading every frame rather than stopping at the first `tab-updated` is
    # what measures the DRAIN, not the ordering of the first two.
    frames = []
    for _ in range(FANOUT_MAX_FRAMES):
        frame = _bridge.next_stream_data(response, timeout=30)
        if frame.get('type') in wanted:
            return frames + [frame], frames
        frames.append(frame)
    raise AssertionError(
        f'none of the wanted {sorted(wanted)} events arrived in '
        f'{FANOUT_MAX_FRAMES} frames; got '
        f'{[frame.get("type") for frame in frames]}')


def _dashboard_tabs():
    # The first tab carries the ids the assertions use; the rest are siblings
    # that give each `/sync-tabs` a session's size.
    tabs = [{'tabId': DASHBOARD_TAB, 'url': DASHBOARD_URL,
             'title': DASHBOARD_TITLE}]
    for index in range(1, FANOUT_TABS):
        tabs.append({'tabId': f'{DASHBOARD_TAB}-{index:02d}',
                     'url': f'https://journey.example.com/page/{index:02d}',
                     'title': f'journey page {index:02d}'})
    return tabs


def dashboard_fanout(base, docroot):
    del docroot
    tabs = _dashboard_tabs()
    synced = []
    # `monotonic`: a DURATION, and a wall clock can step.
    started = time.monotonic()
    # /register is update-only, so the syncs must have put the tab in the
    # registry first.
    for _ in range(FANOUT_HEARTBEATS):
        status, body = _util.post_json(base + '/sync-tabs', {
            'token': DASHBOARD_TOKEN, 'tabs': tabs,
        })
        assert status == 200, (status, body)
        synced.append(body)

    # Every event is published BEFORE the subscription opens, for determinism:
    # the stream loop delivers what is queued on its first pass and otherwise
    # idles on a wall-clock tick, so a held-open stream would count a
    # machine-speed-dependent number of idle passes. The bridge retains an
    # event published with no window attached.
    #
    # The retention has a ceiling: `command_queue.gc_loop` sweeps every
    # `min(30, DAEDALUS_CMD_TTL)` seconds and `remove_expired` unlinks anything
    # older than the TTL, subscription or not. So the window from the first
    # publish to the read must finish inside `CMD_TTL_DEFAULT`; at
    # FANOUT_EVENTS round trips under callgrind that can fail on a slow runner.
    # Neither the TTL nor the event count is cut to fit it.
    registered = None
    for _ in range(FANOUT_REGISTRATIONS):
        status, body = _util.post_json(base + '/register', {
            'token': DASHBOARD_TOKEN,
            'tabId': DASHBOARD_TAB,
            'url': DASHBOARD_URL,
            'title': DASHBOARD_TITLE,
        })
        assert status == 200, (status, body)
        registered = body

    connection, response = _bridge.stream_response(
        base, DASHBOARD_TOKEN, _fanout.DASHBOARD)
    try:
        frames, syncs = _read_all(response, {'tab-updated'})
    finally:
        response.close()
        connection.close()

    # One clock read, so the printed figure and the branch agree at the
    # boundary.
    elapsed = time.monotonic() - started
    assert len(syncs) == FANOUT_HEARTBEATS, (
        f'only {len(syncs)} of the {FANOUT_HEARTBEATS} syncs this session '
        'published were still in the queue when the window attached. Every '
        'event is published before the subscription opens, and '
        '`DAEDALUS_CMD_TTL` is the mechanism DESIGNED to remove one in '
        f'between — publishing the session took {elapsed:.1f}s against a '
        f'ceiling of {CMD_TTL_DEFAULT:g}s'
        + (' — over it, so that is the cause.'
           if elapsed > CMD_TTL_DEFAULT else
           ' — inside it, so the designed mechanism did not do this and '
           'this message no longer knows what did.')
        + ' Shorten the session rather than raise the TTL: this journey does '
        'not set it, and a session sized to an infrastructure ceiling is the '
        'padding this journey was resized to remove. Saw: '
        f'{[f.get("type") for f in syncs]}')
    assert all(frame.get('kind') == 'event' for frame in syncs), syncs
    assert all(frame.get('count') == FANOUT_TABS for frame in syncs), syncs
    frame = frames[-1]
    assert frame.get('tabId') == DASHBOARD_TAB, frame
    return {
        'journey': 'dashboard-fanout',
        'synced': {'ok': synced[-1].get('ok'),
                   'count': synced[-1].get('count')},
        'registered': registered,
        'events': [frame.get('type') for frame in frames],
        'event': {'kind': frame.get('kind'), 'type': frame.get('type'),
                  'tabId': frame.get('tabId'), 'url': frame.get('url'),
                  'title': frame.get('title')},
    }


def bridge_only(base, docroot):
    # The same bridge, credential and readiness wait a journey runs under, so
    # this is the constant every journey pays.
    del base, docroot
    return {'journey': BRIDGE_ONLY}


JOURNEYS = {
    'command-round-trip': (COMMAND_TOKEN, command_round_trip),
    'mcp-exec': (_mcp_load.TOK, mcp_exec),
    'dashboard-fanout': (DASHBOARD_TOKEN, dashboard_fanout),
    'screenshot': (_journey_typed.SHOT_TOKEN, _journey_typed.screenshot),
    'cdp-result': (_journey_typed.CDP_TOKEN, _journey_typed.cdp_result),
    'net-capture': (_journey_typed.NET_TOKEN, _journey_typed.net_capture),
    'segment-relay': (_journey_typed.SEG_TOKEN, _journey_typed.segment_relay),
}
NAMES = tuple(JOURNEYS)

# The bridge's output and any dependency's share the stream, so the reader
# looks for the marker rather than the last line.
RECORD_MARKER = '##JOURNEY## '


def bridge_env(token):
    return {'DAEDALUS_TOKEN': token, 'DAEDALUS_TOKEN_OVERRIDE': ''}


def _against_a_fresh_bridge(token, run):
    # `await_mcp=True` makes the count comparable: readiness does not wait for
    # the `mcp-bootstrap` import, so a round could carry a slice of it.
    with _teardown.OwnedTemporaryDirectory('journey_') as directory:
        with _util.bridge(directory, env=bridge_env(token),
                          await_mcp=True) as fixture:
            base, docroot = fixture
            return run(base, docroot)


def rendering_of(name):
    return _against_a_fresh_bridge(*JOURNEYS[name])


def bridge_only_rendering():
    return _against_a_fresh_bridge(BRIDGE_TOKEN, bridge_only)


def canonical(rendering):
    return json.dumps(rendering, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False).encode('utf-8')


def sha256_of(rendering):
    return hashlib.sha256(canonical(rendering)).hexdigest()


def _print_record(name, rendering):
    print(RECORD_MARKER + json.dumps(
        {'journey': name, 'sha256': sha256_of(rendering),
         'rendering': rendering}, sort_keys=True, ensure_ascii=False),
        flush=True)


def _establish_counted_boundary():
    """Zero callgrind's counters before any journey work."""
    # The counted region is this whole child from `exec`, interpreter startup
    # and import closure included; this is the one point where that cost can
    # leave the measurement. The bridge is instrumented from birth either way.
    # A client request cannot be issued from pure Python (`asm volatile`), so
    # the job compiles `scripts/ci/callgrind_boundary.c` and names it here.
    # Inert when the variable is unset: a hand-run journey looks the same as a
    # counted run whose helper failed to build, so the parent refuses
    # (`journey_child_env.boundary_refusal`, read by the callgrind counter).
    path = os.environ.get('DAEDALUS_CALLGRIND_BOUNDARY')
    if not path:
        return

    def refuse(cause):
        print(f'counted boundary unavailable: {cause}', file=sys.stderr)
        raise SystemExit(3)

    try:
        # Imported by name so a control's planted loader affects only this
        # module, not every holder of `ctypes.CDLL`.
        helper = CDLL(path)
    except OSError as failure:
        refuse(f'the helper does not load: {failure}')
    try:
        zero = helper.daedalus_cg_zero_stats
    except AttributeError as failure:
        refuse(f'the helper carries no daedalus_cg_zero_stats: {failure}')
    try:
        zero()
    except Exception as failure:  # pylint: disable=broad-except
        # A shared object's failure modes are not this module's to enumerate.
        refuse(f'daedalus_cg_zero_stats did not issue: {failure}')


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journey', required=True,
                        help=f'one of {", ".join(NAMES)}, or '
                        f'{STARTUP_ONLY} or {BRIDGE_ONLY}')
    parser.add_argument('--root', type=Path, default=_util.ROOT)
    return parser


def main(argv=None):
    _establish_counted_boundary()
    args = _parser().parse_args(argv)
    if args.journey == STARTUP_ONLY:
        return 0
    if args.journey == BRIDGE_ONLY:
        # No record: a constant to subtract, not a journey.
        bridge_only_rendering()
        return 0
    if args.journey not in JOURNEYS:
        print(f'no journey named {args.journey!r}', file=sys.stderr)
        return 2
    _print_record(args.journey, rendering_of(args.journey))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
