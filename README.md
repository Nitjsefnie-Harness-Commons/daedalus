# Daedalus

Daedalus is a Chrome-extension-based remote control system for pages in your
browser. It can evaluate JavaScript, keep small hotfixes across page loads, and
control tabs, screenshots, cookies, Chrome DevTools Protocol sessions, and
network capture.

You can drive it through the `daedalus` CLI, an MCP client, or the browser
dashboard.

![The dashboard: live events and the open tabs](docs/dashboard.png)

The same from a shell that has the bridge's token in `DAEDALUS_TOKEN`:

```console
$ daedalus tabs
  1083024110     4s  Example Domain                                      https://example.com/
$ DAEDALUS_ID=1083024110 daedalus exec page-title 'document.title'
→ page-title → tab=1083024110  (14 bytes)
← page-title  tab=1083024110  @channel=page-main  0.1ms
Example Domain
```

## Install

Daedalus has two parts: an unpacked Chrome extension and the bridge in this
repository. They need git, Python 3.14 or newer, and Chrome or Chromium 120 or
newer.

### Get the repository

```bash
git clone https://github.com/Nitjsefnie-Harness-Commons/daedalus
cd daedalus
```

### Load the extension

1. Open `chrome://extensions` in Chrome.
2. Enable **Developer mode**.
3. Click **Load unpacked** and select the repository's `extension/` directory.
4. Open Daedalus's extension options from the puzzle menu.

The extension generates a token on first install and stores it in
`chrome.storage.local`. Copy that token from the options page; the bridge and
its clients use the same value.

A token serves one browser at a time. A second browser or Chrome profile with
the same token is refused, its options page says so, and it connects within
two minutes after the first one is closed.

The extension has no default bridge URL. Leave its options page open for the
first-run setup below.

### Install the Python package

From the repository root, install the CLI into a virtual environment:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install .
```

On Windows, activate it with `.venv\Scripts\activate`. Activate it in every
shell that runs `daedalus` or the bridge. If your system's `python3` is older
than 3.14, create the environment with a newer one, such as `python3.14`.

Install the optional MCP dependencies if you plan to use an MCP client:

```bash
pip install ".[mcp]"
```

The bridge itself is implemented with the Python standard library. Without the
`mcp` extra, it still serves the CLI and dashboard surfaces and reports the MCP
bootstrap failure at startup.

### Update

From the repository root, with the virtual environment active:

```bash
git pull
pip install .
```

Install `".[mcp]"` again instead if you use MCP. Then restart the bridge and
click the reload button of Daedalus on `chrome://extensions`.

### Remove

Stop the bridge, click **Remove** on Daedalus's card on `chrome://extensions`,
and delete the repository directory. It holds the virtual environment and, as
started below, the bridge's data in `.daedalus`.

## First run: evaluate JavaScript in a tab

Start the bridge from the repository root. Replace `<token>` with the value
from the extension options page:

```bash
DAEDALUS_DIR="$PWD/.daedalus" \
DAEDALUS_PORT=8081 \
DAEDALUS_TOKEN=<token> \
python3 server.py
```

A data root belongs to exactly one bridge process. A second bridge pointed
at a root already in use refuses at startup and exits nonzero, so a duplicate
never serves from the same queue.

Back in the extension options, set **Server URL** to
`http://127.0.0.1:8081`, keep the same token, and save. Open a normal web
page that the extension can control, then evaluate its title with the CLI:

```bash
DAEDALUS_TOKEN=<token> DAEDALUS_ID=<tab-id> \
  daedalus exec page-title 'document.title'
```

Use the Chrome tab ID reported by `daedalus tabs`. The command returns the
page's value together with the execution channel.

For the complete command reference, run `daedalus --help` and
`daedalus <command> --help`.

## Call an MCP tool

The MCP listener starts in-process with the bridge when the `mcp` extra is
installed. This repository includes a minimal client for checking one tool
call:

```bash
DAEDALUS_TOKEN=<token> python3 scripts/mcp_probe.py call title \
  '{"tab_id":"<tab-id>"}'
```

For MCP client configuration, authentication, settings, and the tool
inventory, see the [`<mcp>` section of `AGENTS.md`](AGENTS.md).

## Use the dashboard

The bridge serves a browser control surface with no separate build step:

1. Open `http://127.0.0.1:8081/dashboard` in a tab controlled by the
   extension.
2. Open **Settings** in the dashboard.
3. Paste the token from the extension options page and save.
4. Select a tab and evaluate `document.title` in the **Eval** panel.

The dashboard can also drive the extension's tab, screenshot, cookie, hotfix,
request-blocking, network-capture, CDP, CSS, timing, and upload capabilities.
A broadcast evaluation (`-b`, `broadcast=True`) is sent with no tab and runs in
the browser's active tab — with the dashboard focused, that is the dashboard
itself. Select a tab in the dashboard, or set `DAEDALUS_ID` and omit `-b`, to
run it elsewhere.

`DAEDALUS_ID` names the tab for every command that works in one; `--chrome-tab`,
where a command has it, wins. With neither, the commands that change a page
(`exec`, `put`, `navigate`, `reload`, `ext-navigate`, `ext-reload`, `cdp`,
`inject-css`, `remove-css`) refuse, and so do their MCP tools; the other
commands take the active tab (`block-requests`: every tab, later ones
included).

## GM Bridge

Matching pages receive a Tampermonkey-style `window.GM` subset from `page.js`:

| Method | Purpose |
|---|---|
| `GM.getValue(key, default)` | Read a non-reserved extension storage key |
| `GM.setValue(key, value)` | Write a non-reserved extension storage key |
| `GM.deleteValue(key)` | Delete a non-reserved extension storage key |
| `GM.listValues()` | List non-reserved extension storage keys |
| `GM.xmlhttpRequest(opts)` | Make a background-relayed HTTP request, without the user's cookies |
| `GM.addStyle(css)` | Inject CSS into the page |
| `GM.setClipboard(text, type)` | Write to the clipboard |
| `GM.notification(opts)` | Show a desktop notification |
| `GM.openInTab(url, opts)` | Open a tab on a web URL (`http:` or `https:` only) |
| `GM.download(opts)` | Download a file: `onload` runs once it is complete, `onerror` with Chrome's reason if it was refused or interrupted |
| `GM.segmentJob(job)` | Mint this page's job-scoped segment capability through the extension (allowlisted origins only) |
| `GM.info` | Read shim metadata |

Cookie access is intentionally absent from the page-facing shim. It remains an
operator capability available through the authenticated control surfaces.

## Architecture

For component responsibilities, repository layout, data directories, eval
routing, and storage behavior, see the
[`<architecture>` section of `AGENTS.md`](AGENTS.md) and the skill's "Bridge
internals reference" for storage detail.

## Security

Read this before installing the extension.

The manifest currently matches every URL. Each matching top-level page can use
the page-facing shim to make cross-origin requests with `GM.xmlhttpRequest`
(sent without the user's cookies, so a page cannot read or act on the user's
sessions elsewhere), open tabs on web URLs only with `GM.openInTab`, start
downloads with `GM.download`, show notifications with `GM.notification`,
write the clipboard
with `GM.setClipboard`, share non-reserved extension storage through
`GM.getValue`, `GM.setValue`, `GM.deleteValue`, and `GM.listValues`, inject
CSS with `GM.addStyle`, and — only from an origin an operator has allowlisted —
mint a job-scoped segment capability with `GM.segmentJob`. Narrow the
`matches` entries in `extension/manifest.json` if that authority is too broad
for your browser.

**The bridge token and server URL are not reachable through the page's GM
storage methods.** Their reserved `daedalus-` keys are filtered out of reads,
writes, deletion, and enumeration. Treat the token as a credential anyway:
anyone who has it can drive the browser through the bridge.

A page mints a segment capability only through `GM.segmentJob`, and only
from an origin an operator has allowlisted with
`daedalus allow-segment-origin <origin>` (or the MCP `allow_segment_origin`
tool). `POST /segment-job` takes the bridge token, which the page never
holds; the extension makes that request on the page's behalf after comparing
the sender's origin, as Chrome reports it, verbatim against the allowlist,
and refuses every other origin — an empty allowlist refuses everything. The
allowlist lives under a reserved `daedalus-` key, so a page can neither read
nor extend it, and the page receives exactly the job-scoped sig, nothing
else. Allowlisting is a trust decision about the whole origin: the bridge
mint is idempotent for the token, so every script running on an allowlisted
origin — third-party script included — can create jobs under the bridge
token, and re-fetch the sig of any job the token already owns, until
`daedalus revoke-segment-origin <origin>` (or `revoke_segment_origin`)
removes it; `daedalus list-segment-origins` shows the current list. A
page-side relay client such as `examples/hls-segment-relay.js` therefore
runs either with a sig the operator minted through
`daedalus segment-job <job>` or the MCP `segment_job` tool, or by minting
its own from an allowlisted page.

JavaScript results from a page you do not control are not integrity-protected.
The reported execution channel describes how the source ran; it does not make
the returned value trustworthy.

Ordinary evaluation uses banner-free MAIN-world injection. When page policy
blocks that route, Daedalus can fall back to CDP, which displays Chrome's
debugger banner while attached. A kept CDP session or network capture can hold
the attachment longer.

The bridge listens on loopback and speaks plain HTTP. If you expose it through
a reverse proxy, terminate TLS there and preserve token authentication. The
bridge intentionally does not supply deployment-specific CORS or public upload
hosting policy. A dashboard server-URL override aimed at another origin
therefore needs a CORS-enabled reverse proxy in front of that bridge.

Uploads, results and queued commands lie under `DAEDALUS_DIR` in files and
folders named `_` plus the first 32 hex digits of the token's SHA-256, so a
file listing does not show the token. After a change of token the files of the
old one stay there under the old name and are no longer served: rename the old
folder in `uploads/` to the new token's name, or delete it.

A page uploads each HLS segment with `POST /segment`, carrying the job
(percent-encoded UTF-8), segment number and total in the
`X-Daedalus-Segment-Job`, `X-Daedalus-Segment-Seg` and
`X-Daedalus-Segment-Total` headers beside the capability in
`X-Daedalus-Segment-Sig`, so every upload of a job shares one URL. The query
form still works; a job, seg or total sent as both a header and a query
parameter, or a header sent twice, is refused with 400. A CORS-enabled proxy
should allow `POST /segment` and `GET /segment-status` (the responses as well
as their preflights), answer `/segment` preflights with
`Access-Control-Max-Age`, and list `Content-Type` (the relay sends
`application/octet-stream`, which CORS does not safelist) and the four
`X-Daedalus-Segment-*` headers in `Access-Control-Allow-Headers`; the browser
then reuses one preflight across the job's uploads for as long as that age and
its own cap allow.

## Release verification

Published releases include a wheel, source distribution, and `SHA256SUMS`.
The wheel holds only the `daedalus` client, for a machine that talks to a
bridge elsewhere; the bridge and the extension come from the repository. Each
artifact also carries a GitHub build attestation. Download the wheel, verify
it, and install it in a virtual environment:

```bash
gh release download --repo Nitjsefnie-Harness-Commons/daedalus \
  --pattern '*.whl' --pattern SHA256SUMS
sha256sum --check --ignore-missing SHA256SUMS
gh attestation verify daedalus_cli-<version>-py3-none-any.whl \
  --repo Nitjsefnie-Harness-Commons/daedalus
pip install daedalus_cli-<version>-py3-none-any.whl
```

The client reads the bridge's address from `DAEDALUS_URL` and the token from
`DAEDALUS_TOKEN`.

The checksum proves that the published files belong to the same release; the
attestation identifies the workflow, commit, and runner that built the
artifact.

## Where to go next

- Server endpoints and payloads are summarized in the
  [`<endpoints>` section of `AGENTS.md`](AGENTS.md); the full contracts are in the
  skill's "Bridge internals reference"
  (`.claude/skills/changing-daedalus/SKILL.md`).
- Contributor setup, tests, house style, issues, and pull requests are
  documented in [`CONTRIBUTING.md`](CONTRIBUTING.md).
