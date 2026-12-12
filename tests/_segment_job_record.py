"""The job record the bridge wrote beside a job's segment directory."""
import json
from pathlib import Path


def _job_record(docroot, job):
    return json.loads(
        (Path(docroot) / 'segments' / f'{job}.json').read_text(
            encoding='utf-8'))
