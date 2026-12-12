"""Decode complete step mappings from the bounded workflow YAML subset."""
# pylint: disable=protected-access

import _yamlread as _reader
from _yamlscalar import (
    YAMLReadError,
    _strip_inline_comment,
    check_plain_scalar,
    decode_inline_scalar,
    decode_inline_value as _decode_inline_value,
    find_mapping_field,
    flow_depth,
    split_flow_collection,
    split_flow_items,
    split_mapping_field,
)
from workflow_yaml import workflow_step_items


def step_mappings(workflow, job):
    lines = _reader._lines(workflow)
    items = workflow_step_items(workflow, job)
    if items is None:
        return None
    return [
        _decode_step(lines, item.index, item.end_index, item.indent)
        for item in items
    ]


def workflow_mapping(workflow):
    lines = _reader._lines(workflow)
    return _decode_complete_mapping(
        lines, 0, len(lines), -1, 'workflow')


def complete_job_mapping(workflow, job):
    lines = _reader._lines(workflow)
    jobs = _reader._decoded_mapping_entry(
        lines, 0, len(lines), -1, 'jobs')
    if jobs is None:
        return None
    if jobs.rest.strip(' '):
        raise YAMLReadError('jobs is not a mapping')
    jobs_body = _reader._section(
        lines, jobs.index, jobs.indent)
    _reader._require_mapping_body(
        lines, *jobs_body, jobs.indent, 'jobs')
    job_entry = _reader._decoded_mapping_entry(
        lines, *jobs_body, jobs.indent, job)
    if job_entry is None:
        return None
    if job_entry.rest.strip(' '):
        raise YAMLReadError(f'job {job!r} is not a mapping')
    job_body = _reader._section(
        lines, job_entry.index, job_entry.indent)
    _reader._require_mapping_body(
        lines, *job_body, job_entry.indent, f'job {job!r}')
    return _decode_complete_mapping(
        lines, *job_body, job_entry.indent, f'job {job!r}')


def _decode_step(lines, index, end, item_indent):
    text, _ended = lines[index]
    field_indent = item_indent + 2
    fields = [(index, text[field_indent:])]
    for following in range(index + 1, end):
        if not _reader._meaningful(
                lines[following]):
            continue
        indent = _reader._indent(
            lines[following])
        if indent < field_indent:
            raise YAMLReadError('step mapping has inconsistent indentation')
        if indent == field_indent:
            text, _ended = lines[following]
            fields.append((following, text[indent:]))
    values = {}
    for offset, (field_index, field) in enumerate(fields):
        field_end = fields[offset + 1][0] if offset + 1 < len(fields) else end
        raw_key, raw_value = split_mapping_field(field, 'step')
        key = decode_inline_scalar(raw_key, 'step key')
        if key in values:
            raise YAMLReadError(f'duplicate mapping key: {key}')
        values[key] = _decode_value(
            lines, field_index, field_end, field_indent, key, raw_value)
    return values


def _decode_value(lines, index, end, indent, key, raw_value):
    value = raw_value.strip(' ')
    if not value:
        return _decode_scalar_mapping(
            lines, index + 1, end, indent, f'step {key}')
    if value[:1] in ('>', '|'):
        entry = _reader._Entry(
            index, indent, raw_value)
        return _reader._scalar_value(
            lines, entry, end, f'step {key}')
    child = _reader._first_child(
        lines, index + 1, end, indent)
    if child is None:
        return _decode_inline_value(raw_value, f'step value for {key!r}')
    if value[:1] in ('[', '{', "'", '"'):
        raise YAMLReadError(f'step {key} has unsupported nested content')
    return _decode_inline_value(
        _reader._folded_plain(
            lines, index, end, indent, value, f'step {key}'),
        f'step value for {key!r}')


def _decode_scalar_mapping(lines, start, end, parent_indent, owner):
    first = _reader._first_child(
        lines, start, end, parent_indent)
    if first is None:
        raise YAMLReadError(f'{owner} is not a scalar mapping')
    child_indent = _reader._indent(
        lines[first])
    fields = []
    for index in range(start, end):
        if not _reader._meaningful(
                lines[index]):
            continue
        indent = _reader._indent(lines[index])
        if indent <= parent_indent:
            continue
        if indent < child_indent:
            raise YAMLReadError(f'{owner} has inconsistent indentation')
        if indent != child_indent:
            continue
        text, _ended = lines[index]
        field = text[indent:]
        if field.startswith('- '):
            raise YAMLReadError(f'{owner} is not a mapping')
        fields.append((index, field))
    values = {}
    for offset, (index, field) in enumerate(fields):
        field_end = fields[offset + 1][0] if offset + 1 < len(fields) else end
        raw_key, raw_value = split_mapping_field(field, owner)
        key = decode_inline_scalar(raw_key, f'{owner} key')
        if key in values:
            raise YAMLReadError(f'duplicate mapping key: {key}')
        value = raw_value.strip(' ')
        if value[:1] in ('>', '|'):
            entry = _reader._Entry(
                index, child_indent, raw_value)
            values[key] = _reader._scalar_value(
                lines, entry, field_end, f'{owner} value for {key!r}')
            continue
        child = _reader._first_child(
            lines, index + 1, field_end, child_indent)
        if child is not None:
            raise YAMLReadError(
                f'{owner} has an unsupported nested mapping value')
        values[key] = _decode_inline_value(
            raw_value, f'{owner} value for {key!r}')
    return values


def _decode_complete_mapping(lines, start, end, parent_indent, owner):
    first = _reader._first_child(lines, start, end, parent_indent)
    if first is None:
        raise YAMLReadError(f'{owner} is not a mapping')
    field_indent = _reader._indent(lines[first])
    fields = []
    index = start
    while index < end:
        if not _reader._meaningful(lines[index]):
            index += 1
            continue
        indent = _reader._indent(lines[index])
        if indent < field_indent:
            raise YAMLReadError(f'{owner} has inconsistent indentation')
        if indent != field_indent:
            index += 1
            continue
        text, _ended = lines[index]
        field = text[indent:]
        if field.startswith('- '):
            raise YAMLReadError(f'{owner} is not a mapping')
        fields.append((index, field))
        index = _field_extent(lines, index, end, indent, field, owner) + 1
    values = {}
    for offset, (index, field) in enumerate(fields):
        field_end = fields[offset + 1][0] if offset + 1 < len(
            fields) else end
        raw_key, raw_value = split_mapping_field(field, owner)
        key = decode_inline_scalar(raw_key, f'{owner} key')
        if key in values:
            raise YAMLReadError(f'duplicate mapping key: {key}')
        values[key] = _decode_complete_value(
            lines, index, field_end, field_indent, key, raw_value,
            owner)
    return values


def _decode_complete_value(
        lines, index, end, indent, key, raw_value, owner):
    value = _strip_inline_comment(raw_value.strip(' '))
    if value[:1] in ('>', '|'):
        entry = _reader._Entry(index, indent, raw_value)
        return _reader._scalar_value(
            lines, entry, end, f'{owner} {key}')
    if value:
        joined, close = _flow_extent(lines, index, end, value)
        child = _reader._first_child(lines, close + 1, end, indent)
        if child is not None and joined is None and (
                value[:1] not in ('[', '{', "'", '"')):
            joined = _reader._folded_plain(
                lines, index, end, indent, raw_value.strip(' '),
                f'{owner} {key}')
        elif child is not None:
            raise YAMLReadError(
                f'{owner} {key} has unsupported nested content')
        return _decode_complete_inline(
            joined or value, f'{owner} value for {key!r}')
    item_end = _indentless_end(lines, index, end, indent)
    if item_end > index + 1:
        return _decode_complete_sequence(
            lines, index + 1, item_end, indent - 1, f'{owner} {key}')
    child = _reader._first_child(lines, index + 1, end, indent)
    if child is None:
        # `key:` alone is YAML's null; only a quoted empty scalar is `''`.
        return None
    child_indent = _reader._indent(lines[child])
    text, _ended = lines[child]
    if text[child_indent:].startswith('- '):
        return _decode_complete_sequence(
            lines, index + 1, end, indent, f'{owner} {key}')
    return _decode_complete_mapping(
        lines, index + 1, end, indent, f'{owner} {key}')


def _flow_extent(lines, index, end, value):
    # Extent is the bracket depth, not indentation: a continuation at the key's
    # own indent still belongs.
    # Returns `(None, index)` when no collection outlives its first line.
    depth = flow_depth(value) if value[:1] in ('[', '{') else 0
    if depth <= 0:
        return None, index
    parts = [value]
    close = end - 1
    for following in range(index + 1, end):
        if not _reader._meaningful(lines[following]):
            continue
        text, _ended = lines[following]
        part = _strip_inline_comment(text.strip(' '))
        parts.append(part)
        depth += flow_depth(part)
        if depth <= 0:
            close = following
            break
    return ' '.join(part for part in parts if part), close


def _value_extent(lines, index, end, text, owner):
    try:
        _raw_key, text = split_mapping_field(text, owner)
    except YAMLReadError as error:
        if str(error) != f'{owner} has an unsupported mapping field':
            raise
        # A non-field sequence item uses its whole text as the value.
    _joined, close = _flow_extent(
        lines, index, end, _strip_inline_comment(text.strip(' ')))
    return close


def _field_extent(lines, index, end, indent, field, owner):
    # A field with an empty inline value may carry its sequence at the field's
    # own indent.
    close = _value_extent(lines, index, end, field, owner)
    try:
        _raw_key, raw_value = split_mapping_field(field, owner)
    except YAMLReadError as error:
        if str(error) != f'{owner} has an unsupported mapping field':
            raise
        return close
    if _strip_inline_comment(raw_value.strip(' ')):
        return close
    return max(close, _indentless_end(lines, index, end, indent) - 1)


def _indentless_end(lines, index, end, indent):
    # Returns the line after a sequence written at its key's own indent, which
    # ends at the first non-item line there.
    last = index + 1
    started = False
    following = index + 1
    while following < end:
        if not _reader._meaningful(lines[following]):
            following += 1
            continue
        row_indent = _reader._indent(lines[following])
        text, _ended = lines[following]
        if row_indent < indent:
            break
        if row_indent == indent:
            if not text[indent:].startswith('- '):
                break
            started = True
        following += 1
        if started:
            last = following
    return last


def _decode_complete_sequence(lines, start, end, parent_indent, owner):
    first = _reader._first_child(lines, start, end, parent_indent)
    if first is None:
        raise YAMLReadError(f'{owner} is not a sequence')
    item_indent = _reader._indent(lines[first])
    items = []
    index = start
    while index < end:
        if not _reader._meaningful(lines[index]):
            index += 1
            continue
        indent = _reader._indent(lines[index])
        if indent < item_indent:
            raise YAMLReadError(f'{owner} has inconsistent indentation')
        if indent != item_indent:
            index += 1
            continue
        text, _ended = lines[index]
        field = text[indent:]
        if not field.startswith('- '):
            raise YAMLReadError(f'{owner} contains a non-item')
        items.append(index)
        index = _value_extent(lines, index, end, field[2:], owner) + 1
    decoded = []
    for offset, index in enumerate(items):
        item_end = items[offset + 1] if offset + 1 < len(
            items) else end
        text, _ended = lines[index]
        raw_value = text[item_indent + 2:]
        try:
            split_mapping_field(raw_value, owner)
        except YAMLReadError:
            mapping_item = False
        else:
            mapping_item = True
        if not mapping_item:
            joined, close = _flow_extent(
                lines, index, item_end,
                _strip_inline_comment(raw_value.strip(' ')))
            child = _reader._first_child(
                lines, close + 1, item_end, item_indent)
            if child is not None:
                raise YAMLReadError(
                    f'{owner} scalar item has unsupported nested content')
            decoded.append(_decode_complete_inline(
                joined or raw_value, f'{owner} item'))
            continue
        decoded.append(_decode_complete_sequence_mapping(
            lines, index, item_end, item_indent, owner))
    return decoded


def _decode_complete_sequence_mapping(
        lines, index, end, item_indent, owner):
    text, _ended = lines[index]
    field_indent = item_indent + 2
    fields = [(index, text[field_indent:])]
    following = _field_extent(
        lines, index, end, field_indent, text[field_indent:], owner) + 1
    while following < end:
        if not _reader._meaningful(lines[following]):
            following += 1
            continue
        indent = _reader._indent(lines[following])
        if indent < field_indent:
            raise YAMLReadError(
                f'{owner} mapping has inconsistent indentation')
        if indent != field_indent:
            following += 1
            continue
        text, _ended = lines[following]
        fields.append((following, text[indent:]))
        following = _field_extent(
            lines, following, end, indent, text[indent:], owner) + 1
    values = {}
    for offset, (field_index, field) in enumerate(fields):
        field_end = fields[offset + 1][0] if offset + 1 < len(
            fields) else end
        raw_key, raw_value = split_mapping_field(field, owner)
        key = decode_inline_scalar(raw_key, f'{owner} key')
        if key in values:
            raise YAMLReadError(f'duplicate mapping key: {key}')
        values[key] = _decode_complete_value(
            lines, field_index, field_end, field_indent, key,
            raw_value, owner)
    return values


def _decode_flow_collection(opening, body, owner):
    if not body.strip(' '):
        return [] if opening == '[' else {}
    items = split_flow_items(body, owner)
    if opening == '[':
        return [_decode_flow_item(item, f'{owner} item') for item in items]
    values = {}
    for item in items:
        key, value = _decode_flow_pair(item.strip(' '), owner)
        if key in values:
            raise YAMLReadError(f'duplicate mapping key: {key}')
        values[key] = value
    return values


def _decode_flow_pair(text, owner):
    # YAML may leave a flow mapping entry's value null.
    raw_key, raw_value = find_mapping_field(text, owner) or (text, '')
    key = decode_inline_scalar(raw_key, f'{owner} key')
    if not raw_value.strip(' '):
        return key, None
    return key, _decode_complete_inline(
        raw_value, f'{owner} value for {key!r}')


def _decode_flow_item(item, owner):
    # `[a: b]` and `[a:]` are sequences of one mapping, not scalars containing
    # a colon.
    text = item.strip(' ')
    collection = split_flow_collection(text, owner)
    if collection is not None:
        return _decode_flow_collection(*collection, owner)
    if find_mapping_field(text, owner) is None:
        return _decode_complete_inline(item, owner)
    return dict((_decode_flow_pair(text, owner),))


def _decode_complete_inline(raw_value, owner):
    value = _strip_inline_comment(raw_value.strip(' '))
    flow = split_flow_collection(value, owner)
    if flow is not None:
        return _decode_flow_collection(*flow, owner)
    if value.startswith(("'", '"')):
        return decode_inline_scalar(value, owner)
    if not value:
        raise YAMLReadError(f'{owner} has an unsupported plain scalar')
    return check_plain_scalar(value, owner)
