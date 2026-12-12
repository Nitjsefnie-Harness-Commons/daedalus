"""Controls that drive the refusal arms of `scripts/ci/install_lint_tools.py`
with stand-ins."""
import sys
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _lint_tool_mechanisms import INSTALLER_SOURCE  # noqa: E402


def _installer_module(name):
    # A fresh module per control keeps a patched constant from leaking into the
    # next.
    # Constants moved to scripts/ci/actionlint_asset.py sit in one shared
    # sys.modules entry: patch those there.
    return _util.load(INSTALLER_SOURCE, name)


def _the_refusal(call, *args):
    try:
        call(*args)
    except SystemExit as why:
        return why
    raise AssertionError(
        f'{getattr(call, "__name__", call)} returned where the input it '
        'refuses was handed to it, so this control is not driving the arm it '
        'names')


def _must_name(raised, *tokens):
    # SystemExit.code is the message a reader of a dead install step sees.
    message = str(raised.code)
    absent = [token for token in tokens if token not in message]
    assert not absent, (
        f'the refusal does not name {absent}: {message!r}. A refusal that '
        'names neither the thing that was wrong nor the reason is the shape '
        'these controls exist to rule out')


def _wheel_name(installer, version):
    # Built from the module's constants so a name the module refuses earlier
    # cannot slip in.
    escaped = installer.SHELLCHECK_PACKAGE.replace('-', '_')
    return f'{escaped}-{version}-py3-none-any.whl'


class Pip:

    def __init__(self, installer, staging, requirement):
        self.requirement = requirement
        self.staging = staging
        self.timeout = installer.WHEEL_TIMEOUT
        self.calls = []

    def __call__(self, argv, check=False, timeout=None):
        words = [str(word) for word in argv]
        assert check, (
            'the download is not run with check=True, so a pip failure no '
            'longer stops the install and the refusal under test is reached '
            'with nothing downloaded')
        assert timeout == self.timeout, (
            f'the download was handed timeout={timeout!r} where '
            f'WHEEL_TIMEOUT is {self.timeout}')
        assert self.requirement in words, (
            f'the download asked for {words}, which does not name '
            f'{self.requirement!r}; the pin is what decides the wheel')
        assert '--dest' in words and str(self.staging) in words, (
            f'the download was handed --dest outside {self.staging}, so the '
            'files it brings are not the ones this control placed')
        self.calls.append(words)


class Which:

    def __init__(self, answers):
        self.answers = dict(answers)
        self.calls = []

    def __call__(self, tool):
        self.calls.append(tool)
        return self.answers.get(tool)


def unreadable_requirements():
    # MUTANT: dropping `except OSError` leaks a FileNotFoundError.
    installer = _installer_module('lint_installer_unreadable')
    absent = Path(installer.REQUIREMENTS).with_name('no-such-requirements.txt')
    assert not absent.exists(), (
        f'{absent} exists, so this control has no subject')
    with mock.patch.object(installer, 'REQUIREMENTS', absent):
        raised = _the_refusal(installer.shellcheck_pin)
    _must_name(raised, absent.name, installer.SHELLCHECK_PACKAGE,
               'could not be read')
    assert isinstance(raised.__cause__, OSError), (
        f'the refusal carries {raised.__cause__!r} as its cause rather than '
        'the read failure that produced it, so the reason is lost')


def no_pin(tmp):
    # Names the package without pinning it, so the arm is reached and not an
    # empty-file case.
    # MUTANT: dropping `if not found` raises IndexError.
    installer = _installer_module('lint_installer_no_pin')
    package = installer.SHELLCHECK_PACKAGE
    path = Path(tmp) / installer.REQUIREMENTS.name
    path.write_text(f'# no pin for {package} in this file\n'
                    f'{package}>=0.0.0\n', encoding='utf-8')
    with mock.patch.object(installer, 'REQUIREMENTS', path):
        raised = _the_refusal(installer.shellcheck_pin)
    _must_name(raised, path.name, f'{package}==<version>',
               'whole supply route')


def several_pins(tmp):
    # Spelled from the tree's own pin so the second line is one the file could
    # carry.
    # MUTANT: dropping `if len(found) > 1` returns the first pin silently.
    installer = _installer_module('lint_installer_several_pins')
    package = installer.SHELLCHECK_PACKAGE
    tree = installer.REQUIREMENTS.read_text(encoding='utf-8')
    assert tree.count(f'{package}==') == 1, (
        f'the tree pins {package} more than once already, so this control is '
        'not about the arm it names')
    first = f'{package}=={installer.shellcheck_pin()}'
    second = f'{package}==0.0.0'
    path = Path(tmp) / installer.REQUIREMENTS.name
    path.write_text(f'{first}\n{second}\n', encoding='utf-8')
    with mock.patch.object(installer, 'REQUIREMENTS', path):
        raised = _the_refusal(installer.shellcheck_pin)
    _must_name(raised, path.name, package, '2', first, second,
               'one file must name one version')


def no_wheel(staging):
    # `--only-binary=:all:` rules out pip's sdist fallback, so an sdist means
    # the pin resolved to no wheel.
    # MUTANT: dropping `if not wheels` raises IndexError.
    installer = _installer_module('lint_installer_no_wheel')
    version = installer.shellcheck_pin()
    brought = staging / f'{installer.SHELLCHECK_PACKAGE}-{version}.tar.gz'
    brought.write_bytes(b'an sdist, which this script will not build\n')
    requirement = f'{installer.SHELLCHECK_PACKAGE}=={version}'
    pip = Pip(installer, staging, requirement)
    with mock.patch.object(installer.subprocess, 'run', pip):
        raised = _the_refusal(installer._wheel_for, staging, version)
    _must_name(raised, requirement, brought.name, 'no wheel')
    assert len(pip.calls) == 1, (
        f'the download was run {len(pip.calls)} time(s) for one pin')


def too_many_wheels(staging):
    # MUTANT: dropping `if len(wheels) > 1` takes whichever wheel sorted first.
    installer = _installer_module('lint_installer_too_many_wheels')
    version = installer.shellcheck_pin()
    names = [_wheel_name(installer, version)]
    other = _wheel_name(installer, version).replace('py3-none-any', 'py2-none')
    names.append(other)
    for name in names:
        (staging / name).write_bytes(b'not opened: this is refused first\n')
    requirement = f'{installer.SHELLCHECK_PACKAGE}=={version}'
    pip = Pip(installer, staging, requirement)
    with mock.patch.object(installer.subprocess, 'run', pip):
        raised = _the_refusal(installer._wheel_for, staging, version)
    _must_name(raised, requirement, str(len(names)), *names)
    assert pip.calls and len(pip.calls) == 1, (
        f'the download was run {len(pip.calls)} time(s) for one pin')


def oversize_wheel(staging):
    # The ceiling is lowered to one byte under the real size so one byte
    # decides.
    # MUTANT: dropping `if size > MAX_TRANSFER` opens the file as a zip and
    # raises the unreadable-wheel refusal.
    installer = _installer_module('lint_installer_oversize')
    version = installer.shellcheck_pin()
    wheel = staging / _wheel_name(installer, version)
    payload = b'not a wheel either, and over the ceiling as well'
    wheel.write_bytes(payload)
    with mock.patch.object(installer, 'MAX_TRANSFER', len(payload) - 1):
        raised = _the_refusal(installer._place_scripts_member, wheel, version)
    _must_name(raised, wheel.name, str(len(payload)), str(len(payload) - 1))


def unreadable_wheel(staging):
    # The cause is chained so a reader gets zipfile's own words.
    # MUTANT: dropping `except (OSError, BadZipFile)` lets BadZipFile
    # propagate.
    installer = _installer_module('lint_installer_not_a_zip')
    version = installer.shellcheck_pin()
    wheel = staging / _wheel_name(installer, version)
    wheel.write_bytes(b'this is a file on disk, not a zip archive\n')
    raised = _the_refusal(installer._place_scripts_member, wheel, version)
    _must_name(raised, wheel.name, 'not a readable wheel')
    assert isinstance(raised.__cause__, zipfile.BadZipFile), (
        f'the refusal carries {raised.__cause__!r} as its cause rather than '
        'the archive failure that produced it')


def recorded_outside_the_tool_dir(tmp):
    # repr() because the message interpolates a list: on Windows each backslash
    # appears twice.
    # MUTANT: dropping `if elsewhere` writes the record and prints it.
    installer = _installer_module('lint_installer_recorded_outside')
    root = Path(tmp)
    tool_dir = root / 'daedalus-lint-tools'
    tool_dir.mkdir()
    inside = tool_dir / 'actionlint'
    inside.write_bytes(b'')
    outside = root / 'elsewhere' / 'shellcheck'
    outside.parent.mkdir()
    outside.write_bytes(b'')
    finder = Which({'actionlint': str(inside), 'shellcheck': str(outside)})
    with mock.patch.object(installer, 'TOOL_DIR', tool_dir), \
            mock.patch.object(installer.shutil, 'which', finder):
        raised = _the_refusal(installer._record)
    _must_name(raised, 'shellcheck', str(tool_dir), repr(str(outside)))
    assert 'actionlint' not in str(raised.code), (
        f'the refusal names the tool that DID resolve inside {tool_dir}: '
        f'{raised.code!r}')
    assert finder.calls == sorted(finder.calls) and set(finder.calls) == (
        set(installer.TOOLS)), (
        f'shutil.which was asked for {finder.calls} where the installer '
        f'declares {sorted(installer.TOOLS)}')


def recorded_missing():
    # MUTANT: dropping `if missing` writes a record naming both tools as
    # installed.
    installer = _installer_module('lint_installer_recorded_missing')
    finder = Which({tool: None for tool in installer.TOOLS})
    with mock.patch.object(installer.shutil, 'which', finder):
        raised = _the_refusal(installer._record)
    _must_name(raised, *sorted(installer.TOOLS), 'does not resolve on PATH')
