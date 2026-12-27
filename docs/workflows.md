# Workflows

[Back to the README](../README.md) · [Controls and fixes](controls.md) · [Current limits](status.md)

Each workflow follows one pattern. The bold line says what it does, Try shows how to start, and the diagram is the whole mechanism. Open Limits to see what it does not do.

In the diagrams, an orange box is a step SYNAPSE takes. A gray box is your side: what you ask for and what you get back.

The first workflow, [02.1 Build in plain words](../README.md#021-build-in-plain-words), is on the README. Start there.

| | Workflow | You do | SYNAPSE does |
|---|---|---|---|
| 02.2 | [Safer Solaris wiring](#022-safer-solaris-wiring) | Request a Solaris graph | Checks the request, builds, verifies the final wires |
| 02.3 | [Build from a verified recipe](#023-build-from-a-verified-recipe) | Ask in plain words | Reads the scene first; builds with fixed values, or answers UNKNOWN |
| 02.4 | [See what nodes do](#024-see-what-nodes-do) | Select nodes, click Identify | A local bubble beside each node, with no model |
| 02.5 | [Hands-off render](#025-hands-off-render) | Give an intent | Plans, renders, scores and retries within three bounds |
| 02.6 | [Light a subject by role](#026-light-a-subject-by-role) | Name a subject and a rule | Builds a linked rig in one undo step, and keeps your rule if you stated one |
| 02.7 | [Small local models](#027-small-local-models) | Pick a local model | Sends a short tool list, a small prompt and an append-only history |
| 02.8 | [Set parameters by name](#028-set-parameters-by-name) | Ask for a value | Lands near-miss names on the real parameter; several in one call |
| 02.9 | [Build inside assets](#029-build-inside-assets-touch-only-what-it-made) | Ask for a change inside an asset | Builds in its editable network; leaves your locked nodes locked |

## 02.2 Safer Solaris wiring

**An insertion keeps the exact upstream output.** Every connection into a node that already exists reserves its slot before other wires are appended. Merge-style targets also get an order warning, never a silent reorder.

Invalid requests stop before scene changes:

- Preview must be a boolean.
- Managed parameters must be an object.
- A supplied display selector must be the id of a node in the request.

```mermaid
flowchart LR
    accTitle: A Solaris graph request is checked before it changes the scene
    accDescr: Check the request and the existing sockets. An invalid request is refused without an edit. A preview returns the plan without an edit. Apply builds on Houdini's thread and reads the final connections. A match returns verified connections. A mismatch returns an error and claims no verified connection.
    C["Check request +<br/>existing sockets"] -->|"invalid"| N["Refuse<br/>without edits"]
    C -->|"preview"| P["Preview only<br/>without edits"]
    C -->|"apply"| A["Build on<br/>Houdini's thread"]
    A --> F["Read final<br/>connections"]
    F -->|"match"| V["Verified<br/>connections"]
    F -->|"mismatch"| E["Error: no verified<br/>connection claimed"]
    classDef default fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef artist fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef synapse fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A
    class C,A,F synapse
    class N,P,V,E artist
    linkStyle default stroke:#808080,stroke-width:2px
```

Verified connections come from the final wires. If a later cook changes a wire, the builder reports an error instead of returning a stale success receipt.

<details>
<summary><strong>Limits</strong></summary>

- A failed build can leave changes to nodes, wires or layout. Inspect the scene before retrying. SYNAPSE does not step through your history to recover from a failed build.
- These checks do not measure a complex scene's time savings, and they do not qualify every panel interaction.

</details>

<sub>Checked in Houdini 22.0.400: the seven-fix controls passed in fresh headless sessions. A separate graphical session then passed the real production bridge checks, including repeat builds and artist Undo after a refused wire change. See [release notes and evidence](releases/v5.97.2.md#what-was-measured). The inherited merge-warning fix has standalone tests; its original limits remain in the [5.97.3 notes](releases/v5.97.3.md#solaris-merge-warning-side-fix).</sub>

## 02.3 Build from a verified recipe

**SYNAPSE reads the scene before it builds. If anything is missing or ambiguous, the answer is UNKNOWN and nothing is built.**

Three Solaris recipes were built and checked on Houdini 22.0.400: Scatter Instances, a Karma blocker light filter and render passes. No recheck on 22.0.508 or 22.0.429 is on record. Scatter Instances on an imported Gaussian-splat world reads the scene. It finds the camera, the world, the world's collider and the place in the chain where the new nodes go, and it tells you where it read each one.

**Try** in plain words:

```text
Scatter rocks along the cobblestone lane.
```

```mermaid
flowchart LR
    accTitle: A verified recipe reads the scene before it builds
    accDescr: A recipe request reads the live scene for the camera prim, the upstream and downstream nodes, the world prim and the collider file, and reports where each was read. If any is missing or ambiguous the result is UNKNOWN and no node is created. A preview returns the bindings and builds nothing. If all are known the canonical graph is built. A graph supplied by a model is built as sent, except that a Scatter Instances node authoring the recipe's prim is held to the recipe's fixed parameters, with corrections reported and values read back.
    A["Ask in<br/>plain words"] --> Q["build_graph<br/>recipe = scatter_instances"]
    Q --> R["Read the live scene<br/>five bindings + sources"]
    R -->|"missing or ambiguous"| U["UNKNOWN<br/>no node created"]
    R -->|"dry_run"| D["Bindings returned<br/>no build"]
    R -->|"all known"| B["Build the<br/>canonical graph"]
    B --> C["Receipt"]
    G["build_graph<br/>model-supplied graph"] --> E{"Authors the<br/>recipe's prim?"}
    E -->|"yes"| F["Fixed parameters win<br/>corrections reported"]
    E -->|"no"| S["Built as sent"]
    F --> V["Values read back<br/>after the build"]
    B --> V
    classDef default fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef artist fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef synapse fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A
    class A,C artist
    class R,F,V,B,D,S,U,Q,E synapse
    linkStyle default stroke:#808080,stroke-width:2px
```

If everything is known, it builds the recipe with the recipe's own values. An older note in memory cannot change them, and any value it had to correct is listed in the reply. The reply includes an edit receipt.

<details>
<summary><strong>Limits</strong></summary>

- The reader knows one scene shape today: the `/stage` network; exactly one camera; a Camera node feeding the render settings directly; one imported world that still carries its import record, with its source `.ply` and a sibling collider `.glb` beside it. Anything else is UNKNOWN.
- Inspect the recorded operation before using Houdini's own Undo. Different edits can share a label.

</details>

<sub>The [release notes](releases/v5.94.1.md) list what was seen in Houdini and what was not.</sub>

## 02.4 See what nodes do

**A short bubble appears beside each selected node.** It says what the node does, which parameters you changed, and whether the node has an error, a warning or a bypass. **No model runs, and nothing leaves your machine.**

**Try** selecting one or more nodes in a network editor, then click Identify in the prompt box, or send:

```text
/identify
```

Click Identify again, or send `/identify off`, to clear the bubbles. Each bubble comes from the node itself and its page in your local SideFX help library, found the way Houdini's own help finds it, or from an HDA's own help when the library has no page for it.

```mermaid
flowchart LR
    accTitle: Identify draws a short local bubble beside each selected node
    accDescr: The panel reads facts for up to 60 selected nodes on Houdini's main thread. A worker finds each type's exact local help page, or an HDA's own help, and builds each bubble without a model. Old Identify-generated comment blocks are removed in one undo group, artist text kept. The main thread then draws an overlay that follows pan and zoom. The overlay is not saved.
    S["Selected nodes<br/>(up to 60)"] --> I["Click Identify"]
    I --> F["Read node facts<br/>on the main thread"]
    F --> L["Find each type's exact<br/>help page once"]
    L --> C["Build each bubble<br/>without a model"]
    C --> K["Remove old comment blocks<br/>in one undo group"]
    K --> W["Draw an overlay<br/>above the editor"]
    W --> V["Follow pan and zoom;<br/>overlay not saved"]
    classDef default fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef artist fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef synapse fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A
    class S,I artist
    class F,L,C,K,W,V synapse
    linkStyle default stroke:#808080,stroke-width:2px
```

<details>
<summary><strong>Limits</strong></summary>

- Each click reads and draws the first 60 selected nodes. The cap is `CAP = 60` in `python/synapse/identify/bubble.py`, applied before the fact read, and the chip still reports your full selection.
- The overlay is not saved into your scene.
- Identify can also remove its own old-format comment blocks in one undo group while preserving artist text. [Cleanup details](architecture/overview.md#identify).

</details>

<sub>The [release notes](releases/v5.85.0.md) explain the details and the current limits.</sub>

## 02.5 Hands-off render

**`synapse_autonomous_render` takes an intent in plain words and runs the whole render loop:** plan, validate, render the frames through the render ROP (`render_sequence`), score the result, and re-plan when the score falls short.

**It answers at once with a task id.** The loop runs on a worker thread. Call the tool again with that `task_id` to read the status and, once it finishes, the report. A second start with the same intent and settings joins the running task instead of starting another. The default panel worker refuses it (it is approve-gated); start it from Claude Code or another MCP client.

```mermaid
flowchart LR
    accTitle: The autonomous render loop plans, validates, renders, scores and retries
    accDescr: An intent becomes a render plan. Validation either stops and reports, or the plan renders through the render ROP. The frames are scored against the quality threshold. A score below the threshold re-plans while iterations remain; otherwise the loop stops and reports. A score at or above the threshold produces the report.
    I["Intent<br/>plain words"] --> P["Plan the<br/>render"]
    P --> V["Validate<br/>the scene"]
    V -->|"invalid"| X["Stop and<br/>report"]
    V -->|"valid"| R["Render<br/>through the ROP"]
    R --> E["Score the<br/>frames"]
    E -->|"below threshold"| L{"Iterations<br/>left?"}
    L -->|"yes"| P
    L -->|"no"| S["Stop and<br/>report"]
    E -->|"passes"| G["Report"]
    classDef default fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef artist fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef synapse fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A
    class I,X,S,G artist
    class P,V,R,E,L synapse
    linkStyle default stroke:#808080,stroke-width:2px
```

**Limits.** Three bounds apply:

- `max_iterations`: 3 by default, clamped to 10 on the server.
- `quality_threshold`: 0.85 by default.
- A per-run wall-clock bound of 600 seconds by default. It stops at the next step boundary and reports `stop_reason='wall_clock_exceeded'`.

<sub>Producer: the loop and the 10-iteration clamp are `python/synapse/autonomy/driver.py`; the 600-second default is `python/synapse/core/timeouts.py`; the tool contract is `python/synapse/mcp/_tool_registry.py`.</sub>

## 02.6 Light a subject by role

**`synapse_light_by_role` lights one subject the way you describe it, in one undo step. It keeps your rule as a decision when you say which lights skip a thing, or light only that thing.**

**Try** on a stage with one subject prim:

```text
light the hero by role: the set lights skip it, the hero lights hit only it
```

```mermaid
flowchart LR
    accTitle: Light by role builds a linked rig and stores the reason
    accDescr: You name a subject and give a rule. SYNAPSE checks the subject and the network. If a node or light path it would use already exists, it refuses and changes nothing. Otherwise it builds set lights that skip the subject, hero lights that light only the subject, a fill dome and a Karma render tail, in one undo step. It reads the light links back from the cooked stage and takes the build out if they do not match. If you stated which lights skip a thing or light only that thing, it stores that rule as a decision, so a later why question can recall it. Otherwise nothing is stored and the result says so.
    U["Subject and<br/>your rule"] --> C{"Names and paths<br/>free?"}
    C -->|"no"| X["Refused<br/>nothing changed"]
    C -->|"yes"| B["Set, hero and fill lights<br/>plus render tail, one undo step"]
    B --> L{"Links read back<br/>from the stage?"}
    L -->|"no"| O["Build taken out"]
    L -->|"yes"| D["Rule you stated<br/>kept as a decision"]
    D --> W["Ask why later:<br/>recall answers"]
    classDef default fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef artist fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef synapse fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A
    class U,W artist
    class C,X,B,L,O,D synapse
    linkStyle default stroke:#808080,stroke-width:2px
```

<details>
<summary><strong>Limits</strong></summary>

- It builds its standard rig: four set lights, three hero lights and a dome, at their node defaults and unplaced. There is no rim-only mode, so "add a rim light" can still build the whole rig.
- It refuses when a node it would name already exists in that network (`karma_settings`, `OUTPUT` among them), or when its light paths under `/lights` are taken.
- Shadow links stay at their default, and the stored rule stays in memory after Ctrl+Z. About a third of stated rules may not be recognized. The lights are built, and the result says that nothing was saved.

</details>

<sub>Producer: `python/synapse/server/handlers_light_role.py`. Full limits: the [5.105.0 note](releases/v5.105.0.md#limits).</sub>

## 02.7 Small local models

**A local model with a small context window gets a short tool list and a small system prompt. Its conversation is sent append-only, so a local server can reuse what it already read.**

```mermaid
flowchart LR
    accTitle: How a request is sent to a small model's window
    accDescr: The panel learns the model's window from the service or SYNAPSE's model table. A window of 16,384 tokens or fewer gets the short tool list and a small system prompt, and 8,192 or fewer gets that list less four tools. The conversation is sent append-only (also for windows up to 32,768 tokens, not drawn): what was already sent stays the same, and each request adds what is new. When the history nears its room, or the service refuses a request for size, one compaction replaces the oldest part with a short fixed note. A larger window gets the full list.
    W["Model window<br/>reported or known"] --> R{"16,384 tokens<br/>or fewer?"}
    R -->|"yes"| S["Short tool list, 17 tools<br/>13 at 8,192; small prompt"]
    R -->|"no"| F["Full tool list"]
    S --> C["Send append-only<br/>history"]
    C --> A{"Near its room, or<br/>refused for size?"}
    A -->|"no"| D["Reply"]
    A -->|"yes"| K["Compact once, oldest<br/>part becomes a note"]
    K --> C
    F --> D
    classDef default fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef artist fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef synapse fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A
    class D artist
    class W,R,S,F,C,A,K synapse
    linkStyle default stroke:#808080,stroke-width:2px
```

- **A turn that is going nowhere stops,** on any model. After a turn has tried a write, 4 counted rounds in a row that change nothing end it. Separately, the same call asked again with nothing new learned ends any turn. A turn that only reads different nodes is not stopped.
- **Append-only up to 32,768 tokens.** The append-only history and the shorter replies apply to any reported window up to 32,768 tokens; the short list and small prompt to 16,384 or fewer.
- **Shorter replies.** Tool replies the model sees lose internal telemetry and are cut to about 2,000 characters.

<details>
<summary><strong>Limits</strong></summary>

- The window comes from Ollama, from `GET /props` on a custom endpoint on this machine, from SYNAPSE's model table, or from `OLLAMA_CONTEXT_LENGTH`. A remote custom endpoint is never asked.
- Ollama cuts an oversized prompt without refusing it, so a size refusal never reaches SYNAPSE there.
- A local model is slower than a cloud one. On the maintainer's machine the median request took about 30 s on 5.105.7 (one run; see the [5.105.7 note](releases/v5.105.7.md#evidence)).

</details>

<sub>Producer: `COMPACT_WORKER_TOOLS` and `TINY_WINDOW_DROPS` in `python/synapse/panel/worker_policy.py`; `python/synapse/panel/history_view.py`; `python/synapse/panel/progress_watch.py`. Full limits: the [5.105.7 note](releases/v5.105.7.md#limits).</sub>

## 02.8 Set parameters by name

**A near-miss parameter name lands on the parameter the node has, or comes back with ranked suggestions. Several parameters on one node go in one call.**

**Try** on a stage with one light:

```text
make the light warm orange and twice as bright
```

```mermaid
flowchart LR
    accTitle: How SYNAPSE resolves a parameter name before it writes
    accDescr: A model asks to set a parameter by name. SYNAPSE tries the name as given, then its USD alias. If neither exists on the node, it tries the repair rewrites, and keeps one only if that parameter exists on the node and, for a menu, the value is one of its entries. A resolved name is written and the reply names any rewrite. A name that does not resolve is refused, with suggestions ranked by meaning. In a several-parameter call, one refused name means nothing is written.
    U["Set a parameter<br/>by name"] --> A{"Name or its<br/>USD alias exists?"}
    A -->|"yes"| W["Written"]
    A -->|"no"| R{"A repair rewrite<br/>exists on the node?"}
    R -->|"yes, value fits"| N["Written, reply<br/>names the rewrite"]
    R -->|"no"| X["Refused, ranked<br/>suggestions"]
    X --> B["Several at once:<br/>nothing written"]
    classDef default fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef artist fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef synapse fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A
    class U,W,N,B artist
    class A,R,X synapse
    linkStyle default stroke:#808080,stroke-width:2px
```

- **Repaired:** a doubled or glued `light` prefix, spaces for underscores, a light input's USD name (`inputs:intensity`), `focal`, light colour channels (`lightcolorr`) and brightness names (`energy`, which goes to intensity, never exposure).
- **Several at once:** `houdini_set_parm` with `parms`, `{name: value, ...}`. One undo step, all or nothing.

<details>
<summary><strong>Limits</strong></summary>

- The repair runs only after the name and its USD alias were refused, and only onto a parameter the node has. A menu also needs one of its values.
- A nested USD name such as `inputs:shadow:color` is refused, never cut down to `color`. Two names that land on one parameter refuse the whole call.
- Any other wrong name is refused with suggestions, for example `lightpower`.
- `parms` covers one node per call. It saves calls and time, not model rounds.

</details>

<sub>Producer: `python/synapse/core/parm_repair.py`; the `parms` form in `_handle_set_parms`, `python/synapse/server/handlers.py`. Full limits: the [5.105.6 note](releases/v5.105.6.md#limits).</sub>

## 02.9 Build inside assets, touch only what it made

**The panel's model can build inside a locked asset and delete nodes, but only ones it made in the same request.** Your own locked nodes stay locked.

```mermaid
flowchart LR
    accTitle: How SYNAPSE 5.105.7 builds inside a locked asset
    accDescr: SYNAPSE is asked to build or wire inside a node. If the node is not inside a locked asset, it builds. If the locked asset has an editable network inside, such as a SOP Create's sopnet/create, it builds there and the reply says so. Otherwise, under the default setting, it unlocks only an asset this same request created, inside the build's undo group, so one Ctrl+Z puts the lock back. A locked node the artist already had is refused, and the reply names the node and a route that changes its output without unlocking it.
    B["Build or wire<br/>inside a node"] --> L{"Inside a<br/>locked asset?"}
    L -->|"no"| W["Built"]
    L -->|"yes"| E{"Editable network<br/>inside it?"}
    E -->|"yes"| R["Built there,<br/>reply says so"]
    E -->|"no"| C{"Made by this<br/>request?"}
    C -->|"yes"| U["Unlocked and built,<br/>one Ctrl+Z re-locks"]
    C -->|"no"| X["Refused, reply<br/>names the route"]
    classDef default fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef artist fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef synapse fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A
    class B,W,R,U,X artist
    class L,E,C synapse
    linkStyle default stroke:#808080,stroke-width:2px
```

- **Your locked nodes stay locked.** A locked node you already had is refused. The reply names the node, its editable networks, and a node to add after it instead, such as Edit Properties.
- **Scoped deletes.** The panel's model can delete nodes the same request created, without asking. Any other delete is refused with the nodes named, for you to delete.
- **The editable network is found for you.** A SOP Create is built in its `sopnet/create`. A Material Library is not locked, so it is built in directly.

<details>
<summary><strong>Limits</strong></summary>

- The unlock rule is the setting `SYNAPSE_UNLOCK_LOCKED_ASSETS`: `created_this_request` (the default), `always` or `never`. Any other value reads as `never`. Some compound assets are never unlocked, whatever it says.
- The request rule is the panel's. A delete from Claude Code follows Claude Code's own permission prompt, as before. With no panel request open, an unlock under the default setting is refused.
- The Ctrl+Z re-lock was probed on headless hython 22.0.400. No probe on 22.0.429 is recorded.

</details>

<sub>Producer: `python/synapse/server/locked_hda.py`; `python/synapse/core/request_scope.py`; `REQUEST_SCOPED_TOOLS` in `python/synapse/panel/worker_policy.py`. Full limits: the [5.105.7 note](releases/v5.105.7.md#limits).</sub>

## Optional extras

- **JEV assistance:** rank selected-network actions or measure routing. Your generation model stays selected. [JEV key setup](getting-started/jev-setup.md).
- **Local knowledge:** the [SideFX library](studio/SIDEFX_LIBRARY.md), [project memory](architecture/overview.md#project-and-scene-memory) and [checked lookdev suggestions](development/rsi_stage0.md).

---

[Back to the README](../README.md)
