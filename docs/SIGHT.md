# Sight: SYNAPSE looks at what a prompt changed (5.107)

The scene receipt says which nodes and parameters changed. Sight adds what that did to the picture:

> In the viewport, not a render: brighter on /World/chair, left of the picture (12% of it). No other clear change, specks aside.

and, just as useful, "No visible change in this view", when a prompt edited something that does not show.

**Status:** built, and tested on generated pictures and stand-ins only. The worker, the two benches and the frame compare have also run on the workstation, with a graphics card and with one pair of rendered sequences. The panel part has not run in Houdini; `harness/probes/sight_capture_probe.py` is the check for that. Off unless turned on.

## One turn

| Step | Where | What |
|---|---|---|
| 1 Before | Houdini, main thread | Ahead of the first call that can change the scene, recipes included: viewport pictures and the `View` they were taken from |
| 2 After | Houdini, main thread | When the turn closes: the same again |
| 3 Compare | OpenCV worker, its own process | Picture files in, one small JSON out: areas that differ, how, how much |
| 4 Name | Houdini, main thread | For each area, ask the viewer which prim is at up to 3 points (`hou.SceneViewer.locateSceneGraphPrim`), before anything else runs |
| 5 Tell | plain Python | Up to 4 lines under "In the picture", after the reply. They are not added to the conversation |
| 6 Next prompt | plain Python | One line of at most 240 characters goes with the artist's next message, among the scene facts |

One comparison per prompt. The turn runs off Houdini's main thread, so waits between pictures do not freeze Houdini.

## When sight does not answer

Each gives a status and a reason in plain words.

- **The viewer does not show the change** (`not_looked`): none of the changed nodes feeds the node on show.
- **The view changed** (`unclear`): camera, viewport size, frame, renderer, shown node's viewer, or display options differ. A prompt that moves the camera lands here, on purpose.
- **The viewport shows a rendering engine such as Karma** (`not_looked`). A picture could start or restart a render.
- **Manual update, playback, no window, no visible Scene Viewer, or a render running** (`not_looked`).
- **The picture had not settled** (`unclear`): textures, shaders or the viewer were still loading.

## Telling change from noise

- The viewport picture leaves out handles, guides and selection highlight (`beautyPassOnly`), has the viewport's own shape, and is saved without loss.
- **Two pictures at each end**, a quarter of a second apart. If a pair differs, a third and fourth are taken; if they still differ the answer is `unclear`. Each pair also measures the noise.
- Something that differs but is too small to be sure of is `unclear`, never "no change".
- Renders are noisy: pixels are averaged in blocks, and noise is measured from the pair itself. Too much of it to rule out a light change of about 10% is `unclear`, never "no change".

## What it may say

- What the pictures show, never what caused it.
- "No visible change in this view", never "nothing changed".
- Every viewport line says it is the viewport and not a render. Stops are given for renders only.
- A prim is named only if it exists in both readings of the scene. Where the shape changed, it says what is visible there now.

## Renders

When a render finishes through SYNAPSE's chat, a copy is kept for this Houdini session (newest 6, at most 2 GB, deleted on exit). The next one is compared with it only if the scene file, render node, camera, camera position and lens, frame, size and render settings are the same. The line says which render it was compared with. No render is ever started for this.

## The next prompt

"That's too bright, bring it back halfway" needs to know what the last change did. `last.context_line()` gives the newest look, viewport or render, as one line with its time. It says where and which way, and by how many stops for renders. The parameter values to go halfway between come from the conversation and the receipt.

The line is dropped when a later turn changed the scene and nobody could look, when a turn was stopped, and when another scene opens. An answer that measured nothing is never passed on.

Whether it helps a small model or makes it repeat the line as its own claim has not been tested.

## Checking one picture

Comparing says what changed. These checks say whether a picture is any good to look at. **They are built and tested, and nothing in the panel calls them yet.**

| Asked of | Check | A fault when |
|---|---|---|
| The scene | camera, in view | The camera is missing, or the subject is behind it, outside the frame or cut off |
| The scene | clipping | Near or far clipping cuts the subject away. The line gives both distances |
| The scene | lights, materials | Nothing has a material. Lights still at default brightness are "may be meant" |
| The picture | empty | Only a plain background shows |
| The picture | dark, blown out | Nothing can be made out, or most of it is white |
| The picture | noise | Renders only: grain over much of the lit parts |
| The picture | subject | Nothing stands out where the scene says the subject is |

- The scene is asked first, because it knows why. `framing.see(stage, camera, subject=...)` needs no OpenCV and reads a stage the caller already has.
- The picture checks run in the worker, op `check`: `retina_worker.run_check(picture, roots=..., mode=...)`. `framing.subject_box` tells it where to look.
- Every answer is ok, fault or could not tell. `words.check_lines` writes one plain line for each that isn't ok.
- They measure. They don't know what a bottle is, or whether a shot looks good.
- Limits: another object in front of the subject is not noticed, a subject missing from a busy background is only found through the scene, and a subject on pure white always gets "may be meant" for its white.
- The pass mark was written first: `harness/vision/picture_checks/PASS_MARK.md`. Its one run is in `result.json`. The same author wrote the test pictures and the checks, so real renders have the last word.

## The shot, read from the scene

After a change in Solaris, by the model or typed, the receipt says what the scene now
holds. It reads the USD stage on display, so it needs no picture and no OpenCV, and it is
on from the start. `SYNAPSE_SHOT_FACTS=0` turns it off. `sight/live.py` finds the stage, `sight/shot.py` reads it, `words.shot_lines`
writes it.

- Every object: with a material, without one, or with one that has no shader.
- What the camera sees, what is out of view, what clipping cuts, and what it removes whole.
- Where each light points, and which face away from every object.
- Object names are in quotes, because an object can be called "nothing".
- What is shown by a stand-in: a box, a proxy, or a payload that is not loaded. All of them count as objects; the line also says how many could be checked. A proxy with the real shape beside it is not a stand-in: one made for renders, or one that fills about the same space.
- While a payload is not loaded, "no camera" and "no light" are said only of what is loaded.

These are facts, not faults: an object out of view may be meant. One short line of it
stands under the turn's count of changes. The model is not told.

It is not read while Houdini is on manual update, or when the displayed node has an
error. Reading the facts stops after 2 seconds and then says it could not tell. Asking
Houdini for the stage can make it cook, and that has no limit, but it counts: after two
reads over a second in all, it stops for the session. Whether one object hides another is
not looked at, nor are a camera's extra clipping planes, or lights inside copied objects.
A mesh that is smoothed at render is looked at as it is before smoothing, which is a
little larger.

## A run of frames

`run_sequence` in `host/retina_worker.py` does one job over up to a whole sequence in one
worker: `change` compares each frame with the same frame from before, `fireflies` counts
them. Frames that are missing or can't be read are named. The words say from which frame
on the pictures differ, and where most. Nothing in the panel starts it yet.

`harness/vision/sight_bench/sequence_bench.py` times the card against the processor on 48
frames at 3840x2160, loading included. The card has to be 1.5 times faster to be used.
On an RTX 4090 it was 3 times faster at fireflies and no faster at comparing. A 4K firefly
frame needs 2 GB of the card free, half of it left for other programs; below that the CPU does it.

## CPU and GPU

- **Viewport pictures are compared on the CPU.** They are about half a million pixels, and starting CUDA costs more than comparing them.
- **Two renders are compared on the CPU** up to 4K, and on the GPU from about 13 million pixels, when the worker's OpenCV is a CUDA build and the card has room, else the CPU. The answer says which.
- **The checks on one picture** use the CPU below 22.5 million pixels.
- Both lines were measured on an RTX 4090 with a model loaded, for a worker that starts anew each time, which is how SYNAPSE runs it. Starting CUDA is what costs. A worker that stayed open would gain from under a million pixels, and would hold card memory between prompts.
- `harness/vision/sight_bench/README.md` has the times, uploads and start-up included.
- One worker run per comparison, so nothing stays on the card between prompts.
- **Free memory is read from NVIDIA's driver**, which counts every program on the card, and not from OpenCV, whose number was 16 GB where the driver said under 4. The card is used only when the job fits and 1 GB stays free for a render, the viewport or a local model. A number that can't be read counts as no room. If memory runs out all the same, the CPU does that picture and the answer says so.
- **Runs of frames:** fireflies go to the card. Comparing stays on the CPU below 13 million pixels: with one process and 8 threads, as SYNAPSE runs it, the card took 5.9 s against 9.6 s for 48 frames at 4K (one try each), but each side's best setup took 5.4 s. Four seconds a run is not worth taking memory from a render or a model.
- No OpenCV or NVIDIA file is in the repo or in Setup. OpenCV never loads inside Houdini.

## Limits

- Pictures are at most 960 px on the longest side. Time is measured inside Houdini's main thread, not while waiting for it. Over 1,500 ms twice, sight turns itself off for the session and says so once.
- Worker: 10 s for viewport pictures, then `unclear`.

## Privacy

Pictures stay on this computer, in a private temp folder. Only the last comparison is kept. No model gets a picture. The one line above goes wherever the artist's next message goes, like the selected node's name.

## Turning it on

`sight.settings`: `status()`, `turn_on(python="")`, `turn_off()`. SYNAPSE never searches for a Python: the artist names it, sight starts it once to check that OpenCV, NumPy and OpenImageIO load and whether it can use the card, then remembers it. The firefly check uses the same Python, and says once per session, after a render, when it is off. `SYNAPSE_RETINA_WORKER_PYTHON` still works and wins.

## Who owns what

| Module | Job |
|---|---|
| `sight/contract.py` | Shared shapes. Start here |
| `sight/viewport.py` | Takes the pictures, says whether two views match, names what is at a point |
| `sight/turn.py` | One turn from start to finish. `TurnSight` is what the panel calls |
| `sight/words.py` | Writes the lines |
| `sight/last.py` | The newest look as text, for the next prompt and for "what changed in the picture?" |
| `sight/renders.py` | Keeps the last renders and pairs them |
| `sight/settings.py` | On, off, and which Python |
| `retina/change_scan.py`, `retina/change_cuda.py` | The comparison, CPU and GPU. Worker only |
| `sight/framing.py` | What a camera can see, asked of the stage |
| `retina/picture_checks.py`, `retina/picture_cuda.py` | The checks on one picture, CPU and GPU. Worker only |
| `host/retina_worker.py`, `retina/worker_entrypoint.py` | The process around it: ops `change`, `check` and `hello` |

Signatures the parts share:

```python
# host/retina_worker.py
def configured_python() -> str                       # env var, else sight.settings.saved_python(), else ""
def run_change(before: list[str], after: list[str], *, roots, mode: "viewport" | "render",
               picture: str = "", timeout=10.0) -> Finding   # never raises except on the main thread
def run_check(picture: str, *, roots, mode, subject=None, timeout=10.0) -> tuple[Check, ...]
def run_hello(python: str, timeout=20.0) -> dict     # {"ok", "why", "opencv", "gpu": bool, "gpu_name"}
# sight/viewport.py  (all marshal to the main thread themselves; never raise)
def take(folder: str, tag: str) -> Shot
def comparable(a: View, b: View) -> str              # "" or the reason in plain words
def shows(view: View, changed: tuple[str, ...]) -> bool | None    # None: cannot tell
def names_at(view: View, points: list[tuple[float, float]]) -> list[str]   # "" where unknown
# sight/turn.py
class TurnSight:
    def before(self) -> None                         # ahead of each changing call; works once
    def closing(self, changed=(), removed=(), cancelled=False, added=()) -> SightNote | None
# sight/last.py
def last_note() -> dict                              # "says", "status", "lines", "picture"
def context_line() -> str                            # "" when nothing was measured
# sight/framing.py
def see(stage, camera, *, frame=None, subject="", aspect=0.0, policy=...) -> tuple[Check, ...]
# sight/settings.py: one JSON file, <repo>/.synapse/sight.json {"on": bool, "python": str}
# status(), turn_on(python="") and turn_off() return a dict with a plain-words "says"
```

## Later

Following changes live: the same `View` check and comparison, started by the viewer's own change counter (`hou.SceneViewer.stageSerial`) and a worker that stays open. Needs the measured cost first. Giving the model the lines within the same turn, or a local model the picture, needs its own test: a small model repeats it as its own claim and adds a cause.
