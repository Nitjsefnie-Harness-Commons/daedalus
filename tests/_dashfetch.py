"""The refusal door the dashboard suites' `globalThis.fetch` fakes share."""

__all__ = ['DOOR']


# A refusal is a record plus a 599 RESPONSE, not a throw: the module's own
# error path runs
# and the child survives to write `UNPLANNED`, which is what puts the record in
# front of
# the assertion. `unplanned == []` claims nothing was invented. The 599 is
# re-spelled here
# so `_dashshell.py`'s `UNPLANNED_STATUS` can change without this following.
DOOR = r"""
const UNPLANNED = [];

// `api.js` reads `statusText` only on the objectUrl path and `error` off
// the body on the rest, so both spellings name the refusal to the caller.
// The header bag is keyed: a module reaching for a name this transport
// does not model fails by name rather than reading `application/json`
// off it, which is the response-side half of "fail on what you do not
// model" and the half `tests/_dashshell.py` follows.
function refuse(target) {
  UNPLANNED.push(String(target));
  return {
    ok: false, status: 599, statusText: 'unplanned request',
    headers: { get: (name) => {
      if (String(name).toLowerCase() !== 'content-type') {
        throw new Error('response header not modelled: ' + String(name));
      }
      return 'application/json';
    } },
    json: async () => ({ error: 'unplanned request' }),
    text: async () => 'unplanned request',
    blob: async () => ({}),
  };
}
"""
