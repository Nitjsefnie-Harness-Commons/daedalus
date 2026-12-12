#!/usr/bin/env python3
"""Nothing about this machine may reach the published tree."""
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _repo import ROOT, iter_tree_files  # noqa: E402


def test_release_scanners_reject_empty_git_enumeration(tmp):
    global ROOT
    release = Path(tmp) / 'empty-release'
    release.mkdir()
    subprocess.run(['git', '-C', str(release), 'init', '-q'], check=True)

    real_root = ROOT
    ROOT = release
    accepted = []
    try:
        scanners = (
            test_no_deployment_strings_in_tree,
            test_no_hardcoded_deployment_urls,
        )
        for scanner in scanners:
            try:
                scanner(tmp)
            except AssertionError as failure:
                message = str(failure)
                assert 'Git returned no tracked release paths' in message, (
                    failure)
            else:
                accepted.append(scanner.__name__)
    finally:
        ROOT = real_root
    assert not accepted, (
        f'scanners accepted an empty Git enumeration: {accepted}')


def test_release_enumeration_control_does_not_pin_repository_file_count(tmp):
    global ROOT
    release = Path(tmp) / 'enumeration-release'
    release.mkdir()
    for name in ('one.txt', 'two.txt', 'three.txt'):
        (release / name).write_text(name + '\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(release), 'init', '-q'], check=True)
    subprocess.run(
        ['git', '-C', str(release), 'add', '--',
         'one.txt', 'two.txt', 'three.txt'], check=True)

    real_root = ROOT
    ROOT = release
    try:
        test_release_scanner_enumeration_matches_tracked_files(tmp)
    finally:
        ROOT = real_root


def test_release_scanner_enumeration_matches_tracked_files(tmp):
    del tmp
    listed = subprocess.run(
        ['git', '-C', str(ROOT), 'ls-files', '-z'], capture_output=True,
        check=True)
    tracked = {
        ROOT / os.fsdecode(path)
        for path in listed.stdout.split(b'\0') if path
    }
    enumerated = set(iter_tree_files(ROOT))
    assert tracked, 'Git returned no tracked release paths'
    assert tracked - enumerated == set(), (
        f'tracked paths omitted from scanner input: {tracked - enumerated}')
    assert enumerated - tracked == set(), (
        f'non-tracked paths included in scanner input: {enumerated - tracked}')


def test_the_root_holds_no_python_module_but_the_entry_points(tmp):
    del tmp
    root_modules = sorted(
        path.relative_to(ROOT).as_posix()
        for path in iter_tree_files(ROOT)
        if path.parent == ROOT and path.suffix == '.py')
    assert root_modules == ['server.py'], (
        f"the repository root holds {root_modules}, expected ['server.py']")


def test_no_deployment_strings_in_tree(tmp):
    # A property, not a list of forbidden strings: a list would publish them.
    allowed_hosts = {'127.0.0.1', 'localhost', 'github.com'}
    # Reserved names (RFC 2606/6761) are allowed as a family. `.invalid` is
    # excluded: the test below plants a host under it to prove the scanners
    # still catch something.
    reserved = re.compile(r'(?:^|\.)(?:example\.(?:com|org|net)|test)$')
    # /srv and /tmp are generic; a home directory or a webroot is not.
    private_roots = re.compile(
        r'(?<![\w.])/(?:var/www|root|home/[a-z])[\w./-]*')
    url_host = re.compile(r'https?://([a-zA-Z0-9._-]+(?::\d+)?)')

    violations = []
    for path in iter_tree_files(ROOT):
        try:
            text = path.read_text(encoding='utf-8')
        except (UnicodeDecodeError, OSError):
            continue
        if path.name == os.path.basename(__file__):
            continue                      # the patterns above, not findings
        for match in url_host.finditer(text):
            host = match.group(1).split(':')[0]
            if host not in allowed_hosts and not reserved.search(host):
                violations.append(f'{path}: non-allowlisted host {host}')
        for match in private_roots.finditer(text):
            violations.append(
                f'{path}: machine-specific path {match.group(0)}')
    assert not violations, (
        'deployment strings in the release tree:\n' + '\n'.join(violations))


def test_no_hardcoded_deployment_urls(tmp):
    # Font hosts get no allowance: a re-introduced webfont @import must fail.
    allowed_exact = {'github.com'}
    violations = []
    for path in iter_tree_files(ROOT):
        try:
            text = path.read_text(encoding='utf-8')
        except (UnicodeDecodeError, OSError):
            continue
        rel = path.relative_to(ROOT)
        for i, line in enumerate(text.splitlines(), 1):
            for host in re.findall(r'https://([A-Za-z0-9.-]+)', line):
                ok = (host in allowed_exact or host == 'example.com'
                      or host.endswith('.example.com'))
                if not ok:
                    violations.append(f'{rel}:{i}: https://{host}')
    assert not violations, '\n'.join(violations)


def test_release_scanners_ignore_caches_and_scan_published_files(tmp):
    global ROOT
    release = Path(tmp) / 'release'
    release.mkdir()
    published = release / 'published.txt'
    published.write_text('public release content\n', encoding='utf-8')
    unmanifested = release / 'unmanifested.txt'
    unmanifested.write_text('tracked release content\n', encoding='utf-8')
    (release / '.gitignore').write_text(
        '*\n!/.gitignore\n!/published.txt\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(release), 'init', '-q'], check=True)
    subprocess.run(
        ['git', '-C', str(release), 'add', '-f', '.gitignore',
         'published.txt', 'unmanifested.txt'], check=True)

    cache_url = 'https://' + 'cache-only' + '.invalid'
    for directory in ('.pytest_cache', '__pycache__'):
        cache = release / directory
        cache.mkdir()
        (cache / 'content.txt').write_text(cache_url, encoding='utf-8')

    real_root = ROOT
    ROOT = release
    try:
        scanners = (
            test_no_deployment_strings_in_tree,
            test_no_hardcoded_deployment_urls,
        )
        for scanner in scanners:
            scanner(tmp)

        for path in (unmanifested, published):
            path.write_text(
                'https://' + 'tracked-violation' + '.invalid',
                encoding='utf-8')
            for scanner in scanners:
                try:
                    scanner(tmp)
                except AssertionError as failure:
                    assert path.name in str(failure), failure
                else:
                    raise AssertionError(
                        f'{scanner.__name__} missed tracked {path.name}')
            path.write_text('tracked release content\n', encoding='utf-8')
    finally:
        ROOT = real_root
