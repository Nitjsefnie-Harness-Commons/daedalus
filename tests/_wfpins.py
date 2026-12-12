"""Read this repository's pins and how Dependabot groups them."""
import fnmatch
import re

from _actionlint import _job_step
from _repo import ROOT
from _wfgraph import _job_section, _tests_yml
from _yamlread import job_mapping, step_scalar

# Raw text, not `_yamlread`: the suite testing that decoder must not anchor its
# fixture on the code under test. Dependabot reads manifests and config, never
# a workflow, so a pin in a workflow is one nobody is told to move.

# A key outside this tuple would be silently absorbed, dropping its group from
# the compared set.
_GROUP_KEYS = ('applies-to', 'dependency-type', 'patterns')

# The `pip` tool wherever it stands in a command; the boundaries exclude
# `mypip` and `pip-audit`.
_PIP_TOOL = re.compile(
    r'(?<![0-9A-Za-z._/-])(?:\S*/)?pip[\d.]*(?![0-9A-Za-z._/-])')

# pip commands that install nothing. `sync` is deliberately absent: it installs
# a file's requirements, so it must be refused. A name left out fails loudly on
# a step using it; a name wrongly added makes the reader skip a command, the
# silent direction.
_PIP_COMMANDS = frozenset({
    'bundle', 'cache', 'check', 'completion', 'config', 'debug', 'download',
    'freeze', 'hash', 'help', 'index', 'inspect', 'list', 'lock', 'search',
    'show', 'uninstall', 'wheel',
})


class WorkflowPinError(Exception):
    """A workflow does not pin an action exactly once."""


def pinned_action(workflow, action):
    # Raises rather than guessing: a plausible return would be a silent no-op
    # mutation anchor.
    pattern = re.compile(
        r'(?<![0-9A-Za-z._/-])'
        + re.escape(action)
        + r'@[0-9a-f]{40}(?![0-9A-Za-z._/-])')
    pins = sorted(set(pattern.findall(workflow)))
    if not pins:
        raise WorkflowPinError(f'no pin for {action!r} in workflow text')
    if len(pins) > 1:
        raise WorkflowPinError(f'conflicting pins for {action!r}: {pins!r}')
    return pins[0]


def _dependabot_config():
    return (ROOT / '.github' / 'dependabot.yml').read_text(encoding='utf-8')


def dependabot_groups():
    """Every `groups:` entry as (its patterns, the axis it applies to)."""
    # The shallowest line of a block is its group level, so a re-indented group
    # is still read; a reader fixed to one indent would drop it and every
    # assertion would pass on the defect. Unknown keys and lines no group owns
    # are refused: a re-indented group is absorbed into its neighbour.
    groups = {}
    blocks = re.findall(r'^ {4}groups:\n((?:^ {6,}\S.*\n|\n)*)',
                        _dependabot_config(), re.MULTILINE)
    assert blocks, 'dependabot.yml declares no groups: block at all'
    for block in blocks:
        lines = [(len(m.group(1)), m.group(2))
                 for m in re.finditer(r'^( *)(\S.*)$', block, re.MULTILINE)
                 if not m.group(2).startswith('#')]
        level = min(indent for indent, _ in lines)
        starts = [index for index, (indent, _)
                  in enumerate(lines) if indent == level]
        ends = starts[1:] + [len(lines)]
        covered = {index
                   for start, end in zip(starts, ends)
                   for index in range(start, end)}
        orphans = [lines[index][1] for index in range(len(lines))
                   if index not in covered]
        assert not orphans, (
            f'lines under the groups: block that no group owns: {orphans}. A '
            f'group this reader cannot place is a group it drops, and a '
            f'dropped group empties the compared set every assertion below '
            f'reads — here, one re-indented step is enough')
        for start, end in zip(starts, ends):
            name = lines[start][1].rstrip(':')
            body = '\n'.join(line for _, line in lines[start + 1:end])
            keys = set(re.findall(r'^\s*([A-Za-z][\w-]*):', body,
                                  re.MULTILINE))
            unknown = sorted(keys - set(_GROUP_KEYS))
            assert not unknown, (
                f'the {name!r} group carries {unknown}, which no '
                f'Dependabot group key names; this reader understands '
                f'{list(_GROUP_KEYS)} and refuses the rest rather than '
                f'dropping the group')
            applies_to = re.search(r'applies-to: (\S+)', body)
            groups[name] = (tuple(re.findall(r'^[ \t]*- "([^"]+)"', body,
                                             re.MULTILINE)),
                            applies_to.group(1) if applies_to
                            else 'version-updates')
    assert any(patterns for patterns, _ in groups.values()), (
        'no group in dependabot.yml names a pattern, so the reader stopped '
        'reading the grouping this repository relies on rather than '
        'reporting that no group names one')
    assert groups, 'dependabot.yml declares no group at all'
    return groups


def assert_every_dependabot_group_has_a_security_mirror():
    """Security updates need a group of their own, or they arrive unpaired."""
    # `github/codeql-action` is one component to CodeQL, which refuses SARIF
    # from a tree whose halves disagree, but two dependencies to Dependabot.
    # Compared per `applies-to` block: a flat pattern list lets a sibling's
    # identical string satisfy the check. A group with no patterns is held to
    # the same rule, not skipped.
    groups = dependabot_groups()
    missing = [name for name, (patterns, applies_to) in groups.items()
               if applies_to != 'security-updates'
               and groups.get(f'{name}-security')
               != (patterns, 'security-updates')]
    assert not missing, (
        f'groups covering version updates alone: {missing}. Security updates '
        f'are enabled here, so a bump to one of those arrives as one pull '
        f'request per dependency.')


def assert_every_dependabot_group_family_covers_version_updates():
    """Each family a group names is grouped on the VERSION axis too."""
    # The mirror check excludes security-scoped groups, so a family with only a
    # security group passes it while its version bumps split per `uses:` line.
    # Families come from the file's own patterns, not a remembered list.
    groups = dependabot_groups()
    families = {pattern.rstrip('*')
                for patterns, _ in groups.values() for pattern in patterns}
    versioned = [pattern for patterns, applies_to in groups.values()
                 if applies_to == 'version-updates' for pattern in patterns]
    uncovered = sorted(
        family for family in families
        if not any(fnmatch.fnmatch(f'{family}/x', pattern)
                   or fnmatch.fnmatch(family, pattern)
                   for pattern in versioned))
    assert not uncovered, (
        f'groups declared for {uncovered} that cover security updates alone; '
        f'a version bump to one of those arrives one pull request per '
        f'dependency, which is what the grouping is for')


def _pip_installs(body):
    """Every `pip install` invocation in a decoded `run:` block."""
    # Continuations are joined and `#` lines dropped first so a pin cannot hide
    # on a continuation; in a `run: |` block a `#` line is string content, not
    # a shell comment. Options are modelled only when attached (`--opt=v`) or
    # valueless (`-q`). Any other token where the verb belongs, such as a
    # detached option value, is refused by name: returning nothing would be
    # indistinguishable from there being no install to police.
    logical, current = [], ''
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        current = f'{current} {stripped}'.rstrip('\\').strip()
        if not stripped.endswith('\\'):
            logical.append(current)
            current = ''
    installs = []
    for command in logical:
        for tool in _PIP_TOOL.finditer(command):
            tokens = command[tool.end():].split()
            index = 0
            while index < len(tokens) and tokens[index].startswith('-'):
                index += 1
            verb = tokens[index] if index < len(tokens) else None
            if verb == 'install':
                installs.append(command)
                continue
            assert verb is None or verb in _PIP_COMMANDS, (
                f'{command!r}: {verb!r} stands where this reader expects a '
                f'pip command or one of its options, so this is a shape it '
                f'does not model — and it refuses the shape rather than '
                f'passing over it, because a form it cannot read is an '
                f'install it cannot police and an empty result cannot tell '
                f'the two apart')
    return installs


def assert_the_pip_install_reader_refuses_what_it_cannot_model():
    """The reader fails closed on a `pip` shape it cannot read."""
    # An option whose value is a separate token is unmodelled and must be
    # refused: silently matching nothing would let the install run unchecked.
    # The cases below also pin the shapes that must stay readable.
    for command in (
            'pip --proxy http://proxy.example.com:8080 install zizmor==9.9.9',
            'pip --timeout 30 install zizmor==9.9.9',
            'pip --retries 5 install zizmor==9.9.9',
            'pip --cache-dir /tmp/pc install zizmor==9.9.9',
            'pip --log /tmp/p.log install zizmor==9.9.9',
            'pip --cert /tmp/c.pem install zizmor==9.9.9',
            'pip --exists-action i install zizmor==9.9.9'):
        try:
            _pip_installs(command)
        except AssertionError:
            continue
        raise AssertionError(
            f'{command!r} installs, and this reader passed over it: an option '
            f'whose value is a token of its own is not a form the span '
            f'modelling the options carries')
    for command in ('pip uninstall zizmor',
                    'pip download --no-deps zizmor',
                    'pip-audit --progress-spinner off zizmor',
                    'pip list --outdated --format=json > install.json',
                    'pip wheel --no-deps install',
                    'mypip install zizmor'):
        assert not _pip_installs(command), command
    for command in ('uv pip install zizmor==9.9.9',
                    'pip3.13 install zizmor==9.9.9',
                    'pip --disable-pip-version-check install zizmor==9.9.9',
                    'sudo -u runner pip install zizmor==9.9.9',
                    'env A=1 B=2 pip install zizmor==9.9.9',
                    'PIP_ROOT_USER_ACTION=ignore pip install zizmor==9.9.9',
                    'python3.13 -m pip install zizmor==9.9.9',
                    '/usr/bin/pip3 install zizmor==9.9.9'):
        assert _pip_installs(command) == [command], command
    step = _job_step('Install zizmor')
    assert len(_pip_installs(step)) == 1, step


def assert_ci_tool_pins_live_in_a_watched_manifest():
    """CI-tool installs resolve their pins from watched `-r` manifests."""
    # The install must exist, so an empty scan or a renamed step fails.
    for file, job, step, manifests in (
            ('tests.yml', 'actionlint', 'Install zizmor',
             ('requirements-zizmor.txt',)),
            ('tests.yml', 'wheel', 'Build the wheel and the sdist',
             ('requirements-release.txt',)),
            ('release.yml', 'publish',
             'Install the build backend and test dependencies',
             ('requirements-release.txt', 'requirements-test.txt'))):
        workflow = (ROOT / '.github' / 'workflows' / file).read_text(
            encoding='utf-8')
        installs = _pip_installs(step_scalar(workflow, job, step, 'run'))
        assert installs, f'{step} runs no pip install to carry a pin'
        for command in installs:
            assert '==' not in command, command
            assert '--upgrade pip' not in command, command
            assert any(f'-r {m}' in command for m in manifests), command


_ESLINT_INSTALL = 'Install eslint (pinned, no package.json, no build step)'
_ESLINT_GATE = "Check the pins against the registries' latest majors"
_ESLINT_PINS = (
    ('DAEDALUS_ESLINT_VERSION', 'eslint'),
    ('DAEDALUS_ESLINT_JS_VERSION', '@eslint/js'),
    ('DAEDALUS_GLOBALS_VERSION', 'globals'),
)
_EXACT_PIN = re.compile(r'\d+\.\d+\.\d+\Z')
# PEP 440 version shape, including normalized spellings and local labels.
EXACT_REQUIREMENT = re.compile(
    r'([\w.-]+)==v?(?:[0-9]+!)?[0-9]+(?:\.[0-9]+)*'
    r'(?:[-_.]?(?:a|b|c|rc|alpha|beta|pre|preview)[-_.]?[0-9]*)?'
    r'(?:-[0-9]+|[-_.]?(?:post|rev|r)[-_.]?[0-9]*)?'
    r'(?:[-_.]?dev[-_.]?[0-9]*)?'
    r'(?:\+[a-z0-9]+(?:[-_.][a-z0-9]+)*)?', re.IGNORECASE | re.ASCII)
_REQUIREMENT_OPTIONS = ('--hash', '--config-settings')


def assert_the_eslint_job_pins_exact_versions_behind_a_failing_gate():
    """Three exact pins ride one install, and the gate between reds."""
    # A renamed or deleted env pin resolves empty and the integer comparison
    # errors inside its own `if`, which reads as "not stale"; without the
    # `drift` branch the job passes on a pin it never saw. Each flag's own `-ne
    # 0` block must reach `exit 1`, not just set the flag.
    workflow = _tests_yml()
    env = job_mapping(workflow, 'eslint', 'env')
    install = step_scalar(workflow, 'eslint', _ESLINT_INSTALL, 'run')
    gate = step_scalar(workflow, 'eslint', _ESLINT_GATE, 'run')
    lint = step_scalar(workflow, 'eslint', 'eslint', 'run')
    assert env and install and gate and lint, 'an eslint step is gone'
    assert sorted(env) == sorted(var for var, _ in _ESLINT_PINS), sorted(env)
    for var, package in _ESLINT_PINS:
        assert _EXACT_PIN.fullmatch(env[var]), (var, package, env[var])
    assert '--no-save --no-package-lock' in install, install
    assert '--no-save' not in lint, 'the lint step installs'
    for var, package in _ESLINT_PINS:
        assert f'"{package}@${{{var}}}"' in install, (package, var, install)
        assert f'"{var}:{package}"' in gate, (package, var, gate)
    assert 'if [ -z "${pinned}" ]' in gate, gate
    assert '    drift=1\n' in gate, gate
    for flag in ('drift', 'stale'):
        block = re.search(rf'\$\{{{flag}\}}.*-ne 0.*\n(.*\n)*?fi\n', gate)
        assert block and '  exit 1\n' in block.group(0), (
            f'{flag} has no -ne 0 block of its own ending in exit 1')
    assert "git ls-files '*.js' ':!:examples/*'" in lint, lint
    at = {match.group(1): offset for offset, line in
          enumerate(_job_section(workflow, 'eslint'))
          if (match := re.match(r'      - name: (.+)$', line))}
    order = (at[_ESLINT_INSTALL], at[_ESLINT_GATE], at['eslint'])
    assert order == tuple(sorted(order)), order


def _manifest_pins(manifest):
    """Pins as (name, hashes, welded, line); invalid tokens are welded."""
    # --hash is attached only: `sha256:` lowercase plus 64 hex digits of either
    # case. --config-settings takes `=KEY=VAL` or a following KEY=VAL.
    pins, tokens, first = [], [], 0
    for number, line in enumerate(manifest.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        if not tokens:
            first = number
        if stripped.endswith('\\'):
            tokens.extend(stripped[:-1].split())
            continue
        tokens.extend(stripped.split())
        pins.append((tokens, first))
        tokens = []
    assert not tokens, (
        f'requirements-zizmor.txt:{first}: unterminated nonempty run')
    parsed = []
    for run, number in pins:
        assert EXACT_REQUIREMENT.fullmatch(run[0]), (
            f'requirements-zizmor.txt:{number}: {run[0]!r} is not an exact '
            f'pin, so the hashes after it belong to no requirement')
        hashes, welded, remaining = [], [], iter(run[1:])
        for token in remaining:
            option, attached, value = token.partition('=')
            if (option not in _REQUIREMENT_OPTIONS
                    or (option == '--hash' and not attached)):
                welded.append(token)
                continue
            if not attached:
                value = next(remaining, None)
            if value is None:
                welded.append(token)
            elif option == '--hash':
                if re.fullmatch(r'sha256:[0-9a-fA-F]{64}', value):
                    hashes.append(f'--hash={value}')
                else:
                    welded.append(token)
            elif '=' not in value:
                welded.append(token)
        parsed.append((run[0].split('==', 1)[0], hashes, welded, number))
    return parsed


def _canonical_name(name):
    # pip's `canonicalize_name`, spelled out because this suite imports no
    # third-party package.
    value = name.lower().replace('_', '-').replace('.', '-')
    while '--' in value:
        value = value.replace('--', '-')
    return value


def assert_the_zizmor_manifest_is_hash_pinned():
    """Require distinct hashes and --require-hashes on pip installs."""
    installs = _pip_installs(_job_step('Install zizmor'))
    assert installs, 'the zizmor step runs no pip install to hash-check'
    for command in installs:
        assert '--require-hashes' in command, command
    pins = _manifest_pins((ROOT / 'requirements-zizmor.txt').read_text(
        encoding='utf-8'))
    assert pins, 'the manifest pins no requirement at all'
    value, other = 'sha256:' + 'a' * 64, 'sha256:' + 'b' * 64
    hashed = f'--hash={value}'
    for suffix, hashes in (
            (hashed, [hashed]),
            ('--hash=sha256:' + 'A' * 64, ['--hash=sha256:' + 'A' * 64]),
            (f'--hash={other} {hashed}', ['--hash=' + other, hashed]),
            ('--config-settings=x=y', []), ('--config-settings x=y', []),
            ('--config-settings ' + hashed, [])):
        assert _manifest_pins(f'zizmor==1 {suffix}\n')[0][1:3] == (
            hashes, []), suffix
    for invalid in ('other>=1', '--zizmor==9.9.9', '-zizmor==9.9.9',
                    '--hash', '--hash ' + value,
                    '--config-settings', '--hash=',
                    '--config-settings banana', '--config-settings=banana',
                    '--hash=SHA256:' + 'a' * 64,
                    '--hash=Sha256:' + 'a' * 64,
                    '--hash=sha256:' + 'a' * 63,
                    '--hash=sha256:' + 'a' * 65,
                    '--hash=sha256:' + 'g' * 64):
        assert _manifest_pins(f'zizmor==1 {invalid}\n')[0][2], invalid
    # Separator folding needs its own cases: no separator spells zizmor.
    for spellings, canonical in (
            (('Zizmor', 'zizmor', 'ZIZMOR'), 'zizmor'),
            (('ziz-mor', 'ziz_mor', 'ziz.mor', 'ziz..mor', 'ziz--mor'),
             'ziz-mor')):
        for spelling in spellings:
            assert _canonical_name(spelling) == canonical, (
                f'{spelling!r} canonicalises to '
                f'{_canonical_name(spelling)!r}, not {canonical!r}')
    for left, right in (('zizmor', 'ziz-mor'), ('zizmor', 'zizmor2')):
        assert _canonical_name(left) != _canonical_name(right), (
            f'{left!r} and {right!r} are two packages to pip, and folding '
            f'them together would refuse a pin pip resolves')
    seen, listed = {}, []
    for name, hashes, welded, number in pins:
        assert not welded, (
            f'requirements-zizmor.txt:{number}: {name} carries {welded}; '
            f'--hash is attached only, with lowercase sha256: plus 64 hex '
            f'digits in either case; --config-settings takes =KEY=VAL or a '
            f'following KEY=VAL; other tokens and missing/invalid values '
            f'are refused')
        canonical = _canonical_name(name)
        assert canonical == 'zizmor', (
            f'requirements-zizmor.txt:{number}: {name} is pinned and this '
            f'manifest is expected to carry only zizmor')
        assert canonical not in seen, (
            f'requirements-zizmor.txt:{number}: {name} is pinned twice — pip '
            f'resolves it as {canonical} either way — and the first pin at '
            f'line {seen[canonical]} is never read')
        assert hashes, f'{name} carries no sha256 hashes'
        for token in hashes:
            digest = token.partition(':')[2].lower()
            assert digest not in listed, (
                f'requirements-zizmor.txt:{number}: {token} is listed a '
                f'second time instead of naming a distinct artifact under '
                f'--require-hashes, on the one matrix leg that lifts it, '
                f'with nothing red here')
            listed.append(digest)
        seen[canonical] = number
