"""Depth bound and duplicate-carrier record for JSON bodies; binds no bridge
configuration."""
from daedalus_cli import ambiguous_request_carrier


def json_nests_deeper_than(raw, limit):
    # Counts bytes so a hostile body is never decoded and the answer does not
    # depend on
    # the interpreter's recursion limit. Openers, including those inside
    # strings, bound
    # the depth from above, so a total at or below the limit skips the exact
    # scan.
    # Only ASCII structure counts: a UTF-8 continuation byte is never ASCII.
    # Excess closers
    # are left to json.loads to reject.
    if raw.count(b'{') + raw.count(b'[') <= limit:
        return False
    return _opens_past_limit(raw, limit)


def _opens_past_limit(raw, limit):
    depth = 0
    in_string = False
    escaped = False
    for byte in raw:
        if in_string:
            if escaped:
                escaped = False
            elif byte == 0x5C:      # backslash
                escaped = True
            elif byte == 0x22:      # quote
                in_string = False
        elif byte == 0x22:
            in_string = True
        elif byte in (0x7B, 0x5B):  # { [
            depth += 1
            if depth > limit:
                return True
        elif byte in (0x7D, 0x5D):  # } ]
            depth -= 1
    return False


class JSONObject(dict):
    # Duplicate keys collapse in a dict, so equality includes
    # duplicate_carrier: two
    # bodies with the same items differ when one named an authority carrier
    # twice.
    # dict defines its own __ne__, so it is overridden too; __eq__ may return
    # NotImplemented
    # (truthy), so __ne__ checks for it.

    def __init__(self, pairs):
        super().__init__(pairs)
        self.duplicate_carrier = ambiguous_request_carrier(
            key for key, _value in pairs)

    def __eq__(self, other):
        if isinstance(other, JSONObject):
            return (super().__eq__(other)
                    and self.duplicate_carrier == other.duplicate_carrier)
        return super().__eq__(other)

    def __ne__(self, other):
        equal = self.__eq__(other)
        if equal is NotImplemented:
            return equal
        return not equal
