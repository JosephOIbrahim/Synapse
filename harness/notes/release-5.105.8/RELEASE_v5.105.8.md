# SYNAPSE v5.105.8 local candidate record

**No release approval.** This source change carries no artifact, tag, hosted
result or licensed-seat pass. Keep 5.105.7 public until the exact candidate
qualifies and publication is authorized.

## Source

- Published 5.105.7 target `09ff514c88321b042d318423f68c921f1304b6a7`.
- Public branch baseline `58bbdf37a31f94e5f24959be1de5e456eccbe213`.
- Local parent `157acb15937cd3c559d2d6fc5f8c9984c9868413` retains the existing
  multi-shot literal quoting and tests. Public baseline comparison includes
  `python/synapse/server/handlers_tops/render_sequence.py`. The TOPs quarantine
  must be adjudicated against the actual public baseline. A green comparison
  against the local parent alone cannot close it.
- The 5.105.7 panel is the starting point. This is a selection of defensive
  and receipt fixes with separate input checks, Exposure refusal and an
  installer path correction. The experimental lighting edit and UI expansion
  are excluded. See [candidate limits](../../../docs/releases/v5.105.8.md#limits).

## Review and evidence required

| Area | Evidence required on the candidate |
| --- | --- |
| Input handling | Verify raw and encoded values, paths, callbacks, inactive recipes and TOPs controls. Keep the original protective changes. Hold for any unresolved security issue. |
| Panel | Use Send and Return for supported edits, read-only lighting questions, refused Exposure edits, loss, retry and another target. Verify protected state, actual Undo and Redo, save and reopen on both builds. |
| Source | Run the isolated stock suite and supported seat suites. Record the complete commit, tree, version, command, host and result. Review every skip or failure. |
| Windows | Build once from the clean selected commit. Record the executable SHA-256 and verify that exact file. Test fresh Setup, real 5.105.7 upgrade, repeat, refusal and preservation, uninstall and 5.105.7 reinstall on disposable profiles. |
| Hosted checks | Require each of the six jobs, including both Windows jobs, on the same full commit. Reject stale, missing or unrelated runs. |

Unit controls on development files establish regression coverage only. Never
count synthetic registration changes as an installed upgrade or rollback.
No pre-commit result in this document is offered as a pass for the candidate.
