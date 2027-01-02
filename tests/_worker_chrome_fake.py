"""The tail of a fake `chrome` object literal for a Node-hosted worker."""

# Needs `messageListeners` and the `event_target_stub` `eventTarget` factory
# (from `_worker_sources`) in scope, so `onMessage` records the worker's
# listener for the harness's `send()`.
INERT_WORKER_APIS = r"""
  scripting: {
    executeScript: async () => { throw new Error('unavailable'); },
  },
  debugger: {
    onEvent: eventTarget(),
    onDetach: eventTarget(),
    attach: async () => { throw new Error('unavailable'); },
    detach: async () => {},
    sendCommand: async () => ({}),
  },
  runtime: {
    lastError: null,
    onMessage: eventTarget(messageListeners),
    onConnect: eventTarget(),
    getPlatformInfo() {},
    getManifest: () => ({ version: '0.0.0' }),
  },
  downloads: { onChanged: eventTarget() },
  alarms: {
    onAlarm: eventTarget(),
    create() {},
  },
"""
