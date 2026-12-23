# For developers: architecture, checks and memory

[Back to the README](../README.md) · [Architecture diagrams](architecture/overview.md) · [MCP setup](mcp/SETUP.md)

This page covers how requests reach Houdini, what CI does and does not prove, and how SYNAPSE remembers.

## How requests reach Houdini

**142 tools, two paths.** The registry count comes from [`TOOL_DEFS`](../python/synapse/mcp/_tool_registry.py), checked by [tool-count tests](../tests/test_phase0c_doc1_toolcount.py).

Panel requests prefer HTTP `/mcp`; its ordinary mutations use the execution bridge. Reads, farm controls and Doctor route separately.

The configured stdio client forwards Houdini calls over WebSocket `/synapse` to direct handlers. Those paths have different policy and evidence boundaries.

Setting `SYNAPSE_MCP_READ_ONLY=1` limits every `/mcp` and WebSocket caller, the panel included, to read-only tools; stop controls always pass ([read-only mode](mcp/SETUP.md#read-only-mode)).

[Execution diagrams and limits](architecture/overview.md#execution-paths) · [External MCP setup](mcp/SETUP.md) · [Source development and tests](getting-started/installation.md#for-contributors)

## Developer harnesses

Setup does not install these:

- a scorecard (`harness/scorecard/`) that scores a tree on recall, tool use, latency and build time;
- a substrate loop (`harness/substrate_loop/`) in which a local model proposes changes and keeps only strict gains on a branch. **The loop is not cleared for unattended runs**, and nothing in SYNAPSE starts it.

Run their tests by path; the default suite does not.

## What CI runs

CI runs the suite in six pytest invocations:

- `tests/`
- `harness/jev/tests`
- `harness/harness2/tests`
- `harness/attest/tests`
- `harness/notes/release-v5.97.7/tests`
- `harness/probes/tests`

The first four are also in `testpaths` in [`pyproject.toml`](../pyproject.toml), so a bare `pytest` run collects them.

CI also runs one targeted re-check of the Moneta-backed memory tests. See [the workflow](../.github/workflows/ci.yml).

**CI never runs the Houdini-dependent tests.** No Houdini runtime exists on a CI runner, so tests that need one are deselected there and never execute. Those tests are measured by hand on a maintainer's machine, not by CI.

### Last measured counts

CI runs stock Python 3.11 and 3.14 on Linux, macOS and Windows. CI on `f50d9515` passed six of six jobs, with between 12,663 and 12,673 tests under `tests/` passed and 0 failed on each job ([Actions run 43615813442](https://github.com/JosephOIbrahim/Synapse/actions/runs/43615813442)).

For 5.100.0, the stock suite on the release host was 12,906 passed, 506 skipped, 11 xfailed and 0 failed. Run locally with CI's marker expression (`-m "not needs_houdini"`, `--collect-only`), 13,219 of the 13,405 tests under `tests/` were collected and 186 deselected. Both figures were measured on `00629530` ([5.100.0's evidence](releases/v5.100.0.md#tests)), and neither is a CI-runner count.

The suites that need Houdini were not green on the 5.100.0 release host.

Under hython 22.0.400 the 5.100.0 release tree (`00629530`) gave 116 failed and 4 errors, 120 failing nodes, and master `26861cf9` gave the same 120 on the same host; 1 failed on the release tree without also failing on `26861cf9` ([5.100.0's evidence](releases/v5.100.0.md#tests)).

The seat runs do not exercise Moneta, and those counts move between runs. They were not re-measured for 5.101.0, 5.101.1 or 5.102.0, so this page carries no seat-suite figure for any of them.

The Moneta step, which runs only when the deploy key is configured, shows that Moneta imports; it does not show that the Rust extension runs.

Native Houdini behavior and Windows installer qualification are separate checks. See each [release's evidence](releases/v5.106.0.md) before relying on it.

## How SYNAPSE remembers

Configured memory and scene/project notes supply recalled context. Recall is advice; it does not authorize a scene action.

A scene's notes come back through `synapse_project_setup`. Search and recall read saved decisions, and they do not cover those notes. The panel asks for the notes first when you ask what it remembers about a scene.

Explicit memory writes, decisions and error rows are recorded. Automatic session and action rows are off unless `SYNAPSE_AUTO_MEMORY=1`.

A returned record ID alone does not prove that it will survive a restart; [storage and recall limits](architecture/overview.md#project-and-scene-memory) explain the separate writes.

Moneta's USD mirror is an inspection view, not the storage owner. Missing services and unknown outcomes remain visible. A memory store that cannot be read is reported as a failure, not as an empty answer.

Native policy depends on the installation route. The [source package](../packages/synapse.json) retains OFF. Windows Setup can enable a fresh Windows x64 / H22.0.508 / Python 3.13.17 setup only after pinned-artifact and actual execution checks. On 22.0.429 it stays off.

### Installer and package changes by release

5.104.0 changes `installer/` so Setup creates the local auth key when none exists. It changes no file under `packages/` (`git diff --stat v5.103.0 v5.104.0 -- packages/` is empty).

5.104.1 changes `installer/` so Setup writes a kept `PXR_PLUGINPATH_NAME` list, and a `PYTHONPATH` list kept under `replace`, as one path string; it changes no file under `packages/` either (`git diff --stat v5.104.0 v5.104.1 -- packages/` is empty).

5.104.2 changes no installer code and no file under `packages/`: `git diff --stat v5.104.1 724d766d -- installer/ packages/` is empty, and under `installer/` its release commit changes only the text of `installer/README.md`.

5.105.0 changes no installer code and no file under `packages/` either: `git diff --stat v5.104.2 9b809b11 -- installer/ packages/` is empty, and under `installer/` its release commit changes only the text of `installer/README.md`.

5.105.1 changes no installer code and no file under `packages/` either: `git diff --stat v5.105.0 bde47cea -- installer/ packages/` is empty, and under `installer/` its release commit changes only the text of `installer/README.md`. It changes the shelf script `houdini/scripts/python/synapse_shelf.py`, which Setup installs.

5.105.7 changes installer code: `installer/setup_cli.py`, `installer/synapse_setup/native_policy.py` and `installer/windows/Synapse.iss`, plus the new test `installer/tests/test_native_default.py`. It changes no file under `packages/` or `houdini/`: `git diff --stat v5.105.6 HEAD -- packages/ houdini/` is empty on the release commit.

5.105.6 changes no installer code and no file under `packages/` or `houdini/`: `git diff --stat v5.105.5 HEAD -- installer/ packages/ houdini/` is empty on the release commit.

5.105.5 changes no installer code and no file under `packages/` or `houdini/`: `git diff --stat v5.105.4 HEAD -- installer/ packages/ houdini/` is empty on the release commit.

5.105.4 changes one installer text: the getting-started page Setup shows says the Connect button starts or re-checks the bridge. It changes no file under `packages/` or `houdini/`.

5.105.3 changes installer code: Setup's discovery accepts Houdini 22.0.429 as a tested build, and the wizard, the getting-started page and the payload manifest name both builds. It changes no file under `packages/`. Under `houdini/` it adds the first-run hook (`python3.11libs/uiready.py`, `python3.13libs/uiready.py`, `scripts/python/synapse_first_run.py`) and a shelf-set edit in `toolbar/synapse.shelf`.

5.105.2 changes no installer code and no file under `packages/` either: `git diff --stat v5.105.1 2c5d0ffe -- installer/ packages/` is empty, and under `installer/` its release commit changes only the text of `installer/README.md`. Nothing under `houdini/` changes either.

### Native mode and panics

Explicit OFF and existing default-OFF choices stay OFF. Existing ON needs the same host, artifact and execution qualification. Memory status reports the module as `loaded`, `blocked` or `not_loaded`; a flag alone proves no execution. [Measured limits](releases/v5.97.7.md#tests).

A native panic is caught in four places. If the Moneta store panics while it is built, SYNAPSE logs it, records the fallback and serves the JSONL store. A panic inside `synapse_sleep_pass` returns `ran=False`.

Since 5.97.4, a panic that reaches the command dispatcher gets a failed reply under its request id, and with `SYNAPSE_AUTO_MEMORY=1` a panic in an automatic session row is logged and that row is skipped.

The connection handlers themselves still catch `Exception` only.

### Pruning memory

**`synapse_sleep_pass` is refused unless `SYNAPSE_ALLOW_SLEEP_PASS=1` is set.** It prunes memory, and a request cannot opt in. It only prunes when the active store is Moneta-backed; under the default JSONL store it does nothing.

Over the WebSocket connection the sleep pass opens no undo group, so it cannot take back your last edit. On the in-Houdini HTTP `/mcp` route and the panel's tool route, an opted-in pass still runs inside the bridge's undo group. A pass that fails after pruning is still audited.

A second, separate prune can run inside ordinary writes, and only when `SYNAPSE_AUTO_CONSOLIDATE` is set; it is independent of the sleep pass.

Attention durability has a bounded contract. Moneta 1.3.0 implements preservation of undrained attention in attached keyed snapshots; its degraded/keyless and unattached save paths have separate limits. The local reopen probes do not establish every attention/save/switch/quit path. See [current storage limits](releases/v5.97.7.md#limits).

[Storage and recall diagram](architecture/overview.md#project-and-scene-memory) · [Optional memory LOOP](architecture/overview.md#memory-loop) · [Saved suggestions](development/rsi_stage0.md)

---

[Back to the README](../README.md)
