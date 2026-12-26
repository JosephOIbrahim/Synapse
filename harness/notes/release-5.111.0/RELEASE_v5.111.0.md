# SYNAPSE v5.111.0 release record

**Written after publishing.** This record was added with the closing commit, so it isn't in
the tag.

## Source

- Public branch baseline `ccb22c12` (5.110.0, closed).
- Last commit that changes product code: `51044902`. After it come the version commit
  (`1f6d218e`), two limits in the release note (`99d60766`), a repair of the tests (`8aadb9a7`) and the review record.
- Setup was built from `50bc0e16`, the tagged commit.

## Evidence

| Area | Evidence |
| --- | --- |
| Source | The full suite on Windows and in the cloud, both on the tagged commit. In the cloud it ran with and without PySide. |
| Houdini | On 22.0.508: checks in an open window, on builds before the tagged commit. On 22.0.429: loading only. |
| Windows | Setup hashed and scanned. Fresh install, upgrade from 5.110.0, repair, failed install and uninstall with a test twin, 59 of 59 on both builds. |
| Review | An independent reader read up to `1f6d218e`. The two content commits after it, `99d60766` and `8aadb9a7`, were read by the coordinator only. No blocker in either. |
| Hosted checks | All six jobs on the tagged commit, on master. |

The numbers, and what was not checked, are in the release page's `installer-verification.json`.
[CRUX-RECORD.json](CRUX-RECORD.json) has the review.

**Not tested:** an upgrade from 5.109.0 or older.

## Found before publishing

- **The first Windows run failed 8 tests.** They needed PySide, which that Python doesn't have. In
  the cloud PySide was always there, so nothing showed. The tests now read what they check without
  it, and the whole release was built and tested again from the repaired commit.
- **The TOPs code is protected, and this release changes it.** The guard admits these texts of
  five files and nothing else. It stays on.

## Added to the release note after the tag

- **Part of a request is saved in the scene.** The tidy step writes the first 80 characters of a request in
  its note and in the network's user data. It was found in the code after the tag's commit was final, and
  is in 5.107.0 to 5.110.0 too. The release page has it from the start; `docs/releases/v5.111.0.md` gets it with this
  commit, so the copy inside the tag and Setup doesn't. The snippet that removes the words was run in
  Python of Houdini 22.0.508: deleting the notes alone left them in the saved file, the snippet didn't.
