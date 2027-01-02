// §01 TABS — live tab registry with row actions.

import { h, clear, fmtAge, truncate, errMsg, toast, armedAction, inlineEdit } from './_util.js';
import { api, extCmd, getToken } from '../api.js';

export function mount(container, bus) {
  const root = h('div', {},
    h('div', { class: 'toolbar' },
      h('input', { type: 'text', 'aria-label': 'filter tabs by url or title', placeholder: 'filter url/title…', data: { role: 'filter' }, style: { minWidth: '240px' } }),
      h('button', { class: 'sm', onclick: () => load() }, 'refresh'),
      h('span', { style: { flex: '1' } }),
      h('input', { type: 'text', 'aria-label': 'urls to open, space or newline separated', placeholder: 'https://… (space/newline-separated for bulk)', data: { role: 'open-url' }, style: { minWidth: '320px' } }),
      h('button', { class: 'primary sm', onclick: () => openNew() }, '+ open tab(s)'),
    ),
    h('div', { data: { role: 'table-host' } },
      h('div', { class: 'dim italic small' }, 'loading…'),
    ),
  );
  container.appendChild(root);

  const host = root.querySelector('[data-role=table-host]');
  const filterEl = root.querySelector('[data-role=filter]');
  const openUrlEl = root.querySelector('[data-role=open-url]');

  let tabs = [];
  let noBrowser = false;
  let filter = '';
  const rowEls = new Map();
  let tbodyEl = null;

  filterEl.addEventListener('input', () => { filter = filterEl.value.toLowerCase(); render(); });

  async function fetchTabs() {
    const token = getToken();
    if (!token) {
      host.innerHTML = '<div class="dim italic small">no token (§12 Settings)</div>';
      tbodyEl = null;
      return false;
    }
    try {
      const answer = await api.get('/tabs?browser=1');
      // While the browser reconnects, the bridge may already hold its tabs.
      noBrowser = answer.browser === 'absent'
        || (answer.browser === 'reconnecting' && !answer.tabs.length);
      tabs = noBrowser ? [] : answer.tabs;
      return true;
    } catch (e) {
      host.innerHTML = '';
      host.appendChild(h('pre', { class: 'pane err' }, errMsg(e)));
      tbodyEl = null;
      return false;
    }
  }

  async function load() {
    if (await fetchTabs()) render();
  }

  async function refresh() {
    if (await fetchTabs()) patch();
  }

  function visible(t) {
    if (!filter) return true;
    return ((t.url || '').toLowerCase().includes(filter) || (t.title || '').toLowerCase().includes(filter));
  }

  function setCounter(rows) {
    document.querySelector('#s01 [data-sub]').textContent = `${rows.length}/${tabs.length} tabs`;
  }

  function render() {
    rowEls.clear();
    clear(host);
    const rows = tabs.filter(visible).sort((a, b) => (a.age || 0) - (b.age || 0));
    setCounter(rows);
    if (rows.length === 0) {
      host.appendChild(h('div', { class: 'dim italic small' }, noBrowser ? 'no browser is connected to the bridge under this token.'
        : tabs.length ? 'no tabs match filter.' : 'no tabs registered.'));
      tbodyEl = null;
      return;
    }
    const body = h('tbody', {}, rows.map((t) => renderRow(t)));
    const table = h('table', { class: 't' },
      h('thead', {}, h('tr', {},
        h('th', { style: { width: '82px' } }, 'tab id'),
        h('th', { style: { width: '52px' } }, 'age'),
        h('th', {}, 'title'),
        h('th', {}, 'url'),
        h('th', { style: { width: '280px', textAlign: 'right' } }, 'actions'),
      )),
      body,
    );
    host.appendChild(table);
    tbodyEl = body;
  }

  // Reconciles rows instead of rebuilding, so an open editor or armed confirm survives events about other rows.
  // A row whose title or url changed is replaced, ending its stale interaction.
  function patch() {
    const rows = tabs.filter(visible);
    setCounter(rows);
    if (!tbodyEl || rows.length === 0) { render(); return; }
    const seen = new Set();
    for (const t of rows) {
      seen.add(String(t.tabId));
      const rec = rowEls.get(String(t.tabId));
      if (!rec) {
        tbodyEl.appendChild(renderRow(t));
      } else if ((t.title || '') !== (rec.tab.title || '')
        || (t.url || '') !== (rec.tab.url || '')) {
        rec.tr.replaceWith(renderRow(t));
      } else {
        rec.tab = t;
        rec.ageCell.textContent = fmtAge(t.age);
      }
    }
    for (const [id, rec] of [...rowEls]) {
      if (!seen.has(id)) {
        rec.tr.remove();
        rowEls.delete(id);
      }
    }
  }

  function renderRow(t) {
    const id = t.tabId;
    const originalUrlText = truncate(t.url || '', 80);
    const urlCell = h('td', { class: 'url' }, originalUrlText);
    const ageCell = h('td', { class: 'num' }, fmtAge(t.age));
    const tr = h('tr', { data: { tid: id } },
      h('td', { class: 'mono' }, id),
      ageCell,
      h('td', { class: 'mono' }, truncate(t.title || '', 60)),
      urlCell,
      h('td', { style: { textAlign: 'right' } },
        h('button', { class: 'ghost sm', onclick: () => focus(id) }, 'focus'),
        h('button', { class: 'ghost sm', onclick: () => reload(id) }, 'reload'),
        h('button', { class: 'ghost sm', onclick: () => navTo(id, urlCell, t.url || 'https://', originalUrlText) }, 'nav…'),
        h('button', { class: 'ghost sm', onclick: () => shoot(id) }, 'shot'),
        h('button', { class: 'ghost sm danger', onclick: armedAction(() => close(id)) }, 'close'),
      ),
    );
    rowEls.set(String(id), { tr, ageCell, tab: t });
    return tr;
  }

  // A burst of events coalesces into one listing fetch.
  let refreshQueued = false;
  function scheduleRefresh() {
    if (refreshQueued) return;
    refreshQueued = true;
    setTimeout(() => { refreshQueued = false; refresh(); }, 100);
  }

  async function focus(tabId) {
    try { await extCmd('focus-tab', { tabId: Number(tabId) }); toast('focused tab ' + tabId, 'ok'); }
    catch (e) { toast(errMsg(e), 'err'); }
  }
  async function reload(tabId) {
    try { await extCmd('reload', { tabId: Number(tabId) }); toast('reloaded tab ' + tabId, 'ok'); }
    catch (e) { toast(errMsg(e), 'err'); }
  }
  function navTo(tabId, urlCell, initial, originalText) {
    inlineEdit(urlCell, initial, originalText, async (url) => {
      try { await extCmd('navigate', { tabId: Number(tabId), url }); toast('navigating tab ' + tabId, 'ok'); }
      catch (e) { toast(errMsg(e), 'err'); }
    }, { type: 'url', label: 'navigate tab ' + tabId + ' to a new url' });
  }
  async function shoot(tabId) {
    try {
      const r = await extCmd('screenshot', { tabId: Number(tabId) }, { id: '_screenshot', timeout: 20000 });
      toast('captured: ' + r.path, 'ok');
    } catch (e) { toast(errMsg(e), 'err'); }
  }
  async function close(tabId) {
    try {
      const r = await extCmd('close-tab', { tabId: Number(tabId) });
      const [refused] = (r && r.errors) || [];
      toast(refused ? refused.error : 'closed', refused ? 'err' : 'ok');
      load();
    } catch (e) { toast(errMsg(e), 'err'); }
  }
  async function openNew() {
    const raw = (openUrlEl.value || '').trim();
    if (!raw) { toast('enter a url first', 'warn'); return; }
    const urls = raw.split(/\s+/).filter(Boolean);
    try {
      if (urls.length === 1) {
        const r = await extCmd('open-tab', { url: urls[0] });
        toast('opened tab ' + r.tabId, 'ok');
      } else {
        const r = await extCmd('open-tabs', { urls }, { timeout: 30000 });
        const opened = (r && r.opened) || [];
        const errors = (r && r.errors) || [];
        const msg = `opened ${opened.length}/${urls.length}` + (errors.length ? ` (${errors.length} failed)` : '');
        toast(msg, errors.length ? 'warn' : 'ok');
      }
      openUrlEl.value = '';
    } catch (e) { toast(errMsg(e), 'err'); }
  }

  load();

  bus.on((ev) => {
    if (ev.__internal) return;
    if (ev.type === 'tabs-synced' || ev.type === 'tab-updated' || ev.type === 'tab-unregistered') {
      scheduleRefresh();
    }
  });
  setInterval(refresh, 15000);
}
