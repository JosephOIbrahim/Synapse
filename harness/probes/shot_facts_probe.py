"""Do the shot facts (sight/shot.py, sight/live.py) read a real Houdini scene correctly?

    hython shot_facts_probe.py                 nodes made in an empty scene, then read the way the panel does
    hython shot_facts_probe.py --hip FILE      what SYNAPSE would say of a saved scene (opened, never saved)
    hython shot_facts_probe.py --usd FILE [--frame N]

No window, no render, nothing saved. The first prints PASS or FAIL per case.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "python"))

from synapse.sight import live, shot, words  # noqa: E402

BASE = r'''
from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade
stage = hou.pwd().editableStage()
def move(prim, x, y, z, turn=0):
    xf = UsdGeom.Xformable(prim); xf.ClearXformOpOrder()
    m = Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d(0, 1, 0), turn)); m.SetTranslateOnly(Gf.Vec3d(x, y, z))
    xf.AddTransformOp(opSuffix="probe").Set(m)
camera = next(p for p in stage.Traverse() if p.IsA(UsdGeom.Camera))
light = next(p for p in stage.Traverse() if p.HasAPI(UsdLux.LightAPI))
cube = next(p for p in stage.Traverse() if p.IsA(UsdGeom.Cube))
UsdGeom.Camera(camera).CreateClippingRangeAttr().Set(Gf.Vec2f(2.5 if CASE == "clipped" else 0.01, 10000))
UsdGeom.Cube(cube).CreateSizeAttr(0.2); UsdGeom.Cube(cube).CreateExtentAttr([(-.1, -.1, -.1), (.1, .1, .1)])
move(cube, 5 if CASE == "aside" else 0, 0, 0)
move(camera, 0, 0, 2)          # nearer than about 1 and the cube overfills the default camera
move(light, 0, 0, 4, 180 if CASE == "light away" else 0)
if CASE != "bare":
    m = UsdShade.Material.Define(stage, "/probe/material")
    s = UsdShade.Shader.Define(stage, "/probe/material/surface"); s.CreateIdAttr("UsdPreviewSurface")
    m.CreateSurfaceOutput().ConnectToSource(s.ConnectableAPI(), "surface")
    UsdShade.MaterialBindingAPI.Apply(cube).Bind(m)
'''


def _thing(got):
    return got.things[0] if len(got.things) == 1 else None


CASES = {
    "fine": lambda g: _thing(g).material == "bound" and _thing(g).view == "in" and g.lights[0].aims == _thing(g).path,
    "bare": lambda g: _thing(g).material == "bare",
    "clipped": lambda g: _thing(g).view == "clipped" and _thing(g).cut == "near",
    "aside": lambda g: _thing(g).view == "out",
    "light away": lambda g: g.lights[0].misses,
    # The light LOP makes a point light unless told otherwise. It has no direction to report.
    "point light": lambda g: not g.lights[0].directed and not g.lights[0].aims and not g.lights[0].misses,
}


def told(got, took=None):
    if got is None:
        print("     nothing to read")
        return
    for line in (words.shot_headline(got), *words.shot_lines(got)):
        print("     " + line)
    print("     read in %.0f ms%s" % (got.took_ms, "" if took is None else ", %.0f ms with Houdini's own work" % took))


def in_houdini():
    import hou

    good = True
    for case, right in CASES.items():
        hou.hipFile.clear(suppress_save_prompt=True)
        net, last = hou.node("/stage"), None
        for kind in ("cube", "camera", "light", "pythonscript"):
            node = net.createNode(kind)
            if last is not None:
                node.setInput(0, last)
            last = node
            if kind == "light" and case != "point light":
                node.parm("lighttype").set("UsdLuxRectLight")
        last.parm("python").set("CASE = %r\n%s" % (case, BASE))
        last.setDisplayFlag(True)
        started = time.perf_counter()
        got = live._read(hou, (last.path(),), "")
        took = 1000 * (time.perf_counter() - started)
        try:
            ok = got is not None and not got.why and bool(right(got))
        except (AttributeError, IndexError):
            ok = False
        good &= ok
        print(("PASS " if ok else "FAIL ") + case)
        told(got, took)
        if not ok:
            print("     what was read: %r" % (got,))
    # A change outside Solaris is not read, and neither is anything in manual update.
    outside = live._read(hou, ("/obj",), "") is None
    was = hou.updateModeSetting()
    hou.setUpdateMode(hou.updateMode.Manual)
    held = live._read(hou, ("/stage",), "")
    hou.setUpdateMode(was)
    manual = held is not None and held.why == live.MANUAL
    print(("PASS" if outside else "FAIL") + " outside Solaris\n" + ("PASS" if manual else "FAIL") + " manual update")
    good = good and outside and manual
    print("ALL PASS" if good else "FAILED")
    return 0 if good else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hip")
    parser.add_argument("--usd")
    parser.add_argument("--frame", type=float)
    args = parser.parse_args()
    if args.usd:
        from pxr import Usd
        told(shot.read(Usd.Stage.Open(args.usd), frame=args.frame))
        return 0
    if args.hip:
        import hou
        try:
            hou.hipFile.load(args.hip, suppress_save_prompt=True, ignore_load_warnings=True)
        except hou.Error as exc:
            print("The scene did not open: %s" % (exc.instanceMessage() or exc).strip())
            print("If it uses a plug-in, such as RenderMan, this Houdini has to load it: run pc_run.py again with "
                  "--packages <the folder that holds only that plug-in's package file>.")
            return 1
        if args.frame is not None:
            hou.setFrame(args.frame)
        started = time.perf_counter()
        told(live._read(hou, ("/stage",), ""), 1000 * (time.perf_counter() - started))
        return 0
    return in_houdini()


if __name__ == "__main__":
    sys.exit(main())
