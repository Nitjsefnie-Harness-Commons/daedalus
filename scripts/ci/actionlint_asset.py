#!/usr/bin/env python3
"""How the pinned actionlint asset is fetched, and how long to wait."""
import http.client
import ssl
import time
import urllib.error
import urllib.request


# The installer sets all three on import; importing it back would be a cycle.
RELEASE = ''
ACTIONLINT_VERSION = ''
MAX_TRANSFER = 0

# One socket operation, not the transfer: a dribbling mirror could hold the
# step indefinitely, so the installer's size bound is the real one.
DOWNLOAD_TIMEOUT = 30
# A failed connect or read is the network, not a wrong asset (the installer's
# digest check covers that). Verdicts (size refusal, digest mismatch) are never
# retried; `_worth_asking_again` decides the rest. An attempt costs one timeout
# per address of each host in the redirect chain; the job's `timeout-minutes`
# is the ceiling above this.
DOWNLOAD_ATTEMPTS = 3
# A body cut short mid-transfer raises IncompleteRead, an HTTPException, not
# an OSError.
TRANSIENT_ERRORS = (OSError, http.client.HTTPException)
# Back-to-back retries finished within ~0.004 s, before a 503 could clear,
# against a Retry-After the server had already sent. Neither number is
# measured. The cap bounds the server-set header, not this module's own wait
# (2 s then 4 s never reaches it); two gaps at 10 s are 20 s of the tightest
# job's 1200 s `timeout-minutes`.
RETRY_BACKOFF_SECONDS = 2
RETRY_BACKOFF_CAP_SECONDS = 10


def _worth_asking_again(why):
    # A certificate failure arrives wrapped on the h.request() path and bare on
    # getresponse() and read(), hence the getattr fallback.
    # HTTPError is handled first: unwrapping it would rebind `why` to a string
    # and decline nothing, so a 404 would be retried.
    if isinstance(why, urllib.error.HTTPError):
        return why.code >= 500
    unwrapped = getattr(why, 'reason', why)
    return not isinstance(unwrapped, ssl.SSLCertVerificationError)


def _retry_after_seconds(why):
    # Retry-After is delay-seconds or an HTTP-date; only seconds are used, a
    # date falls back to the backoff. Narrowing to `str` is what lets the parse
    # catch ValueError alone: int() on a string raises nothing else.
    headers = getattr(why, 'headers', None)
    told = headers.get('Retry-After') if headers is not None else None
    if not isinstance(told, str):
        return None
    try:
        seconds = int(told)
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _pause_seconds(attempt, why):
    # The longer of the backoff and Retry-After: the server knows when it will
    # answer, but a shorter ask must not bring the retry forward. The cap
    # applies last.
    window = RETRY_BACKOFF_SECONDS * 2 ** attempt
    told = _retry_after_seconds(why)
    if told is not None:
        window = max(window, told)
    return min(window, RETRY_BACKOFF_CAP_SECONDS)


def fetch(name):
    # The last failure propagates unchanged, so the traceback still names
    # `fetch` and `urlopen`.
    url = f'{RELEASE}/v{ACTIONLINT_VERSION}/{name}'
    limit = MAX_TRANSFER
    for attempt in range(DOWNLOAD_ATTEMPTS):
        try:
            with urllib.request.urlopen(
                    url, timeout=DOWNLOAD_TIMEOUT) as source:
                payload = source.read(limit + 1)
        except TRANSIENT_ERRORS as why:
            if (attempt + 1 == DOWNLOAD_ATTEMPTS
                    or not _worth_asking_again(why)):
                raise
            time.sleep(_pause_seconds(attempt, why))
            continue
        if len(payload) > limit:
            raise SystemExit(f'{url} served more than {limit} bytes')
        return payload
