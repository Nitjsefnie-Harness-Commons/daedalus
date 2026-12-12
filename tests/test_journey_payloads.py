#!/usr/bin/env python3
"""What each journey carries, against what the product carries."""
import ast
import re
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _journey_contract  # noqa: E402
from _journey_contract import (  # noqa: E402
    _util,
)


# Columns: constant, size pinned here, word its basis comment must contain
# (also checked in the product file), product file, CALL regex that file must
# still make, module holding the constant. The call is matched as a call
# because a name survives a rename in a comment. The tab count is only in the
# extension's comment at `scheduleRegisterAllTabs`, not in
# `chrome.tabs.query({}, …)`. `None` means the basis is a property of the
# content, not of this tree.
BASES = (
    ('SHOT_CAPTURE_BYTES', 196608, 'captureVisibleTab',
     'extension/worker/capture.js',
     r'chrome\.tabs\.captureVisibleTab\s*\(', '_journey_typed'),
    ('SEG_BODY_BYTES', 1048576, 'HLS', None, None, '_journey_typed'),
    ('FANOUT_TABS', 10, '10-url open_tabs',
     'extension/worker/registry.js',
     r'chrome\.tabs\.query\s*\(', '_journeys'),
    ('FANOUT_HEARTBEATS', 20, 'periodInMinutes: 0.5',
     'extension/background.js',
     r"chrome\.alarms\.create\(\s*['\"]daedalus-heartbeat['\"],\s*"
     r'\{\s*periodInMinutes:\s*0\.5\s*\}\s*\)', '_journeys'),
)


def _journeys_module(which):
    sys.path.insert(0, str(_journey_contract.ROOT / 'tests'))
    try:
        imported = __import__(which)
    finally:
        sys.path.pop(0)
    return imported


def _cited_comment(module, name):
    lines = Path(module.__file__).read_text(encoding='utf-8').splitlines()
    start = next((index for index, line in enumerate(lines)
                  if line.startswith(f'{name} = ')), None)
    assert start is not None, f'{name} is not declared in {module.__file__}'
    above = []
    for line in reversed(lines[:start]):
        cited = line.strip()
        if not cited or cited.startswith('#'):
            above.append(cited.lstrip('#').strip())
            continue
        break
    below = []
    for line in lines[start + 1:]:
        cited = line.strip()
        if not cited or cited.startswith('#'):
            below.append(cited.lstrip('#').strip())
            continue
        break
    return '\n'.join(list(reversed(above)) + below)


def test_every_resized_payload_carries_the_size_it_was_given(tmp):
    del tmp
    # Each row is read from the module the table names: a check that only
    # looked in `_journey_typed` passed with the fan-out's counts inflated
    # eightfold.
    for name, size, _token, _product, _call, which in BASES:
        module = _journeys_module(which)
        assert getattr(module, name) == size, (
            f'{name} is {getattr(module, name, None)} and the basis this '
            f'file pins says {size}: a payload past the size the product '
            'produces is a number nobody measured')
    typed = _journeys_module('_journey_typed')
    # base64 length is a ceiling: `4n // 3` holds only for a multiple of three
    # and would refuse a valid encoding of a 4 MiB capture.
    assert len(typed.SHOT_CAPTURE_B64) == 4 * -(
        -typed.SHOT_CAPTURE_BYTES // 3), (
        'the capture body the journey posts is not the base64 of a capture '
        f'of the pinned size: {len(typed.SHOT_CAPTURE_B64)} characters for '
        f'{typed.SHOT_CAPTURE_BYTES} bytes')
    for index in range(typed.SEG_COUNT):
        assert len(typed.segment_payload(index)) == typed.SEG_BODY_BYTES, (
            f'segment {index} is not the pinned size: '
            f'{len(typed.segment_payload(index))}')
    # A constant nothing builds is a number nothing reads.
    fanout = _journeys_module('_journeys')
    assert len(fanout._dashboard_tabs()) == fanout.FANOUT_TABS, (
        'the tab list the fan-out posts is not the pinned tab count: '
        f'{len(fanout._dashboard_tabs())} against {fanout.FANOUT_TABS}')


def test_every_basis_is_still_the_call_it_cites(tmp):
    del tmp
    # A word search survives renaming the call site, so the recogniser is
    # anchored on the call, and on its argument where that carries the size
    # (`periodInMinutes: 0.5`). The segment size has no product claim: an HLS
    # segment's length belongs to the encode being watched, so only its prose
    # basis is checked.
    for name, _size, token, product, call, _which in BASES:
        if product is None:
            assert call is None, (
                f'{name} carries a call to resolve and no file to resolve it '
                'in, so one of the two was forgotten rather than both')
            continue
        assert call is not None, (
            f'{name} names a product file but no call in it, so the basis '
            'would be checked for a word and survive a rename of the thing '
            'the word names')
        target = _journey_contract.ROOT / product
        assert target.is_file(), (
            f'the basis for {name} names a file that is not in the tree: '
            f'{product}')
        text = target.read_text(encoding='utf-8')
        # The call alone is not enough: the tab count is only in the
        # extension's own comment, not in `chrome.tabs.query({}, …)`.
        assert re.search(call, text), (
            f'{name} is sized from {product}, which no longer makes the call '
            f'{call!r}: the number is quoted from something the product no '
            'longer does')
        assert token in text, (
            f'{name} is sized from {product}, which no longer says '
            f'{token!r}: the number is quoted from a figure the product no '
            'longer states')


def test_every_basis_is_still_stated_beside_its_number(tmp):
    del tmp
    for name, _size, token, _product, _call, which in BASES:
        module = _journeys_module(which)
        # Folded: a citation from wrapped prose arrives wrapped.
        cited = ' '.join(_cited_comment(module, name).split())
        assert token in cited, (
            f'{name} carries no basis saying {token!r} beside it, so the '
            f'number is one nobody can re-derive: {cited!r}')


def test_the_capture_body_travels_under_a_header_and_not_in_the_body(tmp):
    del tmp
    # A body-carried token is accepted only below
    # `DAEDALUS_MAX_UNAUTHENTICATED_BODY` (64 KiB by default); a larger body
    # with no `Authorization` header is answered 401 unread.
    typed = _journeys_module('_journey_typed')
    assert typed.SHOT_CAPTURE_B64 != '', 'the capture body is empty'
    assert len(typed.SHOT_CAPTURE_B64) > 64 * 1024, (
        'the capture is small enough to carry its credential in its body, so '
        'this control is checking a property the journey no longer depends '
        f'on: {len(typed.SHOT_CAPTURE_B64)} characters')
    tree = ast.parse(Path(typed.__file__).read_text(encoding='utf-8'))
    journey = next(node for node in tree.body
                   if isinstance(node, ast.FunctionDef)
                   and node.name == 'screenshot')
    uploads = [node for node in ast.walk(journey)
               if isinstance(node, ast.Call)
               and isinstance(node.func, ast.Attribute)
               and node.func.attr == 'post_json'
               and any('/upload' in ast.dump(arg) for arg in node.args)]
    assert len(uploads) == 1, (
        f'the capture journey makes {len(uploads)} upload calls, so this '
        'control is walking a shape the journey no longer has')
    upload = uploads[0]
    body = upload.args[1]
    keys = [key.value for key in getattr(body, 'keys', ())]
    assert 'token' not in keys, (
        'the upload still carries the credential in its body, which is the '
        f'form a body of this size is refused for: {sorted(keys)}')
    headers = next((ast.dump(word.value) for word in upload.keywords
                    if word.arg == 'headers'), '')
    assert 'Authorization' in headers and 'SHOT_TOKEN' in headers, (
        f'the upload sends no credential header, so at a real capture size '
        f'the bridge answers 401 unread: {headers}')


def test_no_journey_buys_its_own_headroom_from_a_product_setting(tmp):
    del tmp
    # `command_queue.gc_loop` unlinks anything older than `DAEDALUS_CMD_TTL`
    # (90 s by default), so a slow runner can spend the publish window. Raising
    # the TTL would measure a bridge configured unlike the others; `bridge_env`
    # is where a journey would do it quietly.
    journeys_module = _journeys_module('_journeys')
    environment = journeys_module.bridge_env(journeys_module.COMMAND_TOKEN)
    for setting in ('DAEDALUS_CMD_TTL', 'DAEDALUS_MAX_BODY_SIZE',
                    'DAEDALUS_MAX_UNAUTHENTICATED_BODY',
                    'DAEDALUS_STREAM_MAX_AGE'):
        assert setting not in environment, (
            f'{setting} is set on a journey\'s own bridge, so that journey is '
            'measured against a configuration no other one runs under: '
            f'{sorted(environment)}')
    assert sorted(environment) == [
        'DAEDALUS_TOKEN', 'DAEDALUS_TOKEN_OVERRIDE'], \
        sorted(environment)


def _product_default():
    # By path: the suite puts `tests/` on the path without the repository root,
    # so a top-level `daedalus_bridge` import cannot be relied on.
    source = _journey_contract.ROOT / 'daedalus_bridge' / 'env_config.py'
    return _util.load(source, 'journey_env_config_contract').CMD_TTL_DEFAULT


def test_the_ceiling_the_session_is_measured_against_is_the_products(tmp):
    del tmp
    # The literal decides which of two messages a reader is sent to, so the
    # journeys module reads the TTL from the product instead of stating it.
    fanout = _journeys_module('_journeys')
    source = Path(fanout.__file__).read_text(encoding='utf-8')
    assert 'CMD_TTL_DEFAULT' in source, (
        'the fan-out journey no longer names the command TTL at all, so its '
        'refusal has nothing to compare the publish loop against')
    literals = [line.strip() for line in source.splitlines()
                if 'CMD_TTL_DEFAULT = ' in line]
    assert not literals, (
        f'the journeys module states the ceiling itself rather than reading '
        f'it from the product: {literals}')
    assert fanout.CMD_TTL_DEFAULT == _product_default(), (
        f'the ceiling the message compares against is '
        f'{fanout.CMD_TTL_DEFAULT} and the product ships with '
        f'{_product_default()}')
    # The bridge reads its own setting through the same constant.
    assert 'CMD_TTL_DEFAULT)' in Path(
        _journey_contract.ROOT / 'daedalus_bridge' / 'config.py'
    ).read_text(encoding='utf-8'), (
        'the bridge has stopped reading the TTL default through the shared '
        'constant, so the two sides have separate copies again')


def test_the_command_ttl_default_is_the_one_the_documentation_states(tmp):
    del tmp
    # The value is pinned against AGENTS.md, read back rather than held as a
    # literal that a rename would move too.
    documented = re.findall(
        r'DAEDALUS_CMD_TTL[^.]{0,40}?default (\d+)',
        (_journey_contract.ROOT / 'AGENTS.md').read_text(
            encoding='utf-8'))
    assert documented, (
        'AGENTS.md no longer states the DAEDALUS_CMD_TTL default, so the '
        'number the product ships has no published value to be checked '
        'against')
    assert set(documented) == {str(_product_default())}, (
        f'AGENTS.md states the default as {sorted(set(documented))} and the '
        f'product ships with {_product_default()}')


def _session_frames(events):
    # The wanted `tab-updated` frame is last: everything is published before
    # the subscription opens, so the drain's first pass delivers all of it.
    journeys = _journeys_module('_journeys')
    synced = {'type': 'tab-synced', 'kind': 'event',
              'count': journeys.FANOUT_TABS}
    return ([dict(synced) for _ in range(events - 1)]
            + [{'type': 'tab-updated', 'kind': 'event',
                'count': journeys.FANOUT_TABS,
                'tabId': journeys.DASHBOARD_TAB}])


def _fanout_fakes(events, served):
    # `served` is how many frames the reader gets, so a session whose events
    # went missing (what the TTL causes) needs no edit to the journey.
    journeys = _journeys_module('_journeys')
    frame_queue = _session_frames(events)[:served]
    closed = []

    class _Response:
        def close(self):
            closed.append(True)

    def post_json(url, body):
        del body
        assert url.endswith(('/sync-tabs', '/register')), url
        return 200, {'ok': True, 'count': journeys.FANOUT_TABS}

    def stream_response(_base, _token, _tab):
        return _Response(), _Response()

    def next_stream_data(_response, timeout=30):
        assert timeout == 30, timeout
        if not frame_queue:
            raise AssertionError('the fake has no frames left')
        return frame_queue.pop(0)

    return (post_json, stream_response, next_stream_data, closed)


def _drive_dashboard_fanout(events, served):
    journeys = _journeys_module('_journeys')
    posts, stream, next_data, closed = _fanout_fakes(events, served)
    # Planted on the journeys module: it reaches the bridge helper as its own
    # attribute, so a copy loaded here would send the journey to the network.
    bridge = SimpleNamespace(stream_response=stream,
                             next_stream_data=next_data)
    try:
        with _journey_contract.planting(journeys._util, post_json=posts), \
                _journey_contract.planting(journeys, _bridge=bridge):
            return journeys.dashboard_fanout('http://127.0.0.1:1', None)
    finally:
        del closed


def test_the_fan_out_reads_every_event_and_notices_one_that_never_arrived(tmp):
    del tmp
    journeys = _journeys_module('_journeys')
    # The bound is the session plus the one frame that ends the read, so
    # deriving it from the syncs alone cannot run out one event early.
    assert journeys.FANOUT_EVENTS == (journeys.FANOUT_HEARTBEATS
                                      + journeys.FANOUT_REGISTRATIONS), (
        f'the session is {journeys.FANOUT_EVENTS} events and the two '
        f'publishing passes are {journeys.FANOUT_HEARTBEATS} and '
        f'{journeys.FANOUT_REGISTRATIONS}')
    assert journeys.FANOUT_MAX_FRAMES == journeys.FANOUT_EVENTS + 1, (
        journeys.FANOUT_MAX_FRAMES)

    rendered = _drive_dashboard_fanout(journeys.FANOUT_EVENTS,
                                       journeys.FANOUT_EVENTS)
    assert rendered['journey'] == 'dashboard-fanout', rendered
    assert rendered['synced']['count'] == journeys.FANOUT_TABS, rendered
    assert rendered['events'][-1] == 'tab-updated', rendered
    assert rendered['events'].count('tab-synced') \
        == journeys.FANOUT_HEARTBEATS, rendered['events']

    # The wanted frame still arrives, so the count is what has to notice the
    # missing event.
    try:
        _drive_dashboard_fanout(journeys.FANOUT_EVENTS - 1,
                                journeys.FANOUT_EVENTS - 1)
    except AssertionError as refusal:
        assert str(journeys.FANOUT_HEARTBEATS - 1) in str(refusal), refusal
        assert 'were still in the queue' in str(refusal), refusal
    else:
        raise AssertionError(
            'a session that lost an event was read as a complete one, so '
            'the count is a count of what arrived rather than of what the '
            'journey published')
