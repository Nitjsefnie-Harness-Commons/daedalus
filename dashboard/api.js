// Daedalus dashboard — API wrapper.

const KEY_TOKEN = 'daedalus-token';
const KEY_SERVER = 'daedalus-server';

export function getToken() {
  return localStorage.getItem(KEY_TOKEN) || '';
}
export function setToken(t) {
  localStorage.setItem(KEY_TOKEN, (t || '').trim());
}
export function getServer() {
  // Cross-origin needs a CORS-enabled reverse proxy: the bridge sends no CORS headers.
  return localStorage.getItem(KEY_SERVER) || '';
}
export function setServer(s) {
  localStorage.setItem(KEY_SERVER, (s || '').trim());
}

// Changes when the dashboard is pointed at another bridge or identity.
export function bridgeSettings() {
  return getServer() + ' ' + getToken();
}

export function url(path) {
  return (getServer() || '') + path;
}

export function q(params) {
  const p = new URLSearchParams();
  for (const k of Object.keys(params || {})) {
    const v = params[k];
    if (v === undefined || v === null || v === '') continue;
    p.set(k, v);
  }
  const s = p.toString();
  return s ? '?' + s : '';
}

// Header, not URL: a URL credential lands in proxy access logs and browser history.
function authHeaders() {
  const token = getToken();
  return token ? { 'Authorization': 'Bearer ' + token } : {};
}

async function req(method, path, body) {
  const init = { method, headers: authHeaders() };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  const r = await fetch(url(path), init);
  const ct = r.headers.get('content-type') || '';
  const isJson = ct.includes('application/json');
  const data = isJson ? await r.json().catch(() => ({})) : await r.text();
  if (!r.ok) {
    const msg = typeof data === 'object' ? (data.error || JSON.stringify(data)) : data;
    throw new Error(`HTTP ${r.status}: ${msg}`);
  }
  return data;
}

// <img src> cannot carry a header. The caller must URL.revokeObjectURL the result.
export async function objectUrl(path) {
  const r = await fetch(url(path), { headers: authHeaders() });
  if (!r.ok) {
    const data = await r.json().catch(() => ({}));
    throw new Error(`HTTP ${r.status}: ${data.error || r.statusText}`);
  }
  return URL.createObjectURL(await r.blob());
}

export const api = {
  get: (path) => req('GET', path),
  post: (path, body) => req('POST', path, body),
  put: (path, body) => req('PUT', path, body),
  del: (path, body) => req('DELETE', path, body),
};

// Mirrors daedalus_mcp/server.py's _ext_cmd / _send_eval flow; field names must
// match exactly (id, code, type, tab, token).

let _idCounter = 0;

function nextId(prefix = 'dash') {
  _idCounter++;
  return `_${prefix}_${_idCounter}_${Date.now().toString(36)}`;
}

// For a command that was sent and has no answer: it may still run.
function unanswered(message) {
  return Object.assign(new Error(message), { unanswered: true });
}

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

// tab: 'extension' for typed cmds, chromeTabId for evals, '' for broadcast.
export async function runCommand({ tab = 'extension', type, code, id, timeout = 15000, fields = {} } = {}) {
  const token = getToken();
  if (!token) throw new Error('No token set (§12 Settings)');
  const cmdId = id || nextId(type || 'eval');
  const tabParam = tab || '';

  const payload = { token, tab: tabParam, id: cmdId };
  if (type) payload.type = type;
  if (code) payload.code = code;
  Object.assign(payload, fields);
  const sent = await api.put('/command', payload);
  if (sent && sent.browser === 'absent') {
    throw unanswered('No browser is connected to the bridge under this token. '
      + 'The command stays queued and runs if one connects before it expires (90 s by default).');
  }
  const deliveryId = sent && sent.did;
  if (!deliveryId) throw new Error('Command response has no delivery id');

  const t0 = Date.now();
  const pollMs = 250;
  while (Date.now() - t0 < timeout) {
    await sleep(pollMs);
    // By delivery: any client's next result overwrites the slot a tab's clients share.
    const res = await api.get('/result' + q({ tab: tabParam, delivery: deliveryId }));
    if (!res || res.pending) continue;
    if (res.id !== cmdId || res.deliveryId !== deliveryId) continue;
    const generation = res.resultGeneration;
    if (!generation) continue;
    const consumed = await api.get('/result' + q({
      tab: tabParam, delivery: deliveryId, consume: 1, expected: generation,
    }));
    if (!consumed || consumed.consumed !== true
        || consumed.resultGeneration !== generation) continue;
    if (res.error) {
      // The bridge's own refusal of a result is an object.
      const err = new Error(res.error.message || res.error);
      err.resultEnvelope = res;
      throw err;
    }
    return { result: res.result, envelope: res };
  }
  throw unanswered(`Timeout (${timeout}ms) waiting for ${cmdId}, outcome unknown. The command was sent `
    + 'and may have run, or may still run; check its effect before retrying.');
}

export async function extCmd(type, fields = {}, opts = {}) {
  const { result } = await runCommand({ tab: 'extension', type, fields, ...opts });
  return result;
}
