// Daedalus page-context script (MAIN world); talks to content.js via window.postMessage.

(function() {
  'use strict';

  const _pending = {};
  let _reqId = 0;
  const _backstops = {};
  // The relay's default fetch timeout and its wait on each body slice.
  const RELAY_TIMEOUT_MS = 60000, RELAY_SLICE_WAIT_MS = 10000;
  // Covers the hop before the relay's timer starts, and a worker wake-up.
  const BACKSTOP_MARGIN_MS = 5000;
  const TIMER_MAX_MS = 2 ** 31 - 1;
  function _settle(reqId) {
    delete _pending[reqId];
    clearTimeout(_backstops[reqId] && _backstops[reqId].timer);
    delete _backstops[reqId];
  }

  window.addEventListener('message', (e) => {
    if (e.source !== window || !e.data || e.data.direction !== 'daedalus-bg-to-page') return;
    const msg = e.data;
    const cb = _pending[msg.reqId];
    if (!cb) return;

    if (msg.handler === 'xmlhttpRequest') {
      if (msg.event === 'slice') {
        _backstops[msg.reqId].arm(RELAY_SLICE_WAIT_MS);
      } else if (msg.event === 'load') {
        _settle(msg.reqId);
        let response = msg.data;
        if (cb._responseType === 'arraybuffer' && typeof response === 'string') {
          const binary = atob(response);
          const bytes = new Uint8Array(binary.length);
          for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
          response = bytes.buffer;
        }
        if (cb.onload) cb.onload({
          status: msg.status,
          statusText: msg.statusText || '',
          responseHeaders: msg.headers || '',
          response: response,
          responseText: typeof response === 'string' ? response : undefined,
          finalUrl: msg.finalUrl || '',
        });
      } else if (msg.event === 'error') {
        _settle(msg.reqId);
        if (cb.onerror) cb.onerror({ error: msg.error });
      } else if (msg.event === 'timeout') {
        _settle(msg.reqId);
        if (cb.ontimeout) cb.ontimeout({});
      }
    } else if (msg.handler === 'openInTab') {
      delete _pending[msg.reqId];
    } else if (msg.handler === 'getValue') {
      if (msg.error && cb.reject) cb.reject(new Error(msg.error));
      else if (cb.resolve) cb.resolve(msg.value);
      delete _pending[msg.reqId];
    } else if (msg.handler === 'setValue' || msg.handler === 'deleteValue') {
      if (msg.error && cb.reject) cb.reject(new Error(msg.error));
      else if (cb.resolve) cb.resolve();
      delete _pending[msg.reqId];
    } else if (msg.handler === 'listValues') {
      if (msg.error && cb.reject) cb.reject(new Error(msg.error));
      else if (cb.resolve) cb.resolve(msg.keys);
      delete _pending[msg.reqId];
    } else if (msg.handler === 'download') {
      if (msg.event === 'load' && cb.onload) cb.onload();
      if (msg.event === 'error' && cb.onerror) cb.onerror({ error: msg.error });
      delete _pending[msg.reqId];
    } else if (msg.handler === 'setClipboard') {
      if (msg.error && cb.reject) cb.reject(new Error(msg.error));
      else if (cb.resolve) cb.resolve();
      delete _pending[msg.reqId];
    } else if (msg.handler === 'segmentJob') {
      if (msg.error && cb.reject) cb.reject(new Error(msg.error));
      else if (cb.resolve) cb.resolve(msg.sig);
      delete _pending[msg.reqId];
    } else {
      // notification and addStyle are fire and forget.
      if (cb.resolve) cb.resolve();
      delete _pending[msg.reqId];
    }
  });

  // CSP fallback: when 'unsafe-eval' is forbidden, inject <script src="blob:...">. It
  // survives 'strict-dynamic' (page.js is extension-trusted) and an explicit `blob:` source;
  // inline script injection is rejected by CSPs with neither strict-dynamic nor 'unsafe-inline'.
  function _isCspEval(err) {
    const msg = (err && (err.message || String(err))) || '';
    return err instanceof EvalError || msg.indexOf('unsafe-eval') !== -1;
  }
  // Agents often wrap code in IIFEs like `(async()=>{return X})()`; the statement-style wrap
  // would discard the return value. Parsed in an async context so top-level `await` passes.
  function _isExpression(codeExpr) {
    try { new Function('return (async()=>{return (' + codeExpr + ')})()'); return true; }
    catch (_) { return false; }
  }
  function _stripTrailing(code) {
    return code.replace(/[\s;]+$/, '');
  }
  function _wrap(code, key, hasAwait, hasReturn) {
    const codeExpr = _stripTrailing(code);
    const isExpr = _isExpression(codeExpr);
    if (hasAwait) {
      if (isExpr) {
        return "(async()=>{try{const __r=await(async()=>{return (" + codeExpr + ")})();window['" + key + "']={r:__r}}catch(e){window['" + key + "']={e:e.message||String(e)}}})()";
      }
      return "(async()=>{try{const __r=await(async()=>{" + code + "})();window['" + key + "']={r:__r}}catch(e){window['" + key + "']={e:e.message||String(e)}}})()";
    } else if (hasReturn) {
      if (isExpr) {
        return "try{window['" + key + "']={r:(" + codeExpr + ")}}catch(e){window['" + key + "']={e:e.message||String(e)}}";
      }
      return "try{window['" + key + "']={r:(()=>{" + code + "})()}}catch(e){window['" + key + "']={e:e.message||String(e)}}";
    } else {
      return "try{window['" + key + "']={r:(" + code + ")}}catch(e){window['" + key + "']={e:e.message||String(e)}}";
    }
  }

  window.addEventListener('message', (e) => {
    if (e.source !== window || !e.data || e.data.direction !== 'daedalus-eval') return;
    const { id, relayId, code } = e.data;
    const key = '__daedalus_' + relayId;
    const hasAwait = code.includes('await');
    const hasReturn = /\breturn\b/.test(code);
    const timing = e.data.timing ? { ...e.data.timing } : null;
    const stamp = (name) => {
      try { timing[name] = performance.timeOrigin + performance.now(); } catch (_) {}
    };
    if (timing) stamp('pg_recv');
    let t0;
    try { t0 = performance.now(); } catch (_) {}

    const post = (fields) => {
      let ms;
      try {
        if (t0 !== undefined) ms = +(performance.now() - t0).toFixed(1);
      } catch (_) {}
      const message = { direction: 'daedalus-eval-result', id, relayId, ...fields, ms };
      if (timing) stamp('pg_done');
      window.postMessage(timing ? { ...message, timing } : message, '*');
    };
    const postR = (r) => post({ r });
    const postE = (err) => post({ e: (err && (err.message || String(err))) });

    const runCspFallback = () => {
      const wrapped = _wrap(code, key, hasAwait, hasReturn);
      let done = false;
      let cspBlocked = false;
      const cspListener = (ev) => {
        if (ev && ev.effectiveDirective && ev.effectiveDirective.indexOf('script') !== -1) {
          cspBlocked = true;
        }
      };
      document.addEventListener('securitypolicyviolation', cspListener);
      const finish = (err, result) => {
        if (done) return;
        done = true;
        try { delete window[key]; } catch (_) {}
        document.removeEventListener('securitypolicyviolation', cspListener);
        if (err) postE(err); else postR(result);
      };
      let blobUrl;
      try {
        const blob = new Blob([wrapped], { type: 'application/javascript' });
        blobUrl = URL.createObjectURL(blob);
        const s = document.createElement('script');
        s.src = blobUrl;
        s.onload = () => { try { URL.revokeObjectURL(blobUrl); } catch (_) {} s.remove(); };
        s.onerror = () => { try { URL.revokeObjectURL(blobUrl); } catch (_) {} s.remove(); };
        (document.head || document.documentElement).appendChild(s);
      } catch (err) {
        finish({ message: 'CSP-fallback setup: ' + (err && (err.message || String(err))) });
        return;
      }
      const start = Date.now();
      const timeoutMs = hasAwait ? 10000 : 3000;
      const tick = () => {
        if (done) return;
        const v = window[key];
        if (v && ('r' in v || 'e' in v)) {
          if ('e' in v) return finish({ message: v.e });
          return finish(null, v.r);
        }
        if (cspBlocked && Date.now() - start > 200) {
          return finish({ message: 'CSP blocks eval and blob: scripts — use cdp tool' });
        }
        if (Date.now() - start > timeoutMs) {
          return finish({ message: 'CSP-fallback timeout — use cdp tool' });
        }
        setTimeout(tick, 10);
      };
      tick();
    };

    const codeExpr = _stripTrailing(code);
    const isExpr = _isExpression(codeExpr);

    try {
      if (hasAwait) {
        const body = isExpr
          ? 'return (async()=>{return (' + codeExpr + ')})()'
          : 'return (async()=>{' + code + '})()';
        const fn = new Function(body);
        fn().then(postR, postE);
      } else if (hasReturn) {
        if (isExpr) {
          try { postR((new Function('return (' + codeExpr + ')'))()); }
          catch (err) { if (_isCspEval(err)) return runCspFallback(); postE(err); }
        } else {
          try { postR((new Function(code))()); }
          catch (err) { if (_isCspEval(err)) return runCspFallback(); postE(err); }
        }
      } else {
        try { postR(eval(code)); }
        catch (err) { if (_isCspEval(err)) return runCspFallback(); postE(err); }
      }
    } catch (err) {
      if (_isCspEval(err)) return runCspFallback();
      postE(err);
    }
  });

  function gmPost(handler, detail) {
    const reqId = ++_reqId;
    detail.reqId = reqId;
    detail.handler = handler;
    detail.direction = 'daedalus-page-to-bg';
    window.postMessage(detail, '*');
    return reqId;
  }

  // Native Uint8Array.prototype.toBase64 exists in Chrome 137+. TextDecoder('latin1') is
  // windows-1252 per WHATWG, so it cannot be the fallback.
  const _hasNativeToBase64 = typeof Uint8Array.prototype.toBase64 === 'function';
  function bytesToBase64(bytes) {
    if (_hasNativeToBase64) return bytes.toBase64();
    const parts = [];
    const CHUNK = 32768;
    for (let i = 0; i < bytes.length; i += CHUNK) {
      parts.push(String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK)));
    }
    return btoa(parts.join(''));
  }

  window.GM = {
    xmlhttpRequest: function(opts) {
      let body = opts.data || null;
      let bodyIsBase64 = false;
      // chrome.runtime.sendMessage JSON-serializes, which ArrayBuffer/TypedArray cannot survive.
      if (body && (body instanceof ArrayBuffer || ArrayBuffer.isView(body))) {
        const bytes = body instanceof ArrayBuffer ? new Uint8Array(body) : new Uint8Array(body.buffer, body.byteOffset, body.byteLength);
        body = bytesToBase64(bytes);
        bodyIsBase64 = true;
      }
      const reqId = gmPost('xmlhttpRequest', {
        url: opts.url,
        method: opts.method || 'GET',
        headers: opts.headers || {},
        data: body,
        bodyIsBase64: bodyIsBase64,
        responseType: opts.responseType || 'text',
        timeout: opts.timeout || 0,
        // Omitted, the relay applies its default; a value above its ceiling is clamped.
        maxResponseBytes: opts.maxResponseBytes || 0,
      });
      opts._responseType = opts.responseType;
      _pending[reqId] = opts;
      let aborted = false;
      // Terminal at once: an answer in flight finds no callback.
      const cancel = (callback) => {
        const handlers = _pending[reqId];
        _settle(reqId);
        gmPost('abortRequest', { target: reqId });
        if (handlers[callback]) handlers[callback]({});
      };
      // Settles a request the relay never answers, no earlier than the relay's own bound.
      const relayMs = typeof opts.timeout === 'number' && opts.timeout > 0
        ? opts.timeout : RELAY_TIMEOUT_MS;
      const backstop = _backstops[reqId] = {
        arm(atLeastMs) {
          clearTimeout(backstop.timer);
          backstop.timer = setTimeout(() => cancel('ontimeout'),
            Math.min(Math.max(atLeastMs, relayMs) + BACKSTOP_MARGIN_MS,
              TIMER_MAX_MS));
        },
      };
      backstop.arm(0);
      return {
        abort: function() {
          if (aborted || !_pending[reqId]) return;
          aborted = true;
          cancel('onabort');
        },
      };
    },

    openInTab: function(url, opts) {
      const active = (opts && typeof opts === 'object') ? opts.active !== false :
                     (typeof opts === 'boolean') ? !opts : true;
      gmPost('openInTab', { url, active });
    },

    getValue: function(key, defaultValue) {
      return new Promise((resolve, reject) => {
        const reqId = gmPost('getValue', { key, defaultValue });
        _pending[reqId] = { resolve, reject };
      });
    },

    setValue: function(key, value) {
      return new Promise((resolve, reject) => {
        const reqId = gmPost('setValue', { key, value });
        _pending[reqId] = { resolve, reject };
      });
    },

    deleteValue: function(key) {
      return new Promise((resolve, reject) => {
        const reqId = gmPost('deleteValue', { key });
        _pending[reqId] = { resolve, reject };
      });
    },

    listValues: function() {
      return new Promise((resolve, reject) => {
        const reqId = gmPost('listValues', {});
        _pending[reqId] = { resolve, reject };
      });
    },

    addStyle: function(css) {
      const style = document.createElement('style');
      style.textContent = css;
      (document.head || document.documentElement).appendChild(style);
    },

    setClipboard: function(text, type) {
      // A promise because the write can be refused.
      return new Promise((resolve, reject) => {
        const reqId = gmPost('setClipboard', { text, type: type || 'text/plain' });
        _pending[reqId] = { resolve, reject };
      });
    },

    notification: function(opts) {
      const detail = typeof opts === 'string'
        ? { text: opts } : { title: opts.title, text: opts.text || opts.body };
      gmPost('notification', detail);
    },

    download: function(opts) {
      const reqId = gmPost('download', {
        url: typeof opts === 'string' ? opts : opts.url,
        name: (typeof opts === 'object' ? opts.name : null) || 'download',
      });
      if (typeof opts === 'object') _pending[reqId] = opts;
    },

    segmentJob: function(job) {
      // Sent as given: the worker alone decides what a job is and which origin may mint.
      return new Promise((resolve, reject) => {
        const reqId = gmPost('segmentJob', { job });
        _pending[reqId] = { resolve, reject };
      });
    },

    info: { script: { version: '0.28.0.1' }, scriptHandler: 'Daedalus' },
  };

  console.log('[Daedalus] GM bridge v' + window.GM.info.script.version + ' ready');
})();
