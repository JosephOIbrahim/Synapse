# SYNAPSE v5.108.0 release record

**Written after publishing.** The earlier versions' records were written before
their evidence. This one was added with the closing commit, so it isn't in the tag.

## Source

- Public branch baseline `7d9d65c9` (5.107.0, closed).
- Last commit that changes product code: `2a150dba`. After it come the version, the
  help page, the release text and one fix in three test files.
- Setup was built from `9a657975`. The tagged commit `9442f69d` adds only the review
  record.

## Evidence

| Area | Evidence |
| --- | --- |
| Source | The full suite in the cloud and on Windows, compared by test name. |
| Houdini | Live tests without a window on 22.0.508 and 22.0.429, and nine checks in an open window on each. |
| Windows | Setup hashed and scanned. Fresh install, upgrade from 5.107.0, repair, failed install and uninstall with a test twin, on both builds. |
| Hosted checks | All six jobs on the tagged commit, on master. |

The numbers, and what was not checked, are in [CRUX-RECORD.json](CRUX-RECORD.json) and
in the release page's `installer-verification.json`.

## Found before publishing

A Windows run without PySide6 had one new failure. A test ran against another test's
stand-in for Qt when it should have skipped itself. The fix changed test files only,
and the affected runs were repeated before Setup was built.
