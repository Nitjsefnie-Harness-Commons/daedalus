"""Line-level helpers shared by the workflow readers; none decodes a scalar."""
from dataclasses import dataclass

from _yamlscalar import YAMLReadError


@dataclass(frozen=True)
class _Entry:
    index: int
    indent: int
    rest: str = ''


def _lines(workflow):
    # A byte-order mark is stripped only as the first character, like a real
    # parser; elsewhere it is data.
    if not isinstance(workflow, str):
        raise YAMLReadError('workflow must be a string')
    if workflow[:1] == '\ufeff':
        workflow = workflow[1:]
    return [
        (line.rstrip('\r\n'), line.endswith(('\r', '\n')))
        for line in workflow.splitlines(keepends=True)
    ]


def _entry(line):
    text, _ended = line
    indent = len(text) - len(text.lstrip(' '))
    body = text[indent:]
    name, colon, rest = body.partition(':')
    if (not colon or not name or name != name.strip(' ')
            or rest and rest[0] != ' '):
        raise YAMLReadError(f'unsupported YAML mapping line: {text!r}')
    return indent, rest


def _meaningful(line):
    text, _ended = line
    return bool(text.strip(' ')) and not text.lstrip(' ').startswith('#')


def _comment(line):
    text, _ended = line
    return text.lstrip(' ').startswith('#')


def _indent(line):
    text, _ended = line
    count = len(text) - len(text.lstrip(' '))
    if '\t' in text[:count] or text[:1] == '\t':
        raise YAMLReadError('tabs in YAML indentation are unsupported')
    return count


def _top_level_entry(lines, name):
    matches = []
    for index, line in enumerate(lines):
        if not _meaningful(line) or _indent(line) != 0:
            continue
        _entry(line)
        text, _ended = line
        key = text.partition(':')[0]
        if key == name:
            matches.append(index)
    if len(matches) > 1:
        raise YAMLReadError(f'duplicate top-level key: {name}')
    return matches[0] if matches else None


def _section(lines, start, parent_indent):
    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if _meaningful(line) and _indent(line) <= parent_indent:
            end = index
            break
    return start + 1, end


def _first_child(lines, start, end, parent_indent):
    for index in range(start, end):
        line = lines[index]
        if _meaningful(line) and _indent(line) > parent_indent:
            return index
    return None
