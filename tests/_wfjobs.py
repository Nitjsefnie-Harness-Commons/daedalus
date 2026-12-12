"""Jobs decode and file discovery shared by the workflow-structure gates."""
import re
from dataclasses import dataclass
from pathlib import Path

from _repo import ROOT
from _yamlread import (
    _decoded_mapping_entry, _indent, _lines, _meaningful, _section,
)
from _yamlscalar import (
    YAMLReadError, decode_inline_scalar, split_mapping_field,
)
from _yamlsteps import _decode_complete_value

WORKFLOW_EXTENSIONS = ('.yml', '.yaml')


@dataclass(frozen=True)
class Workflow:
    path: Path
    jobs: dict
    starts: dict
    bounds: dict


def bound_source(workflow, name):
    return workflow.bounds.get(name)


def _bound_source(lines, body, jobs_indent, name):
    entry = _decoded_mapping_entry(lines, *body, jobs_indent, name)
    if entry is None:
        return None
    indent = None
    for index in range(*_section(lines, entry.index, entry.indent)):
        line = lines[index]
        if not _meaningful(line):
            continue
        row_indent = _indent(line)
        if indent is None:
            indent = row_indent
        if row_indent != indent:
            continue
        text, _ended = line
        field = text[row_indent:]
        if field.startswith('- '):
            continue
        raw_key, rest = split_mapping_field(field, 'job')
        if decode_inline_scalar(raw_key, 'job key') == 'timeout-minutes':
            return rest.strip(' ')
    return None


def workflow_files(directory=None):
    root = ROOT / '.github' / 'workflows'
    if directory is not None:
        root = Path(directory)
    paths = sorted(
        path for path in root.iterdir()
        if path.is_file() and path.suffix in WORKFLOW_EXTENSIONS)
    if not paths:
        raise YAMLReadError(f'no workflow files under {root}')
    return paths


_RUN_PATH_TOKEN = re.compile(r'^[A-Za-z0-9_./-]*$')


def run_path_candidates(run_text):
    # Tokens stripped of edge `"'();,` are candidates when made only of
    # letters, digits, `_./-`, with a `/`, not starting `./`, `../` or `/`
    # and not ending with one. A green proves each path is tracked at a root
    # checkout's layout, not that the step executes; every job on main checks
    # out at the root (release.yml's one `working-directory: dist` step names
    # no candidates).
    candidates = set()
    for token in run_text.split():
        token = token.strip('\'"();,')
        if (_RUN_PATH_TOKEN.match(token)
                and '/' in token
                and not token.startswith(('./', '../', '/'))
                and not token.endswith('/')):
            candidates.add(token)
    return sorted(candidates)


def unresolved_run_paths(run_text, tracked):
    return [path for path in run_path_candidates(run_text)
            if path not in tracked]


def jobs_mapping(workflow):
    lines = _lines(workflow)
    jobs = _decoded_mapping_entry(lines, 0, len(lines), -1, 'jobs')
    if jobs is None:
        return None
    return _jobs_value(lines, jobs)


def load(path):
    try:
        return _decoded(path, path.read_text(encoding='utf-8'))
    except UnicodeDecodeError as error:
        raise YAMLReadError(f'{path.name}: not UTF-8 text: {error}'
                            ) from error
    except YAMLReadError as error:
        raise _located(path, error) from error


def _decoded(path, source):
    lines = _lines(source)
    jobs = _decoded_mapping_entry(lines, 0, len(lines), -1, 'jobs')
    if jobs is None:
        raise YAMLReadError('declares no jobs mapping')
    text = lines[jobs.index][0].strip()
    body = _section(lines, jobs.index, jobs.indent)
    try:
        value = _jobs_value(lines, jobs)
    except YAMLReadError as error:
        raise YAMLReadError(
            f'{jobs.index + 1}: {text!r}: {error}') from error
    starts = {name: _header(lines, body, jobs.indent, name,
                            (jobs.index + 1, text))
              for name in value}
    bounds = {name: _bound_source(lines, body, jobs.indent, name)
              for name in value}
    return Workflow(path, value, starts, bounds)


def _located(path, error):
    message = str(error)
    if message.startswith(f'{path.name}:'):
        return error
    return YAMLReadError(f'{path.name}: {message}')


def _jobs_value(lines, jobs):
    body = _section(lines, jobs.index, jobs.indent)
    value = _decode_complete_value(
        lines, jobs.index, body[1], jobs.indent, 'jobs', jobs.rest,
        'workflow')
    if not isinstance(value, dict):
        raise YAMLReadError('jobs is not a mapping')
    for name, job in value.items():
        if not isinstance(job, dict):
            raise YAMLReadError(f'job {name!r} is not a mapping')
    if not value:
        raise YAMLReadError('the jobs mapping declares no job')
    return value


def _header(lines, body, jobs_indent, name, fallback):
    # Only an inline flow-mapped jobs value leaves a job no header line of its
    # own; the jobs line is then where it lives.
    entry = _decoded_mapping_entry(lines, *body, jobs_indent, name)
    if entry is None:
        return fallback
    return entry.index + 1, lines[entry.index][0].strip()
