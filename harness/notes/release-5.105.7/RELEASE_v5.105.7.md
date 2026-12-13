# Release record — v5.105.7

**Prepared 2026-12-13. This record describes the state at the release commit that carries
it: before the release gate's runs on that commit, the crux record, the push, the tag and the
release page exist.** The Gates table is authoritative for that snapshot and for nothing later.
Once the crux record, the tag and the page exist, its open rows are superseded, and the tag is
the authority.

## Candidate

- Base: `47d47306`, the `TAGS.md` commit that follows the `v5.105.6` tag; `origin/master` when
  this record was written.
- Scope: `08f5f61d` (branch `claude/v51057-n2S-b`), 191 commits on `v5.105.6`. It is the
  post-suite core `80003b8f`, plus the menu read-back fix, 25 Local only commits and two
  conversation-restore patches. The release commit sits on it with linear history from the base.
- A second candidate (two further fixes) was measured against it on 2026-12-13 and not admitted:
  on the hold rule it had 20 better and 25 worse paired results. A wider result check for false
  "done" claims is held for a later release.
- The release commit: VERSION and its propagation, the release text, this file, the
  current-release pointers, README sections 02.7 and 02.9 and the What's new block. It changes no
  installer code: that change is already in `08f5f61d` (`installer/setup_cli.py`,
  `installer/synapse_setup/native_policy.py`, `installer/windows/Synapse.iss`). No change under
  `packages/` or `houdini/`. The maintainer gave the Gate C words for this release in the project thread on
  2026-12-13 at 20:49 UTC: release commit, push, tag and publish.

## Gates

| Gate | State at this commit |
|---|---|
| Full stock suite on `08f5f61d` | 15,922 passed, 0 failed (one run) |
| Seat suite on `08f5f61d`, hython 22.0.400 | 96 failed, 4 errors; 2 new against `91c74eef`, each passing 3 of 3 alone (one run) |
| Seat suite on `08f5f61d`, hython 22.0.429 | 98 failed, 4 errors, on a retry after an access-violation crash; 2 new against `91c74eef`, each passing 3 of 3 alone (one run) |
| Head to head with published 5.105.6, 36 requests per build, one run | median 30.4 s against 66.6 s; unfinished 9 against 10; 25-round stops 2 against 10; facts 48 against 40 of 144; false "done" claims 27 against 26 (a miss by one on the "no worse" condition) |
| Seat suites on the `v5.105.6` tag, both builds, per test id | running when this record was written; the release stops on any failure new against it |
| Release gate on this commit (stock, seat on .400 and .429, Setup, legs, installer tests) | open |
| Live panel check | not run when this record was written; recorded in the crux record as done or skipped, with the reason |
| Crux record | open |
| Push, tag and release page | open |

## Open

- False "done" claims: 5.105.7 does not reduce them.
- The tool gateway is off by default; the measured run did not use it.
