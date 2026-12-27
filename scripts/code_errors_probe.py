"""Measure, in real Houdini, what a write of broken VEX says, and what an inspection says after it.

    hython scripts/code_errors_probe.py --repo <a SYNAPSE clone> --out code_errors.json

No window, no GPU, no network, no model. It works in new, empty scenes, saves none and opens none of
yours. It runs on a SYNAPSE with the repair (server/code_check.py) and on one without: without it, the
run passes when the fault shows, so that the cause is confirmed and not assumed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback

# name, code, the lines the compiler may point at
BROKEN = [
    ("no semicolon", "float h = @P.y\nv@Cd = set(h, h, h);", (1, 2)),
    ("a function VEX lacks", "float h = @P.y;\nv@Cd = blend_colors({1,0,0}, h);", (2,)),
    ("a variable nobody made", "float h = @P.y;\n\nv@Cd = set(h, height, 0);", (3,)),
    ("wrong arguments", "matrix3 m = ident();\nset(m, 1.0, 2.0, 3.0);", (2,)),
    ("a brace too few", "if (@P.y > 0) {\n    @P.y = 0;\n", (1, 2, 3)),
    ("words that are no code", "raise every point a little", (1,)),
]
RIGHT = [
    ("plain", "@P.y += 0.1;", {}),
    ("a new channel", "@P.y += chf('lift');", {}),
    ("over the whole geometry", "i@count = npoints(0);", {"class": 0}),
    ("over faces", "v@Cd = rand(@primnum);", {"class": 1}),
    ("an input that isn't wired", "vector lo, hi;\ngetbbox(1, lo, hi);\n@P.y += hi.y;", {}),
    ("only a remark", "// nothing yet", {}),
]


def _text(value):
    return " ".join(str(value).split())[:700]


class Run:
    def __init__(self, hou):
        from synapse.server import handlers
        self.hou, self.rows, self.facts = hou, [], []
        self.handler = handlers.SynapseHandler()

    def mark(self, name, passed, seen):
        self.rows.append({"mark": name, "passed": bool(passed), "seen": seen})
        print("%-4s %s" % ("ok" if passed else "MISS", name), flush=True)

    def scene(self):
        self.hou.hipFile.clear(suppress_save_prompt=True)
        self.hou.setUpdateMode(self.hou.updateMode.AutoUpdate)
        geo = self.hou.node("/obj").createNode("geo", "check")
        box = geo.createNode("box", "crate")
        tint = geo.createNode("attribwrangle", "tint")
        tint.setInput(0, box)
        tint.cook()
        return geo, box, tint

    def write(self, node, **values):
        begun = time.perf_counter()
        said = self.handler._handle_set_parm({"node": node.path(), "parms": values})
        return said, round(time.perf_counter() - begun, 3)

    def inspect(self, node):
        return self.handler._handle_inspect_node({"node": node.path(), "compact": True})["issues"]


def told(said):
    return "doesn't compile" in str(said.get("warning", ""))


def broken(run, repaired):
    caught = lines_right = silent = 0
    for name, code, lines in BROKEN:
        _geo, _box, tint = run.scene()
        cooks = tint.cookCount()
        said, seconds = run.write(tint, snippet=code)
        fact = {"code": name, "seconds": seconds, "warning": said.get("warning"), "code_note": said.get("code_note"),
                "needs_to_cook_after_write": tint.needsToCook(), "cooks": [cooks, tint.cookCount()],
                "errors_after_write": [_text(e) for e in tint.errors()], "inspection": run.inspect(tint)}
        try:
            tint.cook()
            fact["cook_raised"] = None
        except run.hou.Error as exc:
            fact["cook_raised"] = "%s: %s" % (type(exc).__name__, _text(exc))
        fact.update(cooks_after_cook=tint.cookCount(), needs_to_cook_after_cook=tint.needsToCook(),
                    errors_after_cook=[str(e)[:700] for e in tint.errors()])
        run.facts.append(fact)
        caught += told(said)
        lines_right += any(("at line %d:" % n) in str(said.get("warning")) for n in lines)
        silent += not told(said) and not fact["inspection"]["errors"] and bool(fact["errors_after_cook"])
    if repaired:
        run.mark("broken code gets a warning, 6 of 6", caught == len(BROKEN), caught)
        run.mark("the warning names the right line, 6 of 6", lines_right == len(BROKEN), lines_right)
    else:
        run.mark("the cause: set, no word, no error in the inspection, and a cook then finds it, 6 of 6",
                 silent == len(BROKEN), silent)


def right(run, repaired):
    if not repaired:
        return
    false, unsure = [], []
    for name, code, more in RIGHT + [("not wired yet", "@P.y += 0.1;", {})]:
        geo, _box, tint = run.scene()
        if name == "not wired yet":
            tint = geo.createNode("attribwrangle", "alone")
        said, seconds = run.write(tint, snippet=code, **more)
        run.facts.append({"right code": name, "seconds": seconds, "said": {k: said.get(k) for k in ("compiles", "warning", "code_note")},
                          "errors": [_text(e) for e in tint.errors()]})
        (false if told(said) else unsure if said.get("compiles") is not True else []).append(name)
    run.mark("right code gets no warning, 0 of 7 wrong", not false, false)
    run.mark("wired right code is confirmed, 6 of 6", not [n for n in unsure if n != "not wired yet"], unsure)


def limits(run, repaired):
    if not repaired:
        return
    geo, box, tint = run.scene()
    solver = geo.createNode("solver", "splash")
    solver.setInput(0, box)
    tint.setInput(0, solver)
    before = solver.cookCount()
    said, _s = run.write(tint, snippet=BROKEN[0][1])
    run.mark("a simulation above it doesn't start, and the reply says nobody checked",
             solver.cookCount() == before and "simulation" in str(said.get("code_note")),
             {"cooks": [before, solver.cookCount()], "note": said.get("code_note"), "warning": said.get("warning")})
    _geo, _box, tint = run.scene()
    run.hou.setUpdateMode(run.hou.updateMode.Manual)
    before = tint.cookCount()
    said, _s = run.write(tint, snippet=BROKEN[0][1])
    run.mark("nothing cooks on Manual, and the reply says so", tint.cookCount() == before and "Manual" in str(said.get("code_note")),
             {"cooks": [before, tint.cookCount()], "note": said.get("code_note")})
    run.hou.setUpdateMode(run.hou.updateMode.AutoUpdate)
    _geo, _box, tint = run.scene()
    before = tint.cookCount()
    said, _s = run.write(tint, **{"class": 1})
    run.mark("a plain setting is written without a cook", tint.cookCount() == before and "compiles" not in said,
             [before, tint.cookCount()])
    _geo, _box, tint = run.scene()
    nodes = len(run.hou.node("/obj").allSubChildren())
    steps = len(run.hou.undos.undoLabels())
    old = tint.parm("snippet").unexpandedString()
    run.write(tint, snippet=BROKEN[1][1])
    run.write(tint, snippet=RIGHT[0][1])
    added = len(run.hou.undos.undoLabels()) - steps
    run.hou.undos.performUndo()
    run.hou.undos.performUndo()
    run.mark("two writes are two undo steps, and no node is left behind",
             added == 2 and tint.parm("snippet").unexpandedString() == old
             and len(run.hou.node("/obj").allSubChildren()) == nodes, {"steps": added})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    os.environ["SYNAPSE_RAG_ROOT"] = os.path.join(args.repo, "rag")
    sys.path.insert(0, os.path.join(args.repo, "python"))
    import hou
    import synapse
    here = os.path.realpath(os.path.join(args.repo, "python"))
    if not os.path.realpath(synapse.__file__).startswith(here):
        sys.exit("SYNAPSE came from %s and not from --repo. Nothing was run." % synapse.__file__)
    repaired = os.path.isfile(os.path.join(args.repo, "python", "synapse", "server", "code_check.py"))
    run = Run(hou)
    for part in (broken, right, limits):
        try:
            part(run, repaired)
        except Exception:  # noqa: BLE001 -- the other parts still run
            run.mark("%s ran to its end" % part.__name__, False, traceback.format_exc())
    met = sum(row["passed"] for row in run.rows)
    with open(args.out, "w", encoding="utf-8") as out:
        json.dump({"houdini": hou.applicationVersionString(), "with_repair": repaired, "met": met, "of": len(run.rows),
                   "marks": run.rows, "facts": run.facts}, out, indent=1, default=str)
    print("%d of %d marks met, %s the repair, Houdini %s" % (met, len(run.rows), "with" if repaired else "without",
                                                             hou.applicationVersionString()))
    sys.exit(met != len(run.rows))


if __name__ == "__main__":
    main()
