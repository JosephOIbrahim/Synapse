# Release record — v5.105.3

**Prepared 2026-12-07. This record describes the state at the release commit that carries
it: before the release gate's runs on that commit, the tip review, the crux record, the
push, the tag and the release page exist.** The Gates table is authoritative for that
snapshot and for nothing later. Once the crux record, the tag and the page exist, its open
rows are superseded, and the tag is the authority.

## Candidate

- Base: `93143247`, the `TAGS.md` commit that follows the `v5.105.2` tag. It was
  `origin/master` when this record was written, so pushing this branch to master is a
  fast-forward.
- Scope: one lane, `claude/project-thread-zb9zph`, as the owner set it on 2026-12-07 ("use
  your picks", then "yes to all" and "approved & proceed"): easy install before the
  10 December launch. The consent change and the Local Only toggle move to 5.105.4.
  - the source-install checker's key row is `MANUAL`, not `FAIL`;
  - a Download for Windows button and the unsigned-Setup warning in the README, with a README
    receipt rule for release-asset links;
  - Use this model also starts the bridge; Connect uses `$SYNAPSE_PORT`;
  - the panel opens itself on the first interactive launch (`uiready.py` hooks and
    `houdini/scripts/python/synapse_first_run.py`);
  - the Synapse shelf tab through a `shelfSetEdit` in `houdini/toolbar/synapse.shelf`;
  - Houdini 22.0.429 joins 22.0.400 as a tested build in Setup;
  - scout's per-build symbol table and `h22.0.429_symbol_table.json` (owner pick D,
    2026-12-07), after the first release-gate run on `c4af987f` found the phantom-API check
    refusing on 22.0.429; then, from the review round, Doctor's symbol-table row reading the same
    table and the first-run upgrade guard finding a source install's panel settings;
  - the release commit: VERSION and its propagation, the release text, this file and the
    current-release pointers.
- Read the exact list with `git log --oneline 93143247..HEAD`.
- Installer and `houdini/` changes are in scope this time: `git diff --stat v5.105.2 HEAD --
  installer/ houdini/`. Nothing under `packages/` changes.

## Evidence before the release commit

See [the release note's Evidence section](../../../docs/releases/v5.105.3.md#evidence). The
live runs (`first`, `second`, `first429`, `nopkg`, `c400`, `c429`, `cnopkg`, `e400`) and the
hython shelf probes are outside the repository, in `C:/synapse-build/rel-51053k/live/` on the
release seat.

## Gates

| Gate | State at the release commit |
|---|---|
| Stock suite on the release commit | not run yet |
| Seat suite under hython 22.0.400 on the release commit | not run yet |
| Seat suite under hython 22.0.429 on the release commit | not run yet |
| Production Setup built and qualified from the release commit | not run yet |
| Source archive `SYNAPSE-5.105.3-source.zip` built from the tagged tree, for the release page | not run yet |
| Tip review of the committed text | not run yet |
| Crux record | not written |
| Push to master (Gate C, owner) | not given |
| Tag and release page (owner) | not given |

## Open, for later releases

- An uninstall leaves an empty "synapse" shelf tab in the user's shelf settings.
- On 22.0.429 the LOP knowledge checks are skipped (their catalog is stamped 22.0.400), local
  and GPU render jobs need a 22.0.400 install (the render backend looks for its folder), and the
  Moneta native module stays off.
- On Houdini 22 builds other than 22.0.400 and 22.0.429 the phantom-API check refuses lookups.
- The Setup wizard still asks four questions before it installs; a one-page path is planned after
  launch.
- Setup is unsigned.
- The connect-time consent change and the Local Only toggle (5.105.4).
- 5.105.2's open items: a scripted `hou.exit()` still crashes with a client connected (and, in
  one 5.105.3 probe, from the panel's own PySide timer), and a quit cancelled at the save prompt
  leaves the server stopped.
