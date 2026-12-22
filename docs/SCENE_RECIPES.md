# Scene recipes and receipts (5.106)

The model picks a recipe and fills in typed values. SYNAPSE checks the scene, builds the network, reads it back, and writes the closing message itself.

**Status: scaffold.** Off unless `SYNAPSE_SCENE_RECIPES=1`. Nothing here has run in Houdini yet.

## Who owns what

| Module (`python/synapse/scene_recipes/`) | Job |
|---|---|
| `contract.py` | Shared shapes. Start here |
| `values.py` | Checks the model's values against each recipe's slots |
| `library.py`, `rigging.py`, `one_node.py`, `appending.py` | The five recipes. Pure: scene facts in, build plan out |
| `engine.py` | Builds a plan as one undo step, cleans up after a failure |
| `reader.py` | Reads the scene: facts before, evidence after |
| `receipt.py` | Writes the closing text from what the reader judged |
| `surface.py` | The switch and the tool text, in both shapes the choosing test compares |
| `turn.py` | One call from start to finish. Called at the top of `_handle_solaris_build_graph` when the switch is on |

## Rules

1. **A recipe only adds.** New nodes branch from the displayed node. Existing nodes are never edited, renamed or rewired. That is what makes a failed build removable.
2. **A name clash is a refusal** when the artist gave the name. A default name takes the next free number.
3. **Unknown is not success.** A check that cannot be read is reported as not confirmed.
4. **Failure clean-up does not rely on undo.** The panel already wraps each tool call in an undo group, and `performUndo` raises inside an open group. The engine destroys the nodes it made, restores the display flag, then reads the network again to prove it.
5. **No free-form extras.** Unknown value names, extra nodes, connections, display overrides and raw parameters are refused.
6. **Parameter names come from evidence.** `tests/fixtures/scene_recipes_h22_parms.json` holds the names read from Houdini 22.0.400. The stand-in used in tests rejects any other name. It cannot vouch for defaults, menus or cook behaviour: those need the Houdini run.
7. **Neutral examples only** in code, tests and commit notes.

8. **A new node that reports an error fails the build.** It is taken back out, so it never stays displayed over the artist's scene.
9. **The turn ends when the scene changed or may have.** After a refusal or a proven clean-up the model may try again.

## Not wired yet

The switch covers the build tool only. The panel files are changing in 5.105.8, so these wait until it is out, all in `panel/`:

- Show the recipes to the model: apply `surface.extend_build_tool` or `recipe_tool_def` **after** `_fit_roster_to_window`. The choosing test decides which.
- When a tool result has `ends_turn`, show `receipt_text` as the closing message and stop the loop.
- In other turns that change the scene, show the receipt first (`reader.snapshot`, `diff`, `receipt.for_turn`) and the model's text through `render_note`.

With the switch on today, the model is not told about the recipes and still writes the closing message.

## What only a Houdini 22 run can settle

Check these first; the stand-in cannot.

1. **`performUndo` inside an open undo group.** `build_graph`'s own rollback calls it inside the engine's group. If it does not raise there, it would take back the artist's last edit.
2. One Ctrl+Z removes a build made inside the panel's group. Destroying nodes puts the display flag back cleanly.
3. The renderer menu on the render node, for Karma XPU. The recipe leaves it alone and says so.
4. A Material Library turns the bare surface shader into `/materials/<name>`.
5. SOP Import honours `pathprefix`. Geometry under a mesh or material does not draw.
6. `res_mode` set to manual, and `karma:global:engine` as the composed attribute.
7. Dome light orientation on a Z-up stage. New nodes do not land on top of the displayed one.
8. Light size and normalize, camera aperture, clipping and 16:9 aspect, rotate order.
9. Snapshot speed, and that `isAtDefault` and `rawValue` do not cook.
