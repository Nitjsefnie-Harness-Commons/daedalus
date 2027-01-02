"""The transport half of the section harness; shares one child module scope
with `_dashsection` and `_dashnode.DOM`."""
TRANSPORT = r"""
const ROUTES = new Map();
const REQUESTS = [];
const REFUSALS = [];
const LEDGER = { command: null, generation: 0, wrong: 0, stale: 0 };

function sectionQueryValue(target, name) {
  const at = target.indexOf('?');
  if (at < 0) return null;
  for (const pair of target.slice(at + 1).split('&')) {
    const eq = pair.indexOf('=');
    const key = eq < 0 ? pair : pair.slice(0, eq);
    if (key === name) return eq < 0 ? '' : pair.slice(eq + 1);
  }
  return null;
}

// `api.js` asks for its own delivery and adds `consume` and `expected` to
// consume what it peeked, so the plan a scenario writes for the poll
// answers both legs and ids it could not have known in advance.
function pollTarget(target) {
  const delivery = sectionQueryValue(target, 'delivery');
  if (delivery === null || !LEDGER.command
      || delivery !== LEDGER.command.did) return target;
  const at = target.indexOf('?');
  const kept = [];
  for (const pair of target.slice(at + 1).split('&')) {
    const eq = pair.indexOf('=');
    const key = pair.slice(0, eq < 0 ? pair.length : eq);
    if (!['delivery', 'consume', 'expected'].includes(key)) kept.push(pair);
  }
  return target.slice(0, at) + '?' + kept.join('&');
}

// The plan is keyed on the whole target, so this reads the planned key
// only to choose the shape of its answer; a scenario's two plans for
// `/command` and `/result` are still two exact targets.
function routeRole(key) {
  const at = key.indexOf('?');
  const path = at < 0 ? key : key.slice(0, at);
  if (path.endsWith('/command')) return 'command';
  if (path.endsWith('/result')) return 'result';
  return 'plain';
}

function readAuthorization(headers) {
  if (headers === undefined || headers === null) return null;
  if (typeof headers !== 'object' || typeof headers.get === 'function'
      || typeof headers.forEach === 'function') {
    throw unmodelled('a Headers bag rather than a plain header object',
                     Object.prototype.toString.call(headers));
  }
  const auth = headers.Authorization;
  return auth === undefined ? null : String(auth);
}

function parseBody(init, target) {
  if (init.body === undefined || init.body === null) return null;
  if (typeof init.body !== 'string') {
    throw unmodelled('a non-string request body for', target);
  }
  try {
    return JSON.parse(init.body);
  } catch (failure) {
    throw new Error('dashboard section harness cannot read the request body '
      + 'for ' + target + ': ' + failure.message);
  }
}

function jsonAnswer(data, status) {
  if (status === undefined) return jsonResponse(data);
  // The only header a shipped fetch path reads; another is refused by name.
  return { ok: status >= 200 && status < 300, status,
           headers: { get: (name) => {
             if (String(name).toLowerCase() !== 'content-type') {
               throw unmodelled('a response header', name);
             }
             return 'application/json';
           } },
           json: async () => data, text: async () => JSON.stringify(data) };
}

// The delivery id is the one number the poll legs have to agree on, so a
// command answer that carries none is answered without one and lets the
// shipped `runCommand` throw its own "no delivery id".
function commandAnswer(spec, body) {
  if (spec.status !== undefined && spec.status !== 200) {
    const failure = spec.json === undefined
      ? { error: spec.error === undefined ? 'command refused' : spec.error }
      : spec.json;
    return jsonAnswer(failure, spec.status);
  }
  LEDGER.command = { id: body.id, did: spec.did === undefined
    ? null : String(spec.did), type: body.type };
  LEDGER.generation += 1;
  openPump();
  return jsonAnswer(spec.did === undefined ? { ok: true }
    : { did: String(spec.did), browser: spec.browser });
}

// A request the scenario never planned is recorded, then refused by a throw,
// `byType` names included.
function refuse(target) {
  REFUSALS.push({ n: REQUESTS.length, target: String(target) });
  throw new Error('unexpected request ' + String(target));
}

// The anchored envelope for the first N polls a plan says to skip, or null
// once they are spent. The plan's members are not validated.
function leading(spec, key, shape, anchored) {
  if (spec[key] === undefined) return null;
  LEDGER[key] += 1;
  return LEDGER[key] <= spec[key]
    ? Object.assign({}, anchored, shape) : null;
}

// A default envelope is anchored on the command received, so it matches. A
// plan's own `envelope` is answered verbatim: that is how a wrong one is set.
function resultAnswer(target, spec) {
  const command = LEDGER.command;
  const anchored = command === null ? null : {
    id: command.id,
    deliveryId: command.did,
    resultGeneration: LEDGER.generation,
  };
  if (sectionQueryValue(target, 'consume') === '1') {
    PUMP.open = false;
    const expected = sectionQueryValue(target, 'expected');
    const answered = { consumed: expected !== null
      && String(LEDGER.generation) === expected,
      resultGeneration: LEDGER.generation };
    if (anchored) Object.assign(answered, anchored);
    return jsonAnswer(Object.assign(answered, spec.envelope || {}));
  }
  if (spec.envelope) return jsonAnswer(spec.envelope);
  if (!anchored) {
    throw unmodelled('a result poll before any command for', target);
  }
  // `byType` patches the anchored envelope by the type of the command received.
  if (spec.byType !== undefined) {
    // Not `in`, which would find a type named `toString`.
    if (!Object.prototype.hasOwnProperty.call(spec.byType, command.type)) {
      refuse(target);
    }
    return jsonAnswer(Object.assign({}, anchored, spec.byType[command.type]));
  }
  // The two states of a shared slot before the result is the caller's: `wrong`
  // is another command's result, `stale` has no generation yet.
  const skipped = leading(spec, 'wrong', { id: 'a command this is not' },
                          anchored)
    || leading(spec, 'stale', { resultGeneration: 0 }, anchored);
  if (skipped) return jsonAnswer(skipped);
  if (spec.pending
      || (spec.result === undefined && spec.error === undefined)) {
    return jsonAnswer({ pending: true });
  }
  return jsonAnswer(Object.assign(anchored, {
    result: spec.result,
    error: spec.error === undefined ? null : spec.error,
  }));
}

globalThis.fetch = async (target, init) => {
  const options = init === undefined ? {} : init;
  const whole = String(target);
  const authorization = readAuthorization(options.headers);
  const body = parseBody(options, whole);
  REQUESTS.push({
    n: REQUESTS.length + 1,
    target: whole,
    method: options.method ? String(options.method) : 'GET',
    authorization,
    body,
  });
  const key = pollTarget(whole);
  const spec = ROUTES.get(key);
  if (!spec) refuse(whole);
  const role = routeRole(key);
  if (role === 'command') return commandAnswer(spec, body);
  if (role === 'result') return resultAnswer(whole, spec);
  return jsonAnswer(spec.json, spec.status);
};

const drive = {
  route(target, spec) {
    const key = String(target);
    if (ROUTES.has(key)) throw new Error('route already planned: ' + key);
    ROUTES.set(key, spec || {});
    return key;
  },
  selector(selector, element) {
    const key = String(selector);
    if (SELECTORS.has(key)) {
      throw new Error('selector already registered: ' + key);
    }
    SELECTORS.set(key, element);
    return key;
  },
  planned() { return Array.from(ROUTES.keys()); },
  live() { return PARKED.filter(Boolean).map((slot) => slot.id); },
  // The delay a parked slot was asked for, which its id does not carry.
  delays() { return PARKED.filter(Boolean).map((slot) => slot.delay); },
  fire(id) {
    const slot = PARKED[id - 1];
    if (!slot) throw new Error('no parked timer with id ' + id);
    slot.callback(...slot.extra);
    if (slot.kind === 'timeout') PARKED[id - 1] = null;
    return id;
  },
};

const pause = (ms) => new Promise((resolve) => realSetTimeout(resolve, ms));

// So one `settle()` lets a command in flight finish: the pump turns while its
// window is open, and the callback runs once nothing is left to spend.
globalThis.setImmediate = (callback) => hostImmediate(function turn() {
  if (PUMP.open && spendOne()) { hostImmediate(turn); return; }
  callback();
});

// The two import checkpoints belong to the shell because `load` is the
// only way a scenario reaches a module, and a scenario that emitted them
// itself could emit them out of order or not at all.
function sectionLoad(name) {
  const at = MODULES.indexOf(name);
  if (at < 0) throw new Error('no module argument for ' + name);
  phase('dashboard module import started');
  return import(pathToFileURL(process.argv[at + 1]).href)
    .then((loaded) => {
      phase('dashboard module imported');
      return loaded;
    });
}

function sectionReport(extra) {
  phase('dashboard call settled');
  phase('dashboard harness finished');
  process.stdout.write(JSON.stringify(Object.assign({
    requests: REQUESTS,
    unplanned: REFUSALS,
    timers: drive.live(),
    clicks: CLICKS,
    errors: ERRORS,
    storage: Object.fromEntries(STORAGE),
  }, extra || {})));
}
"""
