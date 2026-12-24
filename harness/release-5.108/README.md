# 5.108 checks in Houdini

**Nothing here installs, opens or saves a scene.** Each script builds its own scene in its own hython process.

Set `HOUDINI_TEMP_DIR` to a new empty folder before each script. An unsaved scene's memory is kept there.

## No window, no graphics card

| Script | What it settles | Passes when |
|---|---|---|
| `tool_fixes_probe.py out.json` | item 2, the undo list, four reported faults | all 17 pass |
| `decision_probe.py out.json` | item 8, on real nodes | 10 of 10 held, at most 1 of 12 harmless |
| `scene_probe.py out.json` | tidy after ten builds, both simulations built, a 5,000-node read | all 13 pass |
| `wires_probe.py out.json` | Flow's smooth wires and their undo | all 5 pass |
| `tangle_probe.py out.json` | Flow's untangled layout on real node sizes | both pass |
| `render_probe.py out.json cpu` | the Karma setup, one frame | passes, and the picture looks right |

## Graphics card

| Script | What it settles | Passes when |
|---|---|---|
| `render_probe.py out.json xpu` | the same frame on XPU | passes, and the picture looks right |
| `truth_ask.py --base-url … --model … --out truth.jsonl` | item 1, 70 turns, about 25 minutes | exit code 0, and a person has read the replies marked `unchanged` |

The 42 practice requests for item 2 live outside the repo, with their own runner.
