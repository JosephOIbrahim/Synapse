# Current status and limits

[Back to README](../README.md) · [Architecture](architecture/overview.md) · [Latest release](https://github.com/JosephOIbrahim/Synapse/releases/latest)

**This page describes SYNAPSE v5.109.0.** It runs in Houdini 22.0.508 and 22.0.429 with Houdini's own Python 3.13. The [release note](releases/v5.109.0.md) has what changed and the full list of limits. [Older tags and commits](../TAGS.md) are listed separately.

## What was tested

These results are from the [v5.109.0 note](releases/v5.109.0.md#evidence), for that release.

| Where | What ran |
|---|---|
| Windows | 20,074 tests passed, none failed, 794 were skipped. |
| Houdini 22.0.508 and 22.0.429, without a window | Checks of replies, chats, tools, scenes, wires and Flow. The RenderMan material check ran only in 22.0.508. |
| An open Houdini 22.0.508 window, one local model | 29 of 30 requests changed the scene in a new chat. This is a single run. |

Cloud tests use stand-ins for Houdini. They are not proof of what Houdini does.

## Limits that matter most

- **Read the receipt, not only the reply.** A local model in a long chat can edit the wrong node, and some false replies get no "Check:" line.
- **An old simulation cache may stay in use without a warning.** If you change a setting after caching, write the cache again yourself.
- **SYNAPSE's Undo and Redo tools always refuse.** Use Houdini's own Ctrl+Z. It does not undo files written to disk, and a failed build can leave some nodes behind.
- **Stop ends the panel's current turn.** It does not end a cook or render already running. [Three ways to stop](../README.md#three-ways-to-stop).

## Who can do what

- **The panel's model, by default:** reads and edits the scene. It is refused arbitrary Python and VEX, rendering, exporting and PDG cooking. It can delete only nodes the same request created. Tools SYNAPSE does not know are refused. Source: [`worker_policy.py`](../python/synapse/panel/worker_policy.py).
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
