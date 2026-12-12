(async () => {
// HLS segment relay — worked example of the /segment + /segment-status API; run with `daedalus put`.
// Placeholders are substituted before sending, since `put` takes no arguments:
//   __SERVER__   bridge base URL, e.g. http://127.0.0.1:8081
//   __JOB__      server-safe path component, e.g. relay_job-1
//   __SIG__      job capability, optional (see below)
//   __PLAYLIST__ absolute URL of the media playlist (.m3u8)
//   __CONC__     concurrent workers (default 3)
//
// This script calls only the last two endpoints; /segment-job is reached from the CLI or MCP,
// or through `GM.segmentJob` by the extension:
//   POST /segment-job                        {token, job} -> {ok, sig}
//   GET  /segment-status?job=J               -> {done:[1,2,...], count:N}
//   POST /segment                            raw arraybuffer body
//
// The sig goes in the X-Daedalus-Segment-Sig header, not the query: it authorizes the job until the
// job is gone, and request targets are kept by proxy logs. The upload sends job (percent-encoded),
// seg and total as X-Daedalus-Segment-Job, -Seg and -Total, so all of a job's uploads share one URL and preflight.
//
// The sig is scoped to one job, deliberately NOT the bridge token: this script runs in the page's
// MAIN world, which can read anything it carries, and the bridge token grants full browser control.
// A stolen sig allows only this job's status reads and segment writes, within the job record's quotas.
//
// Get the sig from `daedalus segment-job <job>` (or the MCP `segment_job` tool), or leave
// the placeholder and the script mints one with `await window.GM.segmentJob(JOB)`. The extension answers
// only for an origin allowlisted beforehand with `daedalus allow-segment-origin https://<host>`;
// any other origin is refused without a bridge request, and the page never sees the bridge token
// (the GM storage shim refuses `daedalus-` keys). Any script on an allowlisted origin can create jobs
// until `daedalus revoke-segment-origin`, so allowlist only a site you trust.
//
// Resumable: the script skips segments /segment-status says the bridge holds. Segment writes are idempotent.
// Stop a run with `window.__relayStop['<job>'] = true` via `daedalus exec`; workers exit cleanly,
// leaving uploaded segments in place.

const SERVER = '__SERVER__';
const JOB = '__JOB__';
let SIG = '__SIG__';
// Split so the replace-all filling the placeholder above cannot reach it.
const SIG_UNSET = '__SIG' + '__';
const PLAYLIST = '__PLAYLIST__';
const CONCURRENCY = '__CONC__'.startsWith('__') ? 3 : parseInt('__CONC__', 10);

// GM reads are not subject to page CORS; the status GET and segment POST are page-side fetches.
// Cross-origin they need the reverse-proxy policy in README.md "Security" (preflights send
// Access-Control-Max-Age; Allow-Headers list Content-Type and X-Daedalus-Segment-Sig, -Job, -Seg, -Total).
// The bridge adds no CORS headers.
function gmGet(url, responseType) {
  return new Promise((resolve, reject) => {
    window.GM.xmlhttpRequest({
      method: 'GET', url, responseType, timeout: 30000,
      onload: r => (r.status === 200
        ? resolve(responseType === 'arraybuffer' ? r.response : r.responseText)
        : reject(new Error('HTTP ' + r.status))),
      onerror: e => reject(new Error((e && (e.error || e.message)) || 'network error')),
      ontimeout: () => reject(new Error('timeout')),
    });
  });
}

// A URI line may be absolute, root-relative, or relative to the playlist's directory.
function parsePlaylist(body, playlistUrl) {
  const base = playlistUrl.replace(/[^/]*(\?.*)?$/, '');
  return body.split('\n')
    .map(line => line.trim())
    .filter(line => line && !line.startsWith('#'))
    .map(uri => new URL(uri, base).href);
}

window.__relayStop = window.__relayStop || {};
window.__relayStop[JOB] = false;

function badge(text, color) {
  let el = document.getElementById('relay-badge');
  if (!el) {
    el = document.createElement('div');
    el.id = 'relay-badge';
    el.style.cssText = 'position:fixed;top:8px;right:8px;z-index:999999;'
      + 'padding:6px 12px;border-radius:6px;font:bold 14px monospace;'
      + 'color:#fff;pointer-events:none;';
    document.body.appendChild(el);
  }
  el.textContent = text;
  el.style.background = color || 'rgba(0,0,0,0.75)';
}

async function run() {
  if (SIG === SIG_UNSET) {
    badge('relay: minting capability…');
    try {
      SIG = await window.GM.segmentJob(JOB);
    } catch (e) {
      badge('relay: mint refused: ' + e.message, '#dc2626');
      return;
    }
  }
  badge('relay: reading playlist…', '#555');
  const segments = parsePlaylist(await gmGet(PLAYLIST, 'text'), PLAYLIST);
  const TOTAL = segments.length;
  if (!TOTAL) { badge('relay: no segments in playlist', '#dc2626'); return; }

  // A failed status response leaves `done` empty: every segment is re-POSTed, losing only the resume skip.
  let done = new Set();
  try {
    const r = await fetch(`${SERVER}/segment-status?job=${encodeURIComponent(JOB)}`,
      { headers: { 'X-Daedalus-Segment-Sig': SIG } });
    if (r.ok) done = new Set((await r.json()).done || []);
  } catch (_) { /* done stays empty; a fresh run is still idempotent */ }

  const queue = [];
  for (let i = 1; i <= TOTAL; i++) if (!done.has(i)) queue.push(i);
  const already = done.size;
  badge(`relay: ${already}/${TOTAL}`, '#2563eb');

  let idx = 0, completed = 0, errors = 0;

  async function worker() {
    while (idx < queue.length) {
      if (window.__relayStop[JOB]) return;
      const seg = queue[idx++];
      // A 429 spends the same attempt budget as any failure.
      for (let attempt = 1; ; attempt++) {
        if (window.__relayStop[JOB]) return;
        try {
          const bytes = await gmGet(segments[seg - 1], 'arraybuffer');
          const resp = await fetch(`${SERVER}/segment`, {
            method: 'POST',
            headers: {
              'Content-Type': 'application/octet-stream',
              'X-Daedalus-Segment-Sig': SIG,
              'X-Daedalus-Segment-Job': encodeURIComponent(JOB),
              'X-Daedalus-Segment-Seg': String(seg),
              'X-Daedalus-Segment-Total': String(TOTAL),
            },
            body: bytes,
          });
          if (!resp.ok) throw new Error('relay HTTP ' + resp.status);
          completed++;
          badge(`relay: ${already + completed}/${TOTAL}`
            + (errors ? ` (${errors}err)` : ''), '#2563eb');
          break;
        } catch (e) {
          if (attempt >= 5) {
            errors++;
            console.warn(`[relay] segment ${seg} gave up after ${attempt}:`, e);
            break;
          }
          await new Promise(r => setTimeout(r, Math.min(1000 * 2 ** attempt, 16000)));
        }
      }
    }
  }

  await Promise.all(Array.from({ length: CONCURRENCY }, worker));

  const stopped = window.__relayStop[JOB];
  const state = stopped ? 'STOPPED' : (errors ? 'DONE (with errors)' : 'DONE');
  badge(`${state}: ${already + completed}/${TOTAL}`,
    stopped ? '#f59e0b' : (errors ? '#dc2626' : '#16a34a'));
}

run();
return `relay started: job=${JOB} concurrency=${CONCURRENCY}`;
})();
