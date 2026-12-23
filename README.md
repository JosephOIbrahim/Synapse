<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/synapse-wordmark-dark.svg">
    <img src="assets/synapse-wordmark.svg" alt="SYNAPSE" width="360">
  </picture>
</p>

<h3 align="center">An AI assistant that runs inside Houdini 22.</h3>

<p align="center">Connect a local or cloud model, describe the task in plain words, and SYNAPSE builds real nodes you can inspect and edit.</p>

<p align="center"><sub>v5.105.9 · Houdini 22.0.508 and 22.0.429 · Python 3.13 runtime<br>tags: v5.105.9 is Latest</sub></p>

<p align="center">
  <a href="https://github.com/JosephOIbrahim/Synapse/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/JosephOIbrahim/Synapse?style=flat-square&amp;labelColor=0A0A0A&amp;color=FF7759"></a>
  <a href="https://github.com/JosephOIbrahim/Synapse/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/JosephOIbrahim/Synapse/ci.yml?branch=master&amp;style=flat-square&amp;labelColor=0A0A0A"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-FF7759?style=flat-square&amp;labelColor=0A0A0A"></a>
</p>

<p align="center"><a href="https://github.com/JosephOIbrahim/Synapse/releases/download/v5.105.9/SYNAPSE-5.105.9-Setup.exe"><img alt="Download for Windows: SYNAPSE 5.105.9 Setup" src="https://img.shields.io/badge/Download_for_Windows-Setup_5.105.9-FF7759?style=for-the-badge&amp;labelColor=0A0A0A"></a><br><sub>Houdini 22, Windows. Close Houdini, run Setup, then open Houdini. <a href="#01-install">Steps and the checksum check</a>.</sub></p>

<div align="center">

**[01 Install](#01-install)** · **[02 What it does](#02-what-it-does)** · **[03 Controls](#03-controls)** · **[04 When you get stuck](#04-when-you-get-stuck)** · **[05 Reference](#05-reference)**

[What's new](docs/releases/v5.105.9.md) · [Versions and tags](TAGS.md) · [Current limits](docs/status.md)

</div>

## Start here

<p align="center"><a href="assets/synapse-explainer.mp4"><img src="assets/synapse-explainer.gif" alt="A 21-second explainer in five steps: install, open, connect, ask, edit" width="720"></a><br><sub><a href="assets/synapse-explainer.mp4">Watch the 21-second video</a>. Setup is unsigned, so <a href="#01-install">check the file against its checksum</a> before you run it.</sub></p>

1. **Download** [Setup](https://github.com/JosephOIbrahim/Synapse/releases/download/v5.105.9/SYNAPSE-5.105.9-Setup.exe), close Houdini and run it.
2. **Open Houdini.** The Synapse panel opens beside the Network Editor.
3. **Pick a model** in Connect models and add its key if it needs one. Choose Build and edit networks, then Use this model.
4. **Type** `make a box` in a scratch scene.

Read the box below before you use a scene you care about.

[![Play the SYNAPSE tool demonstration](assets/demo_v2_video_thumb.jpg)](https://vimeo.com/1225720538)

[Watch the recorded demonstration on Vimeo](https://vimeo.com/1225720538)

SYNAPSE does the work inside your Houdini scene through tools you can inspect, and what it builds stays yours to edit.

> **Before you start**
>
> SYNAPSE acts without asking first. Start in a scratch scene.
>
> The default worker is limited.
>
> - It can inspect the scene, build nodes, set parameters and connect wires. It can delete nodes it made during the same request.
> - The default worker refuses direct Python and VEX execution, Python nodes, explicit TOP cooks, HDA creation and unrecognized tools. Other connected clients can have broader access. Only connect clients you trust.
> - The panel lets the model set a light's Exposure when your message states the value. It holds a step, or a change with no value, and asks you for the value. After an unconfirmed edit, inspect the scene before taking another action. The panel hides the change-count badge and history note for that turn. The summary can still list confirmed changes.
> - SYNAPSE Revert is unavailable. Review the next step before using Houdini's own Undo or Redo.
>
> Undo covers a recorded operation. It does not reverse a whole conversation, or files written to disk.

## 01 Install

1. Save your scene and close Houdini. Run the [Windows Setup](docs/getting-started/installation.md#windows-installer), or follow [source installation](docs/getting-started/installation.md#source-installation) for v5.105.9.

   Setup is unsigned. Verify its SHA-256 against the same release's checksum before running it. Stop if you cannot verify the file.
2. Open Houdini. The first time, the Synapse panel opens by itself beside the Network Editor. After that, use the Synapse shelf tab, or New Pane Tab, then Synapse.
3. Open Connect models. Choose a provider and model, and add its key if it needs one.
4. For node creation, select Build and edit networks. Choose Check connection, then Use this model.

Using Ollama? Start its service first. Use this model also starts the Houdini bridge; the Connect button starts or re-checks it. Doctor checks the setup without a model.

```mermaid
flowchart LR
    accTitle: From download to a first build
    accDescr: You download Setup and run it with Houdini closed. The first time Houdini opens, SYNAPSE opens its panel beside the Network Editor and adds a Synapse shelf tab. You pick a model and choose Use this model, which also starts the Houdini bridge. Then you describe a task.
    D["Download and<br/>run Setup"] --> O["Panel opens itself<br/>on first launch"]
    O --> S["Synapse shelf tab<br/>for later launches"]
    O --> M["Use this model"]
    M --> B["Bridge starts<br/>with the model"]
    B --> T["Describe a task"]
    classDef default fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef artist fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef synapse fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A
    class D,M,T artist
    class O,B synapse
    linkStyle default stroke:#808080,stroke-width:2px
```

<sub>An orange box is a step SYNAPSE takes. A gray box is your step, or something to use later. The panel opens by itself only on the first launch.</sub>

**Setup creates a key, and in the default local mode SYNAPSE listens on this machine only.**

- If `~/.synapse/auth.key` holds no readable key line, Setup writes one; a file that holds a readable key line is left alone; any other `auth.key` is replaced.
- A source install creates no key: put one line of random text in `~/.synapse/auth.key` to turn authentication on.
- Restart Claude Code and any other MCP client after installing so they read it.

### Which build to get

| You want | Get | Know this |
|---|---|---|
| An installer | [Windows Setup v5.105.9](https://github.com/JosephOIbrahim/Synapse/releases/download/v5.105.9/SYNAPSE-5.105.9-Setup.exe) | Setup remains unsigned. Check the file against the release's [SHA-256 checksum](https://github.com/JosephOIbrahim/Synapse/releases/download/v5.105.9/SHA256SUMS.txt). |
| The source | `git clone https://github.com/JosephOIbrahim/Synapse && git checkout v5.105.9` | The annotated tag is the release's source. |
| To check the tag | `git rev-parse 'v5.105.9^{commit}'` | Resolves the annotated tag to its source commit. |

**Published, installed and running can differ.** This page does not update your seat or an open Houdini session. Install separately, then restart Houdini to load the update.

<sub>What was checked: the [5.105.9 note](docs/releases/v5.105.9.md) carries the checks from before the release commit, what they do not cover, and every limit. Setup includes the panel as of v5.105.9, including `/spatial`, the Render footer row and the scene-reading Scatter recipe.</sub>

## 02 What it does

Nine workflows on one pattern. The bold line says what it does, Try shows how to start, and the diagram is the whole mechanism. Open Limits to see what it does not do.

Reading the diagrams: an orange box is a step SYNAPSE takes. A gray box is your side: what you ask for and what you get back.

| | Workflow | You do | SYNAPSE does |
|---|---|---|---|
| 02.1 | [Build in plain words](#021-build-in-plain-words) | Describe a task | Builds through permitted tools; the result stays editable |
| 02.2 | [Safer Solaris wiring](#022-safer-solaris-wiring) | Request a Solaris graph | Checks the request, builds, verifies the final wires |
| 02.3 | [Build from a verified recipe](#023-build-from-a-verified-recipe) | Ask in plain words | Reads the scene first; builds with fixed values, or answers UNKNOWN |
| 02.4 | [See what nodes do](#024-see-what-nodes-do) | Select nodes, click Identify | A local bubble beside each node, with no model |
| 02.5 | [Hands-off render](#025-hands-off-render) | Give an intent | Plans, renders, scores and retries within three bounds |
| 02.6 | [Light a subject by role](#026-light-a-subject-by-role) | Name a subject and a rule | Builds a linked rig in one undo step and stores your reason |
| 02.7 | [Small local models](#027-small-local-models) | Pick a local model | Sends a short tool list, a small prompt and an append-only history |
| 02.8 | [Set parameters by name](#028-set-parameters-by-name) | Ask for a value | Lands near-miss names on the real parameter; several in one call |
| 02.9 | [Build inside assets](#029-build-inside-assets-touch-only-what-it-made) | Ask for a change inside an asset | Builds in its editable network; leaves your locked nodes locked |

### 02.1 Build in plain words

**SYNAPSE builds real nodes through the tools the worker permits, and the result stays editable in Houdini.**

**Try** in a scratch scene:

```text
make a box
```

Inspect the nodes, change a parameter, then try Undo in Houdini.

```mermaid
flowchart LR
    accTitle: From a prompt to an inspected result
    accDescr: You describe a task. Your model picks a tool. The panel worker policy checks that tool before it runs. A permitted tool runs. A refused tool is not dispatched. SYNAPSE shows the result, or the reason it could not run. You inspect the scene in Houdini.
    U["Describe a task"] --> M["Your model<br/>picks a tool"]
    M --> P["Worker policy<br/>checks the tool"]
    P -->|"refused"| X["Refused<br/>not dispatched"]
    P -->|"permitted"| T["The tool runs"]
    T --> R["Result or<br/>reason shown"]
    R --> I["Inspect in<br/>Houdini"]
    classDef default fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef artist fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef synapse fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A
    class U,I artist
    class M,P,X,T synapse
    linkStyle default stroke:#808080,stroke-width:2px
```

<details>
<summary><strong>Limits</strong></summary>

- Undo covers a recorded operation. It does not reverse a whole conversation, and it does not reverse files written to disk.
- A failed build can leave partial nodes. Inspect the scene and Houdini's next Undo step first. One group can include several edits.
- The default panel worker can inspect the scene, create nodes and materials, set parameters and connect wires. It can delete only nodes created by the same request.
  - It refuses direct Python and VEX execution, Python nodes and Python code parameters. Supported VEX wrangles and their snippet parameters remain available.
  - It refuses explicit TOP cooks (`tops_cook_node`), wedges (`houdini_wedge`), HDA creation (`houdini_hda_create`), renders, exports, memory pruning and unknown tools. Other clients have their own permissions.
  - Five builders in `_WORKER_BUILDER_ALLOWLIST` cover two Solaris graph tools, camera trails, lights by role and the explode control. The worker still checks requests for Python nodes and code parameters. Some builders generate their own node code.
- **SYNAPSE Revert is unavailable.** The panel shows “Houdini Undo only” after confirmed changes. The Undo and Redo tools refuse requests, including inside a batch. Different edits can share a label.
- Check the scene and Houdini's next Undo step first. Ctrl+Z can undo a later edit of yours. If you cannot identify the step, leave history alone.

</details>

<sub>[Tool policy and execution boundaries](docs/architecture/overview.md#permission-and-undo-boundaries)</sub>

### 02.2 Safer Solaris wiring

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

<sub>Checked in Houdini 22.0.400: the seven-fix controls passed in fresh headless sessions. A separate graphical session then passed the real production bridge checks, including repeat builds and artist Undo after a refused wire change. See [release notes and evidence](docs/releases/v5.97.2.md#what-was-measured). The inherited merge-warning fix has standalone tests; its original limits remain in the [5.97.3 notes](docs/releases/v5.97.3.md#solaris-merge-warning-side-fix).</sub>

### 02.3 Build from a verified recipe

**SYNAPSE reads the scene before it builds. If anything is missing or ambiguous, the answer is UNKNOWN and nothing is built.**

Some requests have a recipe that was built and checked on Houdini 22.0.400. Scatter Instances on an imported Gaussian-splat world is one. It finds the camera, the world, the world's collider and the place in the chain where the new nodes go, and it tells you where it read each one.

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

<sub>The [release notes](docs/releases/v5.94.1.md) list what was seen in Houdini and what was not.</sub>

### 02.4 See what nodes do

**A short bubble appears beside each selected node.** It says what the node does, which parameters you changed, and whether the node has an error, a warning or a bypass. **No model runs, and nothing leaves your machine.**

**Try** selecting one or more nodes in a network editor, then click Identify at the bottom of the panel, or send:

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
- Identify can also remove its own old-format comment blocks in one undo group while preserving artist text. [Cleanup details](docs/architecture/overview.md#identify).

</details>

<sub>The [release notes](docs/releases/v5.85.0.md) explain the details and the current limits.</sub>

### 02.5 Hands-off render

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

### 02.6 Light a subject by role

**`synapse_light_by_role` lights one subject the way you describe it, in one undo step, and stores your reason.**

**Try** on a stage with one subject prim:

```text
light the hero by role: the set lights skip it, the hero lights hit only it
```

```mermaid
flowchart LR
    accTitle: Light by role builds a linked rig and stores the reason
    accDescr: You name a subject and give a rule. SYNAPSE checks the subject and the network. If a node or light path it would use already exists, it refuses and changes nothing. Otherwise it builds set lights that skip the subject, hero lights that light only the subject, a fill dome and a Karma render tail, in one undo step. It reads the light links back from the cooked stage and takes the build out if they do not match. It stores your rule as a decision, so a later why question can recall it.
    U["Subject and<br/>your rule"] --> C{"Names and paths<br/>free?"}
    C -->|"no"| X["Refused<br/>nothing changed"]
    C -->|"yes"| B["Set, hero and fill lights<br/>plus render tail, one undo step"]
    B --> L{"Links read back<br/>from the stage?"}
    L -->|"no"| O["Build taken out"]
    L -->|"yes"| D["Rule stored<br/>as a decision"]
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

- It builds its standard rig: four set lights, three hero lights and a dome, at their node defaults and unplaced. There is no rim-only mode.
- It refuses when a node it would name already exists in that network (`karma_settings`, `OUTPUT` among them), or when its light paths under `/lights` are taken.
- Shadow links stay at their default, and the stored reason stays in memory after Ctrl+Z.

</details>

<sub>Producer: `python/synapse/server/handlers_light_role.py`. Full limits: the [5.105.0 note](docs/releases/v5.105.0.md#limits).</sub>

### 02.7 Small local models

**A local model with a small context window gets a short tool list and a small system prompt. Its conversation is sent append-only, so a local server can reuse what it already read.**

```mermaid
flowchart LR
    accTitle: How a request is sent to a small model's window
    accDescr: The panel learns the model's window from the service or SYNAPSE's model table. A window of 16,384 tokens or fewer gets the short tool list and a small system prompt, and 8,192 or fewer gets that list less three tools. The conversation is sent append-only (also for windows up to 32,768 tokens, not drawn): what was already sent stays the same, and each request adds what is new. When the history nears its room, or the service refuses a request for size, one compaction replaces the oldest part with a short fixed note. A larger window gets the full list.
    W["Model window<br/>reported or known"] --> R{"16,384 tokens<br/>or fewer?"}
    R -->|"yes"| S["Short tool list, 16 tools<br/>13 at 8,192; small prompt"]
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
- A local model is slower than a cloud one. On the maintainer's machine the median request took about 30 s on 5.105.7 (one run; see the [5.105.7 note](docs/releases/v5.105.7.md#evidence)).

</details>

<sub>Producer: `COMPACT_WORKER_TOOLS` and `TINY_WINDOW_DROPS` in `python/synapse/panel/worker_policy.py`; `python/synapse/panel/history_view.py`; `python/synapse/panel/progress_watch.py`. Full limits: the [5.105.7 note](docs/releases/v5.105.7.md#limits).</sub>

### 02.8 Set parameters by name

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

<sub>Producer: `python/synapse/core/parm_repair.py`; the `parms` form in `_handle_set_parms`, `python/synapse/server/handlers.py`. Full limits: the [5.105.6 note](docs/releases/v5.105.6.md#limits).</sub>

### 02.9 Build inside assets, touch only what it made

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

<sub>Producer: `python/synapse/server/locked_hda.py`; `python/synapse/core/request_scope.py`; `REQUEST_SCOPED_TOOLS` in `python/synapse/panel/worker_policy.py`. Full limits: the [5.105.7 note](docs/releases/v5.105.7.md#limits).</sub>

### Models and clients

- **Model choice:** Claude, Gemini, NVIDIA Nemotron, Ollama and custom OpenAI-compatible endpoints. Tool support varies.
- **Claude Code:** use SYNAPSE's tools from Claude Code through [MCP](docs/mcp/SETUP.md#claude-code). It asks before each tool call unless you allow that tool.
- **Optional JEV assistance:** rank selected-network actions or measure routing. Your generation model stays selected.
- **Local knowledge:** the [SideFX library](docs/studio/SIDEFX_LIBRARY.md), [project memory](docs/architecture/overview.md#project-and-scene-memory) and [checked lookdev suggestions](docs/development/rsi_stage0.md).

[Current limits](docs/status.md) (reviewed for v5.99.0) · [Changelog](CHANGELOG.md)

**5.105.9** · [Latest release notes](docs/releases/v5.105.9.md).

## 03 Controls

| I want to… | Open or use… |
|---|---|
| Change the generation model | The model name at the top, or Connect models. |
| Be asked once, not before every task | Connect models, then Use this model. A cloud or remote model asks once: Allow for this session, or Ask each task. Revoke it in More. |
| Keep every request on this computer | Local only, in More. Only a model checked as running on this computer gets project content. It is a SYNAPSE request rule, not a firewall. |
| Add my JEV / TypeSafe key | Connect models, then JEV / TypeSafe key setup, then Save session key. [Setup guide](docs/getting-started/jev-setup.md). |
| Make more room for my prompt | Drag Resize above the input box. |
| Find an action | Commands below the input box. |
| See what selected nodes do | Identify at the bottom of the panel, or send `/identify`. |
| Lay out my nodes | Select them, then Flow at the bottom of the panel. The arrow on the button sets top to bottom or left to right. Positions only, one undo step. |
| Tidy each build | Organise after each build, in More. Off until you turn it on. It adds notes to your scene, and the model can read them. |
| Read what a button does | Press and hold it. Holding does not click, except on Stop. |
| Read how the shot's camera moves | Send `/spatial`. It draws the path in one undo step, with no model call. |
| Ask what SYNAPSE remembers about this scene | Ask in plain words. It reads this scene's saved notes first, and it says the answer is recalled, not measured again. |
| Import a World Labs Atlas splat scene, or a Gaussian `.spz` / `.ply` | World Labs beside Cloud relay. [Import flow and limits](docs/architecture/overview.md#world-labs-import). |
| Connect the SideFX help library | Follow [Build and connect](docs/studio/SIDEFX_LIBRARY.md#build-and-connect); Scout searches the published local index. |
| Check a connection | Connect, then Doctor. |

Saving a JEV key keeps it in memory until Houdini closes.

**Saving the key does not enable JEV, verify it or grant data permission.** The setup guide walks through those separate controls.

### Three ways to stop

| Control | What it reaches | Limit |
|---|---|---|
| Stop | The panel's current turn. | Does not prove an active cook or render has stopped. |
| Cancel cook, in the overflow menu | One known cooking node. | Unavailable when SYNAPSE cannot identify the node. |
| Emergency halt, in the overflow menu | Cooking TOP networks under `/tasks`, `/obj`, `/stage`, `/out`; captures a session report. | Background renders are reported, not stopped. |

**A turn also stops itself.** It ends after 25 tool rounds, 10 minutes or 3,000,000 input tokens, whichever comes first. The last line of the reply says which limit it reached, and no tool runs after that line.

The numbers are `_MAX_TOOL_ITERATIONS`, `SYNAPSE_TURN_BUDGET_S` and `SYNAPSE_TURN_BUDGET_TOKENS` in `python/synapse/panel/claude_worker.py`.

## 04 When you get stuck

| What you see | Try this first |
|---|---|
| No Synapse pane | Open the Synapse shelf tab, or New Pane Tab, then Synapse. Still none: restart Houdini, then [verify installation](docs/getting-started/installation.md#verify-the-installation). |
| "SynapseHandler could not be loaded (…)" | The message names the failing import and says it is a panel import/setup error, not a Houdini connection problem. Check the named module and the seat's Python environment. Producer: `python/synapse/panel/tool_executor.py`. |
| Missing Ollama models | Start Ollama, then reopen Connect models and Check connection. |
| Unsure where the TypeSafe key goes | [JEV key setup](docs/getting-started/jev-setup.md#add-your-key). |
| No saved suggestion | Read its reason. A checked record, matching version and project memory owner are required. |
| Build running away | Use [Cancel cook or Emergency halt](#three-ways-to-stop), then inspect the scene. |
| Identify bubbles say "Not in the local SideFX library" | [Build and connect the SideFX library](docs/studio/SIDEFX_LIBRARY.md#build-and-connect), then restart Houdini. |

[Report a bug](https://github.com/JosephOIbrahim/Synapse/issues/new/choose) · [First-session walkthrough](docs/getting-started/quickstart.md)

## 05 Reference

Detail you can come back to. Each block opens in place.

<details>
<summary><strong>What's new in 5.105.9</strong></summary>

**5.105.9 is tested on Houdini 22.0.508 and 22.0.429. Houdini 22.0.400 is retired.** If you work in 22.0.400, stay on 5.105.8.

- **Replies:** a search that matches nothing no longer reads as an empty scene. A "Done" with no call behind it gets a warning line, with the gaps named below. So does "I rendered it" with no render.
- **Builds:** one refused Exposure edit no longer stops the rest.
- **Your layout:** adding a node no longer moves yours. New nodes run top to bottom, or left to right if you choose it. Flow lays out the nodes you select. Material and Copernicus nodes no longer land on each other.
- **Panel:** press and hold a button to read what it does. One column, a shorter receipt, a new welcome logo.
- **Render Farm:** it now refuses a scene it cannot load in full.
- **Firefly check, optional:** after a render from the chat, a line gives the number of possible fireflies. It does not run straight after an install. It needs a Python of its own with OpenCV, a setting that points to it, and the panel's unrestricted tool mode, because the default mode refuses renders.

**Check older Render Farm frames.** In earlier versions a local job could drop KineFX or APEX nodes and still report the frame as complete. If your scene uses either, look at those frames again.

**Limits.** The Render Farm, the Copernicus lookdev template and native Moneta work on 22.0.508 only. Inserting nodes into a Solaris chain still moves the nodes below them. The "Done" check does not compare the node or the value, and it misses a reply that says the value was already set. Houdini can freeze for a few seconds while a render from the chat runs.

<sub>Producers: `TESTED_BUILDS` in `installer/synapse_setup/discovery.py`; `QUALIFIED_BUILD` in `python/synapse/farm/package.py` and `python/synapse/server/solaris_lookdev.py`; `supported_hosts` in `installer/native_artifact.json`; `python/synapse/panel/claim_check.py`; `python/synapse/server/node_placement.py`; `python/synapse/host/retina_worker.py` and `retina/`. The freeze: 5 to 7 seconds in an open 22.0.508 window, in the [5.105.9 note](docs/releases/v5.105.9.md).</sub>

</details>

<details>
<summary><strong>What's new in 5.105.8</strong></summary>

Lost edit replies stay unconfirmed, even if a later read finds the requested value. The panel stops recognized repeats of an unconfirmed Solaris translation. The panel lets the model set a light's Exposure when your message states the value, and holds a step or a change with no value. Setup removes the previous managed native import path during migration. Read the [input restrictions and limits](docs/releases/v5.105.8.md#limits) before using tools.

</details>

<details>
<summary><strong>What's new in 5.105.7</strong></summary>

**5.105.7 is faster on a small local model, and the panel's model touches only what it made.** On the same 36 requests it was about 2.2x faster than 5.105.6 (median 30 s against 67 s, one run). It did not cut false "done" claims: 27 of 36 requests against 26.

- **Small local models:** an append-only history, a small system prompt, a 16-tool list, and a compact lookup. See [02.7](#027-small-local-models).
- **Any model:** a turn that has tried a write and then gets nowhere stops with a note.
- **Your nodes:** it can delete nodes, and unlock a locked asset to build inside it, only when the same request made them. See [02.9](#029-build-inside-assets-touch-only-what-it-made).
- **Handed to you:** the panel's model no longer runs cooks, wedges, asset installs and edits, renders, farm jobs, file writes or Python nodes. It says so and offers what it can do instead.
- **Local only:** turning it on forgets the keys the panel holds for services off this machine, including the TypeSafe session key. The few copies left in memory elsewhere are refused before any request.
- **After each turn:** a self-check record, and a note under an answer the calls contradict.
- **Generated code.** 5.105.7 addressed quoting in two tools. Houdini could still expand values in generated code. See the [correction](docs/releases/v5.105.7.md).

[Full notes and limits](docs/releases/v5.105.7.md).

</details>

<details>
<summary><strong>What's new in 5.105.6</strong></summary>

**5.105.6 makes a model's near-miss parameter names land, and sets several parameters in one call.**

A doubled `light` prefix, a USD name such as `inputs:intensity`, a light colour channel such as `lightcolorr`, or `energy` for brightness now lands on the parameter the node has, and the reply names the rewrite. A name that cannot be repaired comes back with ranked suggestions. `houdini_set_parm` takes `parms` to set several parameters on one node in one undo step, all or nothing. [Full notes and limits](docs/releases/v5.105.6.md).

</details>

<details>
<summary><strong>What's new in 5.105.5</strong></summary>

**5.105.5 asks once when you connect a model, and adds a Local only switch.**

After Use this model in Connect models, a cloud or remote model asks one time: Allow for this session, or Ask each task. Allow covers the following tasks until Houdini exits, the project rules change, or you revoke it in More. A checked local model is not asked at connect.

Local only, in More, keeps project content on models checked as running on this computer. It keeps your saved permissions. Like those permissions, it resets when you install a new version. [Full notes and limits](docs/releases/v5.105.5.md).

</details>

<details>
<summary><strong>What's new in 5.105.4</strong></summary>

**5.105.4 cuts the rounds a model loses to names that do not exist in Houdini 22.**

A refused node name such as `lop_camera` or `camera::2.0` is repaired to the real type when a fixed rewrite finds one in that network, and the result says so; LOP names with no repair get one exact hint. Karma, Solaris and material settings now land on real parameters, and a render or material-binding setting that could not be applied is named in the result.

On Joe's local model, a 40-task probe went from 46 failed node creates to 10. [Full notes and limits](docs/releases/v5.105.4.md).

</details>

<details>
<summary><strong>What's new in 5.105.3</strong></summary>

**5.105.3 shortens the path from download to a working panel.**

The first time Houdini starts after installing, the Synapse panel opens by itself beside the Network Editor, and a Synapse shelf tab is in the shelf. Choosing Use this model also starts the Houdini bridge, so a first session needs one connect, not two.

Setup accepts Houdini 22.0.429 as a tested build next to 22.0.400, and the README opens with a direct download and says what the Windows warning means.

Still open: an uninstall leaves an empty "synapse" shelf tab to remove by hand, Setup is still unsigned, on 22.0.429 the LOP knowledge checks are skipped and local render jobs need a 22.0.400 install, and 5.105.2's open items still apply. [What changed in 5.105.3](docs/releases/v5.105.3.md) has the detail and every limit.

**5.105.2 makes the view follow every build, and quitting Houdini no longer crashes while a SYNAPSE client is connected.**

A build that frames its new nodes now asks the Network Editor for a view of the pane's own shape, so a second build in a row moves the view too.

SYNAPSE stops its server when Houdini announces it is quitting. Closing Houdini's main window no longer crashes; that is the path that was tested.

Still open: a quit started by a script (`hou.exit()`) still crashes with a client connected, the node names a small local model invents are still refused, and 5.105.1's open items still apply. [What changed in 5.105.2](docs/releases/v5.105.2.md) has the detail and every limit.

**5.105.1 leaves your selection and your network view alone.**

A Solaris graph build selects and frames its new nodes only when you have not touched the network since SYNAPSE last looked; otherwise it leaves the selection, the current node and the view where you put them, and says why. The display flag moves only onto a new node downstream of the one you were displaying, or onto a new node when nothing was displayed.

Opened from the shelf, the panel gets its own split beside the Network Editor. An unsaved scene keeps its conversation for the Houdini launch, in that launch's own temp folder.

A local llama.cpp model that reports its `.gguf` file and your chosen name reads **Local**: no Allow prompt, and it works under Local only, the same rule as Ollama. The Spatial button left the footer; `/spatial` remains.

Still open: edits in the parameter pane are not seen, a build from outside the panel is not framed before the first panel task in a Houdini session, other builders still select or set the display flag, and project-rules approvals are lost on upgrade. [What changed in 5.105.1](docs/releases/v5.105.1.md) has the detail and every limit.

**5.105.0 adds light by role, makes a stored reason easier to find, and fits the panel to small local models.**

`synapse_light_by_role` builds a lighting rig for one subject in one undo step: set lights that skip the subject, hero lights that light only it, a fill dome and a Karma render tail. It stores the rule you gave, so a later "why" question can recall it.

Recall matches the words you use: a node name in a question is one term, and the model is told to look the reason up before it answers.

A local model with a window of 16,384 tokens or fewer gets a short list of 14 tools (11 at 8,192 or fewer), and every request is fitted to its window.

`synapse_add_explode_control` adds one control to an existing APEX rig.

Inspecting an APEX node reports its graph as nodes, wires and controls.

Still open: light by role builds one standard rig and refuses when a render tail already exists in the network; a slow local model can reach the 10-minute turn limit. [What changed in 5.105.0](docs/releases/v5.105.0.md) has the detail and every limit.

**5.104.2 takes project setup out of Connect,** the MCP handshake the panel sends with its first tool call (Doctor included). The first Connect after a 5.104.0 install once held Houdini's main thread in project setup until Windows closed Houdini. Why it never returned is still unknown.

Connect now runs no project setup and makes no Houdini call. Ending a session queues its record instead of writing it on the thread that ended it.

What you will notice: Connect no longer creates the scene's `claude/` notes. The first call that writes them creates them, such as `synapse_project_setup` or a memory write. `SYNAPSE_MCP_SESSION_END_RECORDS=0` turns session-end records off.

Still open: `synapse_project_setup` itself still runs on Houdini's main thread and cannot be stopped once it starts. [What changed in 5.104.2](docs/releases/v5.104.2.md) has the detail and every limit.

**5.104.1 fixes two faults found on the first seat installed with 5.104.0, and World Labs import now reads Atlas.**

Setup keeps the Moneta schema registered when the package keeps an earlier schema path beside it, and Claude Code authenticates to Houdini again once Setup has created the key.

World Labs' API now supports Atlas only: the World Labs dialog imports finished Atlas splat scenes and local `.spz` or `.ply` files, never starts a paid task, and no longer asks for a Marble world.

[What changed in 5.104.1](docs/releases/v5.104.1.md) has the detail and every limit.

**5.104.0: SYNAPSE listens on this machine only by default, with a key.**

The Houdini server binds 127.0.0.1 in local mode and refuses a wider bind without a key, and Setup creates `~/.synapse/auth.key` when no readable key exists.

5.104.0 also lands the first two waves of the 2026-11-20 repair program: 35 fixes across security, scene safety and truthful results.

[What changed in 5.104.0](docs/releases/v5.104.0.md) has the detail and every limit.

anthropic 2.x is still unsupported.

</details>

<details>
<summary><strong>Release history: 5.103.0 and 5.102.0</strong></summary>

**5.103.0** added a self-improvement memory plane under `harness/sim`, which nothing on the runtime path imports, and changed no product behaviour. [What changed in 5.103.0](docs/releases/v5.103.0.md).

**5.102.0.** No shipped code changes. Five files that reach you change, and only their text: two that Setup installs no longer name folders on this project's machines, and three in the source ZIP name a redaction token instead of the account.

The rest of the release is a test and the release audit, and neither reaches your seat.

**Paths from this project's machines, removed or redacted**

- **Source ZIP, three files.** Four paths into the release machine's account folder now name `Example`, the repository's redaction token, instead of the account: `docs/SYNAPSE_MULTI_PROVIDER_LEG1_PROBE_DATA.json` (2), `tools/_hy_parity_gui.json` (1) and `tools/_hy_verbs_sweep_22.0.400.json` (1).

- **Setup, the SideFX Labs corpus.** 409 entries in `rag/corpus/sidefxlabs_entries.json` name their source file from `SideFXLabs` onward, not from a staging folder.

- **Setup, a reference skill.** `rag/skills/houdini21-reference/solaris_compound_node_anatomy.md` keeps a transcript's title and drops its folder.

- **A test keeps them out.** [`tests/test_shipped_files_carry_no_owner_paths.py`](tests/test_shipped_files_carry_no_owner_paths.py) fails if any of the five files carries those paths again.

The release audit now reads the spelling these paths used, so a path into the account folder written with any run of slashes or backslashes stops a release when it is in the source ZIP or in a Setup file with one of the audit's 16 text suffixes. The audit that passed v5.101.0 and v5.101.1 could not see it.

Producer: `scripts/product_surface.py --diff v5.101.1 1194373d` reports no product change, and the [release notes](docs/releases/v5.102.0.md#what-changes) name the producer of every count.

The version bump in the release commit also rewrites the version string in shipped files.

5.102.0 keeps everything 5.101.1 changed, including the optional ceiling on the panel worker's tools, `SYNAPSE_WORKER_TOOL_ALLOWLIST`: [what it does and how to set it](docs/releases/v5.101.1.md#how-to-use-it). It also keeps everything 5.101.0 changed: the import error that quotes what went wrong, the Render QC timing measurement and the stricter release gates.

**What 5.102.0 does not change, and its limits**

- At least 77 paths from this project's machines remain in 17 files that only the source ZIP carries, including a scene path in `tools/_hy_parity_gui.json`. Setup does not install those files. The scan that counted them read only JSON, Markdown, text and log files, and two Python files that Setup installs name a local corpus folder in their comments.

- For the optional tool ceiling from 5.101.1:

  - A name that matches no tool is ignored without a warning.
  - A list in which no name is both real and permitted by the mode leaves the worker with no tools.
  - The list limits tool names, not what a listed tool can do: in the default mode, with `houdini_create_node` and `houdini_set_parm` listed, the worker can still make a wrangle or Python node and write its code.
  - The ceiling limits the panel's model worker only. Claude Code and other MCP clients do not pass through it; [read-only mode](docs/mcp/SETUP.md#read-only-mode) is the switch that limits them.
  - Read-only mode also limits the panel's own worker while its calls go through `/mcp`, and it always lets the stop controls through.

- No artist sees a finding from the timing harness or from Render QC.

- **anthropic 2.x is still unsupported.** The pin stays `anthropic>=1.0.0,<2`, and under 2.x the model-access guard still refuses every model call ([the migration ticket](docs/tickets/ANTHROPIC_SDK_2X_MIGRATION.md)).

- Setup remains unsigned.

- Durable worker receipts are not in this release. That lane waits on its own review.

- The import error from 5.101.0 still has rare failures of its own:

  - A stub `anthropic` or `pydantic` module without an import spec, or an import finder that raises, replaces the diagnostic with its own error.
  - A local file named `anthropic.py` that shadows the package makes the message blame a dependency.

  Nothing in SYNAPSE causes these today. They are not fixed in 5.102.0, and no release is named for them.

- Doctor behaviour from 5.100.0 is unchanged. Its limits are in [5.100.0's notes](docs/releases/v5.100.0.md#limits).

The full list is in the release notes' [Limits](docs/releases/v5.102.0.md#limits) section.

</details>

<details>
<summary><strong>For developers: architecture, checks and memory</strong></summary>

**141 tools, two paths.** The registry count comes from [`TOOL_DEFS`](python/synapse/mcp/_tool_registry.py), checked by [tool-count tests](tests/test_phase0c_doc1_toolcount.py).

Panel requests prefer HTTP `/mcp`; its ordinary mutations use the execution bridge. Reads, farm controls and Doctor route separately.

The configured stdio client forwards Houdini calls over WebSocket `/synapse` to direct handlers. Those paths have different policy and evidence boundaries.

Setting `SYNAPSE_MCP_READ_ONLY=1` limits every `/mcp` and WebSocket caller, the panel included, to read-only tools; stop controls always pass ([read-only mode](docs/mcp/SETUP.md#read-only-mode)).

[Execution diagrams and limits](docs/architecture/overview.md#execution-paths) · [External MCP setup](docs/mcp/SETUP.md) · [Source development and tests](docs/getting-started/installation.md#for-contributors)

**Developer harnesses, not installed by Setup:**

- a scorecard (`harness/scorecard/`) that scores a tree on recall, tool use, latency and build time;
- a substrate loop (`harness/substrate_loop/`) in which a local model proposes changes and keeps only strict gains on a branch. **The loop is not cleared for unattended runs**, and nothing in SYNAPSE starts it.

Run their tests by path; the default suite does not.

### What CI runs

CI runs the suite in six pytest invocations:

- `tests/`
- `harness/jev/tests`
- `harness/harness2/tests`
- `harness/attest/tests`
- `harness/notes/release-v5.97.7/tests`
- `harness/probes/tests`

The first four are also in `testpaths` in [`pyproject.toml`](pyproject.toml), so a bare `pytest` run collects them.

CI also runs one targeted re-check of the Moneta-backed memory tests. See [the workflow](.github/workflows/ci.yml).

**CI never runs the Houdini-dependent tests.** No Houdini runtime exists on a CI runner, so tests that need one are deselected there and never execute. Those tests are measured by hand on a maintainer's machine, not by CI.

CI runs stock Python 3.11 and 3.14 on Linux, macOS and Windows. CI on `f50d9515` passed six of six jobs, with between 12,663 and 12,673 tests under `tests/` passed and 0 failed on each job ([Actions run 43615813442](https://github.com/JosephOIbrahim/Synapse/actions/runs/43615813442)).

For 5.100.0, the stock suite on the release host was 12,906 passed, 506 skipped, 11 xfailed and 0 failed. Run locally with CI's marker expression (`-m "not needs_houdini"`, `--collect-only`), 13,219 of the 13,405 tests under `tests/` were collected and 186 deselected. Both figures were measured on `00629530` ([5.100.0's evidence](docs/releases/v5.100.0.md#tests)), and neither is a CI-runner count.

The suites that need Houdini were not green on the 5.100.0 release host.

Under hython 22.0.400 the 5.100.0 release tree (`00629530`) gave 116 failed and 4 errors, 120 failing nodes, and master `26861cf9` gave the same 120 on the same host; 1 failed on the release tree without also failing on `26861cf9` ([5.100.0's evidence](docs/releases/v5.100.0.md#tests)).

The seat runs do not exercise Moneta, and those counts move between runs. They were not re-measured for 5.101.0, 5.101.1 or 5.102.0, so this page carries no seat-suite figure for any of them.

The Moneta step, which runs only when the deploy key is configured, shows that Moneta imports; it does not show that the Rust extension runs.

Native Houdini behavior and Windows installer qualification are separate checks. See each [release's evidence](docs/releases/v5.105.9.md) before relying on it.

### How SYNAPSE remembers

Configured memory and scene/project notes supply recalled context. Recall is advice; it does not authorize a scene action.

A scene's notes come back through `synapse_project_setup`. Search and recall read saved decisions, and they do not cover those notes. The panel asks for the notes first when you ask what it remembers about a scene.

Explicit memory writes, decisions and error rows are recorded. Automatic session and action rows are off unless `SYNAPSE_AUTO_MEMORY=1`.

A returned record ID alone does not prove that it will survive a restart; [storage and recall limits](docs/architecture/overview.md#project-and-scene-memory) explain the separate writes.

Moneta's USD mirror is an inspection view, not the storage owner. Missing services and unknown outcomes remain visible. A memory store that cannot be read is reported as a failure, not as an empty answer.

Native policy depends on the installation route. The [source package](packages/synapse.json) retains OFF. Windows Setup can enable a fresh Windows x64 / H22.0.508 / Python 3.13.17 setup only after pinned-artifact and actual execution checks. On 22.0.429 it stays off.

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

Explicit OFF and existing default-OFF choices stay OFF. Existing ON needs the same host, artifact and execution qualification. Memory status reports the module as `loaded`, `blocked` or `not_loaded`; a flag alone proves no execution. [Measured limits](docs/releases/v5.97.7.md#tests).

A native panic is caught in four places. If the Moneta store panics while it is built, SYNAPSE logs it, records the fallback and serves the JSONL store. A panic inside `synapse_sleep_pass` returns `ran=False`.

Since 5.97.4, a panic that reaches the command dispatcher gets a failed reply under its request id, and with `SYNAPSE_AUTO_MEMORY=1` a panic in an automatic session row is logged and that row is skipped.

The connection handlers themselves still catch `Exception` only.

**`synapse_sleep_pass` is refused unless `SYNAPSE_ALLOW_SLEEP_PASS=1` is set.** It prunes memory, and a request cannot opt in. It only prunes when the active store is Moneta-backed; under the default JSONL store it does nothing.

Over the WebSocket connection the sleep pass opens no undo group, so it cannot take back your last edit. On the in-Houdini HTTP `/mcp` route and the panel's tool route, an opted-in pass still runs inside the bridge's undo group. A pass that fails after pruning is still audited.

A second, separate prune can run inside ordinary writes, and only when `SYNAPSE_AUTO_CONSOLIDATE` is set; it is independent of the sleep pass.

Attention durability has a bounded contract. Moneta 1.3.0 implements preservation of undrained attention in attached keyed snapshots; its degraded/keyless and unattached save paths have separate limits. The local reopen probes do not establish every attention/save/switch/quit path. See [current storage limits](docs/releases/v5.97.7.md#limits).

[Storage and recall diagram](docs/architecture/overview.md#project-and-scene-memory) · [Optional memory LOOP](docs/architecture/overview.md#memory-loop) · [Saved suggestions](docs/development/rsi_stage0.md)

</details>

## License

[MIT](LICENSE).

Moneta 1.3.0 is bundled under the MIT License by its copyright holder's written grant of 2026-10-19. Its pinned upstream metadata still declares "Proprietary"; the bundle includes the grant notice and full MIT text.

Third-party packages retain their own licenses. The installer's `DEPENDENCIES.txt` lists the included components and license-text locations.

The SideFX PDF, MPM masterclass transcripts and rewritten guides are excluded from this release.

Patent applications are pending on the USD cognitive-state substrate, digital injection, and predictive lighting. See [PATENTS](PATENTS).
