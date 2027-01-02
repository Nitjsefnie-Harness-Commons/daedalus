// §03 SCREENSHOT — capture and view per tab.

import { h, field, spacer, clear, fmtSize, fmtDateTime, truncate, errMsg, toast, bindTabSelector, chosenTab, loadPerBridge } from './_util.js';
import { api, extCmd, getToken, objectUrl, bridgeSettings } from '../api.js';

export function mount(container, bus) {
  const root = h('div', {},
    h('div', { class: 'row' },
      h('div', {},
        field('tab',
          h('select', { data: { role: 'tab' }, style: { minWidth: '260px' } },
            h('option', { value: '' }, '(active tab)'),
          )),
      ),
      h('div', {},
        field('format',
          h('select', { data: { role: 'fmt' } },
            h('option', { value: 'png' }, 'png'),
            h('option', { value: 'jpeg' }, 'jpeg'),
          )),
      ),
      h('div', {},
        field('quality (jpeg)',
          h('input', { type: 'number', value: '80', min: '1', max: '100', data: { role: 'q' }, style: { width: '64px' } })),
      ),
      h('div', {},
        spacer(),
        h('button', { class: 'primary', data: { role: 'capture' } }, 'CAPTURE'),
      ),
    ),
    h('div', { class: 'dim small', role: 'status', data: { role: 'meta' }, style: { marginTop: '10px' } }, 'no capture yet.'),
    h('div', { data: { role: 'image' }, style: { marginTop: '10px' } }),
    h('div', { class: 'divider' }),
    h('div', { class: 'small dim', style: { marginBottom: '8px' } }, 'RECENT CAPTURES'),
    h('div', { data: { role: 'recent' } }, h('div', { class: 'dim italic small' }, 'loading…')),
  );
  container.appendChild(root);

  const tabSel = root.querySelector('[data-role=tab]');
  const fmtSel = root.querySelector('[data-role=fmt]');
  const qEl = root.querySelector('[data-role=q]');
  const captureBtn = root.querySelector('[data-role=capture]');
  const meta = root.querySelector('[data-role=meta]');
  const imgHost = root.querySelector('[data-role=image]');
  const recent = root.querySelector('[data-role=recent]');

  bindTabSelector(tabSel, {
    getToken, api, bus, placeholder: '(active tab)',
  });

  // Each view owns and revokes its own object URLs: a shared list would let a capture revoke the grid's live thumbnails.
  let captureUrl = '';
  let capturePath = '';
  let recentUrls = [];

  captureBtn.addEventListener('click', async () => {
    captureBtn.disabled = true;
    meta.textContent = 'capturing…';
    const fields = { format: fmtSel.value };
    if (fmtSel.value === 'jpeg') fields.quality = Math.max(1, Math.min(100, Number(qEl.value) || 80));
    try {
      const tabId = chosenTab(tabSel);
      if (tabId) fields.tabId = Number(tabId);
      const r = await extCmd('screenshot', fields, { id: '_ss', timeout: 20000 });
      if (captureUrl) URL.revokeObjectURL(captureUrl);
      captureUrl = await objectUrl(
        '/screenshot?path=' + encodeURIComponent(r.path));
      capturePath = r.path;
      const imgUrl = captureUrl;
      // r.tabUrl is captured-tab data: text nodes only, never innerHTML.
      clear(meta);
      meta.append(
        h('span', { class: 'cyan' }, truncate(r.tabUrl || '', 80)),
        `  ·  ${fmtSize(r.size)}  ·  ${r.format}  ·  `,
        h('code', {}, String(r.path)),
        '  ·  ',
        h('a', { href: imgUrl, target: '_blank', rel: 'noopener' }, 'open'),
      );
      clear(imgHost);
      imgHost.appendChild(
        h('a', { href: imgUrl, target: '_blank', rel: 'noopener', title: 'open full-size in new tab', style: { display: 'block', cursor: 'zoom-in' } },
          h('img', { src: imgUrl, alt: 'Screenshot of ' + (r.tabUrl || 'the captured tab'), style: { maxWidth: '100%', border: '1px solid var(--border)', display: 'block' } }),
        ),
      );
      loadRecent();
    } catch (e) {
      clear(meta);
      meta.append(h('span', { class: 'red' }, errMsg(e)));
      toast(errMsg(e), 'err');
    } finally {
      captureBtn.disabled = false;
    }
  });

  async function loadRecent() {
    const token = getToken();
    if (!token) return;
    try {
      const shown = [];
      // Listings group by id, then filename ascending, so recent captures may be on any page; keep only the newest between pages.
      for (let offset = 0, total = 1; offset < total; offset += 200) {
        const resp = await api.get(`/upload?limit=200&offset=${offset}`);
        total = resp.total;
        shown.push(...(resp.items || []).filter(f => /\.(png|jpe?g)$/i.test(f.filename)));
        // The listing rounds mtimes to seconds; capture filenames retain ms.
        shown.sort((a, b) => b.mtime - a.mtime || b.filename.localeCompare(a.filename));
        shown.splice(24);
      }
      for (const held of recentUrls) URL.revokeObjectURL(held);
      recentUrls = [];
      clear(recent);
      if (shown.length === 0) { recent.appendChild(h('div', { class: 'dim italic small' }, 'no screenshots.')); return; }
      // In parallel, avoiding a serial round trip per thumbnail; a deleted capture gets an imageless tile, not a failed grid.
      const fetched = await Promise.all(shown.map(
        f => objectUrl('/screenshot?path=' + encodeURIComponent(f.path))
          .catch(() => '')));
      recentUrls = fetched.filter(Boolean);
      const grid = h('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(180px, 1fr))', gap: '8px' } });
      shown.forEach((f, index) => {
        const url = fetched[index];
        const tile = h('div', { style: { display: 'block', border: '1px solid var(--border)', padding: '4px', background: 'var(--bg)' } },
          url ? h('a', { href: url, target: '_blank', rel: 'noopener', style: { display: 'block', cursor: 'zoom-in' } },
            h('img', { src: url, alt: 'Screenshot ' + f.id, style: { width: '100%', display: 'block' } })) : null,
          h('div', { class: 'dimmer small', style: { marginTop: '4px' } }, truncate(f.id, 22)),
          h('div', { class: 'dimmer small' }, `${fmtSize(f.size)}  ${fmtDateTime(f.mtime)}`),
        );
        grid.appendChild(tile);
      });
      recent.appendChild(grid);
    } catch (e) {
      recent.textContent = '';
      recent.appendChild(h('div', { class: 'red small' }, errMsg(e)));
    }
  }
  bus.on((ev) => {
    if (ev.type !== 'uploads-deleted') return;
    if (capturePath && capturePath.startsWith(ev.path)) {
      capturePath = '';
      clear(imgHost);
      meta.textContent = 'the capture was deleted.';
    }
    loadRecent();
  });
  loadPerBridge(bus, bridgeSettings, loadRecent);
}
