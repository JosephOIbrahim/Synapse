"""Measure, in real Houdini, what the check of model files had to guess.

    hython scripts/dive_probe_model.py --out model_probe.json

No window, no GPU, no network. It runs only in a hython with a new and empty scene, writes some tiny
models to a temporary folder, builds its own small networks around them, and removes both. None of your
scenes is opened or saved, and it ends by itself at the time limit of ``dive_probe.py``. It answers the
lines of tests/dive/ASSUMPTIONS.md that begin with M, in the form of ``dive_probe.py``, which has to
lie beside it.
"""
from __future__ import annotations

import base64
import importlib.util
import os
import re
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("dive_probe_base", Path(__file__).resolve().parent / "dive_probe.py")
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)
base.CHECKS = []                        # this copy of it measures the lines below and no others
_every_line = base.assumption_lines
base.assumption_lines = lambda path=base.ASSUMPTIONS: {k: v for k, v in _every_line(path).items() if k.startswith("M")}
check = base.check

#: Models that give what they take, made with the onnx package. PLAIN wants rows of 3, FOUR exactly
#: 4 x 3, TWO two inputs called a and b, ROW 1 x 24, ROWS any x 24, PICTURE 1 x 3 x 16 x 16, TILE any x 1 x 8 x 8 x 8, TILE_OPEN
#: five open sizes, TILE_ROW one and TILE_ROWS two, NEWEST and TOO_NEW are
#: PLAIN with operator set 21 and 22, STRANGE uses an operator nobody defines.
MODELS = {
    "PLAIN": "CAkSABoAOkMKEAoBeBIBeSIISWRlbnRpdHkSA25ldFoUCgF4Eg8KDQgBEgkKAxIBTgoCCANiFAoBeRIPCg0IARIJCgMSAU4KAggDQgQKABAR",
    "FOUR": "CAkSABoAOkEKEAoBeBIBeSIISWRlbnRpdHkSA25ldFoTCgF4Eg4KDAgBEggKAggECgIIA2ITCgF5Eg4KDAgBEggKAggECgIIA0IECgAQEQ==",
    "TWO": "CAkSABoAOoEBChAKAWESAXkiCElkZW50aXR5ChAKAWISAXoiCElkZW50aXR5EgNuZXRaFAoBYRIPCg0IARIJCgMSAU4KAggDWhQKAWISDwoNCAESCQoDEgFOCgIIA2IUCgF5Eg8KDQgBEgkKAxIBTgoCCANiFAoBehIPCg0IARIJCgMSAU4KAggDQgQKABAR",
    "NEWEST": "CAoSABoAOkMKEAoBeBIBeSIISWRlbnRpdHkSA25ldFoUCgF4Eg8KDQgBEgkKAxIBTgoCCANiFAoBeRIPCg0IARIJCgMSAU4KAggDQgQKABAV",
    "TOO_NEW": "CAoSABoAOkMKEAoBeBIBeSIISWRlbnRpdHkSA25ldFoUCgF4Eg8KDQgBEgkKAxIBTgoCCANiFAoBeRIPCg0IARIJCgMSAU4KAggDQgQKABAW",
    "ROW": "CAkSABoAOkEKEAoBeBIBeSIISWRlbnRpdHkSA25ldFoTCgF4Eg4KDAgBEggKAggBCgIIGGITCgF5Eg4KDAgBEggKAggBCgIIGEIECgAQEQ==",
    "ROWS": "CAkSBW1ha2VyGgMxLjI6QwoQCgF4EgF5IghJZGVudGl0eRIDbmV0WhQKAXgSDwoNCAESCQoDEgFOCgIIGGIUCgF5Eg8KDQgBEgkKAxIBTgoCCBhCBAoAEBE=",
    "PICTURE": "CAkSBW1ha2VyGgMxLjI6UQoQCgF4EgF5IghJZGVudGl0eRIDbmV0WhsKAXgSFgoUCAESEAoCCAEKAggDCgIIEAoCCBBiGwoBeRIWChQIARIQCgIIAQoCCAMKAggQCgIIEEIECgAQEQ==",
    "TILE": "CAkSABoAOlUKEAoBeBIBeSIISWRlbnRpdHkSA25ldFodCgF4EhgKFggBEhIKAAoCCAEKAggICgIICAoCCAhiHQoBeRIYChYIARISCgAKAggBCgIICAoCCAgKAggIQgQKABAR",
    "TILE_OPEN": "CAk6YwoQCgF4EgF5IghJZGVudGl0eRIDbmV0WiQKAXgSHwodCAESGQoDEgFBCgMSAUIKAxIBQwoDEgFECgMSAUViJAoBeRIfCh0IARIZCgMSAUEKAxIBQgoDEgFDCgMSAUQKAxIBRUIECgAQEQ==",
    "TILE_ROW": "CAk6OwoQCgF4EgF5IghJZGVudGl0eRIDbmV0WhAKAXgSCwoJCAESBQoDEgFOYhAKAXkSCwoJCAESBQoDEgFOQgQKABAR",
    "TILE_ROWS": "CAk6RQoQCgF4EgF5IghJZGVudGl0eRIDbmV0WhUKAXgSEAoOCAESCgoDEgFOCgMSAU1iFQoBeRIQCg4IARIKCgMSAU4KAxIBTUIECgAQEQ==",
    "STRANGE": "CAkSABoAOksKGAoBeBIBeSIER3JvdzoKc3R1ZGlvLm9wcxIDbmV0WhQKAXgSDwoNCAESCQoDEgFOCgIIA2IUCgF5Eg8KDQgBEgkKAxIBTgoCCANCBAoAEBFCDgoKc3R1ZGlvLm9wcxAB",
}
FOLDER = base.FOLDER                     # the run's own temporary folder


def model(name):
    path = os.path.join(FOLDER[0], name.lower() + ".onnx")
    if not os.path.exists(path):
        Path(path).write_bytes(base64.b64decode(MODELS[name]))
    return path.replace("\\", "/")


def shape(*sizes):
    return sizes + (0,) * (9 - len(sizes))


def onnx(kit, name, source=None, inputs=1, **values):
    """An ONNX SOP behind a box, which has 8 points, reading P in rows of three."""
    source = source if source is not None else kit.node(kit.geo(), "box")
    node = kit.node(source.parent(), "onnx", source, modelfile=model(name), inputs=inputs, outputs=inputs)
    for n in range(1, inputs + 1):
        for key, value in {"input_type": "point", "input_data": "P", "input_shape": shape(-1, 3), "output_type": "point",
                           "output_data": "out%d:3" % n, "output_shape": shape(-1, 3)}.items():
            kit.set(node, "%s%d" % (key, n), value)
    for key, value in values.items():
        kit.set(node, key, value)
    return node


def wrong(hou, node):
    """What the node says after a cook, "" when it says nothing."""
    try:
        node.cook(force=True)
    except hou.OperationFailed:
        pass
    return " ".join(" ".join(node.errors()).split())[:300]


@check("M01-by-place", "no error with the names swapped")
def by_place(hou, kit):
    said = wrong(hou, onnx(kit, "TWO", inputs=2, input_name1="b", input_name2="a"))
    return said or "it cooks", not said


@check("M02-shape-end", "-1, 3 and then zeros, and it cooks")
def shape_end(hou, kit):
    node = onnx(kit, "PLAIN", input_shape1=shape(1))
    node.parm("setupshapes").pressButton()
    sizes = node.parmTuple("input_shape1").eval()
    said = wrong(hou, onnx(kit, "PLAIN"))
    return {"after the button": list(sizes), "error": said}, tuple(sizes[:3]) == (-1, 3, 0) and not said


@check("M03-refused", "an error, and none when the shape is right")
def refused(hou, kit):
    source = kit.node(kit.geo(), "box")
    good, bad = wrong(hou, onnx(kit, "PLAIN", source)), wrong(hou, onnx(kit, "PLAIN", source, input_shape1=shape(-1, 4)))
    return {"right": good, "wrong": bad}, bool(bad) and not good


@check("M04-type", "an error")
def types(hou, kit):
    said = wrong(hou, onnx(kit, "PLAIN", input_dtype1="int32"))
    return said, bool(said)


@check("M05-from-one", "input_name1 and input_shape1 are there, input_name0 isn't")
def from_one(hou, kit):
    node = onnx(kit, "PLAIN")
    seen = {n: node.parm(n) is not None for n in ("input_name0", "input_name1")}
    seen["input_shape1"] = len(node.parmTuple("input_shape1") or ())
    return seen, seen == {"input_name0": False, "input_name1": True, "input_shape1": 9}


@check("M06-newest", "21 cooks, 22 has an error")
def newest(hou, kit):
    good, bad = wrong(hou, onnx(kit, "NEWEST")), wrong(hou, onnx(kit, "TOO_NEW"))
    return {"21": good, "22": bad}, bool(bad) and not good


@check("M07-batch-limit", "8 points go through a model fixed to 4 when the limit is 4, and not without it")
def batch_limit(hou, kit):
    free = wrong(hou, onnx(kit, "FOUR"))
    cut = wrong(hou, onnx(kit, "FOUR", domaxbatch=1, maxbatch=4))
    return {"without": free, "with": cut}, bool(free) and not cut


@check("M08-batch-mode", "both modes take the good setup and refuse the bad one")
def batch_mode(hou, kit):
    seen = {}
    for mode in ("uniform", "dynamic"):
        seen[mode] = [wrong(hou, onnx(kit, "PLAIN", batchmode=mode)), wrong(hou, onnx(kit, "PLAIN", batchmode=mode, input_shape1=shape(-1, 4))),
                      wrong(hou, onnx(kit, "FOUR", batchmode=mode))]
    return seen, all(not good and bad and count for good, bad, count in seen.values())


@check("M09-missing", "an error")
def missing(hou, kit):
    said = wrong(hou, onnx(kit, "PLAIN", input_data1="nowhere"))
    return said, bool(said)


@check("M10-current", "errors() isn't empty after a failed cook, and needsToCook() goes on being True")
def current(hou, kit):
    node = onnx(kit, "PLAIN", input_shape1=shape(-1, 4))
    said = wrong(hou, node)
    return {"errors": said, "needsToCook": node.needsToCook()}, bool(said) and node.needsToCook() is True


def regression(kit, name, points=8, size=3):
    """An ML Regression Inference that sends P of so many points as one row, and wants ``size`` numbers a point back."""
    net = kit.geo()
    source = kit.node(net, "box")
    if points < 8:
        source = kit.node(net, "blast", source, group="0-%d" % (7 - points), grouptype="points")
    node = kit.node(net, "ml_regressioninference", source, modelfile=model(name), batch="single", inputs=1, outputs=1)
    for key, value in {"inputtype1": "point", "inputpointattribute1": "P", "outputtype1": "point", "outputpointattribute1": "P",
                       "outputtuplesize1": size}.items():
        kit.set(node, key, value)
    return node


@check("M11-regression-row", "8 points of P fit any x 24, 2 points don't, and a model fixed to 1 x 24 is refused")
def regression_row(hou, kit):
    good, few, fixed = (wrong(hou, regression(kit, *setup)) for setup in (("ROWS",), ("ROWS", 2), ("ROW",)))
    return {"8 points": good, "2 points": few, "fixed first size": fixed}, not good and bool(few) and bool(fixed)


@check("M12-tile", "for some way to hand it a volume, tile 4 with padding 2 fits a model fixed to 8, and tile 6 doesn't. No answer rests on it")
def tile(hou, kit):
    """What the node sends for a tile: with each kind of volume and each way to name one, to a model fixed to 8 x 8 x 8 and to
    models that leave their sizes open. A refusal names the shape it sent."""
    def volume(net):
        return kit.node(net, "volume", name="density", initialval=(1.0, 0.0, 0.0))

    def vdb(net):
        return kit.node(net, "vdbfrompolygons", kit.node(net, "sphere"))

    seen, holds = {}, False
    for source in (volume, vdb):
        for name in ("", "density", "surface", "@name=density", "@name=surface", "0", "*"):
            said = {}
            for file, size in (("TILE", 4), ("TILE", 6), ("TILE_OPEN", 4), ("TILE_ROW", 4), ("TILE_ROWS", 4)):
                try:
                    net = kit.geo()
                    node = kit.node(net, "ml_volumetileinference", source(net), modelfile=model(file), volume=name, tilesize=size, padding=2,
                                    inputfields=1)
                    said[f"{file}, tile {size}"] = wrong(hou, node) or "it cooks"
                except Exception as error:  # noqa: BLE001 -- one that can't be built must not hide the rest
                    said[f"{file}, tile {size}"] = f"not built: {error}"[:200]
            seen[f"{source.__name__}, Volume is {name!r}"] = said
            holds = holds or said["TILE, tile 4"] == "it cooks" != said["TILE, tile 6"]
    return seen, holds or None


@check("M13-volume", "a type that ends in Volume, a resolution of three numbers, and a name attribute when a name is set")
def volume(hou, kit):
    node = base.cooked(kit.node(kit.geo(), "volume", name="density"))
    prim = node.geometry().prims()[0]
    seen = {"type": str(prim.type()), "resolution": tuple(prim.resolution()), "name": node.geometry().findPrimAttrib("name") is not None}
    return seen, seen["type"].endswith(".Volume") and len(seen["resolution"]) == 3 and seen["name"]


@check("M14-layer", "width, height and channels, and no cook")
def layer(hou, kit):
    net = kit.node(hou.node("/obj"), "copnet")
    node = kit.node(net, "constant")
    node.cook(force=True)
    before = node.cookCount()
    got = node.layer(0)
    size = tuple(got.bufferResolution())
    return {"size": size, "channels": got.channelCount(), "cooks": node.cookCount() - before}, len(size) == 2 and node.cookCount() == before


@check("M15-own-operators", "the message names the operator Grow")
def own_operators(hou, kit):
    said = wrong(hou, onnx(kit, "STRANGE"))
    return said, "Grow" in said


@check("M16-epoch-off", "only a real training run can show it")
def epoch_off(hou, kit):
    return "not measured: train a small model once and read its folder", None


@check("M17-picture", "a picture of 8 x 8 gets an error about its size from a model fixed to 16 x 16, and one of 16 x 16 doesn't get that one")
def picture(hou, kit):
    said = {}
    for size in (16, 8):
        net = kit.node(hou.node("/obj"), "copnet")
        node = kit.node(net, "ml_computervisioninference", kit.node(net, "constant"), modelfile=model("PICTURE"), resolution=1,
                        customresolution=(size, size))
        said[size] = wrong(hou, node)
    # This model gives one output where the node wants five, so the right size has an error too, about what comes out.
    if said[16] and said[16] == said[8]:
        return said, None
    size = "input: Mismatch between expected"
    return said, size in said[8] and size not in said[16]


@check("M18-outputs", "3 numbers for each of 8 points take the 24 the model gives, and 7 a point have an error")
def outputs(hou, kit):
    good, bad = wrong(hou, regression(kit, "ROWS")), wrong(hou, regression(kit, "ROWS", size=7))
    return {"3 a point": good, "7 a point": bad}, None if good else bool(bad)


def main(argv=None) -> int:
    return base.main(argv)


if __name__ == "__main__":
    sys.exit(main())
