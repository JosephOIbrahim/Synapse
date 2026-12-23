# Scene recipes and receipts (5.106)

The model picks a recipe and fills in typed values. SYNAPSE checks the scene, builds the network, reads it back, and writes the closing message itself.

**Status: built and wired into the panel, not yet run in Houdini.** Off unless `SYNAPSE_SCENE_RECIPES=1`.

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
| `panel_turn.py` | What the panel's worker calls: offers the recipes, closes a recipe turn, reads other turns back |
| `turn.py` | One call from start to finish. Called at the top of `_handle_solaris_build_graph` when the switch is on |

## Rules

1. **A recipe only adds.** New nodes branch from the displayed node. Existing nodes are never edited, renamed or rewired. That is what makes a failed build removable.
2. **A name clash is a refusal** when the artist gave the name. A default name takes the next free number.
3. **Unknown is not success.** A check that cannot be read is reported as not confirmed.
4. **Failure clean-up does not rely on undo.** The panel already wraps each tool call in an undo group, and `performUndo` raises inside an open group. The engine destroys the nodes it made, restores the display flag, then reads the network again to prove it.
5. **No free-form extras.** Unknown value names, extra nodes, connections, display overrides and raw parameters are refused.
6. **Parameter names come from evidence.** `tests/fixtures/scene_recipes_h22_parms.json` holds the names, defaults and menus the shipped catalogue has for Houdini 22.0.508. The stand-in used in tests rejects any other name or menu item. It cannot vouch for cook behaviour: that needs the Houdini run.
7. **Neutral examples only** in code, tests and commit notes.
8. **A new node that reports an error fails the build.** It is taken back out, so it never stays displayed over the artist's scene.
9. **The turn ends when the scene changed or may have.** After a refusal or a proven clean-up the model may try again.

## In the panel

All of it is behind the switch, in `panel/claude_worker.py`.

- **The model sees the recipes** inside `synapse_solaris_build_graph` (shape A). They are added after the roster is fitted to the model's window. The choosing test can still move them to their own tool, which would also need a dispatch entry.
- **A recipe turn ends at its receipt.** Calls after it in the same reply do not run, and the receipt names them. A lost reply ends the turn too, so nothing is built twice.
- **Any other turn that may change the scene** is read before its first change and after its reply. The receipt follows the reply, with a line saying the reply is the model's own and was not checked. It comes after, not before, because the reply is on screen while the model writes it.
- If the scene cannot be read, the panel says "Not checked". A stopped turn, or one that ends in an error, gets no receipt.
- The receipt lists every change between the two readings, the artist's own included. Each reading stops after 1 second or 2,000 nodes and then says it is partial.
- The model is never sent a receipt as its own words (`history_view.receipt_block`).

## What only a Houdini 22 run can settle

Check these first; the stand-in cannot.

1. **`performUndo` inside an open undo group.** It raises there (settled, 22.0.508), so nothing in a build may count on it. The engine's clean-up does not.
2. One Ctrl+Z removes a build made inside the panel's group. Destroying nodes puts the display flag back cleanly.
3. The render node offers Karma XPU. Its renderer menu is filled at run time, so the catalogue lacks it. The recipe leaves it alone and says so.
4. A Material Library turns the bare surface shader into `/materials/<name>`.
5. SOP Import honours `pathprefix`. Geometry under a mesh or material does not draw.
6. Karma settings (read in 22.0.508): the height stays locked until the resolution menu's callback runs, and the engine lands on the stage as `husk:default_delegate`. Confirm the recipe builds with both.
7. Dome light orientation on a Z-up stage. New nodes do not land on top of the displayed one.
8. Light size and normalize, camera aperture, clipping and 16:9 aspect, rotate order.
9. Snapshot speed. `isAtDefault` and `rawValue` do not evaluate (22.0.508); `keyframes()` does, so the reader asks it only about animated values. Confirm that an animated value's raw text is its curve function, such as `bezier()`.
