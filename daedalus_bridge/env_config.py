"""Environment-free constants and parsers shared by both front ends."""
import math
import os


# The stdlib bridge caps reads exactly; ASGI stops after the chunk that
# reaches this threshold.
REFUSED_BODY_DRAIN = 65536

# config.py exits without DAEDALUS_DIR and the journey harness does not set it,
# so the shipped default lives here, which reads no environment until a parser
# is called.
CMD_TTL_DEFAULT = 90


def debug_timing():
    # segment_store and exec_timing snapshot this at import.
    return os.environ.get('DAEDALUS_DEBUG_TIMING') == '1'


def env_int(name, default, minimum, maximum=None):
    # Startup stops with a message naming the variable, not an import-time
    # ValueError traceback.
    raw = os.environ.get(name, str(default))
    requirement = (
        f'an integer from {minimum} to {maximum}' if maximum is not None
        else 'a non-negative integer')
    try:
        value = int(raw)
    except ValueError:
        raise SystemExit(
            f'{name} must be {requirement}; got {raw!r}') from None
    # A negative body size would make every Content-Length exceed the maximum
    # and refuse every request.
    if value < minimum or (maximum is not None and value > maximum):
        raise SystemExit(f'{name} must be {requirement}; got {raw!r}')
    return value


def env_positive_float(name, default):
    raw = os.environ.get(name, str(default))
    try:
        value = float(raw)
    except ValueError:
        raise SystemExit(
            f'{name} must be a finite positive number; got {raw!r}') from None
    if not math.isfinite(value) or value <= 0:
        raise SystemExit(
            f'{name} must be a finite positive number; got {raw!r}')
    return value
