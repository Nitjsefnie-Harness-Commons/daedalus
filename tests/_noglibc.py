"""A child process that cannot find libc, for the malloc-tuning branch."""
from pathlib import Path


def no_glibc_pythonpath(tmp):
    # `find_library('c')` is what the tuning setup resolves; a name no loader
    # can open drives the unavailable branch without touching other libraries.
    directory = Path(tmp) / 'noglibc'
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'sitecustomize.py').write_text(
        'import ctypes.util\n'
        '_real = ctypes.util.find_library\n'
        'ctypes.util.find_library = (\n'
        "    lambda name: 'daedalus-absent-libc.so'\n"
        "    if name == 'c' else _real(name))\n",
        encoding='utf-8')
    return str(directory)
