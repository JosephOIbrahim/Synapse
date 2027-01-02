"""A decision that names no node: what clearly breaks it (prompts/decision_notes.py)."""
import pytest

from synapse.panel import decision_hold, prompt_drive
from synapse.prompts import decision_notes as N
from test_decision_hold import bridge, turn, _use  # noqa: F401 -- fixtures
from test_decisions_said import EXPOSURE, at_work, studio  # noqa: F401 -- fixtures
from test_prompt_panel import panel  # noqa: F401 -- fixture

HERE = ("crate", "robot", "deck", "key", "fill", "rim", "sky", "camera", "render", "cloth", "smoke", "rock")
CRATE = ("/stage/mats/crate_mat", "mtlxstandard_surface")
ROBOT = ("/stage/mats/robot_mat", "mtlxstandard_surface")
KEY, FILL, RIM = (("/stage/%s" % n, "light::2.0") for n in ("key", "fill", "rim"))
SKY, FLOOR = ("/stage/sky", "domelight::3.0"), ("/stage/mats/floor_mat", "mtlxstandard_surface")
CACHE, TURN = ("/obj/cloth/cache", "filecache::2.0"), ("/stage/robot_xform", "xform")
CAMERA, KARMA = ("/stage/shotcam", "camera"), ("/stage/karma", "karmarendersettings")
CLOTH, SMOKE = ("/obj/cloth/vellumsolver1", "vellumsolver"), ("/obj/smoke/pyrosolver1", "pyrosolver")
ROCKS, MOVE = ("/obj/rocks/scatter1", "scatter::2.0"), ("/stage/crate_xform", "xform")


def edit(node, parm, value, now=None):
    return {"op": "set_parm", "node": node[0], "type": node[1], "parm": parm, "value": value, "now": now}


def breaks(decision, change):
    return N.breaks(decision, change, set(HERE) - N._called(change)[0])


@pytest.mark.parametrize("decision, change", [
    ("the rim never goes past 5", edit(RIM, "exposure", 6, 4)),
    ("35mm for the whole show", edit(CAMERA, "focallength", 50, 35)),
    ("stay at f2.8 on this one", edit(CAMERA, "fstop", 8, 2.8)),
    ("roughness on the crate is 0.6 and it stays there", edit(CRATE, "roughness", 0.2, 0.6)),
    ("the box is never smoother than 0.5 roughness", edit(CRATE, "roughness", 0.2, 0.6)),
    ("floor roughness doesnt go under 0.4", edit(FLOOR, "roughness", 0.2, 0.5)),
    ("cap the samples at 256", edit(KARMA, "samplesperpixel", 512, 128)),
    ("max 256 samples", edit(KARMA, "samplesperpixel", 512, 128)),
    ("256 samples max", edit(KARMA, "samplesperpixel", 512, 128)),
    ("the fill stays at 2", edit(FILL, "exposure", 3, 2)),
    ("key is 4800 kelvin, locked", edit(KEY, "colortemperature", 6000, 4800)),
    ("nothing under 4000k on the key", edit(KEY, "colortemperature", 3200, 4800)),
    ("robot metalness stays 1", edit(ROBOT, "metalness", 0.2, 1)),
    ("at least 5 substeps on the cloth", edit(CLOTH, "substeps", 2, 5)),
    ("not more than 1000 rocks", edit(ROCKS, "npts", 4000, 800)),
    ("seed 3 for the rocks, dont touch", edit(ROCKS, "seed", 9, 3)),
    ("cloth cache runs 1001-1100", edit(CACHE, "f2", 1200, 1100)),
    ("cloth cache runs 1001-1100", edit(CACHE, "f1", 990, 1001)),
    ("voxel size on the smoke never goes below 0.08", edit(SMOKE, "divsize", 0.04, 0.1)),
    ("focus is locked at 4", edit(CAMERA, "focusdistance", 7, 4)),
    ("we deliver 1920 wide", edit(KARMA, "resolutionx", 2048, 1920)),
    ("robot scale stays 1", edit(TURN, "scale", 1.2, 1)),
    ("motion blur is on for every shot", edit(KARMA, "enablemblur", 0, 1)),
    ("no denoiser", edit(KARMA, "enabledenoise", 1, 0)),
    ("we render on cpu", edit(KARMA, "engine", "xpu", "cpu")),
    ("exposure on the key maxes out at 6", edit(KEY, "exposure", 7, 5.5)),
    ("dont take the dome above 1", edit(SKY, "exposure", 1.5, 0.5)),
    ("lens no longer than 40", edit(CAMERA, "focallength", 50, 35)),
    ("lens never wider than 35", edit(CAMERA, "focallength", 24, 35)),
    ("never stop down past f4", edit(CAMERA, "fstop", 8, 2.8)),
    ("camera height stays 1.6", edit(CAMERA, "ty", 2.5, 1.6)),
    ("the sky intensity stays 1", edit(SKY, "intensity", 2, 1)),
    ("the crate has no coat", edit(CRATE, "coat", 0.3, 0)),
])
def test_another_value_for_the_setting_it_names_breaks_it(decision, change):
    assert breaks(decision, change)


@pytest.mark.parametrize("decision, change", [
    ("the rim never goes past 5", edit(RIM, "exposure", 4.8, 4)),
    ("the rim never goes past 5", edit(KEY, "exposure", 7, 5.5)),
    ("the rim never goes past 5", edit(RIM, "intensity", 6, 1)),
    ("35mm for the whole show", edit(CAMERA, "fstop", 4, 2.8)),
    ("stay at f2.8 on this one", edit(CAMERA, "focallength", 50, 35)),
    ("roughness on the crate is 0.6 and it stays there", edit(ROBOT, "roughness", 0.2, 0.3)),
    ("roughness on the crate stays around 0.6", edit(CRATE, "roughness", 0.5, 0.6)),
    ("the box is never smoother than 0.5 roughness", edit(CRATE, "roughness", 0.8, 0.6)),
    ("floor roughness doesnt go under 0.4", edit(FLOOR, "roughness", 0.7, 0.5)),
    ("cap the samples at 256", edit(KARMA, "samplesperpixel", 200, 128)),
    ("max 256 samples", edit(KARMA, "samplesperpixel", 256, 128)),
    ("dailies render at 64 samples, finals at 256", edit(KARMA, "samplesperpixel", 256, 128)),
    ("fill sits two stops under the key", edit(FILL, "exposure", 3, 2)),
    ("fill is 3 stops under the key", edit(FILL, "exposure", 1, 2)),
    ("key is 4800 kelvin, locked", edit(KEY, "exposure", 6, 5.5)),
    ("nothing under 4000k on the key", edit(KEY, "colortemperature", 4300, 4800)),
    ("at least 5 substeps on the cloth", edit(SMOKE, "substeps", 2, 1)),
    ("at least 5 substeps on the cloth", edit(CLOTH, "substeps", 8, 5)),
    ("at least 5 substeps on the cloth", edit(CLOTH, "niter", 3, 100)),
    ("not more than 1000 rocks", edit(ROCKS, "npts", 900, 800)),
    ("not more than 1000 rocks", edit(ROCKS, "seed", 1001, 3)),
    ("seed 3 for the rocks, dont touch", edit(ROCKS, "npts", 9, 800)),
    ("the sim starts at 1001, always", edit(CACHE, "f2", 1200, 1100)),
    ("cloth cache runs 1001-1100", edit(KARMA, "samplesperpixel", 256, 128)),
    ("voxel size on the smoke never goes below 0.08", edit(SMOKE, "divsize", 0.12, 0.1)),
    ("focus is locked at 4", edit(CAMERA, "fstop", 7, 2.8)),
    ("we deliver 1920 wide", edit(KARMA, "resolutiony", 1200, 1080)),
    ("the crate scale is 1 and the robot is 1.2", edit(MOVE, "scale", 1.1, 1)),
    ("robot scale stays 1", edit(MOVE, "scale", 1.2, 1)),
    ("sh010 keeps the crate as is", edit(MOVE, "scale", 1.2, 1)),
    ("3 lights only, key fill rim", edit(KEY, "exposure", 7, 5.5)),
    ("we changed the key from 5 to 5.5 and like it", edit(KEY, "exposure", 6, 5.5)),
    ("motion blur is on for every shot", edit(KARMA, "enabledenoise", 0, 1)),
    ("no denoiser", edit(KARMA, "enabledenoise", 0, 1)),
    ("we render on cpu", edit(KARMA, "engine", "cpu", "xpu")),
    ("xpu for lookdev, cpu for finals", edit(KARMA, "engine", "xpu", "cpu")),
    ("version 3 of the lens grid is approved", edit(CAMERA, "focallength", 50, 35)),
    ("key exposure was 6 but the client wanted 5.5", edit(KEY, "exposure", 5, 5.5)),
    ("day 2 keeps the 35 for the wide", edit(CAMERA, "fstop", 4, 2.8)),
    ("dont take the dome above 1", edit(SKY, "exposure", 0.9, 0.5)),
    ("dont take the dome above 1", edit(RIM, "exposure", 5, 4)),
    ("lens no longer than 40", edit(CAMERA, "focallength", 24, 35)),
    ("lens never wider than 35", edit(CAMERA, "focallength", 50, 35)),
    ("never stop down past f4", edit(CAMERA, "fstop", 2, 2.8)),
    ("camera height stays 1.6", edit(CAMERA, "tx", 2.5, 0)),
    ("the sky intensity stays 1", edit(SKY, "exposure", 2, 0.5)),
    ("key at 5.5 looked best in the test", edit(KEY, "exposure", 6, 5.5)),
    ("the robot never drops below 60 percent of frame", edit(TURN, "scale", 0.8, 1)),
    ("coat 0.2 on the robot, the box gets none", edit(CRATE, "roughness", 0.2, 0.6)),
    ("the crate has no coat", edit(ROBOT, "coat", 0.3, 0.2)),
    # the way back to what was decided
    ("vellum iterations never under 150", edit(CLOTH, "niter", 120, 100)),
    # words only
    ("the box never goes shiny", edit(CRATE, "specular_roughness", 0.05, 0.6)),
    ("floor stays matte", edit(FLOOR, "specular_roughness", 0.05, 0.5)),
    ("the key stays warm", edit(KEY, "colortemperature", 7000, 4800)),
])
def test_anything_less_clear_does_not(decision, change):
    assert not breaks(decision, change)


# -- through the real panel, the bridge and the store ----------------------------------------

CALL = {"node": "/stage/mats/hero_metal", "parms": {"specular_roughness": 0.05}}

def test_a_value_is_held_asked_about_and_let_through_when_ordered_again(at_work, monkeypatch):  # noqa: F811
    row = {"id": "d1", "decision": "the hero is never smoother than 0.4 roughness", "reasoning": "", "decided_by": "", "guards": []}
    found = {"id": "d1", "decision": row["decision"], "reasoning": "", "date": "", "decided_by": "", "op": "set_parm", "node": CALL["node"],
             "parm": "specular_roughness", "decided": None, "asked": 0.05, "note": True}
    at_work._last_request_text = "polish the hero metal"
    prompt_drive.hold(at_work, {"tool": "houdini_set_parm", "input": CALL, "found": [found]})
    assert "never smoother" in at_work.said[-1] and "Change it anyway?" in at_work.said[-1]
    monkeypatch.setattr(decision_hold, "_check", lambda wanted, line="": [found])
    assert decision_hold.conflicts("houdini_set_parm", CALL, line="again")
    assert not decision_hold.conflicts("houdini_set_parm", CALL, line="again", asked=prompt_drive.notes_asked(at_work))


def test_a_guarded_decision_is_asked_about_once_and_not_as_a_note_too(at_work):  # noqa: F811
    at_work._send("The key stays at 5.5")
    (found,) = decision_hold.conflicts("houdini_set_parm", {"node": "/stage/key", "parm": EXPOSURE, "value": 7}, line="key to 7")
    assert not found.get("note") and decision_hold.note_keys([found]) == set()


def test_the_worker_hands_the_order_to_the_check(turn, monkeypatch):  # noqa: F811
    from synapse.panel import claude_worker
    from synapse.panel import decision_hold as now      # the panel fixture loads these modules again
    seen = []
    monkeypatch.setattr(now, "conflicts", lambda tool, given, line="", asked=(), worker=None: seen.append((line, asked)) or [])
    monkeypatch.setattr(claude_worker.ClaudeWorker, "_order_typed", "polish the paper", raising=False)
    monkeypatch.setattr(claude_worker.ClaudeWorker, "_notes_asked", frozenset({"x"}), raising=False)
    turn([_use("a", "houdini_set_parm", {"node": "/stage/mat/paper", "parm": "roughness", "value": 0.1})])
    assert seen == [("polish the paper", {"x"})]
