"""The name of a token's files."""
import hashlib
import os

from daedalus_bridge.log_safe import log_safe


def token_name(token):
    # No token holds an underscore.
    data = token.encode('utf-8', 'surrogatepass')
    return '_' + hashlib.sha256(data).hexdigest()[:32]


def _rename(entry, token, rest):
    target = os.path.join(
        os.path.dirname(entry.path), token_name(token) + rest)
    reason = 'the new name is taken'
    # A POSIX rename would replace a file without asking.
    if not os.path.lexists(target):
        try:
            os.rename(entry.path, target)
            return
        except OSError as error:
            reason = log_safe(error.strerror)
    folder = log_safe(os.path.dirname(entry.path))
    print(f'[TOKEN-NAMES] kept an old name in {folder}: {reason}', flush=True)


def rename_led_by_token(root, folders):
    if not os.path.isdir(root):
        return
    with os.scandir(root) as entries:
        found = [entry for entry in entries
                 if not entry.name.startswith(('_', '.'))
                 and entry.is_dir(follow_symlinks=False) == folders]
    for entry in found:
        token = entry.name.partition('_')[0].partition('.')[0]
        _rename(entry, token, entry.name[len(token):])
