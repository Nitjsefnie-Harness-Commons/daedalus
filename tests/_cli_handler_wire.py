"""The wire entries a CLI-handler test plans, and the answer it gets back."""


# Long names: `_put`, `_ext` and `_get` belong to `tests/_mcp_tool_commands.py`
# with a different body.
# `_wait_result` pins the tab to `extension`; the four-argument one in
# `test_cli_eval_handlers.py` takes the tab and is a different body.
def _api_put(body):
    return {'via': 'api', 'method': 'PUT', 'path': '/command', 'body': body,
            'timeout': 30}


def _api_get(path):
    return {'via': 'api', 'method': 'GET', 'path': path, 'body': None,
            'timeout': 30}


def _answered_result(**over):
    base = {'id': 'job1', 'result': 'ok', 'error': None, 'ts': 1}
    return dict(base, **over)


def _wait_result(cmd_id, delivery, timeout, interval=0.5):
    return {'via': 'wait_for_result', 'id': cmd_id, 'tab': 'extension',
            'delivery': delivery, 'timeout': timeout, 'interval': interval}


def _ext_cmd(cmd_id, cmd_type, fields, timeout=10):
    return {'via': 'ext_cmd', 'id': cmd_id, 'type': cmd_type,
            'fields': fields, 'timeout': timeout}
