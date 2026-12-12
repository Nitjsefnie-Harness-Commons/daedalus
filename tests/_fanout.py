"""Shared fixtures for the dashboard fan-out stream suites."""
import contextlib
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _service_loader import _load_service  # noqa: E402


DASHBOARD = 'dashboard'


def service_pair(name):
    # The service is a different module object from
    # `daedalus_bridge.stream_service`; the drain must see this copy's
    # registry.
    service = _load_service(name)
    drain = _util.load(
        _util.ROOT / 'daedalus_bridge' / 'dashboard_drain.py',
        name=f'{name}_drain')
    # setattr, not `drain.stream_service = service`: pyright refuses a
    # direct attribute assignment on a ModuleType.
    setattr(drain, 'stream_service', service)
    return service, drain


def dashboard_queue(service, tmp, token):
    cq = service.command_queue
    name, _ = cq.command_target_names(token, DASHBOARD)
    qdir = Path(tmp) / 'commands' / name
    qdir.mkdir(parents=True, exist_ok=True)
    return qdir


def write_event(qdir, stem, **fields):
    document = {'id': stem, 'kind': 'event'}
    document.update(fields)
    path = qdir / f'{stem}.json'
    path.write_text(json.dumps(document), encoding='utf-8')
    return path


@contextlib.contextmanager
def captured_stdout():
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        yield buffer
