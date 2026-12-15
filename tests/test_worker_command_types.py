#!/usr/bin/env python3
"""The worker's served command types, checked against every shipped client."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _boundary import (run_extension_capability_routes,  # noqa: E402
                       run_extension_command_result)
from _command_type_readers import (  # noqa: E402
    clients, dashboard_sent_types, python_sent_types, served_types)
from _worker_routes import ROUTES  # noqa: E402

_CODE_COMMAND = {'id': 'code-path-control', 'code': 'return 1'}


def test_the_dispatch_switch_is_read_and_its_labels_enumerated(tmp):
    del tmp
    labels = served_types()
    assert labels, 'the dispatch switch has no case label'
    assert len(labels) == len(set(labels))
    assert not [label for label in labels
                if not label or label.strip() != label or ' ' in label], \
        f'unusable command type label: {labels}'


def _refusal_from(read, accepted):
    try:
        read()
    except AssertionError as error:
        return str(error)
    raise AssertionError(accepted)


def _dispatch_source(*arms, comment=''):
    return (
        'function dispatchCommand(cmd) {\n'
        '  switch (cmd.type) {\n'
        + comment
        + ''.join(f'    {arm}\n' for arm in arms)
        + '    default: return null;\n'
        '  }\n'
        '}\n')


# Each dispatch switch the reader refuses: source, message parts.
_SWITCH_REFUSALS = (
    (_dispatch_source("case 'cookies': return handleCookies(cmd);",
                      'case COMMANDS.ping: return handlePing(cmd);'),
     ('background.js:4', 'COMMANDS.ping', 'not a plain string literal')),
    (_dispatch_source("case 'a': return { case: 1 };"),
     ('sits below the switch block',)),
    ('function dispatchCommand(cmd) {\n  switch (cmd.type) {\n'
     "    case 'a': return 1;\n"
     '    default: return 0;\n    default: return 1;\n  }\n}\n',
     ('has 2 default arms',)),
    (_dispatch_source("case 'a': return 1;", "case 'a': return 2;"),
     ("duplicate case labels: ['a']",)),
    ('function elsewhere(cmd) {\n  switch (cmd.type) {\n'
     "    case 'a': return 1;\n    default: return null;\n  }\n}\n",
     ('no dispatchCommand function declaration',)),
)


def test_each_dispatch_switch_the_reader_does_not_read_is_refused(tmp):
    del tmp
    for source, parts in _SWITCH_REFUSALS:
        message = _refusal_from(
            lambda source=source: served_types(source, 'background.js'),
            f'{source!r} was accepted')
        assert all(part in message for part in parts), (source, message)


def test_a_case_hidden_in_a_comment_makes_the_arm_counts_disagree(tmp):
    # Deleting the `js_mask` call leaves every other test green: the two counts
    # then agree.
    del tmp
    source = _dispatch_source(
        "case 'cookies': return handleCookies(cmd);",
        comment='    // a case label in a comment is not an arm\n')
    try:
        served_types(source, 'background.js')
    except AssertionError as error:
        raised = str(error)
    else:
        raised = ''
    assert 'the dispatch switch body holds 2 case tokens' in raised, (
        'the arm marker did not report the comment-hidden case: '
        f'{raised!r}')
    assert 'the masked body 1' in raised, raised


def test_a_second_switch_in_the_background_is_named(tmp):
    del tmp
    source = (
        'function otherSwitch(value) {\n'
        '  switch (value) {\n'
        "    case 'other': return 1;\n"
        '    default: return 0;\n'
        '  }\n'
        '}\n'
        'function dispatchCommand(cmd) {\n'
        '  switch (cmd.type) {\n'
        "    case 'cookies': return handleCookies(cmd);\n"
        '    default: return null;\n'
        '  }\n'
        '}\n')
    try:
        served_types(source, 'background.js')
    except AssertionError as error:
        message = str(error)
        assert 'background.js:2' in message, message
        assert 'background.js:8' in message, message
    else:
        assert False, 'a switch outside dispatchCommand was ignored'


def test_every_served_type_appears_in_the_one_route_table(tmp):
    del tmp
    served = set(served_types())
    table = {command_type for _, _, command_type in ROUTES}
    assert served == table, (
        f'served without a route-table row: {sorted(served - table)}; '
        f'route table without a served type: {sorted(table - served)}')


def test_every_served_type_is_sent_by_a_client_but_one(tmp):
    del tmp
    sent_sets = clients()[0]
    served = set(served_types())
    sent = set().union(*sent_sets.values())
    unnamed = served - sent
    assert len(unnamed) == 1, (
        'exactly one served type is expected to be reached by something '
        f'other than a client type literal; found {sorted(unnamed)}')
    exception = next(iter(unnamed))
    assert exception == 'eval', (
        f'the one served type no client names is {sorted(unnamed)}; the '
        'code path, not a type literal, is what reaches eval')
    residual = served - {exception}
    assert residual == sent, (
        f'served without a client: {sorted(residual - sent)}; '
        f'client without a served type: {sorted(sent - residual)}')


def _eval_path_observation():
    # A worker that stops deriving `eval` from `code` sends the command to the
    # default arm, which posts an undeclared result, so the node child exits
    # with no output and the harness raises.
    try:
        return run_extension_capability_routes([{
            'symbol': 'handleEval',
            'publishedSymbols': ['handleEval', 'handleCookies'],
            'command': _CODE_COMMAND,
        }])[0]
    except (AssertionError, ValueError) as error:
        raise AssertionError(
            'the code-only command produced no route observation, so this '
            'control could not confirm that the code path reaches the eval '
            'handler; a worker that stops deriving eval from code sends it '
            f'to the default arm instead. The harness reported: {error!r}'
        ) from error


def test_a_type_the_worker_does_not_serve_reaches_the_unknown_arm(tmp):
    # Split from the eval limb: different edits break the two, and a shared
    # function let the first assertion decide.
    del tmp
    marker = run_extension_command_result(
        {'id': 'marker-control', 'type': 'probe-capability'})
    assert marker['posted'] == [{
        'result': None,
        'error': 'Unknown command type: probe-capability',
    }], marker


def test_the_code_path_and_not_a_type_literal_reaches_eval(tmp):
    # Breaking the `code` -> `eval` derivation is reported here though every
    # served-type test stays green.
    del tmp
    observed = _eval_path_observation()
    assert observed['callCount'] == 1 and observed['answered'], observed
    assert 'calledType' not in observed, (
        f'the eval handler saw a type field on the code command: {observed}')


def test_the_dashboard_command_scan_accounts_for_every_call_site(tmp):
    del tmp
    literals = dashboard_sent_types()
    assert literals, 'no dashboard extCmd call site was enumerated'
    unserved = literals - set(served_types())
    assert not unserved, (
        f'the dashboard sends command types the worker does not serve: '
        f'{sorted(unserved)}')


def _source_file(tmp, name, body):
    written = Path(tmp) / name
    written.parent.mkdir(parents=True, exist_ok=True)
    written.write_text(body, encoding='utf-8')
    return written


_HELPER = ('from .invoke import ext_cmd\n\n'
           'def ext_cmd(cmd_id, cmd_type, **fields):\n'
           '    return cmd_type\n\n')
# Each Python client shape the reader refuses: file, source, message parts.
_PYTHON_REFUSALS = (
    ('commands_probe.py', 'from .invoke import ext_cmd\nTYPE = "cookies"\n'
     "def do_probe():\n    return ext_cmd('_probe', TYPE)\n",
     ('commands_probe.py:4', 'not a plain string literal')),
    ('commands_alias.py', 'from .invoke import ext_cmd\n\n_ALIAS = ext_cmd\n'
     "\ndef do_probe():\n    return _ALIAS('_probe', 'probe-alias')\n",
     ('commands_alias.py:3', "shape 'assign'")),
    ('commands_bare.py', 'from .invoke import ext_cmd\n\nALIAS = ext_cmd\n',
     ('commands_bare.py:3', "shape 'assign'")),
    # Without this, a rename leaves the reader matching nothing and reporting a
    # clean bill of health.
    ('commands_nodef.py', 'def do_probe():\n'
     "    return something.elsewhere('_probe', 'probe-nodef')\n",
     ('define ext_cmd exactly once',)),
    # The shipped clients hold no such string, so this is the only case that
    # sees the rule fire.
    ('commands_lookup.py', 'from .invoke import ext_cmd\n\n'
     'def ext_cmd(cmd_id, cmd_type, **fields): return cmd_type\n\n'
     'def do_probe(bridge):\n'
     "    return getattr(bridge, 'ext_cmd')('_probe', 'probe-lookup')\n",
     ('commands_lookup.py:6', 'string literal')),
    # A call through `send` is a `Name` the callee matcher never sees, so the
    # binding is the only place to refuse it.
    ('commands_import_alias.py', 'from .invoke import ext_cmd as send\n\n'
     'def ext_cmd(cmd_id, cmd_type, **fields): return cmd_type\n\n'
     "def do_probe():\n    return send('_probe', 'probe-import-alias')\n",
     ('commands_import_alias.py:1', 'import alias')),
    ('commands_unused.py',
     'def ext_cmd(cmd_id, cmd_type, **fields): return cmd_type\n',
     ('holds no reference',)),
    ('commands_nocall.py', 'from .invoke import ext_cmd\n\n'
     'def ext_cmd(cmd_id, cmd_type, **fields): return cmd_type\n',
     ('no direct call',)),
    ('commands_starred.py', 'from .invoke import ext_cmd\n\n'
     'def ext_cmd(cmd_id, cmd_type, **fields): return cmd_type\n\n'
     "def do_probe(pair):\n    return ext_cmd(*pair, 'probe-starred')\n",
     ('commands_starred.py:6', 'starred')),
    ('commands_form.py', 'def ext_cmd(cmd_id, cmd_type, **fields):\n'
     '    return cmd_type\n\nclass Client:\n    pass\n\n'
     'def do_probe(client):\n'
     "    return client.ext_cmd('_probe', 'probe-form')\n",
     ('is called in a shape this enumeration does not read',)),
    ('commands_onearg.py', _HELPER
     + "def do_probe():\n    return ext_cmd('_probe')\n",
     ('is given no second positional argument',)),
    # The alias-target arm differs from the aliased-import arm, and only this
    # input reaches it.
    ('commands_target.py', 'from .invoke import other as ext_cmd\n\n'
     'def ext_cmd(cmd_id, cmd_type, **fields):\n    return cmd_type\n\n'
     "def do_probe():\n    return ext_cmd('_probe', 'probe-target')\n",
     ('binds another object to the name ext_cmd',)),
    ('commands_dict.py', 'from .invoke import ext_cmd\n\n'
     "PROBE_TYPE = 'probe-dict'\n\n"
     'def ext_cmd(cmd_id, cmd_type, **fields):\n    return cmd_type\n\n'
     "def do_probe():\n    return {'type': PROBE_TYPE}\n\n"
     "def do_ok():\n    return ext_cmd('_probe', 'probe-ok')\n",
     ('neither a plain string literal nor a parameter',)),
    # Reaching it takes a literal call, to clear the call-site census, and a
    # payload whose type is a parameter, so the reader classes it as forwarding
    # rather than refusing.
    ('commands_forward.py', _HELPER + "def do_probe(kind):\n"
     "    cmd = {'type': kind}\n"
     "    return ext_cmd('_probe', 'probe-forward') or cmd\n",
     ('outside the two helper definitions',)),
    # Parameters are collected per enclosing function; a file-wide name set
    # would let `other`'s parameter forward here.
    ('commands_sibling.py', _HELPER
     + 'def other(cmd_type):\n    return cmd_type\n\n'
     "def do_probe():\n    return {'type': cmd_type}\n\n"
     "def do_ok():\n    return ext_cmd('_probe', 'probe-ok')\n",
     ('neither a plain string literal nor a parameter',)),
)
_DASHBOARD_HELPER = 'export async function extCmd(type) { return type; }\n'
_DASHBOARD_IMPORT = "import { extCmd } from '../api.js';\n" + _DASHBOARD_HELPER
# The same for the dashboard: case, `section.js` source, message parts.
_DASHBOARD_REFUSALS = (
    ('paren', _DASHBOARD_IMPORT
     + "const alias = (extCmd)('probe-dash-alias');\n",
     ('section.js:3', 'not a direct call')),
    ('string', _DASHBOARD_IMPORT + "const send = globalThis['extCmd'];\n"
     "const answer = await send('probe-js-lookup');\n",
     ('section.js:3', 'string literal')),
    ('import-alias', "import { extCmd as send } from '../api.js';\n"
     + _DASHBOARD_HELPER + "const answer = await send('probe-js-alias');\n",
     ('section.js:1', 'import alias')),
    ('unused', _DASHBOARD_HELPER, ('holds no reference',)),
    ('non-literal', _DASHBOARD_IMPORT
     + 'const answer = await extCmd(someVariable);\n',
     ('not a plain string literal',)),
    ('two-defs', _DASHBOARD_HELPER
     + 'export function extCmd(type) { return type; }\n'
     "const answer = await extCmd('probe-two-defs');\n",
     ('define extCmd exactly once',)),
    ('no-argument', _DASHBOARD_IMPORT + 'const answer = await extCmd();\n',
     ('called with no argument',)),
)


def test_each_client_shape_the_readers_do_not_read_is_refused(tmp):
    reads = [(name, lambda written: python_sent_types(
        [written], 'ext_cmd', False), name, body, parts)
        for name, body, parts in _PYTHON_REFUSALS]
    reads += [(case, lambda written: dashboard_sent_types([written]),
               f'{case}/section.js', body, parts)
              for case, body, parts in _DASHBOARD_REFUSALS]
    for case, read, name, body, parts in reads:
        written = _source_file(tmp, name, body)
        message = _refusal_from(
            lambda read=read, written=written: read(written),
            f'{case} was accepted')
        assert all(part in message for part in parts), (case, message)


def test_prose_naming_the_send_helper_is_not_a_reference(tmp):
    # A string or comment that QUOTES the name is refused by the string rule,
    # so the comments below stay unquoted.
    python_written = _source_file(tmp, 'commands_prose.py', (
        '"""The ext_cmd helper sends one command type."""\n'
        '# ext_cmd is named in this comment too\n'
        'from .invoke import ext_cmd\n\n'
        'def ext_cmd(cmd_id, cmd_type, **fields):\n'
        '    return cmd_type\n\n'
        'def do_probe():\n'
        "    return ext_cmd('_probe', 'probe-prose')\n"))
    literals, _, calls = python_sent_types([python_written], 'ext_cmd', False)
    assert literals == {'probe-prose'} and calls == 1, (literals, calls)

    js_written = Path(tmp) / 'section.js'
    js_written.write_text(
        "import { extCmd } from '../api.js';\n"
        "// extCmd is named in this comment too\n"
        "const label = 'extCmd helper';\n"
        'export async function extCmd(type) { return type; }\n'
        "const answer = await extCmd('probe-js-prose');\n",
        encoding='utf-8')
    assert dashboard_sent_types([js_written]) == {'probe-js-prose'}
