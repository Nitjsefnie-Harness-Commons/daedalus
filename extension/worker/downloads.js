/* exported handleGmDownload */

// In session storage, since a download can outlive this worker.
const _downloadKey = (id) => 'daedalus-download-' + id;

async function _downloadEnded(id, state, reason) {
  const key = _downloadKey(id);
  const asker = (await chrome.storage.session.get(key))[key];
  if (!asker) return;
  await chrome.storage.session.remove(key);
  await chrome.tabs.sendMessage(asker.tabId, {
    type: 'gm-download', reqId: asker.reqId,
    error: state === 'complete' ? null : `download interrupted: ${reason}`,
  }, { documentId: asker.documentId }).catch(() => {});
}

chrome.downloads.onChanged.addListener(({ id, state, error }) => {
  if (state && state.current !== 'in_progress') {
    _downloadEnded(id, state.current, error && error.current);
  }
});

async function handleGmDownload(msg, sender) {
  if (typeof msg.url !== 'string') {
    throw new Error('download requires a string URL');
  }
  // A download sends the profile's cookies, which a page's own fetch cannot.
  let protocol = '';
  try { protocol = new URL(msg.url).protocol; } catch {}
  if (protocol !== 'http:' && protocol !== 'https:') {
    throw new Error('download accepts http: and https: URLs only');
  }
  const downloadId = await chrome.downloads.download(
    { url: msg.url, filename: msg.filename });
  // Page-chosen: a number cannot fill the storage.
  await chrome.storage.session.set({ [_downloadKey(downloadId)]: {
    tabId: sender.tab.id, documentId: sender.documentId,
    reqId: Number(msg.reqId) } });
  // It may have ended before this.
  const [item] = await chrome.downloads.search({ id: downloadId });
  if (item && item.state !== 'in_progress') {
    await _downloadEnded(downloadId, item.state, item.error);
  }
  return { downloadId };
}
