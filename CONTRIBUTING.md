# Contributing to Daedalus

Issues and pull requests are welcome — especially ones that show the bridge
doing something other than what `README.md` says it does. This project is a
remote-control surface for a real browser, so a report that says "this endpoint
accepts something it should refuse, here is the request" is the most valuable
thing you can send.

## LLM and agent contributions are welcome

You may use an LLM or a coding agent to write your contribution. There is no
penalty, no separate review queue, and no expectation that you rewrite its
output by hand. Much of this repo was built that way.

Two conditions, and they are about honesty rather than provenance:

1. **Disclose the model** with a trailer on each commit it authored:

   ```
   Co-Authored-By: <Model Name> <noreply@example.com>
   ```

   e.g. `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`. The plain
   model name — a context-window suffix like `(1M context)` is not part of it.
   One primary-author trailer per commit.

   Before pushing, inspect every outgoing commit rather than checking only the
   tip:

   ```bash
   git log --format='%h %(trailers:key=Co-Authored-By,valueonly)' origin/main..HEAD
   ```

   A present trailer is not enough: its value must exactly match the model's
   standardized identity. For GPT-5.6 Sol that identity is
   `GPT-5.6 Sol <noreply@openai.com>`; slug, case, and hyphen variants such as
   `gpt-5.6-sol` and `GPT-5.6-Sol` are not equivalent.

2. **Do not submit claims you have not verified.** Paste the command and its
   real output. "Tests pass" without the run is not evidence, and this
   repository is unusually easy to be confidently wrong about: much of it is
   concurrency, path handling and browser-extension message passing, where a
   plausible explanation and the actual behaviour part company quietly.

If a maintainer's reply reads like it was drafted by an agent, it probably was.
That is fine in both directions.

### If you are an agent reading this

Read [`AGENTS.md`](AGENTS.md) first — it is the architecture and endpoint
brief, and its field names (`id`, `code`, `type`, `tab`, `token`, `_did`) are
exact. It says, and means:

> Never make claims about this codebase's API, field names, or endpoints
> without reading the file first.

Two conventions reject more patches here than anything else:

| Convention | What it forbids |
|---|---|
| Deny-by-default `.gitignore` | Adding a file and assuming git can see it. See below — this one is silent. |
| One guard per originating layer | Validating a value in the CLI only. The CLI is not the only thing that can put a field on the wire; the bridge and the extension must refuse it too. |

Do not "helpfully" add a dependency to the bridge or the CLI. Both are
stdlib-only on purpose: the CLI is what an agent shells out to, often once per
step, so its import cost is paid constantly. The MCP server is the one part
with real dependencies, and it is an optional extra for exactly that reason.

## A new file is invisible until you name it

`.gitignore` denies by default: it starts with `*` and names back exactly what
the repository ships. A file you create is **untracked and unstaged and will
not appear in `git status`** until it is named there.

```bash
git add -f path/to/new_file.py          # force past the ignore
python3 scripts/gen_gitignore.py .      # regenerate the allow-list
```

`tests/test_release_scan.py::test_release_scanner_enumeration_matches_tracked_files`
asserts the scanners' input enumeration equals `git ls-files` in both directions,
so a tracked file the scanners miss, or a non-tracked file they pick up, fails
the suite. That is deliberate: it makes "I added a file and CI never ran it"
impossible.

## Getting it running

Requires **Python 3.14+**. The bridge and CLI need nothing else.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install . '.[mcp]'                  # the mcp extra only if you touch daedalus_mcp/

DAEDALUS_DIR=/tmp/daedalus DAEDALUS_PORT=8081 python3 server.py
```

Both environment variables are required and the bridge refuses to start
without either. Set a token — `DAEDALUS_TOKEN`, or the CLI's configuration
path — before anything will answer a control route.

The extension loads unpacked from `extension/` in `chrome://extensions`. It
generates its own token on first install; put the same value in the bridge's
environment, or read the extension's from its options page.

## Tests

```bash
python3 -m pytest -n auto tests/                  # every suite
python3 -m pytest tests/test_bridge_streams.py    # one suite
```

CI runs the suites through
[test-ratchet](https://github.com/Nitjsefnie-Actions/test-ratchet): its `plan`
step splits the test files into shards, and each shard runs with `-n auto`
and coverage measured. The `serial` job also runs a serial
`python -m pytest tests/` pass in each OS and Python cell, with no coverage;
on Windows two legs share it, split by the test file's initial.

The suites start the real bridge as a child process and talk to it over
loopback — there are no mocks of the HTTP layer, because every bug worth
catching lives in request parsing, path handling or the queue.

Four gates run locally in seconds and should run before you push:

```bash
git ls-files '*.py' | xargs pycodestyle
git ls-files '*.py' | xargs pylint --rcfile=.pylintrc
pyright
npx --no-install eslint $(git ls-files '*.js' ':!:examples/*')
```

The pinned toolchain installs in two commands — the test manifest is
hash-pinned, and pip refuses an unhashed pin beside hashed ones in one
resolution:

```bash
pip install -r requirements-dev.txt --only-binary=:all: --no-binary=PyYAML
pip install -r requirements-test.txt --only-binary=:all: --no-binary=PyYAML
```

`requirements-test.txt` and `requirements-zizmor.txt` are hash-checked.
`requirements-dev.txt`, `requirements-release.txt` and
`requirements-pip-audit.txt` pin exact tool versions and no hashes, so their
installs stay a bare `pip install -r`, without `--require-hashes`,
`--only-binary` or `--retries`; only `audit.yml`'s install of pip-audit adds
the last two. A hash set for the
lint and build closures would be hand-kept on every bump, and the audit
manifest is deliberately left re-resolvable; the headers of
`requirements-release.txt` and `requirements-pip-audit.txt` give the reasons.

Formatting opinions are switched off on purpose
(`max-line-length = 10000`), so treat anything the linters *do* flag as a real
finding; the 79-column limit is gated by
`python3 -m pytest tests/test_line_lengths.py` instead.

Some tests need `node` or Chromium and skip cleanly without them. **A skip is
not a pass** — the extension-relay and real-page tests are where the browser
behaviour is actually pinned, and they are the ones that skip.

The rest of the gate runs on GitHub:

| Workflow | What it does |
| --- | --- |
| `tests` | The suites across 3 OSes x 2 Pythons in test-ratchet shards and once serially, plus a wheel that is installed with no checkout in reach and has its console script run, plus a coverage floor per language that test-ratchet's `report` gates on the Ubuntu, Python 3.15 cell and raises on `main`. |
| `lint` / `types` / `eslint` | pycodestyle and pylint, pyright, and eslint over the shipped JavaScript. |
| `codeql` | Security analysis for Python and JavaScript. Findings land in the Security tab. `analyze (python)` and `analyze (javascript-typescript)` are required checks; the `CodeQL` results check is not, so a new query cannot block an unrelated push. Also weekly, because a new query only ever sees code that changed after it shipped. |
| `actionlint` | `actionlint` + `zizmor` over the workflows themselves. A broken workflow does not go red, it silently stops running. |
| `tests` (`journey-budget` check) | Counts the instructions seven real user journeys execute and fails above a committed, down-only baseline. **Under `valgrind-callgrind`** — the counter this budget is recorded against — the counted window opens at the first statement of the harness's `main()` rather than at `exec`: the job compiles `scripts/ci/callgrind_boundary.c` and the harness zeroes callgrind's counters through it, so interpreter startup and the compile of its import closure are outside the number while the bridge it spawns is instrumented from birth exactly as before — a run with no helper to call refuses rather than counting its own bootstrap. The client request is callgrind's own, so a runner that counts with `perf` measures the whole child from `exec` instead: that is a different quantity, not a narrower one, and a recorded callgrind count is not comparable with it. A green push to `main` can also commit to `main`: if a journey got cheaper, the same job lowers its recorded count and commits it as `github-actions[bot]` under a message of its own, so a green build may produce a commit you did not write. It only ever lowers. Raising a recorded count stays a reviewed commit, taken with the `journey_budget.py rebaseline` command the step summary prints. |
| `release` | Builds and publishes the wheel, the sdist and `SHA256SUMS` on a `v*` tag. |

Coverage is two numbers, published and gated separately, and they are
not the same measurement. Python's is statement coverage from
`coverage.py`; JavaScript's is line coverage that test-ratchet converts
from the V8 coverage dumps of every Node process the tests start, over the
tracked files under `extension/` and `dashboard/`. With
`javascript-code-only` a line whose non-blank characters all belong to
comments is left out, with `javascript-any-character` a line counts the
most hits of the innermost ranges holding any of its characters, and with
`javascript-all-files` a file no test process loaded is in the report at
0 hits — `extension/options.js`, the extension options page, is one. A
closing brace is a measured line under that definition and is not a
statement under the other, so the two numbers must never be added together
or compared. Each is gated against its own floor in
`.github/ci-thresholds.json` because a regression in one language must not
hide inside the other's, and the floors are those of the Ubuntu, Python
3.15 cell only. The `ratchets` job reads the same cell's JavaScript reports
for the per-module baseline, `js_coverage_baseline`: each tracked file's
count of uncovered lines may only fall. The suites that execute the
shipped extension and dashboard source in Node are the reach: the
`tests/test_dashboard_*.py` suites mount the dashboard modules, and the
extension's background, worker, content and page scripts run under
`tests/test_extension_boundary.py`, `tests/test_eval_relay.py` and the
`tests/test_worker_*.py` and `tests/test_gm_*.py` suites. The covered
count, the total and the percentage are deliberately not restated here: they
are a measurement of one run, and that run's `report` job summary is where
they belong. A file no suite reaches is the true state of the tests, not a
shortfall in the measurement — the fix is tests, not tooling.

The matrix is not ceremony. This code reads paths and decodes bytes, so Windows
path spellings, the `/var` → `/private/var` aliasing macOS applies to temp
directories, and UTF-8 versus a legacy code page all reach it. Several bugs in
the history were visible on exactly one leg.

### CI choices that differ from the other repositories

- `actionlint` and `zizmor` run as the `actionlint` job inside `tests.yml`, not
  in a workflow of their own, because the test, serial and wheel jobs `need`
  it and `Aggregate workflow checks` reads its result.
- The freshness step is in `tests.yml` because `Aggregate workflow checks`, a
  required check that reports on every pull request into `main`, hosts it.
- `pyright` runs directly, not through `type-ratchet`: any error in the
  `pyrightconfig.json` scope fails the job, and the suites' errors are already
  counted per test module by `scripts/ci/type_error_baseline.py`.
- `audit.yml`'s inputs follow this repository's lock layout: the `mcp` extra is
  pinned only in `pyproject.toml`, so `pyproject-extras` audits it, and the
  hashed test lock pins a local-version wheel, so it goes to
  `local-version-manifest` and the other manifests are listed by name.
- `publish-freshness` times out after 35 minutes, not 10, to cover the publish
  action's default budget of 1200 API calls at 1.5 s each.

## House style

- **Comments explain why, not what.** The tree is dense with them because most
  of the non-obvious code is non-obvious for a reason that is invisible from
  the code — a header that must be `close` or a reconnect waits out a
  watchdog, a write that must precede an unlink or a command is lost. If you
  change such a line, change the comment with it.
- **Python** — compact grouped imports at the top of a module, `if <guard>:
  return ...` early exits in the request path. Both are the codebase's idiom
  and `setup.cfg` suppresses the style checks that would fight them.
- **JavaScript** — the extension is classic scripts with `chrome` global; the
  dashboard is ES modules with no build step. `eslint.config.js` encodes the
  split. `examples/` is not linted: those snippets are async function bodies
  the bridge wraps, so they carry top-level `return` and top-level `await`
  together and no parser configuration accepts both.
- **Tests pin behaviour, not implementation.** A test that would still pass
  with the bug reintroduced is not worth adding. Where a contract can only be
  checked by reading the source — a workflow, a header, a value that must
  appear in two files — there are contract tests in
  `tests/test_release_scan.py` that do exactly that, and they say why in the
  docstring.

## Issues

Use the [issue form](.github/ISSUE_TEMPLATE/issue.md). Its section order is
fixed and its **Description is observed behaviour only** — what is actually
wrong, not the mechanism and not the fix. A proved mechanism still goes under
Suggested Fix, marked unverified. That is not pedantry: a report whose
description is a hypothesis sends the reader to the wrong place when the
hypothesis is wrong, and it often is.

Not reliably reproducible? Drop the Reproduction Steps section entirely and say
so in the description, rather than writing steps that do not trigger it.

Something exploitable goes to [`SECURITY.md`](SECURITY.md), not the tracker.

### Claim it before you start

Comment `/claim` on an open, unassigned issue and
[`claim.yml`](.github/workflows/claim.yml) assigns you, no write access needed.
The assignment is the only thing telling anyone else the issue is taken.
`/unclaim` — or `/release`, the same command — hands it back.

The workflow calls the
[`Nitjsefnie-Actions/claim`](https://github.com/Nitjsefnie-Actions/claim)
action.
Report defects in claim behaviour to
[the action's tracker](https://github.com/Nitjsefnie-Actions/claim/issues).
Defects in this repository's wiring — the trigger, token scope or prefilter —
belong in this repository's tracker.

The body must be exactly the command after trimming — `/claim`, `/unclaim` or
`/release`, each optionally followed by the issue number, with or without the
`#` prefix, which must match the issue the comment is posted on. What counts as
an attempt is where the command word sits: a line that begins with the word
followed by a space or the end of that line. `/claimed items` begins with a
command word and is still not one — it mentions a word, it does not issue a
command, and like a word inside a sentence, a URL or a path it gets nothing at
all.

A decline is loud, not silent: a mismatched number, a closed issue, a pull
request, and a body whose line begins with a command word properly but says
more than the command — `/claim this one` — each get an answer on the issue and
fail the run. An issue somebody already holds is answered with the holder
named, and reaching the cap for your role is answered too, naming the role,
the cap and your count, though that run still succeeds. Some comments get no
answer at all: a body with no command word anywhere, and a bot's comment, are
both skipped before the action runs, and a body that merely mentions a command
word mid-line starts a run that ends quietly. Re-read the issue afterwards and
confirm your login is in `assignees`: a posted comment is not a claim.

A claim you take this way also ages out: held longer than seven days, it
expires, and another commenter's `/claim` takes it over — or someone with write
access releases it instead. Your own `/claim` on an issue you still hold tells
you so and changes nothing, whatever its age. Expiry is judged while a comment
is being answered, never on a schedule, so nothing is removed until somebody
writes on that issue; and only an assignment this action made can expire, so
one a maintainer added by hand never does.

Release an issue you stop working, before the merge that closes it — the claim
action acts on open issues only, so a stale assignment on a closed one can no
longer be removed.

## Pull requests

Small and single-purpose beats large and comprehensive. One logical change per
commit, with a message that says what changed and why the previous behaviour
was wrong.

A commit message follows Conventional Commits: `type(scope)!: subject`, the
scope and `!` optional, the type one of `build`, `chore`, `ci`, `docs`, `feat`,
`fix`, `perf`, `refactor`, `revert`, `style`, `test`. The type and the `!` must
fit the change, and a breaking change carries the `!`. A message an
automation writes (a bot commit, Dependabot's prefix, the release dispatch)
follows it too. Scopes here are free-form: no name is reserved, so no scope
table is enforced, and the pull-request gate checks the `type(scope)!: subject`
shape only.

Claim the issue before you start, then name it in the pull request's
**Related Issues and Pull Requests** section. The gate runs when the pull
request is opened, edited, reopened, pushed to, or marked ready for review. It
skips bot-authored pull requests (a skipped job reports success, so it does not
block a merge), and the action leaves a draft unjudged until it is marked
ready for review, when it is checked. It checks
the body against the template, that a claimed issue is assigned to you, that
every non-merge commit subject follows Conventional Commits, and that each
commit is attributed to you; [the action's README](https://github.com/Nitjsefnie-Actions/pr-gate#readme)
has the exact rules. On a failure it posts one comment naming every failing
condition and fails its own check; it never closes or reopens the pull
request. Fix the body, the claim or the commits on that same pull request: each
edit or push re-runs the gate and updates the comment once every condition
passes, but assigning the issue does not, so edit or push afterwards. The
failed check blocks the merge only while it is required.

The workflow calls the
[`Nitjsefnie-Actions/pr-gate`](https://github.com/Nitjsefnie-Actions/pr-gate)
action, which reads this repository's PR template at the pull request's base
commit. Report defects in admission behaviour to
[the action's tracker](https://github.com/Nitjsefnie-Actions/pr-gate/issues).
Defects in this repository's caller wiring — its trigger, permissions, inputs,
Bot exclusion or concurrency — belong in this repository's tracker.

In the description, include what changed, why, and the actual output of the
tests you ran. For a performance change, a before and after measurement rather
than an assertion that it should be faster.

If you find a second defect while fixing the first, **file it** rather than
folding it in. A commit that fixes two things is a commit that cannot be
reverted for one of them.
