"""The bound a fixed-unit-of-work Node child starts with, and its failure."""
# A site that launches through `tests/_noderun.py` takes that module's
# CHILD_DEADLINE_S. A site that does not composes its own bound from the
# slowest sample in its own table times this multiple, measured with the
# machine busy.

SITE_HANG_MULTIPLE = 5


class NodeBoundExceeded(AssertionError):
    # An AssertionError so it reads as the test failure it is. A bare
    # `subprocess.TimeoutExpired` names a figure nobody can re-derive and
    # carries the child's output as bytes even when the launch asked for text.
    # `context` names the site when the child is a diagnostic, not `node`.

    def __init__(self, command, deadline_s, stdout, stderr, context=""):
        self.command = command
        self.deadline_s = deadline_s
        self.stdout = stdout
        self.stderr = stderr
        # A source handed to `node -e` is arbitrarily long.
        child = ' '.join(str(part)[:60] for part in command or ())
        super().__init__(
            f'a harness child did not finish within {deadline_s}s and was '
            f'killed; this bound is a hang detector, not a health margin, '
            f'so nothing correct reaches it{context}.\n'
            f'  child: {child}\n'
            f'  deadline: {deadline_s}s\n'
            f'  stdout: {stdout[:2000]!r}\n'
            f'  stderr: {stderr[:2000]!r}')


def _as_text(stream):
    # A `windows-latest` leg hands a `str` where a Linux leg hands `bytes` for
    # the same launch.
    if stream is None:
        return ''
    return (stream if isinstance(stream, str)
            else stream.decode('utf-8', 'replace'))


def node_bound_expiry(why, deadline_s, context=""):
    return NodeBoundExceeded(
        getattr(why, 'cmd', None), deadline_s,
        _as_text(getattr(why, 'stdout', None)),
        _as_text(getattr(why, 'stderr', None)), context)
