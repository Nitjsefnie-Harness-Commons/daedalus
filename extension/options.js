const tokenEl = document.getElementById('token');
const serverEl = document.getElementById('server');
const statusEl = document.getElementById('status');
const saveBtn = document.getElementById('save');

const IN_USE = 'Another browser is connected with this token. Close it, and '
  + 'this one connects within two minutes';

function askBridge(server, token) {
  return chrome.storage.local.get(['daedalus-browser']).then(d => fetch(
    server + '/tabs', { headers: {
      'Authorization': 'Bearer ' + token,
      'X-Daedalus-Browser': d['daedalus-browser'] || '',
    } }));
}

// background.js generates the token on first run.
chrome.storage.local.get(['daedalus-token', 'daedalus-server'], (data) => {
  tokenEl.value = data['daedalus-token'] || '(generating...)';
  serverEl.value = data['daedalus-server'] || '';
  updateStatus(data['daedalus-token'] || '');
  if (data['daedalus-token'] && data['daedalus-server']) {
    askBridge(data['daedalus-server'], data['daedalus-token'])
      .then(r => { if (r.status === 409) setStatus('err', IN_USE); })
      .catch(() => {});  // Save says what is wrong with an address
  }
  if (!data['daedalus-token']) {
    const poll = setInterval(() => {
      chrome.storage.local.get(['daedalus-token'], (d) => {
        if (d['daedalus-token']) {
          clearInterval(poll);
          tokenEl.value = d['daedalus-token'];
          updateStatus(d['daedalus-token']);
        }
      });
    }, 500);
  }
});

saveBtn.addEventListener('click', () => {
  const token = tokenEl.value.trim();
  const server = serverEl.value.trim();
  chrome.storage.local.set({
    'daedalus-token': token,
    'daedalus-server': server,
  }, () => {
    updateStatus(token);
    // A blank URL would make a relative request to the options page itself.
    if (!server) {
      setStatus('err', 'Set a bridge URL — nothing will connect until you do');
      return;
    }
    if (!/^https?:\/\//i.test(server)) {
      setStatus('err', 'The address needs http:// or https://');
      return;
    }
    if (token) {
      askBridge(server, token)
        .then(r => {
          if (r.status === 401) {
            return Promise.reject('The bridge refused this token; start it with DAEDALUS_TOKEN set to the one above');
          }
          if (r.status === 409) return Promise.reject(IN_USE);
          return r.ok ? r.json() : Promise.reject('Server unreachable: ' + r.status);
        })
        .then(() => setStatus('ok', 'Connected — token saved'))
        .catch(e => setStatus('err', typeof e === 'string' ? e : 'Server unreachable: ' + e));
    }
  });
});

function updateStatus(token) {
  if (token) {
    setStatus('ok', 'Token: ' + token.substring(0, 8) + '...');
  } else {
    setStatus('info', 'Not configured');
  }
}

function setStatus(type, msg) {
  statusEl.className = 'status ' + type;
  statusEl.textContent = msg;
}
