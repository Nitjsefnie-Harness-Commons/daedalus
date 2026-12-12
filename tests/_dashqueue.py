"""The dashboard events a route published under the directory it was handed."""
import json
from pathlib import Path


def _events(cmd_dir, token):
    queue = Path(cmd_dir) / f'{token}_dashboard'
    if not queue.is_dir():
        return []
    return [json.loads(path.read_text(encoding='utf-8'))
            for path in sorted(queue.iterdir())]
