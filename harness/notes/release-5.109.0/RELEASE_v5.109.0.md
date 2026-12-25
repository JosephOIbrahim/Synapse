# SYNAPSE v5.109.0 release record

**Written after publishing.** This record was added with the closing commit, so it isn't in
the tag.

## Source

- Public branch baseline `f4404987` (5.108.0, closed).
- Last commit that changes product code: `ec8b3c1f`.
- Setup was built from `01a0e612`. After it come one test file (`f5233547`) and the review
  record (`ec6125e3`, the tagged commit). Neither is in the payload.

## Evidence

| Area | Evidence |
| --- | --- |
| Source | The full suite on Windows, on the build commit. In the cloud, an earlier full run compared by test name with 5.108.0, then the files each change touches. |
| Houdini | Checks without a window on 22.0.508 and 22.0.429. Open-window checks on 22.0.508, on candidates before the last fix. |
| Windows | Setup hashed and scanned. Fresh install, upgrade from 5.108.0, repair, failed install and uninstall with a test twin, on both builds. |
| Hosted checks | All six jobs on the tagged commit, on master. |

The numbers, and what was not checked, are in [CRUX-RECORD.json](CRUX-RECORD.json) and
in the release page's `installer-verification.json`.

## Found before publishing

GitHub's checks failed on the first version of the release commit, `d03470a7`, before master
moved. Two causes, both fixed:

- **Python 3.14.11.** The line that names values that weren't set failed there. Houdini 22 runs
  Python 3.13, where it worked. Setup was built and tested again with the fix.
- **A test that left a timer running.** A minute later it broke an undo test on Windows. An older
  fault in the tests, not in SYNAPSE.
