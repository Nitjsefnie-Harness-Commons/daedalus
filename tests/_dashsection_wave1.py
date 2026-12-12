"""The scenario scaffolding the wave 1 section suites share."""
import json
import re

TOKEN = 'tok-abcdefghijklmnop'

SEED = "localStorage.setItem('daedalus-token', '" + TOKEN + "');\n"

# Toasts are searched in the tree, not by id: `_dashnode.DOM`'s
# `getElementById`
# answers null for every id, so `toast()` mints a host per call under
# `document.body`.
PRELUDE = r"""
const container = new El('div');
const toasts = () => document.body.all().filter(
  (el) => el.className.indexOf('chip ') === 0)
  .map((el) => ({ type: el.className.slice(5), text: el.textContent }));
const button = (text, root) => (root || container).all().find(
  (el) => el.tag === 'button' && el.textContent === text) || null;
const rowTexts = (root) => root.all().filter((el) => el.tag === 'tr')
  .map((tr) => tr.children.map((td) => td.textContent));
const headers = (root) => {
  const head = root.all().find((el) => el.tag === 'thead');
  return head ? head.children[0].children.map((th) => th.textContent) : [];
};
const hasClass = (el, name) => el.className.indexOf(name) >= 0;
// `El` dispatches clicks and nothing else, so a keydown is driven by
// calling the listener the double stored. The boundary that leaves: the
// listener is handed `{ key }` and no `Event`, so one reading
// `e.currentTarget` would pass here and fail in a browser.
const pressEnter = (el) => {
  for (const fn of el.listeners.keydown || []) fn({ key: 'Enter' });
};
"""

MOUNT = "mount(container, bus);\n"
SETTLE = ("await bounded(settle(), 'the mount settled',\n"
          "  _dashnodeStepTimeoutMs);\n")

# The delivery id is constant: assertions are about the fields the section
# sent.
COMMAND = "drive.route('/command', { did: 'delivery-1' });\n"


_ANSWER = re.compile(r"answer\('([^']*)', (.*)\);$")


def results(*statements):
    # A line that is not `answer('type', {...});` is refused here, at plan
    # time,
    # so it fails the test instead of being thrown inside a section that
    # catches it.
    pairs = []
    for line in ''.join(statements).splitlines():
        text = line.strip()
        if not text:
            continue
        found = _ANSWER.fullmatch(text)
        if not found:
            raise ValueError('not an answer line: ' + text)
        pairs.append(found.groups())
    table = ', '.join(json.dumps(name) + ': ' + patch for name, patch in pairs)
    return ("drive.route('/result?tab=extension',\n"
            "  { byType: { " + table + ' } });\n')


def open_section(name):
    return ("const { mount } = await bounded(sectionLoad('" + name + "'),\n"
            "  'section import', _dashnodeStepTimeoutMs);\n"
            "phase('dashboard call started');\n")


def legs(report):
    # Split by target, not position, so a give-up tail of polls never counts as
    # commands.
    rows = report['requests']
    return {
        'command': [r for r in rows if r['target'].endswith('/command')],
        'poll': [r for r in rows if r['target'].startswith('/result')
                 and 'consume' not in r['target']],
        'consume': [r for r in rows if 'consume' in r['target']],
    }


# Leg count is bounded only from above: `api.js:143-144` checks the clock
# before each
# sleep and every leg adds at least 250 to `SPENT`, so at check k elapsed is
# >= 250 * (k - 1) on any host, forcing k <= timeout // POLL_CADENCE_MS; host
# time can
# only shorten the count. The budget itself is pinned exactly by the give-up
# message
# (`api.js:165` formats it from the loop's `timeout`), so assert the message
# first.
POLL_CADENCE_MS = 250


def commands(report):
    return [r['body'] for r in legs(report)['command']]


def types(report):
    return [body['type'] for body in commands(report)]
