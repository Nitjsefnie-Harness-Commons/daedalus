/* exported handleBlockRequests, handleUnblockRequests */
/* exported handleListBlockRules */
/* global postResult, _serializer */

const BLOCK_RULE_BASE_ID = 9000;
let blockRuleCounter = 0;
const _withBlockRuleLock = _serializer();

// Session rules survive worker suspension but the counter does not: a restarted worker
// would re-issue an installed id and updateSessionRules would reject it.
async function _nextBlockRuleId() {
  const existing = await chrome.declarativeNetRequest.getSessionRules();
  let highest = BLOCK_RULE_BASE_ID + blockRuleCounter;
  for (const rule of existing) {
    if (typeof rule.id === 'number' && rule.id > highest) highest = rule.id;
  }
  blockRuleCounter = highest - BLOCK_RULE_BASE_ID;
  return BLOCK_RULE_BASE_ID + (++blockRuleCounter);
}

async function handleBlockRequests(cmd) {
  try {
    if (!cmd.pattern) return postResult(cmd._execution, null, 'Missing pattern', 'extension');
    // -1 is no tab: the worker's own fetches (SSE, relay, results) stay unblocked.
    let tabs = { excludedTabIds: [-1] };
    if (cmd.tabId !== undefined && cmd.tabId !== null) {
      // Chrome takes a rule for an unknown tab; `get` refuses it.
      tabs = { tabIds: [(await chrome.tabs.get(Number(cmd.tabId))).id] };
    }
    // The bridge host is always excluded.
    let serverHost;
    try {
      serverHost = new URL(cmd._execution.resultRoute.serverUrl).hostname;
    } catch (_) {}
    const rule = {
      priority: 1,
      action: { type: 'block' },
      condition: {
        urlFilter: cmd.pattern,
        // The default leaves pages out.
        resourceTypes: Object.values(chrome.declarativeNetRequest.ResourceType),
        ...tabs,
        excludedRequestDomains: serverHost ? [serverHost] : [],
      },
    };
    // One lock: concurrent adds would otherwise read the same rule list and pick the same id.
    const ruleId = await _withBlockRuleLock(async () => {
      const id = await _nextBlockRuleId();
      await chrome.declarativeNetRequest.updateSessionRules({
        addRules: [{ id, ...rule }],
        removeRuleIds: [],
      });
      return id;
    });
    await postResult(cmd._execution, {
      ruleId, pattern: cmd.pattern, tabIds: tabs.tabIds || 'all' }, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleUnblockRequests(cmd) {
  try {
    if (cmd.ruleId !== undefined && cmd.ruleId !== null) {
      // A present id, even a malformed or 0 one, must never fall through to remove-all.
      const ids = (Array.isArray(cmd.ruleId) ? cmd.ruleId : [cmd.ruleId]).map(Number);
      if (!ids.length || ids.some((id) => !Number.isInteger(id) || id <= 0)) {
        await postResult(cmd._execution, null,
          'ruleId must be a positive integer', 'extension');
        return;
      }
      const existing = await chrome.declarativeNetRequest.getSessionRules();
      const unknown = ids.filter((id) => !existing.some((r) => r.id === id));
      if (unknown.length) throw new Error(`No block rule with id ${unknown.join(', ')}`);
      await chrome.declarativeNetRequest.updateSessionRules({
        removeRuleIds: ids,
        addRules: [],
      });
      await postResult(cmd._execution, { removed: ids }, null, 'extension');
    } else {
      const existing = await chrome.declarativeNetRequest.getSessionRules();
      const ids = existing.map(r => r.id);
      if (ids.length > 0) {
        await chrome.declarativeNetRequest.updateSessionRules({
          removeRuleIds: ids,
          addRules: [],
        });
      }
      await postResult(cmd._execution, { removed: ids }, null, 'extension');
    }
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}

async function handleListBlockRules(cmd) {
  try {
    const rules = await chrome.declarativeNetRequest.getSessionRules();
    await postResult(cmd._execution, rules, null, 'extension');
  } catch (e) {
    await postResult(cmd._execution, null, e.message, 'extension');
  }
}
