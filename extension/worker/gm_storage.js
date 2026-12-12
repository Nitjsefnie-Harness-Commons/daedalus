/* exported handleGmStorage */
/* global canonicalOrigin, storageEntryBytes */

// Page-facing GM storage, served in the service-worker realm.
//
// The caps and the write queue live here because content-script instances
// (one per same-origin tab) do not share module scope, so each would read a
// pre-write snapshot. The aggregate cap is a read-modify-write over the whole
// store, so the queue is one queue for every origin.
// The origin is sender.origin, never anything the page supplied.

const RESERVED_KEY = /^daedalus-/;

// Per-origin cap, independent of the aggregate. The sum is recomputed from the
// stored values on every write, never an accumulator, so a delete frees budget.
const GM_QUOTA_BYTES = 1024 * 1024;

// Cap over the sum of every origin. Chrome's `local` area is 10 MB and the
// extension asks for no `unlimitedStorage`, so a page filling it would make the
// extension's own writes fail: 5 MiB GM + 2 MiB hotfixes (HOTFIX_QUOTA_BYTES)
// + 3 MiB reserve. The reserve pays for daedalus-token, daedalus-server,
// daedalus-segment-origins and daedalus-seen-dids; the largest is the 1000-entry
// ledger of `<ms>_<counter>` ids, about 22 KB. Only `gm:` keys are summed.
const GM_TOTAL_QUOTA_BYTES = 5 * 1024 * 1024;

const GM_KEY_PREFIX = 'gm:';

function gmNamespace(origin) {
  return GM_KEY_PREFIX + encodeURIComponent(origin) + ':';
}

// chrome.storage has no compare-and-swap, so each get -> sum -> set runs
// serially; origins take turns, a page's burst orders only its own writes.
// Every exit of a run, a throw included, reaches done once, so a failure
// releases the queue.
const _gmWriteQueue = { active: false, rotation: [], waiting: new Map() };

// A page that goes quiet and comes back re-enters at the back.
function _retire(origin, queue) {
  const at = queue.rotation.indexOf(origin);
  if (at === -1) return;
  queue.rotation.splice(at, 1);
  if (queue.waiting.get(origin).length) queue.rotation.push(origin);
  else queue.waiting.delete(origin);
}

function _nextQueued(queue) {
  if (!queue.rotation.length) return null;
  return queue.waiting.get(queue.rotation[0]).shift();
}

function _enqueue(origin, run) {
  const queue = _gmWriteQueue;
  const advance = () => {
    queue.active = true;
    let finished = false;
    run(() => {
      if (finished) return;
      finished = true;
      queue.active = false;
      _retire(origin, queue);
      const next = _nextQueued(queue);
      if (next) next();
    });
  };
  if (!queue.active) {
    advance();
    return;
  }
  const runs = queue.waiting.get(origin);
  if (runs) {
    runs.push(advance);
    return;
  }
  queue.waiting.set(origin, [advance]);
  queue.rotation.push(origin);
}

function _storageError() {
  return (chrome.runtime.lastError && chrome.runtime.lastError.message) || '';
}

function _gmSetValue(origin, key, value, sendResponse) {
  const namespace = gmNamespace(origin);
  const storeKey = namespace + key;
  let incoming;
  try {
    incoming = storageEntryBytes(storeKey, value);
  } catch (e) {
    return sendResponse({ error: 'value could not be measured' });
  }
  _enqueue(origin, (done) => {
    try {
      chrome.storage.local.get(null, (data) => {
        try {
          const err = _storageError();
          if (err) { sendResponse({ error: err }); return done(); }
          // The key being written is excluded, so a replace is charged its
          // delta. A gm: key is the page-owned set: no extension key carries
          // the prefix.
          let stored = 0;
          let total = 0;
          for (const storedKey of Object.keys(data)) {
            if (storedKey === storeKey) continue;
            if (!storedKey.startsWith(GM_KEY_PREFIX)) continue;
            const bytes = storageEntryBytes(storedKey, data[storedKey]);
            if (storedKey.startsWith(namespace)) stored += bytes;
            total += bytes;
          }
          if (stored + incoming > GM_QUOTA_BYTES) {
            sendResponse({ error: 'gm storage quota exceeded' });
            return done();
          }
          if (total + incoming > GM_TOTAL_QUOTA_BYTES) {
            sendResponse({ error: 'gm storage total quota exceeded' });
            return done();
          }
        } catch (e) {
          sendResponse({ error: (e && e.message) || String(e) });
          return done();
        }
        chrome.storage.local.set({ [storeKey]: value }, () => {
          try {
            const err = _storageError();
            sendResponse(err ? { error: err } : {});
          } finally {
            done();
          }
        });
      });
    } catch (e) {
      sendResponse({ error: (e && e.message) || String(e) });
      done();
    }
  });
}

function _gmGetValue(origin, key, defaultValue, sendResponse) {
  const storeKey = gmNamespace(origin) + key;
  chrome.storage.local.get([storeKey], (data) => {
    const err = _storageError();
    if (err) return sendResponse({ error: err });
    const val = data[storeKey] !== undefined ? data[storeKey] : defaultValue;
    sendResponse({ value: val });
  });
}

function _gmDeleteValue(origin, key, sendResponse) {
  chrome.storage.local.remove([gmNamespace(origin) + key], () => {
    const err = _storageError();
    sendResponse(err ? { error: err } : {});
  });
}

function _gmListValues(origin, sendResponse) {
  chrome.storage.local.get(null, (data) => {
    const err = _storageError();
    if (err) return sendResponse({ error: err });
    // Extension keys carry no namespace, so they are invisible here.
    const namespace = gmNamespace(origin);
    const keys = Object.keys(data)
      .filter((k) => k.startsWith(namespace))
      .map((k) => k.slice(namespace.length));
    sendResponse({ keys });
  });
}

function handleGmStorage(msg, sender, sendResponse) {
  const origin = canonicalOrigin(sender && sender.origin);
  if (origin === null) return sendResponse({ error: 'opaque origin' });
  const handler = msg && msg.handler;
  if (handler !== 'listValues') {
    if (typeof msg.key !== 'string') {
      return sendResponse({ error: 'invalid key' });
    }
    if (RESERVED_KEY.test(msg.key)) {
      return sendResponse({ error: 'reserved key' });
    }
  }
  switch (handler) {
    case 'getValue':
      return _gmGetValue(origin, msg.key, msg.defaultValue, sendResponse);
    case 'setValue':
      return _gmSetValue(origin, msg.key, msg.value, sendResponse);
    case 'deleteValue':
      return _gmDeleteValue(origin, msg.key, sendResponse);
    case 'listValues':
      return _gmListValues(origin, sendResponse);
    default:
      return sendResponse({ error: 'unknown GM storage handler' });
  }
}
