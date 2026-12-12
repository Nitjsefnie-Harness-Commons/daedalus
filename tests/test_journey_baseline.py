#!/usr/bin/env python3
"""The fixed background is measured once and subtracted from each journey's raw
count; a negative residual refuses."""
import contextlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _journey_contract  # noqa: E402
from _journey_contract import (  # noqa: E402
    ROOT,
    counter_facts,
    planting,
)


def _profile_counter(counters, journey_main, bridge_main, request=2_000,
                     imported=3_000, served=5_000, startup=None):
    # Every name, `startup-only` included, answers rows as the real leaf
    # does. `startup` defaults to half the bridge-only main thread: that
    # child runs the same interpreter without a bridge, so it cannot cost
    # more (measured: 1,028,521,011 against 1,176,058,614 instructions).
    startup = bridge_main // 2 if startup is None else startup

    def answering(name, root, workdir):
        del root, workdir
        if name == counters.STARTUP_NAME:
            return {'rows': _journey_contract.bridge_profile(main=startup),
                    'unread': None}, None
        return {'rows': _journey_contract.bridge_profile(
            main=bridge_main if name == counters.BRIDGE_NAME else journey_main,
            request=request, imported=imported, served=served),
            'unread': None}, None
    return answering


def _measured(counters, answering, childed=True):
    with planting(counters,
                  shapes=lambda names, root, rounds: (
                      {name: ['s'] for name in names}, None),
                  COUNTERS=('valgrind-callgrind',),
                  COUNTERS_BY_NAME={
                      'valgrind-callgrind': (answering, childed)}):
        report = counters.measure(root=ROOT, rounds=1, found=counter_facts())
    return report, report['counters']['valgrind-callgrind']


def test_the_baseline_is_read_through_each_journeys_own_exclusions(tmp):
    """One bridge-only profile reads to a different baseline per journey
    exclusion list."""
    del tmp
    counters = _journey_contract.counters()
    report, row = _measured(
        counters, _profile_counter(counters, 1_000_000, 90_000))
    assert row['bridge_only'] == {'command-round-trip': 92_000,
                                  'dashboard-fanout': 92_000,
                                  'mcp-exec': 97_000,
                                  'screenshot': 97_000,
                                  'segment-relay': 97_000,
                                  'cdp-result': 97_000,
                                  'net-capture': 97_000}, row
    assert row['startup_only'] == 45_000, row
    # 107,000 is mcp-exec's kept total; the bridge-only 97,000 comes off it
    # once. The startup-only child is inside that baseline, so it is not
    # subtracted again.
    assert row['journeys']['mcp-exec']['raw'] == [1_007_000], row
    assert row['journeys']['mcp-exec']['net'] == [910_000], row
    # The baseline is not a journey, so neither recorded map names it.
    assert 'bridge-only' not in report['shas'], report['shas']
    assert 'bridge-only' not in report['excluded_threads']


def test_a_baselines_refusal_is_not_swallowed_by_the_next_journey(tmp):
    """One journey's baseline refusal is the counter's and a later journey's
    `None` must not erase it."""
    del tmp
    counters = _journey_contract.counters()
    policy = _journey_contract.threads()
    names = _journey_contract.journeys().NAMES
    # `served` left at zero omits the server-loop thread.
    bridge = {'rows': _journey_contract.bridge_profile(
        main=30_000, imported=3_000), 'unread': None}

    def answering(name, root, workdir):
        del root, workdir
        if name == counters.STARTUP_NAME:
            return {'rows': _journey_contract.bridge_profile(main=7_000),
                    'unread': None}, None
        if name == counters.BRIDGE_NAME:
            return bridge, None
        return {'rows': _journey_contract.bridge_profile(
            main=100_000, request=2_000, imported=3_000, served=5_000),
            'unread': None}, None

    # One profile refuses one journey and answers another.
    refusing = names[0]
    kept, why = counters.kept_for(bridge, refusing)
    assert kept is None and why is not None, (kept, why)
    answering_name = next(name for name in names
                          if policy.SERVE not in policy.excluded_for(name))
    _kept, why = counters.kept_for(bridge, answering_name)
    assert why is None, why

    _report, row = _measured(counters, answering)
    # A partial set of counts is not reported beside the refusal.
    assert row.keys() == {'available', 'why'}, row
    assert row['available'] is False, row
    assert refusing in row['why'] and policy.SERVE in row['why'], row


def test_a_journey_whose_own_work_is_under_the_bridge_refuses_and_says_so(tmp):
    """A negative residual refuses that journey alone, naming its numbers; the
    counter stays available."""
    del tmp
    counters = _journey_contract.counters()
    names = _journey_contract.journeys().NAMES
    # Measured on real profiles: `command-round-trip`'s harness child cost
    # 1,125,085,258 instructions and `bridge-only`'s 1,176,058,614, so the
    # residual came out negative.
    tiny = names[0]

    def answering(name, root, workdir):
        del root, workdir
        if name == counters.STARTUP_NAME:
            return {'rows': _journey_contract.bridge_profile(main=7_000),
                    'unread': None}, None
        if name == counters.BRIDGE_NAME:
            main, request = 100_000, 1_000
        elif name == tiny:
            main, request = 1_000, 0
        else:
            main, request = 200_000, 1_000
        return {'rows': _journey_contract.bridge_profile(
            main=main, request=request, imported=3_000, served=3_000),
            'unread': None}, None

    _report, row = _measured(counters, answering)
    assert row['available'] is True, row
    assert row['refused'].keys() == {tiny}, row['refused']
    assert tiny not in row['journeys'], row['journeys']
    assert sorted(row['journeys']) == sorted(
        name for name in names if name != tiny), row['journeys']
    assert all(value is not None
               for value in row['journeys'].values()), row['journeys']
    why = row['refused'][tiny]
    assert tiny in why, why
    # The kept total, the bridge total and the residual; startup-only is
    # inside the baseline and is not named.
    for number in ('1000', '101000', '-100000'):
        assert number in why, (number, why)
    assert 'startup-only' not in why, why


def test_a_counter_that_cannot_count_a_child_subtracts_neither_baseline(tmp):
    """A counter that cannot see the bridge child has no bridge-only total to
    subtract."""
    del tmp
    counters = _journey_contract.counters()
    _report, row = _measured(
        counters, _profile_counter(counters, 1_000_000, 90_000),
        childed=False)
    assert row['startup_only'] is None, row
    assert row['bridge_only'] is None, row
    assert row['journeys']['mcp-exec']['net'] == [1_007_000], row


def test_bridge_only_spawns_the_bridge_and_is_not_a_journey(tmp):
    """The baseline bridge starts as a journey's does, and no journey set
    contains it."""
    del tmp
    journeys = _journey_contract.journeys()
    entered = []

    @contextlib.contextmanager
    def bridge(_directory, env=None, await_mcp=False):
        entered.append((env, await_mcp))
        yield 'http://127.0.0.1:1', None

    with planting(journeys._util, bridge=bridge):
        rendering = journeys.bridge_only_rendering()
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            assert journeys.main(['--journey', journeys.BRIDGE_ONLY,
                                  '--root', str(ROOT)]) == 0
    assert rendering == {'journey': 'bridge-only'}, rendering
    assert entered == [({'DAEDALUS_TOKEN': journeys.BRIDGE_TOKEN,
                         'DAEDALUS_TOKEN_OVERRIDE': ''}, True)] * 2, entered
    assert journeys.RECORD_MARKER not in printed.getvalue(), printed.getvalue()
    assert journeys.BRIDGE_ONLY not in journeys.JOURNEYS
    assert journeys.BRIDGE_ONLY not in journeys.NAMES
    gate = _journey_contract.policy()
    document = gate.load(_journey_contract.ARTIFACT)
    names = gate.journey_names()
    assert gate.unrecorded(document, names) == [], (
        'a journey the artefact records nothing about is reported by every '
        f'check, and the artefact records nothing about this one: {names}')
    assert gate.stale(document, names) == [], names


def test_the_startup_baseline_is_read_through_the_same_reader(tmp):
    """`startup-only` goes through the real leaf, so its row is a number.

    Only the launcher is planted. `journey_budget` catches no `TypeError`, so a
    raw mapping where a count belongs would abort `measure`.
    """
    del tmp
    counters = _journey_contract.counters()
    asked = []

    def answering(argv):
        directory = Path(next(part for part in argv if part.startswith(
            '--callgrind-out-file=')).split('=', 1)[1]).parent
        name = argv[argv.index('--journey') + 1]
        asked.append(name)
        # Every role is present, since excluding an absent role is a
        # refusal; only the main thread's total differs.
        profile = _journey_contract.bridge_profile(
            main={counters.STARTUP_NAME: 7_000,
                  counters.BRIDGE_NAME: 30_000}.get(name, 100_000),
            request=2_000, imported=3_000, served=5_000)
        # The classifier reads the process before the symbol, so the bridge
        # threads need their own command line.
        for slot, row in enumerate(profile):
            _journey_contract.callgrind_profile(
                str(directory), name, slot, row['thread'], row['ir'],
                sorted(row['names']), pid=row['pid'], cmd=row['cmd'])
        return 0, '', ''

    with _journey_contract.boundary_set(), planting(
            counters,
            shapes=lambda names, root, rounds: (
                {name: ['s'] for name in names}, None),
            shutil=SimpleNamespace(
                which=lambda _program: '/usr/bin/valgrind'),
            _run=answering, COUNTERS=('valgrind-callgrind',),
            COUNTERS_BY_NAME={'valgrind-callgrind': (
                counters._callgrind, True)}):
        report = counters.measure(root=ROOT, rounds=1, found=counter_facts())
    row = report['counters']['valgrind-callgrind']
    assert row['available'] is True, row
    assert asked[:2] == [counters.STARTUP_NAME, counters.BRIDGE_NAME], asked
    # 7,000 on the main thread plus 10,000 on the three beside it:
    # `startup-only` excludes no role.
    assert row['startup_only'] == 17_000, row
    assert row['bridge_only']['mcp-exec'] == 37_000, row
    # The bridge-only 37,000 already contains the 17,000 interpreter start.
    assert row['journeys']['mcp-exec']['net'] == [70_000], row


def _measured_file(path, medians, nets=None, shas=None, toolchain=None,
                   selected=None, exclusions=None, planted=None):
    # `nets` gives the pool's per-round `net` lists; the other arguments
    # change the identity or plant a row verbatim.
    report = _journey_contract.fixture_report()
    rows = report['counters']['valgrind-callgrind']['journeys']
    for name, row in rows.items():
        if planted and name in planted:
            continue
        count = medians.get(name, 950)
        row.update({'min': count, 'max': count, 'median': count,
                    'spread': 0, 'raw': [count]})
        if nets and name in nets:
            row['net'] = list(nets[name])
    rows.update(planted or {})
    if selected:
        report['selected_counter'] = selected
    report['shas'].update(shas or {})
    report['toolchain'].update(toolchain or {})
    report['excluded_threads'].update(exclusions or {})
    Path(path).write_text(json.dumps(report), encoding='utf-8')
    return path


def _rebaseline(artifact, measurements, draws):
    argv = ['rebaseline', '--artifact', str(artifact)]
    for source in measurements:
        argv += ['--measurements', str(source)]
    for source in draws:
        argv += ['--draws', str(source)]
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = _journey_contract.policy().main(argv)
    return code, out.getvalue(), err.getvalue()


def test_a_rebaseline_records_the_median_of_files_and_the_span_of_draws(tmp):
    """The recorded count is the median of the files' medians; a `--draws` pool
    re-binds a journey it names to the span of its draws."""
    policy = _journey_contract.policy()
    first, second = _journey_contract.journeys().NAMES[:2]
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(_journey_contract.recorded_document(
        tolerances={second: 25.0})))

    counts = [Path(tmp) / f'counts-{index}.json' for index in (1, 2, 3)]
    for source, count in zip(counts, (900, 1000, 1100)):
        _measured_file(source, {first: count})
    draws = [Path(tmp) / f'draws-{index}.json' for index in (1, 2)]
    for source, net in zip(draws, ([100, 110], [120])):
        _measured_file(source, {}, nets={first: net})

    code, out, err = _rebaseline(artifact, counts, draws)
    assert code == 0, err
    assert f'derived the tolerance for {first}: 20.0' in out, out
    written = policy.load(artifact)
    assert written['journeys'][first] == 1000, written['journeys']
    assert written['journeys'][second] == 950, written['journeys']
    # (120 - 100) / 100 over the pool, in percent; `second` is not in the pool.
    assert written['tolerances'] == {first: 20.0, second: 25.0}, (
        written.get('tolerances'))
    assert written['tolerance_pct'] == 10, written['tolerance_pct']

    # The refusals must leave the success arm's bytes.
    before = artifact.read_bytes()
    splits = (
        (lambda source: _measured_file(
            source, {first: 900}, shas={first: ['b' * 64]}),
         'files whose rounds saw different renderings', 'did not agree'),
        (lambda source: _measured_file(
            source, {first: 900},
            toolchain={'python': '3.12.0 (other) [GCC 1.0]'}),
         'files measured on two toolchains', 'different toolchains'))
    for index, (build, why, said) in enumerate(splits):
        off = Path(tmp) / f'split-{index}.json'
        build(off)
        code, _out, err = _rebaseline(artifact, [counts[0], off], draws)
        assert code != 0, f'{why} recorded anyway: {err}'
        assert said in err, err
        assert artifact.read_bytes() == before, (
            'a refused re-baseline wrote the artefact anyway')


def test_files_that_disagree_on_identity_are_refused_before_any_write(tmp):
    """Files that disagree on counter or exclusion map are refused: their
    median measures nothing."""
    policy = _journey_contract.policy()
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(_journey_contract.recorded_document()))
    before = artifact.read_bytes()
    agreeing = Path(tmp) / 'agreeing.json'
    _measured_file(agreeing, {})
    refusals = (
        (lambda source: _measured_file(
            source, {}, selected='perf-instructions'), 'counter'),
        (lambda source: _measured_file(
            source, {}, exclusions={'mcp-exec': ['uvicorn-serve']}),
         'excluded'))
    for index, (build, said) in enumerate(refusals):
        other = Path(tmp) / f'identity-off-{index}.json'
        build(other)
        code, _out, err = _rebaseline(artifact, [agreeing, other], [])
        assert code != 0, err
        assert said in err, err
        assert artifact.read_bytes() == before, (
            'a refused re-baseline wrote the artefact anyway')


def test_a_pool_of_another_counter_or_a_nonpositive_floor_is_refused(tmp):
    policy = _journey_contract.policy()
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(_journey_contract.recorded_document()))
    before = artifact.read_bytes()
    counts = Path(tmp) / 'counts.json'
    _measured_file(counts, {})
    refusals = (
        (lambda source: _measured_file(
            source, {}, selected='perf-instructions'), 'draws file'),
        (lambda source: _measured_file(
            source, {}, nets={'mcp-exec': [0, 100]}), 'mcp-exec'))
    for index, (build, said) in enumerate(refusals):
        off = Path(tmp) / f'pool-off-{index}.json'
        build(off)
        code, _out, err = _rebaseline(artifact, [counts], [off])
        assert code != 0, err
        assert said in err, err
        assert artifact.read_bytes() == before, (
            'a refused re-baseline wrote the artefact anyway')


def test_a_median_across_two_files_lands_on_the_count_it_reaches(tmp):
    """Two equal files record an int although `statistics.median` returns a
    float; a half-instruction median refuses."""
    policy = _journey_contract.policy()
    first = _journey_contract.journeys().NAMES[0]
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(_journey_contract.recorded_document()))
    counts = [Path(tmp) / f'counts-{index}.json' for index in (1, 2)]
    for source in counts:
        _measured_file(source, {first: 950})

    code, _out, err = _rebaseline(artifact, counts, [])
    assert code == 0, err
    written = policy.load(artifact)
    assert written['journeys'][first] == 950, written['journeys']
    assert isinstance(written['journeys'][first], int), written['journeys']

    straddling = Path(tmp) / 'counts-3.json'
    _measured_file(straddling, {first: 951})
    after_success = artifact.read_bytes()

    code, _out, err = _rebaseline(artifact, [counts[0], straddling], [])
    assert code != 0, err
    assert 'nonnegative integer' in err, err
    assert artifact.read_bytes() == after_success, (
        'a refused re-baseline wrote the artefact anyway')


def test_the_pool_reads_the_row_the_residual_builder_wrote(tmp):
    # Pool files come from the builder itself; `bridge` is nonzero so `raw` and
    # `net` differ.
    residual = _journey_contract.residual()
    policy = _journey_contract.policy()
    first = _journey_contract.journeys().NAMES[0]
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(_journey_contract.recorded_document()))
    counts = Path(tmp) / 'counts.json'
    _measured_file(counts, {})
    built = [residual.row(first, raw, 10) for raw in ([110, 120], [130])]
    assert [why for _row, why in built] == [None, None], built
    nets = [row['net'] for row, _why in built]
    assert nets == [[100, 110], [120]], built
    draws = [Path(tmp) / 'draws-1.json', Path(tmp) / 'draws-2.json']
    for source, (row, _why) in zip(draws, built):
        _measured_file(source, {}, planted={first: row})

    code, _out, err = _rebaseline(artifact, [counts], draws)
    assert code == 0, err
    written = policy.load(artifact)
    # (120 - 100) / 100 over the builder's `net` lists.
    assert written['tolerances'][first] == 20.0, written.get('tolerances')


def test_a_pool_file_must_match_the_measurements_quantity_identity(tmp):
    # The render sha is not required: a pool spans heads by design.
    policy = _journey_contract.policy()
    first, second, third = _journey_contract.journeys().NAMES[:3]
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(_journey_contract.recorded_document(
        tolerances={first: 25.0, third: 25.0})))
    counts = Path(tmp) / 'counts.json'
    _measured_file(counts, {})
    draws = Path(tmp) / 'draws.json'
    _measured_file(draws, {}, nets={first: [100, 140]})

    code, out, err = _rebaseline(artifact, [counts], [draws])
    assert code == 0, err
    before = artifact.read_bytes()
    assert f'derived the tolerance for {first}: 40.0' in out, out
    written = policy.load(artifact)
    assert written['tolerances'][first] == 40.0, written.get('tolerances')
    assert written['tolerances'][third] == 25.0, written.get('tolerances')

    splits = (
        (lambda source: _measured_file(
            source, {}, toolchain={'python': '3.12.0 (other) [GCC 1.0]'}),
         'toolchain'),
        (lambda source: _measured_file(
            source, {}, exclusions={'mcp-exec': ['uvicorn-serve']}),
         'exclusion'))
    for index, (build, said) in enumerate(splits):
        other = Path(tmp) / f'pool-identity-off-{index}.json'
        build(other)
        code, _out, err = _rebaseline(artifact, [counts], [other])
        assert code != 0, err
        assert said in err, err
        assert artifact.read_bytes() == before, (
            'a refused re-baseline wrote the artefact anyway')

    no_draws = Path(tmp) / 'draws-empty.json'
    _measured_file(no_draws, {})
    code, out, err = _rebaseline(artifact, [counts], [no_draws])
    assert code == 0, err
    assert 'derived no bound' in out, out

    # A pool narrower than tolerance_pct writes no entry, whether the journey
    # had none or had one the carried block would otherwise shield.
    narrow = Path(tmp) / 'draws-narrow.json'
    _measured_file(narrow, {}, nets={second: [100, 101],
                                     third: [100, 101]})
    code, out, err = _rebaseline(artifact, [counts], [narrow])
    assert code == 0, err
    assert 'derived the tolerance' not in out, out
    written = policy.load(artifact)
    # The journey the pool does not name keeps its bound.
    assert written['tolerances'] == {first: 40.0}, written['tolerances']
    # The narrow run stripped `third`, so the refusal must leave its bytes.
    before = artifact.read_bytes()

    broken = Path(tmp) / 'draws-broken.json'
    broken.write_text(json.dumps(
        {'rounds': 1, 'shape_failure': 'the segment-relay journey '
         'printed no record'}), encoding='utf-8')
    code, _out, err = _rebaseline(artifact, [counts], [broken])
    assert code == 1, err
    assert 'the segment-relay journey printed no record' in err, err
    assert artifact.read_bytes() == before, (
        'a refused re-baseline wrote the artefact anyway')

    lists_artifact = Path(tmp) / 'journey-budget-lists.json'
    lists_artifact.write_bytes(
        policy.render(_journey_contract.recorded_document()))
    more = Path(tmp) / 'counts-more.json'
    _measured_file(more, {})
    pool = Path(tmp) / 'draws-more.json'
    _measured_file(pool, {}, nets={first: [200, 260]})
    with contextlib.redirect_stdout(io.StringIO()):
        assert policy.journey_rebaseline.run(
            [str(more)], str(lists_artifact), draws=[str(pool)]) == 0
    written = policy.load(lists_artifact)
    assert written['tolerances'][first] == 30.0, written.get('tolerances')
