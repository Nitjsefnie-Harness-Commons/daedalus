"""Path-component safety shared by every caller-controlled path component and
dashboard asset URL."""
import os
import pathlib

from daedalus_bridge.log_safe import log_safe


WINDOWS_DEVICE_NAMES = frozenset({
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{i}' for i in range(1, 10)),
    *(f'LPT{i}' for i in range(1, 10)),
})
# Backslash is rejected with the slash: it is a separator on Windows only.
WINDOWS_INVALID_PATH_CHARS = frozenset('<>:"/\\|?*')
MAX_COMPONENT_BYTES = 240


def unsafe_component(value):
    # Dashboard event files and segment data names use fixed server-generated
    # affixes and
    # skip this check; segment record, marker and temp names are checked at job
    # admission.
    if not isinstance(value, str):
        return True
    invalid_codepoint = any(
        ord(char) < 32 or 127 <= ord(char) <= 159
        or 0xD800 <= ord(char) <= 0xDFFF
        for char in value)
    if ('..' in value
            or any(char in WINDOWS_INVALID_PATH_CHARS for char in value)
            or invalid_codepoint or value.endswith(('.', ' '))):
        return True
    if len(value.encode('utf-8')) > MAX_COMPONENT_BYTES:
        return True
    device_stem = value.split('.', 1)[0].rstrip(' .').upper()
    return device_stem in WINDOWS_DEVICE_NAMES


_EXTENDED_PREFIX = '\\\\?\\'
_EXTENDED_UNC_PREFIX = '\\\\?\\UNC\\'


def path_key(path):
    # On Windows `_getfinalpathname`'s `\\?\` prefix is stripped only when a
    # second call
    # agrees, and that call fails with a sharing violation while another thread
    # replaces
    # the file. The directory then comes back bare and the file prefixed, so a
    # string
    # comparison would say the file escaped its root. Case is folded because
    # two
    # spellings of one path are the same path on a case-insensitive filesystem.
    text = os.fspath(path)
    if text.startswith(_EXTENDED_UNC_PREFIX):
        text = '\\\\' + text[len(_EXTENDED_UNC_PREFIX):]
    elif text.startswith(_EXTENDED_PREFIX):
        text = text[len(_EXTENDED_PREFIX):]
    return os.path.normcase(text)


def _path_within(root, candidate):
    root_key = path_key(root)
    candidate_key = path_key(candidate)
    return (candidate_key == root_key
            or candidate_key.startswith(root_key + os.sep))


def same_path(left, right, attempts=None):
    for _attempt in range(2):
        resolved_left = os.path.realpath(left)
        resolved_right = os.path.realpath(right)
        if attempts is not None:
            attempts.append((resolved_left, resolved_right))
        if path_key(resolved_left) == path_key(resolved_right):
            return True
    return False


def same_entry(parent, name, other, deny_symlink=False):
    # The filesystem is asked because only it knows whether it folds case:
    # `posixpath.normcase` is the identity on POSIX, and a platform literal
    # would make a tab
    # named `Extension` indistinguishable from the extension's reserved name on
    # a
    # case-sensitive filesystem.
    # `deny_symlink` asks whether the entry IS the one named, not whether two
    # paths reach
    # the same inode. It applies only when the spellings differ: a link reached
    # under its
    # own name resolves to that entry, or to a different parent that `under`
    # refuses first.
    # `test_path_safety`'s
    # `test_same_entry_answers_the_equal_spelling_before_the_symlink_check`
    # pins this order.
    if name == other:
        return True
    left, right = os.path.join(parent, name), os.path.join(parent, other)
    if deny_symlink and os.path.islink(left):
        return False
    try:
        return os.path.samefile(left, right)
    except OSError:
        # A spelling the parent holds no entry for names no entry here,
        # which is the answer every filesystem gives for a missing name.
        return False


def redacted(value, secret):
    # Substring replacement: the secret reaches the line inside derived names
    # and resolved paths.
    if not secret:
        return value
    return value.replace(secret, secret[:8] + '…')


def log_path_refusal(kind, root, parts, attempts, secret=''):
    # `secret` is shortened to the prefix the stream connect line already
    # prints as
    # token[:8]; that residual is by design (alert 125 dismissed, issue 890).
    safe_parts = tuple(
        redacted(log_safe(part), secret) for part in parts)
    safe_attempts = tuple(
        (redacted(log_safe(left), secret),
         redacted(log_safe(right), secret))
        for left, right in attempts)
    print(
        f'[PATH-REFUSAL] kind={kind} '
        f'root={redacted(log_safe(root), secret)!r} '
        f'parts={safe_parts!r} attempts={safe_attempts!r}',
        flush=True)


def under(root, *parts, secret=''):
    # Unlike `unsafe_component`, a shape check, this checks the built result: a
    # symlink
    # inside the root pointing out of it is made of harmless components. The
    # resolved
    # path is returned so the checked object is the one used. Raises
    # ValueError, which
    # routes answer 400.
    attempts = []
    for _attempt in range(2):
        resolved_root = os.path.realpath(root)
        candidate = os.path.realpath(
            os.path.join(resolved_root, *(str(part) for part in parts)))
        attempts.append((resolved_root, candidate))
        if _path_within(resolved_root, candidate):
            # The resolved path, not the normalized key: the key exists to
            # compare spellings, and the caller needs the filesystem's answer.
            return pathlib.Path(candidate)
    log_path_refusal('containment', root, parts, attempts, secret=secret)
    raise ValueError(f'path escapes its root: {parts!r}')


def bad_token(token):
    # No dot, so a token cannot collide with `<token>.json`; no underscore,
    # because per-tab
    # paths are `<token>_<tab>` and token `victim_x` would name the same file
    # as token
    # `victim` with tab `x`. Tokens are UUIDs, which contain neither.
    return (not token or unsafe_component(token)
            or '.' in token or '_' in token)


def derived_component(value):
    if unsafe_component(value):
        raise ValueError('unsafe derived path component')
    return value
