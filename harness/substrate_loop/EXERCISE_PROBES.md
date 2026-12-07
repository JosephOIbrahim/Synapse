# Which probe would exercise each substrate

Decision 2026-12-07 16:37: a substrate stays closed until a scorecard probe
actually runs its code. The release gate (`release.EXERCISED_BY`) refuses any
target with no entry, with "not exercised".

---

## Moneta: open, once `recall_moneta` has run

`harness/scorecard/probe_recall.py --backend moneta`, the scorecard part
`recall_moneta`.

- Same recall questions as `recall`, with `SYNAPSE_MEMORY_BACKEND=moneta` and a
  scratch store, built by SYNAPSE's own selector (`store.SynapseMemory`).
- A jsonl fallback is refused, never scored.
- A profile hook counts calls into the moneta package, by phase (store, recall).
- Headlines: `recall_first_try_rate_moneta`, `false_recall_moneta`.

**Not yet run.** It needs the model, so it waits for a quiet machine.

---

## Hanish: closed

**Where SYNAPSE calls it:** `python/synapse/loop/hanish_worker.py`, reached
through `python/synapse/loop/worker.py` (`handle(request)`). It records one
forecast and one terminal observation per attempt, in an isolated worker.

**The probe it would need:**

1. Drive `hanish_worker.handle` over a fixed set of attempts: some ending OK,
   some failing, with a scratch ledger folder.
2. Score what Hanish gives back: forecasts recorded, outcomes resolved, ledger
   digests stable across two runs, and any `_Blocked` refusals.
3. Count calls into the `hanish` package during the capture step, the same way
   `recall_moneta` counts moneta.

**What is open:** which number is Hanish's required headline. Recall does not
touch Hanish, so `recall_first_try_rate` can never move for a Hanish change.
That is a decision, not a build step.

---

## Octavius: closed

**Where SYNAPSE calls it:** nowhere found. No `import octavius` in
`python/synapse`. Its target in `targets.json` has no `import_name` or
`downstream_pythonpath`, so the scorecard cannot even import a candidate.

**What it would need, in order:**

1. A SYNAPSE call site, or a decision that Octavius is scored on its own.
2. Its import layout settled (`src/__init__.py` today, package name unclear).
3. `import_name` and `downstream_pythonpath` in `targets.json`.
4. A probe that runs that call site and counts calls into the package.
5. A required headline from that probe.

TBD until step 1 is decided.
