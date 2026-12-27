"""Measure, in real Houdini, what "undo that" had to guess.

    hython scripts/undo_that_probe.py --out undo_that.json

No window, no GPU, no network, under a minute. Run it in a hython of its own: it works in new,
empty scenes, saves one throwaway scene in a temporary folder that it deletes, and opens none of
yours. Each item says what was expected and what was seen. One that fails doesn't stop the rest.
Items marked (info) have no right answer: they say what this Houdini does.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
CHECKS = []


def check(name, expected):
    def mark(function):
        CHECKS.append((name, expected, function))
        return function
    return mark


def _seen(hou):
    """The networks as an artist sees them, down to places, wires, colors, boxes, notes and data."""
    out = {}
    for net in [hou.node("/obj"), hou.node("/stage"), *hou.node("/obj").children()]:
        out[net.path()] = {
            "nodes": {n.name(): [[round(v, 3) for v in (*n.position(), *n.color().rgb())], dict(n.userDataDict()),
                                 [i.name() for i in n.inputs() if i]] for n in net.children()},
            "boxes": [b.name() for b in net.networkBoxes()], "notes": [m.text() for m in net.stickyNotes()],
            "data": dict(net.userDataDict())}
    return out


def _differ(a, b, at=""):
    """Every place where two scenes differ: {where: [before, after]}."""
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: v for key in sorted({*a, *b}, key=str)
                for k, v in _differ(a.get(key), b.get(key), "%s > %s" % (at, key) if at else str(key)).items()}
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return {k: v for i, (x, y) in enumerate(zip(a, b)) for k, v in _differ(x, y, "%s > %d" % (at, i)).items()}
    return {} if a == b else {at: [a, b]}


def _start(hou):
    from synapse.core import undo_record
    undo_record.forget()
    hou.hipFile.clear(suppress_save_prompt=True)
    mine = hou.node("/obj").createNode("geo", "artists")
    return mine, _seen(hou)


class Asked:
    """One typed request: tool calls through the real handler, each in the bridge's kind of group."""

    def __init__(self, hou, line):
        from synapse.core import undo_record
        from synapse.server.handlers_node import NodeHandlerMixin
        self.hou, self.made, self.record = hou, [], undo_record.begin(line)
        self.hands = type("Hands", (NodeHandlerMixin,), {"_get_bridge": lambda self: None, "_session_id": None})()

    def call(self, do, given):
        from synapse.core import undo_record
        undos = self.hou.undos
        # As long as the longest label the bridge writes: a tool's name and 80 characters of its input.
        label = ("SYNAPSE: houdini_create_node: " + str(given))[:110].ljust(110, ".")
        with undo_record.panel_call(), undo_record.step(label, undos) as step:
            step.ran = True
            with undos.group(step.label):
                done = do(self.hands, given)
                if isinstance(done, dict) and done.get("path"):          # as the bridge notes it
                    step.made = [(done["path"], self.hou.node(done["path"]).sessionId())]
                return done

    def make(self, parent, kind, name):
        path = self.call(lambda hands, given: hands._handle_create_node(given), {"parent": parent, "type": kind, "name": name})["path"]
        self.made.append(path)
        return path

    def tidy(self):
        from synapse.panel import organise_hook
        return organise_hook.organise_after_turn({"made": self.made}, self.hou, enabled=True)


def _five(hou):
    turn = Asked(hou, "make five boxes")
    home = turn.make("/obj", "geo", "made")
    for i in range(5):
        turn.make(home, "box", "part%d" % i)
    turn.tidy()
    return turn


def _take(hou):
    from synapse.core import undo_record
    from synapse.panel import undo_request
    before = _seen(hou), list(hou.undos.undoLabels())
    done = undo_record.take_back(hou.undos)
    after = _seen(hou), list(hou.undos.undoLabels())
    return done, {"ended": done.how, "steps": done.steps, "in the way": done.label, "said": undo_request.words(done, hou),
                  "nothing changed": before == after}


@check("U1 the mark in a step's name", "each of the seven names comes back whole, its mark at the end")
def marks(hou, folder):
    _start(hou)
    turn = _five(hou)
    listed = list(reversed(hou.undos.undoLabels()))[-7:]
    return {"recorded": turn.record.steps, "listed": listed}, len(turn.record.steps) == 7 and turn.record.steps == listed


@check("U2 a build of five nodes and its tidy, then redo", "one order takes seven steps, the scene is as at the start, seven redos "
       "bring all of it back but for Houdini's own ___Version___ on the nodes, and a second order takes it again")
def whole(hou, folder):
    _, start = _start(hou)
    _five(hou)
    tidied = _seen(hou)
    done, seen = _take(hou)
    listed = "6 new nodes: /obj/made with 5 inside it" in seen["said"]
    undone = _seen(hou) == start
    for _ in range(done.presses):
        hou.undos.performRedo()
    redone = _seen(hou)
    differs = _differ(tidied, redone)
    ours = {k: v for k, v in differs.items() if not k.endswith("> ___Version___")}    # Houdini writes that one
    again, _ = _take(hou)
    seen.update({"as at the start": undone, "differs after redo": differs, "of that not Houdini's own": ours, "taken again": again.how,
                 "again as at the start": _seen(hou) == start})
    return seen, (done.how == again.how == "taken" and done.steps == again.steps == 7 and undone
                  and seen["again as at the start"] and len(redone["/obj/made"]["nodes"]) == 5 and not ours and listed)


@check("U3 the artist's edit on top", "refused, the edit is named, nothing changed")
def on_top(hou, folder):
    mine, _ = _start(hou)
    _five(hou)
    mine.setPosition(hou.Vector2((7, 7)))
    done, seen = _take(hou)
    return seen, done.how == "newer" and bool(done.label) and seen["nothing changed"]


@check("U4 the artist's edit between two steps", "refused, the edit is named, nothing changed")
def between(hou, folder):
    mine, _ = _start(hou)
    turn = Asked(hou, "make two")
    turn.make("/obj", "geo", "one")
    mine.setPosition(hou.Vector2((7, 7)))
    turn.make("/obj", "geo", "two")
    done, seen = _take(hou)
    return seen, done.how == "between" and seen["nothing changed"]


@check("U5 a call that fails halfway", "what it had made goes back with the rest: the scene is as at the start")
def halfway(hou, folder):
    _, start = _start(hou)
    turn = Asked(hou, "make some")
    home = turn.make("/obj", "geo", "one")

    def breaks(hands, given):
        hou.node(home).createNode("box", "half")
        raise ValueError("on purpose")
    try:
        turn.call(breaks, {"parent": home})
    except ValueError:
        pass
    half_there = hou.node(home + "/half") is not None
    done, seen = _take(hou)
    seen.update({"half was there": half_there, "as at the start": _seen(hou) == start})
    return seen, half_there and done.how == "taken" and done.steps == 2 and seen["as at the start"]


@check("U6 two steps undone by hand first", "the other five are taken, the scene is as at the start")
def by_hand(hou, folder):
    _, start = _start(hou)
    _five(hou)
    hou.undos.performUndo()
    hou.undos.performUndo()
    done, seen = _take(hou)
    seen["as at the start"] = _seen(hou) == start
    return seen, done.how == "taken" and (done.steps, done.earlier) == (5, 2) and seen["as at the start"]


@check("U7 Flow after the build", "refused, Flow's own step is named, nothing changed")
def flow(hou, folder):
    from synapse.server import network_flow
    _start(hou)
    _five(hou)
    with hou.undos.group(network_flow.UNDO_PREFIX + "top to bottom"):
        for i, node in enumerate(hou.node("/obj/made").children()):
            node.setPosition(hou.Vector2((3, 5 - 2 * i)))
    done, seen = _take(hou)
    return seen, done.how == "newer" and "Flow" in done.label and seen["nothing changed"]


@check("U8 another scene opened since", "the old steps are gone from the list, so nothing of the new scene is undone")
def other_scene(hou, folder):
    _start(hou)
    path = folder / "other.hip"
    hou.hipFile.save(str(path))
    _five(hou)
    hou.hipFile.load(str(path), suppress_save_prompt=True, ignore_load_warnings=True)
    left = list(hou.undos.undoLabels())
    hou.node("/obj").createNode("geo", "new")
    done, seen = _take(hou)
    seen["listed right after opening"] = left
    return seen, not left and done.how == "gone" and seen["nothing changed"]


@check("U9 selecting a node after the build", "steps called Change Selection and Clear Node Selection at most, and the build is taken back whole")
def selecting(hou, folder):
    mine, start = _start(hou)
    _five(hou)
    before = len(hou.undos.undoLabels())
    mine.setSelected(True, clear_all_selected=True)
    names = list(hou.undos.undoLabels())[:len(hou.undos.undoLabels()) - before]
    mine.setCurrent(True, clear_all_selected=True)
    more = list(hou.undos.undoLabels())[:len(hou.undos.undoLabels()) - before]
    done, seen = _take(hou)
    seen.update({"steps from setSelected": names, "with setCurrent": more, "as at the start": _seen(hou) == start})
    return seen, done.how == "taken" and seen["as at the start"]


@check("U10 the display flag after the build (info)", "what looking around leaves in the list")
def looking(hou, folder):
    _start(hou)
    _five(hou)
    before = len(hou.undos.undoLabels())
    hou.node("/obj/artists").setDisplayFlag(False)
    hou.setFrame(12)
    return {"steps": list(hou.undos.undoLabels())[:len(hou.undos.undoLabels()) - before]}, True


# hython has no mouse. A step with a click's name shows that the rule passes over that name; that a click
# really leaves that name was read in a window.
@check("U12 the names a mouse click leaves", "each one is passed over and the build is taken back whole; Delete selection stays in the way")
def clicking(hou, folder):
    seen, right = {}, True
    for name in ("Change selection", "Clear selection", "Clear DopeSheet Selection", "Delete selection"):
        mine, start = _start(hou)
        _five(hou)
        with hou.undos.group(name):
            mine.setSelected(True, clear_all_selected=True)
        on_top = list(hou.undos.undoLabels())[:1]
        done, _ = _take(hou)
        back = _seen(hou) == start
        seen[name] = {"on top": on_top, "answer": done.how, "as at the start": back}
        selects = name != "Delete selection"
        right = right and on_top == [name] and done.how == ("taken" if selects else "newer") and back == selects
    return seen, right


# Last: if this one takes Houdini down, the rows above are saved.
@check("U11 undo inside an open group (info)", "refused, as in Houdini 21")
def inside_group(hou, folder):
    mine, _ = _start(hou)
    before = _seen(hou)
    said = None
    with hou.undos.group("open"):
        try:
            hou.undos.performUndo()
        except Exception as exc:  # noqa: BLE001 -- the answer looked for
            said = "%s: %s" % (type(exc).__name__, exc)
    return {"raised": said, "nothing changed": _seen(hou) == before}, True


def main() -> int:
    options = argparse.ArgumentParser()
    options.add_argument("--out", required=True)
    out = Path(options.parse_args().out).resolve()
    import hou
    if hou.isUIAvailable():
        print("Run this in hython, not in an open Houdini: it clears the scene.")
        return 2
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        for name, expected, function in CHECKS:
            try:
                seen, right = function(hou, Path(folder))
            except Exception:  # noqa: BLE001 -- the next item still runs
                seen, right = traceback.format_exc(limit=4), None
            rows.append({"item": name, "expected": expected, "seen": seen, "matches": right})
            print("%-8s %s" % ({True: "match", False: "differ", None: "failed"}[right], name), flush=True)
            # Saved after each item: an item with no row took Houdini down.
            out.write_text(json.dumps({"build": hou.applicationVersionString(), "items": rows}, indent=1, default=str) + "\n", encoding="utf-8")
        hou.hipFile.clear(suppress_save_prompt=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
