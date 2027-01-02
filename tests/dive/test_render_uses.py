"""What a render would use is read whole: both halves of "at what size, and through which camera?"."""
import pytest

from synapse.panel import both_halves
from synapse.server import render_uses


@pytest.fixture
def stage(scene):
    cam = scene.node("/stage", "camera", "main", primpath="/cameras/main")
    key = scene.node("/stage", "light", "key", cam, primpath="/lights/key")
    sets = scene.node("/stage", "karmarendersettings", "settings", key, camera="/cameras/main",
                      resolutionx=1600, resolutiony=900, res_mode="manual", pathtracedsamples=64, engine="xpu")
    out = scene.node("/stage", "usdrender_rop", "shot", sets)
    scene.display(sets)
    scene.out = out
    return scene


def told(scene, line="what size and camera would it render with?", network="/stage"):
    with scene.read_only():
        return render_uses.line(scene.hou, line, network)


def test_every_part_is_read_at_once(stage):
    stage.cook_all()
    said = told(stage)
    for part in ("/stage/shot", "/cameras/main", "1600 x 900", "64 path traced", "engine xpu", "1 light (/lights/key)", "/stage/settings", "frame 1"):
        assert part in said, (part, said)


def test_a_stage_that_has_not_cooked_is_read_from_the_nodes(stage):
    said = told(stage)
    assert "1600 x 900" in said and "/cameras/main" in said and "has not cooked" in said and "light" not in said


def test_the_settings_nearest_the_render_have_the_last_word(stage):
    with stage.building():
        late = stage.node("/stage", "karmarendersettings", "late", stage.hou.node("/stage/settings"),
                          camera="/cameras/main", resolutionx=640, resolutiony=360, res_mode="manual")
        stage.out.setInput(0, late)
    said = told(stage)
    assert "640 x 360" in said and "1600" not in said


def test_of_two_render_nodes_the_named_one_is_told(stage):
    stage.node("/stage", "usdrender_rop", "preview", stage.hou.node("/stage/settings"))
    assert told(stage).count("A render from") == 2
    only = told(stage, "what camera and size does preview render?")
    assert "/stage/preview" in only and "/stage/shot" not in only


def test_without_a_render_node_the_shown_node_is_told(scene):
    sets = scene.node("/stage", "karmarendersettings", "settings", camera="/cameras/a", resolutionx=640)
    scene.display(sets)
    assert "no render node" in told(scene) and "/cameras/a" in told(scene)


def test_a_render_over_a_range_tells_its_frames(stage):
    """All six of the requests that this was built for had a range, and none of the first tests did."""
    with stage.building():
        out = stage.node("/stage", "usdrender_rop", "range", stage.hou.node("/stage/settings"), trange="normal", f=(12, 96, 1))
        stage.out.destroy()
    assert out is not None and "frames 12 to 96" in told(stage) and "1600 x 900" in told(stage)


@pytest.mark.parametrize("part, gone, kept", [("_frames", "frame 1", "1600 x 900"), ("_from_stage", "light", "/cameras/main")])
def test_one_part_that_fails_leaves_the_others(stage, monkeypatch, part, gone, kept):
    def breaks(*_a):
        raise TypeError("a slice")
    stage.cook_all()
    monkeypatch.setattr(render_uses, part, breaks)
    said = told(stage)
    assert kept in said and "64 path traced" in said and gone not in said


@pytest.mark.parametrize("line", [
    "camera, res and samples pls", "resoluton and frame range", "need the output path and the engine for a sheet",
    "Could you list the camera and the frame range?", "which frames, which camera"])
def test_a_list_of_values_is_a_question_too(line):
    assert both_halves.about_a_render(line)


@pytest.mark.parametrize("line", [
    "could you bump the samples to 256?", "Maybe set samples 64 and motion blur off?", "what's the difference between cpu and xpu",
    "need 96 samples and XPU for this one", "what does pixel samples actually do", "how many points and prims does the box have"])
def test_a_change_or_a_lesson_is_not(line):
    assert not both_halves.about_a_render(line)


def test_an_empty_scene_has_no_line(scene):
    assert told(scene) == ""


@pytest.mark.parametrize("line", [
    "what resolution and camera would a render use?", "which camera does this render through, and how many samples?",
    "is the denoiser on and what size is the picture", "[Context: /stage]\nat what size will it render and with which lights?"])
def test_a_question_about_the_render_with_two_parts(line):
    assert both_halves.about_a_render(line) and both_halves.two_parts(line)


@pytest.mark.parametrize("line", [
    "render frame 12", "set the resolution to 1080 and the samples to 64", "why is my render noisy?", "add a rim light", "", None])
def test_other_lines_are_left_alone(line):
    assert not both_halves.about_a_render(line) and not both_halves.two_parts(line)


def test_one_question_is_not_called_two():
    assert not both_halves.two_parts("what is the intensity of the key light?")


def test_the_model_gets_both_before_its_first_answer(stage, monkeypatch):
    from types import SimpleNamespace
    from synapse.server import main_thread
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **_k: fn())
    worker = SimpleNamespace(_asked=lambda: "what camera and size would it render with?", _open_network="/stage",
                             _system="Rules.\n\n## Current Scene Context\n- Network: /stage\n\nMore.")
    both_halves.prepare(worker)
    scene_block = worker._system.split("More.")[0]
    assert both_halves.HELD in scene_block and "1600 x 900" in scene_block and "/cameras/main" in scene_block


# -- what a render of the scene starts from (server/farm_scene.py) ----------------------------

def starts(scene, path="/stage/settings"):
    from synapse.server import farm_scene
    with scene.read_only():
        return farm_scene.starts_from(scene.hou.node(path))


def test_a_render_starts_from_the_scenes_own_size_and_samples(stage):
    """The samples are those that Karma counts: XPU path traces, and CPU counts primary ones unless told to path trace."""
    stage.hou.node("/stage/settings").parm("samplesperpixel").set(9)
    assert starts(stage) == {"width": 1600, "height": 900, "samples": {"workstation": 64, "local": 9}}
    stage.hou.node("/stage/settings").parm("convergence_mode").set("pathtraced")
    assert starts(stage)["samples"]["local"] == 64


def test_a_height_that_follows_the_camera_is_not_made_up(stage):
    stage.hou.node("/stage/settings").parm("res_mode").set("autoheight")
    assert "width" not in starts(stage) and "height" not in starts(stage) and starts(stage)["samples"]


def test_a_stage_that_houdini_holds_has_the_last_word(stage, monkeypatch):
    from synapse.server import farm_scene
    stage.hou.node("/stage/settings").parm("res_mode").set("autoheight")
    monkeypatch.setattr(farm_scene.walk, "cooked", lambda _node: True)
    monkeypatch.setattr(farm_scene, "_held", lambda _node: {"width": 1920, "height": 804, "path_traced": 256})
    assert (starts(stage)["width"], starts(stage)["height"], starts(stage)["samples"]["workstation"]) == (1920, 804, 256)


def test_the_held_stage_is_read_as_usd(monkeypatch):
    pytest.importorskip("pxr")
    from pxr import Gf, Sdf, Usd, UsdRender
    from synapse.server import farm_scene
    held = Usd.Stage.CreateInMemory()
    made = UsdRender.Settings.Define(held, "/Render/settings")
    made.CreateResolutionAttr(Gf.Vec2i(1920, 804))
    made.GetPrim().CreateAttribute("karma:global:pathtracedsamples", Sdf.ValueTypeNames.Int).Set(256)
    monkeypatch.setattr(farm_scene.walk, "ask", lambda _node, _what: held)
    made.GetPrim().CreateAttribute("karma:global:convergence_mode", Sdf.ValueTypeNames.Token).Set("pathtraced")
    assert farm_scene._held(None) == {"width": 1920, "height": 804, "path_traced": 256, "convergence": "pathtraced"}


def test_a_scene_without_settings_says_nothing(scene):
    scene.node("/stage", "camera", "main", primpath="/cameras/main")
    assert starts(scene, "/stage/main") == {}
