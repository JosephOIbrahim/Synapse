# Release record — v5.105.6

**Prepared 2026-12-09. This record describes the state at the release commit that carries
it: before the release gate's runs on that commit, the crux record, the push, the tag and the
release page exist.** The Gates table is authoritative for that snapshot and for nothing later.
Once the crux record, the tag and the page exist, its open rows are superseded, and the tag is
the authority.

## Candidate

- Base: `0ceab037`, the `TAGS.md` commit that follows the `v5.105.5` tag; `origin/master` when
  this record was written.
- Scope: the seat-accuracy lane, cherry-picked in order onto the base as
  `claude/seat-accuracy-5.105.6-rc` (from `b1735e58`, `c403051e`, `b31b9048`, `23f5fa1f`,
  `f9b3aa75` on `claude/seat-accuracy-5.105.6`, without its merge commit), so the release commit
  sits on the base with linear history. The lane adds parameter-name repair
  (`python/synapse/core/parm_repair.py`), ranked not-found hints, and the `parms` form of
  `houdini_set_parm`. Joe chose this scope on 2026-12-08 ("Ship the checked fixes").
- The release commit: VERSION and its propagation, the release text, this file, the
  current-release pointers, README section 02.8. No change under `installer/`, `packages/` or
  `houdini/`. Joe approved this local release commit in the project thread on 2026-12-09.

## Gates

| Gate | State at this commit |
|---|---|
| Unit tests | 77 new at this commit, in two new files: `tests/test_parm_repair.py` (61), `tests/test_set_parm_batch.py` (16); 121 after the review fixes (98 + 23) |
| Full CPU suite on the candidate before this commit | 14,511 passed, 0 failed on `95e83fdc` (5.105.5's run: 14,434); the difference is the two new files |
| Live parm checks, headless hython 22.0.400 | 13 + 7 + 10 cases as expected, on `f9b3aa75` (same seven files) |
| Release gate on this commit (stock, seat on .400 and .429, Setup, legs A-D, installer tests) | open |
| Crux record | open |
| Gate C push | open; needs Joe's own typed words on the packet |
| Tag and release page | open |

## After this commit

The release review (crux record, three rounds) found defects in the parameter repair, fixed on
top of this commit in `e4631bf8`, `d7385667`, `adfbd963` and the commit after it; this commit's VERSION and
release text are unchanged by them except the release text's corrections. The release gate and
the live parm checks are recorded against the final fix commit in the crux record and the Gate
C packet, not here.

## Open

- The panel with a real model in a live Houdini session was not exercised.
- The live parm checks ran on 22.0.400 only; the release gate's seat suite covers .429.
- 5.105.5's limits carry over.
