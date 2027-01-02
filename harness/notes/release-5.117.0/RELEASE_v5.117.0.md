# SYNAPSE v5.117.0 release record

**Written after publishing.** This record was added with the closing commit, so it isn't in
the tag.

## Source

- Public branch baseline `002af16b` (5.116.0, closed).
- Setup was built from `8e2a82f8`, the tagged commit. Its last commit that changes product code is the repair of "no, the other one"
  and two overnight faults. After it come the version and release text and the review record.
- `427e977d` was the release commit before it and was never public. An independent reader found that lines such as "wrong exposure"
  undid a change without asking, and the tests on Windows failed in two places.
- `c9303cc1` replaced it and was never public either. Everything passed, but GitHub's checks would have failed: one test needed OpenUSD
  without saying so, and one limit of skipped tests was too low by one. The tagged commit has the same program.

## Evidence

| Area | Evidence |
| --- | --- |
| Source | The full suite on Windows, without PySide, and the OpenUSD tests, on the tagged commit. In the cloud with PySide on `c9303cc1`, and without it on the commit before the version text. |
| Houdini, no window | Overnight renders on 22.0.508, on `c9303cc1`, which has the same program. Undoing everything, approved settings, cameras and lights on 22.0.508 and 22.0.429, on earlier builds of this release. |
| Houdini window | Undoing everything and approved settings on 22.0.508, before the last repairs. |
| Local model | 48 requests about cameras and lights, beside 5.116.0, before the last repairs: 41 against 26. Two marks were missed by one: new lights 19 of 24, turned cameras 2 of 4. |
| Windows | Setup hashed and scanned. Fresh install, upgrade from 5.116.0, repair, refused install and uninstall with a test twin, 59 of 59 on both builds. |
| Review | AI readers only; no person has reviewed the code. The review record lists them. After it was written, one more AI reader read the last repairs and found no blocker. |
| Hosted checks | All seven jobs on the tagged commit, on master. All on the first try. |

The numbers, and what was not checked, are in the release page's `installer-verification.json`.
[CRUX-RECORD.json](CRUX-RECORD.json) has the review.

## Added to the release note after the tag

The last part of `docs/releases/v5.117.0.md`, "The final results", was on the release page from the start. The repo's note gets it
with this commit, so the copy inside the tag and Setup doesn't have it.
