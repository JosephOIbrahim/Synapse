# Scene recipes and receipts (5.106)

The model picks a recipe and fills in typed values. SYNAPSE checks the scene, builds the network, reads it back, and writes the closing message itself.

**Status: scaffold.** Off unless `SYNAPSE_SCENE_RECIPES=1`. Nothing here has run in Houdini yet.

## Who owns what

| Module (`python/synapse/scene_recipes/`) | Job |
|---|---|
| `contract.py` | Shared shapes. Start here |
| `values.py` | Checks the model's values against each recipe's slots |
| `library.py`, `rigging.py`, `one_node.py` | The five recipes. Pure: scene facts in, build plan out |
| `engine.py` | Builds a plan as one undo step, cleans up after a failure |
| `reader.py` | Reads the scene: facts before, evidence after |
| `receipt.py` | Judges the checklist and writes the text |
| `surface.py` | The tool text, in both shapes the choosing test compares |

## Rules

1. **A recipe only adds.** New nodes branch from the displayed node. Existing nodes are never edited, renamed or rewired. That is what makes a failed build removable.
2. **A name clash is a refusal** when the artist gave the name. A default name takes the next free number.
3. **Unknown is not success.** A check that cannot be read is reported as not confirmed.
4. **Failure clean-up does not rely on undo.** The panel already wraps each tool call in an undo group, and `performUndo` raises inside an open group. The engine destroys the nodes it made, restores the display flag, then reads the network again to prove it.
5. **No free-form extras.** Unknown value names, extra nodes, connections, display overrides and raw parameters are refused.
6. **Parameter names come from evidence.** `tests/fixtures/scene_recipes_h22_parms.json` holds the names read from Houdini 22.0.400. The stand-in used in tests rejects any other name. It cannot vouch for defaults, menus or cook behaviour: those need the Houdini run.
7. **Neutral examples only** in code, tests and commit notes.
