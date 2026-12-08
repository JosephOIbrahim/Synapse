# Release record — v5.105.4

**Prepared 2026-12-07. This record describes the state at the release commit that carries
it: before the release gate's runs on that commit, the tip review, the crux record, the
push, the tag and the release page exist.** The Gates table is authoritative for that
snapshot and for nothing later. Once the crux record, the tag and the page exist, its open
rows are superseded, and the tag is the authority.

## Candidate

- Base: `4366ce99`, the `TAGS.md` commit that follows the `v5.105.3` tag; `origin/master` when
  this record was written.
- Scope: one lane, `claude/project-thread-h3awd3` at `13e2e151` (forked at `f21d30de`), the
  custom-model latency fixes. Joe answered "2. yes" (Gate C for it, landed on top of 5.105.3)
  on 2026-12-07 at 15:51Z. It is merged with `--no-ff` as `f8b518da`; one file auto-merged
  (`handlers_solaris_graph.py`), and master's 76ec3dae framing and 2c5d0ffe quit fix survive.
- The release commit: VERSION and its propagation, the release text, this file, the
  current-release pointers, and one installer text (the getting-started page's Connect line,
  a NIT carried from the 5.105.3 text review).

## Gates

| Gate | State at this commit |
|---|---|
| Stock suite on the merge `f8b518da` | 14,380 passed, 0 failed (rel-51053k/suites/stock-land54-merge) |
| Release gate on this commit (stock, seat on .400 and .429, Setup, legs A-D, installer tests) | open |
| Crux review | open |
| Gate C push | open; Joe's 15:51Z yes covers the landing, the packet still goes to him first |
| Tag and release page | open |

## Open

- The PDG rollback fix is tested against fakes only.
- 5.105.3's limits carry over (22.0.429 LOP knowledge checks skipped, local renders need
  22.0.400, empty shelf tab after uninstall, unsigned Setup).
