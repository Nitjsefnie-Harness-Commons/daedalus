"""Run-shaped `gh` answers shared by the ci_wait and gh rate-limit suites."""

SHA = 'a' * 40


def page_info(has_next=False, cursor=None):
    return {'hasNextPage': has_next, 'endCursor': cursor}

# Keyed on the SELECTION, not `checkSuites`: `_fake_gh` answers whichever
# fragment the request carries, so a query with the `checkRuns` clause deleted
# must find no fixture and be refused.


RUNS_QUERY = 'checkRuns(first: 100)'


def runs_page(suites=()):
    return {'data': {'repository': {'object': {'checkSuites': {
        'pageInfo': page_info(), 'nodes': list(suites)}}}}}


def suite(rid, conclusion: str | None = 'SUCCESS', status='COMPLETED',
          workflow: int | None = 11, started='2026-09-20T10:00:00Z',
          name=None, check_runs=None):
    # `name` carries the gating workflow: a run set without it is INCOMPLETE.
    # `workflow=None` omits `workflowRun`, as a suite published through the
    # Checks API arrives.
    # Annotated: inferred as dict[str, str], the later assignments would be
    # type errors.
    node: dict[str, object] = {
        'status': status, 'conclusion': conclusion, 'createdAt': started}
    if workflow is not None:
        node['workflowRun'] = {
            'databaseId': rid, 'createdAt': started,
            'url': f'https://github.com/o/r/actions/runs/{rid}',
            'file': {'path': '.github/workflows/ci.yml'},
            'workflow': {'databaseId': workflow,
                         'name': name or f'workflow {workflow}'}}
    if check_runs is not None:
        node['checkRuns'] = {'nodes': list(check_runs)}
    return node
