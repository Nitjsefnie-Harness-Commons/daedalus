"""How several measurements become one recording."""
import statistics


def agreed_counter(reports):
    # Counts in different counters are different quantities.
    selected = [report.get('selected_counter') for report in reports]
    if len(set(selected)) != 1:
        raise ValueError(
            'the files do not agree which counter they measured under: '
            f'{sorted(set(selected), key=str)}')
    return selected[0]


def agreed_sha(reports, name):
    # Rounds, or files, that saw different renderings measured different
    # journeys, so no count or median over them is recordable.
    seen = sorted({sha for report in reports
                   for sha in (report.get('shas') or {}).get(name) or ()})
    if len(seen) != 1:
        raise ValueError(
            f'the rounds did not agree what {name} rendered, so no sha can '
            f'be recorded for it: {seen}')
    return seen[0]


def agreed_toolchain(reports):
    seen = []
    for report in reports:
        identity = report.get('toolchain') or {}
        if identity not in seen:
            seen.append(identity)
    if len(seen) != 1:
        raise ValueError(
            'the files were measured on different toolchains, and a count '
            f'recorded across them compares against nothing: {seen}')
    return seen[0]


def agreed_exclusions(reports):
    exclusions = reports[0].get('excluded_threads') or {}
    if any((report.get('excluded_threads') or {}) != exclusions
           for report in reports[1:]):
        raise ValueError(
            'the files do not agree which threads each journey excluded, '
            'so no count is recorded from them together')
    return exclusions


def recorded_median(measured):
    # An even file count averages the middle two into a float, but the schema
    # records an integer. A non-integral median stays a float and the
    # schema's validator refuses it.
    value = statistics.median(measured)
    return int(value) if value == int(value) else value


def carried_tolerances(recorded, counted, draws=(), counter=None,
                       toolchain=None, exclusions=None):
    # Absent stays absent, so an artefact without per-journey tolerances still
    # round-trips. `counted` is the journeys with a count, not the whole set: a
    # tolerance kept beside a `--drop` null is refused by
    # `_validated_tolerances`. A `--draws` pool governs every journey it
    # names; the carried block covers only the rest.
    own = recorded.get('tolerances')
    named = pool_named(draws, counter)
    carried = None if own is None else {name: value for name, value
                                        in own.items()
                                        if name in counted
                                        and name not in named}
    for name, value in sorted(derived_tolerances(
            draws, counter, counted, toolchain, exclusions,
            recorded.get('tolerance_pct') or 0.0).items()):
        if carried is None:
            carried = {}
        carried[name] = value
    return carried


def pool_named(draws, counter):
    # A row without a `net` list is a journey the pool could not separate.
    named = set()
    for report in draws:
        rows = ((report.get('counters') or {}).get(counter)
                or {}).get('journeys') or {}
        for name, row in rows.items():
            if row.get('net'):
                named.add(name)
    return named


def derived_tolerances(draws, counter, counted, toolchain, exclusions,
                       default):
    # The bound is (max - min) / min over every round's `net` count in the
    # pool. An entry exists only where the spread strictly exceeds `default`
    # (tolerance_pct): the default is a floor, and a sub-default band over an
    # unseen tail is the next false failure. Each pool file must match the
    # measurements' counter, toolchain and exclusion map. The render sha is
    # not checked: a tolerance pool spans heads by design, and requiring
    # agreement would empty it.
    pool = {}
    for report in draws:
        selected = report.get('selected_counter')
        if selected != counter:
            raise ValueError(
                'a draws file selected '
                f'{selected or "no counter"} while the budget is '
                f'denominated in {counter}, so its counts are a different '
                'quantity')
        if (report.get('toolchain') or {}) != (toolchain or {}):
            raise ValueError(
                'a draws file was measured on a different toolchain, and a '
                'span from it would re-bind a journey to a quantity its '
                'recorded counts are not denominated in')
        if (report.get('excluded_threads') or {}) != (exclusions or {}):
            raise ValueError(
                'a draws file counted under a different exclusion map, so '
                'its counts are a different quantity')
        rows = ((report.get('counters') or {}).get(counter)
                or {}).get('journeys') or {}
        for name, row in rows.items():
            pool.setdefault(name, []).extend(row.get('net') or ())
    derived = {}
    for name, values in sorted(pool.items()):
        if not values or name not in counted:
            continue
        low = min(values)
        if low <= 0:
            raise ValueError(
                f'the draws for {name} reach {low}, and a span from a '
                'nonpositive floor is not a bound any run can be held to')
        span = round((max(values) - low) / low * 100, 6)
        if span > default:
            derived[name] = span
    return derived
