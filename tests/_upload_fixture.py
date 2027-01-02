"""Fixture plumbing shared by the upload-route suites; not itself a suite."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402

NAME = _util.token_name('tok')
ROUTES = _util.ROOT / 'daedalus_bridge' / 'upload_routes.py'


def _load(name):
    return _util.load(ROUTES, name)


def _place_upload(root, token, upload_id, name, data=b'x'):
    target = Path(root) / _util.token_name(token) / upload_id
    target.mkdir(parents=True, exist_ok=True)
    path = target / name
    path.write_bytes(data)
    return path
