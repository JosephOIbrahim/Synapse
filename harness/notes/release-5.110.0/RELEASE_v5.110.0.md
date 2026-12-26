# SYNAPSE v5.110.0 release record

**Written after publishing.** This record was added with the closing commit, so it isn't in
the tag.

## Source

- Public branch baseline `e0212a20` (5.109.0, closed).
- Last commit that changes product code: `02c9b148`. After it come the version commit
  (`7f97475a`), one line in the release note (`968c7a73`) and the review record.
- Setup was built from `b6217542`, the tagged commit.

## Evidence

| Area | Evidence |
| --- | --- |
| Source | The full suite on Windows, on the tagged commit. In the cloud, the full suite on a commit that differs in text only, compared by test name with 5.109.0. |
| Houdini | On 22.0.508: checks without a window and in an open window, on builds before the tagged commit. On 22.0.429: loading only. |
| Windows | Setup hashed and scanned. Fresh install, upgrade from 5.109.0, repair, failed install and uninstall with a test twin, 59 of 59 on both builds. |
| Hosted checks | All six jobs on the tagged commit, on master. |

The numbers, and what was not checked, are in [CRUX-RECORD.json](CRUX-RECORD.json) and
in the release page's `installer-verification.json`.

## Found before publishing

- **Microsoft Defender quarantined the test twin of 5.109.0's Setup,** which the upgrade test
  needs. It was a machine-learning verdict. The published 5.109.0 Setup scanned clean. The twin
  was built again from the same commit, scanned clean, and the upgrade test passed.
- **One cloud run of the panel tests crashed inside Qt,** in `test_single_window.py`. The cause
  isn't known. It was not seen again in the cloud or on Windows.

## Added to the note after the tag

The note inside the tag lacks two limits that are in the note on master: a render prepared for one
scene can be offered in another, and Defender may flag Setup. The release page was published with
both, the first in a narrower wording.
