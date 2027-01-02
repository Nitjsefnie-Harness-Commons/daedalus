#!/usr/bin/env python3
"""No name under the data root shows the token it belongs to."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _bridge import BRIDGE_ENV, NAME, TOK, put_command  # noqa: E402

_RESULT = {'token': TOK, 'tabId': '7', 'id': 'r', 'result': 'kept'}
_UPLOAD = {'token': TOK, 'id': 'up', 'data': 'eA==', 'filename': 'a.txt'}


def _names(docroot):
    return sorted(str(path.relative_to(docroot))
                  for path in Path(docroot).rglob('*'))


def _fill(base):
    for tab in ({}, {'tab': '7'}, {'tab': 'extension', 'type': 'tabs'}):
        assert put_command(
            base, {'token': TOK, 'id': 'c', 'code': '1', **tab})[0] == 200
    for path, body in (('/result', {**_RESULT, '_did': 'did-1'}),
                       ('/upload', _UPLOAD)):
        assert _util.post_json(base + path, body)[0] == 200


def test_no_stored_name_shows_the_token(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        _fill(base)
        names = _names(docroot)
        for kind in ('commands', 'results', 'uploads'):
            assert any(name.startswith(kind) and NAME in name
                       for name in names), (kind, names)
        assert not [name for name in names if TOK in name], names


def test_what_an_older_bridge_named_after_the_token_is_still_served(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        _fill(base)
    present = _names(docroot)
    for path in sorted(Path(docroot).rglob(f'{NAME}*'), reverse=True):
        path.rename(path.with_name(path.name.replace(NAME, TOK)))
    legacy = Path(docroot) / 'commands' / f'{TOK}.json'
    legacy.write_text('{}', encoding='utf-8')
    assert _names(docroot) != present, 'the fixture renamed nothing'
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _):
        legacy.unlink()
        assert _names(docroot) == present
        for query in ('', '&tab=7', '&delivery=did-1'):
            body = _util.get_json(base + f'/result?token={TOK}{query}')[1]
            assert body.get('result') == 'kept', (query, body)
        listed = _util.get_json(base + f'/upload?token={TOK}')[1]
        assert [row['path'] for row in listed] == ['up/a.txt'], listed


def test_a_taken_name_keeps_both_and_says_so_without_the_token(tmp):
    token = 'a-token-longer-than-its-prefix'
    name = _util.token_name(token)
    results = Path(tmp) / 'docroot' / 'results'
    results.mkdir(parents=True)
    for stem in (token, name):
        (results / f'{stem}.json').write_text(stem, encoding='utf-8')
    log = []
    with _util.bridge(tmp, env=BRIDGE_ENV, output=log):
        pass
    for stem in (token, name):
        assert (results / f'{stem}.json').read_text(
            encoding='utf-8') == stem
    said = [line for line in log if '[TOKEN-NAMES]' in line]
    assert len(said) == 1 and 'results: ' in said[0], log
    assert token not in ''.join(log), log
