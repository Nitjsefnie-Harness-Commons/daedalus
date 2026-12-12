"""Which of a profiler's threads are background work no journey did."""
import re
import sys

# Callgrind records no thread name (CPython 3.13 gives every OS thread the
# comm `python3`; `--separate-threads=yes` only numbers the files), so a
# thread is classified by the process it ran in, read from the out-file's
# `cmd:`, and only then by symbols. What cannot be read is a refusal naming
# the thread, never a silent inclusion.

SUMMARY = re.compile(r'^summary:\s+(\d+)\s*$', re.M)
PID = re.compile(r'^pid:\s+(\d+)\s*$', re.M)
THREAD = re.compile(r'^thread:\s+(\d+)\s*$', re.M)
CMD = re.compile(r'^cmd:\s*(.*)$', re.M)
# Both `fn=` and `cfn=` declarations count: the same thread declares the
# front end's import one way in one run and the other way in the next. A bare
# `(id)` repeats an earlier name and is not matched.
FN = re.compile(r'^(?:fn|cfn)=\(\d+\)[ \t]+(\S.*?)[ \t]*$', re.M)
# Callgrind writes a clone of a symbol as the symbol followed by `'N`.
CLONE = re.compile(r"'\d+$")

# Floor for the SHAPE of a profile only: a thread under it never entered the
# interpreter. It decides no role and is not recorded.
REQUEST_FROM = 1_000

# A journey child is `python3 tests/_journeys.py --journey <name>`; its
# out-files carry that line verbatim.
JOURNEY_PROCESS = '_journeys.py'

IMPORT = 'front-end-import'
# Every background thread of the bridge that did not initialise the front end:
# the accept loop, the front end's event-loop tick and the per-connection
# request threads. Only the tick grows with journey length, so a journey whose
# own work is not the bridge's keeps this role out of its list.
# The string is recorded in `.github/journey-budget.json` (`excluded_threads`,
# `thread_bands`); renaming it refuses that artefact until it is re-recorded.
SERVE = 'uvicorn-serve'
REQUEST = 'request'
MAIN = 'main'
ROLES = (IMPORT, SERVE, REQUEST, MAIN)


def signatures_for(python=None):
    # `python` is a recorded toolchain string like `3.15.1 (main, ...)`. 3.15
    # enters an extension at `PyModExport_<leaf>` and never runs the
    # `PyInit_<leaf>` it still exports (measured under callgrind), so the
    # table follows the measurement's toolchain, not the running interpreter.
    version = (python or sys.version.split()[0]).split()[0]
    prefix = ('PyModExport_' if [int(part) for part in
                                 version.split('.')[:2]] >= [3, 15]
              else 'PyInit_')
    return {IMPORT: [prefix + '_pydantic_core']}


MODULE_INIT_SIGNATURE = tuple(signatures_for()[IMPORT])

# Recorded in the artefact, so a run that read a profile by different symbols
# compares nothing. MAIN is read from a thread's position; REQUEST and SERVE
# are what no signature claims.
SIGNATURES = {IMPORT: sorted(MODULE_INIT_SIGNATURE)}


def _carries(names, signature):
    # Every member, not one: a thread that touched a member once is not the
    # thread the signature describes.
    seen = {CLONE.sub('', name) for name in names}
    return all(member in seen for member in signature)


def is_own_process(cmd):
    return JOURNEY_PROCESS in cmd


def read(directory, prefix):
    rows = []
    for path in sorted(directory.glob(prefix + '.*')):
        text = path.read_text(encoding='utf-8', errors='replace')
        found = SUMMARY.search(text)
        if not found:
            # Callgrind attributes every cost line to the nearest named
            # declaration, so a summary-less file with none is the empty
            # profile of a process that cost nothing. One with a declaration
            # is a torn write; skipping it would drop its instructions from
            # every total unnamed.
            if FN.search(text):
                return rows, (
                    f'{path.name} carries a named fn=/cfn= declaration but '
                    'no summary: line, so this profile is not one this '
                    'gate can read')
            continue
        thread = THREAD.search(text)
        pid = PID.search(text)
        cmd = CMD.search(text)
        # All three or none. A `thread:` that reads as absent must not fall
        # back to 1: 1 is MAIN, and MAIN is never excluded, so a defaulted
        # thread is a thread this gate would keep without ever having said so.
        if pid is None or cmd is None or thread is None:
            missing = ('pid' if pid is None else
                       'cmd' if cmd is None else 'thread')
            return rows, (
                f'{path.name} carries a summary but no {missing}: line, so '
                'this profile is not one this gate can read')
        rows.append({'pid': int(pid.group(1)),
                     'thread': int(thread.group(1)),
                     'ir': int(found.group(1)),
                     'cmd': cmd.group(1).strip(),
                     'names': frozenset(FN.findall(text))})
    return rows, None


def role_of(row):
    # The process decides; symbols only split the background set. A thread of
    # the journey's own process is `main` (thread 1) or `request` whatever it
    # ran and however big it got, so no exclusion list can reach a journey's
    # own work (the artefact validator refuses `main` and `request` by name).
    # A background thread carrying the import signature is the one-off
    # bootstrap; no symbol separates the bridge's other populations (accept
    # loop, tick, request threads): the handler path is pure Python, and
    # `socket/recv.c` and `socket/send.c` appear on the tick and import
    # threads too. Candidates found by widening the search were unresolved PLT
    # stubs, which differ between runs.
    # Limit: a subprocess a journey spawned has no `_journeys.py` in its cmd,
    # so it is classified background and dropped silently. No journey spawns
    # one today (they reach outside only through `_util.bridge()`), and an
    # unrecognised process is not refused because the `ldconfig` grandchild is
    # in every real profile.
    if is_own_process(row['cmd']):
        return MAIN if row['thread'] == 1 else REQUEST
    if _carries(row['names'], MODULE_INIT_SIGNATURE):
        return IMPORT
    return SERVE


def classify(rows):
    # The shape check runs before any role is read, so a profile this gate was
    # not written for is refused whatever its symbols say.
    roles = {}
    for row in rows:
        if row['ir'] < REQUEST_FROM:
            return {}, (f'thread {row["thread"]} of pid {row["pid"]} ran '
                        f'{row["ir"]} instructions, which is below the '
                        f'{REQUEST_FROM} a thread that entered the '
                        'interpreter starts at, so this profile is not the '
                        'shape the journey budget reads')
        roles[(row['pid'], row['thread'])] = role_of(row)
    return roles, None


def kept_for(measurement, journey):
    # Baseline and journey sides both go through `total_for`. A failure is a
    # sentence because there is no returncode to report.
    if isinstance(measurement, dict):
        kept, _excluded, why = total_for(
            measurement['rows'], journey, measurement['unread'])
        return kept, why
    return measurement, None


def excluded_for(journey):
    return EXCLUDED.get(journey, ())


def _expected(roles):
    # `main` and `request` have no signature; indexing the table with them
    # would raise KeyError where the gate wants a sentence.
    return ', '.join(
        f'{role}: {SIGNATURES[role]}' if role in SIGNATURES
        else f'{role}: read from the thread itself, never from a symbol'
        for role in roles)


def total_for(rows, journey, unread=None):
    if unread is not None:
        return None, excluded_for(journey), unread
    excluded = excluded_for(journey)
    roles, failure = classify(rows)
    if failure is not None:
        return None, (), failure
    present = set(roles.values())
    missing = [role for role in excluded if role not in present]
    # The exclusion is part of what the count means: a profile without the
    # thread is a profile this gate has not read.
    if missing:
        return None, excluded, (
            f'the {journey} journey excludes {missing} and no thread in this '
            f'profile carries the signature for one ({_expected(missing)}), '
            'so the count would be measuring something this journey never '
            'ran')
    kept = 0
    for row in rows:
        if roles[(row['pid'], row['thread'])] not in excluded:
            kept += row['ir']
    return kept, excluded, None


# Every journey excludes the bridge's one-off MCP bootstrap import: it is a
# thread of another process, so no journey's own work is behind it, and five
# rounds of identical code measured it within 0.118% of itself.
# `command-round-trip` and `dashboard-fanout` also exclude `serve`: they
# exercise the bridge's HTTP surface and none of the front end's event loop.
# `mcp-exec` calls that loop, so its idle tick stays in as the named residual.
EXCLUDED = {
    'command-round-trip': (IMPORT, SERVE),
    'dashboard-fanout': (IMPORT, SERVE),
    'mcp-exec': (IMPORT,),
    'screenshot': (IMPORT,),
    'segment-relay': (IMPORT,),
    'cdp-result': (IMPORT,),
    # The bridge's per-connection request work IS the per-byte handling of the
    # capture this journey measures, so it keeps `serve` and drops only the
    # import. The event-loop tick rides along as a named residual. Baseline
    # and journey children pay the same startup, so the subtraction cancels it
    # and leaves no wall-clock term.
    'net-capture': (IMPORT,),
}
