#!/usr/bin/env python3
"""Every branch of do_inject_css and do_remove_css in
daedalus_cli/commands_content.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _cli_dispatch  # noqa: E402
from _cli_handler_wire import _ext_cmd  # noqa: E402
import _util  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

run_cli = _cli_dispatch.run_cli

TOK = 'clitok'


def test_css_commands_send_the_text_the_tab_and_the_frames_asked_for(tmp):
    # The removal must match the injection byte for byte.
    text = 'body {\n  color: red;\n}\n'
    path = Path(tmp) / 'style.css'
    path.write_text(text, encoding='utf-8')
    for command, counted, said in (
            ('inject-css', 'injected', 'Injected {} chars CSS into tab {}\n'),
            ('remove-css', 'note',
             'Asked Chrome to remove the CSS from tab {1};'
             ' it does not say whether any matched\n')):
        for flags, fields, result, shown in (
                (['--css', 'a{}', '--chrome-tab', '7'],
                 {'css': 'a{}', 'tabId': 7}, {counted: 3, 'tabId': 7}, (3, 7)),
                (['--file', str(path), '--chrome-tab', '0'],
                 {'css': text, 'tabId': 0}, {counted: 24, 'tabId': 0},
                 (24, 0)),
                (['--css', 'a{}', '--chrome-tab', '7', '--all-frames'],
                 {'css': 'a{}', 'tabId': 7, 'allFrames': True}, {},
                 ('?', '?'))):
            sent = ('_' + command.replace('-', '_'), command, fields)
            recorded, out = run_cli(
                [command, *flags], [result], plan=[_ext_cmd(*sent)],
                token=TOK)
            assert recorded.calls == [sent], recorded.calls
            assert recorded.timeouts == [10], recorded.timeouts
            assert out == said.format(*shown), (command, flags, out)
