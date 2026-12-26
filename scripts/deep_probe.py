"""Measure, in real Houdini, what reading deep into a scene had to guess.

    hython scripts/deep_probe.py --out deep_probe.json

No window, no GPU, no network, no render. Run it only in a hython with a new and empty scene. It
builds nested assets of its own, saves them in one temporary folder and deletes that folder at the
end. None of your scenes is opened or saved. Each item says what was expected, what was seen and
whether they match, and one that fails does not stop the rest. After HARD_LIMIT seconds the run
writes what it has and ends. The items are the D lines in tests/deep/ASSUMPTIONS.md.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

BUILD = "22.0.508"
HARD_LIMIT = 240.0
MANY = 400                  # assets of one type in the timing scene
CHECKS: list = []           # (id, expected, function)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))


def check(ident, expected):
    """Register a measurement: it gives (what was seen, matches), matches None for a bare number."""
    def mark(function):
        CHECKS.append((ident, expected, function))
        return function
    return mark


class Kit:
    """The test scene: ``outer`` holds ``inner``, a second locked asset, which holds a File node
    that can't read its file. It is saved and opened again, so that the assets are unloaded."""

    def __init__(self, hou, folder):
        self.hou, self.folder = hou, folder
        self.hip = os.path.join(folder, "deep.hip").replace("\\", "/")

    def asset(self, parent, name, fill):
        sub = parent.createNode("subnet", name)
        fill(sub)
        library = os.path.join(self.folder, name + ".hda").replace("\\", "/")
        made = sub.createDigitalAsset("deepprobe::%s::1.0" % name, library, name,
                                      ignore_external_references=True)
        made.type().definition().save(library, made)
        made.matchCurrentDefinition()
        return made

    def build(self):
        hou = self.hou
        geo = hou.node("/obj").createNode("geo", "holder")

        def inner(sub):
            deep = sub.createNode("subnet", "mid")
            bad = deep.createNode("file", "bad_file")
            bad.parm("file").set("/no/such/file.bgeo.sc")

        first = self.asset(geo, "inner", inner)
        first.destroy()
        self.asset(geo, "outer", lambda sub: sub.createNode("deepprobe::inner::1.0", "inner1"))
        many = hou.node("/obj").createNode("geo", "many")
        for n in range(MANY):
            many.createNode("deepprobe::outer::1.0", "o%03d" % n)
        hou.hipFile.save(self.hip)

    def reopen(self):
        self.hou.hipFile.load(self.hip, suppress_save_prompt=True, ignore_load_warnings=True)

    def outer(self):
        return self.hou.node("/obj/holder/outer")


@check("D1", "after opening the scene, an asset inside an asset says isDelayedDefinition() True, and "
             "syncDelayedDefinition() turns it False and loads what is inside")
def _sync(kit):
    kit.reopen()
    out = kit.outer()
    seen = {"outer closed": out.isDelayedDefinition(), "outer children": len(out.children())}
    if out.isDelayedDefinition():
        out.syncDelayedDefinition()
    inner = next((kid for kid in out.children() if kid.name() == "inner1"), None)
    if inner is None:
        return dict(seen, inner="not found after sync"), False
    seen.update({"inner closed": inner.isDelayedDefinition(), "inner children": len(inner.children())})
    if inner.isDelayedDefinition():
        inner.syncDelayedDefinition()
    seen.update({"inner closed after": inner.isDelayedDefinition(),
                 "inner children after": len(inner.children())})
    closed = seen["outer closed"] or seen["inner closed"]
    return seen, bool(closed and not seen["inner closed after"] and seen["inner children after"])


@check("D2", "loading an asset's insides does not mark the scene as changed and adds nothing to undo")
def _dirty(kit):
    kit.reopen()
    hou = kit.hou
    before = (hou.hipFile.hasUnsavedChanges(), len(hou.undos.undoLabels()))
    with hou.undos.disabler():
        for node in [hou.node("/obj/many/o%03d" % n) for n in range(5)]:
            node.syncDelayedDefinition()
    after = (hou.hipFile.hasUnsavedChanges(), len(hou.undos.undoLabels()))
    return {"before (changed, undos)": before, "after": after}, before == after


@check("D3", "hou.node() with a path inside an unloaded asset gives None, or loads it")
def _path(kit):
    kit.reopen()
    out = kit.outer()
    closed = out.isDelayedDefinition()
    inner = kit.hou.node(out.path() + "/inner1")
    deep = kit.hou.node(out.path() + "/inner1/mid/bad_file")
    return {"outer closed first": closed, "inner1 found": inner is not None,
            "bad_file found": deep is not None, "outer closed after": out.isDelayedDefinition()}, None


@check("D4", "SYNAPSE's own path walk reaches the deepest node")
def _walk(kit):
    from synapse.server import deep_path
    kit.reopen()
    node, why = deep_path.node_at(kit.hou, "/obj/holder/outer/inner1/mid/bad_file")
    return {"found": node is not None, "why not": why}, node is not None


@check("D5", "after a cook, the error of the deep File node is named on the asset around it")
def _errors(kit):
    from synapse.server import deep_path
    kit.reopen()
    bad, _why = deep_path.node_at(kit.hou, "/obj/holder/outer/inner1/mid/bad_file")
    out = kit.outer()
    out.setDisplayFlag(True)
    for node in (bad, out):
        try:
            node.cook(force=True)
        except kit.hou.OperationFailed:
            pass
    return {"on the node": list(bad.errors())[:2], "on the asset": list(out.errors())[:2],
            "messages of the asset": list(out.warnings())[:2]}, None


@check("D6", "opening %d assets, seconds" % MANY)
def _time_sync(kit):
    kit.reopen()
    nodes = kit.hou.node("/obj/many").children()
    start = time.monotonic()
    closed = 0
    for node in nodes:
        if node.isDelayedDefinition():
            closed += 1
            node.syncDelayedDefinition()
    return {"assets": len(nodes), "were closed": closed, "seconds": round(time.monotonic() - start, 3)}, None


@check("D7", "one small-model read of the whole scene: under 1.5 s, at most 1,900 characters, no cook")
def _time_read(kit):
    from synapse.server import level_view
    kit.reopen()
    cooks = kit.outer().cookCount()
    start = time.monotonic()
    reply = level_view.level(kit.hou, "/")
    took = time.monotonic() - start
    size = len(json.dumps(reply))
    seen = {"seconds": round(took, 3), "characters": size, "note": reply["search_note"],
            "cooks": kit.outer().cookCount() - cooks,
            "scene changed": kit.hou.hipFile.hasUnsavedChanges()}
    return seen, took < 1.5 and size <= 1900 and seen["cooks"] == 0


@check("D8", "a search opens what it needs and finds the deep node by an artist's words")
def _find(kit):
    from synapse.server import level_view
    kit.reopen()
    start = time.monotonic()
    reply = level_view.level(kit.hou, "/obj/holder", "bad file")
    found = reply.get("found", [])
    return {"seconds": round(time.monotonic() - start, 3), "found": found[:2]}, any("bad_file" in f for f in found)


@check("D9", "a new SOP Create is a locked asset, and the network inside it that may be edited is found")
def _sop_create(kit):
    from synapse.server import locked_hda
    node = kit.hou.node("/stage").createNode("sopcreate")
    points = list(locked_hda.edit_entry_points(node))
    inside = kit.hou.node(points[0]) if points else None
    seen = {"locked": node.isLockedHDA(), "editable": points,
            "holds": inside.childTypeCategory().name() if inside is not None else None,
            "isEditableInsideLockedHDA": inside.isEditableInsideLockedHDA() if inside is not None else None}
    node.destroy()
    return seen, bool(points) and seen["holds"] == "Sop" and seen["isEditableInsideLockedHDA"] is True


@check("D10", "a value inside a locked asset can't be set, and Houdini raises PermissionError")
def _locked(kit):
    from synapse.server import deep_path
    kit.reopen()
    bad, _why = deep_path.node_at(kit.hou, "/obj/holder/outer/inner1/mid/bad_file")
    try:
        bad.parm("file").set("/other.bgeo")
    except kit.hou.PermissionError as exc:
        return {"raised": type(exc).__name__, "value": bad.parm("file").unexpandedString()}, True
    except kit.hou.Error as exc:
        return {"raised": type(exc).__name__}, False
    return {"raised": None}, False


@check("D11", "parmsReferencingThis() names every parameter that follows a slider")
def _followers(kit):
    geo = kit.hou.node("/obj").createNode("geo", "follow")
    lead, a, b = (geo.createNode("xform", name) for name in ("lead", "a", "b"))
    a.parm("tx").setExpression('ch("../lead/tx")')
    b.parm("ty").setExpression('ch("../lead/tx") * 2')
    followers = sorted(p.path() for p in lead.parm("tx").parmsReferencingThis())
    geo.destroy()
    return followers, followers == ["/obj/follow/a/tx", "/obj/follow/b/ty"]


def run(hou, out_path):
    rows, folder = [], tempfile.mkdtemp(prefix="deep_probe_")
    report = {"houdini": hou.applicationVersionString(), "ended": "cut off", "items": rows}
    written = threading.Lock()

    def write():
        with written, open(out_path, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=1, default=str)

    def give_up():
        write()
        os._exit(3)

    timer = threading.Timer(HARD_LIMIT, give_up)
    timer.daemon = True
    timer.start()
    kit = Kit(hou, folder)
    try:
        start = time.monotonic()
        kit.build()
        report["scene built in seconds"] = round(time.monotonic() - start, 1)
        for ident, expected, function in CHECKS:
            row = {"id": ident, "expected": expected}
            try:
                row["seen"], matches = function(kit)
                row["result"] = "measured" if matches is None else "same" if matches else "differ"
            except Exception as exc:  # noqa: BLE001 -- one item must not stop the rest
                row.update(result="failed", seen="%s: %s" % (type(exc).__name__, exc),
                           trace=traceback.format_exc(limit=3))
            rows.append(row)
            print("%-4s %-9s %s" % (ident, row["result"], row["seen"]))
        report["ended"] = "all items ran"
    except Exception as exc:  # noqa: BLE001
        report["ended"] = "the test scene could not be built: %s" % exc
        print(report["ended"])
    finally:
        timer.cancel()
        hou.hipFile.clear(suppress_save_prompt=True)
        shutil.rmtree(folder, ignore_errors=True)
        write()
    return 0 if all(r["result"] in ("same", "measured") for r in rows) and len(rows) == len(CHECKS) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default="deep_probe.json")
    parser.add_argument("--any-build", action="store_true")
    args = parser.parse_args(argv)
    try:
        import hou
    except ImportError:
        print("Run this with hython.")
        return 2
    if hou.isUIAvailable():
        print("This probe clears the scene, so it only runs without a window.")
        return 2
    if hou.applicationVersionString() != BUILD and not args.any_build:
        print("Written for Houdini %s, this is %s." % (BUILD, hou.applicationVersionString()))
        return 2
    if hou.node("/obj").children() or hou.node("/stage").children():
        print("The scene isn't empty. Start a new hython.")
        return 2
    return run(hou, args.out)


if __name__ == "__main__":
    sys.exit(main())
