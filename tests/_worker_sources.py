"""Discover and load the extension service worker's classic scripts."""
import ast
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BACKGROUND_PATH = ROOT / 'extension' / 'background.js'

_JS_IDENTIFIER = r'[A-Za-z_$][\w$]*'


def directive_entries(source, directive):
    names = []
    pattern = re.compile(rf'/\*\s*{directive}\b([^*]*)\*/')
    for match in pattern.finditer(source):
        for item in match.group(1).split(','):
            name = item.strip().partition(':')[0]
            if name:
                assert re.fullmatch(_JS_IDENTIFIER, name), (
                    f'unreadable {directive} directive entry {name!r}')
                names.append(name)
    return names


def imported_worker_paths(background_path=BACKGROUND_PATH):
    background_path = Path(background_path)
    source = background_path.read_text(encoding='utf-8')
    calls = re.findall(
        r'^importScripts\((.*?)\);\s*$', source,
        flags=re.MULTILINE | re.DOTALL)
    assert len(calls) == 1, (
        f'expected one importScripts call in {background_path}, found '
        f'{len(calls)}')
    try:
        names = ast.literal_eval('[' + calls[0] + ']')
    except (SyntaxError, ValueError) as error:
        raise AssertionError(
            f'importScripts arguments are not string literals: {error}') \
            from error
    assert all(isinstance(name, str) for name in names), (
        'importScripts arguments must all be string literals')
    return tuple(background_path.parent / name for name in names)


def worker_source_paths(background_path=BACKGROUND_PATH):
    background_path = Path(background_path)
    return (background_path, *imported_worker_paths(background_path))


def _worker_sources():
    return [
        (path.relative_to(ROOT).as_posix(), path.read_text(encoding='utf-8'))
        for path in worker_source_paths()
    ]


def import_scripts_stub(context_name, trace_map_name=None):
    # Node's vm is not a security boundary: hostile worker source can forge the
    # trace array. It shows what an honest split loads, nothing more.
    trace_registration = ''
    if trace_map_name is not None:
        trace_registration = (
            f'{trace_map_name}.set('
            f'{context_name}, loadedWorkerSourcePaths);')
    return r"""
const loadedWorkerSourcePaths = [];
__TRACE_REGISTRATION__
__CONTEXT__.importScripts = (...sourceNames) => {
  for (const sourceName of sourceNames) {
    const sourcePath = require('path').resolve(
      require('path').dirname(backgroundPath), sourceName);
    loadedWorkerSourcePaths.push(sourcePath);
    vm.runInContext(
      fs.readFileSync(sourcePath, 'utf8'), __CONTEXT__,
      { filename: sourcePath });
  }
};
""".replace('__CONTEXT__', context_name).replace(
        '__TRACE_REGISTRATION__', trace_registration)


# Each factory here has one copy: the cross-file duplicate check reads parsed
# Python, so a copy inside a string literal is invisible to it and would drift.
RESPONSE_STUB = r"""
function response(status, data) {
  return {
    ok: status >= 200 && status < 300,
    status,
    body: null,
    json: async () => data,
    text: async () => JSON.stringify(data),
  };
}
"""

TEXT_NODE_STUB = r"""function textNode(value) {
  const node = new El('#text');
  node.text = String(value);
  return node;
}
"""

# No wall-clock margin: one settled turn of the event loop.
DELAY_STUB = r"""
function delay() {
  return new Promise((resolve) => setImmediate(resolve));
}
"""

# Clock doubles for the exec-timing controls: the fixed fractional values
# expose a rounded or Date.now-based stamp. Flag `1` adds the bridge's
# `_timing`; any flag but `0` is a JSON `_timing`.
CLOCK_DOUBLES = r"""
const clockReads = { worker: 0, page: 0, date: 0 };
const workerClock = { timeOrigin: 1700000000000.25, now: () => 0.5 };
const pageClock = {
  poisoned: false,
  get timeOrigin() { clockReads.page++; return 1600000000000.25; },
  now() {
    if (this.poisoned) throw new Error('page killed performance.now');
    return 0.5;
  },
};
function countedPerformance(sandbox, clock) {
  return Object.defineProperty(sandbox, 'performance', {
    get() {
      if (clock === workerClock) clockReads.worker++;
      return clock || performance;
    },
  });
}
function deliverFrame(context, command, flag) {
  if (flag === '1') {
    command._timing = { srv_enqueue_us: 1, srv_write_us: 2 };
  } else if (flag !== '0') {
    command._timing = JSON.parse(flag);
  }
  context.__countDate = () => clockReads.date++;
  vm.runInContext(
    'Date.now = () => { __countDate(); return 1700000000000; };', context);
  Object.assign(clockReads, { worker: 0, page: 0, date: 0 });
  context.frame = 'event: command\ndata: ' + JSON.stringify(command) + '\n\n';
  vm.runInContext('parseSSEChunk(frame)', context);
}
"""

COPY_STUB = r"""
function copy(value) {
  return value === undefined
    ? undefined
    : JSON.parse(JSON.stringify(value));
}
"""

# Of the seven suites splicing this in directly, only the register-throttle,
# close-tab and mint harnesses call it; the relay, CDP, overlap, boundary and
# netcapture suites reach it through a shared harness module and do call it.
# Measured by instrumenting the factory.
STREAM_RESPONSE = r"""
function streamResponse(answer) {
  if (answer === 'hang') {
    return {
      ok: true,
      status: 200,
      body: {
        getReader: () => ({
          read: () => new Promise(() => {}),
          cancel: () => Promise.resolve(),
        }),
      },
    };
  }
  return response(answer, { error: 'disabled' });
}
"""
RELAY_CONTEXT = r"""
const context = vm.createContext({
  chrome,
  fetch: bridgeFetch,
  crypto: { randomUUID: () => 'relay-1' },
  AbortController,
  TextDecoder,
  URL, navigator: { userAgent: "Chrome/148" },
  performance,
  atob,
  btoa,
  setTimeout: () => 1,
  clearTimeout() {},
  setInterval: () => 1,
  clearInterval() {},
  console: { log() {}, warn() {}, error() {} },
});
""" + import_scripts_stub('context') + r"""
"""


def chrome_stub(token, server, send_command):
    # The text closes over `released` (caller's array) and `pendingResolve`
    # (caller's `let`), which `Runtime.releaseObject` bookkeeping mutates; the
    # caller defines both under these names, and `send_command` shares them.
    template = r"""
const sessionStore = {};
const chrome = {
  storage: {
    session: {
      get: async (key) => ({ [key]: sessionStore[key] }),
      set: async (entries) => { Object.assign(sessionStore, entries); },
      remove: async (key) => { delete sessionStore[key]; },
    },
    local: {
      get: async () => ({
        'daedalus-token': __TOKEN__,
        'daedalus-server': __SERVER__,
      }),
      set: async () => {},
      remove: async () => {},
    },
    onChanged: eventTarget(),
  },
  tabs: {
    onUpdated: eventTarget(),
    onCreated: eventTarget(), onReplaced: eventTarget(),
    onRemoved: eventTarget(),
    query(_query, callback) {
      const tabs = [{ id: 7, url: '', title: 'Page' }];
      if (callback) {
        callback(tabs);
        return undefined;
      }
      return Promise.resolve(tabs);
    },
    get: async (id) => ({ id }),
  },
  debugger: {
    onEvent: eventTarget(),
    onDetach: eventTarget(),
    attach: async () => {},
    detach: async () => {},
    sendCommand: async (_target, method, params) => {
      if (method === 'Runtime.releaseObject') {
        released.push(params.objectId);
        if (params.objectId === 'pending-original' && pendingResolve) {
          const resolve = pendingResolve;
          pendingResolve = null;
          setImmediate(() => resolve({
            result: { objectId: 'pending-late' },
          }));
        }
        return {};
      }
      return __SEND_COMMAND__(_target, method, params);
    },
  },
  scripting: { executeScript: async () => [{ result: false }] },
  runtime: {
    onMessage: eventTarget(),
    onConnect: eventTarget(),
    getPlatformInfo() {},
    getManifest: () => ({ version: '0.18.0' }),
  },
  downloads: { onChanged: eventTarget() },
  alarms: { onAlarm: eventTarget(), create() {} },
};
"""
    return (template
            .replace('__TOKEN__', token)
            .replace('__SERVER__', server)
            .replace('__SEND_COMMAND__', send_command))


# Page globals (`crypto`, the document) that both content.js and page.js use at
# load. Only members those scripts read are here; `getAttribute` is absent
# because only the hotfix harness's own document double reads it. The attribute
# store is real: a documentElement that swallowed the write would let a control
# pass against a page that planted nothing.
CONTENT_SCRIPT_PAGE = r"""
function contentScriptPage() {
  const attributes = new Map();
  return {
    crypto: { randomUUID: () => 'content-doc-token' },
    MutationObserver: class { observe() {} },
    document: {
      documentElement: {
        setAttribute(name, value) { attributes.set(name, String(value)); },
        removeAttribute(name) { attributes.delete(name); },
      },
      addEventListener() {},
      removeEventListener() {},
      head: { appendChild() {} },
      createElement: () => ({
        remove() {}, set onload(_listener) {}, set onerror(_listener) {},
      }),
    },
  };
}
"""


def event_target_stub():
    # `dispatch` is opt-in (`eventTarget(retained, true)`) so a harness that
    # never fires an event has no listener run behind its back. It calls a
    # snapshot of the listeners and swallows their exceptions silently; a
    # harness needing to see one wraps its own listener.
    return r"""
function eventTarget(retained = [], dispatches = false) {
  const target = {
    addListener(listener) { retained.push(listener); },
    removeListener: (gone) => retained.splice(retained.indexOf(gone), 1),
    listeners: retained,
  };
  if (dispatches) {
    target.dispatch = (...args) => {
      for (const listener of [...retained]) {
        try {
          listener(...args);
        } catch (_) { /* a real event target isolates this too */ }
      }
    };
  }
  return target;
}
"""


def resolve_target_stub():
    # Chrome resolves a bare `tabId` to whatever holds the tab at injection
    # time and a `documentIds` target to the document it names, refusing one
    # that is gone. An unmodelled shape is refused by name, since silently
    # accepting it would manufacture a false green. The doubles store documents
    # differently, so the caller supplies `find(id)` and `current()`, as
    # functions because the live document changes under navigation.
    return r"""
function resolveTarget(target, find, current) {
  if (!target || target.tabId === undefined) {
    throw new Error('unmodelled injection target ' + JSON.stringify(target));
  }
  const shape = Object.keys(target).sort().join(',');
  if (shape === 'tabId') return current();
  if (shape === 'documentIds,tabId') {
    const named = target.documentIds;
    if (!Array.isArray(named) || named.length !== 1) {
      throw new Error('unmodelled documentIds ' + JSON.stringify(named));
    }
    const doc = find(named[0]);
    if (!doc || !doc.live) {
      throw new Error('Cannot access contents of the page');
    }
    return doc;
  }
  throw new Error('unmodelled injection target ' + shape);
}
"""
