#!/usr/bin/env python3
"""Install the external tools the test suites shell out to, and record them."""
import hashlib
import io
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import actionlint_asset  # noqa: E402  pylint: disable=wrong-import-position

ROOT = Path(__file__).resolve().parents[2]
# What a suite may skip on, so what every job reaching the suites installs.
TOOLS = ('actionlint', 'shellcheck')
LINT_TOOLS_ENV = 'DAEDALUS_LINT_TOOLS'
# The one place the shellcheck version is written down; never repeat it here.
REQUIREMENTS = ROOT / 'requirements-test.txt'
SHELLCHECK_PACKAGE = 'shellcheck-py'
# The member's file name lands on PATH (`shellcheck.exe` on Windows) and is
# read from the wheel, not computed here.
SHELLCHECK_BINARY = 'shellcheck'
SCRIPTS_SCHEME = '.data/scripts/'
ACTIONLINT_VERSION = '1.7.12-queue.3'
# sha256 of each release asset, from the release's own checksums.txt; bump with
# the version. Keys are (platform.system(), platform.machine().lower()), hence
# amd64 for Windows, not the x86_64 a POSIX host reports.
ACTIONLINT_SHA256 = {
    ('Linux', 'x86_64'):
        '56693f8e7182360d8ecb67cbfc39cc674cde5d1b510507fff562b158bb4fc7bc',
    ('Darwin', 'x86_64'):
        'f2df55522beba7a18bd5ac9ad65966a61c33c9e6cc72a420fceccbceda54c4d1',
    ('Darwin', 'arm64'):
        '9b14b2cd6b69566a96a5b71f619f85b9871341c4613ae7a006b6beaa7b9a8a43',
    ('Windows', 'amd64'):
        '1f4399470245d70495169bb42bce95b2eb66f4a0c344a45930a9853f779a8739',
}
# A fork build: upstream 1.7.12 rejects `queue` under a workflow's
# `concurrency:` section, a key GitHub documents, with a parse error no
# directive can suppress. The build is upstream's v1.7.12 tag plus
# rhysd/actionlint#654, #732 and #707 cherry-picked unchanged; its binaries are
# not byte-identical to upstream's assets. When upstream ships all three, move
# back to an upstream version, the rhysd URL and its checksums. The checksum
# file beside an asset comes from whoever published the binary, so what bounds
# a replaced asset is the table above, read at review time.
#
# Two copies of this pin exist on purpose: the lint job's env pin is read by
# the workflow-lint suites. If the two disagree, every test whose verdict the
# pin decides skips and the run reports success having linted nothing. Reading
# the job's pin here would make the file under test the oracle, so the
# disagreement stays reachable and a failing control pins it instead. Revisit
# if the pin moves somewhere both can read without parsing a workflow.
RELEASE = 'https://github.com/Nitjsefnie-OSC/actionlint/releases/download'
# The release's architecture names, not Python's.
ARCHITECTURES = {'x86_64': 'amd64', 'amd64': 'amd64', 'aarch64': 'arm64',
                 'arm64': 'arm64'}
# Whole-process bound: pip owns the wheel transfer, so `actionlint_asset`'s
# per-socket bound does not apply.
WHEEL_TIMEOUT = 300
MAX_TRANSFER = 64 * 1024 * 1024
INSTALL_DIR = Path(os.environ.get('RUNNER_TEMP', tempfile.gettempdir()))
TOOL_DIR = INSTALL_DIR / 'daedalus-lint-tools'
actionlint_asset.RELEASE = RELEASE
actionlint_asset.ACTIONLINT_VERSION = ACTIONLINT_VERSION
actionlint_asset.MAX_TRANSFER = MAX_TRANSFER


def _asset_name():
    # One normalised machine string feeds both the table key and the asset
    # name, so they cannot disagree about the platform.
    system = platform.system()
    machine = platform.machine().lower()
    key = (system, machine)
    if key not in ACTIONLINT_SHA256:
        raise SystemExit(
            f'no pinned actionlint {ACTIONLINT_VERSION} for {system} '
            f'{machine}; add its sha256 to ACTIONLINT_SHA256 rather than '
            'installing an unpinned one')
    suffix = 'zip' if system == 'Windows' else 'tar.gz'
    name = (f'actionlint_{ACTIONLINT_VERSION}_{system.lower()}_'
            f'{ARCHITECTURES[machine]}.{suffix}')
    return name, key


def _verify(payload, key):
    digest = hashlib.sha256(payload).hexdigest()
    if digest != ACTIONLINT_SHA256[key]:
        raise SystemExit(
            f'{digest} is not the pinned sha256 of the {key[0]} '
            f'{ACTIONLINT_VERSION} asset; refusing to install it')


def _extract(payload, destination):
    # `windows` is read once and picks both binary name and archive kind:
    # re-deriving it later is how a zip came to be handed to tarfile.
    windows = platform.system() == 'Windows'
    binary = 'actionlint.exe' if windows else 'actionlint'
    target = destination / binary
    if windows:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            if binary not in archive.namelist():
                raise SystemExit(f'the archive carried no {binary}')
            target.write_bytes(archive.read(binary))
    else:
        with tarfile.open(fileobj=io.BytesIO(payload)) as archive:
            member = (archive.extractfile(binary)
                      if binary in archive.getnames() else None)
            if member is None:
                raise SystemExit(f'the archive carried no {binary}')
            target.write_bytes(member.read())
    target.chmod(0o755)
    return target


def install_actionlint():
    name, key = _asset_name()
    payload = actionlint_asset.fetch(name)
    _verify(payload, key)
    TOOL_DIR.mkdir(parents=True, exist_ok=True)
    target = _extract(payload, TOOL_DIR)
    print(f'actionlint {ACTIONLINT_VERSION} installed at {target}')


def shellcheck_pin():
    # Zero pins and two are both refused: an unversioned requirement would
    # install whatever is newest.
    wanted = f'{SHELLCHECK_PACKAGE}=='
    try:
        lines = REQUIREMENTS.read_text(encoding='utf-8').splitlines()
    except OSError as why:
        # A message, not a traceback, when the file is missing or unreadable.
        raise SystemExit(
            f'{REQUIREMENTS} could not be read ({why}); this script takes '
            f'the {SHELLCHECK_PACKAGE} version from that file, so a file it '
            'cannot read is a version it cannot install') from why
    found = [line for line in lines
             if line.strip() and not line.lstrip().startswith('#')
             and line.split(';')[0].strip().startswith(wanted)]
    if not found:
        raise SystemExit(
            f'{REQUIREMENTS.name} pins no {SHELLCHECK_PACKAGE}==<version>; '
            'this script installs the version that file names, so a pin '
            'there is the whole supply route')
    if len(found) > 1:
        raise SystemExit(
            f'{REQUIREMENTS.name} pins {SHELLCHECK_PACKAGE} {len(found)} '
            f'times, at {sorted(found)}; one file must name one version')
    return found[0].split(';')[0].strip().rstrip('\\').strip()[len(wanted):]


def install_shellcheck():
    # Not `pip install --target`: the wheels carry the binary as package data
    # under the scripts scheme with no console-script entry point, and on
    # windows-latest `--target` put it where no PATH entry reached.
    version = shellcheck_pin()
    with tempfile.TemporaryDirectory() as staging:
        wheel = _wheel_for(staging, version)
        _place_scripts_member(wheel, version)
    print(f'shellcheck {version} installed from {wheel.name}')


def _wheel_for(staging, version):
    # pip picks the wheel: the release has five artifacts (two macOS, a
    # manylinux, a Windows wheel and an sdist) and macos-latest is arm64, so a
    # platform table here would be one more to keep right by hand.
    # `--only-binary=:all:` forbids the sdist fallback, which would build from
    # source on a runner. The transfer is pip's, so MAX_TRANSFER bounds what is
    # accepted, not what is fetched; actionlint's path owns its URL and bounds
    # the transfer.
    requirement = f'{SHELLCHECK_PACKAGE}=={version}'
    subprocess.run(
        [sys.executable, '-m', 'pip', 'download', '--only-binary=:all:',
         '--no-deps', '--dest', staging, requirement],
        check=True, timeout=WHEEL_TIMEOUT)
    brought = sorted(Path(staging).iterdir())
    wheels = [path for path in brought if path.suffix == '.whl']
    if not wheels:
        raise SystemExit(
            f'pip brought no wheel for {requirement}, only '
            f'{[path.name for path in brought]}; this script installs the '
            'binary out of a wheel and will not build one from source')
    if len(wheels) > 1:
        raise SystemExit(
            f'pip brought {len(wheels)} wheels for {requirement}, at '
            f'{[path.name for path in wheels]}; one pin must name one wheel')
    wheel = wheels[0]
    escaped = SHELLCHECK_PACKAGE.replace('-', '_')
    if not wheel.name.startswith(f'{escaped}-{version}-'):
        raise SystemExit(
            f'{requirement} resolved to {wheel.name}, which is not that '
            'version; installing it would put a binary in place of the one '
            'the pin names')
    return wheel


def _place_scripts_member(wheel, version):
    # Each refused shape is a supply-chain question: no scripts member, more
    # than one, a name other than the declared tool, a version other than the
    # pin. Directory entries are skipped because the manylinux wheel carries a
    # zero-byte `….data/scripts/` entry beside its binary.
    size = wheel.stat().st_size
    if size > MAX_TRANSFER:
        raise SystemExit(
            f'{wheel.name} is {size} bytes, over the {MAX_TRANSFER} ceiling '
            'this script accepts; refusing beats unpacking a transfer that '
            'should not have been trusted')
    try:
        archive = zipfile.ZipFile(wheel)
    except (OSError, zipfile.BadZipFile) as why:
        raise SystemExit(
            f'{wheel.name} is not a readable wheel: {why}') from why
    with archive:
        members = [info for info in archive.infolist()
                   if not info.is_dir()
                   and SCRIPTS_SCHEME in info.filename
                   and '/' not in info.filename.split(SCRIPTS_SCHEME)[1]]
        names = [info.filename.split(SCRIPTS_SCHEME)[1] for info in members]
        if not members:
            raise SystemExit(
                f'{wheel.name} carries no {SCRIPTS_SCHEME} member, so it '
                'carries no binary; the tool this script declares would not '
                'resolve, and a wheel without the binary is not a wheel to '
                'guess at')
        if len(members) > 1:
            raise SystemExit(
                f'{wheel.name} carries {len(members)} {SCRIPTS_SCHEME} '
                f'members, at {names}; one wheel must carry one binary')
        member = members[0]
        name = names[0]
        if os.path.splitext(name)[0] != SHELLCHECK_BINARY:
            raise SystemExit(
                f'{wheel.name} carries {SCRIPTS_SCHEME}{name}, which is not '
                f'the {SHELLCHECK_BINARY} this script declares; a wheel that '
                'would put something else on PATH is not one to install')
        target = TOOL_DIR / name
        TOOL_DIR.mkdir(parents=True, exist_ok=True)
        with archive.open(member) as source, open(target, 'wb') as out:
            out.write(source.read())
    target.chmod(0o755)
    print(f'  {target}: {target.stat().st_size} bytes, mode '
          f'{oct(target.stat().st_mode)[-3:]}, from {version}')


def _publish():
    os.environ['PATH'] = f'{TOOL_DIR}{os.pathsep}{os.environ["PATH"]}'
    later = os.environ.get('GITHUB_PATH')
    if later:
        with open(later, 'a', encoding='utf-8') as handle:
            handle.write(f'{TOOL_DIR}\n')


def _installed_here(path):
    # Compared by directory, not PATH order: published directories are
    # prepended, so anything outside them answered from somewhere this script
    # never wrote.
    resolved = Path(path)
    root = TOOL_DIR.resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return False
    return True


def _record():
    # A plain `shutil.which` is not enough: a hosted image's own shellcheck
    # would satisfy it, so the pin would pass without being the version in use.
    # Each tool must resolve inside the published directory; one found
    # elsewhere is reported with its path.
    resolved = {tool: shutil.which(tool) for tool in TOOLS}
    elsewhere = {tool: path for tool, path in resolved.items()
                 if path is not None and not _installed_here(path)}
    if elsewhere:
        raise SystemExit(
            f'{", ".join(sorted(elsewhere))} resolved outside {TOOL_DIR} — '
            f'{sorted(elsewhere.values())} — so this install did not put it '
            'on PATH and whatever answered was something else on the '
            'machine. That is the failure this step exists to stop: a tool '
            'no pin names, running in place of the one that does. This is '
            'a failure and not a skip: a suite that skips here reports '
            'success having verified nothing.')
    missing = [tool for tool, path in resolved.items() if path is None]
    if missing:
        raise SystemExit(
            f'{", ".join(missing)} does not resolve on PATH after this '
            'install, though this script installed both: actionlint from '
            'its release and shellcheck from the wheel '
            'requirements-test.txt pins. This is a failure and not a '
            'skip: a suite that skips here reports success having '
            'verified nothing.')
    later = os.environ.get('GITHUB_ENV')
    if later:
        with open(later, 'a', encoding='utf-8') as handle:
            handle.write(f'{LINT_TOOLS_ENV}={",".join(TOOLS)}\n')
    print(f'{LINT_TOOLS_ENV}={",".join(TOOLS)}')
    for tool in TOOLS:
        print(f'  {tool}: {resolved[tool]}')


def main():
    install_actionlint()
    install_shellcheck()
    _publish()
    _record()
    return 0


if __name__ == '__main__':
    sys.exit(main())
