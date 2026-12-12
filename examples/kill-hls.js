(() => {
// Destroy a page's HLS.js instance. A player that cannot reach its segments retries hard enough to
// saturate Chrome's per-host connection pool, so the tab's other fetches crawl.
// Players rarely expose the instance at a documented path, so scan `window` two levels deep for an
// object with `.destroy()` and `.levels`. stopLoad() and detachMedia() come first because destroy()
// alone can leave a fragment request running.

const destroyed = [];

const kill = (hls, path) => {
  if (!hls || typeof hls.destroy !== 'function') return false;
  try { hls.stopLoad && hls.stopLoad(); } catch(e) {}
  try { hls.detachMedia && hls.detachMedia(); } catch(e) {}
  try { hls.destroy(); } catch(e) { destroyed.push(path + ':error(' + e.message + ')'); return false; }
  destroyed.push(path);
  return true;
};

for (const k of Object.keys(window)) {
  try {
    const v = window[k];
    if (!v || typeof v !== 'object') continue;
    for (const kk of Object.keys(v)) {
      try {
        const vv = v[kk];
        if (vv && typeof vv === 'object' && typeof vv.destroy === 'function' && vv.levels) {
          if (kill(vv, 'window.' + k + '.' + kk)) { v[kk] = null; }
        }
      } catch(e) {}
    }
  } catch(e) {}
}

return destroyed.length ? 'killed: ' + destroyed.join(', ') : 'no hls instance found';
})();
