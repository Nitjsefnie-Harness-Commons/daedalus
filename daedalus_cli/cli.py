#!/usr/bin/env python3
"""Daedalus bridge CLI entry point."""
import errno
import os
import stat
import sys
from contextlib import redirect_stdout

from .commands_browser import (do_cdp, do_clear_cookies, do_close_tab,
                               do_cookies, do_ext_navigate, do_ext_reload,
                               do_ext_self_reload, do_fetch_timings,
                               do_focus_tab, do_open_tab, do_open_tabs,
                               do_remove_cookie, do_set_cookie)
from .commands_content import (do_allow_segment_origin, do_block_requests,
                               do_clear_hotfix, do_clear_hotfixes,
                               do_inject_css, do_list_block_rules,
                               do_list_hotfixes, do_list_segment_origins,
                               do_net_capture, do_net_capture_get,
                               do_net_capture_stop, do_remove_css,
                               do_revoke_segment_origin, do_set_permanent,
                               do_store_hotfix, do_unblock_requests)
from .commands_eval import (do_exec, do_navigate, do_ping, do_put, do_reload,
                            do_result, do_tabs, do_title, do_url)
from .commands_media import (do_screenshot, do_segment_job, do_segment_status,
                             do_uploads)
from .parser import build_parser

DISPATCH = {
    'tabs': do_tabs,
    'put': do_put,
    'exec': do_exec,
    'result': do_result,
    'ping': do_ping,
    'navigate': do_navigate,
    'reload': do_reload,
    'title': do_title,
    'url': do_url,
    'segment-job': do_segment_job,
    'segment-status': do_segment_status,
    'screenshot': do_screenshot,
    'cookies': do_cookies,
    'set-cookie': do_set_cookie,
    'remove-cookie': do_remove_cookie,
    'clear-cookies': do_clear_cookies,
    'cdp': do_cdp,
    'fetch-timings': do_fetch_timings,
    'ext-self-reload': do_ext_self_reload,
    'open-tab': do_open_tab,
    'open-tabs': do_open_tabs,
    'focus-tab': do_focus_tab,
    'ext-navigate': do_ext_navigate,
    'ext-reload': do_ext_reload,
    'close-tab': do_close_tab,
    'inject-css': do_inject_css,
    'remove-css': do_remove_css,
    'block-requests': do_block_requests,
    'unblock-requests': do_unblock_requests,
    'list-block-rules': do_list_block_rules,
    'net-capture': do_net_capture,
    'net-capture-stop': do_net_capture_stop,
    'net-capture-get': do_net_capture_get,
    'store-hotfix': do_store_hotfix,
    'clear-hotfix': do_clear_hotfix,
    'clear-hotfixes': do_clear_hotfixes,
    'list-hotfixes': do_list_hotfixes,
    'set-permanent': do_set_permanent,
    'allow-segment-origin': do_allow_segment_origin,
    'revoke-segment-origin': do_revoke_segment_origin,
    'list-segment-origins': do_list_segment_origins,
    'uploads': do_uploads,
}


class _CommandOutput:
    """Keep pipe handling local to stdout writes and flushes."""

    def __init__(self, stream):
        self.stream = stream

    def fileno(self):
        # argparse looks for a terminal before it colours the help.
        return self.stream.fileno()

    def write(self, text):
        return self._send(text)

    def flush(self):
        self._send()

    def _send(self, text=None):
        try:
            if text is None:
                return self.stream.flush()
            return self.stream.write(text)
        except OSError as exc:
            # Windows can report a closed pipe as EINVAL instead of EPIPE.
            if exc.errno not in (errno.EPIPE, errno.EINVAL):
                raise
            fd = self.stream.fileno()
            if not stat.S_ISFIFO(os.fstat(fd).st_mode):
                raise
            # A final flush at shutdown would retry the same write.
            with open(os.devnull, 'wb') as sink:
                os.dup2(sink.fileno(), fd)
            sys.exit(1)


def main():
    # output.configure_stdio() already runs at that module's import; calling it
    # here would pin UTF-8 and override an explicit PYTHONIOENCODING.
    with redirect_stdout(_CommandOutput(sys.stdout)) as output:
        try:
            args = build_parser().parse_args()
        except SystemExit:
            # The parser printed the help or the version.
            output.flush()
            raise
        DISPATCH[args.cmd](args)
        output.flush()


if __name__ == '__main__':
    main()
