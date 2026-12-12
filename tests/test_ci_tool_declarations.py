#!/usr/bin/env python3
"""Tools no job installs are declared by a setup step or image exemption."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _lint_tool_mechanisms import (  # noqa: E402
    DECLARED_BY, SHIPPED_BY_THE_IMAGE, _declared_tool_actions,
    _mechanism_residue, _mechanism_share, _mechanism_shares)
from _lint_tool_roles import _PREAMBLE, _derive_tool_roles  # noqa: E402
from _suite_jobs import (  # noqa: E402
    NAMES, RUNNER, SCRIPT_PATH, _actions_before, _declarations_before,
    _INERT_SHAPES, _PATH_EXTENSIONS, _SCRIPT_SHAPES, _executable_shape,
    _runner_doors, _suite_step, _unclassifiable_steps)

ROOT = _util.ROOT


def _workflow_text(source):
    return (ROOT / '.github' / 'workflows' / source).read_text(
        encoding='utf-8')


def test_every_suite_running_job_declares_the_tools_it_does_not_install(tmp):
    """Declarations must precede the first step that reaches the suite tree.

    Even a `--help` probe reaches it, and the walk cannot tell that from a
    suite run. A step behind `if:` declares nothing, so it is not counted.
    The tool set is `_mechanism_share`'s, as in the installer control;
    reading `DECLARED_BY` directly would ask a different question.
    """
    del tmp
    for source, job, _runs, _mechanism in _runner_doors():
        workflow = _workflow_text(source)
        reach = _suite_step(workflow, job)
        assert reach is not None, (
            f'the {job} job in {source} is a door and no step in it reaches '
            'the suite tree any more; the two are read from one function '
            'and disagreeing means one of them is stale')
        before = _actions_before(workflow, job, reach[0])
        gated = sorted(f'{name} (if: {condition})' for name, condition
                       in _declarations_before(workflow, job, reach[0])
                       if condition)
        share = _mechanism_share(DECLARED_BY)
        missing = sorted(tool for tool in share
                         if DECLARED_BY[tool] not in before)
        assert not missing, (
            f'the {job} job in {source} reaches the suite tree, and its '
            f'first step that does is step {reach[0] + 1}, before which it '
            f'{_declared_above(before, gated)}. '
            f'The suites that tree holds skip on '
            f'{", ".join(sorted(missing))}, which the shared installer does '
            f'not install, so add the step that declares it '
            f'({", ".join(DECLARED_BY[tool] for tool in missing)}) ABOVE '
            'that step. A declaration below it is not a declaration, '
            'because the walk treats any step that reaches the suite tree '
            'as the boundary — a step naming a runner counts even where it '
            'only asks one for its options — and the suites that follow '
            'would run on whatever the job happened to have.')


def _declared_above(before, gated):
    # "no action at all" would contradict the gated actions named next.
    if before:
        named = f'uses {sorted(before)}'
    elif gated:
        named = 'uses no ungated action'
    else:
        named = 'uses no action at all'
    if gated:
        named += f' and skips the gated {gated}'
    return named


def test_no_exempted_tool_has_a_setup_action_somewhere_in_the_tree(tmp):
    """An image exemption is legal only for a tool no action in the tree
    declares.

    Derived, not asserted: the reason text on an entry is documentation.
    """
    del tmp
    declared = _declared_tool_actions()
    forbidden = sorted(
        (tool, sorted(found)) for tool, found in
        ((tool, declared.get(tool, ())) for tool in SHIPPED_BY_THE_IMAGE)
        if found)
    assert not forbidden, (
        'tools SHIPPED_BY_THE_IMAGE exempts that some action in this '
        f'repository already declares: {forbidden}. An exemption is legal '
        'only where the tree has no way to declare the tool at all, and the '
        'action that declares it is right there in the workflows. Either '
        'drop the exemption and let the control that holds the job to the '
        'declaration do its work, or delete the action — and the reason '
        'text on the entry is documentation, not the thing that makes it '
        'legal.')


def test_the_exemption_predicate_splits_a_name_into_the_words_it_sets_up(
        tmp):
    """`actions/setup-node` is the action the `node` declaration turns on.

    Read its last segment as one name and `node` leaves the derived set while
    every other control stays green. Names are fixed here rather than
    re-derived with the same regex.
    """
    del tmp
    declared = _declared_tool_actions()
    for action, words in (('actions/setup-node', ('setup', 'node')),
                          ('actions/setup-python', ('setup', 'python')),
                          ('actions/attest-build-provenance',
                           ('attest', 'build', 'provenance'))):
        credited = sorted(word for word, found in declared.items()
                          if action in {name for name, _w in found})
        uncredited = sorted(set(words) - set(credited))
        assert not uncredited, (
            f'{action} declares none of {uncredited}, so the derivation is '
            'not splitting an action name into the words that name the tools '
            f'it sets up: the words it credits that action are {credited}. '
            'A setup action is a declaration of the tool in its name, and '
            'this is the only assertion in the tree that says which part of '
            'the name carries it — read the segment as one name and `node` '
            'leaves the derived set, which is the whole exemption this '
            'control above turns on.')
    assert 'setup-node' not in declared, (
        'the derivation credits an action with its last segment spelled as '
        'one name, so `setup-node` is a tool the tree declares and `node` '
        'is not. A hyphen in a setup action joins the words of what it sets '
        'up; it does not rename the tool, and a segment-spelled key is a '
        f'key no suite skips on: {sorted(declared)}.')
    owner_words = sorted(word for word in ('actions', 'github')
                         if word in declared)
    assert not owner_words, (
        f'the derivation credits the owner and namespace segments of an '
        f'action name with tools: {owner_words}. A tool is a binary a suite '
        'skips on, and an action names one in its LAST segment; reading the '
        'whole name makes an exemption for a tool nobody installs illegal '
        f'on the evidence of a word no step declares: {sorted(declared)}.')


def test_no_job_reaches_the_suites_through_a_file_the_walk_cannot_read(tmp):
    """A tracked shell wrapper reads as "not a runner" to the Python-only walk.

    Refuse executable shapes (a manifest is fine) rather than teach the
    walk shell. The universe is `_PATH_EXTENSIONS`; a file in any other
    language is never resolved, and the refusal says so.
    """
    del tmp
    residue = _unclassifiable_steps()
    executable = sorted((source, job, index + 1, path.name)
                        for source, job, index, path in residue
                        if _executable_shape(path))
    named = [(source, job, index + 1, _path.name)
             for source, job, index, _path in residue]
    assert not executable, (
        'steps running a tracked file the door walk cannot classify, so the '
        f'job reaches the suite tree by nothing this walk can see: '
        f'{executable}. The walk reads Python, so a step running one of '
        'these reaches nothing here and a job that reaches the suites that '
        f'way leaves the door set in silence. Every unclassifiable step: '
        f'{named}. Give the suites their own entry in scripts/ci/, or point '
        'the step at the runner directly — routing a suite run through a '
        'script is what this refusal is about. What it cannot answer for '
        'is a tracked file the walk never resolves: the universe is '
        f'_PATH_EXTENSIONS ({", ".join(_PATH_EXTENSIONS)}), and a wrapper '
        'in any other language names nothing this walk can see.')


def test_pytest_over_the_tree_finds_its_suites_and_over_files_names_them(
        tmp):
    """A suite added tomorrow reaches pytest unless the step lists files."""
    del tmp
    for run, expected in (
            ('python -m pytest -n auto tests/', RUNNER),
            ('pytest', RUNNER),
            ('python -m pytest tests/ tests/test_a.py', RUNNER),
            ('pytest tests/a.py && ls', NAMES),
            ('python -m pytest -n auto --ignore tests/test_b.py', RUNNER),
            ('|\n          pytest tests/a.py \\\n          tests/', RUNNER),
            ('pytest tests/test_*.py', RUNNER),
            ('pytest tests/**/test_*.py', RUNNER),
            ('pytest tests/test_a.py tests', RUNNER),
            ('pytest tests/test_a.py .', RUNNER),
            ('py.test', RUNNER),
            ('pytest-3 -n auto', RUNNER),
            ('pytest -n auto tests/test_a.py tests/test_b.py', RUNNER),
            ('pytest tests/$SUITE.py', RUNNER),
            ('|\n          pytest tests/a.py \\\n          tests/b.py', NAMES),
            ('coverage run --parallel-mode -m pytest tests/test_a.py', NAMES),
            ('pip install pytest-xdist pytest==9 && cat pytest.ini', None)):
        workflow = ('jobs:\n  suites:\n    runs-on: ubuntu-latest\n'
                    '    steps:\n      - uses: actions/checkout@v4\n'
                    f'      - run: {run}\n')
        reach = _suite_step(workflow, 'suites')
        assert (reach[1] if reach else None) == expected, (run, reach)


def test_every_extension_the_walk_resolves_is_classified_exactly_once(tmp):
    """`_PATH_EXTENSIONS`, the path pattern and the classes agree.

    An extension resolved but unclassified would leave the residue control
    silent about a file the walk can see.
    """
    del tmp
    resolved = {f'.{extension}' for extension in _PATH_EXTENSIONS}
    unresolvable = sorted(extension for extension in resolved
                          if not SCRIPT_PATH.search(f'ci/tool{extension}'))
    assert not unresolvable, (
        f'_PATH_EXTENSIONS names {unresolvable} and the path pattern does '
        'not resolve it, so the two disagree about what this walk can see '
        'and a control reading one of them is reading a set the other does '
        f'not have: {sorted(resolved)}')
    classes = ({'.py'}, set(_SCRIPT_SHAPES), set(_INERT_SHAPES))
    claims = {shape: sum(shape in group for group in classes)
              for shape in resolved}
    twice = sorted(shape for shape, count in claims.items() if count > 1)
    assert not twice, (
        f'an extension is claimed by more than one class: {twice}. The '
        'residue control reads a file as either one a step runs or one a '
        'step reads, and a file both of those is a shape whose verdict no '
        'single reading of it can be trusted for')
    unclassified = sorted(shape for shape, count in claims.items()
                          if not count)
    assert not unclassified, (
        f'the walk resolves {unclassified} and nothing says what a step '
        f'naming one of those files is: {sorted(resolved)} is classified '
        f'as run by an interpreter ({sorted(_SCRIPT_SHAPES)}), read as a '
        f'manifest ({sorted(_INERT_SHAPES)}), or read as Python (.py), and '
        'an extension outside all three is a step the residue control sees '
        'and cannot judge.')


def test_every_skipped_tool_is_answered_by_exactly_one_mechanism(tmp):
    """Each skipped tool is answered by exactly one mechanism.

    Installer, setup step or image exemption: a tool in none, in two, or an
    entry for a tool no suite skips on any more is refused. Modelled on the
    door control in `tests/test_ci_lint_tools.py`.
    """
    del tmp
    residue, overlap, stale = _mechanism_residue()
    assert not residue and not overlap and not stale, (
        'tools the suites skip on that the mechanisms do not account for '
        f'between them: {residue}; tools claimed by more than one mechanism, '
        f'so none of them is the one being enforced: {overlap}; entries in a '
        f'mechanism that no suite skips on any more: {stale}. Every skipped '
        'tool is installed by scripts/ci/install_lint_tools.py, declared by a '
        'setup step in DECLARED_BY, or named in SHIPPED_BY_THE_IMAGE with the '
        'reason the image has it — exactly one of the three, and a new one '
        'goes in the table that mechanism owns rather than in a new table.')


def test_a_mechanisms_share_never_carries_a_tool_the_mechanism_lacks(tmp):
    """A share excludes the residue, so indexing its own table cannot KeyError.

    Unioned in, a planted skip on a binary nothing installs would raise
    `KeyError: 'gojq'` in the declaration control instead of refusing.
    """
    del tmp
    source = [_PREAMBLE + 'if not shutil.which(TOOL):\n'
              '    _util.skip("no parser")\n']
    residue, _overlap, _stale = _mechanism_residue(source)
    assert residue == ['gojq'], (
        'the synthetic source puts no tool in the residue, so the shares '
        'below are measured against a tree where nothing is unanswered and '
        f'the case this test exists for cannot arise: {residue}')
    covered = set()
    for name, mechanism in _mechanism_shares():
        share = _mechanism_share(mechanism, source)
        assert not share - set(mechanism), (
            f'{name} is handed a tool it does not carry: '
            f'{sorted(share - set(mechanism))}. A control indexing that '
            'table with what it is given raises KeyError instead of '
            'refusing, on the one input a future tool takes')
        covered |= share
    derived, _present = _derive_tool_roles(source)
    assert covered | set(residue) == set(derived), (
        'the three shares and the residue do not partition the derived skip '
        f'set: covered={sorted(covered)}, residue={residue}, '
        f'skipped={sorted(derived)}. A tool in two shares is enforced by '
        'neither, and one in neither is enforced by nothing')
