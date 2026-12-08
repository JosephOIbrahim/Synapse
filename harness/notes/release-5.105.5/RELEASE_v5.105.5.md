# Release record — v5.105.5

**Prepared 2026-12-08. This record describes the state at the release commit that carries
it: before the release gate's runs on that commit, the tip review, the crux record, the
push, the tag and the release page exist.** The Gates table is authoritative for that
snapshot and for nothing later. Once the crux record, the tag and the page exist, its open
rows are superseded, and the tag is the authority.

## Candidate

- Base: `adc9641b`, the `TAGS.md` commit that follows the `v5.105.4` tag; `origin/master` when
  this record was written.
- Scope: one lane, `claude/project-thread-uisz97`, branched at `adc9641b`, so the release
  commit sits directly on it with no merge commit. The lane adds connect-time model consent
  and the Local only switch in the panel's More menu (`model_access.connect_consent_needed`,
  `model_access.set_local_only`, `SynapsePanel._offer_connect_permission`,
  `_local_only_state`, `_set_local_only`). Joe chose to build both before the 10 December
  launch; the version number and the separate release were the coordinator's call.
- The release commit: VERSION and its propagation, the release text, this file, the
  current-release pointers. No change under `installer/`, `packages/` or `houdini/`.

## Gates

| Gate | State at this commit |
|---|---|
| Consent tests | 40 passed (`tests/test_panel_session_consent.py`), mutation-checked; review fix adds the open-question rules race and release pins |
| Broad hermetic run on the lane | 6,791 passed, 0 failed, 1 error (load timeout in test_ws_disconnect_session_end.py; 21/21 three times alone). Earlier 3 failures fixed in `7234b109` |
| Real Qt, hython 22.0.400 | 77 passed, 2 failed (review fix tree); both fail the same on `adc9641b` |
| Release gate on this commit (stock, seat on .400 and .429, Setup, legs A-D, installer tests) | open |
| Crux review | open |
| Gate C push | open; needs Joe's own typed words on the packet |
| Tag and release page | open |

## Open for Joe at this commit

1. Switch placement: More menu (shipped) or the panel face.
2. Upgrade reset of Local only and saved permissions: stated as a limit (shipped) or the rules
   file moved out of the installed version first.
3. Engine switch and the restored model keep the per-task prompt (shipped) or also ask at that
   moment.

## Open

- The connect question has not run in a live Houdini session with a real cloud model.
- 5.105.4's limits carry over.
