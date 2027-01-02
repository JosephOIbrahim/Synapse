# Current status and limits

[Back to README](../README.md) · [Architecture](architecture/overview.md) · [Latest release](https://github.com/JosephOIbrahim/Synapse/releases/latest)

**This page describes SYNAPSE v5.118.0.** It runs in Houdini 22.0.508 and 22.0.429 with Houdini's own Python 3.13. The [release note](releases/v5.118.0.md) has what changed and the full list of limits. [Older tags and commits](../TAGS.md) are listed separately.

## What was tested

These results are from the [v5.118.0 note](releases/v5.118.0.md#evidence), for that release.

| Where | What ran |
|---|---|
| Cloud, on stand-ins for Houdini | The full test suite. Its result is on the [release page](https://github.com/JosephOIbrahim/Synapse/releases/latest). |
| Windows | The full test suite ran after this page was written. Its result is in the verification file on the [release page](https://github.com/JosephOIbrahim/Synapse/releases/latest). |
| Houdini 22.0.508 and 22.0.429 | Undoing everything, the camera and light tools, approved settings and the lens in a scene in metres. [Details](releases/v5.118.0.md#evidence). |
| Everything else in Houdini | Checked for 5.115.0 to 5.117.0, not again. [Details](releases/v5.115.0.md#evidence). |

Cloud tests use stand-ins for Houdini. They are not proof of what Houdini does.

## Limits that matter most

- **Read the receipt, not only the reply.** With a local model, many requests still go wrong. An edit to the wrong node is stopped only in a plain request about one node, and some false replies get no "Check:" line.
- **An old simulation cache gives no warning by itself.** Ask "is the cache up to date?" after you change a setting. SYNAPSE can tell only for caches it wrote with 5.110.0 or later.
- **The answers about the scene can be wrong.** "Where does this come from", "why did nothing change" and "who touched this" are read by code, without a model. They say "can't tell" where they know they can't, but in tests they were sometimes wrong.
- **"Undo that" takes back one request at a time, newest first, and only you can ask for it.** It stops when an edit of yours came after. The model's Undo and Redo tools always refuse. Ctrl+Z takes back one step. Neither undoes files written to disk, and a failed build can leave some nodes behind.
- **The setups are starting points.** Fur suits short fur, the cloth isn't a measured fabric, and the checks for fur, meshes and shots name what they didn't look at.
- **SYNAPSE can cancel a TOP cook, but not pause or resume it,** and it can't set up a frame range or several shots in TOPs from one request. Use the panel's Render window for a frame range.
- **Your model doesn't get every decision along with a line. It can miss one, use an outdated one, or set the wrong setting for it.** SYNAPSE asks before it goes against a value it can guard. For "the approved level", give the setting and the number.
- **"Undo everything" depends on Houdini's undo list.** Opening or merging a scene empties it. What you changed or use stays, and the reply names it. SYNAPSE can miss a use of its node in Python, VEX or behind a wildcard.
- **A local model can make up a decision** when a question goes to it instead of to SYNAPSE's own answer. Look for SYNAPSE's "Not checked" line, and compare the answer with your list of decisions.
- **An approved setting comes back only when SYNAPSE hears the order.** In three tests it understood 25, 7 and 21 of 30 wordings. The rest go to your model.
- **A camera is held or moved by how your line reads,** and an unusual wording can be read wrongly. [The numbers](releases/v5.118.0.md#limits). Look at the shot after the change.
- **Two Houdinis on one folder both keep what they save.** An older version of SYNAPSE beside this one still overwrites notes.
- **Stop ends the panel's current turn.** So does opening another scene, or File > New: the request adds nothing to the new scene. Stop does not end a cook or render already running. [Three ways to stop](../README.md#three-ways-to-stop).

## Who can do what

- **The panel's model, by default:** reads and edits the scene. A line that clearly only asks changes no setting. "Should the rim be brighter?" gets an answer and an offer to say yes to. A remark, such as "the fire looks a little slow", can still change something. The model is refused arbitrary Python and VEX, rendering, exporting and PDG cooking. It can delete only nodes the same request created. Tools SYNAPSE does not know are refused. Source: [`worker_policy.py`](../python/synapse/panel/worker_policy.py).
- **A turn ends by itself** after 25 tool rounds, 600 seconds or 3,000,000 input tokens. The time and token limits can be changed.
- **Outside clients, in `local` mode (the default):** no role is checked. Keep it on one machine.
- **Outside clients, in a studio mode:** reads, `emergency_halt` and `render_stop` only. Artists don't get separate roles. [Security](../SECURITY.md).

## What leaves this computer

It depends on the model you pick, and on features such as World Labs. The full list is in [Egress](studio/EGRESS.md).

## Not shown to work

- The tables above do not cover Setup. Its results are in the verification file on the release page.
- Planning a whole brief in one request is not built.
- Of the picture checks, the panel runs two when Sight is on: too dark and blown out. The others run from scripts only. [How they work](SIGHT.md#checking-one-picture).

## Read next

[Install](getting-started/installation.md) · [Workflows](workflows.md) · [Memory](architecture/overview.md#project-and-scene-memory) · [MCP setup and authentication](mcp/SETUP.md)
