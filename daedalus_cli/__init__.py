"""Command-line client for a Daedalus browser bridge."""

from collections.abc import Iterable

# Tracks the EXTENSION's version, not this package's; the wire format is what
# is versioned. `scripts/check_versions.py` enforces that they agree.
__version__ = "0.28.0.1"

# The non-URL carrier for an HLS job capability. Not Authorization: a segment
# route never sees the bridge token, and its poster is page JavaScript in a
# hostile page's MAIN world.
SEGMENT_SIG_HEADER = 'X-Daedalus-Segment-Sig'

_REQUEST_FIELD_CARRIERS = {
    'token': 'token',
    'sig': 'sig',
    'job': 'job',
}
_REQUEST_HEADER_CARRIERS = {
    b'authorization': 'token',
    b'x-daedalus-segment-sig': 'sig',
    b'mcp-session-id': 'mcp-session-id',
    b'host': 'host',
    b'origin': 'origin',
}


def ambiguous_request_carrier(names: Iterable[str | bytes]) -> str | None:
    seen = set()
    for name in names:
        if isinstance(name, bytes):
            carrier = _REQUEST_HEADER_CARRIERS.get(name.lower())
        else:
            carrier = _REQUEST_FIELD_CARRIERS.get(name)
        if carrier is None:
            continue
        if carrier in seen:
            return carrier
        seen.add(carrier)
    return None
