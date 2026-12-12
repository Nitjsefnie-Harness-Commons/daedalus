// Daedalus dashboard — SSE connection wrapper.
// fetch, not EventSource: EventSource cannot set a header, so it would put the token in the URL.
// Reconnect is therefore ours; the generation counter lets only the newest attempt reschedule.

import { getServer, getToken } from './api.js';

const RETRY_MS = 3000;

const listeners = new Set();
let abort = null;
let retryTimer = null;
let generation = 0;
let currentToken = '';
let lastEventTs = 0;

// A reconnect can re-send events a slower peer still had queued, so the same id may arrive twice.
// The bounded set caps memory; an id old enough to be forgotten is past the bridge's command TTL.
const dispatchedIds = new Set();
const MAX_DISPATCHED_IDS = 512;

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function dispatch(event) {
  for (const fn of listeners) {
    try { fn(event); } catch (e) { console.error('[sse] listener error', e, event); }
  }
}

function statusEvent(status) {
  return { __internal: true, type: 'sse-status', status };
}

export function lastEventAt() {
  return lastEventTs;
}

function emit(raw) {
  let payload;
  try { payload = JSON.parse(raw); }
  catch (err) { console.error('[sse] parse error', err, raw); return; }
  // Broadcast eval commands that reach this stream lack kind='event'.
  if (payload && payload.kind === 'event') {
    const id = payload.id;
    if (id != null) {
      if (dispatchedIds.has(id)) return;  // replayed on reconnect
      dispatchedIds.add(id);
      if (dispatchedIds.size > MAX_DISPATCHED_IDS) {
        dispatchedIds.delete(dispatchedIds.values().next().value);
      }
    }
    // Stamp only after the drops above: a dropped frame would show "now" in the last-event readout.
    lastEventTs = Date.now();
    dispatch(payload);
  }
}

// A frame can straddle two reads, so partial-line and frame state persists across chunks.
function frameParser() {
  let buffer = '';
  let eventType = '';
  let data = '';
  return (chunk) => {
    buffer += chunk;
    for (;;) {
      const end = buffer.indexOf('\n');
      if (end < 0) return;
      const line = buffer.slice(0, end).replace(/\r$/, '');
      buffer = buffer.slice(end + 1);
      if (line === '') {
        if (eventType === 'command' && data) emit(data);
        eventType = '';
        data = '';
      } else if (line.startsWith(':')) {
        // keepalive
      } else if (line.startsWith('event:')) {
        eventType = line.slice(6).trim();
      } else if (line.startsWith('data:')) {
        data += line.slice(5).trim();
      }
    }
  };
}

function teardown() {
  generation++;
  if (retryTimer) { clearTimeout(retryTimer); retryTimer = null; }
  if (abort) { abort.abort(); abort = null; }
}

async function run(myGen) {
  const token = getToken();
  if (!token) { dispatch(statusEvent('no-token')); return; }
  const server = getServer() || '';
  dispatch(statusEvent('connecting'));
  const controller = new AbortController();
  abort = controller;
  try {
    const resp = await fetch(server + '/stream?tab=dashboard', {
      signal: controller.signal,
      headers: { 'Authorization': 'Bearer ' + token },
    });
    if (myGen !== generation) return;
    if (!resp.ok || !resp.body) throw new Error('HTTP ' + resp.status);
    lastEventTs = Date.now();
    dispatch(statusEvent('connected'));
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    const feed = frameParser();
    for (;;) {
      const { done, value } = await reader.read();
      if (myGen !== generation) return;
      if (done) break;
      feed(decoder.decode(value, { stream: true }));
    }
  } catch (e) {
    if (e.name === 'AbortError' || myGen !== generation) return;
    console.error('[sse] stream error', e);
  }
  if (myGen !== generation) return;
  abort = null;
  dispatch(statusEvent('reconnecting'));
  retryTimer = setTimeout(() => {
    if (myGen === generation) run(myGen);
  }, RETRY_MS);
}

export function start() {
  currentToken = getToken();
  teardown();
  run(generation);
}

export function stop() {
  teardown();
  dispatch(statusEvent('idle'));
}

export function restart() { stop(); start(); }

window.addEventListener('storage', (e) => {
  if (e.key === 'daedalus-token' && e.newValue !== currentToken) {
    restart();
  }
});
