"""Reads every raise the composition's modules spell, so each MCP tool refusal
needs a witness."""
import ast
import collections
import dis
import importlib.util
import inspect
from pathlib import Path
import types

from _mcp_import_closure import dotted_module


GUARD_SHAPES = '''
try:
    raise ValueError('at module level')
except ValueError:
    pass


def guard(value):
    if value < 1:
        raise ValueError('guarded')
    if value:
        pass
    else:
        raise RuntimeError('in an else')
    assert value < 1000
    raise RuntimeError('guarded by nothing')


def handler(text):
    try:
        return int(text)
    except ValueError:
        raise RuntimeError('re-raised from a handler') from None


def nested(value):
    if value < 0 or value > 10:
        try:
            raise ValueError('refused inside a try')
        finally:
            pass


def chained(value):
    if value is None:
        pass
    elif value:
        raise RuntimeError('in an elif')
    else:
        raise RuntimeError('in an else chain')


def looped(value):
    while value > 10 or value < -10:
        raise RuntimeError('in a while body')
    while value < 0 or value > 100:
        break
    else:
        raise RuntimeError('in a while else')
    while True:
        raise RuntimeError('in a while True')


def scoped(value):
    class Nested:
        if value is None:
            raise RuntimeError('in a class body')


def blocked(values):
    if values is None or not values:
        with values:
            raise RuntimeError('in a with body')
    for value in values or []:
        break
    else:
        raise RuntimeError('in a for else')


def joined(first, second):
    if not (first and second):
        raise RuntimeError('a conjunction is one condition')
'''

# The `assert` in GUARD_SHAPES spells no site; the set equality is what holds
# that open.
GUARD_SHAPE_SITES = {
    ('guard_shapes', '', "raise ValueError('at module level')"),
    ('guard_shapes', 'guard', 'value < 1'),
    ('guard_shapes', 'guard', 'not (value)'),
    ('guard_shapes', 'guard', "raise RuntimeError('guarded by nothing')"),
    ('guard_shapes', 'handler',
     "raise RuntimeError('re-raised from a handler') from None"),
    ('guard_shapes', 'nested', 'value < 0 or value > 10'),
    ('guard_shapes', 'chained', 'value'),
    ('guard_shapes', 'chained', 'not (value)'),
    ('guard_shapes', 'looped', 'value > 10 or value < -10'),
    ('guard_shapes', 'looped', 'not (value < 0 or value > 100)'),
    ('guard_shapes', 'looped', 'True'),
    ('guard_shapes', 'scoped', 'value is None'),
    ('guard_shapes', 'blocked', 'values is None or not values'),
    ('guard_shapes', 'blocked', "raise RuntimeError('in a for else')"),
    ('guard_shapes', 'joined', 'not (first and second)'),
}

SELECT_SHAPES = '''
def inner(value):
    if value is None:
        raise ValueError('none refused')


def middle(value):
    inner(value); raise RuntimeError('shares the call line')
'''


def _contains_or(test):
    return any(isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or)
               for node in ast.walk(test))


def _enclosing_function(node, parents):
    while node is not None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node.name
        node = parents.get(node)
    return ''


def _unguarded_text(node):
    # A bare re-raise unparses to `raise` anywhere, so it carries its line to
    # avoid collisions.
    if node.exc is None:
        return f'bare raise at line {node.lineno}'
    return ast.unparse(node)


# Enclosing statements that do not decide whether a raise runs. A loop's
# iterable is not set by the caller; a loop's `else` runs on "no break
# happened", which is no source expression (`while`'s is read as `not (test)`,
# an over-approximation). A form in neither this table nor _controlling_test is
# refused, so a statement Python adds later fails the scan rather than keying
# on the raise's own text.
TRANSPARENT_STATEMENTS = (
    ast.AsyncFor, ast.AsyncWith, ast.ClassDef, ast.ExceptHandler, ast.For,
    ast.Try, ast.TryStar, ast.With,
)


def _controlling_test(statement, child, module, lineno):
    # `negated` marks the branch a test does not guard (an `else`, a `while`'s
    # else), where the raise runs once the test is false.
    if isinstance(statement, (ast.If, ast.While)):
        return statement.test, child in statement.orelse
    if isinstance(statement, TRANSPARENT_STATEMENTS):
        return None
    # A `match` case carries no line of its own; the raise's line names it.
    where = getattr(statement, 'lineno', None)
    at = f' (line {where})' if where is not None else ''
    raise AssertionError(
        f'{module}:{lineno}: a raise under {type(statement).__name__!r}{at} '
        'is decided by a construct the floor cannot read; classify it as a '
        'transparent statement in TRANSPARENT_STATEMENTS or as a '
        'controlling predicate in _controlling_test, or refuse the raise')


def _raise_condition(node, parents, module):
    # The innermost deciding statement names the key; every test on the way up
    # is read for an `or`. A chain that decides nothing keys on the raise's own
    # text. A `while True:` body keys on `True`, which names no meaningful
    # condition.
    key = None
    or_test = ''
    child = node
    parent = parents.get(node)
    while parent is not None and not isinstance(
            parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
        found = _controlling_test(parent, child, module, node.lineno)
        if found is not None:
            test, negated = found
            if not or_test and _contains_or(test):
                or_test = ast.unparse(test)
            if key is None:
                key = (f'not ({ast.unparse(test)})' if negated
                       else ast.unparse(test))
        child = parent
        parent = parents.get(parent)
    return key or _unguarded_text(node), or_test, key is not None


def _module_guard_sites(path, root):
    # Value is ((module, function, condition), or_test); or_test is '' when the
    # chain holds no `or`. Two raises on one line, or two sites in one function
    # with one key, are refused rather than collapsed.
    tree = ast.parse(path.read_text(encoding='utf-8'))
    parents = {child: node for node in ast.walk(tree)
               for child in ast.iter_child_nodes(node)}
    raises = [node for node in ast.walk(tree) if isinstance(node, ast.Raise)]
    by_line = {}
    for node in raises:
        if node.lineno in by_line:
            raise AssertionError(
                f'{dotted_module(path, root)}:{node.lineno}: two raises '
                'share this line; one raise per line, because a traceback '
                'names the line and one witness cannot answer for both')
        by_line[node.lineno] = node
    module = dotted_module(path, root)
    sites = {}
    spelled = set()
    predicated = set()
    for node in raises:
        condition, or_test, by_predicate = _raise_condition(
            node, parents, module)
        key = (module, _enclosing_function(node, parents), condition)
        if key in spelled:
            if key in predicated:
                observed = ('two raise sites run under the controlling '
                            f'predicate {condition!r}')
                remedy = ('give each site a predicate of its own, one raise '
                          'per condition')
            else:
                observed = f'two raise sites spell {condition!r}'
                remedy = 'give the sites distinct messages'
            raise AssertionError(
                f'{module}.{key[1]}: {observed}; one refusal case witnesses '
                f'one key, so {remedy}')
        spelled.add(key)
        if by_predicate:
            predicated.add(key)
        sites[(str(path.resolve()), node.lineno)] = (key, or_test)
    return sites


def tool_guards(paths, root):
    # An `assert` states an invariant, not a refusal, and is left out.
    sites = {}
    for path in paths:
        sites.update(_module_guard_sites(Path(path), root))
    return sites


def nested_code_objects(code):
    pending = [code]
    seen = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        pending.extend(
            value for value in current.co_consts
            if isinstance(value, types.CodeType))


def _repo_function(function, root):
    path = Path(function.__code__.co_filename).resolve()
    try:
        relative = path.relative_to(Path(root).resolve())
    except ValueError:
        return False
    return 'tests' not in relative.parts


def tool_code_objects(tool, root):
    # Reach is lexical: closure cells, function defaults, `__wrapped__` and
    # loaded module globals. A site reached any other way is refused by the pin
    # run, not missed.
    root = Path(root).resolve()
    pending = [tool]
    seen_functions = set()
    seen_codes = set()
    while pending:
        function = pending.pop()
        if id(function) in seen_functions:
            continue
        seen_functions.add(id(function))
        codes = list(nested_code_objects(function.__code__))
        for code in codes:
            if id(code) not in seen_codes:
                seen_codes.add(id(code))
                yield code
        if function.__closure__:
            for cell in function.__closure__:
                try:
                    value = cell.cell_contents
                except ValueError:
                    continue
                if inspect.isfunction(value):
                    pending.append(value)
        for value in function.__defaults__ or ():
            if inspect.isfunction(value):
                pending.append(value)
        for value in (function.__kwdefaults__ or {}).values():
            if inspect.isfunction(value):
                pending.append(value)
        wrapped = getattr(function, '__wrapped__', None)
        if inspect.isfunction(wrapped):
            pending.append(wrapped)
        for code in codes:
            pending.extend(
                found for found in (function.__globals__.get(name)
                                    for name in code.co_names)
                if inspect.isfunction(found) and _repo_function(found, root))


def reachable_guards(sites, codes):
    # A reached site whose chain holds an `or` is refused, naming the test
    # read, so wrapping it in a `try`, `with` or `else` body does not hide it.
    reached = {}
    for code in codes:
        filename = str(Path(code.co_filename).resolve())
        for instruction in dis.get_instructions(code):
            positions = instruction.positions
            if instruction.opname != 'RAISE_VARARGS' or positions is None:
                continue
            site = sites.get((filename, positions.lineno))
            if site is None:
                continue
            key, or_test = site
            if or_test:
                raise AssertionError(
                    f'{key[0]}.{key[1]}: the controlling test {or_test!r} '
                    'contains an `or`; split it into one raise per condition, '
                    'because one witness cannot answer for two conditions in '
                    'one chain')
            reached[(filename, positions.lineno)] = key
    return reached


def guard_keys(sites):
    return [key for key, _or_test in sites.values()]


def witnessed_guard(sites, raised):
    # Keeps walking: the first matching frame can be a call that merely shares
    # its line with a raise site.
    fired = None
    trace = raised.__traceback__
    while trace is not None:
        site = sites.get(
            (str(Path(trace.tb_frame.f_code.co_filename).resolve()),
             trace.tb_lineno))
        if site is not None:
            fired = site
        trace = trace.tb_next
    return None if fired is None else fired[0]


def unwitnessed_guard_gaps(tool, reached, witnessed):
    # A guard witnessed through a sibling does not discharge this tool, or
    # deleting its entries would hide behind a sibling sharing the helper.
    spelled = list(reached)
    witnessed = set(witnessed)
    allowed = set(UNWITNESSED_GUARDS.get(tool, ()))
    return (
        [f'UNWITNESSED_GUARDS names {key!r}, which it does not reach'
         for key in sorted(allowed - set(spelled))]
        + [f'UNWITNESSED_GUARDS names {key!r}, which its own refusal case '
           'already witnesses' for key in sorted(allowed & witnessed)]
        + [f'no refusal case of its own witnesses {key!r}'
           for key in sorted(set(spelled) - witnessed - allowed)])


def guards_off_the_tool_surface(sites, reached):
    return set(guard_keys(sites)) - {
        key for keys in reached.values() for key in keys.values()}


def missing_citations(table, root):
    # The cited test must be a plain module-level `def test_*` (the runner
    # refuses an async one), or it pins nothing. A None citation is a stated
    # gap that needs a STATED_GAPS entry, and a stale entry reports.
    missing = []
    stated = set()
    for entry in table:
        if entry[3] is None:
            stated.add(entry[:3])
            continue
        cited = entry[3]
        suite, _, name = cited.partition('::')
        path = Path(root) / suite
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except OSError:
            missing.append(cited)
            continue
        defined = {node.name for node in tree.body
                   if isinstance(node, ast.FunctionDef)
                   and node.name.startswith('test_')}
        if name not in defined:
            missing.append(cited)
    for key in sorted(stated - set(STATED_GAPS)):
        missing.append(f'no STATED_GAPS entry covers {key!r}, which cites '
                       'nothing')
    for key in sorted(set(STATED_GAPS) - stated):
        missing.append(f'STATED_GAPS names {key!r}, which the table cites '
                       'or has dropped')
    return missing


def stranded_guards(reached, witnessed):
    # `witnessed` is (tool, guard) pairs; filtering to the owner makes each
    # tool's own entries load-bearing.
    stranded = {}
    for tool, keys in reached.items():
        gaps = unwitnessed_guard_gaps(
            tool, keys, {key for owner, key in witnessed if owner == tool})
        if gaps:
            stranded[tool] = gaps
    return stranded


def duplicate_witness_gaps(pairs):
    # A count above one means a case has no condition of its own, so deleting
    # it would ship green.
    counts = collections.Counter(pairs)
    return [
        f'{tool}: {count} refusal cases witness {key!r}; one witness per '
        'site, so delete the surplus case or split the raise so each case '
        'has its own site'
        for (tool, key), count in sorted(counts.items()) if count > 1]


def guard_shape_probe(directory, source=GUARD_SHAPES, name='guard_shapes'):
    path = Path(directory) / f'{name}.py'
    path.write_text(source, encoding='utf-8')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tool_guards([path], directory), module


UNWITNESSED_GUARDS = {
    # Per registered tool, keyed by the full triple so an entry cannot exempt a
    # same-named function elsewhere; a stale entry is refused. navigate,
    # reload, title and url pass _send_eval a constant id and code, so neither
    # guard fires. The others need a poll body, bridge answer or expired wait
    # the refusal driver cannot set; they are pinned by
    # test_ping_raises_the_bridge_error,
    # test_a_tool_refuses_what_only_the_bridge_can_tell_it and
    # test_a_client_reads_why_a_tool_failed_and_never_a_crash.
    'list_tabs': {('daedalus_mcp.tools_tabs', 'list_tabs', 'tabs is None')},
    'navigate': {('daedalus_mcp.tools_eval', '_send_eval', 'not cmd_id'),
                 ('daedalus_mcp.tools_eval', '_send_eval', 'not code')},
    'reload': {('daedalus_mcp.tools_eval', '_send_eval', 'not cmd_id'),
               ('daedalus_mcp.tools_eval', '_send_eval', 'not code')},
    'title': {('daedalus_mcp.tools_eval', '_send_eval', 'not cmd_id'),
              ('daedalus_mcp.tools_eval', '_send_eval', 'not code')},
    'url': {('daedalus_mcp.tools_eval', '_send_eval', 'not cmd_id'),
            ('daedalus_mcp.tools_eval', '_send_eval', 'not code')},
    'ping': {
        ('daedalus_mcp.tools_eval', 'ping', "res.get('error')"),
    },
    'segment_status': {
        ('daedalus_mcp.tools_media', 'segment_status',
         'found.status_code == 404'),
        ('daedalus_mcp.tools_media', 'segment_status',
         'found.status_code == 409'),
        ('daedalus_mcp.transport', 'raise_refusal', 'raise RuntimeError('
         "f'HTTP {response.status_code}: {reason}') from status"),
    },
    **dict.fromkeys(('open_tab', 'open_tabs'), {
        ('daedalus_mcp.tools_tabs', '_unconfirmed', 'raise TimeoutError('
         'UNCONFIRMED.format(unanswered, opened)) from unanswered'),
        ('daedalus_mcp.tools_tabs', '_unconfirmed',
         'unanswered.__cause__ is not None')}),
}

# Site keys whose table row cites None, each to the issue that tracks the gap.
STATED_GAPS = {}

CARRY = ('tests/test_mcp_live_tools.py::test_a_client_reads_why_a_tool_'
         'failed_and_never_a_crash')
POLL, WAITS, ARGS, LOAD, LIFE, FETCH, SHOT = (
    f'tests/test_{suite}.py::' for suite in (
        'mcp_transport_guards', 'cli_waits', 'cli_argument_types',
        'mcp_server_load', 'stream_lifecycle', 'fetch_timings_count',
        'screenshot_quality'))

GUARDS_OFF_THE_TOOL_SURFACE = {
    # Raises no registered tool's own code reaches; an undeclared raise and a
    # stale declaration both fail. The fourth field is the test that pins the
    # guard, or None for a stated gap.
    ('daedalus_mcp.server', 'start_in_thread', "_start_state['started']",
     'tests/test_mcp_server_serve.py::'
     'test_start_in_thread_rejects_a_second_start'),
    ('daedalus_mcp.server', 'call_tool', 'not _carried(refusal)', CARRY),
    ('daedalus_mcp.server', 'call_tool',
     "raise ToolError(f'{crash}: {CARRIED_REFUSALS[type(refusal)]}"
     "{refusal}') from refusal", CARRY),
    ('daedalus_mcp.transport', 'close_current_loop_clients',
     'isinstance(outcome, BaseException)',
     'tests/test_mcp_transport.py::test_closing_reports_the_first_'
     'client_close_failure_after_closing_all'),
    ('daedalus_mcp.transport', 'token', 'not t', 'tests/test_mcp_transport_'
     'guards.py::test_empty_token_context_is_rejected'),
    ('daedalus_mcp.transport', 'poll_result',
     "raise TimeoutError(f'no result within {timeout}s{unseen}')",
     POLL + 'test_poll_reports_timeout_when_no_attempt_is_admitted'),
    ('daedalus_mcp.transport', 'poll_result', 'failure is not None',
     POLL + 'test_poll_reports_an_unknown_outcome_after_a_failed_request'),
    ('daedalus_mcp.transport', '_result', 'not isinstance(answer, dict)',
     POLL + 'test_poll_reports_an_unknown_outcome_after_a_failed_request'),
    ('daedalus_mcp.transport', '_result',
     "raise ValueError('the answer nests too deep to decode') from error",
     POLL + 'test_poll_survives_a_failed_peek_from_a_real_front_end'),
    # covers 0, -1, nan and inf alone
    ('daedalus_mcp.transport', 'checked_timeout',
     'not math.isfinite(timeout) or timeout <= 0',
     'tests/test_mcp_live_tools.py::'
     'test_a_nonpositive_timeout_admits_no_command_on_either_send_path'),
    ('daedalus_mcp.transport', 'put', "answer.get('browser') == 'absent'",
     POLL + 'test_a_command_no_browser_can_take_says_so'),
    ('daedalus_mcp.transport', 'ext_cmd', "res.get('error')",
     POLL + 'test_extension_command_surfaces_result_error'),
    ('daedalus_bridge.env_config', 'env_int',
     "raise SystemExit(f'{name} must be {requirement}; got {raw!r}') "
     'from None',
     LOAD + 'test_mcp_and_bridge_config_use_one_env_parser'),
    ('daedalus_bridge.env_config', 'env_int',
     'value < minimum or (maximum is not None and value > maximum)',
     LOAD + 'test_mcp_and_bridge_config_use_one_env_parser'),
    ('daedalus_bridge.env_config', 'env_positive_float',
     "raise SystemExit(f'{name} must be a finite positive number; "
     'got {raw!r}\') from None',
     LIFE + 'test_numeric_environment_settings_fail_cleanly_at_startup'),
    ('daedalus_bridge.env_config', 'env_positive_float',
     'not math.isfinite(value) or value <= 0',
     LIFE + 'test_numeric_environment_settings_fail_cleanly_at_startup'),
    ('daedalus_cli.transport', 'required', 'not v',
     'tests/test_cli_error_reporting.py::test_missing_token_is_an_error'),
    ('daedalus_cli.transport', 'capture_limit',
     "raise argparse.ArgumentTypeError(f'--max must be an integer from 1 "
     'to {NET_CAPTURE_MAX}; got {value!r}\') from None',
     ARGS + 'test_net_capture_still_refuses_a_non_integer_max'),
    ('daedalus_cli.transport', 'capture_limit',
     'limit < 1 or limit > NET_CAPTURE_MAX',
     ARGS + 'test_net_capture_refuses_a_max_outside_one_to_the_ceiling'),
    ('daedalus_cli.transport', 'positive_timeout',
     "raise argparse.ArgumentTypeError(f'timeout must be a whole number of "
     "seconds; got {value!r}') from None",
     ARGS + 'test_a_non_integer_timeout_is_refused'),
    ('daedalus_cli.transport', 'positive_timeout', 'seconds < 0',
     'tests/test_cli_result_wait.py::'
     'test_a_negative_timeout_is_refused_before_the_command_is_sent'),
    ('daedalus_cli.transport', 'positive_count',
     "raise argparse.ArgumentTypeError(f'count must be a whole number; "
     "got {value!r}') from None",
     FETCH + 'test_fetch_timings_still_refuses_a_non_integer_count'),
    ('daedalus_cli.transport', 'positive_count', 'count < 1',
     FETCH + 'test_fetch_timings_refuses_a_count_below_one'),
    ('daedalus_cli.transport', 'quality_limit',
     "raise argparse.ArgumentTypeError(f'quality must be a whole number; "
     "got {value!r}') from None",
     SHOT + 'test_screenshot_still_refuses_a_non_integer_quality'),
    ('daedalus_cli.transport', 'quality_limit',
     'quality < 1 or quality > 100',
     SHOT + 'test_screenshot_refuses_a_quality_outside_one_to_hundred'),
    ('daedalus_cli.transport', 'chrome_tab_id',
     "raise argparse.ArgumentTypeError(f'{value!r} is not an integer') "
     'from None',
     ARGS + 'test_a_malformed_chrome_tab_id_is_refused_at_parse_time'),
    ('daedalus_cli.transport', 'expiration_timestamp',
     "raise argparse.ArgumentTypeError(f'{value!r} is not a number') "
     'from None',
     ARGS + 'test_a_malformed_expires_is_refused_at_parse_time'),
    ('daedalus_cli.transport', 'json_params',
     'raise argparse.ArgumentTypeError('
     "f'{value!r} is not valid JSON: {error}') from None",
     ARGS + 'test_malformed_params_are_refused_at_parse_time'),
    # In order: a refused connect, cut-off read, cut-off error read, a 502.
    ('daedalus_cli.transport', '_exchange',
     'raise NotSent(e.reason) from e',
     'tests/test_cli_error_reporting.py::'
     'test_a_command_that_never_left_is_a_plain_failure'),
    ('daedalus_cli.transport', '_exchange', 'raise NotSent(e) from e',
     'tests/test_cli_error_reporting.py::'
     'test_a_command_that_never_left_is_a_plain_failure'),
    ('daedalus_cli.transport', '_exchange',
     'raise ConnectionFailed(e) from e',
     WAITS
     + 'test_a_truncated_answer_is_a_connection_failure_not_a_traceback'),
    ('daedalus_cli.transport', '_exchange',
     'raise ConnectionFailed(failure) from failure',
     WAITS + 'test_a_truncated_error_answer_is_a_connection_failure'),
    ('daedalus_cli.transport', '_exchange',
     "raise ErrorStatus(f'HTTP {e.code}: {detail}') from e",
     WAITS + 'test_a_complete_error_answer_is_still_reported_by_status'),
    ('daedalus_cli.transport', 'begin', 'skipped == _MAX_INTERIM_RESPONSES',
     'tests/test_cli_error_reporting.py::test_interim_skipping_is_bounded'),
    ('daedalus_cli.transport', '_result_answer',
     'not isinstance(answer, dict)',
     WAITS + 'test_the_result_wait_outlives_a_failed_peek'),
    ('daedalus_cli.transport', '_json_body',
     "raise ConnectionFailed('the answer nests too deep to decode') from "
     'error', WAITS + 'test_the_result_wait_outlives_a_failed_peek'),
    # The html-body site is the api() paths' answer of a captive front end.
    ('daedalus_cli.transport', '_json_body',
     'raise ConnectionFailed(error) from error',
     'tests/test_cli_error_reporting.py::'
     'test_a_200_with_an_html_body_is_a_connection_failure'),
}
