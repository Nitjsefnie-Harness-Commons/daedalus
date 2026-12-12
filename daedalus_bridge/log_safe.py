"""Render untrusted values for diagnostics; imports no repository module, so
every entry point can use it."""


def log_safe(value):
    # json.loads accepts lone surrogates and surrogateescape yields
    # U+DC80..U+DCFF;
    # a strict stdout encode of either raises UnicodeEncodeError and kills the
    # thread.
    # str() and a str subclass's encode()/decode() can raise or misbehave, so
    # every
    # step is guarded; `except Exception` lets KeyboardInterrupt and SystemExit
    # through.
    try:
        rendered = (str(value).encode('utf-8', 'backslashreplace')
                    .decode('utf-8'))
    except Exception:
        return '<unprintable value>'
    # Exact type: a str subclass could carry a hostile __format__.
    if type(rendered) is not str:  # pylint: disable=unidiomatic-typecheck
        return '<unprintable value>'
    return rendered
