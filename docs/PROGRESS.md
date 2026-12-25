# Progress: what SYNAPSE says about the network (5.110)

SYNAPSE follows a Solaris network at checkpoints, not on every wire: after a request that
changed the scene, and when the artist asks ("how is the network coming along?"). Never on
a timer or a callback, and never while a turn runs.

## Four kinds of line, and no others

Each repeats something that was read. None works out what a change means.

| Line | Read from | Said when |
|---|---|---|
| N nodes are not wired into the node on display, D. / N nodes are below the node on display, D. | the wires in one network reading | the reading is whole. After a request, only when one of those nodes was added, rewired or cut off since the last look. When asked, always |
| An error is at P: text. | that node's `errors()`, walking up from the node on display | found within 200 nodes or a quarter second |
| A warning is at P: text. | that node's `warnings()`, same walk | as above |
| At the last look, with D on display: 1 object, 2 lights, 1 camera. | the last look's own count | the counts differ now, at the same frame, and at both looks nothing was hidden, stood in for, unloaded, copied or listed as both an object and a light |

When asked and the networks were not read whole: "The networks were not read whole, so
nothing is said about wires." Otherwise a line that can't be said is left out.

Only nodes directly in the network are counted. Not said about a node's wires: when it is
bypassed, a render node, or named in another node's parameters and nothing else is unwired.

The full facts of the shot (sight/words.py) always stand below, under "In the scene when
this finished" or "In the scene now". They are never replaced.

## What is left out, and why

Three examinations, each by a new reader with new scenes, found 14, 13 and 10 false or
misleading sentences, and each repair brought new ones. Nearly all of them worked out what
became of a thing in the shot: new, no longer, now hidden, now a light, a material gained
or lost, in view or not, "nothing changed", and why two looks were not compared. Those
kinds are gone.

A fourth reader then tried 82 new scenes on the five kinds that were left. Four had no
false line. The fifth counted nodes added, removed, renamed or rewired since the last look
and said where the display flag had moved; it was wrong when a node was made again under
its old name and when nodes went into or out of a subnet, so it is gone too.

A new kind of line belongs here only if it repeats one reading.

## OpenCV and the graphics card

- cv2 stays in the worker process. The check of the last picture runs inside the same worker run
  as sight's comparison, so it adds no start-up.
- A viewport picture is about half a million pixels: the CPU is faster (starting CUDA costs more
  than the job). The card is used on finished renders: fireflies from 2 million pixels (1.1 s
  against 3.3 s at 3840x2880 on an RTX 4090), comparing two renders from 13 million.
- The held-back memory change (each picture's room counted right, looked at again once on the
  card) goes in with this.

## The picture and the switch

- **The picture.** "In the picture" stays its own block. It gains the single-picture checks of
   the closing picture (only background, too dark, blown out), each "in the viewport, not a
   render", and it still runs when the camera is new or moved (today that case returns early
   with nothing). One worker start per look, not two.
   Changed after a second reading: the only-background line is not said (it was false too
   often), and a new or moved camera whose two closing pictures differ gets no picture line.
- **The switch.** One footer button, same ghost style as Identify / Flow / Render. The word
   and a ring-or-disc glyph carry the state, never color alone: "Sight off", "Sight on",
   "Sight: set up" (no Python named yet), "Sight paused" (slow pictures this session). "On" is
   shown only when `settings.status()["on"]` is true. Off: no picture is taken and no worker
   starts. Ships off; the choice is the saved setting the typed "sight on/off" already uses.
   The tooltip says the truth about the card: viewport pictures run on the processor because
   that measures faster; the card is used for large finished renders.

