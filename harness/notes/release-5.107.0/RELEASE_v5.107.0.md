# SYNAPSE v5.107.0 release record

**Written before the release evidence.** When this record was written, 5.107.0
had no Setup, tag or hosted result. 5.106.0 stays the public release until the
release commit passes the checks below and the owner authorizes publication.

## Source

- Public branch baseline `ecbecc98` (5.106.0, closed).
- Last product commit `efb41979`. The release commit changes the version and release text only.

## Evidence required on the release commit

| Area | Evidence |
| --- | --- |
| Source | The full suite in the cloud and on Windows, compared with 5.106.0 by test name. |
| Houdini | The live tests without a window on 22.0.508 and 22.0.429, and one check in an open 22.0.508 window. |
| Windows | Setup built once from the clean commit, hashed and scanned. Fresh install, upgrade from 5.106.0, repair and uninstall in a sandbox, on both builds. |
| Hosted checks | All six jobs on the exact commit that gets the tag. |

No result in this file is offered as a pass for the release commit.
