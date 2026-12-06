# Release record — v5.105.1

**Prepared 2026-12-06. This record describes the state at the release commit that carries
it: before the release gate's runs on that commit, the tip review, the crux record, the
push, the tag and the release page exist.** The Gates table is authoritative for that
snapshot and for nothing later. Once the crux record, the tag and the page exist, its open
rows are superseded, and the tag is the authority.

## Candidate

- Base: `66bd792d`, the `TAGS.md` commit that follows the `v5.105.0` tag. It was
  `origin/master` when this record was written (fetched just before), so pushing this branch
  to master is a fast-forward.
- Scope: one lane, `claude/selection-fix-51051`, 14 commits on the base before the release
  commit. No merge commit: the lane was cut from the base.
- Content, grouped by subject:
  - `516b528f`, `35800a8b`: framing only when the artist is untouched, the display-flag rule,
    the unsaved-scene folder and the panel's own split, with the first challenge round's fixes;
  - `05e0564f`, `0e157c1c`: a refused send names whose task is running;
  - `0f64d4ad`, `4f24e2cf`, `4c58ab31`, `8c72964f`: llama.cpp `/props` as Local evidence, the
    short route line, the check at send and the chip between tasks;
  - `3bd4abf0`: the second challenge round's three should-fix items;
  - `66585e76`: the `frame` parameter's description, corrected by the text review;
  - `bde47cea`: a docstring in `session_store.py` that called the unsaved-scene folder per-user;
  - `2ab70919`: the Spatial footer button removed;
  - `d356ce7a`: the editorial layout test updated for the Spatial removal and the checked chip;
  - `1f6de7af`: README sections 02.6 and 02.7 with diagrams, and the developer-harness line;
  - the release commit: VERSION and its propagation, the release text, this file, the
    current-release pointers in `INSTRUCTIONS.md`, `docs/index.md` and
    `docs/studio/UPGRADE.md` (they still named 5.99.0), and the install-wording test.
- Read the exact list with `git log --oneline 66bd792d..HEAD`.
- `git diff --shortstat 66bd792d bde47cea`: 31 files changed, 1705 insertions, 75 deletions.
  `scripts/product_surface.py --diff 66bd792d bde47cea` lists 10 shipped files under
  `python/`. It does not look at `houdini/`: the shelf script
  `houdini/scripts/python/synapse_shelf.py` also changed, and Setup installs it.
- `git diff --stat v5.105.0 bde47cea -- installer/ packages/` is empty.

## Behaviour change to state plainly

A custom or Nemotron connection on a loopback address whose llama.cpp server reports a `.gguf`
model file and the chosen alias on `GET /props` is now **Local**. Local means no Allow prompt
and permission under Local only (`issue_task_grant` in `python/synapse/model_access.py`, the
rule Ollama already had). The owner approved the label wording on 2026-12-06; the consent
redesign (one connect-time confirm, a Local Only toggle) is the next release's.

## Evidence before the release commit

See [the release note's Evidence section](../../../docs/releases/v5.105.1.md#evidence). The
working files (mutation script, hython run logs, the live screenshot) are outside the
repository, on the release seat.

## Gates

| Gate | State at the release commit |
|---|---|
| Stock suite on the release commit | not run yet |
| Seat suite under hython on the release commit | not run yet |
| Production Setup built and qualified from the release commit | not run yet |
| Source archive `SYNAPSE-5.105.1-source.zip` built from the tagged tree, for the release page | not run yet |
| Tip review of the committed text | not run yet |
| Crux record | not written |
| Push to master (Gate C, owner) | not given |
| Tag and release page (owner) | not given |

## Open, for later releases

- Parameter-pane edits are not seen by the framing check.
- Recipes, light by role and the pipeline asset builders still select or set the display flag
  without it.
- Project-rules approvals are lost on every upgrade (5.105.2 moves the rules file).
- A handler-level test of the framing path is not written.
- The `create_node` integrity block reported no change for a real create (backlog).
