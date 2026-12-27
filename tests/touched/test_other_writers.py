"""Edits that don't go through the command handler still count."""
from types import SimpleNamespace

import pytest

from synapse.host import saved_networks  # noqa: F401 -- imports cleanly with the hook
from synapse.sims import cache_control, first_cache, setups
from synapse.touched import back, capture, ledger, read, record


def counted(scene):
    stamp = record.scene(scene.hou)
    return [(s["tool"], s["paths"]) for s in ledger.lines(stamp["id"], "step")] if stamp else []


def test_a_simulation_setup_names_itself(scene, monkeypatch):
    def build(home, hou_module=None):
        return {"sim_node": home.createNode("null", "sim").path()}
    monkeypatch.setitem(setups.SETUPS, "sand_pile", ("Sand pile", build, ""))
    monkeypatch.setattr(setups.recipes, "cache_sim_versioned",
                        lambda node, **k: {"cache_node": node.parent().createNode("null", "c").path()})
    monkeypatch.setattr(setups, "arrange_children", lambda n: None)
    monkeypatch.setattr(setups, "place_node", lambda n: None)
    made = setups.make("sand_pile", scene.hou)
    assert counted(scene) == []             # itemised, so nothing is left to doubt
    for path in (made["home"], made["home"] + "/sim", made["home"] + "/c"):
        said = read.who(scene.hou.node(path), hou=scene.hou)
        assert said.verdict == read.SYNAPSE_HOLDS and "as part of its sand pile setup" in said.says, said.says


def test_a_setup_is_one_line_when_it_is_not_taken_back(scene):
    home = scene.geo()
    home.createNode("null", "a"), home.createNode("null", "b")
    capture.built(home, "fire_make", scene.hou)
    for window in back.ALL, back.REQUEST:
        got = back.plan(scene.hou, window=window)
        assert [path for path, _ in got.left] == [home.path()] and not got.items


def test_your_last_change_is_all_of_a_step_on_two_nodes(scene):
    """A smoke's Detail is three numbers on three nodes, and no request came with it."""
    home = scene.geo()
    parms = [scene.node(home, "xform", name).parm("scale") for name in ("a", "b")]
    token = capture.before(parms, scene.hou)
    for parm in parms:
        parm.set(3.0)
    capture.after(token, "smoke_step", scene.hou)
    assert len(back.plan(scene.hou, window=back.REQUEST).items) == 2


def test_a_setup_that_cannot_be_read_still_counts(scene, monkeypatch):
    home = scene.geo()
    monkeypatch.setattr(type(home), "allSubChildren", lambda *a, **k: 1 / 0)
    capture.built(home, "fire_make", scene.hou)
    assert counted(scene) == [("fire_make", [home.path()])]


def test_the_setups_words_need_the_log(scene):
    """A copied or typed record doesn't name a setup as fact."""
    home = scene.geo()
    capture.built(home, "fire_make", scene.hou)
    held = record.load(home)
    held["changes"][0]["tool"] = "smoke_make"
    record._write(home, 0, held["changes"])
    said = read.who(home, hou=scene.hou).says
    assert "setup" not in said and "can't check" in said, said


def test_a_cache_added_after_a_solver_names_itself(scene, monkeypatch):
    solver = scene.node(scene.geo(), "null", "solver")
    monkeypatch.setattr(first_cache.recipes, "cache_sim_versioned",
                        lambda node, **k: {"cache_node": node.parent().createNode("null", "c").path()})
    monkeypatch.setattr(first_cache, "place_node", lambda n: None)
    monkeypatch.setattr(scene.hou, "playbar", SimpleNamespace(frameRange=lambda: (1, 24)), raising=False)
    made = first_cache.add(solver.path(), scene.hou)
    assert counted(scene) == []             # nothing else was touched, and the cache has its own record
    assert read.who(scene.hou.node(made["cache"]), hou=scene.hou).says.startswith("SYNAPSE made this node")


def test_playing_the_cache_counts(scene):
    cache = scene.node(scene.geo(), "filecache::2.0", "c")
    reply = cache_control.go_live(cache.path(), hou_module=scene.hou)
    assert reply["ok"], reply["says"]
    assert counted(scene) == [("sim_cache", [cache.path()])]


@pytest.mark.parametrize("state, steps", [("running", 1), ("needs_yes", 0), ("refused", 0)])
def test_a_cache_the_artist_started(scene, monkeypatch, state, steps):
    from synapse.panel import prompt_drive
    monkeypatch.setattr(prompt_drive, "_hou", lambda: scene.hou)
    scene._unsaved = True
    prompt_drive._started({"state": state}, "/obj/geo1/c")
    assert len(counted(scene)) == steps


def test_a_step_from_another_thread_that_cannot_reach_houdini_waits(scene, monkeypatch):
    monkeypatch.setattr(capture, "_on_main", lambda fn: (_ for _ in ()).throw(RuntimeError("busy")))
    capture.step("sim_cache", ["/obj/a"], scene.hou)
    assert capture.unlogged(scene.hou) == 1
