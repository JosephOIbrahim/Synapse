# Pass mark for the picture checks

Written and committed before any check existed to run. `cases.py` holds the pictures, `exam.py` scores them.

## Two halves

- **Practice** (`cases.practice`): used while the checks are tuned. Its score proves nothing.
- **Exam** (`cases.exam`): other scenes, other seeds. Run once when the checks are finished. If it fails, the
  result stands and is reported; a fix is then scored on new seeds, and both scores are given.

The same author wrote the pictures and the checks, and they are generated. Real renders still count for more.

## The marks

| What | Pass |
|---|---|
| Planted faults, called by the right check | at least 90% |
| Planted faults where no check says anything (it looks fine) | at most 2% |
| Clean pictures with any false fault | at most 2% |
| Clean pictures with any "could not tell" | at most 10% |
| Real finished still given with `--clean` | no fault, at full and at half size |
| Real picture of an empty view given with `--empty` | called empty |
| Camera checks against OpenUSD's own frustum, 600 random set-ups | every one, outside a band of 1% around the edges |
| Every line | one sentence, at most 160 characters, says no cause |

"Could not tell" on a planted fault is not a pass for the first row, but it is not a miss either.
A known limit is not planted: pixels alone cannot see that a subject is missing from a busy background.
The camera check answers that one.
