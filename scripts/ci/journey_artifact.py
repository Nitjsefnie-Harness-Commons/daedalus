"""The committed journey budget as a document: what it may hold and how it is
written."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import journey_counters  # noqa: E402  pylint: disable=wrong-import-position
import journey_threads  # noqa: E402  pylint: disable=wrong-import-position

# `counter` may only name a candidate the counters module gates on; a merely
# reported counter (the syscall secondary signal) is refused by name.
COUNTERS = journey_counters.GATE_CANDIDATES
SCHEMA_VERSION = 1
ROOT = Path(__file__).resolve().parents[2]
ARTIFACT = ROOT / '.github' / 'journey-budget.json'

# `thread_bands` is read by nothing and no re-baseline writes it; it stays in
# the schema only so a document recorded before roles came from what a thread
# executed still loads.
# `tolerances` overrides `tolerance_pct` per journey: journeys differ by
# orders of magnitude, so one number cannot suit both ends.
FIELDS = ('schema_version', 'counter', 'tolerance_pct', 'tolerances',
          'toolchain', 'excluded_threads', 'thread_bands',
          'thread_signatures', 'shas', 'journeys')

# A sha says what a journey rendered, not what it cost, so it is comparable
# across machines and toolchains.
SHA_HEX = 64


def _validated(value):
    if not isinstance(value, dict):
        raise ValueError('the journey budget must be an object')
    unknown = sorted(set(value) - set(FIELDS))
    if unknown:
        raise ValueError(f'unknown field: {unknown[0]}')
    if value.get('schema_version') != SCHEMA_VERSION:
        raise ValueError(
            f'unsupported schema_version: {value.get("schema_version")}')
    counter = value.get('counter')
    if counter is not None and counter not in COUNTERS:
        raise ValueError(f'unknown counter: {counter}')
    tolerance = value.get('tolerance_pct')
    if tolerance is not None and not _is_a_tolerance(tolerance):
        raise ValueError('tolerance_pct must be a nonnegative number: '
                         f'{tolerance}')
    toolchain = value.get('toolchain')
    if toolchain is not None and not isinstance(toolchain, dict):
        raise ValueError('toolchain must be an object')
    for field, seen in (toolchain or {}).items():
        if field not in journey_counters.TOOLCHAIN_FIELDS:
            raise ValueError(f'unknown toolchain field: {field}')
        # A blank identity compares unequal to every measured value, so a moved
        # toolchain would read as a match.
        if seen is not None and (not isinstance(seen, str)
                                 or not seen.strip()):
            raise ValueError('a toolchain identity is a non-empty string or '
                             f'null: {field}')
    journeys = value.get('journeys')
    if not isinstance(journeys, dict):
        raise ValueError('journeys must be an object')
    _validated_tolerances(value.get('tolerances'), journeys)
    _validated_exclusions(value.get('excluded_threads'), journeys)
    _validated_bands(value.get('thread_bands'))
    _validated_signatures(value.get('thread_signatures'))
    _validated_shas(value.get('shas'), journeys)
    for name, recorded in journeys.items():
        if recorded is None:
            continue
        if not isinstance(recorded, int) or isinstance(recorded, bool) \
                or recorded < 0:
            raise ValueError(
                f'a recorded count must be a nonnegative integer: {name}')
    return value


def _is_a_tolerance(value):
    # `bool` is an `int`: `true` would be a one percent tolerance.
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and value >= 0)


def _validated_tolerances(value, journeys):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('tolerances must be an object')
    for name, tolerance in value.items():
        if name not in journeys:
            raise ValueError(
                f'tolerances names a journey with no count: {name}')
        # `budget_of` answers None before reaching the tolerance, so a bound
        # beside an unheld journey looks like a rule and enforces nothing.
        if journeys[name] is None:
            raise ValueError(
                'a tolerance for a journey the budget does not hold decides '
                f'nothing: {name}')
        if not _is_a_tolerance(tolerance):
            raise ValueError('a journey tolerance must be a nonnegative '
                             f'number: {name} = {tolerance!r}')
    return value


def _validated_exclusions(value, journeys):
    # Absent is reported, not refused: until the first recording there is
    # nothing to compare. A run whose roles differ from the recorded ones
    # compares nothing, since the count is a different quantity.
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('excluded_threads must be an object')
    for name, roles in value.items():
        # Checked against the document's journeys, so a rename cannot leave a
        # stale map behind.
        if name not in journeys:
            raise ValueError(
                f'excluded_threads names a journey with no count: {name}')
        if not isinstance(roles, list) or not roles:
            raise ValueError(
                f'excluded_threads names no thread for {name}, which would '
                'say the count carries every thread the profile had')
        if len(set(roles)) != len(roles):
            raise ValueError(f'excluded_threads repeats a role: {name}')
        for role in roles:
            # `main` and `request` are the journey's own work: excluding either
            # drops it silently, because the process-first split makes them the
            # one pair a list cannot reach.
            if role in (journey_threads.MAIN, journey_threads.REQUEST):
                raise ValueError(
                    'a journey may not exclude its own work: '
                    f'{role} for {name}')
            if role not in journey_threads.ROLES:
                raise ValueError(
                    f'unknown excluded thread role: {role} for {name}')
    return value


def _validated_bands(value):
    # Decides nothing; the shape is still checked so a half-written artefact
    # is refused, not re-rendered.
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('thread_bands must be an object')
    for role, threshold in value.items():
        if role == journey_threads.MAIN:
            # `main` is read from position, which no instruction count can
            # decide.
            raise ValueError(
                'a thread band cannot be a role read from position: '
                f'{role}')
        if role not in journey_threads.ROLES:
            raise ValueError(f'unknown thread band: {role}')
        if not isinstance(threshold, int) or isinstance(threshold, bool) \
                or threshold <= 0:
            raise ValueError(
                f'a thread band must be a positive integer: {role} = '
                f'{threshold}')
    return value


def _validated_signatures(value):
    # Guards the table that puts a thread in a role, so a run reading symbols
    # differently does not compare counts taken under another classifier.
    # Absent is reported, not refused.
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('thread_signatures must be an object')
    for role, names in value.items():
        if role not in journey_threads.SIGNATURES:
            raise ValueError(f'unknown thread signature: {role}')
        if not isinstance(names, list) or not names:
            raise ValueError(
                f'thread_signatures names no symbol for {role}, so that '
                'thread carries a signature nothing can match')
        if len(set(names)) != len(names):
            raise ValueError(f'thread_signatures repeats a symbol: {role}')
        for name in names:
            if not isinstance(name, str) or not name.strip():
                raise ValueError(
                    f'a signature symbol is a non-empty string: {role} = '
                    f'{name!r}')
    return value


def _validated_shas(value, journeys):
    # A journey that renders differently is a different journey; without this
    # the only sha comparison is across rounds of one measurement.
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('shas must be an object')
    for name, seen in value.items():
        if name not in journeys:
            raise ValueError(f'shas names a journey with no count: {name}')
        if not isinstance(seen, str) or not seen.strip():
            raise ValueError(f'a recorded sha is a non-empty string: {name}')
        # Read as stored, not stripped, so a padded sha is a format refusal
        # rather than a reported change.
        if len(seen) != SHA_HEX or \
                any(character not in '0123456789abcdef'
                    for character in seen):
            raise ValueError(
                f'a recorded sha is {SHA_HEX} lowercase hex characters: '
                f'{name} = {seen!r}')
    return value


def load(path=ARTIFACT):
    target = Path(path)
    try:
        raw = target.read_bytes()
    except OSError as error:
        raise ValueError(
            f'cannot read the journey budget: {error}') from None
    try:
        value = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f'invalid journey budget JSON: {error}') from None
    return _validated(value)


def render(document):
    _validated(document)
    body = ',\n'.join(
        f'    {json.dumps(name)}: {json.dumps(document["journeys"][name])}'
        for name in sorted(document['journeys']))
    identity = recorded_toolchain(document) or {}
    toolchain = ',\n'.join(
        f'    {json.dumps(field)}: {json.dumps(identity.get(field))}'
        for field in journey_counters.TOOLCHAIN_FIELDS)
    # Absent stays absent, or every artefact recorded earlier would fail the
    # canonical-rendering control.
    blocks = ''
    for field in ('tolerances', 'excluded_threads', 'thread_bands',
                  'thread_signatures', 'shas'):
        if document.get(field) is None:
            continue
        rows = ',\n'.join(
            f'    {json.dumps(name)}: {json.dumps(document[field][name])}'
            for name in sorted(document[field]))
        blocks += (f'  {json.dumps(field)}: {{\n' + rows
                   + '\n  },\n')
    return ('{\n'
            f'  "schema_version": {document["schema_version"]},\n'
            f'  "counter": {json.dumps(document.get("counter"))},\n'
            f'  "tolerance_pct": {json.dumps(document.get("tolerance_pct"))},'
            '\n'
            '  "toolchain": {\n'
            f'{toolchain}\n'
            '  },\n'
            f'{blocks}'
            '  "journeys": {\n'
            f'{body}\n'
            '  }\n'
            '}\n').encode('utf-8')


def tolerance_of(document, name):
    # The one place the override and the default meet, shared by the gate and
    # the summary.
    own = (document.get('tolerances') or {}).get(name)
    if own is not None:
        return own
    return document.get('tolerance_pct') or 0.0


def budget_for(document, name, count):
    # Takes the count as an argument because the tighten asks about a count it
    # just measured.
    return count * (1 + tolerance_of(document, name) / 100.0)


def budget_of(document, name):
    recorded = document['journeys'].get(name)
    if recorded is None:
        return None
    return budget_for(document, name, recorded)


def recorded_toolchain(document):
    # All fields null is the state before the first baseline: reported, not
    # compared.
    recorded = document.get('toolchain') or {}
    return recorded if any(recorded.values()) else None


def sha_diff(recorded, measured):
    # Measured is one sha per round; rounds that disagree are refused here too.
    recorded = recorded or {}
    measured = measured or {}
    differs = {}
    for name in sorted(set(recorded) | set(measured)):
        seen = measured.get(name) or []
        agreed = _as_set(seen)
        was = _as_set(recorded.get(name))
        if agreed != was:
            differs[name] = (recorded.get(name), sorted(agreed))
    return differs


def _as_set(value):
    # The recorded side is one string and a measurement's own map a list.
    return set(value) if isinstance(value, list) else {value}


def map_diff(recorded, measured):
    # A key one side did not record differs too, so never-recorded refuses.
    recorded = recorded or {}
    measured = measured or {}
    return {key: (recorded.get(key), measured.get(key))
            for key in sorted(set(recorded) | set(measured))
            if recorded.get(key) != measured.get(key)}


def exclusion_diff(recorded, applied):
    # A different set of excluded threads is a different quantity: refuse.
    recorded = recorded or {}
    applied = applied or {}
    return {name: (recorded.get(name), sorted(applied.get(name) or ()))
            for name in sorted(set(recorded) | set(applied))
            if sorted(recorded.get(name) or ()) != sorted(
                applied.get(name) or ())}
