# What's new, release by release

[Back to the README](../README.md) · [Versions and tags](../TAGS.md) · [Changelog](../CHANGELOG.md)

Newest first. Each block is the short version. The linked note has the detail and every limit.

## 5.118.0

**Your work stays.** You can take back what SYNAPSE did after you kept working, and your camera stays where you put it unless you ask for a move.

- **Undo everything:** nodes, wires and flags go back as well as settings. What you changed or use stays, and the list before your yes names it.
- **The camera:** it is held when your line is about something else. When the line leaves it open, the reply names the move and how to have it back.
- **Left is left:** `move shot_cam 2 units to the left` is checked against how the camera looks before anything is written.
- **Decisions:** your model reads which setting you confirmed, and no longer only your sentence.

**Limits.** SYNAPSE can miss a use of its node in Python, VEX or behind a wildcard, so read the list before you say yes. Nodes that it deleted don't come back. A local model can still make up a decision, so compare its answer with your list.

[Full notes and limits](releases/v5.118.0.md).

## 5.117.0

**The way back.** You can have an approved setting back, and you can take back everything SYNAPSE did. Both show what will change first and wait for your yes.

- **Approved settings:** `put the key back to the approved exposure` writes exactly the value you decided, also after the scene was saved and opened again.
- **Undo everything:** `undo everything you did since I opened the scene` lists the requests and steps. Your own work stays. `no, the other one` takes the last change back at once, without asking, and hands your request to the model for the thing you meant.
- **Camera and light:** SYNAPSE measures where the subject is and frames it. A sun is a distant light, and a sky is a dome light.
- **Overnight:** `render this overnight, stop after 6 hours, at most 80 gb` keeps and checks each finished frame. Windows with Houdini 22.0.508 only, up to 120 frames, 2048 pixels a side and 128 samples.

**Limits.** SYNAPSE doesn't hear every wording for an approved setting: 25, 7 and 21 of 30 in three tests. Opening or merging a scene empties Houdini's undo list. Files on disk aren't undone.

[Full notes and limits](releases/v5.117.0.md).

## 5.116.0

**Two Houdinis, one memory.** Two Houdinis on one shot folder both keep what they save. In a test, 5.115.0 lost 260 of 276 notes that way, and this version none of 142. Decisions that one lost to the other before come back.

- **Does this replace …?** When a new decision may end an older one, SYNAPSE asks.
- **Which setting?** `the key stays at 5.5` names no setting. If the key isn't at 5.5 now, SYNAPSE asks whether you mean its exposure or its intensity, and guards that one.

**Limits.** Your model doesn't get every decision along with a line, and for "the approved level" it can set the wrong setting. Give the setting and the number.

[Full notes and limits](releases/v5.116.0.md).

## 5.115.0

**Ask the scene.** SYNAPSE reads it and answers, with no model, and the answer changes nothing in the scene.

- **Where, why and what for:** `where does Cd come from on OUT`, `why did nothing change on key`, `what does rock drive`. It follows a value through nested networks and shows each step. Where it can't tell, it says so.
- **The shot:** `check this shot` lists what will bite in the render, such as a missing file or a camera that sees nothing. `mark this look`, then `what changed since the mark`, lists what differs.
- **Who touched this:** `who touched this` says what SYNAPSE set on a node, when, and whether it changed since. `/take-back` puts those settings back, after a yes.

**Take it back.** `undo that` takes back all SYNAPSE did for your last request, and typed again, the one before. If an edit of yours came after it, nothing changes and it names that edit.

**Decisions.** `the key exposure stays at 5.5` is saved as you type it, and SYNAPSE asks before it goes against it. Name the setting: without it, the decision may be only a note, and the card says so. `what have we decided so far?` lists them all.

**Setups that need no model.**

- **Fur on your mesh, and a groom check:** `add fur to this`, then `check this fur`.
- **Modeling, and a mesh check:** `make a glass`, bottle or bowl, `cut and bevel these`, and `check this mesh`.
- **Vellum cloth:** `make a cloth sim`, or `make this a cloth` on your own mesh.
- **Smoke and fire:** `make this smoke` or `set this on fire`.
- **One plain light:** `add a rim light`, aimed and wired in.

**Saving and counting.** `save the scene` saves the open file, and asks before it writes over another. `how many points are left in the end?` is counted in the finished scene.

**The panel.** The offers, the buttons, Attach and Send are all in the prompt box. Commands is in the order of the work. The last reply that changed the scene has its nodes as links, and "Undo that".

**Repaired.** A fresh cache of a Pyro, Vellum, FLIP, RBD Bullet or Whitewater simulation is no longer called out of date. SYNAPSE no longer writes the words of a request into the scene's yellow notes. 5.111.0 has both faults.

**Limits.** With a local model, many requests still go wrong. The answers about the scene can be wrong, or say they can't tell. Fur suits short fur, and shows one hair in ten, in renders too, until you set Preview Fraction to 1. The cut is tested on one curved body only. The mesh check reads up to 200,000 faces, can’t tell a missing face from a small hole that is meant, and can miss a point that was moved a little. The cloth, the smoke and the fire are starting points. Don't work on one scene in two Houdinis at once: one can overwrite what the other saved.

[Full notes and limits](releases/v5.115.0.md).

## 5.111.0

**No dead ends.** What the panel offers does its job, or it isn't there.

- **Commands:** 22 rows with nothing working behind them are hidden. You can still type those requests.
- **New conversation:** in More. "Restore last session" brings the one before back.
- **Renders by typing:** "Start rendering?" comes up only in the chat and scene that asked, and names the scene file. "Render this" always prepares the scene as it was last saved.
- **The Render window:** it follows the scene you open. In 5.110.0 and earlier it could keep the scene before, and render that one.
- **The keyboard:** Shift+Tab leaves the prompt, and the active footer button has a clear outline.
- **TOP networks:** they work wherever they sit. Pause, resume, the frame range tool and the multi-shot tool are taken out, because they didn't work in Houdini 22.
- **A narrow panel:** Send, Connect models and a row of footer buttons stay whole.

**Limits.** With a local model, most requests still go wrong. Each "render this" leaves a prepared render behind. SYNAPSE keeps one earlier conversation for each scene.

[Full notes and limits](releases/v5.111.0.md).

## 5.110.0

**SYNAPSE checks the node, the network and the cache.** Only Sight has to be turned on.

- **The node you named:** in a plain request about one node, an edit to another node of the same type is stopped. The panel says which node you named. If nothing on it changed, a "Check:" line says so.
- **The network:** ask "how is the network coming along?". SYNAPSE names nodes that aren't wired in, the first error or warning, and a new count of objects, lights and cameras.
- **Simulation caches:** ask "is the cache up to date?". It checks each File Cache node and says what changed since. After your yes, "stop the cache" acts at once.
- **Sight:** one button turns the viewport comparison on or off. With it on, SYNAPSE also says when the picture is all black, very dark or largely pure white.
- **The footer:** the buttons are in a new order, with Sight and Render first.

**Limits.** Casual wording can still get an edit to the wrong node through. Only caches that SYNAPSE wrote with 5.110.0 or later can be checked. A scene saved after a cache carries a record with full file paths and environment values. A local model can still say a scene has no lights when it has.

[Full notes and limits](releases/v5.110.0.md).

## 5.109.0

**SYNAPSE says what a reply left out, and what your shot holds.** There is nothing to turn on.

- **Values that weren't set:** if you type an exact setting and the scene doesn't have it, a "Check:" line says so. Every failed step is named too.
- **The shot:** after a change in Solaris, the receipt says which objects have a material, what the camera sees, where the lights point and what is only a stand-in.
- **Materials:** one request can fill in a Material Library's list and wire inputs by name.
- **Flow:** fewer crossed wires, and Houdini's smooth wires in the whole network. Type `straight wires` to go back.
- **Chats:** a reopened chat keeps its "Check:" lines, stops and errors. A held change says it waits for you.
- **Typed requests:** a setup's card names every value it couldn't use. "Light this" asks which one.
- **Two Houdinis:** they take turns saving a scene's chat and memory, so one no longer writes over the other.

**Limits.** Values are compared only when every word of the request is plain, so no line is not proof. In a set of 71 false replies, 20 still got no line. Both Houdinis need 5.109.0 to take turns.

[Full notes and limits](releases/v5.109.0.md).

## 5.108.0

**"Done" is held back until something was done.** The Solaris setups and the tidy step are now on from the first start.

- **Replies:** a sentence that claims a change is checked before you see it. If nothing was edited, the model is asked again. If it says so again, or an edit had already run, SYNAPSE writes what did happen.
- **Lines under a reply:** SYNAPSE says when a warning was left out, when new nodes are not on display, when nobody looked at the picture, and which brightness it chose.
- **"What's broken?":** on a small local model, SYNAPSE reads the scene first, then the model answers.
- **Builds:** new geometry goes on display. A locked Karma size opens when you ask for a size. A refused graph names the entry that is wrong. A new material library is empty, and a material has the name you gave.
- **Setups and tidy:** on from the start, with nothing to edit. `SYNAPSE_SCENE_RECIPES=0` turns the setups off.
- **Saved decisions:** they hold after a node is renamed, and against a new wire.
- **Simulations:** "make a sand pile" or "make a soft-body drop" builds a small one. Nothing is written until you say "cache the sim" and confirm.
- **Memory:** a save that Windows refuses is tried again. A decision that is not on disk yet says so.
- **Also:** each saved reply keeps the name of the model that wrote it, and a scene read no longer adds a step to Undo.

**Limits.** With one local model, 25 of 30 requests changed the scene after earlier chat, and 28 of 30 in a new one. No reply claimed a change that wasn't made, in one run of 60. Wrong words can stay above a "Check:" line, and a reopened chat doesn't show those lines.

[Full notes and limits](releases/v5.108.0.md).

## 5.107.0

**A typed line does what a button does, and scene reads reach every level.** The Solaris setups and the picture check are off until you turn them on.

- **Typed requests:** "scene report", "cache the sim", "fix the shader". Code reads the line, not the model. "Add a camera" and the other setups need the switch. A clear request runs at once, an unsure one gets one question, and anything risky needs a plain yes.
- **Any depth:** networks inside networks are read. An open material shows its wiring and the faults Houdini does not flag. Ask, and SYNAPSE fixes two kinds of them.
- **Subnets:** move nodes you already have into a subnet, in one undo step.
- **Saved decisions:** a model's change that goes against one is held until you say yes.
- **Also:** a written scene report, simulation caches by request, a scatter setup, and better answers to "why did we do that".

**Limits.** The last unread test understood 85 of 120 requests, short of our target of 102. The open-window check was short: one Houdini build, one local model. A local model can say it made a change when it did not, so read the "Check:" line under its reply. Houdini itself can lock up if you make a wedge and delete the network within a second of a background cache ending.

[Full notes and limits](releases/v5.107.0.md).

## 5.106.0

**The panel fills its pane, and SYNAPSE can build five Solaris setups from a list.** The list is off until you set `SYNAPSE_SCENE_RECIPES=1`.

- **Setups:** pick a light rig, camera, Karma settings, material or SOP import and fill in its fields. No model request is made. SYNAPSE builds it as one undo step, reads the scene, and says what it made and what is still open.
- **Receipts:** with the same switch, a chat request that changes the scene ends with a list of what changed.
- **Replies:** a reply about your scene that nothing had read gets a "Not checked" line. So does a reply whose check failed.
- **Karma shots:** a portrait shot keeps the height you asked for on 22.0.508.
- **Panel:** full width, margins that follow Houdini's UI size, one background, and a reply that stays readable in a short pane.

**Limits.** No test has rendered from the Karma setup. A receipt can be partial in a large scene, and says so. The "Not checked" line goes by the wording, so it can miss a claim or mark a correct one.

[Full notes and limits](releases/v5.106.0.md).

## 5.105.9

**5.105.9 is tested on Houdini 22.0.508 and 22.0.429. Houdini 22.0.400 is retired.** If you work in 22.0.400, stay on 5.105.8.

- **Replies:** a search that matches nothing no longer reads as an empty scene. A "Done" with no call behind it gets a warning line, with the gaps named below. So does "I rendered it" with no render.
- **Builds:** one refused Exposure edit no longer stops the rest.
- **Your layout:** adding a node no longer moves yours. New nodes run top to bottom, or left to right if you choose it. Flow lays out the nodes you select. Material and Copernicus nodes no longer land on each other.
- **Panel:** press and hold a button to read what it does. One column, a shorter receipt, a new welcome logo.
- **Render Farm:** it now refuses a scene it cannot load in full.
- **Firefly check, optional:** after a render from the chat, a line gives the number of possible fireflies. It does not run straight after an install. It needs a Python of its own with OpenCV, a setting that points to it, and the panel's unrestricted tool mode, because the default mode refuses renders.

**Check older Render Farm frames.** In earlier versions a local job could drop KineFX or APEX nodes and still report the frame as complete. If your scene uses either, look at those frames again.

**Limits.** The Render Farm, the Copernicus lookdev template and native Moneta work on 22.0.508 only. Inserting nodes into a Solaris chain still moves the nodes below them. The "Done" check does not compare the node or the value, and it misses a reply that says the value was already set. Houdini can freeze for a few seconds while a render from the chat runs.

<sub>Producers: `TESTED_BUILDS` in `installer/synapse_setup/discovery.py`; `QUALIFIED_BUILD` in `python/synapse/farm/package.py` and `python/synapse/server/solaris_lookdev.py`; `supported_hosts` in `installer/native_artifact.json`; `python/synapse/panel/claim_check.py`; `python/synapse/server/node_placement.py`; `python/synapse/host/retina_worker.py` and `retina/`. The freeze: 5 to 7 seconds in an open 22.0.508 window, in the [5.105.9 note](releases/v5.105.9.md).</sub>

## 5.105.8

Lost edit replies stay unconfirmed, even if a later read finds the requested value. The panel stops recognized repeats of an unconfirmed Solaris translation. The panel lets the model set a light's Exposure when your message states the value, and holds a step or a change with no value. Setup removes the previous managed native import path during migration. Read the [input restrictions and limits](releases/v5.105.8.md#limits) before using tools.

## 5.105.7

**5.105.7 is faster on a small local model, and the panel's model touches only what it made.** On the same 36 requests it was about 2.2x faster than 5.105.6 (median 30 s against 67 s, one run). It did not cut false "done" claims: 27 of 36 requests against 26.

- **Small local models:** an append-only history, a small system prompt, a 16-tool list, and a compact lookup. See [02.7](workflows.md#027-small-local-models).
- **Any model:** a turn that has tried a write and then gets nowhere stops with a note.
- **Your nodes:** it can delete nodes, and unlock a locked asset to build inside it, only when the same request made them. See [02.9](workflows.md#029-build-inside-assets-touch-only-what-it-made).
- **Handed to you:** the panel's model no longer runs cooks, wedges, asset installs and edits, renders, farm jobs, file writes or Python nodes. It says so and offers what it can do instead.
- **Local only:** turning it on forgets the keys the panel holds for services off this machine, including the TypeSafe session key. The few copies left in memory elsewhere are refused before any request.
- **After each turn:** a self-check record, and a note under an answer the calls contradict.
- **Generated code.** 5.105.7 addressed quoting in two tools. Houdini could still expand values in generated code. See the [correction](releases/v5.105.7.md).

[Full notes and limits](releases/v5.105.7.md).

## 5.105.6

**5.105.6 makes a model's near-miss parameter names land, and sets several parameters in one call.**

A doubled `light` prefix, a USD name such as `inputs:intensity`, a light colour channel such as `lightcolorr`, or `energy` for brightness now lands on the parameter the node has, and the reply names the rewrite. A name that cannot be repaired comes back with ranked suggestions. `houdini_set_parm` takes `parms` to set several parameters on one node in one undo step, all or nothing. [Full notes and limits](releases/v5.105.6.md).

## 5.105.5

**5.105.5 asks once when you connect a model, and adds a Local only switch.**

After Use this model in Connect models, a cloud or remote model asks one time: Allow for this session, or Ask each task. Allow covers the following tasks until Houdini exits, the project rules change, or you revoke it in More. A checked local model is not asked at connect.

Local only, in More, keeps project content on models checked as running on this computer. It keeps your saved permissions. Like those permissions, it resets when you install a new version. [Full notes and limits](releases/v5.105.5.md).

## 5.105.4

**5.105.4 cuts the rounds a model loses to names that do not exist in Houdini 22.**

A refused node name such as `lop_camera` or `camera::2.0` is repaired to the real type when a fixed rewrite finds one in that network, and the result says so; LOP names with no repair get one exact hint. Karma, Solaris and material settings now land on real parameters, and a render or material-binding setting that could not be applied is named in the result.

On Joe's local model, a 40-task probe went from 46 failed node creates to 10. [Full notes and limits](releases/v5.105.4.md).

## 5.105.3

**5.105.3 shortens the path from download to a working panel.**

The first time Houdini starts after installing, the Synapse panel opens by itself beside the Network Editor, and a Synapse shelf tab is in the shelf. Choosing Use this model also starts the Houdini bridge, so a first session needs one connect, not two.

Setup accepts Houdini 22.0.429 as a tested build next to 22.0.400, and the README opens with a direct download and says what the Windows warning means.

Still open: an uninstall leaves an empty "synapse" shelf tab to remove by hand, Setup is still unsigned, on 22.0.429 the LOP knowledge checks are skipped and local render jobs need a 22.0.400 install, and 5.105.2's open items still apply. [What changed in 5.105.3](releases/v5.105.3.md) has the detail and every limit.

## 5.105.2

**5.105.2 makes the view follow every build, and quitting Houdini no longer crashes while a SYNAPSE client is connected.**

A build that frames its new nodes now asks the Network Editor for a view of the pane's own shape, so a second build in a row moves the view too.

SYNAPSE stops its server when Houdini announces it is quitting. Closing Houdini's main window no longer crashes; that is the path that was tested.

Still open: a quit started by a script (`hou.exit()`) still crashes with a client connected, the node names a small local model invents are still refused, and 5.105.1's open items still apply. [What changed in 5.105.2](releases/v5.105.2.md) has the detail and every limit.

## 5.105.1

**5.105.1 leaves your selection and your network view alone.**

A Solaris graph build selects and frames its new nodes only when you have not touched the network since SYNAPSE last looked; otherwise it leaves the selection, the current node and the view where you put them, and says why. The display flag moves only onto a new node downstream of the one you were displaying, or onto a new node when nothing was displayed.

Opened from the shelf, the panel gets its own split beside the Network Editor. An unsaved scene keeps its conversation for the Houdini launch, in that launch's own temp folder.

A local llama.cpp model that reports its `.gguf` file and your chosen name reads **Local**: no Allow prompt, and it works under Local only, the same rule as Ollama. The Spatial button left the footer; `/spatial` remains.

Still open: edits in the parameter pane are not seen, a build from outside the panel is not framed before the first panel task in a Houdini session, other builders still select or set the display flag, and project-rules approvals are lost on upgrade. [What changed in 5.105.1](releases/v5.105.1.md) has the detail and every limit.

## 5.105.0

**5.105.0 adds light by role, makes a stored reason easier to find, and fits the panel to small local models.**

`synapse_light_by_role` builds a lighting rig for one subject in one undo step: set lights that skip the subject, hero lights that light only it, a fill dome and a Karma render tail. It stores the rule you gave, so a later "why" question can recall it.

Recall matches the words you use: a node name in a question is one term, and the model is told to look the reason up before it answers.

A local model with a window of 16,384 tokens or fewer gets a short list of 14 tools (11 at 8,192 or fewer), and every request is fitted to its window.

`synapse_add_explode_control` adds one control to an existing APEX rig.

Inspecting an APEX node reports its graph as nodes, wires and controls.

Still open: light by role builds one standard rig and refuses when a render tail already exists in the network; a slow local model can reach the 10-minute turn limit. [What changed in 5.105.0](releases/v5.105.0.md) has the detail and every limit.

## 5.104.2

**5.104.2 takes project setup out of Connect,** the MCP handshake the panel sends with its first tool call (Doctor included). The first Connect after a 5.104.0 install once held Houdini's main thread in project setup until Windows closed Houdini. Why it never returned is still unknown.

Connect now runs no project setup and makes no Houdini call. Ending a session queues its record instead of writing it on the thread that ended it.

What you will notice: Connect no longer creates the scene's `claude/` notes. The first call that writes them creates them, such as `synapse_project_setup` or a memory write. `SYNAPSE_MCP_SESSION_END_RECORDS=0` turns session-end records off.

Still open: `synapse_project_setup` itself still runs on Houdini's main thread and cannot be stopped once it starts. [What changed in 5.104.2](releases/v5.104.2.md) has the detail and every limit.

## 5.104.1

**5.104.1 fixes two faults found on the first seat installed with 5.104.0, and World Labs import now reads Atlas.**

Setup keeps the Moneta schema registered when the package keeps an earlier schema path beside it, and Claude Code authenticates to Houdini again once Setup has created the key.

World Labs' API now supports Atlas only: the World Labs dialog imports finished Atlas splat scenes and local `.spz` or `.ply` files, never starts a paid task, and no longer asks for a Marble world.

[What changed in 5.104.1](releases/v5.104.1.md) has the detail and every limit.

## 5.104.0

**5.104.0: SYNAPSE listens on this machine only by default, with a key.**

The Houdini server binds 127.0.0.1 in local mode and refuses a wider bind without a key, and Setup creates `~/.synapse/auth.key` when no readable key exists.

5.104.0 also lands the first two waves of the 2026-11-20 repair program: 35 fixes across security, scene safety and truthful results.

[What changed in 5.104.0](releases/v5.104.0.md) has the detail and every limit.

anthropic 2.x is still unsupported.

## 5.103.0

**5.103.0** added a self-improvement memory plane under `harness/sim`, which nothing on the runtime path imports, and changed no product behaviour. [What changed in 5.103.0](releases/v5.103.0.md).

## 5.102.0

**5.102.0.** No shipped code changes. Five files that reach you change, and only their text: two that Setup installs no longer name folders on this project's machines, and three in the source ZIP name a redaction token instead of the account.

The rest of the release is a test and the release audit, and neither reaches your seat.

**Paths from this project's machines, removed or redacted**

- **Source ZIP, three files.** Four paths into the release machine's account folder now name `Example`, the repository's redaction token, instead of the account: `docs/SYNAPSE_MULTI_PROVIDER_LEG1_PROBE_DATA.json` (2), `tools/_hy_parity_gui.json` (1) and `tools/_hy_verbs_sweep_22.0.400.json` (1).

- **Setup, the SideFX Labs corpus.** 409 entries in `rag/corpus/sidefxlabs_entries.json` name their source file from `SideFXLabs` onward, not from a staging folder.

- **Setup, a reference skill.** `rag/skills/houdini21-reference/solaris_compound_node_anatomy.md` keeps a transcript's title and drops its folder.

- **A test keeps them out.** [`tests/test_shipped_files_carry_no_owner_paths.py`](../tests/test_shipped_files_carry_no_owner_paths.py) fails if any of the five files carries those paths again.

The release audit now reads the spelling these paths used, so a path into the account folder written with any run of slashes or backslashes stops a release when it is in the source ZIP or in a Setup file with one of the audit's 16 text suffixes. The audit that passed v5.101.0 and v5.101.1 could not see it.

Producer: `scripts/product_surface.py --diff v5.101.1 1194373d` reports no product change, and the [release notes](releases/v5.102.0.md#what-changes) name the producer of every count.

The version bump in the release commit also rewrites the version string in shipped files.

5.102.0 keeps everything 5.101.1 changed, including the optional ceiling on the panel worker's tools, `SYNAPSE_WORKER_TOOL_ALLOWLIST`: [what it does and how to set it](releases/v5.101.1.md#how-to-use-it). It also keeps everything 5.101.0 changed: the import error that quotes what went wrong, the Render QC timing measurement and the stricter release gates.

**What 5.102.0 does not change, and its limits**

- At least 77 paths from this project's machines remain in 17 files that only the source ZIP carries, including a scene path in `tools/_hy_parity_gui.json`. Setup does not install those files. The scan that counted them read only JSON, Markdown, text and log files, and two Python files that Setup installs name a local corpus folder in their comments.

- For the optional tool ceiling from 5.101.1:

  - A name that matches no tool is ignored without a warning.
  - A list in which no name is both real and permitted by the mode leaves the worker with no tools.
  - The list limits tool names, not what a listed tool can do: in the default mode, with `houdini_create_node` and `houdini_set_parm` listed, the worker can still make a wrangle or Python node and write its code.
  - The ceiling limits the panel's model worker only. Claude Code and other MCP clients do not pass through it; [read-only mode](mcp/SETUP.md#read-only-mode) is the switch that limits them.
  - Read-only mode also limits the panel's own worker while its calls go through `/mcp`, and it always lets the stop controls through.

- No artist sees a finding from the timing harness or from Render QC.

- **anthropic 2.x is still unsupported.** The pin stays `anthropic>=1.0.0,<2`, and under 2.x the model-access guard still refuses every model call ([the migration ticket](tickets/ANTHROPIC_SDK_2X_MIGRATION.md)).

- Setup remains unsigned.

- Durable worker receipts are not in this release. That lane waits on its own review.

- The import error from 5.101.0 still has rare failures of its own:

  - A stub `anthropic` or `pydantic` module without an import spec, or an import finder that raises, replaces the diagnostic with its own error.
  - A local file named `anthropic.py` that shadows the package makes the message blame a dependency.

  Nothing in SYNAPSE causes these today. They are not fixed in 5.102.0, and no release is named for them.

- Doctor behaviour from 5.100.0 is unchanged. Its limits are in [5.100.0's notes](releases/v5.100.0.md#limits).

The full list is in the release notes' [Limits](releases/v5.102.0.md#limits) section.

---

[Back to the README](../README.md)
