# What reading deep into a scene assumes about Houdini

None of these lines was checked in Houdini by this work. `hython scripts/deep_probe.py` measures the D lines.

| Line | Assumption | If it is wrong |
|---|---|---|
| D1 | After a scene opens, assets inside assets say `isDelayedDefinition()` True, and `syncDelayedDefinition()` loads them | Reads stay blind on them, and say "not read" |
| D2 | Loading an asset's insides marks nothing as changed and adds no undo step. The probe measures the undo half; the other needs a window | A question about the scene would leave an unsaved mark |
| D3 | `hou.node()` inside an unloaded asset gives None, or loads it. Both are handled | None, both ways work |
| D4 | Walking down one level at a time reaches the deepest node | "Couldn't find" for a node that exists |
| D5 | An asset may or may not repeat an error from inside it. Both are handled | None, inner errors are read on the node itself |
| D6 | Opening 400 assets takes under a second | The limits (8 for a read, 200 for a search, 1 s) need changing |
| D7 | One read of a whole scene cooks nothing and takes under 1.5 s | Questions would hold the window |
| D8 | A search finds a deep node by words from its name | Same as D4 |
| D9 | A SOP Create is locked, its editable network holds SOPs and says it is editable | Names inside it aren't listed, and edits there are refused |
| D10 | Setting a value inside a locked asset raises `PermissionError` | The refusal is ours and comes first, so only the wording is at stake |
| D11 | `parmsReferencingThis()` lists every follower of a slider | "Set X instead" could name the wrong slider |

Not measured by the probe: assets that run scripts when they load, assets whose library file is missing, and a
Material Library with an edited list of materials. These need a real scene or a window.
