# Release record — v5.105.2

**Prepared 2026-12-06. This record describes the state at the release commit that carries
it: before the release gate's runs on that commit, the tip review, the crux record, the
push, the tag and the release page exist.** The Gates table is authoritative for that
snapshot and for nothing later. Once the crux record, the tag and the page exist, its open
rows are superseded, and the tag is the authority.

## Candidate

- Base: `f21d30de`, the last of three README commits after the `v5.105.1` tag and its `TAGS.md` commit
  (`beb9bd4a`). It was `origin/master` when this record was written, so pushing this branch to
  master is a fast-forward.
- Scope: one lane, `claude/release-51052`, as the owner set it: only the view fix and the
  crash-on-exit fix. The two fix commits sit on `45b32e25`; a merge commit brings in
  `f21d30de`, then the release commit.
  - pane-shaped framing in `python/synapse/server/handlers_solaris_graph.py`, with three tests
    that fail on 5.105.1's code;
  - the hwebserver stops on `hou.hipFileEventType.BeforeQuit`
    (`python/synapse/server/hwebserver_adapter.py`), with `tests/test_hwebserver_quit_hook.py`;
  - the release commit: VERSION and its propagation, the release text, this file and the
    current-release pointers.
- Read the exact list with `git log --oneline f21d30de..HEAD`.
- No installer, package or `houdini/` change: `git diff --stat v5.105.1 HEAD -- installer/
  packages/ houdini/` lists only `installer/README.md`, whose text this commit changes.

## Evidence before the release commit

See [the release note's Evidence section](../../../docs/releases/v5.105.2.md#evidence). The
crash-on-exit runs (A-1 to A-6, B-1 to B-5) and their logs are outside the repository, in
`C:/synapse-build/rel-51052-gui/` on the release seat.

## Gates

| Gate | State at the release commit |
|---|---|
| Stock suite on the release commit | not run yet |
| Seat suite under hython on the release commit | not run yet |
| Production Setup built and qualified from the release commit | not run yet |
| Source archive `SYNAPSE-5.105.2-source.zip` built from the tagged tree, for the release page | not run yet |
| Tip review of the committed text | not run yet |
| Crux record | not written |
| Push to master (Gate C, owner) | not given |
| Tag and release page (owner) | not given |

## Open, for later releases

- A scripted `hou.exit()` sends no `BeforeQuit` and still crashes with a client connected.
- The node names a small local model invents (`lop_camera`, `lop_domelight`, `cam`) are refused,
  not mapped. The latency thread owns this for 5.105.3.
- Project-rules approvals are lost on every upgrade; moving the rules file was left out of
  this release by its scope.
- The connect-time consent change and the Local Only toggle (5.105.3 if not ready by
  9 December).
- Parameter-pane edits are not seen by the framing check, and other builders still select or
  set the display flag without it.
