"""The open pull requests whose head is one commit SHA."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_client  # noqa: E402

HEAD_PULL_REQUESTS_QUERY = '''query HeadPullRequests(
    $owner: String!, $name: String!, $sha: GitObjectID!) {
  repository(owner: $owner, name: $name) {
    object(oid: $sha) { ... on Commit {
      associatedPullRequests(first: 20) { nodes {
        number state mergeable mergeStateStatus headRefOid } } } } } }'''


def head_pull_requests(owner, name, sha):
    # An unknown SHA answers a null object: no pull request, not a failed
    # query. The all-zero OID answers `data: null` with no errors, which
    # `gh_client.graphql` refuses, so it raises `QueryError`.
    page = gh_client.graphql(HEAD_PULL_REQUESTS_QUERY,
                             {'owner': owner, 'name': name, 'sha': sha})
    found = gh_client.nodes(
        page, ('repository', 'object', 'associatedPullRequests'))
    # Both filters matter: `origin/main` is an ancestor of a merged branch's
    # head, so the API answers it with that MERGED pull request, and a branch
    # is merged while its earlier commits are still queried. Unfiltered, a wait
    # on `main` would read as blocked by a pull request.
    return [pull for pull in found
            if pull.get('headRefOid') == sha and pull.get('state') == 'OPEN']
