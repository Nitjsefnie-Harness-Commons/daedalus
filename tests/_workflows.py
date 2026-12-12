"""Reads a workflow's `on:` block without a YAML parser; unsupported syntax
raises, never a partial result."""
import re

_PLAIN_KEY = re.compile(r'[a-z0-9_-]+')
_PLAIN_MAPPING = re.compile(r':(?:[ \t]|$)')
_NOT_PROVABLY_STRING_SCALARS = (
    re.compile(r'^(?:y|yes|n|no|true|false|on|off)$', re.IGNORECASE),
    re.compile(r'^(?:null|~)$', re.IGNORECASE),
    re.compile(
        r'^(?:[-+]?0[bB][0-1_]+|[-+]?0[oO][0-7_]+'
        r'|[-+]?0[xX][0-9a-fA-F_]+|[-+]?0[0-7_]+'
        r'|[-+]?(?:0|[1-9][0-9_]*)'
        r'|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+)$'),
    re.compile(
        r'^(?:[-+]?(?:[0-9][0-9_]*\.[0-9_]*|'
        r'\.[0-9][0-9_]*)(?:[eE][-+]?[0-9]+)?'
        r'|[-+]?[0-9]+[eE][-+]?[0-9]+'
        r'|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*'
        r'|[-+]?\.inf|\.nan)$', re.IGNORECASE),
    re.compile(
        r'^[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}'
        r'(?:[Tt ]+[0-9]{1,2}:[0-9]{2}:[0-9]{2}'
        r'(?:\.[0-9]*)?(?:[ \t]*(?:Z|[-+][0-9]{1,2}'
        r'(?::[0-9]{2})?))?)?$'),
)


def _indent(line):
    # A tab in indentation has no width; counting it as zero hid every filter
    # below it.
    width = len(line) - len(line.lstrip(' \t'))
    if '\t' in line[:width]:
        raise AssertionError(f'tab in the indentation of {line!r}')
    return width


def _mapping_key(stripped, filename='workflow'):
    if '\t' in stripped:
        raise AssertionError(
            f'{filename}: tab in mapping entry: {stripped!r}')
    stripped = stripped.strip()
    if not stripped or stripped.startswith('#'):
        return None
    if stripped == '-' or stripped.startswith(('- ', '-\t')):
        return None
    quote = ''
    escaped = False
    colon = None
    for index, char in enumerate(stripped):
        if quote:
            if escaped:
                escaped = False
                continue
            if quote == '"' and char == '\\':
                escaped = True
                continue
            if char == quote:
                if (index + 1 < len(stripped)
                        and stripped[index + 1] == quote == "'"):
                    escaped = True
                    continue
                quote = ''
            continue
        if char in '"\'':
            quote = char
            continue
        if char == '#' and (index == 0 or stripped[index - 1].isspace()):
            return None
        if char == ':' and (
                index + 1 == len(stripped)
                or stripped[index + 1].isspace()):
            colon = index
            break
    if colon is None:
        if stripped[0] in '"\'' and ':' in stripped:
            raise AssertionError(
                f'{filename}: unsupported mapping key: {stripped!r}')
        return None
    key = stripped[:colon].strip()
    if not _PLAIN_KEY.fullmatch(key):
        raise AssertionError(
            f'{filename}: unsupported mapping key: {key!r}')
    return key, stripped[colon + 1:].strip()


def _entry(line, filename='workflow'):
    indent = _indent(line)
    entry = _mapping_key(line, filename)
    if entry is None:
        return None
    return indent, entry[0], entry[1]


def _option_indent(lines, filename='workflow'):
    # A deeper `paths-ignore:` belongs to something nested, not to the event.
    entries = [entry for entry in
               (_entry(line, filename) for line in lines)
               if entry is not None]
    if not entries:
        return None
    option_indent = min(entry[0] for entry in entries)
    seen = set()
    for entry in entries:
        if entry[0] != option_indent:
            continue
        if entry[1] in seen:
            raise AssertionError(
                f'{filename}: duplicate event option {entry[1]!r}')
        seen.add(entry[1])
    return option_indent


def _event_option_keys(lines, filename='workflow'):
    option_indent = _option_indent(lines, filename)
    return [entry[1] for entry in
            (_entry(line, filename) for line in lines)
            if entry is not None and entry[0] == option_indent]


def _uncommented(value):
    # A quote opens only at a scalar's first non-space character, also after a
    # flow comma.
    quote = ''
    scalar_start = True
    flow_depth = 0
    for index, char in enumerate(value):
        if quote:
            if char == quote:
                quote = ''
            continue
        if char.isspace():
            continue
        if char == '[' and scalar_start:
            flow_depth += 1
            scalar_start = True
            continue
        if char == ']' and flow_depth:
            flow_depth -= 1
            scalar_start = False
            continue
        if char == ',' and flow_depth:
            scalar_start = True
            continue
        if char in '\'"' and scalar_start:
            quote = char
            scalar_start = False
            continue
        if char == '#' and index and value[index - 1].isspace():
            return value[:index]
        scalar_start = False
    return value


def _scalar(value, filename='workflow', unsupported=None):
    value = _uncommented(value).strip()
    failure = unsupported or (
        f'{filename}: unsupported scalar value: {value!r}')
    if re.fullmatch(r'[|>][0-9+-]*', value):
        raise AssertionError(failure)
    if (not value or value[0] in '!&*@`%]}|>,'
            or '\t' in value):
        raise AssertionError(failure)
    quoted = value and value[0] in "'\""
    if quoted or (value and value[-1] in "'\""):
        if not (quoted and len(value) >= 2 and value[-1] == value[0]):
            raise AssertionError(failure)
        body = value[1:-1]
        if '\\' in body or value[0] in body:
            raise AssertionError(failure)
        return body
    if (value.startswith(('#', '[', '{'))
            or value in ('-', '?', ':')
            or value.startswith(('- ', '? ', ': '))
            or _PLAIN_MAPPING.search(value)
            or any(pattern.fullmatch(value)
                   for pattern in _NOT_PROVABLY_STRING_SCALARS)):
        raise AssertionError(failure)
    return value


def _flow_item_has_mapping_syntax(item):
    return (item[-1] in "'\"[]{}:" or any(char in item for char in '[]{}')
            or ': ' in item)


def _flow_sequence(value, key, filename='workflow'):
    value = _uncommented(value).strip()
    unsupported = f'{filename}: {key} has an unsupported value: {value!r}'
    if not (value.startswith('[') and value.endswith(']')):
        raise AssertionError(unsupported)
    content = value[1:-1].strip()
    if not content:
        return []

    items = []
    start = 0
    quote = ''
    scalar_start = True
    for index, char in enumerate(content):
        if quote:
            if char == quote:
                quote = ''
            continue
        if char.isspace() and scalar_start:
            continue
        if char in "'\"" and scalar_start:
            quote = char
            scalar_start = False
        elif char == ',':
            item = content[start:index].strip()
            if not item:
                raise AssertionError(unsupported)
            items.append(item)
            start = index + 1
            scalar_start = True
        else:
            scalar_start = False
    if quote:
        raise AssertionError(unsupported)
    item = content[start:].strip()
    if not item:
        raise AssertionError(unsupported)
    items.append(item)

    result = []
    for item in items:
        if item[0] in "'\"":
            result.append(_scalar(item, filename, unsupported))
            continue
        if item[0] in '!&*':
            raise AssertionError(unsupported)
        if any(char in item for char in "'\""):
            raise AssertionError(unsupported)
        # `[a: b]` is a mapping in YAML even without braces.
        if _flow_item_has_mapping_syntax(item):
            raise AssertionError(unsupported)
        result.append(_scalar(item, filename, unsupported))
    return result


def _workflow_path_filters(lines, filename='workflow'):
    filters = {}
    option_indent = _option_indent(lines, filename)

    for index, line in enumerate(lines):
        current = _entry(line, filename)
        if current is None or current[1] not in ('paths', 'paths-ignore'):
            continue
        if current[0] != option_indent:
            continue
        indent, key, value = current
        if key in filters:
            # Silent last-wins would describe a document the workflow does not
            # contain.
            raise AssertionError(
                f'{filename}: duplicate event option {key!r}')
        value = value.strip()
        if value.startswith('#'):
            # A comment on the key's own line is not its value; the block
            # sequence below is.
            value = ''
        if value:
            filters[key] = _flow_sequence(value, key, filename)
            continue

        values = []
        item_indent = None
        for following in lines[index + 1:]:
            next_entry = _entry(following, filename)
            if next_entry is not None and next_entry[0] <= indent:
                break
            stripped = following.strip()
            if not stripped or stripped.startswith('#'):
                continue
            if stripped.startswith('-'):
                following_indent = _indent(following)
                if item_indent is None:
                    item_indent = following_indent
                elif following_indent != item_indent:
                    raise AssertionError(
                        f'{filename}: unsupported block sequence line: '
                        f'{stripped!r}')
                values.append(_scalar(stripped[1:], filename))
            elif item_indent is not None and _indent(following) > item_indent:
                raise AssertionError(
                    f'{filename}: unsupported block sequence continuation: '
                    f'{stripped!r}')
        if item_indent is None:
            raise AssertionError(
                f'{filename}: unsupported scalar value: {value!r}')
        filters[key] = values
    return filters


def _workflow_triggers(workflow, filename='workflow'):
    """The `on:` mapping as {trigger name: its indented lines}; stdlib only, no
    YAML parse."""
    if workflow.startswith('\ufeff'):
        workflow = workflow[1:]
    lines = workflow.splitlines()
    on_index = None
    for index, line in enumerate(lines):
        if _indent(line):
            continue
        entry = _mapping_key(line, filename)
        if entry is None or entry[0] != 'on':
            continue
        if on_index is not None:
            raise AssertionError(f'{filename}: duplicate on: blocks')
        value = entry[1]
        if value and not value.startswith('#'):
            raise AssertionError(
                f'{filename}: inline on: block is not understood: {line!r}')
        on_index = index
        # No `break`: a second top-level `on:` must still be seen and refused.

    assert on_index is not None, (
        f'{filename}: no understood top-level on: block')
    triggers, current = {}, None
    for line in lines[on_index + 1:]:
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        indent = _indent(line)
        if not indent:
            break
        # A `-` item at the trigger indent (`schedule:` crons) belongs to the
        # trigger above, not a key.
        if indent == 2 and not stripped.startswith('-'):
            # Not a bare `endswith(':')`: `workflow_dispatch: {}` or a trailing
            # comment is still that trigger.
            entry = _mapping_key(line, filename)
            if entry is not None:
                name, rest = entry
                # Inline options are never collected: `push: {branches:
                # [main]}` would read as no filters.
                if rest not in ('', '{}', 'null', '~') and not (
                        rest.startswith('#')):
                    raise AssertionError(
                        f'{filename}: inline value for {name!r} is not'
                        ' understood')
                if name in triggers:
                    raise AssertionError(
                        f'{filename}: duplicate trigger {name!r}')
                triggers[name] = []
                current = name
                continue
        if current is not None:
            triggers[current].append(line)
    assert triggers, f'{filename}: on: block has no understood triggers'
    return triggers


def _trigger_names(workflow):
    return set(_workflow_triggers(workflow))
