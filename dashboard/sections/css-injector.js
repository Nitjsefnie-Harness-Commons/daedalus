// §10 CSS INJECT — inject and remove CSS per tab.

import { h, field, clear, truncate, errMsg, toast, bindTabSelector, chooseTab, chosenTab } from './_util.js';
import { api, extCmd, getToken } from '../api.js';

const STORE_KEY = 'daedalus-dash-css-sessions';
// removeCSS needs an exact match and the store is the only record, so at the cap an injection is refused rather than applied unrecorded.
const STORE_MAX = 20;

export function mount(container, bus) {
  const root = h('div', {},
    h('div', { class: 'row' },
      h('div', {}, field('tab', h('select', { data: { role: 'tab' }, style: { minWidth: '260px' } }, h('option', { value: '' }, '(active tab)')))),
      h('div', {}, field('all frames', h('input', { type: 'checkbox', data: { role: 'all' } }))),
    ),
    h('div', { style: { marginTop: '8px' } },
      field('css',
        h('textarea', { data: { role: 'css' }, placeholder: 'body { background: #ffcc00 !important; }', spellcheck: false, style: { minHeight: '140px' } })),
    ),
    h('div', { class: 'toolbar', style: { marginTop: '8px' } },
      h('button', { class: 'primary', data: { role: 'inject' } }, 'INJECT'),
      h('button', { class: 'danger', data: { role: 'remove' } }, 'REMOVE'),
      h('span', { class: 'hint' }, 'chrome.scripting.insertCSS / removeCSS. removeCSS requires an exact match — use session list below to re-remove what was injected.'),
    ),
    h('div', { class: 'divider' }),
    h('div', { class: 'small dim', style: { marginBottom: '8px' } }, 'SESSION INJECTIONS (stored in localStorage, not the extension)'),
    h('div', { data: { role: 'sessions' } }),
  );
  container.appendChild(root);

  const tabSel = root.querySelector('[data-role=tab]');
  const cssEl = root.querySelector('[data-role=css]');
  const allEl = root.querySelector('[data-role=all]');
  const sessionsEl = root.querySelector('[data-role=sessions]');

  bindTabSelector(tabSel, {
    getToken, api, bus, placeholder: '(active tab)',
  });

  function load() {
    try {
      const stored = JSON.parse(localStorage.getItem(STORE_KEY) || '[]');
      // Valid JSON need not be a list: a `{}` store would break renderSessions at mount and pass the cap check.
      return Array.isArray(stored) ? stored : [];
    } catch { return []; }
  }
  function save(arr) { localStorage.setItem(STORE_KEY, JSON.stringify(arr.slice(-STORE_MAX))); }

  // Returns false on a failed write, which the reserve path uses to stop.
  function persist(arr, label) {
    try {
      save(arr);
      renderSessions();
      return true;
    } catch (e) { toast(label + errMsg(e), 'err'); return false; }
  }

  // A record's identity is its full contents, `ts` included.
  function findByContents(all, record) {
    return all.findIndex((entry) => entry.css === record.css
      && entry.tabId === record.tabId && entry.allFrames === record.allFrames
      && entry.ts === record.ts);
  }

  // By contents, not render-time index: the store may have changed since the render, shifting indices.
  function dropByContents(record) {
    const all = load();
    const at = findByContents(all, record);
    if (at < 0) { renderSessions(); return; }
    all.splice(at, 1);
    persist(all, 'session not removed: ');
  }

  function renderSessions() {
    clear(sessionsEl);
    const arr = load();
    if (arr.length === 0) { sessionsEl.appendChild(h('div', { class: 'dim italic small' }, 'none.')); return; }
    const table = h('table', { class: 't' },
      h('thead', {}, h('tr', {},
        h('th', { style: { width: '130px' } }, 'time'),
        h('th', { style: { width: '60px' } }, 'tab'),
        h('th', { style: { width: '60px' } }, 'frames'),
        h('th', {}, 'css (preview)'),
        h('th', { style: { width: '160px', textAlign: 'right' } }, ''),
      )),
      h('tbody', {}, arr.slice().reverse().map((s) => h('tr', {},
        h('td', { class: 'dimmer small' }, new Date(s.ts).toTimeString().slice(0, 8)),
        h('td', { class: 'mono' }, s.tabId || '—'),
        h('td', { class: 'small dim' }, s.allFrames ? 'all' : 'top'),
        h('td', { class: 'mono-sm' },
          (s.failed ? '[failed] ' : '')
            + truncate(s.css.replace(/\s+/g, ' '), 100)),
        h('td', { style: { textAlign: 'right' } },
          h('button', { class: 'ghost sm', onclick: () => { cssEl.value = s.css; chooseTab(tabSel, s.tabId); allEl.checked = !!s.allFrames; toast('loaded', 'info'); } }, 'load'),
          h('button', {
            class: 'ghost sm danger',
            onclick: async () => {
              // A failed record may never have been applied, and asking the worker to remove it can leave it stuck, so drop it locally.
              // A live one goes to the worker first: a refused removal must keep the record, the only way back to an exact match.
              if (s.failed) {
                toast('removed', 'ok');
                dropByContents(s);
                return;
              }
              const f = { css: s.css };
              if (s.tabId) f.tabId = Number(s.tabId);
              if (s.allFrames) f.allFrames = true;
              try {
                await extCmd('remove-css', f);
                toast('removed', 'ok');
              } catch (e) {
                // The rule went with its tab.
                if (!/^No tab with id/.test(errMsg(e))) { toast(errMsg(e), 'err'); return; }
                toast('removed: its tab is closed', 'ok');
              }
              dropByContents(s);
            },
          }, 'remove'),
        ),
      ))),
    );
    sessionsEl.appendChild(table);
  }
  renderSessions();

  function buildFields() {
    const f = { css: cssEl.value || '' };
    const tabId = chosenTab(tabSel);
    if (tabId) f.tabId = Number(tabId);
    if (allEl.checked) f.allFrames = true;
    return f;
  }

  // null, and a word to the user, when there is nothing to send.
  function wanted() {
    try {
      const f = buildFields();
      if (f.css.trim()) return f;
      toast('css is empty', 'warn');
    } catch (e) { toast(errMsg(e), 'err'); }
    return null;
  }

  root.querySelector('[data-role=inject]').addEventListener('click', async () => {
    const f = wanted();
    if (!f) return;
    // Before the command: a rule applied and then not recorded cannot be removed.
    if (load().length >= STORE_MAX) {
      toast('session list full (' + STORE_MAX + ') — remove one first',
            'warn');
      return;
    }
    // Reserve the record before the command: a refused write then leaves nothing injected.
    const sessions = load();
    sessions.push({ css: f.css, tabId: f.tabId || '', allFrames: !!f.allFrames, ts: Date.now() });
    if (!persist(sessions, 'session not recorded: ')) return;
    // Re-read the store: another window may have changed it during the command.
    const amend = (change) => {
      const all = load();
      const at = findByContents(all, sessions[sessions.length - 1]);
      if (at < 0) { renderSessions(); return; }
      Object.assign(all[at], change);
      persist(all, 'session not marked: ');
    };
    try {
      const r = await extCmd('inject-css', f);
      toast(`injected ${r && r.injected} chars → tab ${r && r.tabId}`, 'ok');
      // Another tab may be the active one when the rule is removed.
      if (!f.tabId && r && r.tabId) amend({ tabId: r.tabId });
    } catch (e) {
      toast(errMsg(e), 'err');
      // Without an answer the rule may still arrive, and the record is the way to remove it.
      if (!e.unanswered) amend({ failed: true });
    }
  });
  root.querySelector('[data-role=remove]').addEventListener('click', async () => {
    const f = wanted();
    if (!f) return;
    try {
      const r = await extCmd('remove-css', f);
      const tabId = String((r && r.tabId) || f.tabId || '');
      const all = load();
      const left = all.filter((s) => s.css !== f.css
        || String(s.tabId) !== tabId || s.allFrames !== !!f.allFrames);
      toast(left.length < all.length ? 'removed'
        : 'asked Chrome to remove it; nothing in the list below matches', 'ok');
      if (left.length < all.length) persist(left, 'session not removed: ');
    } catch (e) { toast(errMsg(e), 'err'); }
  });
}
