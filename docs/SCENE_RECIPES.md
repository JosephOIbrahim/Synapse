# Scene recipes and receipts (5.106)

The artist picks a recipe from a list in the panel and fills in its fields. SYNAPSE checks the scene, builds the network, reads it back, and writes the closing message itself.

**Status:** five of the six recipes build and undo in Houdini 22.0.508, run without its window. The list's own path, from its Build button's call to the receipt, passes there too. It was clicked through on screen as well: build, refusal, Pick, Use selected, Ctrl+Z, a short pane, and File > Quit with the panel open. The sixth, scatter copies, builds and undoes there without the window too, from a typed prompt; it has not been clicked through on screen. On from the first start since 5.108; `SYNAPSE_SCENE_RECIPES=0` turns the list and the receipts off.

**Why a list.** The local model was to pick the recipe. It failed the [choosing test](../harness/choosing/README.md), and fell short again on practice cases after clearer wording: too few right, and it built setups nobody asked for. Letting a model start recipes needs `SYNAPSE_RECIPES_BY_MODEL=1`.

## Who owns what

| Module (`python/synapse/scene_recipes/`) | Job |
|---|---|
| `contract.py` | Shared shapes. Start here |
| `values.py` | Checks the given values against each recipe's slots |
| `library.py`, `rigging.py`, `one_node.py`, `scattering.py`, `appending.py` | The six recipes. Pure: scene facts in, build plan out |
| `engine.py` | Builds a plan as one undo step, cleans up after a failure |
| `reader.py` | Reads the scene: facts before, evidence after |
| `receipt.py` | Writes the closing text from what the reader judged |
| `surface.py` | The switches, the artist's ticket, and the tool text in both shapes the choosing test compares |
| `panel_turn.py` | What the panel's worker calls: reads turns back, and serves a model that may start recipes |
| `panel/recipe_picker.py`, `panel/recipe_action.py` | The list, its fields, and the call it makes |
| `turn.py` | One call from start to finish. Called at the top of `_handle_solaris_build_graph` when the switch is on |

## Rules

1. **A recipe only adds.** New nodes branch from the displayed node. Existing nodes are never edited, renamed or rewired. That is what makes a failed build removable.
2. **A name clash is a refusal** when the artist gave the name. A default name takes the next free number.
3. **Unknown is not success.** A check that cannot be read is reported as not confirmed.
4. **Failure clean-up does not rely on undo.** The panel already wraps each tool call in an undo group, and `performUndo` raises inside an open group. The engine destroys the nodes it made, restores the display flag, then reads the network again to prove it.
5. **No free-form extras.** Unknown value names, extra nodes, connections, display overrides and raw parameters are refused.
6. **Parameter names come from evidence.** `tests/fixtures/scene_recipes_h22_parms.json` holds the names, defaults and menus the shipped catalog has for Houdini 22.0.508. The stand-in used in tests rejects any other name or menu item. It cannot vouch for cook behavior: that needs the Houdini run.
7. **Neutral examples only** in code, tests and commit notes.
8. **A new node that reports an error fails the build.** It is taken back out, so it never stays displayed over the artist's scene.
9. **The turn ends when the scene changed or may have.** After a refusal or a proven clean-up the artist, or the model where it is allowed to, may try again.
10. **Only the artist's click starts a recipe.** The list puts a random one-use ticket in the call. The build tool ignores a recipe name without one, so a model cannot start one by naming it.

## In the panel

**The list.** Build in the prompt box, "Build a Solaris setup…" in the lightning menu, or `/build`. It takes the chat's place, and the prompt's, until a build is done or you go back.

- Pick lists what is on the stage for that field, and a path can be typed instead. An empty field uses what its gray text says.
- The build runs through the panel's own executor: one undo step, with its integrity record. No model request is made.
- A refusal stays on the form with its reason, and nothing was written. A build closes the form and puts the receipt in the chat.
- One Ctrl+Z takes a build back. Clicking in the network editor first adds Houdini's own selection step, so then it takes two.
- It waits while a model turn or another build runs, in this panel or another, and a prompt or Spatial waits for it. Back stays live, so a build that never reports back cannot trap you.
- If no receipt comes back, the chat says the build is not confirmed. It never says it worked.

**Other turns.** In `panel/claude_worker.py`, behind the same switch.

- **Any turn that may change the scene** is read before its first change and after its reply. The receipt follows the reply, with a line saying the reply is the model's own and was not checked. It comes after, not before, because the reply is on screen while the model writes it.
- If the scene cannot be read, the panel says "Not checked". A stopped turn, or one that ends in an error, gets no receipt.
- The receipt lists every change between the two readings, the artist's own included. Each reading stops after 1 second or 2,000 nodes and then says it is partial.
- The model is never sent a receipt as its own words (`history_view.receipt_block`).

**With `SYNAPSE_RECIPES_BY_MODEL=1` too.**

- **The model sees the recipes** inside `synapse_solaris_build_graph` (shape A). They are added after the roster is fitted to the model's window. The choosing test can still move them to their own tool, which would also need a dispatch entry.
- **A recipe turn ends at its receipt.** Calls after it in the same reply do not run, and the receipt names them. A lost reply ends the turn too, so nothing is built twice.

## Settled in Houdini 22.0.508, without its window

- The first five recipes build, meet their checks and undo in one step.
- `performUndo` raises inside an open undo group. The engine's clean-up does not use it.
- Karma settings: the height stays locked until the resolution menu's callback runs, and the engine lands on the stage as `husk:default_delegate`. Both engines build at landscape, portrait and square sizes.
- `isAtDefault` and `rawValue` do not evaluate; `keyframes()` does. An animated value's raw text is its curve function, such as `bezier()`, so only those are asked for keys.

## Still open

1. Whether the render node renders with Karma XPU. The recipe leaves its renderer alone and says so.
2. Dome light orientation on a Z-up stage.
3. How long a reading takes in a heavy scene.
4. Scatter copies: whether Houdini places exactly the number asked for, whether the original stays visible, and which way up copies stand on a Z-up stage. It is on the artist's list only: a model is not offered it, because the choosing test has no cases for it.
