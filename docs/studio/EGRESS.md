# SYNAPSE Egress — What Leaves the Building

The answer to a studio security review's first question: **what leaves the
workstation, to where, and when.** Two lanes exist: **in-process egress**
(SYNAPSE's own API calls) and **client-relay egress** (external MCP clients
SYNAPSE does not control). Conformance-pinned by
`tests/test_m3_egress_docs.py` — a new remote-egress call site fails CI
until this document is updated.

## Remote endpoints

The model lanes have four default remote hosts; owned SDK clients also
honor an explicit `ANTHROPIC_BASE_URL` when created, and permission is checked
against that effective destination. World Labs and the SideFX documentation
downloader reach hosts of their own, listed after them:

- `api.anthropic.com:443` (TLS, `POST /v1/messages`) — the Claude lanes.
- `generativelanguage.googleapis.com:443` (TLS, `POST …:streamGenerateContent`)
  — the **optional** Gemini panel provider, dormant unless the artist switches
  the panel to Gemini. J2 (2026-09-05) adds one read-only metadata call on the
  same host for the TOKEN face's context row: `GET /v1beta/models/{model}`
  (the model's `inputTokenLimit`), once per task from the panel worker, key in
  the header, empty body.
- `integrate.api.nvidia.com:443` (TLS, `POST /v1/chat/completions`) — the
  **optional** NVIDIA / Nemotron panel provider, dormant unless the artist
  switches the panel to Nemotron. Endpoint-overridable via `NVIDIA_BASE_URL`
  (OpenRouter / Ollama-cloud / self-hosted vLLM/NIM) — the default is the
  NVIDIA NIM cloud above.
- `api.typesafe.ai:443` (TLS, `POST /v1/systemone`) — optional JEV routing
  measurements. Off by default; requires a separate exact TypeSafe project
  permission. It does not replace the selected generation model.
- `api.atlas.worldlabs.ai:443` (TLS, `GET /api/v2/operations…` and
  `POST /api/v2/assets/{id}:createReadUrl`) — **World Labs** import, only when the
  artist uses the World Labs window. SYNAPSE reads finished Atlas operations and
  starts no task (`worldlabs/client.py`). The key goes in the `WLT-Api-Key`
  header: typed, from `WLT_API_KEY`, or the key `worldlabs auth login` saved.
  The splat file is then downloaded from the signed HTTPS address Atlas returns,
  without the key. That host is not fixed in the code. Local only stops both.
- `www.sidefx.com:443` (TLS, `GET /docs/houdini/…`) — the SideFX documentation
  downloader (`rag/ingest/sidefx_download.py`), run by hand through
  `scripts/update_sidefx_library.py`. It sends page requests, no project content.

Two further panel engines carry **no fixed first-party endpoint**:

- **Ollama** (`panel/providers/ollama_provider.py`) is localhost-first
  (`http://localhost:11434` — see "Localhost surfaces") but `OLLAMA_HOST`
  can redirect it to a remote/TLS host (e.g. Ollama cloud), making it egress.
- **Custom** (`panel/providers/custom_provider.py`) streams to a
  **user-configured** OpenAI-compatible base URL
  (`.synapse/panel_settings.json`, set via the model chip → Configure…
  dialog). Where it points is entirely operator-chosen.

Both reuse the streaming transport pinned in `nemotron_provider.py`, so the
frozen-egress pin (`tests/test_m3_egress_docs.py`) already covers their code
path; this document is the control for where they are pointed.

### The JEV routing measurement lane

`jev/panel_routing.py` starts at most one shadow observation for an accepted
panel task. `jev/adapter.py` is its single transport door: fixed verified-TLS
destination, an explicit JEV model (the panel requests `jev-latest`), no endpoint
environment override, redirects, or retries. No TypeSafe SDK is required.

The request contains the latest plain-text artist request (up to 4,096
characters), bounded routing context, and two fixed typed classification
questions. It excludes chat history, attachments, tool results, memory, and
live scene reads. Oversized, multimodal, and recognizable code or credential
text are skipped; text filtering cannot identify every secret. The separate
sharing permission explicitly covers the latest artist request. A build-time
permission to send a task summary does not authorize these product requests.

The task's captured project scope crosses the worker boundary. The adapter
rechecks the exact TypeSafe permission and cancellation before transport I/O
and before accepting an answer. Local-only policy, revocation, and stopping
remain authoritative. A generation-model grant cannot authorize this service.

One process-wide transport slot stays occupied until the actual request ends,
even after the 800ms caller wait expires. The panel does not join shadow work
at send, first response, Stop, or task completion. Judgments cannot change
generation inputs or execute tools. Local receipts contain typed labels,
timing, and a request hash rather than request text. See
[panel setup and measurement limits](../panel-jev-routing.md).

### The capability-probe lane (metadata only)

`panel/providers/probe.py` reaches the **same three hosts** — no new host is
introduced — plus a user-configured Custom base URL, using **read-only
list/metadata endpoints**:

| Host | Method | What it asks |
|---|---|---|
| `api.anthropic.com:443` | `GET /v1/models?limit=100` | which models the account is served |
| `integrate.api.nvidia.com:443` (or `NVIDIA_BASE_URL`) | `GET /v1/models` | same |
| `generativelanguage.googleapis.com:443` | `GET /v1beta/models` | same, Gemini only |
| `{custom base_url}` | `GET /models` | same, operator-configured |
| `{custom base_url}` host, loopback only | `GET /props` | the local server's running context window (llama.cpp); empty body, no key; asked once per task on the worker thread. A remote custom endpoint is never asked |
| `localhost:11434` (or `OLLAMA_HOST`) | `GET /api/tags` | local tag list — loopback by default |
| `localhost:11434` (or `OLLAMA_HOST`) | `GET /api/ps` | the context a loaded model is running with; empty body, no key; asked on the worker thread for a local model with no modelfile `num_ctx`, once per window lookup (a few per task) until the model is loaded |

**No prompt, no scene data, no chat history, no tool schema and no memory
content is sent on this lane.** List requests have empty bodies. The bounded
`panel/providers/metadata_probes.py` helper also makes `POST /api/show` requests
to an Ollama endpoint with exactly the selected model name, to read reported
capabilities and weight metadata. Credentials travel only in headers. There are
no model completions or benchmarks during setup.

**No completion is ever requested from this module.** That is enforced, not
asserted: the endpoint allowlist is `probe.FREE_ENDPOINTS`, and
`tests/test_v3_provider_probe.py` parses the module with `ast` and fails if any
non-docstring string literal names a completions path.

**Frequency:** demand-driven, never on a timer. A probe fires only when a caller
reads provider state *and* the last result is older than
`probe.REFRESH_INTERVAL_S` (60 s). An idle panel issues **zero** probes; the
ceiling for this legacy list probe under continuous use is 60 requests/hour/provider.
Explicit connection checks and catalog refreshes are separate. A locally approved
stream rechecks weight metadata before each payload; those checks are not subject
to the legacy list-probe interval.

Call sites:

| Lane | Code | Transport |
|---|---|---|
| Panel worker (Claude) | `python/synapse/panel/claude_worker.py` → `panel/providers/anthropic_provider.py` | stdlib `http.client.HTTPSConnection`, streaming |
| Panel worker (Gemini) | `claude_worker.py` → `panel/providers/gemini_provider.py` | stdlib `http.client.HTTPSConnection`, streaming SSE |
| Panel worker (Nemotron) | `claude_worker.py` → `panel/providers/nemotron_provider.py` | stdlib `http.client.HTTPSConnection`, streaming SSE (OpenAI-compatible) |
| Panel worker (Ollama) | `claude_worker.py` → `panel/providers/ollama_provider.py` | inherited nemotron transport — plaintext HTTP to localhost by default; TLS when `OLLAMA_HOST` is https |
| Panel worker (Custom) | `claude_worker.py` → `panel/providers/custom_provider.py` | inherited nemotron transport to the configured base URL (http or https, scheme preserved) |
| JEV shadow measurement | `panel/claude_worker.py` → `jev/panel_routing.py` → `jev/adapter.py` | stdlib verified-TLS POST to the fixed TypeSafe endpoint, bounded response, no retry or redirect |
| Host daemon agent loop | `host/daemon.py` → `cognitive/agent_loop.py` | vendored `anthropic` SDK |
| Routing tiers 2/3 | `routing/router.py` | `anthropic` SDK |
| Capability probe (all engines) | `panel/providers/probe.py` | stdlib `http.client.HTTPSConnection` / `HTTPConnection`, single bounded `GET`, no retry, no redirect |
| Connection/catalog metadata | `panel/connections.py`, `panel/providers/catalog.py` → `panel/providers/metadata_probes.py` | stdlib HTTP(S), bounded GET or model-name-only Ollama POST, no retry or redirect |
| Guarded SDK factory | `python/synapse/model_access.py` | SDK-compatible HTTPX, no environment proxy, redirect, ambient profile auth or automatic retry |
| CLI agent and planner | `agent/synapse_agent.py`, `agent/synapse_planner.py` → `agent/model_rules.py` | the same guarded SDK factory and request check |
| World Labs import | `panel/worldlabs_dialog.py` → `worldlabs/client.py` | stdlib `urllib`, TLS |
| SideFX documentation download | `scripts/update_sidefx_library.py` → `rag/ingest/sidefx_download.py` | stdlib `urllib`, TLS |
| Search model download | `cognitive/tools/scout_ingest.py`, `scripts/download_embedder_model.py` | the optional `sentence-transformers` package |

No telemetry, analytics, crash-reporting, or update-check endpoint exists
anywhere in the codebase.

## Every outside address written in the code

`tests/test_m3_egress_docs.py` reads the first-party code, takes every web
address and host name written in it, and fails if one is missing from this page.
It does not read `tests/`, `harness/`, `attic/`, `spikes/`, vendored code or
documents other than the help page. It skips this machine's own addresses
(`localhost`, loopback) and addresses filled in while running. It can't see a
host that comes only from a setting, or one that another program such as `pip`
chooses.

| Address | What it is in the code | Is anything sent there? |
|---|---|---|
| `api.anthropic.com` | Claude models | Yes, see above |
| `generativelanguage.googleapis.com` | Gemini models | Yes, see above |
| `integrate.api.nvidia.com` | Nemotron models | Yes, see above |
| `api.typesafe.ai` | JEV routing measurement | Yes, if turned on |
| `api.atlas.worldlabs.ai` | World Labs import | Yes, see above |
| `www.sidefx.com`, `sidefx.com` | Documentation downloader; links under either name are accepted and fetched from `www.sidefx.com` | Yes, page requests, when run by hand |
| `huggingface.co` | The search model behind Scout and **Ground the corpus** | Yes, a file download, only when `sentence-transformers` is installed (Setup leaves it out) and Local only is off. With the model already on this machine the library may still ask the site whether its copy is current. Also when `scripts/download_embedder_model.py`, `scripts/build_semantic_index.py` or `scripts/rewire_assess.py` is run by hand |
| `www.python.org` | The pinned Python that goes into the installer (`installer/toolchain.lock.json`) | Yes, a file download, only when a maintainer builds the installer |
| `github.com` | Links on the help page; the pinned Moneta package in `pyproject.toml`; the SideFX Labs clone in `synapse_labs_extraction_kit/`; a printed link in a maintainer script; the pinned Inno Setup that builds the installer (`installer/toolchain.lock.json`) | Only when a link is opened, a package is installed, the clone is run or a maintainer builds the installer |
| `platform.claude.com`, `ai.google.dev` | Where the model price and size notes came from (`panel/providers/model_facts.py`) | No |
| `git-lfs.github.com` | The first line of a Git LFS placeholder. The model check compares a file's first bytes with it, to say that the real model was never downloaded (`dive/model_file.py`) | No |
| `www.w3.org` | The SVG name space in `design/generate_icons.py` | No |
| `your-service` | Example text in the Custom connection box | No |

Also outside, with no address written in the code: `retina/setup_venv.py` runs
`pip install`, which fetches from the package index pip is set up to use.

A web link in a chat reply opens in the default browser when someone clicks it, and the
address is the one the model wrote. Local only blocks it. Nothing opens by itself.

## Payload classes per lane

| Lane | What is sent, per turn |
|---|---|
| **Panel worker** (`claude_worker`) | The system prompt (identity + TONE.md + current network path + **selected node paths** + frame + hip basename); the full chat history including drag-and-dropped node paths; the schemas of the tools the panel offers its model (89 of the 138 in 5.111 by default, fewer for a small local model): names, descriptions and inputs; and **every tool result serialized in full** — scene inspection output, parameter values, memory recall/search/context content, render metadata. |
| **JEV shadow routing** (`jev/adapter.py`) | Latest bounded plain-text request and bounded context plus fixed typed questions; separately permitted, without history or attachments. |
| **Daemon agent loop** (`agent_loop` / daemon) | The user prompt + registered cognitive tool results (today: `synapse_inspect_stage` stage summaries). |
| **Routing tiers 2/3** (`router`) | The user query + tier-1 RAG knowledge + up to 3 project-memory search results embedded in the user message. |
| **Capability probe** (`providers/probe.py`) | Nothing. Every call is a `GET` with an empty body; only the auth header transits. |
| **Connection/catalog details** (`providers/metadata_probes.py`) | Empty GET body or only the selected model name for Ollama `/api/show`; credentials in headers. |
| **World Labs** | Operation and asset identifiers, the task name and page size, and the Atlas key in its header. No scene data. |
| **SideFX download** | Requests for documentation pages. |
| **CLI agent/planner** | The goal, conversation and tool outputs supplied to that agent or planning operation. The same saved project permission is required. |

## What NEVER leaves

- The **Fernet encryption key** — in-process only. Only the non-secret
  8-hex `key.fingerprint` is ever written, and only locally.
- The **ANTHROPIC_API_KEY** — leaves only as the `x-api-key` auth header
  to the captured Anthropic API destination (`api.anthropic.com` by default), never inside payloads.
- The **GEMINI_API_KEY** (Gemini provider only) — leaves only as the
  `x-goog-api-key` auth header to `generativelanguage.googleapis.com`, never
  inside payloads.
- The **NVIDIA_API_KEY** (Nemotron provider only) — leaves only as the
  `Authorization: Bearer` auth header to the `NVIDIA_BASE_URL` host
  (`integrate.api.nvidia.com` by default), never inside payloads.
- The **OLLAMA_API_KEY** (Ollama provider, optional — cloud/proxied posture
  only; local Ollama needs no key) — leaves only as the `Authorization:
  Bearer` auth header to the `OLLAMA_HOST` endpoint, never inside payloads.
- The **Custom engine key** (optional; the env var *named* in the Configure…
  dialog) — leaves only as the `Authorization: Bearer` auth header to the
  user-configured base URL, never inside payloads.
- The **World Labs (Atlas) key** — sent only as the `WLT-Api-Key` header to
  `api.atlas.worldlabs.ai`, not to the download address.
- The **TYPESAFE_API_KEY** — leaves only as the `Authorization: Bearer`
  header to the fixed `api.typesafe.ai` endpoint, never inside the routing
  payload or local JEV receipt.
- The **memory store ciphertext** — at-rest only.
- Viewport/render pixels are **not** in this never-leaves category: the panel
  worker can attach image bytes from tool results through `vision_attach`.
  Treat captures and render previews as project context that can reach the model.
- The `.hip` file and geometry buffers.

> **Load-bearing caveat:** encryption-at-rest does **not** bound egress.
> Recalled memory content leaves in **plaintext** inside tool results
> whenever recall/search/context tools run. If it's in the store and the
> agent reads it, it can transit the API.

## Localhost surfaces (not egress)

- Panel → MCP loopback `http://localhost:<port>`.
- The Ollama panel engine talks to the local daemon at
  `http://localhost:11434` (`POST /v1/chat/completions` for chat +
  `GET /api/tags` for the model menu + `POST /api/show` for the model's
  context length and capabilities — body: the model name only; connection checks
  and local provenance rechecks can request this before each model payload;
  `GET /api/ps`, empty body, for the context a loaded model runs with)
  — plaintext HTTP, loopback by default. The name `localhost` is never looked
  up: it is opened as `127.0.0.1`, then `::1`, and after a good connection
  check only at the address that was checked (`core/loopback.py`).
  **Caveat:** `OLLAMA_HOST` can redirect this lane to a remote (TLS) host,
  at which point it is egress (see "Remote endpoints").
- The WS fallback server binds localhost by default (deploy-config
  override for studio modes).
- The hwebserver endpoint (port 9999) has origin validation and shared-key
  auth, and its listening interface is now chosen, not inherited:
  `hwebserver.run()` receives `ADDRESS=127.0.0.1` (plus a loopback
  `ALLOWED_HOSTS`) in local mode, and a non-loopback bind is refused with no
  auth key (`server/bind_posture.py`). A fresh Setup install mints
  `~/.synapse/auth.key`. `synapse_doctor`'s `bind_address` check probes the
  listener and fails if a non-loopback local address accepts in local mode.
- Subprocess egress is local-only (`iconvert`/`hoiiotool` conversions,
  PowerShell toast notifications).

## What bounds agent-initiated egress

- `model_access.py` applies local project rules to SYNAPSE-owned panel streams,
  router tiers, daemon/agent-loop, CLI agent and planner requests. Missing rules
  require permission for remote or unverified models; malformed rules or a corrupt
  project selector refuse dispatch. Project rules offers **Ask** and **Local only**.
  Saved background permissions name an exact provider, model and endpoint and
  require explicit sharing consent. **Allow this task** is temporary and scoped
  to that task, connection and key. **Allow for this session** explicitly reuses
  permission for later panel tasks under the same selected project rules and exact
  provider, model, endpoint and credential. It survives panel reopening and ends
  when Houdini exits. Each task still has its own revocable grant. The session
  approval stays only in process memory and cannot authorize background work or
  child-process handoffs. Keys are never stored in these rules.
- **Session · Revoke**, below the prompt, and **More → Revoke session
  model permissions** revoke session approvals across open panels. This also
  prevents unsent tool follow-ups from using a revoked session grant. Saved
  background permissions remain separate. Project rules changes invalidate the
  session approval; changing HIP files alone does not select new project rules.
- Project path, revision and selection generation are captured when work is
  accepted, including queued/asynchronous work and child-agent handoffs. Stop,
  completion, changed project or revoked permission prevents later payloads.
  A request already transmitted may finish. Checks immediately precede physical
  sends; owned transports disable redirects and hidden retries. This is a rule
  for SYNAPSE-owned requests, not a workstation firewall or control of external
  MCP clients. Ask permission discloses prompts, conversation, scene context,
  recalled memory, tool results and images.
- Cross-process CLI handoffs carry the accepted project origin and the cancellation
  state at export. They do not carry a live parent-cancellation channel. The team
  controller's `stop_team` terminates the child processes; merely retaining or
  revoking an in-memory parent scope does not cancel an already-exported token.
  Children still require current saved project permission before each request.
  In-process queued daemon work inherits cancellation dynamically.
- Local approval requires fresh positive GGUF weight metadata from the exact
  loopback Ollama model, checked again on the worker before a payload. Cloud tags,
  relay fields and unknown locality do not qualify. Service metadata is evidence,
  not proof of what a service actually runs. Automatic choice uses fresh reported
  capabilities, includes actual tools/images, and never switches an active task.
- `panel/connections.py` checks the selected service using bounded metadata
  requests (Anthropic/Gemini models, OpenAI-compatible models, or Ollama tags and
  model-name-only details). It sends no project context. Connection setup
  runs off the UI thread and does not claim a successful generation. Keys typed
  in the dialog are panel-session-only; closing clears panel references while
  an existing worker may finish with its captured key. No new plaintext key
  persistence or process-environment mutation is introduced.

- Request receipts are held in a bounded process-local buffer: requested and
  API-reported model identities, destination, permission result and any reported
  token counts. They contain no prompt, image, tool result or credential. Missing
  usage stays unknown; an incomplete stream is a failure rather than a success.

- The **worker allowlist** (`panel/worker_policy.py`,
  `SYNAPSE_WORKER_TOOL_MODE` strict/standard/unrestricted; `standard`
  denies review/approve/critical-gated tools, fail-closed on unknown)
  applies to the autonomous worker and the interactive panel, which passes
  `enforce_worker_policy=True`. A request cannot self-authorize a gated tool.
  An optional `SYNAPSE_WORKER_TOOL_ALLOWLIST` (exact tool names,
  comma-separated) caps that set in every mode: the worker denies unlisted
  tools and does not send their schemas to the model. It cannot grant a tool
  the mode denies.
- The bridge records consent for `/mcp` changes but asks nobody: its consent always allows.
- In `local` mode the live `/synapse` path runs `execute_python` **ungated**; a studio
  mode refuses it. This is the documented single-user-localhost posture (CLAUDE.md §1.2 / D1).
- Iteration cap 25 per worker turn; autonomy runs carry a wall-clock
  bound and clamped iterations; **no token/dollar budget exists** (see
  DEPLOYMENT.md "Autonomy & Cost Bounds").

## Client-relay lane

When Claude Code or Claude Desktop is the MCP client, tool results
transit the **client's** LLM provider under the client's account. SYNAPSE
cannot bound that lane. Mitigations: in a studio deploy mode the role check
treats an outside client as `viewer`, which limits what it can do but not where
its reads go (see DEPLOYMENT.md).

## Open items

- C19's redaction/opt-out hook (a `build_system_prompt` hook + per-tool-
  result filter before serialization) is **not implemented** — this
  document records the posture; gating code is separate work.
- Per-artist roles are not shipped. The studio modes' role check is described in
  DEPLOYMENT.md "Roles".
