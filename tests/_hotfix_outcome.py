"""Readers for a `run_hotfix_case` outcome, shared by two suites."""


def _errors(outcome):
    return [entry['text'] for entry in outcome['replay']
            if entry['level'] == 'error']


def _delivered(outcome):
    return {doc: hits for doc, hits in outcome['delivered'].items() if hits}
