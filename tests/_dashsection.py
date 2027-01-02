"""The strict harness every `dashboard/sections/*.js` suite shares:
`_dashnode.DOM` plus fills that refuse by name."""
from _dashnode import DOM as _DOM
from _dashsection_transport import TRANSPORT as _TRANSPORT
from _dashshell import dashboard_module as section_path
from _dashshell import run_scenario

__all__ = ['SHELL', 'section_runner', 'section_path']


_ELEMENTS = r"""
import { setImmediate as hostImmediate, setTimeout as realSetTimeout }
  from 'node:timers';

const STORAGE = new Map();
const CLICKS = clicks;
const ERRORS = [];
const SELECTORS = new Map();
const LISTENERS = [];
const PARKED = [];

// Only the pump moves this, and only while a command window is open, so a
// scenario that never runs a command reads the host clock unchanged.
const hostNow = Date.now;
let SPENT = 0;
Date.now = () => hostNow() + SPENT;

function unmodelled(what, value) {
  return new Error('dashboard section harness does not model ' + what
    + ': ' + String(value));
}

function sectionDescribe(value) {
  try {
    if (typeof value === 'string') return value;
    if (value && typeof value.message === 'string') return value.message;
    return String(value);
  } catch (failure) {
    return '[unprintable value]';
  }
}

const realConsoleError = console.error.bind(console);
console.error = (...args) => {
  ERRORS.push(args.map(sectionDescribe).join(' '));
  realConsoleError(...args);
};

class DashEl extends El {
  constructor(tag) {
    super(tag);
    this._classes = this._classes || [];
    this._parent = null;
  }
  get className() { return this._classes.join(' '); }
  set className(v) { this._classes = String(v).split(' ').filter(Boolean); }
  // The base constructor assigns its no-op class set; swallowing that one
  // assignment is what keeps it off the instance, where it would shadow
  // the getter below and make every `classList` read answer the stub.
  set classList(_stub) { return undefined; }
  get classList() {
    if (!this._classList) {
      const el = this;
      this._classList = {
        add(name) {
          const key = String(name);
          if (!el._classes.includes(key)) el._classes.push(key);
        },
        remove(name) {
          const key = String(name);
          const at = el._classes.indexOf(key);
          if (at >= 0) el._classes.splice(at, 1);
        },
        contains(name) { return el._classes.includes(String(name)); },
        get value() { return el._classes.join(' '); },
        get length() { return el._classes.length; },
      };
    }
    return this._classList;
  }
  get parentNode() { return this._parent; }
  get nextSibling() {
    const kids = this._parent ? this._parent.children : null;
    if (!kids) return null;
    const at = kids.indexOf(this);
    if (at < 0 || at + 1 >= kids.length) return null;
    return kids[at + 1];
  }
  appendChild(child) {
    const done = super.appendChild(child);
    child._parent = this;
    return done;
  }
  append(...items) {
    for (const item of items) {
      this.appendChild(item instanceof El ? item : textNode(item));
    }
  }
  removeChild(child) {
    if (this.children.indexOf(child) < 0) {
      throw unmodelled('removeChild of a non-child', child.tag);
    }
    const done = super.removeChild(child);
    child._parent = null;
    return done;
  }
  insertBefore(node, reference) {
    if (!(node instanceof El)) throw unmodelled('an insertBefore node', node);
    const kids = this.children;
    let at = kids.length;
    if (reference !== undefined && reference !== null) {
      at = kids.indexOf(reference);
      if (at < 0) {
        throw unmodelled('an insertBefore reference outside the parent',
                         reference.tag);
      }
    }
    kids.splice(at, 0, node);
    node._parent = this;
    return node;
  }
  remove() {
    if (!this._parent) throw unmodelled('a remove outside the tree', this.tag);
    this._parent.removeChild(this);
  }
  get innerHTML() { throw unmodelled('an innerHTML read', this.tag); }
  set innerHTML(v) {
    const parsed = parseFragment(v);
    this.children = [];
    this.text = '';
    if (parsed) this.appendChild(parsed);
  }
}
El = DashEl;

// The shipped sections assign one bare `<div class="...">` with text, or
// the empty string; anything else is refused by name.
function parseFragment(html) {
  const text = String(html).trim();
  if (text === '') return null;
  const end = text.lastIndexOf('</div>');
  if (!text.startsWith('<div') || end !== text.length - 6) {
    throw unmodelled('an innerHTML assignment of', text);
  }
  const inner = text.slice(5, end);
  const gt = inner.indexOf('>');
  if (gt < 0) throw unmodelled('an innerHTML assignment of', text);
  const body = inner.slice(gt + 1);
  const attrs = inner.slice(0, gt);
  if (body.indexOf('<') >= 0 || body.indexOf('>') >= 0) {
    throw unmodelled('an innerHTML assignment of', text);
  }
  const eq = attrs.indexOf('=');
  const name = eq < 0 ? '' : attrs.slice(0, eq).trim();
  const raw = eq < 0 ? '' : attrs.slice(eq + 1).trim();
  if (name !== 'class' || raw.length < 2 || raw[0] !== '"'
      || raw[raw.length - 1] !== '"' || raw.indexOf('=') >= 0) {
    throw unmodelled('an innerHTML assignment of', text);
  }
  const node = new El('div');
  node.className = raw.slice(1, -1);
  if (body !== '') node.appendChild(textNode(body));
  return node;
}

globalThis.document.body = new El('body');
globalThis.document.querySelector = (selector) => {
  const key = String(selector);
  if (!SELECTORS.has(key)) throw new Error('unmodeled selector ' + key);
  return SELECTORS.get(key);
};
globalThis.localStorage = {
  getItem: (key) => (STORAGE.has(String(key)) ? STORAGE.get(String(key))
    : null),
  setItem: (key, value) => { STORAGE.set(String(key), String(value)); },
  removeItem: (key) => { STORAGE.delete(String(key)); },
  clear: () => { STORAGE.clear(); },
};

function sectionPark(kind, callback, delay, ...extra) {
  PARKED.push({ id: PARKED.length + 1, kind, callback, extra,
                delay: Number(delay) || 0 });
  return PARKED.length;
}

function sectionClearParked(id) {
  if (!(id >= 1 && id <= PARKED.length)) return false;
  if (!PARKED[id - 1]) return false;
  PARKED[id - 1] = null;
  return true;
}

globalThis.setTimeout = (callback, delay, ...extra) => (
  sectionPark('timeout', callback, delay, ...extra));
globalThis.clearTimeout = (id) => { sectionClearParked(id); };
globalThis.setInterval = (callback, delay, ...extra) => (
  sectionPark('interval', callback, delay, ...extra));
globalThis.clearInterval = (id) => { sectionClearParked(id); };

// `api.js` sleeps between result polls, which no scenario can drive from
// outside its own `await`. So an answered `/command` opens a window in which
// the pump fires those sleeps, one a turn, on the virtual clock. It knows them
// by their delay and leaves every other timer parked. Every command timing
// out means that the cadence below no longer matches `api.js`.
const POLL_CADENCE_MS = 250;
const PUMP = { open: false, at: 0, delay: 0 };

function spendOne() {
  if (!PUMP.open) return false;
  while (PUMP.at < PARKED.length) {
    const slot = PARKED[PUMP.at];
    PUMP.at += 1;
    if (!slot || slot.kind !== 'timeout') continue;
    if (slot.delay !== PUMP.delay) continue;
    PARKED[PUMP.at - 1] = null;
    SPENT += slot.delay;
    slot.callback(...slot.extra);
    return true;
  }
  return false;
}

function pumpStep() {
  if (spendOne()) { hostImmediate(pumpStep); return; }
  PUMP.open = false;
}

function openPump() {
  PUMP.at = PARKED.length;
  PUMP.delay = POLL_CADENCE_MS;
  PUMP.open = true;
  hostImmediate(pumpStep);
}

// Like the bus of `app.js`: a failing listener is reported and silences no
// other, `on` answers the unsubscribe, and the dispatch iterates live. An
// Array where `app.js` has a `Set`: one function registered twice fires twice.
const bus = {
  on(fn) {
    LISTENERS.push(fn);
    return () => {
      const at = LISTENERS.indexOf(fn);
      if (at >= 0) LISTENERS.splice(at, 1);
    };
  },
  emit(event) {
    for (const fn of LISTENERS) {
      try { fn(event); } catch (failure) { console.error(failure); }
    }
  },
};
"""


SHELL = _DOM + _ELEMENTS + _TRANSPORT


def section_runner(scenario, sections, *, plan, setup, by_type=None):
    # `setup`, `plan` and `by_type` are passed in because the six suites
    # default them differently; `by_type` is added only when set, as some
    # `scenario`s lack it.
    def _run(body, *, setup=setup, answers=(), plan=plan, by_type=by_type):
        extra = {} if by_type is None else {'by_type': by_type}
        return run_scenario(
            scenario(body, setup=setup, answers=answers, plan=plan, **extra),
            modules=sections, shell=SHELL)
    return _run
