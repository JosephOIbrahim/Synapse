"""Edits that don't go through the command handler still count."""
from types import SimpleNamespace

import pytest

from synapse.host import saved_networks  # noqa: F401 -- imports cleanly with the hook
from synapse.sims import cache_control, first_cache, setups
from synapse.touched import capture, ledger, record


def counted(scene):
    stamp = record.scene(scene.hou)
    return [(s["tool"], s["paths"]) for s in ledger.lines(stamp["id"], "step")] if stamp else []


def test_a_simulation_setup_counts(scene, monkeypatch):
    def build(home, hou_module=None):
        return {"sim_node": home.createNode("null", "sim").path()}
    monkeypatch.setitem(setups.SETUPS, "sand_pile", ("Sand pile", build, ""))
    monkeypatch.setattr(setups.recipes, "cache_sim_versioned",
                        lambda node, **k: {"cache_node": node.parent().createNode("null", "c").path()})
    monkeypatch.setattr(setups, "arrange_children", lambda n: None)
    monkeypatch.setattr(setups, "place_node", lambda n: None)
    made = setups.make("sand_pile", scene.hou)
    assert counted(scene) == [("sim_setup", [made["home"]])]


def test_a_cache_added_after_a_solver_counts(scene, monkeypatch):
    solver = scene.node(scene.geo(), "null", "solver")
    monkeypatch.setattr(first_cache.recipes, "cache_sim_versioned",
                        lambda node, **k: {"cache_node": node.parent().createNode("null", "c").path()})
    monkeypatch.setattr(first_cache, "place_node", lambda n: None)
    monkeypatch.setattr(scene.hou, "playbar", SimpleNamespace(frameRange=lambda: (1, 24)), raising=False)
    made = first_cache.add(solver.path(), scene.hou)
    assert counted(scene) == [("cache_add", [made["cache"]])]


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
