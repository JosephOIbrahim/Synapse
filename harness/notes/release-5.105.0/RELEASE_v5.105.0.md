# Release record — v5.105.0

**Prepared 2026-12-06. This record describes the state at the release commit that carries
it: before the release gate's runs on that commit, the tip review, the crux record, the
push, the tag and the release page exist.** The Gates table is authoritative for that
snapshot and for nothing later. Once the crux record, the tag and the page exist, its open
rows are superseded, and the tag is the authority.

## Candidate

- Base: `21afdb37`, the `TAGS.md` commit that follows the `v5.104.2` tag (`d4dbf13c`). It was
  `origin/master` when the release branch was made (fetched just before), so pushing this
  branch to master is a fast-forward.
- Scope: one lane, `claude/release-candidate` at `9b809b11` (24 commits), merged `--no-ff` as
  `8a9595ae`. The merge commit's tree hash equals `9b809b11`'s (`879a8ead`).
- Not in scope: the undo lane (`fix/undo-lane-a`), which an earlier plan named for this
  version. It is not merged, this release's text makes no new claim about SYNAPSE's Undo
  and Redo tools, and the owner's decision on it is asked with the push.
- Content, grouped by subject:
  - `e28d4c59`, `80c72fbf`: an APEX rig's graph read as nodes, wires and controls;
  - `00f69290`, `6b7ba783`: `synapse_add_explode_control`, and the panel worker's permission
    to call it;
  - `76ce7775`: recall by the artist's words, the short tool list for small windows, and
    `synapse_light_by_role`;
  - `206d4947`, `b78f55f0`: the window of a local custom endpoint, the 8,192-token tier, the
    light result's links block and the plain-text recall card;
  - `d257483d`, `12d91dd0`: the substrate loop and the scorecard (harness only);
  - `6abb4c44`, `6ed74467`, `18e6eaa1`, `4dbd0626`, `2937c599`: the fixes from five review
    passes, with `e5727856` (the loop's path fence) between the second and the third;
  - `ea263ad0`, `556b2336`, `d29d7ca2`, `eb89204d`, `e0c9df8a`, `7e501bf7`, `78a8826a`: the
    recall matcher rebuilt around a fixed case set;
  - `c2bbba6d`, `9b809b11`: every request fitted to the model's window;
  - the release commit: VERSION and its propagation, the release text, this file, the README's
    two bullets about the worker's builders, and a not-cleared line at the top of
    `harness/substrate_loop/README.md`;
  - after it: `9b1a808a`, the explode control's check of its own build, and the commit that
    corrects this text (see "After the release commit").
- Read the exact list with `git log --oneline 21afdb37..HEAD`.
- `git diff --shortstat 21afdb37 8a9595ae` gives 82 files changed, 16471 insertions and 359
  deletions. `scripts/product_surface.py --diff 21afdb37 8a9595ae` lists 27 shipped files:
  `mcp_tools_scene.py` and 26 under `python/synapse/`.
  `git diff --stat 21afdb37 8a9595ae -- installer/ packages/` is empty. The release commit
  changes no file under `packages/`, and under `installer/` only the text of
  `installer/README.md`, which Setup does not package.
- One of the lane's commit messages (`e28d4c59`) names the production rig it was measured on;
  `00f69290` refers to it without the name. History is not rewritten. No file this release
  adds or changes, and no release text, carries material from the product's film.

## Evidence that exists at this commit

**Merge check: the stock suite on `9b809b11`**, whose tree is the merged tree. The fenced
stock runner (kept outside the repository) refuses to run while a Houdini-class process runs,
requires a clean tree before and after, uses scratch HOME, TEMP, log, ledger and audit
folders and a dead WebSocket port, sets `SYNAPSE_JEV=off` and selects `-m "not live"`.
Python 3.14.2, `tests/`. The run's `stamp.txt` (the tree's local path removed), then the last
line of its log:

```
STOCK_START TREE=<omitted> HEAD=9b809b118905fbc287087bed5ac714f6ebf2494a AT=2026-12-06T14:03:25Z PY=Python 3.14.2
STOCK_DONE HEAD_BEFORE=9b809b118905fbc287087bed5ac714f6ebf2494a HEAD_AFTER=9b809b118905fbc287087bed5ac714f6ebf2494a EXIT=0 AT=2026-12-06T14:14:42Z
TREE_STATE_AFTER clean
= 14126 passed, 738 skipped, 11 deselected, 10 xfailed, 783 warnings in 659.24s (0:10:59) =
```

5.104.2's merge check on `724d766d` gave 13,515 passed and 735 skipped with the same runner
family.

An earlier run of the same suite on `c2bbba6d` gave 2 failed and 1 error: the except ratchet
(a broad `except` in the provider), a worker constant another test compiles on its own, and
the tree-unchanged check, because the tree was edited while the suite ran. `9b809b11` fixes
the first two; the run above was left alone.

**The window fit** (`c2bbba6d`, `9b809b11`).
- `tests/test_history_fits_window.py`: 70 cases. The worker tests compile the worker's own
  methods and run the real loop against a stand-in service that counts tokens and refuses
  with the llama.cpp error shape.
- Wrong versions: 31 single-edit wrong versions of the change, each applied to a copy of the
  tree whose unchanged baseline passes; each failed the file. Two earlier attempts at this
  check were void, because their baselines were red.
- Two independent read-only challenge rounds. Round 1 refuted the first version (an estimate
  alone overflows on dense text; a not-yet-loaded model's default cut history; the newest
  result was shortened). Round 2 found no request the fit turns into an invalid conversation
  in 6,000 random conversations, and five behaviours to correct, fixed in `9b809b11`.
- **These two commits were written after the five review passes and were not covered by
  them.**

**Five review passes** over the commits after `6b7ba783` up to `12d91dd0`, plus each pass's
fixes. They did not read the four APEX commits (`e28d4c59`, `80c72fbf`, `00f69290`,
`6b7ba783`), which come before that range; see "After the release commit". Independent
reviewers by role, each finding checked by a second reader before a fix. Confirmed findings
per pass: 16, 17, 16, 17, then 4 blockers. From pass 5 on, only blockers were fixed, and each
blocker fix had its own refuter. The recall matcher then went through further refuter rounds
until the fixed case set (281 cases) and a stopping rule were agreed; the limit that rule
accepts is in the notes.

**A check in a Houdini window**, 2026-12-06, Houdini 22.0.400, one Windows seat, a Setup
payload built from `9b809b11`, the panel on a local custom model (llama.cpp, a 16,384-token
window). Driven through the panel's own prompt box. Sources: the seat's usage ledger, its
log and the stored conversation; none is in the repository.
- Task A, a plain request for a light: 10 rounds between 6 and 189 s each, 14 tool calls,
  848 s in all; ended at the turn's time limit, which is checked between rounds. The model chose the general graph builder and parameter tools.
- Task B, light by role on that stage: the tool refused twice, because task A had already
  made `karma_settings` and `OUTPUT`. 10 rounds, 852 s; ended at the time limit.
- The scene was reloaded with changes discarded. Task C, light by role on the clean stage:
  completed in 9 rounds and 429 s; the tool's result recorded execution path `mcp`, fidelity
  1.0 and a held undo group, and the rule was stored as a decision.
- Task D, a "why" question in the same session: completed in 2 rounds and 27.5 s, one
  `synapse_recall` call, found, answered with the rule typed in task C.
- Across the four tasks, 31 model requests: none was refused for size.
- The scene was closed without saving.

The first attempt of this check, on a payload built from `78a8826a`, failed after the build:
an inspect result of about 32,000 characters made the next request 20,023 tokens, and the
service refused it and every later request.

**On the edited tree, before this commit**, Python 3.14.2, scratch HOME, TEMP and log folders:
- `scripts/sync_version.py --check`: `canonical=5.105.0  verdict=PASS`.
- One pytest run of `tests/test_readme_receipt.py`, `tests/test_help_page_honest.py`,
  `tests/test_help_pages_older_honest.py`, `tests/test_sync_version_help_page.py`,
  `tests/test_phase0c_doc1_version_conformance.py`, `tests/test_help_archive.py`,
  `tests/test_xref_help.py`, `tests/test_w4_help_build_param.py`,
  `tests/test_tag_release_crux_record.py`, `tests/test_phase0c_doc1_toolcount.py`,
  `tests/test_installation_setup_wording.py`, `tests/test_reach_public_agreement.py`,
  `tests/test_pass7_per_agent_and_canonical.py`, `tests/test_router_internals.py`,
  `tests/test_needs_houdini_marker.py`,
  `tests/test_harness_githooks.py::test_release_card_step_13_names_the_gate`,
  `harness/substrate_loop/tests` and `harness/scorecard/tests`: 314 passed, 4 skipped.

**Not checked.**
- The explode control and the rig read in a Houdini window through the panel.
- Ctrl+Z on a light-by-role or explode build in a Houdini window; one undo is tested under
  hython only.
- Light by role and recall in a window with any model other than the one above.
- macOS and Linux: CI runs after the push.
- The release gate's runs on this commit (see Gates).

## After the release commit

Written on 2026-12-06, in the commit that follows the release commit and the first crux
record.

- **A correction.** The release commit's text, and the first crux record (`091aa241`), said
  or implied the five review passes covered the APEX commits. They did not. This text is
  corrected here, and the crux record is replaced in the commit after this one.
- **The four APEX commits were then reviewed** by one independent read-only reviewer. It
  found one fault that had to be fixed before release: `add_explode_control_core` checked the control it had just
  built against `read_graph`'s `controls` list, which is cut to 120 names in node order.
  The new control is the last one, so on a rig with 120 or more controls a good build was
  withdrawn with "the explode control is not in the rig". The node was taken out and the
  wires put back each time. Where the node already existed and the rig later had the
  control past the 120th name, a second call reported `control_listed: false`.
- **The fix** is the commit before this one, `9b1a808a`: `apex_graph.has_control` reads the node rows,
  and both checks use it. `read_graph`'s output is unchanged. Ten test functions at the
  end of `tests/test_apex_explode_tool.py`; three of the first five failed on the old code
  for the stated reason, and the other two guard against over-correcting.
  Five wrong versions (a larger cap, skipping the check when names were left out, matching
  the name without the tag, never checking, reading without node rows) each failed a test.
  A second independent reviewer then challenged the change: it found no wrong answer and
  two gaps in the tests (`control_listed` was pinned only as true; the control was only
  ever the last node). Both are closed by the last five of those test functions, and
  `has_control` now takes the tag only from a list or a tuple. Its other points predate the
  change: a rig fewer than five nodes below the read ceiling is withdrawn (now in the notes'
  limits); a
  failed tag read looks like a missing control; a panel reader module with no production
  caller shows at most 120 as a control count.
- **Left for a later release**, from the same review: a second call finds its node only
  among the packer's direct readers, so with another node placed between them it would try
  to build a second one; the wording of the withdraw message
  when a wire cannot be put back; that the unchanged result is decided by the node's marker;
  a packer with no readers keeping its display flag; bounds on the travel value; the rig
  read walking a large graph on the main thread; two APEX reader modules with no production
  caller; the handle's rest position being in world space.
- **Not signed off on its own:** the panel worker's permission to call the explode control.
  `python/synapse/panel/worker_policy.py` says so beside the entry. It is the owner's decision and is asked
  with the push.
- **The gate's runs** (stock, seat, installer tests, archive audit, Setup build and
  qualification) are made again on the commit that carries this section, after it exists,
  and not on the release commit. Their figures go in the crux record that replaces the
  first one; it is the only file that states them. Everywhere else in this file, "this
  commit" means the release commit, and the rows of the Gates table below describe the
  release commit as it was written.

## Review

- **Release text:** read-only review rounds on the tree plus this text. The text is
  committed only after a round finds no FIX. The Gate C packet, kept outside the repository,
  names the rounds and their findings.
  - Round 1: FAIL, 13 FIX and 12 NIT. Among them: the notes said a name is answered by
    "every one of its parts", where the parts must be whole words side by side; a README
    sentence said no builder runs model-written code, which is false for the two graph
    builders; the notes said history is cut only to a reported window, where the model table
    and `OLLAMA_CONTEXT_LENGTH` also set one; the per-round time did not match this record;
    five limits in the code were missing from the notes. All are fixed in this text.
  - Round 2, a second reviewer: FAIL, 5 FIX and 12 NIT. The notes implied the five review
    passes covered the recall rebuild; "two such turns" described one turn; the per-round
    time still differed from this record by a second; the changelog kept the
    reported-window wording; the loop README's new line contradicted its opening paragraph.
    All five are fixed in this text.
  - Round 3, the second reviewer again: FAIL. The five confirmed fixed; 1 FIX in a sentence
    changed in round 2 ("every light is a rect light", where the fill is a dome light),
    fixed in this text.
  - Round 4, the same reviewer, on the sentences changed after round 3: PASS, no FIX.

## Gates

| Gate | State at this commit |
|---|---|
| Merge check, stock suite on `9b809b11` | 0 failed (14,126 passed) |
| Window check | passed on a payload built from `9b809b11` (see above) |
| Release-text review | rounds before this commit; committed only after a round with no FIX |
| `TAGS.md` | not in this commit. Card step 23 updates it in its own commit after publish, with its own Gate C push |
| Current-release lines of `INSTRUCTIONS.md`, `docs/index.md` and `docs/studio/UPGRADE.md` | not in this commit: each still names 5.99.0 |
| Stock suite on this commit | not yet: after this commit |
| Seat suite on this commit (hython 22.0.400) | not yet: after this commit, compared by failing test with 5.104.2's run |
| Installer unit tests on this commit | not yet: after this commit |
| Setup build and qualification (card 15-17) | not yet: from this commit, after it |
| Tip review of the committed text (card 18) | not yet: after those runs, the same -0500 day as this commit |
| Crux record `harness/notes/release-5.105.0/CRUX-RECORD.json` (card 19) | not yet: after the tip review |
| `scripts/tag_release.py --check-only` (card 20) | not yet: after the crux record commit |
| Push (Gate C), CI on the exact SHA | not yet: the owner's go on a shown packet |
| Tag, publish | not yet |
| Seat install of the published Setup | owner act, after publish |
