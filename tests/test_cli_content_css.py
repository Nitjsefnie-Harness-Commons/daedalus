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


def _css_file(directory, name, text):
    path = Path(directory) / name
    path.write_text(text, encoding='utf-8')
    return str(path)


def test_do_inject_css_sends_the_inline_css_and_neither_option(tmp):
    del tmp
    recorded, out = run_cli(
        ['inject-css', '--css', 'a{color:red}'],
        [{'injected': 10, 'tabId': 7}],
        plan=[_ext_cmd('_inject_css', 'inject-css', {'css': 'a{color:red}'})],
        token=TOK)

    assert recorded.calls == [('_inject_css', 'inject-css',
                               {'css': 'a{color:red}'})], recorded.calls
    assert recorded.timeouts == [10], recorded.timeouts
    assert out == 'Injected 10 chars CSS into tab 7\n', repr(out)


def test_do_inject_css_reads_its_css_out_of_the_file_it_was_given(tmp):
    # The file's contents travel as the value, not its path: the extension
    # cannot be expected to resolve one.
    text = 'body {\n  color: red;\n}\n'
    path = _css_file(tmp, 'style.css', text)
    recorded, out = run_cli(
        ['inject-css', '--file', path],
        [{'injected': 21, 'tabId': 3}],
        plan=[_ext_cmd('_inject_css', 'inject-css', {'css': text})],
        token=TOK)

    assert recorded.calls == [('_inject_css', 'inject-css',
                               {'css': text})], recorded.calls
    assert out == 'Injected 21 chars CSS into tab 3\n', repr(out)


def test_do_inject_css_names_the_tab_chrome_numbered_zero(tmp):
    # Zero is the only value that tells `is not None` from truthiness, and
    # Chrome can really assign it.
    del tmp
    recorded, out = run_cli(
        ['inject-css', '--css', 'a{}', '--chrome-tab', '0'],
        [{'injected': 3, 'tabId': 0}],
        plan=[_ext_cmd('_inject_css', 'inject-css',
                       {'css': 'a{}', 'tabId': 0})],
        token=TOK)

    assert recorded.calls == [('_inject_css', 'inject-css',
                               {'css': 'a{}', 'tabId': 0})], recorded.calls
    assert out == 'Injected 3 chars CSS into tab 0\n', repr(out)


def test_do_inject_css_carries_all_frames_only_when_it_was_asked_for(tmp):
    del tmp
    recorded, out = run_cli(
        ['inject-css', '--css', 'a{}', '--all-frames'],
        [{'injected': 3, 'tabId': 2}],
        plan=[_ext_cmd('_inject_css', 'inject-css',
                       {'css': 'a{}', 'allFrames': True})],
        token=TOK)

    assert recorded.calls == [('_inject_css', 'inject-css',
                               {'css': 'a{}', 'allFrames': True})], \
        recorded.calls
    assert out == 'Injected 3 chars CSS into tab 2\n', repr(out)


def test_do_inject_css_prints_placeholders_for_a_result_counting_nothing(tmp):
    del tmp
    for command, expected in (
            ('inject-css', 'Injected ? chars CSS into tab ?\n'),
            ('remove-css', 'Removed ? chars CSS from tab ?\n')):
        _recorded, out = run_cli(
            [command, '--css', 'a{}'], [{}],
            plan=[_ext_cmd('_' + command.replace('-', '_'), command,
                           {'css': 'a{}'})], token=TOK)
        assert out == expected, repr(out)


def test_do_remove_css_sends_the_inline_css_and_neither_option(tmp):
    del tmp
    recorded, out = run_cli(
        ['remove-css', '--css', 'a{color:red}'],
        [{'removed': 10, 'tabId': 7}],
        plan=[_ext_cmd('_remove_css', 'remove-css', {'css': 'a{color:red}'})],
        token=TOK)

    assert recorded.calls == [('_remove_css', 'remove-css',
                               {'css': 'a{color:red}'})], recorded.calls
    assert recorded.timeouts == [10], recorded.timeouts
    assert out == 'Removed 10 chars CSS from tab 7\n', repr(out)


def test_do_remove_css_reads_its_css_out_of_the_file_it_was_given(tmp):
    # The removal must match the injection byte for byte, so the value is the
    # file's contents.
    text = 'body {\n  color: red;\n}\n'
    path = _css_file(tmp, 'style.css', text)
    recorded, out = run_cli(
        ['remove-css', '--file', path],
        [{'removed': 21, 'tabId': 3}],
        plan=[_ext_cmd('_remove_css', 'remove-css', {'css': text})],
        token=TOK)

    assert recorded.calls == [('_remove_css', 'remove-css',
                               {'css': text})], recorded.calls
    assert out == 'Removed 21 chars CSS from tab 3\n', repr(out)


def test_do_remove_css_names_the_tab_chrome_numbered_zero(tmp):
    del tmp
    recorded, out = run_cli(
        ['remove-css', '--css', 'a{}', '--chrome-tab', '0'],
        [{'removed': 3, 'tabId': 0}],
        plan=[_ext_cmd('_remove_css', 'remove-css',
                       {'css': 'a{}', 'tabId': 0})],
        token=TOK)

    assert recorded.calls == [('_remove_css', 'remove-css',
                               {'css': 'a{}', 'tabId': 0})], recorded.calls
    assert out == 'Removed 3 chars CSS from tab 0\n', repr(out)


def test_do_remove_css_carries_all_frames_only_when_it_was_asked_for(tmp):
    del tmp
    recorded, out = run_cli(
        ['remove-css', '--css', 'a{}', '--all-frames'],
        [{'removed': 3, 'tabId': 2}],
        plan=[_ext_cmd('_remove_css', 'remove-css',
                       {'css': 'a{}', 'allFrames': True})],
        token=TOK)

    assert recorded.calls == [('_remove_css', 'remove-css',
                               {'css': 'a{}', 'allFrames': True})], \
        recorded.calls
    assert out == 'Removed 3 chars CSS from tab 2\n', repr(out)
