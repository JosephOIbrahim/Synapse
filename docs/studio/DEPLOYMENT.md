# Synapse Studio Deployment Guide

Deploy Synapse beyond a single seat. In this build every client uses the one
server key: no shipped start path gives artists separate roles, tracks per-artist
sessions or reads `deploy.json` and `users.json` (see the note under Quick Start).
The studio modes do refuse by role: see [Roles](#roles).

## Deployment Modes

| Mode | Bind | Auth | RBAC | TLS | Use Case |
|------|------|------|------|-----|----------|
| `local` | 127.0.0.1 | Optional | Off | No | Single artist, same machine (default) |
| `studio-lan` | 0.0.0.0 | Required | On: outside clients are `viewer` | No | Multi-artist, trusted LAN |
| `studio-vpn` | 0.0.0.0 | Required | On: outside clients are `viewer` | No (`deploy.json` is not read) | Multi-artist, over VPN/internet |

**The in-Houdini hwebserver reads `SYNAPSE_DEPLOY_MODE` from the environment.**
No shipped start path reads `deploy.json`: nothing calls `load_deploy_config()`,
and the fallback Python WebSocket server is started without one. The panel's
`Connect` path starts the hwebserver transport, which decides its bind in
`server/bind_posture.py` from `SYNAPSE_DEPLOY_MODE` (and `SYNAPSE_BIND_ADDRESS`
when set). A LAN bind needs the environment variable set in the Houdini process
— and an auth key; without a key the transport refuses to start and names the
fix. Setup mints `~/.synapse/auth.key` when no readable key exists, so the key half is
already in place. Local mode refuses a non-loopback `SYNAPSE_BIND_ADDRESS`
unless `SYNAPSE_ALLOW_LAN` opts in.

## Quick Start

> **Not read in this build.** No shipped start path reads `deploy.json` or
> `users.json`, so per-artist keys and roles do nothing: every client must use the
> one server key (`SYNAPSE_API_KEY` or `~/.synapse/auth.key`). Steps 1-3 describe
> the fallback server's configuration format.

### 1. Create deploy.json

```json
{
    "mode": "studio-lan",
    "bind": "0.0.0.0",
    "port": 9999,
    "auth_required": true,
    "session_timeout": 3600.0
}
```

Save to `~/.synapse/deploy.json` or set `SYNAPSE_DEPLOY_CONFIG` env var to a custom path.

### 2. Create User Directory

```json
{
    "users": [
        {
            "id": "alice",
            "name": "Alice Chen",
            "role": "lead",
            "key_hash": "sha256:..."
        },
        {
            "id": "bob",
            "name": "Bob Kim",
            "role": "artist",
            "key_hash": "sha256:..."
        }
    ]
}
```

Save to `~/.synapse/users.json`.

### 3. Generate API Key Hashes

Use the `hash_api_key()` utility to generate hashes for storage:

```python
from synapse.server.sessions import hash_api_key
print(hash_api_key("alice-secret-key-here"))
# Output: sha256:a1b2c3d4e5f6...
```

Give each artist their raw key. Store only the hash in `users.json`.

### 4. Connect from Client

Each client sets the server's one key in the environment:

```bash
export SYNAPSE_API_KEY="alice-secret-key-here"
```

Or configure it in their Claude Code MCP settings.

## Configuration Reference

### deploy.json

> Not read by any shipped start path in this build; see the note under Quick Start.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `mode` | string | `"local"` | Deployment mode: `local`, `studio-lan`, `studio-vpn` |
| `bind` | string | `"127.0.0.1"` | Network interface to bind. Auto-set to `0.0.0.0` for studio modes |
| `port` | int | `9999` | WebSocket port |
| `auth_required` | bool | `false` | Require API key authentication. Auto-enabled for studio modes |
| `users_file` | string | `"~/.synapse/users.json"` | Path to user directory file |
| `tls_enabled` | bool | `false` | Enable TLS. Auto-enabled for `studio-vpn` |
| `tls_certfile` | string | `""` | Path to PEM certificate file |
| `tls_keyfile` | string | `""` | Path to PEM private key file |
| `default_role` | string | `"artist"` | Fallback role for authenticated users not in directory |
| `session_timeout` | float | `3600.0` | Idle session timeout in seconds (1 hour) |

### Environment Variables

`SYNAPSE_MODEL_POLICY` selects the local model-sharing rules file and locks the
project selector in Connect a model. Without it, Project rules selects a project
file or defaults to this installation's `.synapse/model_access.json`. Missing
rules ask before remote requests; unreadable rules refuse requests. External MCP
clients retain their own model permissions. See `EGRESS.md` for payload details.

Complete reference â€” every `SYNAPSE_*` environment variable read by production
code, enforced by `tests/test_m3_env_conformance.py` (a new env read without a
row here fails CI; a stale row fails CI).

| Variable | Meaning | Default | Read by | Single-seat vs studio |
|----------|---------|---------|---------|-----------------------|
| `SYNAPSE_RENDER_HOME` | Absolute controller-local directory for the detached render journal; keep outside synced folders and network shares | `%LOCALAPPDATA%/SYNAPSE/render_jobs` on Windows | `server/handlers_farm.py` | Local preview only; studio actor/job ownership not yet qualified |
| `SYNAPSE_FARM_HFS` | Installed Houdini root used by the detached TOPs runner; runtime must match the qualified build | `C:/Program Files/Side Effects Software/Houdini 22.0.508` | `farm/backend.py` | Local Windows Karma CPU preview only |
| `SYNAPSE_MODEL_POLICY` | Deployment override for the local model-sharing policy; takes precedence over the project selector | unset (selected project or installation rules) | `model_access.py`, `panel/project_rules.py` | Both: explicit deployment choice; never contains keys |
| `SYNAPSE_APEX_MCP_ENDPOINT` | H22 native APEX MCP endpoint for the truth-contract provider; `mock` = in-repo mock (pre-drop) | `mock` | `python/synapse/providers/apex_mcp.py` | Both: stays `mock` until D-H22-4 verifies the shipped surface |
| `SYNAPSE_SCOUT_SOURCES` | Path to the federated-source registry scout reads for `domain="apex"` (D-H22-2) | `python/synapse/server/scout_sources.json` | `cognitive/tools/scout.py` | Both: default in-repo path |
| `SYNAPSE_SIDEFX_CORPUS_ROOT` | Absolute local root of the built SideFX help library; overrides `.synapse/sidefx_library.json`. Lookups open the published generation read-only and never download or rebuild; empty, relative and network roots are rejected | unset (use the configuration file; no library if that file is absent) | `cognitive/tools/sidefx_library.py` | Both: provision a local library on each seat; see [SideFX library setup](SIDEFX_LIBRARY.md) |
| `SYNAPSE_PARM_CATALOG_ROOT` | Root directory of the per-build parameter-name catalog the parm gate validates against | `python/synapse/validation/catalogs` | `python/synapse/validation/catalog.py` | Both: in-repo default; studio may point at a shared build catalog |
| `SYNAPSE_PARM_CATALOG_BUILD` | Houdini build whose catalog the gate loads; must match the running build or the gate degrades to advisory | running build | `python/synapse/validation/catalog.py` | Both: leave unset to track the running build |
| `SYNAPSE_API_KEY` | Shared API key for WS/MCP auth; env beats `~/.synapse/auth.key`. Setup mints the key file when no readable key exists, so auth is on out of the box | unset (auth off) | `server/auth.py`, `mcp_server.py`, `installer/synapse_setup/auth_key.py` (mint) | Studio: required for studio-lan/vpn; one shared key (`users.json` is not read) |
| `SYNAPSE_ALLOW_LAN` | `1`/`true`/`yes`/`on` opts in to a non-loopback `SYNAPSE_BIND_ADDRESS` in local mode. The bind still requires an auth key — a non-loopback listen with no key is refused | unset (LAN bind refused) | `server/bind_posture.py` | Studio: prefer `SYNAPSE_DEPLOY_MODE=studio-lan`; this is the explicit local-mode escape hatch |
| `SYNAPSE_AUTOSTART_HWEBSERVER` | `"1"` restores import-time start of the in-Houdini hwebserver endpoint | unset | `server/start_hwebserver.py` | Single-seat convenience |
| `SYNAPSE_BIND_ADDRESS` | Listen address the in-Houdini hwebserver asks its `ADDRESS` setting to bind. Unset: `127.0.0.1` in local mode, the any-address in a studio mode. In local mode a non-loopback value is refused unless `SYNAPSE_ALLOW_LAN` opts in | unset (`127.0.0.1` local / `0.0.0.0` studio) | `server/bind_posture.py` | Both: leave unset for loopback; studio sets an explicit interface or relies on the mode default |
| `SYNAPSE_BRIDGE_FILE` | Override path of the self-healing port sidecar | `~/.synapse/bridge.json` | `server/bridge_endpoint.py` | Both |
| `SYNAPSE_CACHE_ADVISOR_ENABLED` | `1`/`true`/`yes`/`on` enables the read-only resource-aware cache advisor (`synapse_assess_cache`, Mile 4 Phase 1, R-CACHE-1); unset/anything else returns a static disabled card and touches no node | unset (disabled) | `server/handlers_cache.py` | Both: leave unset until Phase 1 is ratified for general use |
| `SYNAPSE_COOK_SANDWICH` | `1`/`true`/`yes`/`on` enables the dev-only update-mode sandwich: `execute_python`/`execute_vex`/`solaris_build_graph` payloads wrap in `Manual` update mode with a snapshot restore + `triggerUpdate` (F1 freeze probe); off = pure passthrough, headless = passthrough, restore failure never masks the payload's exception | unset (off) | `server/update_mode.py` | Dev: leave unset outside the run-by-Joe A/B probe |
| `SYNAPSE_AUTO_CONSOLIDATE` | `1`/`true`/`yes`/`on` arms the AUTOMATIC Moneta consolidation prune inside `add()`; unset means the prune never runs unasked. Disarmed 2026-09-17 after it was found live on the primary with 560 rows qualifying for deletion, 253 of which had no mirror copy. Even when armed it refuses unless every live record is provably mirrored. The APPROVE-gated `synapse_sleep_pass` tool remains the deliberate path | unset (disabled) | `memory/moneta_store.py` | Both: leave unset; an automatic destructive prune is not something the artist asked for |
| `SYNAPSE_ALLOW_SLEEP_PASS` | Exactly `"1"` opts in to `synapse_sleep_pass`, the destructive Moneta consolidation/decay prune; anything else (unset, `"true"`, `"0"`) refuses it with a reason naming this variable. It is read from the environment of the process that runs the SYNAPSE server (for Houdini, the package env block or the system environment), not the MCP client's. No request payload can opt in. Since 5.97.3 (CTO ruling D4) | unset (refused) | `memory/moneta_store.py`, `server/handlers_memory.py` | Both: leave unset unless you mean to prune |
| `SYNAPSE_RECALL_LIST` | `1`/`true`/`yes`/`on` lets a recall that matches no decision show the model a short dated list of saved decisions, without their reasons, so it can ask again in the record's own words. `found` stays false | unset (disabled) | `session/tracker.py` | Both: leave unset until the list has been tested with your model |
| `SYNAPSE_DECISIONS_NEARBY` | A trial: which saved decisions go to the chat model along with your line, in the artist's words. `0`: none. One older lookup stays: before a local model with a small window answers a line with "why" or "what did we decide", SYNAPSE looks in the saved decisions. `1`: up to three that share a thing or a setting with the order, and those that a question is about. `all`: every decision of the scene, newest first, twelve at most; a longer record sends only the near ones. With `0`, SYNAPSE still answers questions about decisions itself where it can, about half of them in a test. The model has to look up the rest. With it on, a local model set a light's intensity to a value that was decided for its exposure | `0` | `panel/decision_action.py` | Both: leave it at `0`, unless you want to try it out |
| `SYNAPSE_DEPLOY_CONFIG` | Path to deploy.json | `~/.synapse/deploy.json` | `server/sessions.py` | Studio |
| `SYNAPSE_DEPLOY_MODE` | `local` / `studio-lan` / `studio-vpn`; `studio-lan` and `studio-vpn` default the hwebserver bind to 0.0.0.0 (an auth key is then required) unless `SYNAPSE_BIND_ADDRESS` sets another address; any other value keeps loopback. Any value other than `local` turns the role check on (see Roles). The fallback WS server writes this var only when it is constructed with a non-local `DeployConfig`, which no shipped start path does | `local` | `server/sessions.py`, `server/rbac.py`, `server/bind_posture.py`, `server/hwebserver_adapter.py`, `server/doctor.py`, `mcp/server.py`, `server/websocket.py` (write) | Studio |
| `SYNAPSE_ENCRYPTION_KEY` | Fernet key for memory-at-rest encryption; wrong key = degraded read-only load, save refused | unset (keyfile / auto-gen) | `core/crypto.py` | Studio: escrow it; must match on restore |
| `SYNAPSE_ENVELOPE_CAPTURE_TIMEOUT` | Fixed bound (seconds, float > 0) on each live-envelope scene-hash hop; bad/<=0 values fall back to the default | `1.0` | `server/integrity_envelope.py` | Both: leave unset |
| `SYNAPSE_EXEC_DEADLINE` | Guards the main-thread exec deadline for generated code: a line tracer raises at the deadline for the payload's own compiled unit; read at call time. `0`/`false`/`off`/`no` disables it. C calls cannot be interrupted and are checked at explicit points, never claimed stopped | `1` (ON; 0/false/off/no disable) | `server/deadline.py` | Both: leave on |
| `SYNAPSE_FILE_LOG` | `"0"`/`"false"` disables the rotating file log (see docs/studio/DIAGNOSTICS.md) | on | `core/logfile.py` | Both: leave on |
| `SYNAPSE_FLOOR_FSYNC_SYNC` | `1`/`true`/`yes`/`on` forces the Floor success-path provenance `os.fsync` inline instead of deferring it to the background pool (deterministic durability in tests) | unset (deferred) | `core/floor_gate.py` | Both: leave unset |
| `SYNAPSE_PANEL_SETTINGS` | Absolute path of the panel settings file (provider/model picks, profile, persisted composer height). Unset, the panel reads and writes `<repo>/.synapse/panel_settings.json`. Audits and tests point it at a scratch file so a verdict never depends on, or rewrites, the artist's state (`audit_panel.py` sets a temp path when unset; CTO B4 2026-09-05) | unset (`<repo>/.synapse/panel_settings.json`) | `panel/settings.py` | Both |
| `SYNAPSE_HYTHON` | Absolute path of the hython the hytest shim runs the PySide-bound tests under (`python .synapse/hytest.py <selector>`); an explicit pin skips build discovery. Unpinned, the shim prefers the installed build whose version equals the committed `h<major>_symbol_table.json` stamp (`python/synapse/cognitive/tools/data/`, 22.0.400 today), then falls back to the newest install - a host with several 22.0.x builds would otherwise run probes on a build with no symbol table. `python .synapse/hytest.py --which` prints the selection and why | unset (discovery: stamp-matched build, else newest) | `.synapse/hytest.py` | Both: pin it - `C:/Program Files/Side Effects Software/Houdini 22.0.400/bin/hython.exe` on this host; see `.env.example` |
| `SYNAPSE_INSPECTOR_TRANSPORT_MODULE` | Dotted module exposing `execute_python`; Inspector last-resort transport (NOT the test-only `..._LIVE_...` var) | unset | `inspector/tool_inspect_stage.py` | Dev |
| `SYNAPSE_LAYOUT_DIRECTION_FILE` | Absolute path of the file that remembers whether networks are laid out vertically or horizontally | `layout_direction.json` beside the panel settings | `core/layout_direction.py` | Both |
| `SYNAPSE_STUDIO_COLORS` | Absolute path of a studio's department names and colours for the organiser. An unreadable file falls back to the defaults | `studio_colors.json` beside the panel settings | `server/network_organise.py` | Studio |
| `SYNAPSE_TOUCHED_DIR` | Folder for the private log of what SYNAPSE changed, one file per scene. “Who touched this?” and “Take back” check a scene's records against it. It holds the words of requests, so keep it off shared drives | `~/.synapse/touched` | `touched/ledger.py` | Both: leave unset |
| `SYNAPSE_DIVE_PICK` | Off by default. Exactly `1` lets the local model sort a question about the scene that SYNAPSE can't place: it picks one of four questions, or none, and the answer is read from the scene. Only a model on this machine is asked, with that one line, for at most 2.5 seconds. Measured with one local model on 120 lines: 48 right with it against 32 without, but 15 wrong against 5, so it stays off | unset (off) | `prompts/dive_pick.py` | Both: leave unset; set it only on a test seat |
| `SYNAPSE_READ_FIRST` | Off by default. Exactly `1` makes SYNAPSE read the scene for a question before the model answers it, in short pieces that let go of Houdini in between, and hands the model what was read. Measured with one local model, it did not help: 19 of 36 right with it against 24 without on the questions it was built for, so it stays off | unset (off) | `panel/read_first.py` | Both: leave unset; set it only on a test seat |
| `SYNAPSE_READ_LINES` | Off by default, and only together with `SYNAPSE_READ_FIRST`. Exactly `1` adds what was read and the reply leaves out as a line under the reply. Too many complete replies got a line they didn't need | unset (off) | `panel/read_first.py` | Both: leave unset; set it only on a test seat |
| `SYNAPSE_LEARN` | Experiment, off by default. Exactly `1` lets an artist ask SYNAPSE to train a small model that previews a slow branch while its sliders move. It has not been run in Houdini yet. Each run asks first and measures in a second Houdini process; the preview sits behind its own switch, which gives the original. Any other value hides it and nothing mentions it | unset (off) | `dive/learn/__init__.py` | Both: leave unset; set it only on a test seat |
| `SYNAPSE_LEDGER_DIR` | agent.usd ledger records | `<repo>/.synapse/ledger` | `memory/ledger.py` | Studio: shared storage |
| `SYNAPSE_LIVE_ENVELOPE` | `"0"`/`"false"`/`"off"` disables live-path IntegrityBlock envelope captures + blocks (latency escape hatch for the unresolved C6/T1 wake-floor hypothesis) | on | `server/integrity_envelope.py` | Both: leave on unless live latency demands shedding it |
| `SYNAPSE_LOG_DIR` | Directory for synapse.log + telemetry.json + freeze dumps | `~/.synapse/logs` | `core/logfile.py`, `server/doctor.py` | Both |
| `SYNAPSE_MAIN_INLINE_BUDGET_S` | Seconds a payload may run INLINE on the main thread (run_on_main fast path 2) before the overrun is logged at WARNING and appended to the guard ledger. Float; unparseable or non-numeric values silently fall back to the default. **Telemetry threshold only** â€” it never raises, never blocks, never changes control flow, so tuning it cannot break a render. Default `5.0` is the `freeze_chain` detection threshold (`resilience.Watchdog.freeze_threshold`): an inline payload that outruns the freeze detector *is* the freeze. Lower it to catch shorter GUI stalls; raise it on a box with legitimately slow cooks to quiet the log | `5.0` | `server/marshal_guard.py` | Both: leave unset |
| `SYNAPSE_MARSHAL_GUARD` | Mode of the main-thread starvation guard (`forbid_main_thread_block`). Exactly three accepted values: `warn` (**default**) logs at ERROR with a full stack, writes a `freeze_stacks_*.txt` thread dump, records a ledger entry, and **does not raise**; `raise` does all of that and additionally raises `MainThreadStarvationError`; `off` records the ledger entry only â€” no log, no dump, no raise. Case-insensitive and whitespace-stripped; any other value degrades to `warn`. Read per call, not cached, so a live session can be flipped without a restart | `warn` | `server/marshal_guard.py` | Both: ship on `warn`; see the warn-vs-raise note below before flipping |
| `SYNAPSE_MCP_READ_ONLY` | Set to `1` (or `true`/`yes`/`on`) to fence every MCP caller to the tools that are read-only under both gating sets, on `/mcp` (a refused call is JSON-RPC `-32005`) and on the `/synapse` WebSocket the stdio bridge uses. The panel's own agent calls `/mcp` too, so it is fenced as well. Stop controls (cancel cook, emergency halt, farm and render cancels, render stop) and protocol commands always pass. Read per call, so a live session can be flipped without a restart | unset (off) | `mcp/read_only_mode.py` | Both |
| `SYNAPSE_MCP_SESSION_END_RECORDS` | `"0"`/`"false"`/`"off"` turns off the session-end record: nothing is queued, no read is posted to Houdini's main thread, nothing is written. Read on every session end, and again by the recorder before it posts a read and before it writes: ends already queued when it is turned off are dropped, and a scene read already posted then still runs on the main thread, but its record is not written. The record is written for an MCP session end and for a disconnect from the fallback WebSocket server (`server/websocket.py`, which the package starts only when the hwebserver adapter cannot load). An MCP session ends by DELETE /mcp, or in the sweep the next initialize runs: a session idle longer than the session TTL (`_DEFAULT_SESSION_TTL`, 30 min) expires, and while more than `_MAX_SESSIONS` (100) are open the least recently active are evicted down to that cap; each gets a record. The GUI's hwebserver `/synapse` endpoint (`server/hwebserver_adapter.py`) writes no session-end record, and a server hosted in hython writes none for either. On, in a graphical session, a recorder thread asks the main thread for a short scene read (label `mcp:session_end:capture` for both callers) and waits up to 30 s (`_CAPTURE_TIMEOUT_S`) once the read is posted. Posting can itself wait while Houdini's main thread holds the HOM lock, so a record can land well after 30 s; a read not finished within the 30 s (not started, still running, or cancelled by the emergency halt) is dropped with its record. The record suspends the scene's pending agent tasks created before the latest end it names (to the second: a task stamped in that end's own second is left alone). That end is the time of a DELETE or a disconnect, or, for a session the sweep removed, its last request (`last_activity`), not the sweep. So a task created after it is left alone, whichever client created it, including one the swept session's own last request started. The record goes into the existing `claude/agent.usd` of the scene open when the read runs, not necessarily the one open when the session ended: a File > Open in between puts it into the newly opened scene, when that scene has one, and suspends that scene's pending tasks created before that end; a File > New usually drops it. For a WebSocket session that ran a command or created a node, the summary is appended to that scene's existing `claude/memory.md` (with `SYNAPSE_AUTO_MEMORY` on it can be lost; see that row). Two records written in the same second overwrite each other (`log_session` names its entry by the second). The test suite sets it to `0` (`tests/conftest.py`) | on | `mcp/session.py` | Both: leave on |
| `SYNAPSE_MEMORY_BACKEND` | `jsonl` (default) / `moneta` / `shadow`; unknown values fall back to jsonl with a warning; `sqlite` is NOT live (dormant factory only). Selects the project memory store AND gates the Ledgerâ†’Moneta enrichment seam (`moneta`/`shadow` only) â€” one switch, both substrates | `jsonl` | `memory/store.py`, `memory/ledger.py` | Both |
| `SYNAPSE_MONETA_USD_ROOT` | Diagnostics-only seam: the Moneta USD root layer (`cortex_root.usda`, or a directory containing it) that `moneta_provenance()`/`synapse_doctor` inspect for condition 4 â€” "are prims authored with typeName `MonetaMemory`". Read-only: it never redirects where memory is written. Unset means the check reports UNKNOWN (not "no typed prims"), which is the honest default today because `memory/moneta_store.py` builds `MonetaConfig` without `use_real_usd=True` and so authors no USD at all | unset | `memory/moneta_runtime.py` | Both: leave unset unless pointing the doctor at a real stage |
| `SYNAPSE_METRICS_INTERVAL` | Live-metrics sample interval, seconds (floor 0.5) | `2.0` | `server/live_metrics.py` | Both |
| `SYNAPSE_MONITOR_EVENT_CAP` | Max buffered events per TOPs monitor stream | `5000` | `server/handlers_tops/_common.py` | Both |
| `SYNAPSE_OPTIX_CACHE_DIR` | Override the Karma XPU OptiX kernel-cache directory the foreground-render guard probes for warmth; empty dir = cold cache = expect the fixed first-render OptiX compile stall, so foreground renders are refused | `%LOCALAPPDATA%/NVIDIA/OptixCache/Houdini<major>` | `server/foreground_guard.py` | Both: leave unset on a standard install; tests + non-standard installs override |
| `SYNAPSE_PATH` | Bridge WS path | `/synapse` | `mcp_server.py`, `panel/ws_bridge.py` (`panel/chat_panel.py` retired in BP9) | Both |
| `SYNAPSE_PORT` | Bridge WS port fallback (sidecar wins) | `9999` | `mcp_server.py`, `server/bridge_endpoint.py`, `server/start_hwebserver.py`, panel | Both |
| `SYNAPSE_PROVENANCE_DIR` | Floor provenance records | `<repo>/.synapse/provenance` | `core/floor_gate.py` | Studio: audited storage |
| `SYNAPSE_PROVENANCE_MAX_RECORDS` | Provenance FIFO cap; <=0 or unparseable disables rotation | `5000` | `core/floor_gate.py` | Studio |
| `SYNAPSE_RAG_ROOT` | TWO meanings â€” see note below table | `<repo>/rag` (recall) / `G:\HOUDINI21_RAG_SYSTEM` (scout, dev-only) | `server/handlers.py`, `cognitive/tools/scout.py` | Both; if set, ONLY to a repo-rag tree |
| `SYNAPSE_RATE_LIMITER` | `"1"` enables the WS rate limiter, `"0"` disables | `1` (on) | `server/start_hwebserver.py` | Studio: never disable |
| `SYNAPSE_REDUCED_MOTION` | `1`/`true`/`yes`/`on` minimizes panel motion (accessibility) | off | `panel/designsystem/tokens.py` | Single-seat (accessibility) |
| `SYNAPSE_REPORTS_DIR` | `synapse_write_report` output dir | `<repo>/docs` | `server/handlers.py` | Studio: show storage |
| `SYNAPSE_RESILIENCE` | `"0"` disables rate-limiter + circuit-breaker (CI escape hatch only) | enabled | `mcp/server.py`, `server/websocket.py` | Studio: never set 0 |
| `SYNAPSE_RETINA_DONE_FALLBACK` | RETINA sentinel fallback: when the manifest can't be resolved, the husk post-frame `.done` sentinel drops an `inconclusive` marker here instead of failing silently (blueprint Â§7 honesty) | unset | `host/retina_sentinel_postframe.py` | Both: leave unset (diagnostic only) |
| `SYNAPSE_RETINA_MANIFEST` | Path to the RETINA perception manifest the host writer just wrote; the carrier the husk post-frame `.done` sentinel reads to locate products (husk-level scripts take no CLI args â€” perception catalog item 2), set per-render by the host hook | unset | `host/retina_manifest.py` (write), `host/retina_sentinel_postframe.py` (read) | Both: set automatically per render |
| `SYNAPSE_RETINA_NONCE` | The per-render nonce the host sets before launching husk; the `.done` sentinel stamps it so T0 can tell this attempt's sentinel from a previous one. Inherited by the renderer process, so a later attempt rewriting its manifest cannot change it | unset | `host/retina_manifest.py` (write), `host/retina_sentinel_postframe.py` (read) | Both: set automatically per render |
| `SYNAPSE_RETINA_WORKER_PYTHON` | The R4 RETINA worker interpreter, as an absolute path to its `*.exe` (CPython 3.12.10 with OpenImageIO 3.1.15.0 and opencv-python-headless 5.0.0.93) that runs `retina/worker_entrypoint.py` for the firefly check. With it set, a render run from the panel is checked when it finishes, and the Review face gets one line. An interpreter whose cv2 is a CUDA build uses the GPU for large frames and falls back to the CPU. It is never discovered: no PATH lookup, no relative path, and a `.bat`/`.cmd` or any other non-`.exe` file is not launched. Unset, no render is checked and the panel says nothing; a direct call, or a value that cannot be used, reads inconclusive "worker not configured" (code `not_configured`) | unset (no firefly check) | `host/retina_worker.py` | Dev seat only until a worker package exists |
| `SYNAPSE_ROOT` | Repo root for panel bootstrap + agent-health JSONL; set by `packages/synapse.json` in live Houdini | `C:\Users\Example\SYNAPSE` (.pypanel) / `~` (agent_health) | `houdini/python_panels/synapse_panel.pypanel` (the shipped loader), `panel/agent_health.py` | Both |
| `SYNAPSE_JEV` | Product-side Jev adapter switch (`python/synapse/jev/adapter.py`). Unset, `off`, `0` or `false` = disabled: `judge()` returns None before any import or I/O. Only `on` enables a call, and only through the fenced adapter (invariant 5, `harness/jev/README.md`). No caller ships yet | unset (off) | `jev/adapter.py` | Both: off until a shadow ledger is graded |
| `SYNAPSE_JEV_LEDGER_DIR` | Directory for the adapter's per-lane JSONL ledger (`<lane>.jsonl`: request hash, question ids, raw answers, ms, mode). Never `synapse.log`, never `harness/jev/ledger` | `~/.synapse/jev` | `jev/adapter.py` | Both |
| `SYNAPSE_SCOUT_DRIFT_POLICY` | `warn` (default) / `refuse` on scout corpus drift | `warn` | `cognitive/tools/scout.py` | Studio: refuse |
| `SYNAPSE_SHOW_CONFIG` | Path to a show.json config layer; precedence env > $HIP > $JOB > defaults | unset | `core/show_config.py` | Both |
| `SYNAPSE_TELEMETRY_FLUSH_S` | Periodic telemetry.json flush interval, seconds; <=0 disables | `60.0` | `server/telemetry_dump.py` | Both |
| `SYNAPSE_USAGE_LEDGER` | Path of the per-task usage ledger the panel worker appends one JSON row to at the end of every conversation loop (provider, model, turns, tool calls, token fields, per-stream ms, outcome). Fenced: a write error never reaches the artist | `~/.synapse/usage/turns.jsonl` | `panel/claude_worker.py` | Both |
| `SYNAPSE_TOPS_MAX_PROCS` | maxprocs for auto-created TOPs localscheduler | cpu_count-2 (min 1) | `server/handlers_tops/_common.py` | Both |
| `SYNAPSE_VEX_ROOT` | Scout VEX store root | == `SYNAPSE_RAG_ROOT` | `cognitive/tools/scout.py` | Dev |
| `SYNAPSE_WORKER_TOOL_MODE` | Autonomous-worker tool policy: `strict` / `standard` / `unrestricted` / `demo` (bp5: read tools + `synapse_run_recipe` only). Absent = default; an explicit unknown value or a value that conflicts with the profile resolves to `strict` (fail closed; Joe DECIDE 2026-09-04, bp5 AUTHORITY). In every mode but `unrestricted`, the panel worker is refused TOP cooks, wedges, HDA installs and edits, renders, farm submits and file writes (`PANEL_BLOCKED_TOOLS`, Joe 2026-12-09) and may delete only nodes its own request created; `unrestricted` skips both rules | `standard` | `panel/worker_policy.py` | Studio: standard or strict |
| `SYNAPSE_WORKER_TOOL_PROFILE` | Optional trusted-host profile selector for the worker tool policy; same vocabulary as `SYNAPSE_WORKER_TOOL_MODE`. When both are set they must agree, otherwise the policy resolves to `strict` | unset | `panel/worker_policy.py` | Both: set by the host, not by the artist |
| `SYNAPSE_WORKER_TOOL_ALLOWLIST` | Optional ceiling on the autonomous worker's tools: a comma-separated list of exact advertised tool names. Unset or empty changes nothing. When set, the worker denies every unlisted tool ("outside the configured worker tool allowlist") and leaves it out of the roster it sends to the model, in every policy mode. It only removes tools: a listed tool is still decided by `SYNAPSE_WORKER_TOOL_MODE`. Read on every check | unset (no ceiling) | `panel/worker_policy.py` | Both: set it in Houdini's environment (user environment, package or launcher) |
| `SYNAPSE_TURN_TOOLS` | Show a small-window model (16,384 tokens or fewer, above 8,192) the few extra tools a request is about, such as the TOPs tools for a TOPs question, in place of tools it does not need. Requests with no such topic get the same list as before. `0` turns it off. It changes only what the model is shown; every rule on a call still applies | on | `panel/turn_tools.py` | Both: set it in Houdini's environment |
| `SYNAPSE_WORKER_TOOL_GATEWAY` | Advertise the tool gateway (`synapse_find_tool`, `synapse_call_tool`) on the short roster a small-window model (16,384 tokens or fewer, above 8,192) is shown, so tools left off it stay reachable by name. `1`/`true`/`on` turns it on; anything else is off. Each gateway call re-enters the worker's own dispatch with the inner tool's name, so every worker check applies; demo and proposal modes refuse the gateway, and `SYNAPSE_WORKER_TOOL_ALLOWLIST` must list both names for it to appear. Off by default: the two schemas (about 750 characters) do not fit the 16,384 roster's history-room budget. Needs the `tool_gateway.intercept` hook in `panel/claude_worker.py` to route | off | `panel/worker_policy.py` | Both: set it in Houdini's environment |
| `SYNAPSE_UNLOCK_LOCKED_ASSETS` | Which locked assets SYNAPSE may unlock (Allow Editing of Contents) to build inside: `created_this_request` (only an asset the same panel request created), `always` (any locked asset except the compound LOPs that have an editable network, such as SOP Create), or `never`. Any other value reads as `never`. Overrides the panel settings key `unlock_locked_assets`. The unlock is in the build's undo group, so one Ctrl+Z re-locks. Read on every create or wire | `created_this_request` | `server/locked_hda.py` | Houdini: set it in Houdini's environment |
| `SYNAPSE_STAGE_NOOP_CHECK` | `0` (or `false`, `off`, `no`) turns off the set_parm no-op warning: the note that a written parm is disabled or hidden in the node's current mode, or that the LOP's active layer did not change, and the whole value of a pair or vector parm when one component was written. The check only observes and never fails a write. Read on every set_parm | on | `server/stage_noop.py` | Houdini: set it in Houdini's environment |
| `SYNAPSE_PROMPTS` | `0` sends every typed line to the model, as before 5.107. On, SYNAPSE reads the line first and does what it can itself. Clear changes run at once; writing files, renders and turning Local only off wait for a typed yes. Checked in an open window on 22.0.508, without a window on 22.0.429 | on | `panel/prompt_drive.py` | Both: leave on |
| `SYNAPSE_SCENE_RECIPES` | The panel's Build list of Solaris setups, and a receipt read from the scene after a chat request that changes it. `0`/`false`/`off`/`no` turns both off | on | `scene_recipes/surface.py`, `panel/synapse_panel.py`, `server/handlers_solaris_graph.py` | Artist: leave on. Studio: your choice |
| `SYNAPSE_RECIPES_BY_MODEL` | `1`/`true`/`on` also lets a model start a setup. Does nothing while `SYNAPSE_SCENE_RECIPES` is off. The local model failed the choosing test | off | `scene_recipes/surface.py` | Both: leave off |
| `SYNAPSE_RECIPE_LEDGER_DIR` | Directory for the Solaris v3 recipe receipt ledger (`receipts.jsonl`, append-only, atomic). Unset = `harness/solaris_v3/ledger/` inside the loaded checkout | unset | `python/synapse/recipes/receipt.py` | Studio: one stable host-owned path per seat |
| `SYNAPSE_RECIPE_DIR` | Local artist saved-network library: native clips, USD metadata, immutable versions and last capture result. The path is shown in Recipes; save/search/insert do not request a model. | unset (`~/.synapse/recipes`) | `python/synapse/recipes/library.py` | Both; use a separate scratch path for trials |
| `SYNAPSE_LOOP_LEDGER_DIR` | Directory holding THE LOOP's append-only precommit ledger (`v00_precommits.jsonl`). Overrides the repo-relative default so a run can write outside the source tree; the tests point it at a tmp dir to stay hermetic. | `harness/loop/ledger/` (repo-relative) | `python/synapse/loop/ports.py` | Studio: set to a durable per-show path so precommits survive a workstation rebuild |
| `SYNAPSE_LOOP_ENABLED` | Exactly `1` enables observational memory capture and artist-requested LOOP context; every other value disengages it. Does not grant scene-operation consent. See [LOOP configuration](../MEMORY_LOOP_REPAIR.md#configuration). | unset (off) | `host/memory_loop.py` | Both: opt in after qualifying the local substrate paths |
| `SYNAPSE_AUTO_MEMORY` | `1`, `on`, `true` or `yes` makes the session tracker write its three automatic housekeeping rows to the memory store ("AI session started", "Executed: <command>", the session summary). Unset or any other value writes none of them. Session stats, explicit memory writes and error rows are unaffected. Read on every call, so it can be changed in a running session. With it on, the summary row of a session that ran a command is written when the session ends. On the fallback WebSocket server (`server/websocket.py`) that write runs from the disconnecting connection's own thread through `run_on_main` (label `memory:add`): the disconnect waits for Houdini's main thread (up to `run_on_main`'s default 10 s, `server/main_thread.py` `_DEFAULT_TIMEOUT`, once the write is posted; a timeout counts toward the stall detector), and if the write times out or raises, the session-end record loses its `claude/memory.md` summary as well (`tests/test_ws_disconnect_session_end.py`); a native (Rust) panic in the write is logged instead and the summary is kept. The GUI's hwebserver `/synapse` disconnect (`server/hwebserver_adapter.py`) makes the same `end_session` write from the coroutine Houdini runs on its asyncio loop, which can be the UI thread (there `run_on_main` runs the write inline); that endpoint writes no session-end record, so it has no summary to lose. | unset (rows are not written) | `session/tracker.py` | Both: it is read inside Houdini, so set it in Houdini's environment (package, launcher, or `os.environ` in the Python shell); a client cannot set it |
| `SYNAPSE_TURN_BUDGET_S` | Wall-clock budget for one panel turn, in seconds. When it is spent the turn gets one last model round with no tools and closes in words, as the round cap does. `0` switches it off. | `600` | `panel/claude_worker.py` | Panel: read at the start of each turn |
| `SYNAPSE_TURN_BUDGET_TOKENS` | Input-token budget for one panel turn, summed over its rounds. Ends the turn the same way. Not applied when the engine reports no usage. `0` switches it off. | `3000000` | `panel/claude_worker.py` | Panel: read at the start of each turn |
| `SYNAPSE_LOOP_PYTHON` | Absolute path to the `python.exe` of an installed Houdini build, `C:/Program Files/Side Effects Software/Houdini <build>/python313/python.exe`, used for bounded, isolated Hanish and Octavius subprocesses. `hython.exe` does not work here. The worker needs that Houdini's `bin` folder on `PATH`; Houdini adds its own when it starts. Setup keeps the value on an update. To change it, add the line to `houdini.env`, which wins over `packages/synapse.json`. Do not edit `synapse.json` by hand if Setup made it: Setup then refuses the next upgrade. Missing executable reports unavailable. | unset (unavailable) | `loop/subprocess_port.py` | Both: pin the qualified Houdini runtime; no automatic install |
| `SYNAPSE_HANISH_ROOT` | Qualified Hanish source directory containing `hanish/`; used only by the isolated forecast/evidence worker. Missing or incompatible sources report unavailable. | unset (unavailable) | `loop/subprocess_port.py` | Both: explicit machine-local source path |
| `SYNAPSE_OCTAVIUS_ROOT` | Qualified Octavius source directory containing its `src/stage/` API; used only to compose private allowlisted context. Missing or incompatible sources report unavailable. | unset (unavailable) | `loop/subprocess_port.py` | Both: explicit machine-local source path |
| `MONETA_SRC` | Source root of the Moneta memory package when it is not pip-installed; inserted on `sys.path` so `import moneta` resolves. Without it (and with no installed wheel) `MemoryPort` reports UNAVAILABLE instead of binding a store. | unset (import from `sys.path` only) | `python/synapse/memory/moneta_runtime.py` | Studio: point at the pinned Moneta checkout, or install the wheel and leave unset |

#### Test-only variables

Read only by the test suite â€” never by production code:

| Variable | Meaning | Read by |
|----------|---------|---------|
| `SYNAPSE_INTEGRATION` | Enables integration tests | `tests/test_e2e_tops.py`, `tests/test_phase1_rungs.py` |
| `SYNAPSE_LOAD_TEST` | Enables the load test | `tests/test_load.py` |
| `SYNAPSE_INSPECTOR_LIVE_TRANSPORT_MODULE` | Live Inspector transport for tests | `tests/test_inspect_live.py` |
| `SYNAPSE_SHOT_FACTS` | `0`/`false`/`off`/`no` turns off the lines about what the shot holds, read from the USD stage after a change in Solaris | on | `sight/live.py` | Houdini: set it in Houdini's environment |
| `SYNAPSE_SPATIAL_LANE` | BP4-SPATIAL (Mile 2): registers the three read-only spatial query tools (describe / classify / frustum) only when set to `1`; the lane is `ratified:false`, so the default is off and unregistered (rule D-1) | unset (off) | `python/synapse/spatial/__init__.py` | Both: leave unset until the spatial lane is ratified |

#### SYNAPSE_MARSHAL_GUARD: why `warn` is the default

`warn` is a deliberate choice, not an unfinished one. The guard is an
instrument shipping during a release freeze, and `raise` converts a path that
currently *works* into a hard failure the first time the guard's scoping rule
proves imperfect. A false positive in `raise` mode breaks a render; a false
positive in `warn` mode writes a log line. That asymmetry decides the default.

The value `warn` produces is the ledger (`guard_events()` / `guard_stats()`,
surfaced through the doctor and `telemetry_dump`). Two questions have to be
answered from real traffic before escalation is justified:

1. **Is the guard quiet on healthy sessions?** A non-zero `violations` count
   under normal single-seat and `/mcp` use means the scoping rule is still
   over-firing, and flipping to `raise` would break working paths.
2. **Does every recorded violation name a genuine main-thread marshal?** Each
   ledger entry carries its `where` call-site id and a `freeze_stacks_*.txt`
   dump; a real starvation shows a MAIN frame stack ending in
   `hdefereval._queueDeferred` â†’ `threading.Condition.wait`.

Flip to `raise` only once (1) holds across a representative sample and (2) is
true of every entry that did fire. This is the same two-stage ratchet the repo
uses for the suite baseline: ship the instrument, collect evidence, then raise
the bar on human-reviewed evidence â€” never on the instrument's own say-so.

`off` exists for the case where the guard itself is suspected of causing
trouble in the field. It keeps the ledger (so the incident stays diagnosable)
while silencing every side effect. It is not the recommended steady state.

**What no mode can do:** none of these unfreeze a main thread already parked in
`hdefereval._condition.wait()`. That condition is notified only by the main
thread's own event-loop callback, so no other thread can release it and no
timeout parameter exists. The guard detects and captures evidence *before* the
park; it is not a recovery mechanism.

#### SYNAPSE_RAG_ROOT: one name, two layouts

One env var, two incompatible consumers:

1. **recall / knowledge_lookup** (`server/handlers.py`) reads it as a
   **repo-rag tree** root â€” expects
   `documentation/_metadata/semantic_index.json` plus
   `skills/houdini21-reference/`. Default: `<repo>/rag`.
2. **scout** (`cognitive/tools/scout.py`) reads it as a **store** root â€”
   expects `corpus/` plus `semantic_index/`. Default:
   `G:\HOUDINI21_RAG_SYSTEM`. On the live MCP path this meaning is inert:
   `mcp_server.py` overrides scout's root to `<repo>/.synapse/scout_corpus`
   (materialized from the repo `rag/` tree), so the env var's scout meaning
   only applies in headless/dev/eval use.

**Operator rule:** leave it unset, or set it ONLY to a repo-rag-tree path.
Pointing it at a store-layout root silently empties recall â€” the
KnowledgeIndex only checks that the directory exists. There is no split
variable: no supported deployment needs the two meanings simultaneously.

## Stage-Hash Integrity Tuning

The R1 scene-integrity hash (`shared/bridge.py`) hashes the COMPOSED Solaris/LOP
stage before and after every stage-touching op. The default algorithm,
`stage.Flatten().ExportToString()` + sha256, scales with **stage size**, not the
mutation â€” a real per-op cost floor on large production stages.

| Variable | Meaning | Default | Read by |
|----------|---------|---------|---------|
| `SYNAPSE_STAGE_HASH_PRIM_THRESHOLD` | Prim-count gate above which the bridge stops running the full `Flatten()`+sha256 per hash and switches to the mode selected by `SYNAPSE_STAGE_HASH_LARGE_MODE`. At/below the threshold the hash is byte-identical to the original `Flatten()` algorithm. Non-negative ints only; a bad value falls back to the default. | `10000` (measured â€” `scripts/probe_stage_hash_floor.py`) | `shared/bridge.py` |
| `SYNAPSE_STAGE_HASH_VOLUME_THRESHOLD` | Authored-array-volume gate (total array elements x authored time samples, counted by a bounded probe that never reads element values). Trips the same `SYNAPSE_STAGE_HASH_LARGE_MODE` switch when a stage is prim-light but value-heavy â€” the H10 class (a 4-prim PointInstancer @ 2M instances cost 2017.9 ms/op while staying under the prim gate). The hash is full-`Flatten()` only when BOTH gates pass. Non-negative ints only; a bad value falls back to the default. | `500000` (measured 2026-08-02 â€” see the H10 constants block in `shared/bridge.py`) | `shared/bridge.py` |
| `SYNAPSE_STAGE_HASH_LARGE_MODE` | What runs ABOVE the threshold. `reduced` (default) â€” a cheap reduced-detail signature (topology, typing, property structure, relationship targets; **no attribute values, no time samples, no metadata**), recorded honestly on the IntegrityBlock as `stage_hash_mode="reduced"` / `stage_hash_full_fidelity=false`. `structural` â€” the COMPLETE structural signature (every mutation class incl. values + time samples; measured NOT faster than `Flatten()`, a memory choice not a speed one). `full` â€” never degrade: `Flatten()` everywhere, the always-full override. | `reduced` | `shared/bridge.py` |

> **The gate is real since 2026-08-01** (BRIDGE-FLOOR). Measured on the dev
> workstation (pxr 0.26.5, median of 3): the per-op `Flatten()` envelope (2
> hashes) costs ~6ms at 100 prims, 0.6â€“0.9s at 10k, 6.9â€“7.7s at 100k â€” a per-op
> floor scaling with stage size, not the mutation. The reduced envelope holds
> ~175ms at 10k and ~1.8s at 100k, independent of authored value volume. The
> honest tradeoff: above the threshold, **value-only edits hash as `no_change`**
> â€” every affected IntegrityBlock says so (`stage_hash_full_fidelity=false`), and
> both hashes of an op always use the same algorithm (mode pinned at
> `scene_hash_before`). Set `SYNAPSE_STAGE_HASH_LARGE_MODE=full` to restore
> full fidelity everywhere; use `scene_hash_ms` telemetry (`scene_hash_stats()`,
> surfaced in `telemetry_dump`) to see what the choice costs on your stages.
> **To see how often the gate actually fired on your stages**, read
> `stage_hash_reduced_ops` and `composition_checks_reduced_ops` from
> `LosslessExecutionBridge.operation_stats()` (CLAUDE.md Â§16.2) â€” lifetime
> counters, so operation-log eviction cannot age them out. Zero means the gate
> never degraded a hash this session; a non-zero count is the honest answer to
> "could a value-only edit have been missed?" (R306).
> The same threshold also sheds `_verify_composition`'s inherit/specialize
> sweep on oversized stages (recorded as `composition_checks_reduced=true`);
> the per-prim reference/payload checks â€” the composition anchor itself â€”
> always run. The sweep shed is keyed on the PRIM threshold only â€” the
> array-volume gate affects the stage hash, never composition validation.
>
> This variable is read in `shared/`, outside the studio env-var conformance scanner
> (`tests/test_m3_env_conformance.py` scans `python/synapse/**`), so it is documented
> here rather than in the `### Environment Variables` table above.

## Roles

**`local` mode (the default) checks no role.** Any other `SYNAPSE_DEPLOY_MODE`
checks one on every command (`server/rbac.py`):

| Caller | Role it gets | Result |
|---|---|---|
| The panel's own calls to `/mcp`, from this machine | `artist` | Edits, renders and runs code, within the panel's own tool policy |
| Any other `/mcp` client | none, judged as `viewer` | Reads, `emergency_halt` and `render_stop` only |
| Any `/synapse` client (in Houdini, or the fallback server) | none, judged as `viewer` | Reads, `emergency_halt` and `render_stop` only |

`emergency_halt` and `render_stop` are open to every caller, and each one from a
caller with no role is logged. Artists don't get separate roles: `users.json` is
not read. The local render farm's commands that prepare, start, read, list or
cancel a job work in `local` mode only; any other mode refuses them whatever the
role. `farm_inspect` and `farm_capabilities` answer in every mode; outside
`local`, the second says every kind of render is unavailable.

The table below is what each role allows; `lead` and `admin` are not given to
anyone by a shipped start path.

| Role | Can Do | Cannot Do |
|------|--------|-----------|
| **viewer** | Read scene, inspect nodes, capture viewport, query knowledge | Create/edit/delete anything, execute code, render |
| **artist** | Everything viewer can + create nodes, execute code, render, manage materials | Manage users, configure server |
| **lead** | Everything artist can + manage users, list sessions | Configure server |
| **admin** | Unrestricted access | Nothing restricted |

**What "execute code" grants.** In `local` mode every holder of the auth key can call `execute_python` and `execute_vex`. A studio mode refuses both to outside clients. This has not been tested against a hostile client. Nothing sandboxes the payload either: code runs in the Houdini process with full `__builtins__`, no import filter and no length cap. In `local` mode, handing out the key is therefore handing out arbitrary local code execution on the host.

## Firewall Rules

For `studio-lan` or `studio-vpn` mode, open the WebSocket port:

```
# Windows Firewall (PowerShell, elevated)
New-NetFirewallRule -DisplayName "Synapse" -Direction Inbound -Protocol TCP -LocalPort 9999 -Action Allow

# Linux (ufw)
sudo ufw allow 9999/tcp
```

## TLS Setup (VPN Mode)

> Not read in this build: the hwebserver transport starts without TLS settings and
> `deploy.json` is not read, so clients connect with `ws://`.

For `studio-vpn`, generate or obtain a TLS certificate:

```bash
# Self-signed (for internal use)
openssl req -x509 -newkey rsa:4096 -keyout key.pem -out cert.pem -days 365 -nodes

# In deploy.json
{
    "mode": "studio-vpn",
    "tls_certfile": "/path/to/cert.pem",
    "tls_keyfile": "/path/to/key.pem"
}
```

Clients connect via `wss://` instead of `ws://` when TLS is enabled.

## Scene-Memory Encryption Keys

### How the key is resolved

1. `SYNAPSE_ENCRYPTION_KEY` env var (priority 1; a base64 Fernet key).
2. `~/.synapse/encryption.key` keyfile.
3. Auto-generate â€” writes `encryption.key` + an escrow copy
   `encryption.key.bak` with a one-time loud backup warning (owner-only
   permissions, best-effort).

### Single-seat warning

The memory store lives at `<hip_dir>/.synapse/` â€” on whatever storage
holds the hip. The auto-generated key lives **per-user** in `~/.synapse/`.
On shared storage, seat B opening the shot loads **degraded**:
recall/search return empty (**amnesia, not an error dialog**), every
`save()` is refused with `RuntimeError`, and timestamped quarantine copies
(`memory.jsonl.degraded-*`) accumulate. **Per-user auto-generation is
single-seat-only.**

### Show-scoped provisioning (the fix)

Generate **one key per show**:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Store it in the studio secret store; the studio launcher/wrapper injects
`SYNAPSE_ENCRYPTION_KEY` into every seat's Houdini environment. Because
the env var beats the keyfile, no per-seat `~/.synapse` cleanup is needed.
Windows caveat: the variable must be set at a level Houdini inherits
(launcher or SYSTEM scope) â€” not a terminal-scoped `set`.

### Rotation and escrow â€” what actually exists

There is **no re-encryption tool**. Changing the key mid-show orphans
existing stores (loud, refused saves) until the old key is restored. The
`.bak` escrow is written **only** for auto-generated keys â€” an
env-provisioned show key gets no `.bak`; escrowing the show key is the
secret store's job. The `key.fingerprint` sidecar (8-hex sha256 prefix,
plaintext, non-secret) is stamped on every save so the next load detects
a changed key **before** any rewrite.

### Verifying a seat

Run `synapse_doctor` â€” its `memory_key_fingerprint` check compares the
active key's fingerprint against the store sidecar and reports
match/mismatch with remediation (see docs/studio/DIAGNOSTICS.md).

## Data Flow Security

When using Claude Code or Claude Desktop as the MCP client, be aware that
tool call results (including scene data like node names, attribute values,
and viewport captures) transit through Anthropic's API infrastructure.

See docs/studio/EGRESS.md for the complete what-leaves-the-building inventory.

For studios with proprietary scenes, consider:
- Using `studio-lan` mode (clients stay on your network; with a cloud model, prompts, chat history, scene context
  and tool results still go to its API)
- Limiting tools with `SYNAPSE_MCP_READ_ONLY` (every client that reaches `/synapse` or `/mcp`; the
  panel's in-process fallback is not covered) or `SYNAPSE_WORKER_TOOL_ALLOWLIST` (the panel
  worker)
- For team members who only need to inspect: in a studio mode an outside client is already
  judged as `viewer`. There is no separate key per person, and `SYNAPSE_MCP_READ_ONLY=1`
  limits a whole server to read-only tools

## Autonomy & Cost Bounds

### Single-seat cost posture

The panel worker loop is bounded at **25 tool-use iterations per turn**
(`synapse/panel/claude_worker.py::_MAX_TOOL_ITERATIONS`). There is **no
token/dollar budget** and the worker does not measure token usage. Per the
2026-06-09 hardening report this is accepted for **single-seat use only** â€”
a per-run monetary budget is a prerequisite for any unattended or
multi-seat use.

### Autonomous render bounds

- `max_iterations` is **clamped server-side to 10**
  (`synapse/autonomy/driver.py::MAX_ITERATIONS_HARD_CAP`); the schema
  default is 3.
- Every run carries a **wall-clock bound** defaulting to the canonical
  600 s client budget (`synapse/core/timeouts.py::timeout_for("autonomous_render")`).
  A run past the bound stops at the next step boundary and returns an
  honest partial report: `success=false`, `stop_reason="wall_clock_exceeded"`,
  with the iterations and evaluation completed so far.
- Raising `max_wall_clock_seconds` in the payload requires raising the
  **client** timeout in step, or the client abandons a run the server will
  still finish.
- Worst-case render work = `max_iterations Ã— frames Ã— (1 + per-frame
  retries)`; the per-frame retry default is 3.

### Kill switches

- `synapse_render_farm_cancel` reaches **both** the running farm sequence
  and a running autonomous driver. Signal semantics: the in-flight frame
  finishes first â€” confirm via `synapse_render_farm_status`. The command
  deliberately bypasses the mutation lock and rate limiting so it cannot
  queue behind the very render it cancels.
- The panel worker's stop is `ClaudeWorker.abort()` (the panel Stop button).
- TOPS cooks cancel via `tops_cancel_cook`.

### What cancel does NOT do

No scene rollback (undo is separate), no deletion of partial frames on
disk, no interruption of an API call already in flight.
