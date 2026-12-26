"""Which node renders, what feeds it, and at which frame (synapse/shot/source.py), on the stand-in Houdini."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
sys.path.insert(0, str(Path(__file__).resolve().parent / "dive"))
pytest.importorskip("numpy")
try:
    from pxr import Usd, UsdGeom
except ImportError:
    pytest.skip("needs OpenUSD", allow_module_level=True)
if not isinstance(getattr(Usd, "__file__", None), str):
    pytest.skip("pxr in sys.modules is not the real package", allow_module_level=True)

from stand_in import Scene, World  # noqa: E402

from synapse.shot import source  # noqa: E402


@pytest.fixture
def scene(monkeypatch):
    made = Scene(World()).install(monkeypatch)
    made.set_frame(12)
    return made


def shot(scene, net="/stage", name="render"):
    cam = scene.node(net, "camera", name + "_cam", primpath="/cam")
    feed = scene.node(net, "null", name + "_feed", cam)
    return feed, scene.node(net, "usdrender_rop", name, feed)


def find(scene, node=""):
    before = scene.fingerprint()
    with scene.read_only():
        found = source.find(scene.hou, node)
    assert scene.fingerprint() == before
    return found


def test_the_node_that_feeds_the_render_is_read_not_the_displayed_one(scene):
    feed, render = shot(scene)
    scene.display(scene.node("/stage", "null", "elsewhere"))
    scene.cook_all()
    found = find(scene)
    assert (found.node, found.source, found.frame) == (render.path(), feed.path(), 12)
    assert not (found.choose or found.would_cook or found.why)


def test_several_render_nodes_are_asked_about_and_a_name_or_the_selection_settles_it(scene):
    first, second = shot(scene, name="a")[1], shot(scene, name="b")[1]
    scene.cook_all()
    assert find(scene).choose == (first.path(), second.path())
    assert find(scene, second.path()).node == second.path()
    with scene.building():
        first.setSelected(True)
    assert find(scene).node == first.path()


def test_a_bypassed_render_node_is_no_choice(scene):
    shot(scene, name="a")
    kept = shot(scene, name="b")[1]
    with scene.building():
        scene.hou.node("/stage/a").bypass(True)
    assert find(scene).node == kept.path()


def test_a_render_node_in_out_names_its_node_by_path(scene):
    cam = scene.node("/stage", "camera", "cam")
    render = scene.node("/out", "usdrender", "farm", loppath=cam.path())
    scene.cook_all()
    assert (find(scene).node, find(scene).source) == (render.path(), cam.path())


def test_a_network_named_whole_stands_for_the_node_it_shows(scene):
    shown = scene.display(scene.node("/stage", "camera", "cam"))
    scene.node("/out", "usdrender", "farm", loppath="/stage")
    assert find(scene).source == shown.path()


def test_a_solaris_network_inside_an_object_counts(scene):
    net = scene.node("/obj", "lopnet", "layout")
    render = shot(scene, net)[1]
    assert find(scene).node == render.path()


def test_what_is_missing_is_said(scene):
    assert "no render node" in find(scene).why
    assert "/stage/gone" in find(scene, "/stage/gone").why
    lone = scene.node("/stage", "usdrender_rop", "lone")
    assert find(scene).node == lone.path() and "Nothing is wired" in find(scene).why
    cam = scene.node("/stage", "camera", "cam")
    assert "doesn't render" in find(scene, cam.path()).why


def test_an_uncooked_source_is_named_and_not_cooked(scene):
    feed, _ = shot(scene)
    scene.reset_counts()
    assert find(scene).would_cook == (feed.path(),)
    assert not scene.cooks


@pytest.mark.parametrize("trange, f, frame", [
    (0, (100, 200, 1), 12), (1, (1, 50, 1), 12), (1, (100, 200, 1), 100), (1, (1, 50, 2), 1), (2, (12, 12, 1), 12)])
def test_the_frame_on_screen_counts_only_where_it_renders(scene, trange, f, frame):
    scene.set(shot(scene)[1], trange=trange, f=f)
    assert find(scene).frame == frame


def test_another_frame_of_a_moving_source_has_to_cook(scene):
    feed, render = shot(scene)
    scene.set(render, trange=1, f=(100, 200, 1))
    scene.cook_all()
    assert not find(scene).would_cook
    with scene.building():
        scene.hou.node("/stage/render_cam").parm("tx").setExpression("$F")
    scene.cook_all()
    assert find(scene).would_cook == (feed.path(),)


def test_what_the_render_node_says_over_the_stage_is_kept(scene):
    scene.set(shot(scene)[1], override_camera="/cam/b", rendersettings="/Render/fine")
    assert (find(scene).camera, find(scene).settings) == ("/cam/b", "/Render/fine")


def test_the_stage_is_our_own_with_every_payload_loaded(scene, tmp_path):
    part = Usd.Stage.CreateNew(str(tmp_path / "part.usda"))
    UsdGeom.Cube.Define(part, "/part/shape")
    part.SetDefaultPrim(part.GetPrimAtPath("/part"))
    part.GetRootLayer().Save()
    feed, _ = shot(scene)
    asset = scene.node("/stage", "pythonscript", "asset", "/stage/render_cam")

    def bring(author, cook):
        author.define("/asset", "Xform").GetPayloads().AddPayload(str(tmp_path / "part.usda"))
    scene.set_python(asset, bring)
    with scene.building():
        feed.setInput(0, asset)
    scene.cook_all()
    theirs = feed.stage()
    theirs.Unload("/asset")
    ours, why = source.stage(scene.hou, find(scene))
    assert not why and ours.GetPrimAtPath("/asset/shape")
    assert not theirs.GetPrimAtPath("/asset").IsLoaded()


def test_a_failed_cook_says_why(scene):
    feed, _ = shot(scene)
    scene.set_error(feed, "the file can't be opened")
    ours, why = source.stage(scene.hou, source.find(scene.hou))
    assert ours is None and "the file can't be opened" in why and feed.path() in why


def test_a_cook_the_artist_stopped_is_called_that(scene, monkeypatch):
    feed, _ = shot(scene)
    stop = type("OperationInterrupted", (Exception,), {})

    def interrupted(*args, **kwargs):
        raise stop("Operation interrupted")
    monkeypatch.setattr(type(feed), "stage", interrupted)
    assert source.stage(scene.hou, source.find(scene.hou)) == (None, source.STOPPED)


def payloads(folder, number):
    """A stage of ``number`` assets, each with a payload that brings in another."""
    def saved(name, build):
        stage = Usd.Stage.CreateNew(str(folder / name))
        build(stage)
        stage.GetRootLayer().Save()
        return stage.GetRootLayer().identifier

    def shape(stage):
        UsdGeom.Cube.Define(stage, "/x/shape")
        stage.SetDefaultPrim(stage.GetPrimAtPath("/x"))
    leaf = saved("leaf.usda", shape)

    def middle(stage):
        stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/m").GetPrim())
        stage.DefinePrim("/m/inner").GetPayloads().AddPayload(leaf)
        stage.DefinePrim("/m/lost").GetPayloads().AddPayload("./gone.usda")
    mid = saved("mid.usda", middle)

    def top(stage):
        for i in range(number):
            prim = stage.DefinePrim("/set/a%d" % i)
            prim.GetPayloads().AddPayload(mid)
            prim.SetInstanceable(i % 2 == 0)
    return saved("top.usda", top)


def everything(stage):
    walk = Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies(Usd.PrimAllPrimsPredicate))
    return ([(str(p.GetPath()), p.IsLoaded(), p.GetTypeName()) for p in walk], stage.GetLoadRules(),
            len(stage.GetCompositionErrors()))


def test_payloads_in_pieces_end_as_all_at_once(tmp_path):
    root = payloads(tmp_path, 90)
    pieces = Usd.Stage.Open(root, Usd.Stage.LoadNone)
    looks = []
    assert source._load(pieces, lambda: looks.append(1))
    assert everything(pieces) == everything(Usd.Stage.Open(root, Usd.Stage.LoadAll))
    assert len(looks) > 2


def test_stopped_while_the_payloads_load(scene, tmp_path):
    root = payloads(tmp_path, 90)
    feed, _ = shot(scene)
    asset = scene.node("/stage", "pythonscript", "asset", "/stage/render_cam")
    scene.set_python(asset, lambda author, cook: [
        author.define("/asset%d" % i, "Xform").GetPayloads().AddPayload(root, "/set/a1") for i in range(40)])
    with scene.building():
        feed.setInput(0, asset)
    scene.cook_all()
    found = find(scene)
    looks = []
    assert source.stage(scene.hou, found, stopped=lambda: looks.append(1) or len(looks) > 1) == (None, source.STOPPED)
    assert len(looks) == 2
    ours, why = source.stage(scene.hou, found, stopped=lambda: False)
    assert not why and ours.GetPrimAtPath("/asset39/inner/shape")
