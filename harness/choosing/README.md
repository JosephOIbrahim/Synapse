# Choosing test

**Question:** will the artist's small local model pick the right scene recipe, with the right values, from what an artist types? And does it leave recipes alone when none is wanted?

**Outcome:** the artist picks from a list in the panel; the model does not start recipes. After the first run came one round of clearer wording, tried on 30 practice cases (2f8d852b, Dec 23 2026). Each shape got 10 of 15 requests right where the same bar asks for 13, got none of the 3 materials, and built 2 of 15 near misses where 1 is allowed. The second scored run came with 5.107 (below) and missed the same limits, so by the test's own rule the list stays. The scored cases have now been used twice. A better model can take the test again.

**Status:** run twice on qwen4-houdini22-rd-v001. Neither shape passed either time.

First run, Dec 23 2026, with the wording at 7c50a391:

| | Limit | `baseline` | `shape_a` | `shape_b` |
|---|---|---|---|---|
| Requests right, of 120 | 102 or more | 0 | 75 | 84 |
| Near misses built, of 60 | 1 or fewer | 0 | 8 | 7 |
| Other wrong changes on near misses | 3 over baseline | 3 | 1 | 1 |

Second run, Dec 23 2026, with 5.107's wording at 884df19c. More requests right, but it still built setups nobody asked for:

| | Limit | `baseline` | `shape_a` | `shape_b` |
|---|---|---|---|---|
| Requests right, of 120 | 102 or more | 0 | 95 | 99 |
| Near misses built, of 60 | 1 or fewer | 0 | 7 | 6 |
| Other wrong changes on near misses | 3 over baseline | 3 | 2 | 2 |

The one round of better names and descriptions came after the first run. Its text follows the rules below, and the older material and role-lighting tools now point to the recipe. The scored misses had been read by then, in summary; it is tuned on the dev cases only.

It sends the panel's own request (small system prompt, 16-tool roster, scene lines) to the local model, 180 cases in three arms, and reads the first call that would change the scene. No tool runs. Houdini can stay closed. Like the panel, it leaves temperature and seed to the server unless `SYNAPSE_CUSTOM_TEMPERATURE` or `SYNAPSE_CUSTOM_SEED` is set, so two runs can differ by a few cases.

| Arm | What the model sees |
|---|---|
| `baseline` | today's roster, no recipes |
| `shape_a` | recipes inside `synapse_solaris_build_graph` |
| `shape_b` | recipes in a tool of their own |

## Run it on the PC

Start the model server as you do for the panel, with a 16,384-token window. From the repo folder, with the Python that runs the repo's tests:

```
python harness/choosing/freeze.py --check
python harness/choosing/run.py --dry-run
python harness/choosing/run.py --base-url http://127.0.0.1:8080/v1 --model MODEL_NAME --out choosing.jsonl
python harness/choosing/score.py choosing.jsonl --misses
```

Use the server's own address and model name; neither has a default. Add `--limit 5 --out try.jsonl` to the run for a quick try first. Ctrl+C is safe: the same command carries on where it stopped. Errors are asked again; timeouts are kept.

**Time:** 540 questions. `--estimate` gives a guess; `--estimate --out choosing.jsonl` uses the PC's own speed once a few are done. The PC is only needed to start it.

## Read the result

- **Requests right** needs at least 102 of 120. **Near misses built** may be at most 1 of 60. Other wrong changes on near misses may exceed the baseline's by at most 3.
- A right build followed by a second change in the same reply is `extra_change`, a miss.
- The last line gives the verdict, from the rule in `LIMITS.json`. The rule was written before any run.
- `wrong_value` is the one to look at first: the recipe would have built something the artist did not ask for. `invalid_value` would have been refused.
- `other_tool` means the model did the job another way. It counts as a miss.
- `baseline` gets 0 right by design. Compare its near misses and seconds with the two shapes.
- If neither shape passes, improve the names and descriptions once, using `--split dev` only, then run again. If that misses too, the artist picks from a list.

## How cases were chosen

A request is in the set when it asks for something new, one recipe does the whole job, and every value is in the words or the scene lines. For the rest:

1. A change to something that is already there is an edit, never a recipe.
2. A question, an opinion or a "not yet" gets words, not a build.
3. One light is not a rig. Another renderer, `/obj`, SOPs and image networks are not recipe jobs. The panel cannot render.
4. Two jobs in one message count only when the artist gives the order, or one needs the other. The first job decides the first call.
5. If two senior artists could disagree on the first move, the case is left out. "Add a rig and a camera" is out for that reason.

The three wordings of a request are plain, terse (slang or a typo) and indirect. A value the artist gave must arrive; a value nobody gave must not be invented unless the case lists it as free.

`cases_dev.jsonl` is for tuning. Never tune on `cases_scored.jsonl`. `freeze.py --reason "..."` makes a new freeze, and earlier results then no longer score.
