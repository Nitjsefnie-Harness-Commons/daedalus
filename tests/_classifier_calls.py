"""The event and the recording `run` a change-classifier control hands the
classifier."""
# `_recording_run` cannot be `_recorder`: tests/test_aggregate_gate.py already
# holds that name over a different body.


def _event(name='pull_request', repository='octo/daedalus',
           sha='a' * 40, pull_request='248', before='b' * 40):
    return {'name': name, 'repository': repository, 'sha': sha,
            'pull_request': pull_request, 'before': before}


def _recording_run(stdout):
    calls = []

    def run(argv):
        calls.append(argv)
        return stdout

    return calls, run
