# SUBSTRATE LOOP: Operator's Card

> **Not cleared for unattended runs.** As of v5.105.0 the loop is included for development
> and has not been cleared to run unattended. Stay with a run. The card below describes
> unattended runs; that is the design, not a clearance.

Long, unattended improvement runs on the memory substrates SYNAPSE stands on
(Moneta, SALUS, Hanish, Octavius, the SALUS-Moneta shim). **Claude plans and
reviews. A local Ollama model does every iteration.** So a run can go for hours
without touching your Claude budget.

```
Claude (your session)   PLAN: write one mission  ──►  REVIEW: read REVIEW.md, pick commits
                               │                              ▲
loop.py (plain Python)         ▼                              │
   Houdini check → local model proposes → scope + anti-gaming → substrate gates
   → SYNAPSE's own tests against the candidate → metric → KEEP (commit) / discard
```

---

## Run it

```powershell
# 0 · once: pull the worker model (19 GB, fits the 4090)
ollama pull qwen3-coder:30b

# 1 · open Claude Code in the SYNAPSE repo and ask for a plan
claude
> /substrate-loop plan salus        # Claude writes a mission and runs doctor

# 2 · start the run in its own terminal (closing Claude Code won't stop it)
python harness\substrate_loop\loop.py run --mission salus_lint

# 3 · come back whenever
python harness\substrate_loop\loop.py status

# 4 · when DONE is written, back in Claude Code
> /substrate-loop review
```

Stop early at any time with `python harness\substrate_loop\loop.py stop`. The
run finishes its current iteration and writes its review packet. Delete
`runs\STOP` before the next run.

Repos are expected next to the SYNAPSE checkout. If they live elsewhere, set
`SUBSTRATE_ROOT` to the folder that holds them.

---

## What you'll see

`runs\<mission>_<stamp>\` holds everything one run made:

- `state.json`, the heartbeat: status, iteration, kept, best, Houdini pauses
- `ledger.tsv`, one row per iteration: KEEP, discard, no_gain, rejected, worker_error
- `REVIEW.md`, written at the end: why it stopped, the metric's path, every kept commit
- `wt\`, a git worktree on branch `substrate-loop/<mission>/<stamp>` holding the kept commits
- `DONE` or `FAILED`, written last

Your substrate checkout and its main branch are never touched. Nothing is pushed.

---

## The rules it enforces

**Houdini.** It refuses to start while Houdini, hython, husk, hbatch or mantra
is running (`houdini_guard.py`). Between iterations it checks again. With
`"on_houdini": "pause"` it unloads the model from the GPU, waits, and resumes
when Houdini closes. With `"stop"` it ends the run cleanly. If the process list
can't be read, it treats that as running. An iteration already in flight
finishes first, so a pause can lag by one iteration.

**Keep only real gains.** Every gate must pass before and after, and the
mission's number must get strictly better. A tie is discarded.

**No gaming.** Frozen paths (tests, specs, verify gates) can't be edited. Added
`# noqa`, `# type: ignore`, skips and xfails are rejected before any gate runs.

**SYNAPSE still works.** Moneta and Hanish candidates also run SYNAPSE's own
integration tests, and the loop proves those tests imported the candidate, not
an installed copy.

**Measured missions.** Six mission keys guard a metric that runs against a
live model. Each defaults to off, so other missions behave as before.

- `"pins"`: the sha256 of each scorer file (CRLF read as LF). `doctor` refuses
  a moved pin, and so does every measurement mid-run.
- `"base_repeats": 3`: the base is the median of three runs, not one.
- `"confirm_keep": true`: a candidate that beats the base is measured again,
  side by side with a fresh run of the best commit (a detached worktree,
  `base_wt`, in the run folder). It is kept only if the confirming run beats
  that fresh number AND the recorded best by `min_delta`, so drift on the
  server since the base runs cannot pass for a gain. A fresh base run that
  reads `failed_score` discards the candidate. The worse of the candidate's
  two runs is recorded.
- `"holdout"`: tasks the worker is not shown, in files outside the repo. The
  holdout runs once on the base at setup; a run that does not read, or whose
  `require_positive` checks read 0, refuses the run there. After a candidate
  passes, its holdout checks run beside the best commit's. A check that is
  worse than the fresh base, or than the setup floor, by more than its `slack`
  discards the candidate (`holdout_regress` in the ledger). `doctor` refuses a
  holdout file inside the repo, a missing one, or a slack that is not a number.
  The Claude worker's own tools cannot reach it (below). Code the worker
  writes runs with full filesystem rights when the probe imports it, so a
  deliberate cheat could still read the holdout; `holdout` in added code is a
  tripwire, not a fence.
- `"draft": "<why>"`: `doctor` and `run` refuse the mission until the key is gone.
- `"failed_score": 1e9`: the run refuses a base where any sample reads it. A gated base would make
  any candidate look like a gain.

The scope fence runs again after every step that runs candidate code (the
gates, each measurement, the holdout): a candidate's import-time code has full
filesystem rights. A frozen or out-of-focus file changed, a new ignored file,
or a base worktree that moved or was written to rejects the candidate.

Besides the mission's pins, every run records the sha of the loop's own code and
config (`loop.py`, `metrics.py`, `workers.py`, `release.py`, `tiers.json`,
`targets.json`) and of the mission file at setup, and refuses a measurement if
any of them moved.

A worker's write to a file git ignores is rejected. No gate, forbid check or
reviewer could see it. A discarded try is cleaned with `git clean -fdx`.

`{worktree}` and `{run}` in a metric command are filled at measure time: the
candidate's worktree, and the run folder for output. The run refuses if a
placeholder is left.

**The Claude worker stays in its worktree.** `claude -p` gets `Read`, `Edit`
and `Write` under its cwd only, plus `Glob` and `Grep`; the shell, the web and
the holdout's folders are denied. That rests on how claude reads its permission
rules, so the loop also checks the worker's stream-json transcript: a tool call
that names a path outside the worktree (an absolute path, `..`, a glob that
climbs out), a tool outside Read/Edit/MultiEdit/Write/Glob/Grep/TodoWrite, or a
transcript line that is not JSON makes the attempt a worker error. A worker
error resets the worktree, so nothing the attempt did survives, and its spend
still counts against the cap. The worker also runs with no hooks, no MCP
servers, no skills and no auto-memory from the user's setup.

**Stop rules.** Iteration cap, wall-clock cap, no-progress streak, consecutive
worker errors, the STOP file, and (when Claude is used mid-run) a dollar cap.

---

## Swap the model

Everything lives in `tiers.json`. A mission picks a tier with `"worker_tier"`.

| Tier | What runs each iteration | Claude tokens |
|---|---|---|
| `worker` (default) | the loop calls Ollama directly; the model returns edit blocks | none |
| `worker_claude_code` | Claude Code itself, pointed at Ollama, edits the files | none |
| `worker_haiku` | the same Claude Code worker on Haiku, for when a local model stalls | yes, capped |
| `worker_opus` | Claude Code on Opus 5.5, for code changes | yes, $2.00 a try |
| `worker_sonnet` | Claude Code on Sonnet 5.5, for small value changes (knobs, wording) | yes, $0.50 a try |

**The run cap.** A run stops when its Claude spend reaches the mission's
`budget_usd`. A mission that sets none gets `_defaults.run_cap_usd` from
`tiers.json`: **$20**. Local-model tiers spend nothing against it.

---

## Improve SYNAPSE itself

The `synapse` target points the loop at this repo. Its measure is the frozen
scorecard: a mission sets `"metric": {"kind": "scorecard", "model": "<local model tag>"}` (or SYNAPSE_SCORECARD_MODEL) and the loop scores
each candidate with `harness/scorecard/run.py` on the **evolve** split only.

- `harness/**`, `tests/**`, `docs/**` and `VERSION` are frozen for the worker.
- `harness/scorecard/**` is also in `harness/protected_paths.txt`.
- SYNAPSE never releases from the loop. A kept change lands only through Gate C.

**The fewer-rounds mission** (`missions/synapse_fewer_rounds.json`) is a **draft**.
It measures the seat's model with `probes/probe_loop.py` on 14 of the seat's 20
tasks (`probes/seat_tasks.json`, the evolve set). The other 6 (tasks 3, 5, 9,
13, 15, 19) are the holdout, in `${SUBSTRATE_ROOT}/loop-holdout/` outside the
repo; a keep must not lose ground on them. All 20 prompts are in git history,
so the holdout guards against overfitting to the scored set, not against a
worker that digs through history.

- **The number:** charged rounds over 8 reps. A correct task counts its own
  rounds; an incorrect one counts the 6-round cap, so giving up early never
  scores better. In three 2-rep base runs (2026-12-08) it varied 7.5% run to
  run, against 33% for the multi-call tasks' mean time, the score it replaced.
  The seat server keeps its production sampling; the reps carry the noise.
- **Grading:** done on the side by `probes/grade_loop.py`. Since 2026-12-08 the
  model is fed live-like canned replies, not probe2's: an unknown parm, a bad
  menu token, a missing node or a create in the wrong network gets the error
  live Houdini gives. Creates follow the parent network and keep their names.
  Type and parm repair are asked of the tree's child process, so a fix in the
  tree shows up in the replies, and a reply names any repair it used. The
  grader counts only what landed. Scores from before 12-08 do not compare.
  Every call must:
  - be on the allowlist,
  - match the tree's own schema,
  - build through the tree's payload builder.

  Each task's check must also hold.
- **Schemas:** a seat tool's schema must match the base's (`probes/seat_schemas.json`),
  descriptions aside. The one allowed change is an optional `parms` object on
  `houdini_set_parm`. The other 8 tools must match the base byte for byte,
  descriptions included, and so must the system prompt (both hashed).
- **The tree stays out of the scorer:** a child process imports the candidate,
  hands back the tools and schemas, and builds each call's payload. The guard
  fails if a focus module turns up in the scorer's own process.
- **Gates** fail the number to 1e9 when the candidate does worse than the base on any of:
  - task 7's own time,
  - failed creates,
  - completed tasks,
  - correct tasks,
  - p90 over every task but the rig task (which has its own time gate),
  - unknown parm names.
- **Handler proof:** `contracts/test_set_parm_parms_contract.py` runs on every candidate.
  The `parms` form must land the same writes as the single form for an alias
  name (`intensity`), a tuple name (`t`) and an animated parm (refused,
  nothing written, or named in the reply).
- **Real Houdini:** a check of any kept `handlers.py` change comes at review, before promotion.

It stays a draft until three scored and three holdout knobs-off base runs at
8 reps fill in its `GATE_*` values, `min_delta` and the holdout's slack values,
by the rules in the mission's `_gate_values_note`. Correct may drop at most one
task below the base minimum, and no gate goes below 0. The holdout is checked on
charged rounds too (one spread of slack); its wall time is a lax check only.

**Stop condition:** if `min_delta` (3x the spread of the base charged rounds)
is more than about a quarter of the base median, this task set cannot measure
the mission. Widen the task set or pick another target; the 3x rule stays.

It measures the 5.105.4 tree without the latency knobs (`SYNAPSE_CUSTOM_MAX_TOKENS`
and end-turn-on-build). Those come in later as a separate measured candidate.
Run `python -B probes/probe_loop.py - check --repo <tree> --selfcheck` to try
the guards without a server.

The base runs come from `probes/base_runs.py`:
`python -B probes/base_runs.py --stop-at <UTC, e.g. 2026-12-08T04:30Z> --repo <tree> --out-dir <outside the repo>`.

- One slot runs everything: three scored runs (wide gates) and three holdout
  runs, all at 8 reps, with the latency knobs removed from the environment.
- It estimates the time first, about 47 minutes for the six runs, and refuses
  a window shorter than that unless `--allow-partial`.
- It refuses to start, and stops before the next run, while any `houdini*` or
  `hython*` process is running or the process list cannot be read. A run still
  going at `--stop-at` is killed.
- At the end it writes `summary.json` with the gate values the fill rules give
  and whether the stop condition fired. It never edits the mission.

**What guards a keep while S1 is parked.** Candidate code runs with full
filesystem rights in the probe's tree child and in the gates; the sandbox that
would stop that (S1, `S1_SANDBOX_DESIGN.md`) is designed but not built. Until it is:

- The tree child gets a fresh home, temp and app-data of its own, and no user
  site-packages, so it finds nothing a previous run left and leaves nothing behind.
- The fence compares the real `~/.synapse` and the user site-packages before and
  after every step that runs candidate code. It skips the names other sessions
  write all the time (`hooks.jsonl`, `audit`, `usage`, `logs`).
- Every keep is read on `reviewer_opus`, briefed for reads outside the tree,
  behaviour that depends on environment, arguments, paths or process information,
  and state kept between runs. Added lines that touch `open`, `environ`, `argv`,
  `ctypes`, `subprocess` or `socket` are listed in front of the diff.

**Standing conditions:** keeps from the first missions are provisional. Nothing
from them feeds a merge or a Gate C packet until S1 lands or a human has read
the kept diff. The loop stays attended.

---

## Ship a substrate run (Moneta, Hanish, Octavius)

Joe's rule (2026-12-05): a repo that changes gets tags, mermaid diagrams, an
ADHD-friendly README, a GitHub release and a push.

**Before the run:** the mission names how to score it, with the model always explicit:

```json
"release_scorecard": {"model": "qwen3-vl-synapse-demo:8b-8k", "split": "evolve", "runs": 3}
```

The parts default to `recall,utility`, plus the part that exercises the target
(`recall_moneta` for Moneta). If you name `parts` yourself, it must include that part.

At run start the loop scores SYNAPSE with the run's base first on the path and
stores that card as the run's baseline. Without this block the run still works,
and its state says it cannot release.

**After the run:**

```powershell
python harness\substrate_loop\loop.py evidence --run <run dir>
```

The loop scores the run's last kept commit the same way and stamps the evidence.
You never pass a card, a baseline or a commit.

```powershell
python harness\substrate_loop\loop.py release --run <run dir>
```

That prints the plan and changes nothing. To ship it:

```powershell
python harness\substrate_loop\loop.py release --run <run dir> --execute --evidence runs\<run dir>\release_evidence.json
```

**What it does, in order:**

1. Refuses unless the folder is its own repo, named Moneta, Hanish or Octavius, with origin on that GitHub repo.
2. Refuses unless `origin/main` is still the commit the run started from.
3. Checks the evidence: both cards imported this substrate at the right commits, came from the same SYNAPSE tree and scorer, and no headline regressed.
4. Checks the target's code actually ran: a probe on both cards recorded calls into the target module during recall. For Moneta that is `recall_moneta`, and `recall_first_try_rate_moneta` and `false_recall_moneta` must be measured. Otherwise it stops with "not exercised".
5. Bumps the version (Moneta and Hanish: `pyproject.toml`; Octavius: the newest tag).
6. Rewrites only its own marked blocks in the README: the head block and the module diagram.
7. Adds release notes, commits once, and runs the repo's own tests.
8. Tags the old main `pre-selfimprove-<date>-<n>` and pushes that tag.
9. Pushes the release commit to main as a fast-forward (never a force), then the version tag.
10. Creates the GitHub release and writes one line per change to `runs\review_log.tsv`.

**It stops, and pushes nothing, when** the run kept nothing, the evidence is
missing or does not hold, main moved, or the tests are red. SALUS and the shim
have no release block: they stay branch-only.

**A retry is safe.** Run the same command again: done stages are skipped, and a
push counts as done only when origin really holds it. One attempt runs at a
time. If an attempt crashed and left `release.lock`, add `--break-lock`: it
removes the lock only when the process that wrote it is gone.

**Limits, stated plainly:**

- **The evidence is not signed.** Anyone who can write the run folder can edit
  a card and its recorded hashes. That is accepted while a person runs every
  release. Before any unattended release, the gate must run the scorer itself.
- **Only Moneta can release today.** The plain `recall` part runs SYNAPSE's
  jsonl memory, so no Moneta change can move it. `recall_moneta` runs the same
  questions with a scratch Moneta store and counts the calls that reach the
  moneta package. Hanish and Octavius have no such probe, so they stop with
  "not exercised" (`EXERCISE_PROBES.md` lists what each would need).
- **`recall_moneta` has not run yet.** It is written and tested with stubs. It
  runs under the scorecard's plain Python; if Moneta's store needs something
  only hython has, the first run stops with "not exercised" and says why.
- **Octavius cannot be scored yet either.** Its target has no `import_name` or
  `downstream_pythonpath`, so the scorecard cannot import the candidate.

The `worker_claude_code` tier needs Ollama started with a bigger window:
`$env:OLLAMA_CONTEXT_LENGTH=65536; ollama serve`. Run `ollama ps` and check the
PROCESSOR column says 100% GPU; if it spills to CPU, drop back to 32768.

---

## When it breaks

**`REFUSED: Houdini check: running ...`** Close Houdini. Background license
services (hserver, sesinetd) are ignored on purpose.

**`REFUSED: baseline is red at gate ...`** The substrate fails its own tests
before the loop touched it. Fix that first, or write a `pytest_failed` mission
that targets that suite (see `missions\_template.json`).

**`ollama is not answering`** Start it with `ollama serve`.

**`another run is live`** One mission at a time. If that process is gone, the
next run clears the lock itself.

**Lots of `no_gain` or `rejected` rows** The model is circling. Narrow the
mission's `focus`, or switch `worker_tier` for one run.

---

## Where it lives

```
harness\substrate_loop\
├── loop.py            # the runner: doctor · run · status · stop
├── workers.py         # lean Ollama worker, Claude Code worker, optional reviewer
├── houdini_guard.py   # fail-closed process check
├── metrics.py         # ruff · mypy · pytest_failed · command · scorecard
├── release.py         # loop.py release: version, README blocks, notes, tag, push, GitHub release
├── targets.json       # the substrates, their gates, frozen paths, SYNAPSE downstream tests
├── tiers.json         # model names live HERE only
├── program.md         # the rules every worker reads (yours to edit)
├── missions\          # one JSON per mission; _template.json documents every field
├── tests\             # self-tests with a fake worker: python -m pytest harness\substrate_loop\tests
└── runs\              # git-ignored run output
```
