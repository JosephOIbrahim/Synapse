# SYNAPSE v5.105.9 release record

**Written before the release evidence.** When this record was committed, 5.105.9
had no Setup, tag or hosted result. 5.105.8 stays the public release until the
release commit passes the checks below and the owner authorizes publication.

## Source

- Published 5.105.8 target `8642bbc73b96556945f051e40c1d295db8747f1c`.
- Public branch baseline `5a51d831b09e42a2a5834c0a5c24183f48ebb263`.
- Release graph: `harness/release-5.105.9/graph.json`.
- The owner allowed the `handlers_tops` change for 5.105.9 only. Until this
  release is on public master, `tests/test_d_track.py::test_tops_path_untouched_green_at_head`
  is expected to fail against that baseline, for `render_sequence.py` alone.
- The owner allowed the render check's own five Python files in Setup:
  [ADR-0002](../../../docs/decisions/ADR-0002-retina-t1-optional-cuda-backend.md).

## Evidence required on the release commit

| Area | Evidence |
| --- | --- |
| Source | The full suite compared with 5.105.8 by test name, and GitHub's own test commands on a fresh clone. |
| Windows | Setup built once from the clean commit, hashed and scanned. Fresh install, upgrade from 5.105.8, repair and uninstall in a sandbox, on 22.0.508 and 22.0.429. |
| Hosted checks | All six jobs on the exact commit that gets the tag. |

No result in this file is offered as a pass for the release commit.
