"""A `sitecustomize.py` directory for the child's `PYTHONPATH` that injects one
write refusal; `header` is the suite's own prelude."""
from pathlib import Path


def _write_fault_dir(tmp, body, header):
    fault_dir = Path(tmp) / 'fault-injection'
    fault_dir.mkdir()
    (fault_dir / 'sitecustomize.py').write_text(
        header + body, encoding='utf-8')
    return fault_dir
