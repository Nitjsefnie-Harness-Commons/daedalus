"""One journey's residual: its own work, net of the background it shares."""
import statistics


def row(name, raw_values, bridge):
    # The baseline is subtracted once and is the whole `bridge-only` child: it
    # already paid the startup child's cost, so subtracting `startup` too
    # removes it twice. Measured (CPython 3.13.14, valgrind 3.24.0) for
    # `command-round-trip`: startup-only 1,028,521,011, bridge-only
    # 1,624,572,928, raw 1,577,825,117; three operands give -1,075,268,822,
    # two give -46,747,811.
    # Raw and net are both reported, but only net is the budget: raw carries
    # the interpreter start and bridge every child pays, so a ratchet on it
    # would go red on a dependency bump.
    # A negative residual is a refusal, never a clamp: clamping to zero would
    # absorb the condition the subtraction exists to detect.
    net = [value - bridge for value in raw_values]
    if any(value < 0 for value in net):
        return None, (
            f'the {name} journey measured {raw_values} instructions net '
            f'{net}, against a bridge-only baseline of {bridge} read '
            f'through its own exclusion list, so its own work is smaller '
            'than the fixed background it shares and the run cannot '
            'separate them; that is reported rather than clamped to zero, '
            'because a clamp would absorb exactly this')
    return {'raw': raw_values,
            'net': net,
            'min': min(net) if net else None,
            'max': max(net) if net else None,
            'median': statistics.median(net) if net else None,
            'spread': max(net) - min(net) if net else None}, None
