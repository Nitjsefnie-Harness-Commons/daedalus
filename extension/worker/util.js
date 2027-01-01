/* exported _hasNativeToBase64, bytesToBase64, gmResponseLimit */
/* exported readBoundedBody, bridgeAuth, bridgeHeaders, _fetchTimings */
/* exported _recordTiming, _serializer, canonicalOrigin, storageEntryBytes */

// Native Uint8Array.prototype.toBase64 exists from Chrome 137 / Node 25. Never
// use TextDecoder('latin1') for the fallback: it is windows-1252 per WHATWG and
// corrupts bytes 0x80-0x9F.
const _hasNativeToBase64 = typeof Uint8Array.prototype.toBase64 === 'function';
function bytesToBase64(bytes) {
  if (_hasNativeToBase64) return bytes.toBase64();
  const parts = [];
  const CHUNK = 32768;
  for (let i = 0; i < bytes.length; i += CHUNK) {
    parts.push(String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK)));
  }
  return btoa(parts.join(''));
}

// GM.xmlhttpRequest response limit. The shim is injected into every matching
// page, so any site can invoke this relay and the worker would hold whatever
// size it names; an 8 MiB response measured 11,184,812 base64 characters on top
// of its 8,388,608 bytes. A per-request opt-in raises the default but is still
// bound by the ceiling, as the asking page may be untrusted.
const GM_FETCH_MAX_RESPONSE = 8 * 1024 * 1024;
const GM_FETCH_RESPONSE_CEILING = 64 * 1024 * 1024;

function gmResponseLimit(requested) {
  const asked = typeof requested === 'number' && Number.isFinite(requested)
    ? Math.floor(requested) : 0;
  if (asked <= 0) return GM_FETCH_MAX_RESPONSE;
  return Math.min(asked, GM_FETCH_RESPONSE_CEILING);
}

// Counts while streaming and abandons at the limit: resp.text() or
// arrayBuffer() only know the size after the worker holds every byte.
async function readBoundedBody(resp, limit) {
  if (!resp.body) return new Uint8Array(0);
  const reader = resp.body.getReader();
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > limit) {
      // Cancelling terminates the fetch, so the response stops arriving.
      try { await reader.cancel(); } catch { /* the read is over regardless */ }
      const tooLarge = new Error(
        `response exceeded the ${limit}-byte relay limit`);
      tooLarge.gmTooLarge = true;
      throw tooLarge;
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(size);
  let at = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, at);
    at += chunk.byteLength;
  }
  return bytes;
}

// The bridge settles credentials before reading a body, so the token must ride
// in a header too: a body-only token is refused unread.
function bridgeAuth(token, browserId) {
  return {
    'Authorization': 'Bearer ' + token,
    ...(browserId && { 'X-Daedalus-Browser': browserId }),
  };
}

function bridgeHeaders(token, browserId) {
  return {
    'Content-Type': 'application/json', ...bridgeAuth(token, browserId),
  };
}

const _fetchTimings = [];
const _FETCH_TIMINGS_MAX = 500;
function _recordTiming(entry) {
  _fetchTimings.push(entry);
  if (_fetchTimings.length > _FETCH_TIMINGS_MAX) _fetchTimings.shift();
}

// The SSE parser dispatches commands without awaiting, so unserialised
// read-modify-write handlers would read one snapshot and drop a write.
function _serializer() {
  let tail = Promise.resolve();
  return (mutate) => {
    const run = tail.then(mutate);
    tail = run.then(() => {}, () => {});
    return run;
  };
}

// Chrome's local QUOTA_BYTES counts the JSON of every value plus every key's
// length, so an entry costs its JSON bytes plus its key's bytes. Every byte cap
// in the worker measures through this function.
function storageEntryBytes(storageKey, value) {
  const json = JSON.stringify(value);
  if (typeof json !== 'string') throw new Error('not serialisable');
  return new TextEncoder().encode(json).length
    + new TextEncoder().encode(storageKey).length;
}

// The only origin canonicalizer: returns `scheme://host` or null. Callers must
// refuse null (absent, unparseable, non-http(s) or opaque) rather than fall
// back to anything a page supplied.
function canonicalOrigin(value) {
  if (typeof value !== 'string') return null;
  let parsed;
  try {
    parsed = new URL(value);
  } catch (_) {
    return null;
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return null;
  }
  return parsed.origin;
}
