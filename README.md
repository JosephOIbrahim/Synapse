<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/synapse-wordmark-dark.svg">
    <img src="assets/synapse-wordmark.svg" alt="SYNAPSE" width="470">
  </picture>
</p>

> The true measure of SYNAPSE is how much creative intent survives the thousand decisions between an artist’s first idea and the final published frame.

# An AI assistant that runs inside Houdini 22.

Describe a task in plain words. SYNAPSE builds real nodes that you can inspect and edit.

<br>

<a href="https://github.com/JosephOIbrahim/Synapse/releases/download/v5.117.0/SYNAPSE-5.117.0-Setup.exe"><img src="assets/readme/download-windows.svg" alt="Download for Windows" height="64"></a>

<sub>v5.117.0 · Houdini 22.0.508 and 22.0.429 · Python 3.13 runtime<br>tags: v5.117.0 is Latest</sub>

<br>

<a href="assets/synapse-explainer.mp4"><img src="assets/synapse-explainer.gif" alt="A 21-second explainer in five steps: install, open, connect, ask, edit" width="100%"></a>

<sub>The whole idea in 21 seconds.</sub>

<br>

> [!WARNING]
> **SYNAPSE acts without asking first.** Start in a scratch scene.
>
> **Setup is unsigned.** [Check the file](#01-install) before you run it.

<br>

| Go to | When you want to |
|:---|:---|
| **[01 Install](#01-install)** | Get from download to a first build |
| **[02 What it does](#02-what-it-does)** | See what you can ask for |
| **[03 Controls](#03-controls)** | Find a button, or stop a turn |
| **[04 When you get stuck](#04-when-you-get-stuck)** | Fix something that isn't working |
| **[05 Reference](#05-reference)** | Read the limits, releases and developer pages |

<img src="assets/readme/section-1.svg" alt="Section 1 of 5" width="100%" height="80">

## 01 Install

**1. Download and check**

Get [Setup](https://github.com/JosephOIbrahim/Synapse/releases/download/v5.117.0/SYNAPSE-5.117.0-Setup.exe). In the folder you saved it to, open PowerShell and run:

```powershell
Get-FileHash -LiteralPath ".\SYNAPSE-5.117.0-Setup.exe"
```

If your browser saved it under another name, such as `SYNAPSE-5.117.0-Setup (1).exe`, use that name.

Compare the result with the release's [SHA-256 checksum](https://github.com/JosephOIbrahim/Synapse/releases/download/v5.117.0/SHA256SUMS.txt). Stop if they don't match.

<br>

**2. Install**

Save your scene, close Houdini, then run Setup.

The [Windows guide](docs/getting-started/installation.md#windows-installer) covers what Setup installs, existing setups and going back a version.

<br>

**3. Pick a model**

Open Houdini. The Synapse panel opens beside the Network Editor.

Open **Connect models** and choose a model. Add its key if it needs one. Using Ollama? Start its service first.

Select **Build and edit networks**, then **Check connection**, then **Use this model**.

<br>

**4. Ask for something small**

In a scratch scene, type:

```text
make a box
```

<br>

<details>
<summary><strong>Install from source, or check the tag</strong></summary>

<br>

Follow [source installation](docs/getting-started/installation.md#source-installation). The annotated tag is the release's source.

```shell
git clone https://github.com/JosephOIbrahim/Synapse
cd Synapse
git checkout v5.117.0
```

To see which commit the tag points at:

```shell
git rev-parse 'v5.117.0^{commit}'
```

</details>

<details>
<summary><strong>What Setup puts on your machine</strong></summary>

<br>

**The panel.** Setup includes the panel as of v5.117.0, including `/spatial`, the Render footer row and the scene-reading Scatter recipe.

**A key.** In the default local mode SYNAPSE listens on this machine only.

- If `~/.synapse/auth.key` holds no readable key line, Setup writes one.
- A file that holds a readable key line is left alone. Any other `auth.key` is replaced.
- A source install creates no key. Put one line of random text in `~/.synapse/auth.key` to turn authentication on.
- Restart Claude Code and any other MCP client after installing so they read it.

**Published, installed and running can differ.** This page does not update your install or an open Houdini session. Install the new version, then restart Houdini to load it.

</details>

<img src="assets/readme/section-2.svg" alt="Section 2 of 5" width="100%" height="80">

## 02 What it does

### 02.1 Build in plain words

**You ask, SYNAPSE builds, and the result stays yours to edit.**

```mermaid
flowchart TD
    accTitle: From a prompt to an inspected result
    accDescr: You type a line. SYNAPSE reads it first. A request it knows, such as a scene report, it does itself, and asks you first when it is unsure or risky. Anything else goes to the model, and SYNAPSE checks each tool the model picks, and whether a plain request named another node. A permitted tool builds nodes in your scene. A refused tool does not run, and you see the reason. SYNAPSE then reads the scene back and adds a line where a reply and the scene differ. You check and edit the result in Houdini.
    U["You type"] --> R["SYNAPSE<br/>reads it"]
    R -->|"a request it knows"| T["Done in<br/>your scene"]
    R -->|"unsure or risky"| Q["Asks you<br/>first"]
    Q -->|"your yes"| T
    R -->|"anything else"| M["Model picks<br/>a tool"]
    M --> P["SYNAPSE<br/>checks tool<br/>and node"]
    P -->|"allowed"| T
    P -->|"refused"| X["Reason<br/>shown"]
    T --> C["SYNAPSE reads<br/>the scene back"]
    C --> I["You check<br/>and edit"]
    classDef default fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef synapse fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A
    class R,P,Q,T,X,C synapse
    linkStyle default stroke:#808080,stroke-width:2px
```

<sub>Orange is SYNAPSE. Gray is you and your model.</sub>

<br>

**Three lines to try**

| Type | What happens |
|:---|:---|
| `scene report` | A written list of what is in the scene and what is broken |
| `put these in a subnet called legs` | Your selected nodes move into one, in one undo step |
| `cache the sim` | It shows the frames and the folder, then waits for your yes |

You can also ask about the open scene: `where does Cd come from on OUT`, `why did nothing change on key`, or `what does rock drive`. SYNAPSE reads it with no model, shows each step on a card, and asks before anything cooks.

Before a shot goes on, type `check this shot`. To see what SYNAPSE set on a node, select it and type `who touched this`.

<br>

<details>
<summary><strong>What it can't do, and what Undo covers</strong></summary>

<br>

**What the panel's model can do**

It can inspect the scene, create nodes and materials, set parameters and connect wires. It can delete only nodes created by the same request.

<br>

**What it refuses**

- It refuses direct Python and VEX execution, Python nodes and Python code parameters. Supported VEX wrangles and their snippet parameters remain available.
- It refuses explicit TOP cooks (`tops_cook_node`), wedges (`houdini_wedge`) and HDA creation (`houdini_hda_create`).
- It refuses renders, exports, memory pruning and unknown tools. A render you type yourself still runs, after two yeses.

Other connected clients can have broader access. Only connect clients you trust.

<br>

**Light exposure**

The model can set a light's Exposure when your message states the value. For a step, such as "bring the key down a stop", the panel names the light, today's value and the new one, and your "yes" sets it. Where it can't work out the new one, it asks you for it.

<br>

**Undo**

- **SYNAPSE Revert is unavailable.** The panel shows “Houdini Undo only” after confirmed changes.
- Type `undo that` and SYNAPSE takes back all it did for your last request, tidying included, and says what it took back. It does so only when those steps are the newest in Houdini's undo list. If an edit of yours came after or in between, nothing is changed and it names that edit.
- Ctrl+Z takes back one step at a time. A request can leave several.
- The Undo and Redo tools refuse requests, including inside a batch. The model and outside programs can't undo.
- Undo covers recorded steps. It does not reverse a whole conversation, or files written to disk.
- One Undo group can include several edits.
- Check the scene and Houdini's next Undo step first. Different edits can share a label, and Ctrl+Z can undo a later edit of yours. If you cannot identify the step, leave history alone.

<br>

**After a failed or unconfirmed edit**

A failed build can leave partial nodes. Inspect the scene before you take another action.

After an unconfirmed edit, the panel hides the change count and history note for that turn. The summary can still list confirmed changes.

<br>

<sub>Five builders in `_WORKER_BUILDER_ALLOWLIST` cover two Solaris graph tools, camera trails, lights by role and the explode control. The worker still checks requests for Python nodes and code parameters. Some builders generate their own node code. [Tool policy and execution boundaries](docs/architecture/overview.md#permission-and-undo-boundaries).</sub>

</details>

<br>

### Eight more workflows

Each one has a short page with a diagram, something to try, and its limits.

| Workflow | What you get |
|:---|:---|
| **[Solaris wiring](docs/workflows.md#022-safer-solaris-wiring)** | A graph whose final wires were read back |
| **[Verified recipes](docs/workflows.md#023-build-from-a-verified-recipe)** | A checked build, or UNKNOWN and no change |
| **[Identify](docs/workflows.md#024-see-what-nodes-do)** | A note beside each node, with no model |
| **[Hands-off render](docs/workflows.md#025-hands-off-render)** | A render that is scored and retried, from another client |
| **[Light by role](docs/workflows.md#026-light-a-subject-by-role)** | A linked rig, and your rule kept as a decision if you stated one |
| **[Small local models](docs/workflows.md#027-small-local-models)** | Shorter requests that fit a small model |
| **[Parameters by name](docs/workflows.md#028-set-parameters-by-name)** | Near-miss names that find the real one |
| **[Inside assets](docs/workflows.md#029-build-inside-assets-touch-only-what-it-made)** | Edits inside an asset, with your locked nodes left locked |

<br>

### Models and clients

**Models:** Claude, Gemini, NVIDIA Nemotron, Ollama and custom OpenAI-compatible endpoints. Tool support varies.

**Clients:** you can also use SYNAPSE's tools [from Claude Code](docs/mcp/SETUP.md#claude-code). It asks before each tool call unless you allow that tool.

<img src="assets/readme/section-3.svg" alt="Section 3 of 5" width="100%" height="80">

## 03 Controls

| I want to… | Use |
|:---|:---|
| Change the model | The model name at the top |
| Keep requests on this computer | **Local only**, in the lightning menu |
| See what nodes do | Select them, then **Identify** |
| Lay out nodes | Select them, then **Flow** |
| Do any of this by typing | Type it, such as "local only on". [What it understands](docs/releases/v5.107.0.md#ask-for-it-on-by-default) |
| Compare the viewport after each change | **Sight**, in the prompt box. Off at first |
| Learn what a button does | Press and hold it. Stop is the exception: it always acts |
| Check a connection | **Connect**, then **Doctor** |

Local only is a SYNAPSE request rule, not a firewall.

**[See every control](docs/controls.md)**

<br>

### Three ways to stop

| Control | What it stops | What it can miss |
|:---|:---|:---|
| **Stop** | The panel's current turn | A cook or render already running |
| **Cancel cook**, in the lightning menu | One known cooking node | A node SYNAPSE can't identify |
| **Emergency halt**, in the lightning menu | Cooking TOP networks under `/tasks`, `/obj`, `/stage` and `/out` | Background renders, which it only reports |

A turn also [stops itself](docs/controls.md#when-a-turn-stops) at a time, round or token limit.

<img src="assets/readme/section-4.svg" alt="Section 4 of 5" width="100%" height="80">

## 04 When you get stuck

| What you see | Try this first |
|:---|:---|
| **No Synapse pane** | Open the Synapse shelf tab, or New Pane Tab, then Synapse |
| **No Ollama models** | Start Ollama, then **Check connection** in Connect models |
| **A build running away** | [Cancel cook or Emergency halt](#three-ways-to-stop), then inspect the scene |

**[See every fix](docs/controls.md#when-you-get-stuck)** · **[Walk through a first session](docs/getting-started/quickstart.md)** · **[Report a bug](https://github.com/JosephOIbrahim/Synapse/issues/new/choose)**

<img src="assets/readme/section-5.svg" alt="Section 5 of 5" width="100%" height="80">

## 05 Reference

### New in 5.117.0

**An approved setting comes back.** `put the key back to the approved exposure` shows the value now and the one you decided. One yes writes exactly that one.

**Everything SYNAPSE did can go.** `undo everything you did since I opened the scene` lists it, and one yes takes it back. Your own work stays.

**A camera and a light land where you meant them.** SYNAPSE measures where the subject is, so the camera looks at it. With a local model it isn't always right, so look at the shot.

**A render can run overnight.** `render this overnight, stop after 6 hours` keeps and checks each finished frame. Windows with Houdini 22.0.508 only, up to 120 frames, 2048 pixels a side and 128 samples.

**SYNAPSE doesn't hear every wording.** In three tests it understood 25, 7 and 21 of 30 ways to ask for an approved setting. Look at the line that says what changed before you rely on it. [All limits](docs/releases/v5.117.0.md#limits).

[What's new](docs/releases/v5.117.0.md) · [Earlier releases](docs/whats-new.md)

<br>

### Look something up

| Page | What it holds |
|:---|:---|
| **[Current limits](docs/status.md)** | What works, what was tested and what wasn't |
| **[Latest release notes](docs/releases/v5.117.0.md)** | Every change and limit in this version |
| **[Versions and tags](TAGS.md)** | Which build is which |
| **[SideFX help library](docs/studio/SIDEFX_LIBRARY.md)** | Connect Houdini's own help |
| **[Project memory](docs/architecture/overview.md#project-and-scene-memory)** | What SYNAPSE remembers, and what it doesn't |
| **[JEV setup](docs/getting-started/jev-setup.md)** | The optional TypeSafe key |
| **[Recorded demonstration](https://vimeo.com/1225720538)** | A longer look, on Vimeo |

<br>

### For developers

**141 tools, two paths.** The count comes from [`TOOL_DEFS`](python/synapse/mcp/_tool_registry.py). Panel requests prefer HTTP `/mcp`. The stdio client goes over WebSocket `/synapse`. The two have different policy and evidence boundaries.

CI never runs the tests that need Houdini. Read each [release's evidence](docs/releases/v5.117.0.md) before relying on it.

[Architecture, checks and memory](docs/developers.md) · [MCP setup](docs/mcp/SETUP.md) · [Contributing](CONTRIBUTING.md) · [CI runs](https://github.com/JosephOIbrahim/Synapse/actions/workflows/ci.yml)

<br>

### License

[Apache 2.0](LICENSE). Patent applications are pending on the USD cognitive-state substrate, digital injection, and predictive lighting. Section 3 of the license is the patent license you get with this code. See [PATENTS](PATENTS) and the [notice](NOTICE).

<details>
<summary><strong>Bundled and third-party licenses</strong></summary>

<br>

Moneta 1.3.0 is bundled under the MIT License by its copyright holder's written grant of 2026-10-19. Its pinned upstream metadata still declares "Proprietary"; the bundle includes the grant notice and full MIT text.

Third-party parts keep their own licenses, listed in [third-party notices](THIRD_PARTY_NOTICES.md). The installer's `DEPENDENCIES.txt` lists the included components and license-text locations.

The SideFX PDF, MPM masterclass transcripts and rewritten guides are excluded from this release.

</details>
