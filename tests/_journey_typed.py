"""The typed-command and page-facing journeys the ratchet measures."""
import base64
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _bridge  # noqa: E402
import _util  # noqa: E402

SHOT_TOKEN = 'journeyshot'
SHOT_TAB = 'journeyshotab'


def _high_entropy(size, seed):
    # A PNG's IDAT and an HLS segment are high-entropy, so a repeated block
    # would compress and read as padding. An LCG keeps every run identical.
    words = []
    state = seed & 0xFFFFFFFF
    for _ in range(size // 4):
        state = (1103515245 * state + 12345) & 0xFFFFFFFF
        words.append(state.to_bytes(4, 'big'))
    return b''.join(words)


# Chrome's own tab id, NOT the routing tab: the bridge strips `tab` before
# publishing. A STRING because `path_safety.unsafe_component` refuses a
# non-string and POST /result checks `tabId` with it (a bare int is 400).
SHOT_CHROME_TAB = '1458'
SHOT_ID = 'journey-shot-1'
SHOT_FILE = 'capture.png'
# Bytes of image. extension/worker/capture.js (`captureVisibleTab`) posts a
# PNG of the active tab, and a 1280x720 page is a PNG in the low hundreds of
# KiB; 192 KiB sits inside that band, and the recorded count is measured
# against it.
SHOT_CAPTURE_BYTES = 196608
# Base64 makes the envelope 4/3 of this: 256 KiB, four times
# `DAEDALUS_MAX_UNAUTHENTICATED_BODY`, so the upload carries its credential
# in a header (a body-carried one is answered 401 unread at this size).
SHOT_CAPTURE_B64 = base64.b64encode(
    _high_entropy(SHOT_CAPTURE_BYTES, 0x5EEDC0DE)).decode('ascii')
# Past `request`'s 10 s default on a loaded runner.
SHOT_TIMEOUT = 120

CDP_TOKEN = 'journeycdp'
CDP_TAB = 'journeycdptab'
CDP_ID = 'journey-cdp-1'
CDP_METHOD = 'Runtime.evaluate'
CDP_PARAMS = {'expression': 'document.querySelectorAll("*").length',
              'returnByValue': True, 'awaitPromise': False}
# One entry per matched node, as a real `Runtime.evaluate` answers.
CDP_NODES = 200

# The largest result BODY any journey posts; every part of the POST /result
# path scales with it.
NET_TOKEN = 'journeynet'
NET_TAB = 'journeynettab'
NET_ID = 'journey-net-1'
# A 3.3 MB envelope, which only an Authorization header can carry.
NET_REQUESTS = 2000
NET_BODY_CHARS = 1200

# A fixed job name is safe: each journey runs in its own process against a
# fresh data root.
SEG_TOKEN = 'journeyseg'
SEG_JOB = 'journeyseg'
SEG_COUNT = 5
# One HLS segment, in bytes: a typical encode is within an order of
# magnitude of a megabyte. It sits under `DAEDALUS_MAX_BODY_SIZE` (64 MiB,
# 64x), and the journey's five segments are under
# `DAEDALUS_MAX_SEGMENTS_PER_JOB` (10000, 2000x) and
# `DAEDALUS_MAX_SEGMENT_JOB_SIZE` (4 GiB, 800x).
SEG_BODY_BYTES = 1048576
# ONE body posted per segment: regenerating it would put harness work into
# the count. Nothing behind `POST /segment` reads content, only length.
SEG_BODY = _high_entropy(SEG_BODY_BYTES, 0x5EC7A1)
# Five MiB of POST is past `request`'s 10 s default on a loaded runner.
SEG_TIMEOUT = 300


def screenshot(base, docroot):
    """Store a capture the way the extension does, and read it back."""
    # The `filename` form pins the `path`; the route would otherwise mint
    # `<ms>_<counter>.<fmt>` from a clock and counter. The credential goes in
    # a header because of the capture's size (see `SHOT_CAPTURE_BYTES`).
    # The recorded budget is an order of magnitude above
    # `command-round-trip`'s: only the front end's import is excluded, so the
    # uvicorn serve loop is counted (87M instructions against 6.6M on the
    # request thread, on a developer box about 12.7% hot against the runner).
    # No journey excludes `request`, because `classify` refuses two threads
    # of an excluded role.
    del docroot
    status, raw = _bridge.put_command(base, {
        'token': SHOT_TOKEN,
        'tab': SHOT_TAB,
        'id': SHOT_ID,
        'type': 'screenshot',
        'tabId': SHOT_CHROME_TAB,
    })
    assert status == 200, (status, raw)
    enqueued = json.loads(raw)

    frame = _bridge.read_stream_data(base, SHOT_TOKEN, SHOT_TAB)
    assert frame.get('type') == 'screenshot', frame
    assert frame.get('id') == SHOT_ID, frame
    assert frame.get('tabId') == SHOT_CHROME_TAB, frame
    assert frame.get('_did') == enqueued.get('did'), (frame, enqueued)

    status, stored = _util.post_json(base + '/upload', {
        'id': SHOT_ID,
        'filename': SHOT_FILE,
        'data': SHOT_CAPTURE_B64,
    }, headers={'Authorization': 'Bearer ' + SHOT_TOKEN}, timeout=SHOT_TIMEOUT)
    assert status == 200, (status, stored)
    assert stored.get('path') == SHOT_ID + '/' + SHOT_FILE, stored
    assert stored.get('size') == SHOT_CAPTURE_BYTES, stored

    status, raw = _util.post_json(base + '/result', {
        'token': SHOT_TOKEN,
        'tabId': SHOT_CHROME_TAB,
        'id': frame['id'],
        'result': {'path': stored['path'], 'size': stored['size']},
        'error': None,
        'ts': 1,
        '_did': frame['_did'],
    })
    assert status == 200, (status, raw)

    # Without `tab=`, `delivery=` searches every `deliveries/<token>_*`
    # directory; the result was filed under a tab id known only as a number.
    status, slot = _util.get_json(
        base + '/result?token=' + SHOT_TOKEN
        + '&delivery=' + frame['_did'])
    assert status == 200, (status, slot)
    assert slot.get('id') == SHOT_ID, slot
    assert slot.get('result') == {'path': stored['path'],
                                  'size': stored['size']}, slot

    status, served = _util.get(
        base + '/screenshot?token=' + SHOT_TOKEN + '&path=' + stored['path'],
        timeout=SHOT_TIMEOUT)
    assert status == 200, status
    assert served == base64.b64decode(SHOT_CAPTURE_B64), served[:16]

    return {
        'journey': 'screenshot',
        'enqueued': {'ok': enqueued.get('ok'),
                     'target': enqueued.get('target')},
        'frame': {key: frame[key] for key in ('type', 'id', 'tabId')
                  if key in frame},
        'upload': {'ok': stored.get('ok'), 'path': stored.get('path'),
                   'size': stored.get('size')},
        'result': {key: slot[key] for key in
                   ('id', 'tabId', 'result', 'error', 'ts') if key in slot},
        'served': len(served),
    }


def _cdp_response():
    # A CDP result is an order of magnitude past the eval journeys' two-key
    # body. Every entry is a fixed formula over the index.
    nodes = []
    for index in range(CDP_NODES):
        node = f'node-{index:04d}'
        nodes.append({
            'nodeId': index + 1,
            'backendNodeId': 1000 + index,
            'nodeType': 1,
            'nodeName': node,
            'localName': node,
            'nodeValue': '',
            'childNodeCount': index % 4,
            'attributes': [f'class={node}-alpha', f'data-index={index}'],
        })
    return {'result': {
        'type': 'object',
        'subtype': 'array',
        'className': 'Array',
        'description': f'NodeList({CDP_NODES})',
        'objectId': 'injected-1',
        'preview': {'type': 'object', 'properties': nodes[:8],
                    'overflow': True},
    }, 'deep': {'nodes': nodes}}


def cdp_result(base, docroot):
    # The bridge dispatches nothing: `tab` only chooses the queue, so
    # `method` and `params` matter to the rendering, not the route.
    # The recorded budget is near a billion instructions because the
    # bridge's constant serve loop is counted and only the front end's
    # import is excluded.
    del docroot
    status, raw = _bridge.put_command(base, {
        'token': CDP_TOKEN,
        'tab': CDP_TAB,
        'id': CDP_ID,
        'type': 'cdp',
        'method': CDP_METHOD,
        'params': CDP_PARAMS,
    })
    assert status == 200, (status, raw)
    enqueued = json.loads(raw)

    frame = _bridge.read_stream_data(base, CDP_TOKEN, CDP_TAB)
    assert frame.get('type') == 'cdp', frame
    assert frame.get('id') == CDP_ID, frame
    assert frame.get('method') == CDP_METHOD, frame
    assert frame.get('params') == CDP_PARAMS, frame

    # A body-carried token is only accepted below
    # `DAEDALUS_MAX_UNAUTHENTICATED_BODY` (64 KiB); this body is 42 KB, and a
    # few more nodes would be answered 401 unread.
    payload = _cdp_response()
    status, raw = _util.post_json(base + '/result', {
        'token': CDP_TOKEN,
        'tabId': CDP_TAB,
        'id': frame['id'],
        'result': payload,
        'error': None,
        'ts': 1,
        '_did': frame['_did'],
    }, headers={'Authorization': 'Bearer ' + CDP_TOKEN})
    assert status == 200, (status, raw)

    status, slot = _util.get_json(
        base + '/result?token=' + CDP_TOKEN + '&delivery=' + frame['_did'])
    assert status == 200, (status, slot)
    assert slot.get('id') == CDP_ID, slot
    assert slot.get('result') == payload, slot

    # The shape and the two end nodes, not all two hundred.
    stored = slot.get('result', {})
    remote = stored.get('result', {})
    nodes = stored.get('deep', {}).get('nodes', [])
    return {
        'journey': 'cdp-result',
        'enqueued': {'ok': enqueued.get('ok'),
                     'target': enqueued.get('target')},
        'frame': {key: frame[key] for key in ('type', 'id', 'method', 'params')
                  if key in frame},
        'result': {
            'id': slot.get('id'),
            'tabId': slot.get('tabId'),
            'error': slot.get('error'),
            'type': remote.get('type'),
            'className': remote.get('className'),
            'description': remote.get('description'),
            'nodes': len(nodes),
            'first': nodes[0] if nodes else None,
            'last': nodes[-1] if nodes else None,
        },
    }


def _net_capture_buffer():
    # The large case: a per-byte regression a typical result hides shows
    # here. Every entry is a fixed formula over the index.
    entries = []
    for index in range(NET_REQUESTS):
        seed = f'request-{index:06d}-body-'
        body = seed * (NET_BODY_CHARS // len(seed) + 1)
        entries.append({
            'requestId': f'journey-{index:06d}',
            'frameId': f'F{index:06d}',
            'loaderId': f'L{index % 8:06d}',
            'url': (f'https://net.journey.example.com/assets/'
                    f'{index % 250:03d}/chunk-{index:06d}.js'),
            'method': 'GET',
            'status': 200,
            'type': 'Script',
            'mimeType': 'application/javascript',
            'initiator': 'parser',
            'headers': {
                'content-type': 'application/javascript; charset=utf-8',
                'content-length': str(NET_BODY_CHARS),
                'cache-control': 'no-cache',
                'server': 'journey-edge',
                'x-request-id': f'req-{index:06d}',
            },
            'body': body[:NET_BODY_CHARS],
        })
    return entries


def _capture_digest(entries):
    # Not `_journeys.canonical`: the bytes the bridge serves carry per-run
    # `resultGeneration` and `roundtrip_ms`, and re-serialising would keep a
    # second spelling in step. Field by field covers any field added later.
    rows = []
    for entry in entries:
        flat = {key: value for key, value in entry.items()
                if key != 'headers'}
        rows.append('\t'.join(
            [f'{key}={flat[key]}' for key in sorted(flat)]
            + [f'headers={sorted(entry["headers"].items())}']))
    return hashlib.sha256('\n'.join(rows).encode('utf-8')).hexdigest()


def net_capture(base, docroot):
    """Answer a capture buffer at the size the service worker holds it."""
    # The credential goes in a header: a body-carried token is accepted only
    # within `DAEDALUS_MAX_UNAUTHENTICATED_BODY` (64 KiB by default), and a
    # larger body without one is answered 401 unread.
    # Why the front-end import is excluded but not the request slot is stated
    # beside `EXCLUDED` in `scripts/ci/journey_threads.py`.
    del docroot
    status, raw = _bridge.put_command(base, {
        'token': NET_TOKEN,
        'tab': NET_TAB,
        'id': NET_ID,
        'type': 'net-capture-get',
        'maxRequests': NET_REQUESTS,
    })
    assert status == 200, (status, raw)
    enqueued = json.loads(raw)

    frame = _bridge.read_stream_data(base, NET_TOKEN, NET_TAB)
    assert frame.get('type') == 'net-capture-get', frame
    assert frame.get('id') == NET_ID, frame

    entries = _net_capture_buffer()
    auth = {'Authorization': 'Bearer ' + NET_TOKEN}
    status, raw = _util.post_json(base + '/result', {
        'token': NET_TOKEN,
        'tabId': NET_TAB,
        'id': frame['id'],
        'result': {'requests': entries},
        'error': None,
        'ts': 1,
        '_did': frame['_did'],
    }, headers=auth, timeout=120)
    assert status == 200, (status, raw)

    # Compared whole, so an altered byte fails instead of entering the count.
    status, slot = _util.get_json(
        base + '/result?token=' + NET_TOKEN + '&delivery=' + frame['_did'],
        timeout=120)
    assert status == 200, (status, slot)
    assert slot.get('id') == NET_ID, slot
    stored = slot.get('result', {}).get('requests')
    assert stored == entries, 'the capture that came back is not the one sent'

    return {
        'journey': 'net-capture',
        'enqueued': {'ok': enqueued.get('ok'),
                     'target': enqueued.get('target')},
        'frame': {key: frame[key]
                  for key in ('type', 'id', 'maxRequests') if key in frame},
        'capture': {
            'requests': len(stored),
            'body_chars': sum(len(entry['body']) for entry in stored),
            'sha256': _capture_digest(stored),
        },
    }


def segment_payload(index):
    del index
    return SEG_BODY


def segment_relay(base, docroot):
    """Mint a capability, store five segments under it, read the status."""
    # Page-facing routes: nothing goes through the command queue; the page
    # never holds the bridge token. `sig` is `secrets.token_urlsafe(32)`, so
    # only `ok` is rendered. A tiny segment would leave no thread above the
    # shared background and the count would measure harness plumbing.
    # The recorded budget is an order of magnitude above
    # `command-round-trip`'s for the reason `screenshot`'s is.
    status, minted = _util.post_json(base + '/segment-job', {
        'token': SEG_TOKEN, 'job': SEG_JOB,
    })
    assert status == 200, (status, minted)
    assert minted.get('ok') is True, minted
    sig = minted.get('sig')
    assert isinstance(sig, str) and sig, minted

    # The header form, not `&sig=`: a query string lands in proxy access
    # logs. The body is raw, so the content type is not the JSON default.
    auth = {'X-Daedalus-Segment-Sig': sig}
    written = []
    for index in range(SEG_COUNT):
        payload = segment_payload(index)
        status, body = _util.post_json(
            f'{base}/segment?job={SEG_JOB}&seg={index}&total={SEG_COUNT}',
            payload, headers={**auth, 'Content-Type':
                              'application/octet-stream',
                              }, timeout=SEG_TIMEOUT)
        # `post_json` parses the body, so a non-JSON refusal would raise
        # before the status is named.
        assert status == 200, (status, body)
        written.append({'seg': index, 'status': status, 'ok': body.get('ok'),
                        'bytes': len(payload)})

    # A write that stored the wrong number of bytes would otherwise render
    # identically.
    for row in written:
        stored_path = (Path(docroot) / 'segments' / SEG_JOB
                       / f'{row["seg"]:06d}.ts')
        assert stored_path.is_file(), stored_path
        stored = stored_path.read_bytes()
        assert stored == segment_payload(row['seg']), row['seg']
        assert len(stored) == row['bytes'], (row['seg'], len(stored))

    status, seen = _util.get_json(
        f'{base}/segment-status?job={SEG_JOB}', headers=auth)
    assert status == 200, (status, seen)
    assert seen.get('done') == list(range(SEG_COUNT)), seen

    return {
        'journey': 'segment-relay',
        'minted': {'ok': minted.get('ok')},
        'segments': written,
        'status': {'done': seen.get('done'), 'count': seen.get('count')},
    }
