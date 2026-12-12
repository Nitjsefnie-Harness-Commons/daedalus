"""Windows boot environment names a child needs when launched with a hand-built
env."""
# Node loads its CSPRNG provider from %SystemRoot%\System32, so a child whose
# env omits SystemRoot aborts in `ncrypto::CSPRNG` (subprocess documents the
# same SYSTEMROOT requirement). POSIX has no such floor. This is not in
# tests/_util.py because that file is at its size ceiling.
import os
import sys

_PLATFORM_BOOT_ENV = ('SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC',
                      'PATHEXT', 'TEMP', 'TMP', 'APPDATA', 'LOCALAPPDATA',
                      'USERPROFILE', 'PROGRAMFILES', 'PROGRAMDATA',
                      'HOMEDRIVE', 'HOMEPATH', 'OS', 'PROCESSOR_ARCHITECTURE',
                      'NUMBER_OF_PROCESSORS')


def _with_platform_boot_names(environment):
    # setdefault: a name the caller chose still wins.
    if sys.platform != 'win32':
        return environment
    for name in _PLATFORM_BOOT_ENV:
        environment.setdefault(name, os.environ.get(name, ''))
    return environment
