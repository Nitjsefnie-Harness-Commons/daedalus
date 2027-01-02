// Daedalus extension background service worker.
/* global handleScreenshot */
/* global handleCookies, handleSetCookie */
/* global handleRemoveCookie, handleClearCookies */
/* global handleBlockRequests, handleUnblockRequests */
/* global handleListBlockRules */
/* global handleCloseTab, handleOpenTab, handleOpenTabs, handleFocusTab */
/* global handleNavigate, handleReload, handleInjectCss, handleRemoveCss */
/* global handleExtReload, handleFetchTimings */
/* global handleCdp */
/* global handleNetCapture, handleNetCaptureStop */
/* global handleNetCaptureGet */
/* global handleStoreHotfix, handleClearHotfix */
/* global handleClearAllHotfixes, handleSetPermanent */
/* global handleListHotfixes */
/* global handleAllowSegmentOrigin, handleRevokeSegmentOrigin */
/* global handleListSegmentOrigins */
/* global handleEval, _withRelayPriority */
/* global config, loadConfig, _executionContext, postResult */
/* global registerAllTabs */
/* global sseAbort, startStream, ensureKeepAlive */
/* exported DEFAULT_SERVER, dispatchCommand */

const VERSION = '0.30.0.1';
// No default server: a shipped hostname would make every install call home. The
// extension stays idle until the options page sets a URL.
/* eslint-disable-next-line no-unused-vars */
const DEFAULT_SERVER = '';

importScripts(
  'worker/util.js',
  'worker/exec_timing.js',
  'worker/config.js',
  'worker/registry.js',
  'worker/capture.js',
  'worker/cookies.js',
  'worker/blocking.js',
  'worker/tabs.js',
  'worker/cdp_attach.js',
  'worker/cdp.js',
  'worker/netcapture.js',
  'worker/hotfix_scope.js',
  'worker/hotfixes.js',
  'worker/segment_mint.js',
  'worker/evaluate.js',
  'worker/stream.js',
  'worker/gm_storage.js',
  'worker/downloads.js',
  'worker/messaging.js');

/* eslint-disable-next-line no-unused-vars */
function dispatchCommand(receivedCommand) {
  return _withRelayPriority(() => {
    const cmd = Object.freeze({
      ...receivedCommand,
      _execution: _executionContext(receivedCommand),
    });
    const type = cmd.type || (cmd.code ? 'eval' : 'unknown');
    switch (type) {
      case 'screenshot': return handleScreenshot(cmd);
      case 'cookies': return handleCookies(cmd);
      case 'set-cookie': return handleSetCookie(cmd);
      case 'remove-cookie': return handleRemoveCookie(cmd);
      case 'clear-cookies': return handleClearCookies(cmd);
      case 'block-requests': return handleBlockRequests(cmd);
      case 'unblock-requests': return handleUnblockRequests(cmd);
      case 'list-block-rules': return handleListBlockRules(cmd);
      case 'fetch-timings': return handleFetchTimings(cmd);
      case 'ext-reload': return handleExtReload(cmd);
      case 'open-tab': return handleOpenTab(cmd);
      case 'open-tabs': return handleOpenTabs(cmd);
      case 'focus-tab': return handleFocusTab(cmd);
      case 'navigate': return handleNavigate(cmd);
      case 'reload': return handleReload(cmd);
      case 'close-tab': return handleCloseTab(cmd);
      case 'inject-css': return handleInjectCss(cmd);
      case 'remove-css': return handleRemoveCss(cmd);
      case 'cdp': return handleCdp(cmd);
      case 'net-capture': return handleNetCapture(cmd);
      case 'net-capture-stop': return handleNetCaptureStop(cmd);
      case 'net-capture-get': return handleNetCaptureGet(cmd);
      case 'store-hotfix': return handleStoreHotfix(cmd);
      case 'clear-hotfix': return handleClearHotfix(cmd);
      case 'clear-all-hotfixes': return handleClearAllHotfixes(cmd);
      case 'list-hotfixes': return handleListHotfixes(cmd);
      case 'set-permanent': return handleSetPermanent(cmd);
      case 'allow-segment-origin': return handleAllowSegmentOrigin(cmd);
      case 'revoke-segment-origin': return handleRevokeSegmentOrigin(cmd);
      case 'list-segment-origins': return handleListSegmentOrigins(cmd);
      case 'eval': return handleEval(cmd);
      default: return postResult(
        cmd._execution, null, 'Unknown command type: ' + type, 'extension');
    }
  });
}

chrome.alarms.onAlarm.addListener(async (alarm) => {
  if (alarm.name === 'daedalus-heartbeat') {
    // The alarm can fire before loadConfig resolves after a worker restart.
    if (!config.token) {
      try {
        await loadConfig();
      } catch (err) {
        // Chrome discards an onAlarm listener's return value, so a rejection would
        // escape unhandled; skip the tick and let the next one retry.
        console.warn('[Daedalus] heartbeat config read failed; '
          + 'next tick will retry', err);
        return;
      }
    }
    ensureKeepAlive();
    registerAllTabs();
    if (!sseAbort && config.token) {
      console.log('[Daedalus] Heartbeat: stream dead, restarting');
      startStream();
    }
  }
});

chrome.runtime.onConnect.addListener((port) => {
  if (port.name === 'keepalive') {
    // An open content-script port keeps the worker alive; a message resets Chrome's
    // 5-minute long-lived-port timeout.
    port.onMessage.addListener(() => {
      // A ping is enough to keep the worker alive.
    });
    port.onDisconnect.addListener(() => {});
    if (!sseAbort && config.token) {
      console.log('[Daedalus] Keep-alive connect: restarting stream');
      startStream();
    }
  }
});

loadConfig().then(() => {
  console.log(`[Daedalus] Extension v${VERSION} — token: ${config.token.substring(0, 8)}...`);
  ensureKeepAlive();
  startStream();
  registerAllTabs();
}).catch((err) => {
  console.warn('[Daedalus] boot config read failed; heartbeat will retry', err);
}).finally(() => {
  // chrome.alarms survives worker kills (setInterval does not); arm it even if the read failed.
  chrome.alarms.create('daedalus-heartbeat', { periodInMinutes: 0.5 });
});
