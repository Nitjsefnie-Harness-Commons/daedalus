"""Real callgrind profile excerpts the thread classifier is read against."""
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'journey_profiles'

PREFIX = 'callgrind'


def runs():
    return {path.name: path for path in sorted(FIXTURES.iterdir())
            if path.is_dir()}


def profiles_for(journey):
    directory = FIXTURES / journey
    if not directory.is_dir():
        raise AssertionError(
            f'no preserved profile for {journey} in {FIXTURES.name}; the '
            f'runs kept are {sorted(runs())}')
    return directory
