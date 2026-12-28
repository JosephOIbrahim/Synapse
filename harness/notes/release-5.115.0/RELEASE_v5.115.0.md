# SYNAPSE v5.115.0 release record

**Written after publishing.** This record was added with the closing commit, so it isn't in
the tag.

## Source

- Public branch baseline `5a988ebf` (5.111.0, closed).
- Last commit that changes product code: `2f305176`, the mesh check. After it comes only the review
  record, `1425f511`.
- Setup was built from `1425f511`, the tagged commit.

## Evidence

| Area | Evidence |
| --- | --- |
| Source | The full suite on Windows, without PySide, and in the cloud the way GitHub runs it, both on the tagged commit. With PySide in the cloud, on `2f305176`, whose code is the same. |
| Houdini | On 22.0.508: checks in an open window, on builds before the tagged commit. On the tagged commit's code: the mesh check on one heap of pieces, on 22.0.508 and 22.0.429. |
| Windows | Setup hashed and scanned. Fresh install, upgrade from 5.111.0, repair, failed install and uninstall with a test twin, 59 of 59 on both builds. |
| Review | An independent reader read the code up to `fde0bd94` and the mesh check in `2f305176`. The version commit and the test changes in `44d28ff9` were read by the coordinator only, as text. No blocker. No person has reviewed the code. |
| Hosted checks | All seven jobs on the tagged commit, on master, on the first try. |

The numbers, and what was not checked, are in the release page's `installer-verification.json`.
[CRUX-RECORD.json](CRUX-RECORD.json) has the review.

**Not tested:** an upgrade from 5.110.0 or older. The panel files that need PySide were not run again on the tagged
commit on Windows. No panel file changed since they last ran there.

## Found before publishing

- **A first try is on master without a tag.** `b150ac2c` passed six of seven checks. The Windows job with
  Python 3.11 failed twice on a test that compared the seconds of two mesh checks. No tag and no release was made from it.
- **While that test was looked into, a real slow case turned up:** thousands of pieces heaped on one spot. `2f305176`
  repairs it, and the test now counts comparisons instead of seconds.

## Added to the release note after the tag

The last five paragraphs of `docs/releases/v5.115.0.md` were on the release page from the start. The repo's note gets them
with this commit, so the copy inside the tag and Setup doesn't have them:

- a request with a word like "back" or "approved" can write a saved Exposure without asking
- a new decision can end an older one that still holds
- the mesh check was repaired
- one timed test was replaced
- this was the second try on GitHub
