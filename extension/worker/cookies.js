/* exported handleCookies, handleSetCookie */
/* exported handleRemoveCookie, handleClearCookies */
/* global postResult */

function _matchingCookies(cmd) {
  // Without a partition key, Chrome leaves every partitioned cookie out.
  const details = { partitionKey: {} };
  if (cmd.domain) details.domain = cmd.domain;
  if (cmd.url) details.url = cmd.url;
  return chrome.cookies.getAll(details);
}

async function handleCookies(cmd) {
  try {
    const cookies = await _matchingCookies(cmd);
    await postResult(cmd._execution, cookies, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleSetCookie(cmd) {
  try {
    const details = { url: cmd.url, name: cmd.name, value: cmd.value };
    if (cmd.domain) details.domain = cmd.domain;
    if (cmd.path) details.path = cmd.path;
    if (cmd.httpOnly !== undefined) details.httpOnly = cmd.httpOnly;
    if (cmd.secure !== undefined) details.secure = cmd.secure;
    if (cmd.sameSite) details.sameSite = cmd.sameSite;
    if (cmd.expirationDate !== undefined && cmd.expirationDate !== null) details.expirationDate = cmd.expirationDate;
    const cookie = await chrome.cookies.set(details);
    // Chrome deletes the cookie an expiry in the past names, and then answers no cookie.
    const deleted = !cookie && details.expirationDate <= Date.now() / 1000;
    await postResult(cmd._execution, deleted ? { deleted } : cookie, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function _removeCookies(cookies, requestUrl) {
  let removed = 0;
  const failed = [];
  for (const c of cookies) {
    const protocol = c.secure ? 'https' : 'http';
    const url = requestUrl
      || `${protocol}://${c.domain.replace(/^\./, '')}${c.path}`;
    const target = { url, name: c.name };
    // A partitioned cookie is matched only by its partition, a non-default-store cookie
    // only by its store; without them the cookie stays.
    if (c.partitionKey) target.partitionKey = c.partitionKey;
    if (c.storeId) target.storeId = c.storeId;
    if (await chrome.cookies.remove(target)) removed++;
    else failed.push(c.name);
  }
  return { removed, failed };
}

async function handleRemoveCookie(cmd) {
  try {
    if (!cmd.url || !cmd.name) return postResult(cmd._execution, null, 'Missing url or name', 'extension');
    // Chrome's remove answers the same whether or not a cookie matched, so look first.
    const cookies = await chrome.cookies.getAll(
      { url: cmd.url, name: cmd.name, partitionKey: {} });
    if (!cookies.length) {
      return postResult(cmd._execution, null, `No cookie "${cmd.name}" at ${cmd.url}`, 'extension');
    }
    const { removed, failed } = await _removeCookies(cookies, cmd.url);
    if (failed.length) {
      return postResult(cmd._execution, null,
        `Chrome did not remove ${failed.length} of ${cookies.length} cookies`, 'extension');
    }
    await postResult(cmd._execution, { url: cmd.url, name: cmd.name, removed }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleClearCookies(cmd) {
  try {
    if (!cmd.domain && !cmd.url && cmd.all !== true) {
      return postResult(cmd._execution, null,
        'clear-cookies needs a domain or a url, or all to remove every cookie of the browser',
        'extension');
    }
    const cleared = await _removeCookies(await _matchingCookies(cmd));
    await postResult(cmd._execution, cleared, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}
