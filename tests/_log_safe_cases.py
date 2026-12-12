"""Test-case table both log-safe implementations (`log_safe` and
`scripts/gen_gitignore.py`'s copy) must satisfy."""


def log_safe_cases():
    class BrokenStr(Exception):
        def __str__(self):
            raise RuntimeError('broken __str__')

    class EvilStr(str):
        # The invalid shape is the point: handing self back so the caller's
        # .encode() runs this subclass's code outside any guard.
        def __str__(self):  # pylint: disable=invalid-str-returned
            return self

        def encode(self, *args, **kwargs):
            raise RuntimeError('evil encode')

    class BadFormat:
        def __format__(self, _spec):
            raise RuntimeError('evil format')

    class HostileChain(str):
        def __str__(self):  # pylint: disable=invalid-str-returned
            return self

        def encode(self, *args, **kwargs):
            return self

        def decode(self, *args, **kwargs):
            return BadFormat()

    class EvilRepr:
        # The runner reports a subject's own exit code, so a SystemExit
        # carrying one reaches repr() on the report line.
        def __repr__(self):
            raise RuntimeError('evil repr')

    large = 'x' * 200000
    return (
        (b'\xff', repr(b'\xff')),
        (None, 'None'),
        (large, large),
        (10 ** 5000, '<unprintable value>'),  # past the 4300-digit str() limit
        ('\ud800', '\\ud800'),
        ('\udc80', '\\udc80'),
        ('\udcff', '\\udcff'),
        (BrokenStr('x'), '<unprintable value>'),
        (EvilStr('x'), '<unprintable value>'),
        (HostileChain('x'), '<unprintable value>'),
        (EvilRepr(), '<unprintable value>'),
    )
