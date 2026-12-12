"""Test-side half of `scripts/ci/yamlscalar.py`: flow-collection splitters only
the test readers use."""
import re
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'ci'))
from yamlscalar import (  # noqa: E402
    YAMLReadError,
    _strip_inline_comment,
    _unquoted,
    decode_inline_scalar,
    find_mapping_field,
    split_mapping_field,
)


__all__ = (
    'YAMLReadError',
    '_strip_inline_comment',
    'check_plain_scalar',
    'decode_inline_scalar',
    'decode_inline_value',
    'find_mapping_field',
    'flow_depth',
    'split_flow_collection',
    'split_flow_items',
    'split_mapping_field',
)


_FORBIDDEN_LEADERS = (
    '&', '*', '!', '@', '`', ':', '- ', '? ', ',', ']', '}', '%', '|', '>')
_EXPRESSION = re.compile(r'^\$\{\{ [A-Za-z0-9_.*()[\]]+ \}\}$')
_PLAIN_WITH_SPACES = re.compile(
    r'^[A-Za-z0-9_.][-A-Za-z0-9_.@/+$() ]*$')


def check_plain_scalar(value, owner):
    # Both workflow readers apply this, so neither returns raw what the other
    # rejects.
    if value in ('-', '?') or value.startswith(_FORBIDDEN_LEADERS):
        raise YAMLReadError(f'{owner} has an unsupported plain scalar')
    if ': ' in value or '\t' in value or any(
            ord(char) < 0x20 or 0xd800 <= ord(char) <= 0xdfff
            for char in value):
        raise YAMLReadError(f'{owner} has an unsupported plain scalar')
    return value


def decode_inline_value(raw_value, owner):
    value = raw_value.strip(' ')
    if (_EXPRESSION.fullmatch(value)
            or _PLAIN_WITH_SPACES.fullmatch(value)):
        return value
    return decode_inline_scalar(raw_value, owner)


def flow_depth(text):
    # A flow collection spans exactly the lines its brackets hold open.
    depth = 0
    for _index, _char, current in _unquoted(text):
        depth = current
    return depth


def split_flow_collection(value, owner):
    opening = value[:1]
    if opening not in ('[', '{'):
        return None
    closing = ']' if opening == '[' else '}'
    if len(value) < 2 or not value.endswith(closing):
        raise YAMLReadError(f'{owner} has an unbalanced flow collection')
    return opening, value[1:-1]


def split_flow_items(body, owner):
    # A trailing comma terminates the last entry; an interior empty item is
    # malformed.
    items = []
    start = 0
    for index, char, depth in _unquoted(body, owner, flow=True):
        if char == ',' and depth == 0:
            items.append(body[start:index])
            start = index + 1
    items.append(body[start:])
    if len(items) > 1 and not items[-1].strip(' '):
        items.pop()
    if any(not item.strip(' ') for item in items):
        raise YAMLReadError(f'{owner} has an empty flow item')
    return items
