#!/usr/bin/env python3
"""The dashboard open in a real Chrome beside the tabs it drives."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _deliveries import real_eval, real_ext_command  # noqa: E402
from _realbrowser import (BrowserEnvironmentSkipped,  # noqa: E402
                          eval_page_server, real_extension_page)

REQUIRES = 'Chromium and Node'
ALLOWED_SKIPS = (BrowserEnvironmentSkipped,)

SETUP = """
const until = async (ready) => {
  for (let i = 0; i < 80 && !ready(); i++) {
    await new Promise((r) => setTimeout(r, 100));
  }
  return ready();
};
const find = (selector) => document.querySelector(selector);
"""
SAVE = SETUP + """
await until(() => find('#s12 [data-role=save]'));
find('#s12 [data-role=token]').value = '%s';
find('#s12 [data-role=save]').click();
const stale = () => [...document.querySelectorAll('.panel')].filter(
  (panel) => [...panel.querySelectorAll('.dim.italic, .err')].some(
    (note) => /no token|loading/i.test(note.textContent))).map(
  (panel) => panel.querySelector('h2').textContent);
await until(() => stale().length === 0);
return stale();
"""
CHOOSE = SETUP + """
const target = find('#s02 [data-role=tab-select]');
await until(() => [...target.options].some((o) => o.value === '%s'));
const before = target.value;
target.value = '%s';
find('#s02 [data-role=code]').value = '1 + 1';
find('#s02 [data-role=run]').click();
await until(() => find('#s02 [data-role=history] > [title]'));
const entry = find('#s02 [data-role=history] > [title] button');
find('#s02 [data-role=code]').value = '';
entry.focus();
const reached = document.activeElement === entry;
entry.click();
return [before, find('#s02 [data-role=result]').textContent, reached,
  find('#s02 [data-role=code]').value];
"""
NARROW = """
find('.stage').style.width = '390px';
const wide = [...document.querySelectorAll('.panel')].filter(
  (panel) => panel.scrollWidth > panel.clientWidth).map((panel) => panel.id);
const code = find('#s02 [data-role=history] > [title] button');
const table = find('#s01 .panel-b');
const shown = [table.scrollWidth > table.clientWidth, code.clientWidth > 99];
find('.stage').style.width = '';
return [wide, shown];
"""
AFTER = SETUP + """
const target = find('#s02 [data-role=tab-select]');
const gone = await until(
  () => ![...target.options].some((o) => o.value === '%s'));
await new Promise((r) => setTimeout(r, 500));
return [gone, target.value];
"""


def test_a_first_token_fills_every_panel_and_no_eval_tab_is_assumed(tmp):
    token = 'dashboardtok'
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
                      'DAEDALUS_MCP_PORT': '0'}) as (bridge, _docroot), \
            eval_page_server() as pages, \
            real_extension_page(tmp, bridge, token,
                                pages + '/plain.html'):
        def opened(url):
            return str(real_ext_command(bridge, token, 'open', {
                'type': 'open-tab', 'url': url})['result']['tabId'])

        def ran(code):
            answer = real_eval(bridge, token, panel, 'panel', code)
            assert answer.get('error') is None, answer
            return answer['result']

        target = opened(pages + '/plain.html')
        panel = opened(bridge + '/dashboard')
        stale = ran(SAVE % token)
        assert stale == [], stale
        chosen = ran(CHOOSE % (target, target))
        assert chosen == ['', '2', True, '1 + 1'], chosen
        narrow = ran(SETUP + NARROW)
        assert narrow == [[], [True, True]], narrow
        real_ext_command(bridge, token, 'close', {
            'type': 'close-tab', 'tabId': int(target)})
        after = ran(AFTER % target)
        assert after == [True, ''], after
