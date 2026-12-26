"""Broken setups planted in scenes, one fault each, and the scenes that are right."""
import os

import pytest

pytest.importorskip("onnx")
pytest.importorskip("onnxruntime")
from onnx import TensorProto as T  # noqa: E402

import onnx_models as m  # noqa: E402
from model_help import Studio, parms_of  # noqa: E402
from synapse.dive import model as M  # noqa: E402
from synapse.dive.facts import FOUND, NOT_CHECKED, NOT_FOUND, PROVEN, RULED_OUT, UNKNOWN  # noqa: E402


@pytest.fixture
def studio(scene, tmp_path, monkeypatch):
    return Studio(scene, tmp_path, monkeypatch)


def X(data="P", shape=(-1, 3), type="point", dtype="float32", name="x"):
    return dict(name=name, dtype=dtype, shape=shape, type=type, data=data)


Y = dict(name="y", dtype="float32", shape=(-1, 2), type="point", data="out:2")


def test_every_node_type_and_setting_is_in_the_catalogue():
    names = {("Sop", "particlefluidsurface"): "particlefluidsurface::3.0"}
    for key, kind in M.KINDS.items():
        have = parms_of(key[0], names.get(key, key[1]))
        for name in [f.parm for f in kind.files] + [c[0] for c in kind.when] + list(kind.own[:1]):
            assert name in have, (key, name)
        for menu, token in list(kind.when) + ([kind.own] if kind.own else []):
            assert token in have[menu].get("menu_tokens", ()), (key, menu, token)
    for key in M._WRITERS:
        assert parms_of(*key)


def test_every_node_type_with_a_setting_for_a_model_is_known():
    """From the catalogue: a file setting whose name or label says model or ONNX."""
    from stand_in import catalog
    missed = []
    for category in ("Sop", "Cop", "Lop", "Dop", "Object", "Driver", "Top", "Chop"):
        for name, spec in catalog.types(category).items():
            base = name.split("::")
            base = "::".join(base[:-1]) if len(base) > 1 and base[-1].replace(".", "").isdigit() else name
            for p in spec["parms"]:
                if p["type"] == "String" and ("onnx" in p["name"] or p["name"] == "modelfile") and p["name"] != "onnxformat" and (category, base) not in M.KINDS:
                    missed.append((category, name, p["name"]))
    assert not missed


# ------------------------------------------------------------------ thirty and more broken setups


def _plant(studio, proto, inputs, outputs=(Y,), source=None, **more):
    path = proto if isinstance(proto, str) else studio.save(proto)
    source = source if source is not None else studio.points(100, P=3, pscale=1, Cd=3, v=3)
    return studio.onnx(source, path, inputs, outputs, **more)


BROKEN = {
    "no file set": (lambda s: _plant(s, "", [X()]), "onnx1 has no model file."),
    "file missing": (lambda s: _plant(s, str(s.folder / "gone.onnx"), [X()]), "The model file gone.onnx isn't there."),
    "a text file": (lambda s: _plant(s, s.save(b"<html>Not found</html>"), [X()]), "net.onnx is not a model that can be loaded."),
    "cut short": (lambda s: _plant(s, s.save(m.linear(3, 2).SerializeToString()[:-20]), [X()]), "net.onnx is not a model that can be loaded."),
    "empty file": (lambda s: _plant(s, s.save(b""), [X()]), "net.onnx is not a model that can be loaded."),
    "weights file missing": (lambda s: _plant(s, m.away(3)[0], [X()]), "The model keeps its weights in weights.bin, and that file isn't beside it."),
    "weights cut short": (lambda s: (s.save(b"1234", "weights.bin"), _plant(s, m.away(3, length=24)[0], [X()]))[1],
                          "weights.bin, which holds the model's weights, is cut short."),
    "opset too new": (lambda s: _plant(s, m.linear(3, 2, opset=23, ir=10), [X()]),
                      "net.onnx is newer than Houdini's ONNX Runtime can load: operator set 23, and it takes up to 21."),
    "file version too new": (lambda s: _plant(s, m.linear(3, 2, ir=11), [X()]),
                             "net.onnx is newer than Houdini's ONNX Runtime can load: file version 11, and it takes up to 10."),
    "someone else's operator": (lambda s: _plant(s, m.foreign(), [X()], [dict(Y, shape=(-1, 3))]),
                                "net.onnx uses an operator that ONNX Runtime doesn't have: studio.ops:Grow."),
    "nothing wired in": (lambda s: s.onnx(None, s.save(m.linear(3, 2)), [X()], [Y]), "Nothing is wired into onnx1."),
    "one number too many": (lambda s: _plant(s, m.linear(3, 2), [X("P pscale", (-1, 4))]), "The model wants 3 numbers per point. The node sends 4."),
    "one attribute too few": (lambda s: _plant(s, m.linear(7, 2), [X("P Cd", (-1, 6))]), "The model wants 7 numbers per point. The node sends 6."),
    "shape left at its default": (lambda s: _plant(s, m.linear(3, 2), [X(shape=(1,))]), "Input Tensor Shape 1 on onnx1 holds 1 number. 300 arrive."),
    "shape of an older model": (lambda s: _plant(s, m.linear(6, 2), [X("P Cd", (-1, 3))]),
                                "The model wants rows of 6. Input Tensor Shape 1 on the node says 3."),
    "batch size left out": (lambda s: _plant(s, m.same([1, "N", 3]), [X()], [dict(Y, shape=(1, -1, 3))]),
                            "The model wants 1 × any × 3. The node is set to any × 3."),
    "exported for a fixed count": (lambda s: _plant(s, m.same([500, 3]), [X()], [dict(Y, shape=(-1, 3))]), "The model wants exactly 500 points. 100 arrive."),
    "exported for one row": (lambda s: _plant(s, m.same([1, 3]), [X()], [dict(Y, shape=(-1, 3))]), "The model wants exactly 1 point. 100 arrive."),
    "flattened cloud": (lambda s: _plant(s, m.same([1, 150]), [X(shape=(1, -1))], [dict(Y, shape=(1, -1))]),
                        "The model wants 1 × 150, which is 150 numbers. 300 arrive."),
    "double precision": (lambda s: _plant(s, m.linear(3, 2, kind="float64"), [X()], [dict(Y, dtype="float64")]), "The model wants float64. The node sends float32."),
    "whole numbers": (lambda s: _plant(s, m.same(["N", 3], T.INT64), [X()], [dict(Y, dtype="int64", shape=(-1, 3))]), "The model wants int64. The node sends float32."),
    "half precision": (lambda s: _plant(s, m.linear(3, 2, kind="float16"), [X()], [dict(Y, dtype="float16")]), "The model wants float16. The node sends float32."),
    "attribute missing": (lambda s: _plant(s, m.linear(3, 2), [X("rest")]), "There is no point attribute called rest on points1."),
    "attribute on another class": (lambda s: _plant(s, m.linear(3, 2), [X("scale")], source=s.points(100, P=3, detail__scale=3)),
                                   "There is no point attribute called scale on points1."),
    "text attribute": (lambda s: _plant(s, m.linear(3, 2), [X("part")], source=s.points(3, P=3, part=["a", "b", "c"])), "part on points1 holds text, and a model takes numbers."),
    "an input too few": (lambda s: _plant(s, m.two(["N", 3], ["N", 3]), [X()], [dict(Y, shape=(-1, 3))]), "The model takes 2 inputs. The node has 1."),
    "an input too many": (lambda s: _plant(s, m.linear(3, 2), [X(), X("Cd")]), "The model takes 1 input. The node has 2."),
    "inputs swapped": (lambda s: _plant(s, m.two(["N", 3], ["N", 1]), [X("pscale", (-1, 1), name="rest"), X(name="positions")], [dict(Y, shape=(-1, 3)), dict(Y, shape=(-1, 1))]),
                       "Input 1 on the node is called rest, but the model's input 1 is positions."),
    "an output too many": (lambda s: _plant(s, m.linear(3, 2), [X()], [Y, Y]), "The model gives 1 output. The node has 2."),
    "output type": (lambda s: _plant(s, m.linear(3, 2), [X()], [dict(Y, dtype="int32")]), "The model gives float32. The node expects int32."),
    "output shape": (lambda s: _plant(s, m.linear(3, 2), [X()], [dict(Y, shape=(1, 3))]), "The model gives any × 2. The node expects 1 × 3."),
    "a list, not a tensor": (lambda s: _plant(s, m.lists(), [X()]), "The model wants a list, and the node can only send a tensor."),
    "volume missing (M13)": (lambda s: _plant(s, m.same([1, 1, 8, 8, 8]), [X("density", (1, 1, 8, 8, 8), "volume")], [dict(Y, shape=(1, 1, 8, 8, 8))], s.volumes(vel=(8, 8, 8))),
                       "There is no volume called density on volumes1."),
    "volume at another resolution": (lambda s: _plant(s, m.same([1, 1, 8, 8, 8]), [X("density", (1, 1, 8, 8, 8), "volume")], [dict(Y, shape=(1, 1, 8, 8, 8))], s.volumes(density=(16, 8, 8))),
                                     "The model wants 1 × 1 × 8 × 8 × 8, which is 512 numbers. 1,024 arrive."),
    "volumes that differ (M13)": (lambda s: _plant(s, m.same([1, 2, 8, 8, 8]), [X("a b", (1, 2, 8, 8, 8), "volume")], [dict(Y, shape=(1, 2, 8, 8, 8))], s.volumes(a=(8, 8, 8), b=(4, 8, 8))),
                            "The volumes a and b don't have the same resolution."),
}


def unproven(answer, says):
    """What doesn't match is said, and that no Houdini has shown yet whether it matters."""
    assert not answer.found and answer.state == UNKNOWN
    assert answer.headline.startswith(says) and "hasn't seen that rule hold" in answer.headline


@pytest.mark.parametrize("name", BROKEN)
def test_a_broken_setup_is_named(studio, confirm, name):
    build, says = BROKEN[name]
    node = build(studio)
    studio.cook()
    answer = studio.ask(M.check, node)
    if name.endswith("(M13)"):
        unproven(answer, says)
        confirm("M13")
        answer = studio.ask(M.check, node)
    assert answer.state == PROVEN, answer.headline
    assert says in answer.headline
    assert answer.found[0].fix, "no next move"
    assert "—" not in repr(answer) and "no problem" not in repr(answer).lower()


GOOD = {
    "plain": lambda s: _plant(s, m.linear(3, 2), [X()]),
    "two attributes": lambda s: _plant(s, m.linear(7, 2), [X("P,pscale v", (-1, 7))]),
    "another label": lambda s: _plant(s, m.linear(3, 2), [X(name="my positions")]),
    "batch of one": lambda s: _plant(s, m.same([1, "N", 3]), [X(shape=(1, -1, 3))], [dict(Y, shape=(1, -1, 3))]),
    "detail": lambda s: _plant(s, m.linear(3, 2, inputs=(1,)), [X("scale", (1, 3), "detail")], [dict(Y, shape=(1, 2))], s.points(100, P=3, detail__scale=3)),
    "volume": lambda s: _plant(s, m.same([1, 1, 8, 8, 8]), [X("density", (1, 1, 8, 8, 8), "volume")], [dict(Y, shape=(1, 1, 8, 8, 8))], s.volumes(density=(8, 8, 8))),
}


@pytest.mark.parametrize("name", GOOD)
def test_a_setup_that_is_right_is_not_accused(studio, name):
    node = GOOD[name](studio)
    studio.cook()
    answer = studio.ask(M.check, node)
    assert (answer.state, answer.found) == (UNKNOWN, ()), answer.found
    assert answer.headline == "The settings of onnx1 and what arrives fit the model."
    assert "Whether every operator runs on the chosen Execution Provider" in [c.says for c in answer.checks if c.state == NOT_CHECKED]


def test_what_is_missing_is_marked_on_the_side_it_is_missing_from(studio):
    node = BROKEN["attribute missing"][0](studio)
    studio.cook()
    pair = studio.ask(M.check, node).pairs[0]
    assert (pair.arrives, pair.wrong) == ("rest is missing", ("arrives",))


def test_houdinis_own_message_is_passed_on(studio):
    node = _plant(studio, m.linear(3, 2), [X("P pscale", (-1, 4))])
    studio.scene.set_error(node, "Got invalid dimensions for input: x")
    studio.cook()
    assert studio.ask(M.check, node).notes == ("Houdini's own message on onnx1, from the last time it tried: Got invalid dimensions for input: x",)
    studio.scene.set_error(node, "")
    studio.cook()
    assert not studio.ask(M.check, node).notes


# ------------------------------------------------------------------ what it can't tell


def test_nothing_cooks_and_it_says_so(studio):
    node = _plant(studio, m.linear(3, 2), [X("P pscale", (-1, 4))])
    answer = studio.ask(M.check, node)                      # nothing has been cooked
    assert answer.unread[0].path == "/obj/ml/points1" and "Cook it and ask again" in answer.unread[0].why
    assert answer.headline == "The model wants rows of 3. Input Tensor Shape 1 on the node says 4."     # true whatever arrives


def test_a_setting_that_fits_with_data_that_has_not_cooked(studio):
    node = _plant(studio, m.linear(3, 2), [X()])
    answer = studio.ask(M.check, node)
    assert answer.state == UNKNOWN and "not everything could be compared" in answer.headline


@pytest.mark.parametrize("data", ["", "P*", "^Cd"])
def test_a_pattern_or_nothing_in_data_is_not_guessed(studio, data):
    node = _plant(studio, m.linear(3, 2), [X(data)])
    studio.cook()
    answer = studio.ask(M.check, node)
    assert not answer.found and any(c.name == "data" and c.state == NOT_CHECKED for c in answer.checks)


def test_a_vdb_is_not_counted(studio):
    node = _plant(studio, m.same([1, 1, 8, 8, 8]), [X("density", (1, 1, 8, 8, 8), "volume")], [dict(Y, shape=(1, 1, 8, 8, 8))], studio.volumes(density=(16, 8, 8), vdb=True))
    studio.cook()
    assert not studio.ask(M.check, node).found


def test_a_model_path_from_an_expression_on_a_node_that_has_not_cooked(studio):
    node = _plant(studio, m.linear(3, 2), [X()])
    with studio.scene.building():
        node.parm("modelfile").setExpression('chs("../other")')
    answer = studio.ask(M.check, node)
    assert answer.state == UNKNOWN and "expression" in answer.headline


def test_what_it_expects(studio):
    node = _plant(studio, m.linear(3, 2), [X()])
    answer = studio.ask(M.check, node, wants=True)
    assert answer.state == PROVEN and answer.headline == "The model wants 3 numbers in each row, as float32."
    assert answer.expects == "It takes x (any × 3 float32) and gives y (any × 2 float32)."


def test_another_node(studio):
    node = studio.points()
    assert studio.ask(M.check, node).state == NOT_FOUND


# ------------------------------------------------------------------ images


def _cop(studio, size, channels, want, shape, kind="float3", **more):
    net = studio.network("Cop", "images")
    source = studio.image(net, "plate", size, channels, more.pop("cooked", True))
    node = studio.scene.node(net, "onnx", "onnx1", source)
    values = dict(modelfile=studio.save(m.conv(want, want[1])), model_inputs=1, model_input_name1="image", model_input_data1="rgb", node_inputs=1,
                  node_input_name1="rgb", input1_type=kind, model_input_shape1=tuple(shape) + (0,) * (9 - len(shape)),
                  model_output_shape1=(1, 1, *shape[2:], 0, 0, 0, 0, 0))
    values.update(more)
    studio.scene.set(node, **values)
    return node


def test_an_image_at_the_wrong_size(studio):
    node = _cop(studio, (1920, 1080), 3, [1, 3, 512, 512], (1, 3, 512, 512))
    answer = studio.ask(M.check, node)
    assert answer.headline == "The model wants 1 × 3 × 512 × 512, which is 786,432 numbers. 6,220,800 arrive."
    assert answer.found[0].fix == "Turn on Resample Size on onnx1 and set it to 512 x 512."
    assert answer.pairs[0].arrives == "1920 × 1080 pixels × 3: rgb"


def test_the_resample_it_names_makes_it_fit(studio):
    node = _cop(studio, (1920, 1080), 3, [1, 3, 256, 512], (1, 3, 256, 512))
    assert "512 x 256" in studio.ask(M.check, node).found[0].fix
    studio.scene.set(node, resample_enable1=1, resample_size1=(512, 256))
    assert not studio.ask(M.check, node).found


def test_an_image_input_that_is_not_there(studio):
    node = _cop(studio, (512, 512), 3, [1, 3, 512, 512], (1, 3, 512, 512), model_input_data1="beauty")
    assert studio.ask(M.check, node).headline == "Data 1 on onnx1 names beauty, and the node has no input called that."


def test_an_image_that_has_not_cooked(studio):
    node = _cop(studio, (1920, 1080), 3, [1, 3, 512, 512], (1, 3, 512, 512), cooked=False)
    answer = studio.ask(M.check, node)
    assert not answer.found and answer.unread


# ------------------------------------------------------------------ the ready-made nodes


def _regression(studio, proto, source, attribute="P", size=3, **more):
    node = studio.scene.node(studio.geo, "ml_regressioninference", "infer", source)
    studio.scene.set(node, **{**dict(modelfile=studio.save(proto), batch="single", inputs=1, inputtype1="point", inputpointattribute1=attribute,
                                     outputs=1, outputtype1="point", outputpointattribute1="P", outputtuplesize1=size), **more})
    return node


def test_regression_inference_with_another_number_of_points(studio):
    node = _regression(studio, m.linear(300, 300), studio.points(120, P=3))
    studio.cook()
    answer = studio.ask(M.check, node)
    assert answer.headline == "The model wants 300 numbers. The node sends 360."
    assert answer.found[0].fix == "It would fit with 100 points instead of 120."


def test_a_regression_model_with_a_fixed_first_size_is_refused(studio):
    """Houdini 22.0.508: "The model expects a fixed batch size of 1, which is not supported"."""
    node = _regression(studio, m.same([1, 300]), studio.points(100, P=3))
    studio.cook()
    answer = studio.ask(M.check, node)
    assert answer.headline == "The first size of the model is fixed at 1, and infer only runs models that leave it open."
    assert answer.state == PROVEN and "open first size" in answer.found[0].fix
    studio.scene.set(node, batch="multiplepacked")
    studio.cook()
    assert not studio.ask(M.check, node).found


def test_regression_inference_that_fits_and_one_whose_output_does_not(studio, confirm):
    node = _regression(studio, m.linear(300, 300), studio.points(100, P=3))
    studio.cook()
    assert not studio.ask(M.check, node).found
    studio.scene.set(node, outputtuplesize1=7)
    unproven(studio.ask(M.check, node), "The model gives 300 numbers, and 7 numbers per point don't add up to that.")
    confirm("M18")
    assert studio.ask(M.check, node).headline == "The model gives 300 numbers, and 7 numbers per point don't add up to that."


def test_packed_regression_is_left_open(studio):
    node = _regression(studio, m.linear(300, 300), studio.points(120, P=3), batch="multiplepacked")
    studio.cook()
    answer = studio.ask(M.check, node)
    assert not answer.found and any("300 numbers" in c.says for c in answer.checks if c.state == NOT_CHECKED)


@pytest.mark.parametrize("tile, pad", [(48, 4), (24, 4), (32, 0)])
def test_tiles_are_never_called_right_or_wrong(studio, tile, pad):
    """The node sent a whole tile in one row in 22.0.508, so the numbers adding up shows nothing."""
    node = studio.scene.node(studio.geo, "ml_volumetileinference", "tiles", studio.volumes(density=(64, 64, 64)))
    studio.scene.set(node, modelfile=studio.save(m.conv([None, 1, 32, 32, 32], 1, dims=3)), tilesize=tile, padding=pad, inputfields=1)
    answer = studio.ask(M.check, node)
    shape = [c for c in answer.checks if c.name == "shape"]
    assert [c.state for c in shape] == [NOT_CHECKED] and not answer.found
    assert "1 × 32 × 32 × 32" in shape[0].proof and f"Tile Size {tile}, Input Padding {pad}" in shape[0].proof


def test_vision(studio, confirm):
    net = studio.network("Cop", "images")
    node = studio.scene.node(net, "ml_computervisioninference", "detect", studio.image(net, "plate", (1920, 1080), 3))
    studio.scene.set(node, modelfile=studio.save(m.conv([1, 3, 640, 640], 3)), resolution=0)
    unproven(studio.ask(M.check, node), "The model wants a picture of 640 × 640.")
    confirm("M17")
    answer = studio.ask(M.check, node)
    assert answer.headline == "The model wants a picture of 640 × 640. It gets 1920 × 1080."
    studio.scene.set(node, resolution=1, customresolution=(640, 640))
    assert not studio.ask(M.check, node).found


def test_a_model_that_comes_with_houdini_is_left_alone(studio):
    node = studio.scene.node(studio.geo, "neuralpointsurface", "surface", studio.points())
    answer = studio.ask(M.check, node)
    assert not answer.found and "comes with Houdini" in answer.headline
    net = studio.network("Cop", "images")
    answer = studio.ask(M.check, studio.scene.node(net, "neural_cellularautomatacore", "cells"))
    assert not answer.found


# ------------------------------------------------------------------ the whole scene


def _hidden(studio):
    """One at the top, one three subnets down, one in a locked asset that has not loaded, one of images."""
    scene, path = studio.scene, studio.save(m.linear(3, 2))
    source = studio.points(100, P=3, pscale=1)
    studio.onnx(source, path, [X()], [Y])
    net = studio.geo
    for name in ("a", "b", "c"):
        net = scene.node(net, "subnet", name)
    studio.onnx(None, path, [X()], [Y], name="deep", parent=net)

    def build(asset):
        n = asset.createNode("onnx", "inside")
        n.parm("modelfile").set(str(studio.folder / "gone.onnx"))
    scene.asset(studio.geo, "tool", "studio::tool::1.0", build, source, delayed=True)
    cops = studio.network("Cop", "images")
    scene.node(cops, "onnx", "mask")
    scene.node(studio.geo, "mpmsurface", "sand")                       # not set to use a model
    studio.cook()


def test_every_model_in_the_scene(studio):
    _hidden(studio)
    answer = studio.ask(M.scene, studio.scene.hou.node("/"))
    assert [u.target for u in answer.uses] == ["/obj/ml/onnx1", "/obj/images/mask", "/obj/ml/tool/inside", "/obj/ml/a/b/c/deep"]
    assert answer.whole and answer.state == PROVEN
    by = {u.target: u for u in answer.uses}
    assert not by["/obj/ml/onnx1"].found and by["/obj/ml/tool/inside"].headline == "The model file gone.onnx isn't there."
    assert any("locked asset" in n for n in by["/obj/ml/tool/inside"].notes)


def test_a_scene_without_one(studio):
    studio.points()
    assert studio.ask(M.scene, studio.scene.hou.node("/")).state == NOT_FOUND


def test_the_scene_stops_at_its_limit_and_says_so(studio):
    _hidden(studio)
    answer = studio.ask(M.scene, studio.scene.hou.node("/"), budget=M.Budget(nodes=6))
    assert not answer.whole and "stopped after" in answer.unread[0].why


# ------------------------------------------------------------------ the training side


def _training(studio, **more):
    tasks = studio.network("Top", "train")
    folder = str(studio.folder)
    examples = studio.scene.node(studio.geo, "ml_exampleoutput", "examples", studio.points())
    studio.scene.set(examples, sopoutput=folder + "/data/data_set.raw")
    trainer = studio.scene.node(tasks, "ml_trainregression", "trainer")
    studio.scene.set(trainer, **{**dict(datasetfolder=folder + "/data", datasetbasename="data_set", modelsfolder=folder + "/models", modelbasename="model", modelexportappendepoch=0), **more})
    return trainer


def _says(answer, state):
    return [c.says.replace(os.sep, "/") for c in answer.training if c.state == state]


def test_training_from_examples_to_the_node_that_reads_it(studio):
    _training(studio)
    folder = str(studio.folder)
    path = folder + "/models/model.onnx"
    studio.onnx(studio.points(name="p2"), path, [X()], [Y])
    answer = studio.ask(M.scene, studio.scene.hou.node("/"))
    assert _says(answer, FOUND) == ["examples has not written its examples: %s/data/data_set.raw isn't there." % folder,
                                    "trainer trains on %s/data/data_set.raw, which isn't there." % folder]
    assert "onnx1 reads the model trainer trains." in _says(answer, RULED_OUT)
    studio.save(b"x", "data/data_set.raw")
    studio.save(m.linear(3, 2), "models/model.onnx")
    os.utime(path, (1, 1))
    answer = studio.ask(M.scene, studio.scene.hou.node("/"))
    assert _says(answer, FOUND) == ["%s is older than the examples it is trained on." % path]
    assert "trainer trains on what examples writes." in _says(answer, RULED_OUT)


def test_a_missing_model_that_a_training_node_is_set_to_write(studio):
    _training(studio)
    node = studio.onnx(studio.points(name="p2"), str(studio.folder) + "/models/model.onnx", [X()], [Y])
    found = studio.ask(M.check, node).found[0]
    assert found.fix == "Cook trainer to train the model." and "/obj/train/trainer is set to write it" in found.proof


def test_a_model_name_with_the_epoch_in_it_is_not_guessed(studio):
    _training(studio, modelexportappendepoch=1)
    answer = studio.ask(M.scene, studio.scene.hou.node("/"))
    assert "Which node reads what trainer trains" in _says(answer, NOT_CHECKED)


def test_the_same_answer_in_every_world(worlds, tmp_path, monkeypatch):
    studio = Studio(worlds, tmp_path, monkeypatch)
    node = BROKEN["one number too many"][0](studio)
    studio.cook()
    answer = studio.ask(M.check, node)
    if studio.scene.hou.node("/obj/ml/points1").needsToCook():      # a world where Houdini can't say it is up to date
        assert answer.headline.startswith("The model wants rows of 3") and answer.unread
    else:
        assert answer.headline == "The model wants 3 numbers per point. The node sends 4."
