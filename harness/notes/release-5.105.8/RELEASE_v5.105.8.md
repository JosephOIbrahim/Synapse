# SYNAPSE v5.105.8 release record

**Written before the release evidence.** When this record was committed,
5.105.8 had no artifact, tag, hosted result or licensed-seat pass. 5.105.7
stays the public release until the release commit passes the checks below
and the owner authorizes publication.

## Source

- Published 5.105.7 target `09ff514c88321b042d318423f68c921f1304b6a7`.
- Public branch baseline `58bbdf37a31f94e5f24959be1de5e456eccbe213`.
- Local parent `157acb15937cd3c559d2d6fc5f8c9984c9868413` retains the existing
  multi-shot literal quoting and tests. Public baseline comparison includes
  `python/synapse/server/handlers_tops/render_sequence.py`. The TOPs quarantine
  must be adjudicated against the actual public baseline. A green comparison
  against the local parent alone cannot close it.
- The owner ruled on 2026-12-20 that `157acb15` is the one `handlers_tops`
  exception for 5.105.8. Until this release is on public master,
  `tests/test_d_track.py::test_tops_path_untouched_green_at_head` is expected
  to fail against that baseline. The failure is accepted only when it names
  `render_sequence.py` alone and the blob change is exactly
  `4ae3213311eb3f1f16aa55b1453223b1a3f41d9c` to
  `92c3f9f5261d6d6e5a99cd654ce166f394d5134e`. Any other failure stops the
  release. The guard and its test are unchanged.
- The 5.105.7 panel is the starting point. This is a selection of defensive
  and receipt fixes with separate input checks, an Exposure value check and an
  installer path correction. The experimental lighting edit and UI expansion
  are excluded. See the [release limits](../../../docs/releases/v5.105.8.md#limits).

## Review and evidence required

| Area | Evidence required on the release commit |
| --- | --- |
| Input handling | Verify raw and encoded values, paths, callbacks, inactive recipes and TOPs controls. Keep the original protective changes. Hold for any unresolved security issue. |
| Panel | Use Send and Return for supported edits, read-only lighting questions, Exposure edits with a stated value, held steps, loss, retry and another target. Verify protected state, actual Undo and Redo, save and reopen on both builds. |
| Source | Run the isolated stock suite and supported seat suites. Record the complete commit, tree, version, command, host and result. Review every skip or failure. |
| Windows | Build once from the clean selected commit. Record the executable SHA-256 and verify that exact file. Test fresh Setup, real 5.105.7 upgrade, repeat, refusal and preservation, uninstall and 5.105.7 reinstall on disposable profiles. |
| Hosted checks | Require each of the six jobs, including both Windows jobs, on the same full commit. Reject stale, missing or unrelated runs. |

Unit controls on development files establish regression coverage only. Never
count synthetic registration changes as an installed upgrade or rollback.
No pre-commit result in this document is offered as a pass for the release commit.
