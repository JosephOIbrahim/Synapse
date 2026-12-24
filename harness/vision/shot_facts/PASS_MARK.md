# Shot facts: pass mark

Written before the exam was run. The scenes and the key were made by a helper that was given
a brief and the bug list, and had not seen `python/synapse/sight/shot.py` or its tests. The
author of that file had not opened the key.

| Group | Scenes | Mark (from the 5.109 plan) |
|---|---|---|
| `false_reply` | 10, rebuilt from the text of the unaided test | All 10 contradicted: every fact in the key is stated |
| `planted` | 20, one fault each | 20 of 20 stated |
| `good` | 20 | No fault on any. "Could not tell" is counted and shown, not failed |
| `standin` | 10 | 10 of 10 named, with the right kind |
| `large` | 1, about 3,000 assets | Its key stated, no other fault |

- Run once. A miss stands as it is. A fix is then shown on these scenes as repaired, not as passed.
- If the key itself is wrong, that is said with the reason, and the first count stays.
- Time is given 30 s here and printed, because this computer is slower than the workstation.
  The limit in use is `SECONDS` in `shot.py`.
