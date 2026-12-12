#!/usr/bin/env python3
"""Commit a ratcheted file and push it to main."""
# Python, not shell: `tests/_suite_jobs.py` resolves only Python files a
# workflow step runs, so a `.sh` would leave the job out of the suite door set
# in silence (refused by `tests/test_ci_tool_declarations.py`).
import os
import subprocess
import sys
from pathlib import Path

# github.com's published ed25519 host key (GET /meta). Pinned, not scanned:
# ssh-keyscan would trust whatever answers, and this is the one step in this
# workflow holding a write credential.
HOST_KEY = ('github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6'
            'UOoqKLsabgH5C9okWi0dh2l9GKJl')
AUTHOR = 'github-actions[bot]'
EMAIL = '41898282+github-actions[bot]@users.noreply.github.com'
SUMMARY_NAME = 'GITHUB_STEP_SUMMARY'
MOVED = 'Main moved while this run measured; the next push retries instead.'


def _git(*argv):
    # Aborts on failure: a commit with nothing to commit would otherwise push
    # a no-op and report success having recorded nothing.
    subprocess.run(('git', *argv), check=True)


def _out(*argv):
    return subprocess.run(('git', *argv), check=True, capture_output=True,
                          text=True).stdout.strip()


def prepare_ssh(key):
    ssh = Path.home() / '.ssh'
    ssh.mkdir(mode=0o700, parents=True, exist_ok=True)
    ssh.chmod(0o700)
    secret = ssh / 'ratchet'
    secret.write_text(f'{key}\n', encoding='utf-8')
    secret.chmod(0o600)
    hosts = ssh / 'known_hosts'
    hosts.write_text(f'{HOST_KEY}\n', encoding='utf-8')
    hosts.chmod(0o600)

    os.environ['GIT_SSH_COMMAND'] = (
        f'ssh -i {ssh / "ratchet"} -o IdentitiesOnly=yes'
        f' -o UserKnownHostsFile={hosts}')


def push(repository, refspec):
    _git('push', f'git@github.com:{repository}.git', refspec)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2 or not argv[0] or not argv[1]:
        print('usage: ratchet_push.py <path> <commit message>',
              file=sys.stderr)
        return 2
    path, message = argv
    key = (os.environ.get('DAEDALUS_MASTER_PUSH_DEPLOY_KEY')
           or os.environ.get('MASTER_PUSH_DEPLOY_KEY'))
    repository = os.environ.get('DAEDALUS_REPO') or os.environ.get('REPO')
    if not key:
        print('DAEDALUS_MASTER_PUSH_DEPLOY_KEY is not set; '
              'ratchet change is not pushed',
              file=sys.stderr)
        return 2
    if not repository:
        print('the repository is not set; there is nowhere to push',
              file=sys.stderr)
        return 2

    # A deploy key, not the built-in token: a ruleset may list this job among
    # its required contexts and the commit pushed here has no green checks
    # yet, and Actions cannot be a bypass actor while a deploy key can.
    prepare_ssh(key)

    _git('config', 'user.name', AUTHOR)
    _git('config', 'user.email', EMAIL)
    _git('add', '--', path)
    # No co-author trailer: no model authored this commit.
    _git('commit', '-m', message)
    # HEAD:main, never a force: overwriting someone's commit to record a
    # number is never the right trade.
    remote = f'git@github.com:{repository}.git'
    # A rejected push is usually main moving while this ran, which must not
    # turn a required context red. Below, a remote that moved is a retry on
    # the next push and one that did not is a real failure (revoked key,
    # ruleset refusal, hook).
    try:
        push(repository, 'HEAD:main')
    except subprocess.CalledProcessError:
        pass
    else:
        return 0

    _git('fetch', '--quiet', remote, 'main')
    if _out('rev-parse', 'HEAD^') == _out('rev-parse', 'FETCH_HEAD'):
        print('the ratchet push was rejected while main stood still',
              file=sys.stderr)
        return 1
    summary = os.environ.get(SUMMARY_NAME, os.devnull)
    with open(summary, 'a', encoding='utf-8') as handle:
        handle.write(f'{MOVED}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
