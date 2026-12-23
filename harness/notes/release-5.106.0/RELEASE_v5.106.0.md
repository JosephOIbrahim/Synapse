# SYNAPSE v5.106.0 release record

**Written before the release evidence.** When this record was committed, 5.106.0
had no Setup, tag or hosted result. 5.105.9 stays the public release until the
release commit passes the checks below and the owner authorizes publication.

## Source

- Published 5.105.9 target `c4168342ef9f0f09ee3b43ea2ada703bb203d0b8`.
- Public branch baseline `ea949730`.
- The setup list and the receipts are off unless `SYNAPSE_SCENE_RECIPES=1`.

## Evidence required on the release commit

| Area | Evidence |
| --- | --- |
| Source | The full suite compared with 5.105.9 by test name, and GitHub's own test commands on a fresh clone. |
| Windows | Setup built once from the clean commit, hashed and scanned. Fresh install, upgrade from 5.105.9, repair and uninstall in a sandbox, on 22.0.508 and 22.0.429. |
| Hosted checks | All six jobs on the exact commit that gets the tag. |

No result in this file is offered as a pass for the release commit.
