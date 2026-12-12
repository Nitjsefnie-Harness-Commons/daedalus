"""A worker that loads broken fails rather than skips."""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _realbrowser import (BrowserEnvironmentSkipped,  # noqa: E402
                          browser_requirements, real_extension_page)
from _repo import EXTENSION_ROOT  # noqa: E402

BROKEN_WORKER_TOKEN = 'workerboottok'
# The ready probe can never go true, so a short wait loses nothing.
BROKEN_WORKER_PATIENCE = 2.0


def broken_worker_extension(tmp):
    # Appended and gated on chrome.runtime.id: a top-level throw would make
    # Chrome retire the registration, which looks like a machine with no
    # worker.
    broken = Path(tmp) / 'broken-extension'
    shutil.copytree(EXTENSION_ROOT, broken)
    worker = broken / 'background.js'
    worker.write_text(
        worker.read_text(encoding='utf-8')
        + "\nif (chrome.runtime.id) { startStream = undefined; }\n",
        encoding='utf-8')
    return broken


def assert_broken_worker_is_a_failure(tmp, bridge_url, pages):
    # An unreachable worker is decided by the control extension: the machine
    # skips only when the control fails to load too; any other skip is a
    # broken extension reported as a broken machine.
    browser_requirements()  # skips honestly where no browser exists
    reported = None
    try:
        with real_extension_page(
                tmp, bridge_url, BROKEN_WORKER_TOKEN, pages + '/plain.html',
                extension_root=broken_worker_extension(tmp),
                worker_ready_patience=BROKEN_WORKER_PATIENCE):
            raise AssertionError(
                'the fixture yielded with a worker that cannot boot')
    except BrowserEnvironmentSkipped:
        raise
    except _util.Skipped as skipped:
        raise AssertionError(
            'a broken extension was reported as an environment skip: '
            + str(skipped)) from skipped
    except AssertionError as failure:
        reported = str(failure)
    assert reported and 'service worker' in reported, reported
