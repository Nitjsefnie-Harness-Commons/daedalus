#!/usr/bin/env python3
"""Which `gh` answers are a rate-limit refusal, and when to resume."""
import contextlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _fake_gh  # noqa: E402
import _util  # noqa: E402
from _watcher_fixtures import RUNS_QUERY  # noqa: E402
from _watcher_fixtures import runs_page  # noqa: E402

ROOT = _util.ROOT
SKILL = ROOT / '.claude' / 'skills' / 'changing-daedalus'

# Every control drives the real `gh_client.graphql` against the fake `gh`: a
# direct classifier call stays green if the client stops asking it. A pause
# needs an answer that did not deliver plus rate-limit evidence, or an
# `errors[]` `type`/`code` (server-written labels a caller cannot put its own
# data into, unlike a header, body or stderr). Each carrier is driven both
# ways, pause and near miss.

# Exact values, not bands: a band passes on a reader returning half the number.
FROZEN = 1000.0
# The reset a `rateLimit` extension reports, as body string and as epoch,
# spelled out so the module's parser is not checked against itself.
STAMP = '2026-09-20T11:00:00Z'
STAMP_EPOCH = 1789902000.0


class _Held:
    # Only `time` exists, because `gh_rate_limit` reads only that: a missing
    # `sleep` is a loud AttributeError, not a real wait.

    def __init__(self, moment):
        self.moment = moment

    def time(self):
        return self.moment


@contextlib.contextmanager
def _clock(moment=FROZEN):
    # Patched on the module the client already imported (`from gh_rate_limit
    # import exhausted`): a fresh load would be an object the client never
    # reads. `setattr` because the module is executed from a path.
    mod = sys.modules['gh_rate_limit']
    real = mod.time
    setattr(mod, 'time', _Held(moment))
    try:
        yield mod
    finally:
        setattr(mod, 'time', real)


def _client():
    return _util.load(SKILL / 'gh_client.py', 'gh_client_rate_limit_contract')


def _answered(client, tmp, answer, moment=FROZEN):
    # Classes are read off the passed client: `_util.load` executes the file
    # per call, so a second load's `QueryError` is a different class.
    fake = _fake_gh.FakeGh(tmp, {RUNS_QUERY: answer})
    with fake.activate(), _clock(moment):
        try:
            return client.graphql(client.RUNS_QUERY), None, None
        except client.RateLimited as refusal:
            return None, refusal, None
        except client.QueryError as failure:
            return None, None, failure


def _paused(client, tmp, answer):
    data, refusal, failure = _answered(client, tmp, answer)
    if refusal is None:
        raise AssertionError(
            f'no pause: data={data!r} failure={failure!r}')
    return refusal


def _the_data(client, tmp, answer):
    data, refusal, failure = _answered(client, tmp, answer)
    if data is None:
        raise AssertionError(
            f'nothing delivered: refusal={refusal!r} failure={failure!r}')
    return data


def _undelivered(client, tmp, answer):
    data, refusal, failure = _answered(client, tmp, answer)
    if failure is None:
        raise AssertionError(
            f'no failure: data={data!r} refusal={refusal!r}')
    return failure


def test_an_empty_answer_whose_complaint_names_a_limit_is_a_pause(tmp):
    # No status and no header block: the complaint is the only carrier and it
    # names no instant, so `resume_at` is None (the waiter's plain minute).
    client = _client()
    refusal = _paused(client, tmp, {
        'status': 200, 'stdout': '', 'exit': 1,
        'stderr': 'gh: API rate limit exceeded for user 1\n'})
    assert refusal.resume_at is None, refusal.resume_at
    assert str(refusal) == 'gh: API rate limit exceeded for user 1', refusal


def test_an_empty_answer_whose_complaint_names_nothing_is_a_failure(tmp):
    # Near miss: a gh that cannot reach the API is a plain failure.
    client = _client()
    failure = _undelivered(client, tmp, {
        'status': 200, 'stdout': '', 'exit': 1,
        'stderr': 'gh: could not resolve host\n'})
    assert str(failure) == 'gh: could not resolve host', failure


def test_a_complaint_naming_a_limit_pauses_an_answer_that_did_not_deliver(
        tmp):
    # A throttled GraphQL query is answered 200 with complete data while gh
    # exits 1 over a message naming the limit: the evidence is read before
    # the exit code.
    client = _client()
    refusal = _paused(client, tmp, {
        'status': 200, 'exit': 1, 'headers': {}, 'stderr': (
            'gh: API rate limit exceeded for user 1\n'),
        'body': runs_page([])})
    assert refusal.resume_at is None, refusal.resume_at
    assert 'HTTP 200' in str(refusal), refusal


def test_an_undelivered_answer_carrying_no_evidence_is_a_failure(tmp):
    # No carrier names a limit, so "did not deliver" alone is a failure.
    client = _client()
    failure = _undelivered(client, tmp, {
        'status': 500, 'exit': 1, 'headers': {}, 'stderr': '',
        'body': {'message': 'server error'}})
    assert 'server error' in str(failure), failure


def test_a_retry_after_header_is_the_instant_the_refusal_carries(tmp):
    # `Retry-After` counts down: the instant is the clock plus the number.
    # Driven on a 200, where only the header's short-circuit can make a pause.
    client = _client()
    refusal = _paused(client, tmp, {
        'status': 200, 'exit': 1, 'headers': {'Retry-After': '7'},
        'stderr': '', 'body': {'message': 'forbidden'}})
    assert refusal.resume_at == FROZEN + 7, refusal.resume_at


def test_a_retry_after_the_reader_cannot_count_falls_to_the_reset(tmp):
    # `Retry-After` may be an HTTP-date, which this reader cannot turn into a
    # moment: it is ignored and the reset beside it is read. Alone it is still
    # a report with no instant; an unreadable reset alone is a failure.
    client = _client()
    dated = 'Wed, 21 Oct 2026 07:28:00 GMT'
    refusal = _paused(client, tmp, {
        'status': 200, 'exit': 1, 'stderr': '',
        'headers': {'Retry-After': dated, 'x-ratelimit-reset': '1900'},
        'body': {'message': 'forbidden'}})
    assert refusal.resume_at == 1900.0, refusal.resume_at
    alone = _paused(client, tmp, {
        'status': 200, 'exit': 1, 'stderr': '',
        'headers': {'Retry-After': dated},
        'body': {'message': 'forbidden'}})
    assert alone.resume_at is None, alone.resume_at
    _undelivered(client, tmp, {
        'status': 200, 'exit': 1, 'stderr': '',
        'headers': {'x-ratelimit-reset': dated},
        'body': {'message': 'forbidden'}})


def test_a_reset_on_its_own_is_not_evidence(tmp):
    # A reset says when the limit lifts, not that it applied: a 200 with exit
    # 1 and only a reset is a failure.
    client = _client()
    _undelivered(client, tmp, {
        'status': 200, 'exit': 1, 'headers': {'x-ratelimit-reset': '1900'},
        'stderr': '',
        'body': {'errors': [{'message': 'could not resolve'}]}})


def test_a_spent_counter_with_no_reset_carries_no_instant_to_wait_for(tmp):
    # A spent counter with no reset names no instant: a failure.
    client = _client()
    _undelivered(client, tmp, {
        'status': 200, 'exit': 1, 'headers': {'x-ratelimit-remaining': '0'},
        'stderr': '', 'body': {'errors': [{'message': 'nope'}]}})


def test_a_spent_counter_beside_a_reset_is_a_pause_at_that_reset(tmp):
    # Neither header is evidence alone; together they are the report, and the
    # instant is the absolute reset epoch, not the clock plus a count.
    client = _client()
    refusal = _paused(client, tmp, {
        'status': 200, 'exit': 1, 'stderr': '',
        'headers': {'x-ratelimit-remaining': '0',
                    'x-ratelimit-reset': '1900'},
        'body': {'errors': [{'message': 'could not resolve'}]}})
    assert refusal.resume_at == 1900.0, refusal.resume_at


def test_a_reset_on_a_403_or_a_429_is_a_pause_and_a_400_is_a_failure(tmp):
    # Under a status that already refused, a reset needs no spent counter; a
    # 400 is not a refusal status.
    client = _client()
    for status in (403, 429):
        refusal = _paused(client, tmp, {
            'status': status, 'exit': 1, 'stderr': '',
            'headers': {'x-ratelimit-reset': '1900'},
            'body': {'message': 'try later'}})
        assert refusal.resume_at == 1900.0, (status, refusal.resume_at)
    _undelivered(client, tmp, {
        'status': 400, 'exit': 1, 'stderr': '',
        'headers': {'x-ratelimit-reset': '1900'},
        'body': {'message': 'try later'}})


def test_the_body_is_a_carrier_on_a_refusal_status_and_on_nothing_else(
        tmp):
    # A throttled query is answered 200, so the body is read on 200 as well as
    # 403 and 429. A 400 (a validation error quoting the field) is the near
    # miss.
    client = _client()
    body = 'API rate limit exceeded for user 1'
    for status in (200, 403, 429):
        refusal = _paused(client, tmp, {
            'status': status, 'exit': 1, 'headers': {}, 'stderr': '',
            'body': body})
        assert str(refusal) == f'HTTP {status}: {body}', (status, refusal)
    for status in (404, 400, 500):
        _undelivered(client, tmp, {
            'status': status, 'exit': 1, 'headers': {}, 'stderr': '',
            'body': body})


def test_the_statuses_a_body_is_read_on_are_exactly_three(tmp):
    # Pins the set, not three members: an added status (422) passes every
    # row above. `_client()` is loaded so the set read is the one the client
    # holds.
    del tmp
    _client()
    assert sys.modules['gh_rate_limit'].REFUSAL_STATUSES == frozenset(
        {200, 403, 429})


def test_a_delivered_200_carrying_a_limit_name_is_not_a_pause(tmp):
    # `rateLimit` is a real GraphQL extension, so a successful body can
    # contain the two words.
    client = _client()
    data = _the_data(client, tmp, {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': {'data': {'viewer': {'rateLimit': {'remaining': 4999}}}}})
    assert data == {'viewer': {'rateLimit': {'remaining': 4999}}}, data


def test_a_delivered_200_with_a_limit_mention_on_stderr_is_not_a_pause(
        tmp):
    # A delivered 200 with a stderr warning that mentions a limit is no
    # pause; the same stderr beside exit 1 is. Delivery is the difference.
    client = _client()
    data = _the_data(client, tmp, {
        'status': 200, 'exit': 0, 'headers': {}, 'body': runs_page([]),
        'stderr': 'gh: warning: rate limit remaining 12\n'})
    assert data == runs_page([])['data'], data


def test_the_last_good_request_is_not_discarded_for_its_own_reset(tmp):
    # The last good request before the window closes carries Remaining 0
    # and a reset beside valid data: discarding it would wait on a limit that
    # did not refuse it.
    client = _client()
    data = _the_data(client, tmp, {
        'status': 200, 'exit': 0, 'stderr': '', 'body': runs_page([]),
        'headers': {'x-ratelimit-remaining': '0',
                    'x-ratelimit-reset': '1900'}})
    assert data == runs_page([])['data'], data


def test_an_errors_entry_is_the_report_even_on_a_delivered_answer(tmp):
    # Read on a delivered answer: a throttler at a nested field nulls part of
    # `data`. The reset is driven in both places the extension carries it.
    client = _client()
    for extensions in ({'rateLimit': {'resetAt': STAMP}},
                       {'resetAt': STAMP}):
        refusal = _paused(client, tmp, {
            'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
            'body': {'data': {'repository': None},
                     'errors': [{'type': 'RATE_LIMITED',
                                 'extensions': extensions}]}})
        assert refusal.resume_at == STAMP_EPOCH, (
            extensions, refusal.resume_at)


def test_a_report_naming_a_retry_after_pauses_for_those_seconds(tmp):
    # `retryAfter` is a count added to the clock; both extension placements
    # are driven.
    client = _client()
    for extensions in ({'rateLimit': {'retryAfter': 45}},
                       {'retryAfter': 45}):
        refusal = _paused(client, tmp, {
            'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
            'body': {'data': {'repository': None},
                     'errors': [{'type': 'RATE_LIMITED',
                                 'extensions': extensions}]}})
        assert refusal.resume_at == FROZEN + 45, (
            extensions, refusal.resume_at)


def test_a_reset_it_cannot_read_is_skipped_for_the_one_beside_it(tmp):
    # A `resetAt` that is not a timestamp is stepped over for the retry
    # beside it, not raised as `ValueError`.
    client = _client()
    refusal = _paused(client, tmp, {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': {'data': {'repository': None},
                 'errors': [{'type': 'RATE_LIMITED', 'extensions': {
                     'rateLimit': {'resetAt': 'not-a-timestamp',
                                   'retryAfter': 45}}}]}})
    assert refusal.resume_at == FROZEN + 45, refusal.resume_at


def test_a_report_naming_no_instant_is_a_pause_with_no_instant(tmp):
    # The captured shape is a `type` alone: a pause with no instant. A
    # string `retryAfter` is not assumed to be a number.
    client = _client()
    refusal = _paused(client, tmp, {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': {'data': {'repository': None},
                 'errors': [{'type': 'RATE_LIMIT'}]}})
    assert refusal.resume_at is None, refusal.resume_at
    counted = _paused(client, tmp, {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': {'data': {'repository': None},
                 'errors': [{'type': 'RATE_LIMIT',
                             'extensions': {'retryAfter': '45'}}]}})
    assert counted.resume_at is None, counted.resume_at


def test_every_spelling_of_the_report_is_read_and_a_lookalike_is_not(tmp):
    # The match is on the two words, not a list of strings. Driven on a 500,
    # where the entry's `code` is the only witness. Near misses: a different
    # report, a word ending in the two, letters between, reversed order.
    client = _client()
    for label in ('RATE_LIMITED', 'RATE_LIMIT', 'graphql_rate_limit'):
        refusal = _paused(client, tmp, {
            'status': 500, 'exit': 1, 'headers': {}, 'stderr': '',
            'body': {'data': None, 'errors': [{'code': label}]}})
        assert refusal.resume_at is None, (label, refusal.resume_at)
    for label in ('NOT_FOUND', 'SUBRATELIMITED', 'RATEWINDOWLIMIT',
                  'limit_reached'):
        _undelivered(client, tmp, {
            'status': 500, 'exit': 1, 'headers': {}, 'stderr': '',
            'body': {'data': None, 'errors': [{'code': label}]}})


def test_an_errors_entry_that_is_not_an_object_is_stepped_over(tmp):
    # An `errors[]` entry that is not an object is stepped over, even a
    # string spelling the two words; only `type` and `code` are read.
    client = _client()
    data = _the_data(client, tmp, {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': {'data': {'repository': None},
                 'errors': ['API rate limit exceeded']}})
    assert data == {'repository': None}, data


def test_an_errors_message_is_not_the_report_the_labels_carry(tmp):
    # `message` is free text (a validation error can quote the two words),
    # unlike the server-written `type` and `code`.
    client = _client()
    data = _the_data(client, tmp, {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': {'data': {'repository': None},
                 'errors': [{'type': 'NOT_FOUND',
                             'message': 'API rate limit exceeded'}]}})
    assert data == {'repository': None}, data


def test_the_instant_is_taken_from_the_first_carrier_that_carries_one(tmp):
    # The first carrier with an instant wins; a carrier with none is stepped
    # over, not taken as null.
    client = _client()
    first = _paused(client, tmp, {
        'status': 403, 'exit': 1, 'stderr': '',
        'headers': {'Retry-After': '7'},
        'body': {'data': {'repository': None},
                 'errors': [{'type': 'RATE_LIMITED',
                             'extensions': {'resetAt': STAMP}}]}})
    assert first.resume_at == FROZEN + 7, first.resume_at
    second = _paused(client, tmp, {
        'status': 200, 'exit': 1, 'headers': {}, 'stderr': '',
        'body': {'data': {'repository': None},
                 'errors': [{'type': 'RATE_LIMITED',
                             'extensions': {'resetAt': STAMP}}]}})
    assert second.resume_at == STAMP_EPOCH, second.resume_at
