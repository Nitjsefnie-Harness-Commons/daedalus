// Dashboard section — shared DOM + formatting helpers.

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const k of Object.keys(attrs)) {
      const v = attrs[k];
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
      else if (k === 'data' && typeof v === 'object') for (const dk of Object.keys(v)) el.dataset[dk] = v[dk];
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
      else if (k === 'value' || k === 'checked' || k === 'disabled') el[k] = v;
      else el.setAttribute(k, v === true ? '' : v);
    }
  }
  appendAll(el, children);
  return el;
}

function appendAll(target, items) {
  for (const c of items) {
    if (c == null || c === false) continue;
    if (Array.isArray(c)) { appendAll(target, c); continue; }
    if (typeof c === 'string' || typeof c === 'number') target.appendChild(document.createTextNode(String(c)));
    else if (c instanceof Node) target.appendChild(c);
  }
}

const CLOSED = 'closed';

// A tab that is not listed shows as closed: the empty choice would aim at the active tab.
export function chooseTab(select, tabId) {
  const wanted = String(tabId || '');
  const listed = (value) => Array.from(select.options).some((o) => o.value === value);
  if (!listed(wanted) && !listed(CLOSED)) {
    select.appendChild(h('option', { value: CLOSED }, '(tab closed: choose again)'));
  }
  select.value = listed(wanted) ? wanted : CLOSED;
}

// The chosen tab's id, or '' for the active tab.
export function chosenTab(select) {
  if (select.value === CLOSED) throw new Error('The chosen tab is closed. Choose again.');
  return select.value;
}

// `placeholder` labels the empty-value option, which stays the choice until the user makes one:
// a select without it would aim at its first tab. An empty list shows `emptyLabel` instead.
export function bindTabSelector(select, options) {
  const { getToken, api, bus, placeholder,
          emptyLabel = null, errorLabel = null, interval = 0 } = options;

  function only(label) {
    clear(select);
    select.appendChild(h('option', { value: '' }, label));
  }

  async function populate() {
    const token = getToken();
    if (!token) {
      if (emptyLabel !== null) only('(no token)');
      return;
    }
    let tabs;
    try {
      tabs = await api.get('/tabs');
    } catch (e) {
      if (errorLabel) only(errorLabel(e));
      return;
    }
    const current = select.value;
    clear(select);
    select.appendChild(h('option', { value: '' },
      tabs.length === 0 && emptyLabel !== null ? emptyLabel : placeholder));
    for (const t of tabs) {
      select.appendChild(h('option', { value: t.tabId },
        `${t.tabId}  ${truncate(t.title || t.url || '', 60)}`));
    }
    // The Eval panel's empty choice is no choice; the other panels' is the active tab.
    if (emptyLabel === null) chooseTab(select, current);
    else if (Array.from(select.options).some((o) => o.value === current)) select.value = current;
    else select.value = '';
  }

  populate();
  bus.on((ev) => {
    if (ev.__internal) return;
    if (ev.type === 'tabs-synced' || ev.type === 'tab-updated'
        || ev.type === 'tab-unregistered') populate();
  });
  if (interval) setInterval(populate, interval);
  return populate;
}

// Loads now, and again once the stream connects with other settings than the last load had.
export function loadPerBridge(bus, settings, load) {
  let loaded;
  const run = () => { loaded = settings(); load(); };
  bus.on((ev) => {
    if (ev.__internal && ev.status === 'connected' && settings() !== loaded) run();
  });
  run();
}

// For what a click on its row opens: the button takes the focus, and its click bubbles.
export function rowButton(text) {
  return h('button', { class: 'in-row' }, text);
}

// Every section shares one document, so the `for`/`id` pair needs a document-wide unique id.
// A sibling <label> without `for` gives the control no accessible name.
let fieldSeq = 0;

export function field(text, control, attrs) {
  if (!control.id) {
    fieldSeq += 1;
    control.id = 'dfx-' + fieldSeq;
  }
  return [h('label', { ...(attrs || {}), for: control.id }, text), control];
}

// aria-hidden: an empty <label> would announce a nameless label tied to nothing.
export function spacer() {
  return h('span', { class: 'label-spacer', 'aria-hidden': 'true' }, '\u00a0');
}

export function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
}

export function fmtTime(ms) {
  if (!ms) return '—';
  const d = new Date(typeof ms === 'number' ? ms : Date.parse(ms));
  return d.toTimeString().slice(0, 8);
}

export function fmtDateTime(ms) {
  if (!ms) return '—';
  const d = new Date(typeof ms === 'number' ? ms * (ms < 1e12 ? 1000 : 1) : Date.parse(ms));
  const local = new Date(d - d.getTimezoneOffset() * 60000);
  return local.toISOString().replace('T', ' ').slice(0, 19);
}

export function fmtSize(n) {
  if (n == null) return '—';
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
  return (n / 1024 / 1024 / 1024).toFixed(1) + ' GB';
}

export function fmtAge(sec) {
  if (sec == null) return '—';
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return sec + 's';
  if (sec < 3600) return Math.floor(sec / 60) + 'm';
  return Math.floor(sec / 3600) + 'h';
}

export function truncate(s, n) {
  if (!s) return '';
  s = String(s);
  return s.length > n ? s.slice(0, n - 1) + '…' : s;
}

export function errMsg(e) {
  return e && e.message ? e.message : String(e);
}

export function formatEvalWorld(world) {
  return world ? `channel=${world}` : '';
}

export function toast(msg, type = 'info') {
  let host = document.getElementById('daedalus-toasts');
  if (!host) {
    host = document.createElement('div');
    host.id = 'daedalus-toasts';
    // Live region so screen readers announce toasts; an error sets role=alert to interrupt.
    host.setAttribute('role', 'status');
    host.setAttribute('aria-live', 'polite');
    host.style.cssText = 'position:fixed;top:54px;right:18px;z-index:100;display:flex;flex-direction:column;gap:6px;pointer-events:none;max-width:380px;';
    document.body.appendChild(host);
  }
  const el = h('div', {
    class: 'chip ' + type,
    role: type === 'err' ? 'alert' : null,
    style: {
      padding: '6px 12px',
      background: 'var(--panel)',
      border: '1px solid var(--border-2)',
      pointerEvents: 'auto',
      fontSize: '11px',
      textTransform: 'none',
      letterSpacing: '0.02em',
    },
  }, msg);
  host.appendChild(el);
  setTimeout(() => {
    el.style.transition = 'opacity 300ms';
    el.style.opacity = '0';
    setTimeout(() => el.remove(), 300);
  }, 2600);
}

export function preview(v, max = 80) {
  if (v == null) return 'null';
  if (typeof v === 'string') return truncate(JSON.stringify(v), max);
  try { return truncate(JSON.stringify(v), max); }
  catch { return truncate(String(v), max); }
}

export function pretty(v) {
  if (v === undefined) return '(undefined)';
  if (v === null) return 'null';
  if (typeof v === 'string') return v;
  try { return JSON.stringify(v, null, 2); }
  catch { return String(v); }
}

// Two-step confirm without a modal: the first click arms the button, a second within `timeout` ms runs the handler.
export function armedAction(handler, { confirmLabel = 'sure?', timeout = 2500 } = {}) {
  let armed = false;
  let resetTimer = null;
  return function(e) {
    const btn = e.currentTarget;
    if (!armed) {
      armed = true;
      btn.dataset.original = btn.dataset.original || btn.textContent;
      btn.textContent = confirmLabel;
      btn.classList.add('armed');
      clearTimeout(resetTimer);
      resetTimer = setTimeout(() => {
        armed = false;
        btn.textContent = btn.dataset.original || btn.textContent;
        btn.classList.remove('armed');
      }, timeout);
      return;
    }
    clearTimeout(resetTimer);
    armed = false;
    btn.textContent = btn.dataset.original || btn.textContent;
    btn.classList.remove('armed');
    return handler(e);
  };
}

// onSubmit gets the trimmed string; Escape or blur restores `originalText`.
export function inlineEdit(cell, initial, originalText, onSubmit,
                           { type = 'text', label = 'edit' } = {}) {
  const input = h('input', {
    // The input replaces its cell, so no visible label fits: name the control itself.
    type, value: initial, 'aria-label': label,
    style: { width: '100%', fontSize: '11px', padding: '2px 4px', background: 'var(--bg)' },
  });
  let done = false;
  function restore() {
    if (done) return;
    done = true;
    cell.textContent = originalText;
  }
  input.addEventListener('keydown', async (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      const v = (input.value || '').trim();
      done = true;
      if (v) {
        try { await onSubmit(v); }
        catch (err) { /* caller toasts */ }
      }
      cell.textContent = originalText;
    } else if (e.key === 'Escape') {
      restore();
    }
  });
  input.addEventListener('blur', restore);
  cell.textContent = '';
  cell.appendChild(input);
  input.focus();
  input.select();
}

function maskToken(t) {
  if (!t) return '(none)';
  if (t.length <= 12) return t;
  return t.slice(0, 8) + '…' + t.slice(-4);
}

function shortToken(t) {
  if (!t) return '—';
  return t.slice(0, 8) + '…';
}

function setAll(selector, text) {
  for (const el of document.querySelectorAll(selector)) el.textContent = text;
}

// One mask for both callers (entry point, settings panel). Values are passed in because this module imports nothing.
export function wireMetaBar(token, server) {
  setAll('[data-meta="token"]', maskToken(token));
  setAll('[data-meta="token-short"]', shortToken(token));
  setAll('[data-meta="server"]', server || '(same origin)');
}
