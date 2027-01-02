"""The shared result slots and their consume semantics."""
import http.client
import json
import time
import urllib.parse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bridge import BRIDGE_ENV, NAME, TOK, _patch_env, _util  # noqa: E402


def test_result_roundtrip_and_consume(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        status, body = _util.get_json(base + f'/result?token={TOK}')
        assert status == 200 and body == {'pending': True}, (status, body)

        res = {'token': TOK, 'id': 'r1', 'result': {'v': 1},
               'error': None, 'ts': 1}
        status, body = _util.post_json(base + '/result', res)
        assert status == 200 and body == {'ok': True}, (status, body)
        assert (Path(docroot) / 'results' / f'{NAME}.json').is_file()

        status, body = _util.get_json(base + f'/result?token={TOK}')
        assert (status == 200 and body['id'] == 'r1'
                and body['result'] == {'v': 1})
        status, body = _util.get_json(base + f'/result?token={TOK}')
        assert body['id'] == 'r1'

        status, body = _util.get_json(base + f'/result?token={TOK}&consume=1')
        assert body['id'] == 'r1'
        assert not (Path(docroot) / 'results' / f'{NAME}.json').exists()
        status, body = _util.get_json(base + f'/result?token={TOK}')
        assert body == {'pending': True}, body


def test_result_per_tab_and_broadcast_files(tmp):
    for tab, result_id, value in (('tab1', 'r2', 'x'),
                                  ('legacy', 'legacy-result', 'kept')):
        _result_slots(Path(tmp) / tab, tab, result_id, value)


def _result_slots(tmp, tab, result_id, value):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        res = {'token': TOK, 'tabId': tab, 'id': result_id,
               'result': value, 'error': None, 'ts': 1}
        status, posted = _util.post_json(base + '/result', res)
        assert status == 200, status
        assert posted == {'ok': True}, posted
        res_dir = Path(docroot) / 'results'
        # The token-only back-compat file is written alongside the per-tab one.
        assert (res_dir / f'{NAME}_{tab}.json').is_file()
        assert (res_dir / f'{NAME}.json').is_file()
        assert not (res_dir / f'{NAME}_{tab}').exists()

        status, body = _util.get_json(base + f'/result?token={TOK}&tab={tab}')
        assert body['id'] == result_id, body
        assert status == 200, status
        status, body = _util.get_json(base + f'/result?token={TOK}')
        assert body['id'] == result_id, body
        assert status == 200, status

        status, body = _util.get_json(
            base + f'/result?token={TOK}&tab={tab}&consume=1')
        assert body['id'] == result_id
        assert status == 200, status
        assert not (res_dir / f'{NAME}_{tab}.json').exists()
        status, body = _util.get_json(base + f'/result?token={TOK}&tab={tab}')
        assert body == {'pending': True}, body
        status, body = _util.get_json(base + f'/result?token={TOK}')
        assert body['id'] == result_id, body
        assert status == 200, status


def test_result_did_becomes_roundtrip_ms(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        did = f'{int(time.time() * 1000) - 50}_000001'
        res = {'token': TOK, 'id': 'r3', 'result': 1, 'error': None,
               'ts': 1, '_did': did}
        status, _ = _util.post_json(base + '/result', res)
        assert status == 200, status
        stored = json.loads(
            (Path(docroot) / 'results' / f'{NAME}.json').read_text(
                encoding='utf-8'))
        assert '_did' not in stored, stored
        assert stored['deliveryId'] == did, stored
        assert (isinstance(stored['roundtrip_ms'], int)
                and stored['roundtrip_ms'] >= 0)


def test_conditional_consume_preserves_a_newer_waiters_result(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        status, _ = _util.post_json(base + '/result', {
            'token': TOK, 'tabId': 'shared', 'id': 'waiter-a',
            'result': 'first', 'resultGeneration': 'generation-a'})
        assert status == 200, status
        status, peeked = _util.get_json(
            base + f'/result?token={TOK}&tab=shared')
        assert status == 200 and peeked['id'] == 'waiter-a', (status, peeked)
        expected = peeked['resultGeneration']

        status, _ = _util.post_json(base + '/result', {
            'token': TOK, 'tabId': 'shared', 'id': 'waiter-b',
            'result': 'second', 'resultGeneration': 'generation-b'})
        assert status == 200, status
        status, consume = _util.get_json(
            base + f'/result?token={TOK}&tab=shared&consume=1'
            f'&expected={expected}')
        assert status == 200, (status, consume)

        status, owner = _util.get_json(
            base + f'/result?token={TOK}&tab=shared')
        assert status == 200 and owner.get('id') == 'waiter-b', (
            consume, owner)
        assert consume.get('consumed') is False, consume

        generation = owner['resultGeneration']
        status, consume = _util.get_json(
            base + f'/result?token={TOK}&tab=shared&consume=1'
            f'&expected={generation}')
        assert status == 200 and consume == {
            'consumed': True, 'resultGeneration': generation}, consume


def test_a_result_without_a_delivery_id_still_replaces_the_slot(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        for value in ('first', 'second'):
            status, body = _util.post_json(base + '/result', {
                'token': TOK, 'tabId': 'extension', 'id': 'no-did',
                'result': value, 'error': None, 'ts': 1})
            assert status == 200 and body == {'ok': True}, (status, body)
        status, latest = _util.get_json(
            base + f'/result?token={TOK}&tab=extension')
        assert status == 200 and latest['result'] == 'second', latest


def test_result_path_component_byte_boundaries(tmp):
    token = 'lengthtoken'
    with _util.bridge(
        tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '',
                  'DAEDALUS_TOKEN': token}) as (
            base, docroot):
        # 217-byte tab -> 256-byte derived filename, one past the 255-byte
        # component limit of common filesystems.
        status, body = _util.post_json(
            base + '/result',
            {'token': token, 'tabId': 'x' * 217, 'id': 'long', 'result': 'x'})
        assert status == 400, (status, body)

        # token name + underscore + tab + ".json" is 240 UTF-8 bytes.
        boundary_tab = 't' * 201
        status, body = _util.post_json(
            base + '/result',
            {'token': token, 'tabId': boundary_tab, 'id': 'edge',
             'result': 'kept'})
        assert status == 200 and body == {'ok': True}, (status, body)
        stored = (docroot / 'results'
                  / f'{_util.token_name(token)}_{boundary_tab}.json')
        assert json.loads(stored.read_text(encoding='utf-8'))['result'] == (
            'kept')
        status, body = _util.get_json(
            base + f'/result?token={token}&tab={boundary_tab}')
        assert status == 200 and body['result'] == 'kept', (status, body)

        over_boundary = 't' * 202
        status, body = _util.post_json(
            base + '/result',
            {'token': token, 'tabId': over_boundary, 'id': 'over',
             'result': 'rejected'})
        assert status == 400, (status, body)
        status, body = _util.get(
            base + f'/result?token={token}&tab={over_boundary}')
        assert status == 400, (status, body)


def test_malformed_result_slot_returns_a_storage_error(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        result_file = Path(docroot) / 'results' / f'{NAME}.json'
        for stored in ('[]', '{not json'):
            result_file.write_text(stored, encoding='utf-8')
            try:
                status, raw = _util.get(base + f'/result?token={TOK}')
            except http.client.RemoteDisconnected as exc:
                raise AssertionError(
                    f'malformed result {stored!r} ended the request') from exc
            assert status == 500, (stored, status, raw)
            assert json.loads(raw) == {'error': 'result storage failure'}, raw
            assert result_file.read_text(encoding='utf-8') == stored

        status, health = _util.get_json(base + '/health')
        assert status == 200 and health['ok'] is True, (status, health)


def test_unencodable_result_is_refused_without_poisoning_the_existing_slot(
        tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        status, body = _util.post_json(base + '/result', {
            'token': TOK, 'id': 'kept', 'result': 'safe',
        })
        assert status == 200 and body == {'ok': True}, (status, body)
        result_file = Path(docroot) / 'results' / f'{NAME}.json'
        original = result_file.read_bytes()

        raw_result = (
            b'{"token":"httptok","id":"rejected","result":"\\ud800"}')
        try:
            status, raw = _util.request(
                base + '/result', 'POST', body=raw_result,
                headers={'Content-Type': 'application/json'})
            error = json.loads(raw).get('error')
        except http.client.RemoteDisconnected:
            status, error = 'dropped', None

        assert (status, error) == (400, 'result is not encodable'), (
            status, error)
        assert result_file.read_bytes() == original
        assert sorted(path.name for path in result_file.parent.iterdir()) == [
            result_file.name
        ]
        status, stored = _util.get_json(base + f'/result?token={TOK}')
        assert status == 200 and stored['id'] == 'kept', (status, stored)
        health_status, health = _util.get_json(base + '/health')
        assert health_status == 200 and health['ok'] is True, (
            health_status, health)


def test_result_with_a_surrogate_id_is_answered_and_the_bridge_survives(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        raw_result = b'{"token":"httptok","id":"\\ud800","result":1}'
        try:
            status, raw = _util.request(
                base + '/result', 'POST', body=raw_result,
                headers={'Content-Type': 'application/json'})
            error = json.loads(raw).get('error')
        except http.client.RemoteDisconnected:
            status, error = 'dropped', None
        assert (status, error) == (400, 'result is not encodable'), (
            status, error)
        assert list((Path(docroot) / 'results').iterdir()) == []
        health_status, health = _util.get_json(base + '/health')
        assert health_status == 200 and health['ok'] is True, (
            health_status, health)


def test_a_result_survives_a_data_root_read_under_any_locale(tmp):
    # Results are written as UTF-8; a read in the process locale raises under a
    # C locale and silently returns a different id under a Windows code page.
    # Forcing the child's locale reproduces that on any runner.
    ascii_locale = {**BRIDGE_ENV, 'LC_ALL': 'C', 'LANG': 'C',
                    'PYTHONCOERCECLOCALE': '0', 'PYTHONUTF8': '0'}
    wanted = 'shot&branch#caf\u00e9 \u4e16\u754c'
    with _util.bridge(tmp, env=ascii_locale) as (base, _docroot):
        status, _ = _util.post_json(base + '/result', {
            'token': TOK, 'tabId': 'extension', 'id': wanted,
            'result': wanted, 'error': None, 'ts': 1})
        assert status == 200, status
        status, got = _util.get_json(
            base + '/result?' + urllib.parse.urlencode(
                {'token': TOK, 'tab': 'extension'}))
        assert status == 200, (status, got)
        assert got['id'] == wanted, (repr(got.get('id')), repr(wanted))
        assert got['result'] == wanted, (repr(got.get('result')), repr(wanted))


def test_result_partial_temp_write_preserves_the_existing_slot(tmp):
    fault_dir = Path(tmp) / 'result-write-fault'
    fault_dir.mkdir()
    (fault_dir / 'sitecustomize.py').write_text(
        'import pathlib\n'
        '_real_write_bytes = pathlib.Path.write_bytes\n'
        'def _partial_result_write(path, data):\n'
        '    if path.parent.name == "results":\n'
        '        with path.open("wb") as handle:\n'
        '            handle.write(b\'{"partial":\')\n'
        '        raise OSError("injected partial result write")\n'
        '    return _real_write_bytes(path, data)\n'
        'pathlib.Path.write_bytes = _partial_result_write\n',
        encoding='utf-8')

    env = _patch_env(fault_dir)
    with _util.bridge(tmp, env=env) as (base, docroot):
        result_dir = Path(docroot) / 'results'
        result_file = result_dir / f'{NAME}.json'
        original = json.dumps({
            'token': TOK,
            'id': 'kept',
            'result': 'safe',
            'resultGeneration': 'kept-generation',
        }).encode()
        result_file.write_bytes(original)

        status, raw = _util.request(
            base + '/result', 'POST',
            body={'token': TOK, 'id': 'replacement', 'result': 'new'})
        assert status == 500, (status, raw)
        assert json.loads(raw) == {'error': 'result storage failure'}, raw
        assert result_file.read_bytes() == original
        assert sorted(path.name for path in result_dir.iterdir()) == [
            result_file.name]
        status, stored = _util.get_json(base + f'/result?token={TOK}')
        assert status == 200 and stored['id'] == 'kept', (status, stored)
        health_status, health = _util.get_json(base + '/health')
        assert health_status == 200 and health['ok'] is True, (
            health_status, health)


def _replace_fault(tmp, name, failures):
    # Windows refuses a replace while any handle is open on the target; that
    # cannot be produced on a POSIX runner, so the sharing violation is
    # injected.
    fault_dir = Path(tmp) / name
    fault_dir.mkdir()
    (fault_dir / 'sitecustomize.py').write_text(
        'import os\n'
        '_real_replace = os.replace\n'
        '_left = [' + str(failures) + ']\n'
        'def _sharing_violation(src, dst, **kw):\n'
        '    if os.path.basename(str(dst)).startswith("' + NAME + '"):\n'
        '        if _left[0]:\n'
        '            _left[0] -= 1\n'
        '            raise PermissionError(32, "injected sharing violation")\n'
        '    return _real_replace(src, dst, **kw)\n'
        'os.replace = _sharing_violation\n',
        encoding='utf-8')
    return {**BRIDGE_ENV, 'PYTHONPATH': str(fault_dir)}


def test_a_result_write_survives_a_transient_replace_failure(tmp):
    env = _replace_fault(tmp, 'transient-replace-fault', 1)
    with _util.bridge(tmp, env=env) as (base, docroot):
        status, payload = _util.post_json(base + '/result', {
            'token': TOK, 'tabId': 'retried', 'id': 'kept', 'result': 'value'})
        assert status == 200 and payload == {'ok': True}, (status, payload)
        slot = Path(docroot) / 'results' / f'{NAME}_retried.json'
        assert slot.is_file(), sorted((Path(docroot) / 'results').iterdir())
        stored = json.loads(slot.read_text(encoding='utf-8'))
        assert stored['result'] == 'value', stored


def test_a_replace_that_never_clears_is_still_answered(tmp):
    # The retry is bounded: endless retrying would hold the result lock.
    env = _replace_fault(tmp, 'permanent-replace-fault', 1000)
    with _util.bridge(tmp, env=env) as (base, _docroot):
        status, payload = _util.post_json(base + '/result', {
            'token': TOK, 'tabId': 'refused', 'id': 'lost', 'result': 'value'})
        assert status == 500, (status, payload)
        assert payload == {'error': 'result storage failure'}, payload
