"""The preview against an event nobody sampled.

The branch below has a small bump that sits between the measured settings. The model is
accepted and is wrong there: no test on other settings can see it. What must hold is that
the original comes out unless asked, that asking "is it right here?" says no, and that a
second try either gets it right or refuses.
"""
import numpy as np
import pytest

from test_learn_help import builder  # noqa: F401 -- a fixture
from synapse.dive import learn
from synapse.dive.learn import check, fit, network, sampling, store, worker
from test_learn_scene import REST, QUADS, bend, deformer

#: in the emptiest part of the two-slider plan, and far narrower than the gap there
NARROW = ((0.75, 0.237), 0.02)
#: for one slider: between samples, but wide enough to be resolved once it is pointed at
FOUND = ((None,), 0.0195)


def with_bump(spot, width, height=0.1):
    def shape(lift, push, more=None):
        out = bend(lift, push)
        away = sum((v - c) ** 2 for v, c in zip((lift, push), spot))
        out[:, 1] += height * np.exp(-away / width ** 2) * REST[:, 0]
        return out
    return shape


def emptiest(sliders):
    plan = sampling.make_plan(sliders)
    used = np.vstack([plan.fit, plan.choose, plan.sealed])
    spots = np.random.default_rng(0).random((20000, sliders)) * 0.8 + 0.1
    gap = np.sqrt(((spots[:, None] - used[None]) ** 2).sum(2)).min(1)
    return spots[gap.argmax()]


def measured(scene, folder, shape, names):
    """A finished job on the stand-in branch, with the preview added after a yes."""
    node = deformer(scene, shape)
    values = {"lift": 0.5, "push": 0.25}
    sliders = [{"parm": f"/obj/geo1/deform/{n}", "name": n, "lo": 0.0, "hi": 1.0,
                "value": values[n]} for n in names]
    data = {"mode": "learn", "node": node.path(), "frame": 1.0, "sliders": sliders,
            "expect": {}, "fingerprint": network.fingerprint(scene.hou, node, sliders)}
    store.write_json(str(folder / "job.json"), data)
    result = worker.run_job(str(folder), scene.hou)
    assert result["state"] == "done", result
    object.__setattr__(scene.hou, "text", type("Text", (), {
        "expandString": staticmethod(lambda s: str(folder.parent))})())
    for name, value in values.items():              # as the artist left them
        scene.set(node, **{name: value})
    with scene.building():
        made = network.build(scene.hou, str(folder))
    switch, preview = scene.hou.node(made["node"]), scene.hou.node(made["preview"])
    model = fit.Model.load(str(folder / "model.npz"))
    rest = bend(0.5, 0.25) if shape is bend else shape(0.5, 0.25)

    def fast(geo, cook):            # what the wrangles compute; they are checked elsewhere
        x = [scene.hou.parm(f"/obj/geo1/deform/{n}").eval() for n in names]
        geo.set_topology((rest + model.predict(x)).astype(np.float32), QUADS)

    for name in ("rest", "model", "solve", "range_warning"):
        scene.set_python(preview.node(name), lambda geo, cook: None)
    def slide(**to):
        """Move the artist's sliders. The stand-in doesn't follow ch(), so the preview is
        marked for a new cook by hand."""
        scene.set(node, **to)
        scene.set_python(preview.node("apply"), fast)

    slide()
    return node, switch, preview, result, slide


def points(node):
    node.cook(force=True)
    return worker.read_points(node.geometry())


def test_the_default_and_a_render_give_the_original_exactly(scene, builder, tmp_path):
    spot = tuple(NARROW[0])
    node, switch, preview, result, slide = measured(scene, tmp_path, with_bump(spot, NARROW[1]),
                                             ["lift", "push"])
    slide(lift=spot[0], push=spot[1])
    original = points(node)
    assert np.array_equal(points(switch), original)             # nobody asked for the preview
    scene.set(switch, preview=1)
    assert not np.array_equal(points(switch), original)         # scrubbing: the preview
    scene.__dict__["window"] = False                            # command line or farm render
    assert switch.parm("input").eval() == 0
    assert np.array_equal(points(switch), original)


def test_a_narrow_event_is_accepted_found_here_and_never_papered_over(scene, builder, tmp_path):
    spot = emptiest(2)
    assert np.allclose(spot, NARROW[0], atol=1e-3)
    shape = with_bump(NARROW[0], NARROW[1])
    node, switch, preview, result, slide = measured(scene, tmp_path, shape, ["lift", "push"])
    assert fit.ALWAYS_TRUE in result["claim"]                   # accepted, and still true below
    fine = learn.check_here(scene.hou, switch, yes=True)
    assert fine["good"] and fine["text"].startswith("Good here")

    slide(lift=NARROW[0][0], push=NARROW[0][1])
    cooks = node.cookCount()
    asked = learn.check_here(scene.hou, switch)
    assert asked["state"] == "needs_yes" and node.cookCount() == cooks
    got = learn.check_here(scene.hou, switch, yes=True)
    assert got["state"] == "checked" and not got["good"], got
    assert got["worst"] == pytest.approx(0.1, rel=0.05)         # the bump's height, in units
    assert got["position"][0] == pytest.approx(1.0) and "+X" in got["where"]
    assert got["text"].startswith("Not good here")
    assert got["note"] == "Checked at 2 settings, 1 was off." and got["note"] in switch.comment()
    assert node.parm("lift").eval() == NARROW[0][0]             # it moved nothing

    plan = learn.improve(scene.hou, str(tmp_path))
    assert plan["state"] == "needs_yes" and "may still be refused" in plan["text"]


def next_job(scene, monkeypatch, tmp_path, old):
    """``improve`` up to the second Houdini, then that Houdini's work run here."""
    shot = tmp_path / "shot.hip"
    shot.write_text("the artist's file")
    hip = type(scene.hou.hipFile)

    def save_as_backup(self):
        made = tmp_path / "copy.hip"
        made.write_text("copy")
        return str(made)

    monkeypatch.setattr(hip, "path", lambda self: str(shot))
    monkeypatch.setattr(hip, "saveAsBackup", save_as_backup, raising=False)
    monkeypatch.setattr(hip, "isNewFile", lambda self: False, raising=False)
    process = type("P", (), {"poll": lambda self: None})
    with scene.building():
        got = learn.improve(scene.hou, old, yes=True, hython="hython",
                            popen=lambda *a, **k: process())
    assert got["state"] == "started", got
    new = got["job"].folder
    assert new != old
    return new, worker.run_job(new, scene.hou)


def test_improve_refuses_what_it_cannot_resolve(scene, builder, monkeypatch, tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    node, switch, _, _, slide = measured(scene, job_dir, with_bump(NARROW[0], NARROW[1]),
                                        ["lift", "push"])
    before = (job_dir / "model.npz").read_bytes()
    slide(lift=NARROW[0][0], push=NARROW[0][1])
    assert not learn.check_here(scene.hou, str(job_dir), yes=True)["good"]
    new, result = next_job(scene, monkeypatch, tmp_path, str(job_dir))
    assert result["state"] == "refused" and "narrow" in result["message"], result
    assert (job_dir / "model.npz").read_bytes() == before       # the preview in use is left alone


def test_improve_makes_it_right_where_it_was_off(scene, builder, monkeypatch, tmp_path):
    spot = float(emptiest(1)[0])
    job_dir = tmp_path / "job"
    job_dir.mkdir()

    def shape(lift, push, more=None):
        out = bend(lift, push)
        out[:, 1] += 0.1 * np.exp(-((lift - spot) / FOUND[1]) ** 2) * REST[:, 0]
        return out

    node, switch, _, _, slide = measured(scene, job_dir, shape, ["lift"])
    slide(lift=spot)
    was = learn.check_here(scene.hou, switch, yes=True)
    assert not was["good"]
    new, result = next_job(scene, monkeypatch, tmp_path, str(job_dir))
    assert result["state"] == "done", result
    assert result["there"][0]["now"] <= was["limit"] < was["worst"]
    data = store.read_json(new + "/job.json")
    assert data["round"] == 1 and data["added"] == [[spot]]
    # judged on settings the first round never looked at
    first = sampling.make_plan(1)
    second = worker.sampling_for(data)[0]
    looked = {round(float(v), 9) for v in np.vstack([first.fit, first.choose, first.sealed])[:, 0]}
    assert not looked & {round(float(v), 9) for v in second.sealed[:, 0]}


def test_nothing_runs_while_switched_off(scene, builder, monkeypatch, tmp_path):
    monkeypatch.delenv("SYNAPSE_LEARN")
    assert learn.check_here(scene.hou, str(tmp_path), yes=True)["state"] == "cannot_tell"
    assert learn.improve(scene.hou, str(tmp_path), yes=True)["state"] == "cannot_tell"
    with pytest.raises(network.BuildRefusal, match="switched off"):
        network.build(scene.hou, str(tmp_path))
    assert check.checks(str(tmp_path)) == []
