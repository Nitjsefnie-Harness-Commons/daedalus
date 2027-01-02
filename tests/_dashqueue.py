"""The dashboard events a route published under the directory it was handed."""
import json
from pathlib import Path

from _util import token_name


def _events(cmd_dir, token):
    queue = Path(cmd_dir) / f'{token_name(token)}_dashboard'
    if not queue.is_dir():
        return []
    return [json.loads(path.read_text(encoding='utf-8'))
            for path in sorted(queue.iterdir())]
