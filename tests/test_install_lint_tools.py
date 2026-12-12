#!/usr/bin/env python3
"""The lint-tool installer, driven through stubbed platforms and in-memory
archives so Windows shapes are covered anywhere."""
import contextlib
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _case_fold  # noqa: E402
import _util  # noqa: E402

ROOT = _util.ROOT
INSTALLER_SOURCE = ROOT / 'scripts' / 'ci' / 'install_lint_tools.py'
# What CPython reports on a windows-latest x64 runner; POSIX says `x86_64`.
WINDOWS_HOST = ('Windows', 'AMD64')
WINDOWS_X64 = WINDOWS_HOST
# (host pair, the release asset for it, whether it is a zip). The version
# follows the installer; the platform suffixes are independent expectations.
_BUILD = f'actionlint_{_util.load(INSTALLER_SOURCE).ACTIONLINT_VERSION}_'
PINNED = (
    (('Linux', 'x86_64'), _BUILD + 'linux_amd64.tar.gz', False),
    (('Darwin', 'x86_64'), _BUILD + 'darwin_amd64.tar.gz', False),
    (('Darwin', 'arm64'), _BUILD + 'darwin_arm64.tar.gz', False),
    (WINDOWS_HOST, _BUILD + 'windows_amd64.zip', True),
)
EXECUTABLE = b'#!/not/really/an/executable\n'
_ACTIONLINT = 'actionlint'
# The extension is added per platform, never written here.
ACTIONLINT_BINARY = 'actionlint'
_SHELLCHECK_PINS = [line.split(';')[0].strip().rstrip('\\').strip()
                    for line in
                    (ROOT / 'requirements-test.txt').read_text(
                        encoding='utf-8').splitlines()
                    if line.split(';')[0].strip().startswith(
                        'shellcheck-py==')]
assert len(_SHELLCHECK_PINS) == 1, (
    f'expected one shellcheck-py pin; found {_SHELLCHECK_PINS!r}')
SHELLCHECK_VERSION = _SHELLCHECK_PINS[0].split('==', 1)[1]
DEFAULT_WHEEL = f'shellcheck_py-{SHELLCHECK_VERSION}-py3-none-any.whl'
SCRIPTS = f'shellcheck_py-{SHELLCHECK_VERSION}.data/scripts'


def assert_same_file(resolved, written, what):
    # `which` on nt builds its answer from upper-case PATHEXT, so it returns
    # `actionlint.EXE` for `actionlint.exe`. Whether those are one entry
    # depends on the parent directory, so ask it via `_case_fold`.
    assert resolved, f'{what} did not resolve at all'
    assert Path(resolved).parent == written.parent, (
        f'{what} resolved to {resolved!r}, which is not even in the tool '
        f'directory the install published ({written.parent})')
    folding = _case_fold.folds(written.parent)
    if folding:
        assert Path(resolved).name.lower() == written.name.lower(), (
            f'{what} resolved to {resolved!r} and the install wrote '
            f'{written.name!r}; this parent folds case, so the two are '
            'different names')
        return
    assert Path(resolved).name == written.name, (
        f'{what} resolved to {resolved!r} and the install wrote '
        f'{written.name!r}; this parent does not fold case, so the two are '
        'different files')


def _pinned_to(installer, payload):
    # `_asset_name` lowercases the machine, so the key is asked for: a raw
    # pair would patch an entry the installer never reads.
    _asset, key = installer._asset_name()
    return mock.patch.dict(
        installer.ACTIONLINT_SHA256,
        {key: hashlib.sha256(payload).hexdigest()})


def _is_windows(host):
    return host[0] == 'Windows'


def _host(installer):
    return (installer.platform.system(), installer.platform.machine())


def _shellcheck_tool(installer):
    # Read from `TOOLS`, not spelled, so a change there cannot strand a
    # fixture.
    other = [tool for tool in installer.TOOLS if tool != ACTIONLINT_BINARY]
    assert len(other) == 1, installer.TOOLS
    return other[0]


def _key_for(installer, host):
    # Never the raw pair: `_asset_name` lowercases the machine.
    with _on(*host):
        _asset, key = installer._asset_name()
    return key


def actionlint_binary(host):
    return (f'{ACTIONLINT_BINARY}.exe' if _is_windows(host)
            else ACTIONLINT_BINARY)


def wheel_member(host, tool):
    # The installer reads this name off the wheel rather than computing it.
    return f'{tool}.exe' if _is_windows(host) else tool


def _installer():
    # Loaded by path so its `__main__` never runs.
    return _util.load(INSTALLER_SOURCE, 'lint_installer_platform')


@contextlib.contextmanager
def _on(system, machine):
    with mock.patch('platform.system', return_value=system), \
            mock.patch('platform.machine', return_value=machine):
        yield


def _zip(member, payload):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr(member, payload)
    return buffer.getvalue()


def _tarball(member, payload):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
        entry = tarfile.TarInfo(member)
        entry.size = len(payload)
        entry.mode = 0o755
        archive.addfile(entry, io.BytesIO(payload))
    return buffer.getvalue()


def _release_asset(binary, zipped):
    if zipped:
        return _zip(binary, EXECUTABLE)
    return _tarball(binary, EXECUTABLE)


def test_every_pinned_key_names_the_asset_and_the_archive_it_carries(tmp):
    """Each pin-table row is a key a host reports and an asset whose suffix
    matches its archive kind."""
    del tmp
    installer = _installer()
    assert set(installer.ACTIONLINT_SHA256) == {
        _key_for(installer, host) for host, _asset, _zipped in PINNED}, (
        'the keys the installer builds and the hosts this suite unpacks for '
        f'have drifted apart: {sorted(installer.ACTIONLINT_SHA256)}')
    for host, asset, zipped in PINNED:
        key = _key_for(installer, host)
        with _on(*host):
            name, resolved = installer._asset_name()
        assert resolved == key, (host, resolved)
        assert name == asset, (host, name)
        assert name.endswith('.zip') is zipped, (host, name)
        assert re.fullmatch(r'[0-9a-fA-F]{64}',
                            installer.ACTIONLINT_SHA256[key]), (host, key)


def test_a_windows_release_asset_unpacks_from_its_zip(tmp):
    tmp = Path(tmp)
    installer = _installer()
    for host, zipped in ((WINDOWS_X64, True), (('Linux', 'x86_64'), False)):
        destination = tmp / host[0]
        destination.mkdir()
        with _on(*host):
            binary = actionlint_binary(host)
            target = installer._extract(
                _release_asset(binary, zipped), destination)
        assert target == destination / binary, target
        assert target.read_bytes() == EXECUTABLE
        assert os.access(target, os.X_OK), 'the binary is not executable'


def test_an_archive_without_the_binary_is_refused_not_silently_empty(tmp):
    tmp = Path(tmp)
    installer = _installer()
    # Spelled out: the member must not be the binary on either platform.
    for host, zipped in ((WINDOWS_X64, True), (('Linux', 'x86_64'), False)):
        member = 'something-else'
        destination = tmp / f'tools-{_host_slug(host)}'
        destination.mkdir()
        with _on(*host):
            try:
                installer._extract(
                    _release_asset(member, zipped), destination)
            except SystemExit as refusal:
                assert ACTIONLINT_BINARY in str(refusal), refusal
            else:
                raise AssertionError(
                    f'the {host[0]} archive carried no '
                    f'{ACTIONLINT_BINARY} '
                    'and the installer unpacked it anyway')


def test_every_name_this_file_uses_is_the_one_the_installer_uses(tmp):
    """This file's name helpers agree with `_extract` and `_asset_name` on
    every pinned host."""
    tmp = Path(tmp)
    installer = _installer()
    for host, asset, zipped in PINNED:
        key = _key_for(installer, host)
        with _on(*host):
            name, resolved = installer._asset_name()
            destination = tmp / f'tools-{_host_slug(host)}'
            destination.mkdir()
            written = installer._extract(
                _release_asset(actionlint_binary(host), zipped), destination)
            assert name == asset, (host, name)
            assert resolved == key, (host, resolved)
            assert written == destination / actionlint_binary(host), (
                f'{host}: this file calls the binary '
                f'{actionlint_binary(host)!r} and the installer wrote '
                f'{written.name!r}')
            assert [p.name for p in destination.iterdir()] == [
                actionlint_binary(host)], sorted(
                    p.name for p in destination.iterdir())


def _host_slug(host):
    return '-'.join(part.lower() for part in host)


def test_the_installer_on_a_forced_windows_host_produces_windows_names(tmp):
    """The Windows arm runs here with the platform seams forced."""
    tmp = Path(tmp)
    installer = _installer()
    with _forced_windows():
        host = _host(installer)
        assert host == WINDOWS_HOST, host
        key = _key_for(installer, host)
        assert key in installer.ACTIONLINT_SHA256, (
            f'the installer built a key {key} that its own table does not '
            'carry, so a Windows host would be refused before it installed '
            'anything')
        name, _resolved = installer._asset_name()
        assert name.endswith('.zip'), name
        destination = tmp / 'tools'
        destination.mkdir()
        written = installer._extract(
            _release_asset(actionlint_binary(host), True), destination)
        assert written.name == actionlint_binary(host) == 'actionlint.exe', (
            written.name)
        # No resolver check: it is unreachable here (see `_forced_windows`).


@contextlib.contextmanager
def _forced_windows():
    # `os.name` is not patched: `shutil` binds its `nt` module at import, and
    # patching it makes `pathlib` refuse to build a `WindowsPath` here. So the
    # win32 branch of `shutil.which` is unreachable without a Windows
    # interpreter.
    with mock.patch.object(sys, 'platform', 'win32'), \
            mock.patch('platform.system', return_value='Windows'), \
            mock.patch('platform.machine', return_value='AMD64'):
        yield


def test_a_platform_the_table_does_not_pin_refuses_rather_than_installing(
        tmp):
    del tmp
    installer = _installer()
    with _on('Linux', 'aarch64'):
        try:
            installer._asset_name()
        except SystemExit as refusal:
            assert 'no pinned actionlint' in str(refusal), refusal
            assert 'ACTIONLINT_SHA256' in str(refusal), refusal
        else:
            raise AssertionError(
                'Linux aarch64 is not in ACTIONLINT_SHA256 and the installer '
                'named an asset for it anyway')


def test_the_whole_step_runs_on_a_host_this_machine_is_not(tmp):
    """The end-to-end step on a stubbed Windows host."""
    tmp = Path(tmp)
    installer = _installer()
    tools = tmp / 'tools'
    later = tmp / 'path.txt'
    recorded = tmp / 'env.txt'
    tool = _shellcheck_tool(installer)
    payload = _release_asset(actionlint_binary(WINDOWS_X64), True)
    with _on(*WINDOWS_X64), \
            mock.patch.dict(os.environ, {
                'GITHUB_PATH': str(later), 'GITHUB_ENV': str(recorded)}), \
            mock.patch.dict(
                installer.ACTIONLINT_SHA256,
                {_key_for(installer, WINDOWS_X64):
                 hashlib.sha256(payload).hexdigest()}), \
            mock.patch.object(installer, 'TOOL_DIR', tools), \
            mock.patch.object(installer.actionlint_asset, 'fetch',
                              return_value=payload), \
            _installing(installer, [(wheel_member(WINDOWS_X64, tool),
                                     EXECUTABLE)]), \
            mock.patch.object(installer, 'shutil', mock.Mock(
                which=lambda tool: str(tools / f'{tool}.exe'))):
        # `_record` accepts only a path inside the tool directory.
        assert installer.main() == 0
    installed = tools / actionlint_binary(WINDOWS_X64)
    assert installed.read_bytes() == EXECUTABLE
    assert str(tools) in later.read_text(encoding='utf-8').split('\n')
    assert (f'{installer.LINT_TOOLS_ENV}='
            f'{",".join(installer.TOOLS)}') in recorded.read_text(
                encoding='utf-8')


def _wheel(directory, members, name=None, scheme=None):
    # A real wheel, since the code under test opens it. A member is
    # `(name-in-the-scripts-scheme, bytes)`; a trailing slash makes the
    # directory entry the manylinux wheel carries.
    wheel = Path(directory) / (name or DEFAULT_WHEEL)
    with zipfile.ZipFile(wheel, 'w') as archive:
        for member, payload in members:
            archive.writestr(f'{scheme or SCRIPTS}/{member}', payload)
    return wheel


def _downloaded(members, name=None, scheme=None):
    # Stubs `pip download` with a real wheel; the command is asserted so
    # losing `--only-binary` or `--no-deps` shows.
    def run(command, **kwargs):
        assert kwargs.get('check') is True, 'a pip failure must fail the step'
        assert '--only-binary=:all:' in command, (
            'the sdist fallback would try to build the tool from source on '
            'a runner')
        assert '--no-deps' in command, 'nothing else is wanted from the index'
        return subprocess.CompletedProcess(
            command, 0, '', _wheel(command[command.index('--dest') + 1],
                                   members, name, scheme))
    return run


def _installing(installer, members, name=None, scheme=None):
    return mock.patch.object(
        installer.subprocess, 'run',
        side_effect=_downloaded(members, name, scheme))


def test_the_shellcheck_version_is_written_down_exactly_once(tmp):
    """The installer reads the pin from requirements-test.txt and does not
    spell it too."""
    del tmp
    installer = _installer()
    version = installer.shellcheck_pin()
    assert re.fullmatch(r'\d+(\.\d+)*', version), version
    source = INSTALLER_SOURCE.read_text(encoding='utf-8')
    requirement = f'{installer.SHELLCHECK_PACKAGE}=={version}'
    assert requirement not in source, (
        f'the installer spells {requirement} in its own source as well as '
        'reading it from requirements-test.txt; one of the two will be the '
        'one that is running')


def test_a_requirements_file_that_names_no_single_version_is_refused(tmp):
    tmp = Path(tmp)
    installer = _installer()
    for label, body in {
            'no pin at all': 'coverage==7.16.1\nPyYAML==6.0.3\n',
            'an unpinned requirement': 'shellcheck-py\n',
            'the same version twice': 'shellcheck-py==0.11.0.1\n'
                                      'shellcheck-py==0.11.0.1\n',
            'two different versions': 'shellcheck-py==0.11.0.1\n'
                                      'shellcheck-py==0.10.0.1\n',
    }.items():
        requirements = tmp / f'requirements-{len(label)}-{body[7]}.txt'
        requirements.write_text(body, encoding='utf-8')
        with mock.patch.object(installer, 'REQUIREMENTS', requirements):
            try:
                installer.shellcheck_pin()
            except SystemExit as refusal:
                assert 'shellcheck' in str(refusal), refusal
            else:
                raise AssertionError(
                    f'a requirements file with {label} produced a version, '
                    'and the step would install something no pin names')


def test_the_member_name_comes_from_the_wheel_not_from_a_platform_branch(tmp):
    """The wheel's own member name decides `shellcheck` versus
    `shellcheck.exe`."""
    tmp = Path(tmp)
    installer = _installer()
    tool = _shellcheck_tool(installer)
    for name in (wheel_member(('Linux', 'x86_64'), tool),
                 wheel_member(WINDOWS_X64, tool)):
        tools = tmp / name
        with _installing(installer, [(name, b'#!/not/really\n')]), \
                mock.patch.object(installer, 'TOOL_DIR', tools):
            installer.install_shellcheck()
        assert (tools / name).read_bytes() == b'#!/not/really\n', name
        assert [p.name for p in tools.iterdir()] == [name], sorted(
            p.name for p in tools.iterdir())


def test_the_real_pin_table_refuses_the_fixture_payload(tmp):
    """The shipped table refuses this fixture's payload for every key, so a
    lenient `_verify` fails."""
    del tmp
    installer = _installer()
    host = _host(installer)
    payload = _release_asset(actionlint_binary(host), _is_windows(host))
    digest = hashlib.sha256(payload).hexdigest()
    for key, pinned in sorted(installer.ACTIONLINT_SHA256.items()):
        assert digest != pinned, (
            f'this fixture payload now IS the pinned {key[0]} asset, so the '
            'seam it uses would be indistinguishable from a real download '
            'and the refusal below would prove nothing')
        try:
            installer._verify(payload, key)
        except SystemExit as refusal:
            assert 'not the pinned sha256' in str(refusal), refusal
        else:
            raise AssertionError(
                f'the shipped table accepted a synthetic payload for {key}, '
                'so anything that reaches _verify with the wrong bytes is '
                'installed, and that is the defect this branch closes')


def test_the_binary_the_installer_names_on_this_host_is_one_which_can_find(
        tmp):
    tmp = Path(tmp)
    installer = _installer()
    host = (installer.platform.system(), installer.platform.machine())
    destination = tmp / 'tools'
    destination.mkdir()
    binary = actionlint_binary(host)
    with _on(*host), mock.patch.dict(
            os.environ, {'PATH': str(destination) + os.pathsep
                         + os.environ['PATH']}):
        written = installer._extract(
            _release_asset(binary, _is_windows(host)), destination)
        resolved = shutil.which(_ACTIONLINT, path=os.environ['PATH'])
    assert_same_file(
        resolved, written,
        f'the binary the installer names on {host[0]}')


def test_the_tool_directory_reaches_this_process_and_not_only_github_path(
        tmp):
    # `$GITHUB_PATH` reaches only later steps, so the installer must also
    # prepend to this process's PATH.
    tmp = Path(tmp)
    installer = _installer()
    later = tmp / 'path.txt'
    with mock.patch.dict(os.environ, {'GITHUB_PATH': str(later),
                                      'PATH': '/usr/bin:/bin'}), \
            mock.patch.object(installer, 'TOOL_DIR', tmp / 'tools'):
        installer._publish()
        # `patch.dict` restores PATH on exit, so read it inside the block.
        on_path = os.environ['PATH'].split(os.pathsep)
    assert str(tmp / 'tools') in on_path, (
        'the tool directory is not on this process PATH, so an in-process '
        'resolution of either tool is really a resolution of the runner '
        "image's copy, and the residency guard proves nothing")
    assert str(tmp / 'tools') in later.read_text(encoding='utf-8').split(
        '\n'), (
        'the tool directory is not on GITHUB_PATH, so the steps that run '
        'the suites would not see it at all')


def test_a_wheel_that_carries_the_wrong_binary_is_refused(tmp):
    """A wheel with no member, two, a wrong name or a wrong version is
    refused."""
    tmp = Path(tmp)
    installer = _installer()
    cases = {
        'no scripts member': ([('mod.py', b'x')], 'carries no'),
        'two scripts members': ([('shellcheck', b'x'), ('other', b'y')],
                                'carries 2'),
        'a member that is not the tool': ([('shellcheck-wrapper', b'x')],
                                          'is not the shellcheck'),
        'a directory entry beside one binary': (
            [('scripts/', b''), ('shellcheck', b'x')], None),
    }
    for label, (members, expected) in cases.items():
        tools = tmp / label.replace(' ', '-')
        # No member under the scripts scheme at all, as against a wrongly
        # named one, is a different refusal.
        scheme = (SCRIPTS.replace('scripts', 'purelib')
                  if label == 'no scripts member' else None)
        with _installing(installer, members, scheme=scheme), \
                mock.patch.object(installer, 'TOOL_DIR', tools):
            if expected is None:
                # The manylinux wheel's directory entry is not a second binary.
                installer.install_shellcheck()
                assert (tools / 'shellcheck').is_file()
                continue
            try:
                installer.install_shellcheck()
            except SystemExit as refusal:
                assert expected in str(refusal), f'{label}: {refusal}'
            else:
                raise AssertionError(
                    f'a wheel with {label} was installed rather than '
                    'refused')
    # The version check lives in `install_shellcheck`.
    with _installing(installer, [('shellcheck', b'x')],
                     name='shellcheck_py-0.9.0-py3-none-any.whl'), \
            mock.patch.object(installer, 'TOOL_DIR', tmp / 'wrong-version'):
        try:
            installer.install_shellcheck()
        except SystemExit as refusal:
            assert 'not that version' in str(refusal), refusal
        else:
            raise AssertionError('a wheel of another version was installed')


def test_shellcheck_resolves_from_the_installer_not_from_the_image(tmp):
    # The ubuntu-latest image carries an unpinned shellcheck, so check where
    # the resolved binary lives, not only that it resolves.
    tmp = Path(tmp)
    installer = _installer()
    tools = tmp / 'tools'
    later = tmp / 'path.txt'
    recorded = tmp / 'env.txt'
    # The host's own pair: stubbing Linux on a Windows process makes the
    # installer name the binary the POSIX way and `which` misses it.
    host = _host(installer)
    tool = _shellcheck_tool(installer)
    member = wheel_member(host, tool)
    payload = _release_asset(actionlint_binary(host), _is_windows(host))
    with _on(*host), \
            mock.patch.dict(os.environ, {
                'GITHUB_PATH': str(later), 'GITHUB_ENV': str(recorded),
                'PATH': '/usr/bin:/bin'}), \
            _pinned_to(installer, payload), \
            mock.patch.object(installer, 'TOOL_DIR', tools), \
            mock.patch.object(installer.actionlint_asset, 'fetch',
                              return_value=payload), \
            _installing(installer, [(member, EXECUTABLE)]):
        assert installer.main() == 0
        landed = tools / member
        assert landed.is_file(), sorted(p.name for p in tools.iterdir())
        resolved = installer.shutil.which(tool)
        assert_same_file(resolved, landed, tool)
        binary = installer.shutil.which(ACTIONLINT_BINARY)
        assert_same_file(binary, tools / actionlint_binary(host),
                         ACTIONLINT_BINARY)
        assert str(tools) in later.read_text(
            encoding='utf-8').split('\n'), (
            'the tool directory is not on the PATH the later steps '
            'inherit, so a suite would find whatever the runner image '
            'happens to carry instead')
    assert recorded.read_text(encoding='utf-8')
