# SYNAPSE v5.116.0 release record

**Written after publishing.** This record was added with the closing commit, so it isn't in
the tag.

## Source

- Public branch baseline `4272afb6` (5.115.0, closed).
- Last commit that changes product code: `3a27c955`. After it comes the review record (`723950de`).
- `9e48c00a` stood on the public branch first, with all seven checks green. It was not released: a decided minus sign
  could get lost there. `cc77a874` and `b900bd66` were never public: in the first the digit in a light's name could be given as its
  value, in the second another light's level or an old value. `9bdbfbca` takes out the part that worked such values out.
- `15f614c9`, never public either, still sent the saved decisions along with each order. In a window a local model then set the
  key's intensity to a value decided for its exposure. That is a trial now, off by default. `4277a893`, not public either, still sent them with some orders that also held a question.
- Setup was built from `723950de`, the tagged commit.

## Evidence

| Area | Evidence |
| --- | --- |
| Source | The full suite on Windows, without PySide, on the tagged commit. In the cloud the way GitHub runs it, with PySide, and the OpenUSD tests, on the same commit but for two lines of one test. |
| Houdini, no window | Two Houdinis on one folder on 22.0.508, 22.0.429 and 22.0.400, with 5.115.0 beside it, on `b900bd66`: nothing that saves changed after it. |
| Houdini window | Saved decisions with a local model, on 22.0.508, on the tagged commit, and orders for the approved level and ten questions beside 5.115.0. The first pass of the questions missed its mark (9 right, 1 wrong); new marks were set, and three more passes met them. |
| Windows | Setup hashed and scanned. Fresh install, upgrade from 5.115.0, repair, refused install and uninstall with a test twin, 59 of 59 on both builds. |
| Review | Twenty-four reads by AI readers, one after the other, a read of the last plan, one of the code written for it, and 25 remarks of an outside review tool, each tried or read. The last seven came on the tagged commit and are not repaired; the release note names them. The repairs after the third and the sixth were not read again. No person has reviewed the code. |
| Hosted checks | All seven jobs on the tagged commit, on master. All on the first try. |

The numbers, and what was not checked, are in the release page's `installer-verification.json`.
[CRUX-RECORD.json](CRUX-RECORD.json) has the review.

## Added to the release note after the tag

The last part of `docs/releases/v5.116.0.md`, "The final results", was on the release page from the start. The repo's note gets it
with this commit, so the copy inside the tag and Setup doesn't have it. The limit about "back to the approved level" was corrected in the same way:
the copy in the tag says that the order sets a decided exposure, and in Houdini it was mostly refused.
