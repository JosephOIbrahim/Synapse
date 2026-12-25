"""Do the scene checks (sight/framing.py) read a real Houdini stage correctly?

    hython scene_check_probe.py                      Houdini's own camera, light and cube
    hython scene_check_probe.py --plain              the same faults on a stage made in memory
    hython scene_check_probe.py --usd FILE [--camera PATH] [--subject PATH] [--frame N]
                                                     what SYNAPSE would say of an exported scene

No window, no render, nothing saved. The first two print PASS or FAIL per case.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "python"))

from synapse.sight import framing, words  # noqa: E402

# Run inside a Python LOP, or on a stage in memory. CASE is a line added in front.
EDIT = r'''
from pxr import Gf, UsdGeom, UsdLux, UsdShade
first = lambda kind: next(p for p in stage.Traverse() if p.IsA(kind))
camera, cube = first(UsdGeom.Camera), first(UsdGeom.Cube)
def move(prim, x, y, z):
    xf = UsdGeom.Xformable(prim); xf.ClearXformOpOrder()
    xf.AddTransformOp(opSuffix="probe").Set(Gf.Matrix4d().SetTranslate(Gf.Vec3d(x, y, z)))
UsdGeom.Cube(cube).CreateSizeAttr(0.2); UsdGeom.Cube(cube).CreateExtentAttr([(-.1, -.1, -.1), (.1, .1, .1)])
near = 2.5 if CASE == "near" else 0.01
UsdGeom.Camera(camera).CreateClippingRangeAttr().Set(Gf.Vec2f(near, 10000))
move(cube, 0, 0, 0)
x, z = {"aside": (5, 2), "behind": (0, -2), "cut": (.42, 2)}.get(CASE, (0, 2))
move(camera, x, 0, z)
if CASE == "fine":
    m = UsdShade.Material.Define(stage, "/probe_material")
    UsdShade.MaterialBindingAPI.Apply(cube).Bind(m)
    light = next(p for p in stage.Traverse() if p.HasAPI(UsdLux.LightAPI))
    UsdLux.LightAPI(light).CreateExposureAttr().Set(2.0)
'''
# case -> (the check that has to answer, its answer, "where" or None)
WANT = {
    "fine": ("in_view", "ok", "inside"), "near": ("clipping", "fault", "too_near"),
    "aside": ("in_view", "fault", "outside"), "behind": ("in_view", "fault", "behind"),
    "cut": ("in_view", "fault", "cut_edge"),
}


def in_memory(case):
    from pxr import Usd, UsdGeom, UsdLux

    stage = Usd.Stage.CreateInMemory()
    # The lens Houdini's camera has: 16 by 9, so lower than USD's own default.
    UsdGeom.Camera.Define(stage, "/cameras/camera1").CreateVerticalApertureAttr(20.955 * 9 / 16)
    UsdGeom.Cube.Define(stage, "/cube1")
    UsdLux.RectLight.Define(stage, "/lights/light1")
    exec(f"CASE = {case!r}\n{EDIT}", {"stage": stage})  # noqa: S102 -- the text above
    return stage


def in_houdini(case):
    import hou

    net, last = hou.node("/stage"), None
    for kind in ("cube", "camera", "light", "pythonscript"):
        node = net.createNode(kind)
        if last is not None:
            node.setInput(0, last)
        last = node
    last.parm("python").set(f"stage = hou.pwd().editableStage()\nCASE = {case!r}\n{EDIT}")
    stage = last.stage()
    if last.errors():
        raise RuntimeError("; ".join(last.errors()))
    return stage


def first(stage, kind):
    from pxr import UsdGeom

    return next((str(p.GetPath()) for p in stage.Traverse() if p.IsA(getattr(UsdGeom, kind))), "")


def cases(make):
    good = True
    for case, (name, answer, where) in WANT.items():
        stage = make(case)
        start = time.perf_counter()
        checks = framing.see(stage, first(stage, "Camera"), subject=first(stage, "Cube"), aspect=16 / 9)
        took = 1000 * (time.perf_counter() - start)
        by_name = {c.name: c for c in checks}
        got = by_name.get(name)
        right = got is not None and got.answer == answer and got.facts.get("where") == where
        # Only the "fine" case has a material and a light somebody touched.
        for other, bare in (("lights", "unsure"), ("materials", "fault")):
            right &= other in by_name and by_name[other].answer == ("ok" if case == "fine" else bare)
        good &= right
        print(f"{'PASS' if right else 'FAIL'} {case} ({took:.0f} ms)")
        for line in words.check_lines(checks):
            print("     " + line)
        if not right:
            print("     " + json.dumps([[c.name, c.answer, dict(c.facts)] for c in checks], default=str))
    print("ALL PASS" if good else "FAILED")
    return 0 if good else 1


def one_file(args):
    from pxr import Usd

    stage = Usd.Stage.Open(args.usd)
    camera = args.camera or first(stage, "Camera")
    start = time.perf_counter()
    checks = framing.see(stage, camera, subject=args.subject, frame=args.frame, aspect=args.aspect)
    print(f"camera {camera}, {1000 * (time.perf_counter() - start):.0f} ms")
    for line in words.check_lines(checks):
        print("  " + line)
    print(json.dumps([[c.name, c.answer, dict(c.facts)] for c in checks], default=str, indent=1))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plain", action="store_true")
    parser.add_argument("--usd")
    parser.add_argument("--camera", default="")
    parser.add_argument("--subject", default="")
    parser.add_argument("--frame", type=float)
    parser.add_argument("--aspect", type=float, default=0.0)
    args = parser.parse_args()
    return one_file(args) if args.usd else cases(in_memory if args.plain else in_houdini)


if __name__ == "__main__":
    sys.exit(main())
