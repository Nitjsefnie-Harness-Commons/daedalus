#!/usr/bin/env python3
"""Whether one `gh` answer is a rate-limit refusal, and when to resume."""


import re
import time
from datetime import datetime


class RateLimited(RuntimeError):
    # A sibling of `QueryError`, never a subclass: an `except QueryError` that
    # caught it would turn a known wait back into a failure.

    def __init__(self, message, resume_at=None):
        super().__init__(message)
        self.resume_at = resume_at


def _resume_at(headers, now):
    retry = headers.get('retry-after')
    if retry and retry.lstrip('-').isdigit():
        return now + int(retry)
    reset = headers.get('x-ratelimit-reset')
    if reset and reset.lstrip('-').isdigit():
        return float(reset)
    return None


# GitHub spells one report several ways (`RATE_LIMITED`, `RATE_LIMIT`,
# `graphql_rate_limit`, an English message), so this matches the two words. The
# start is bounded by a non-alphanumeric so a word merely ending in them does
# not match.
RATE_LIMIT = re.compile(r'(?:^|[^a-z0-9])rate[^a-z0-9]*limit')


def _names_a_rate_limit(text):
    if not text:
        return False
    return RATE_LIMIT.search(str(text).lower()) is not None


# The only statuses whose bodies the text carrier reads: under any other a body
# naming a limit does so by accident. 200 is included because a throttled
# GraphQL query is answered 200.
REFUSAL_STATUSES = frozenset({200, 403, 429})


def _header_evidence(status, headers, now):
    # `Retry-After` is evidence alone. A reset counts beside a spent counter (a
    # 200 that `gh` exits 1 over) or on a 403 or 429. A reset alone or a spent
    # counter with no moment gives a wait nothing to wake at.
    if headers.get('retry-after'):
        return True, _resume_at(headers, now)
    resume = _resume_at(headers, now)
    if resume is None:
        return False, None
    spent = str(headers.get('x-ratelimit-remaining', '')).strip() == '0'
    return (True, resume) if spent or status in (403, 429) \
        else (False, None)


def _graphql_refusal(payload):
    # A throttled GraphQL query succeeds at the transport, so the evidence is
    # an entry's `type` or `code` and its `rateLimit` extension. A malformed
    # `errors[]` is stepped over: a body is data of unknown shape.
    errors = payload.get('errors') if isinstance(payload, dict) else None
    for error in errors or []:
        if not isinstance(error, dict):
            continue
        if not any(_names_a_rate_limit(error.get(field))
                   for field in ('type', 'code')):
            continue
        extensions = error.get('extensions') or {}
        rate = extensions.get('rateLimit') or {}
        now = time.time()
        reset = rate.get('resetAt') or extensions.get('resetAt')
        if reset:
            try:
                # Redundant since pyproject's 3.11 floor: `fromisoformat` reads
                # a trailing Z from 3.11.
                iso = str(reset).replace('Z', '+00:00')
                stamp = datetime.fromisoformat(iso)
                return True, stamp.timestamp()
            except ValueError:
                pass
        retry = rate.get('retryAfter') or extensions.get('retryAfter')
        if isinstance(retry, (int, float)):
            return True, now + retry
        return True, None
    return False, None


def delivered(code, payload):
    # The rule's "stdout was non-empty" term is absent on purpose:
    # `gh_client.graphql` has already returned or raised on an empty stdout.
    return code == 0 and isinstance(payload, dict) \
        and payload.get('data') is not None


def exhausted(status, headers, body, complained='', payload=None, ok=False):
    # `errors[]` is read even on a delivered answer: a rate limit nested under
    # `repository` nulls part of it and leaves `data` non-null. The resume
    # instant comes from whichever carrier reported one. `ok` (from
    # `delivered`) decides which carriers are asked: on a delivered answer only
    # `errors[]`, whose `type` and `code` the server writes. The header, body
    # text and complaint can mention a limit by accident, and a successful 200
    # with a `gh` warning naming one would otherwise pause a minute, and the
    # last request before the window closes (`X-Ratelimit-Remaining: 0`) would
    # be discarded.
    now = time.time()
    entry = _graphql_refusal(payload)
    if ok:
        return entry
    found = [_header_evidence(status, headers, now),
             entry,
             (_names_a_rate_limit(body) if status in REFUSAL_STATUSES
              else False, None),
             (_names_a_rate_limit(complained), None)]
    if not any(refused for refused, _ in found):
        return False, None
    return True, next((at for _, at in found if at is not None), None)


def bare_complaint(complained):
    # With no response there is no status or header block, so the complaint is
    # the only carrier and cannot name an instant: the pause falls back to the
    # plain minute.
    if _names_a_rate_limit(complained):
        return RateLimited(complained.strip()[:200], None)
    return None


def refusal_text(status, body, complained):
    return f'HTTP {status}: {(body.strip() or complained.strip())[:200]}'
