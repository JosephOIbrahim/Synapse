"""The measuring process and the artist's side of it, on the stand-in Houdini."""
import json
import os

import numpy as np
import pytest

from synapse.dive.learn import fit, job, network, store, vex, worker

G = np.linspace(0.0, 1.0, 9)
U, V = np.meshgrid(G, G)
REST = np.c_[U.ravel(), 0.1 * np.sin(3 * U).ravel(), V.ravel()]
QUADS = [[r * 9 + c, r * 9 + c + 1, r * 9 + c + 10, r * 9 + c + 9]
         for r in range(8) for c in range(8)]


def bend(lift, push, extra=None):
    out = REST.copy()
    out[:, 1] += 0.3 * lift * REST[:, 0] ** 2
    out[:, 0] += 0.1 * np.sin(2 * push) * REST[:, 2]
    return out


def deformer(scene, function=bend):
    """/obj/geo1/deform with two decimal sliders and a cook that follows them."""
    g = scene.geo()
    calls = []

    def run(geo, cook):
        calls.append(1)
        points, prims = REST, QUADS
        made = function(cook.parm("lift"), cook.parm("push"), (cook, len(calls)))
        if isinstance(made, tuple):
            made, prims = made
        geo.set_topology(made.astype(np.float32), prims)

    node = scene.wrangle(g, "deform", run=run)
    with scene.building():
        scene.add_spare(node, "lift", 0.5)
        scene.add_spare(node, "push", 0.25)
    scene.cook_all()
    return node


def write_job(folder, mode, **more):
    sliders = [{"parm": f"/obj/geo1/deform/{n}", "name": n, "lo": 0.0, "hi": 1.0, "value": v}
               for n, v in (("lift", 0.5), ("push", 0.25))]
    data = {"mode": mode, "node": "/obj/geo1/deform", "frame": 1.0, "sliders": sliders,
            "steps": 5, "expect": {}, **more}
    store.write_json(str(folder / "job.json"), data)
    return data


def test_xray_measures_every_setting_once_and_resumes(scene, tmp_path):
    node = deformer(scene)
    write_job(tmp_path, "xray")
    result = worker.run_job(str(tmp_path), scene.hou)
    assert result["state"] == "done", result
    lines = "\n".join(result["report"]["lines"])
    assert "lift (0 to 1" in lines and "push" in lines
    lift = result["report"]["sliders"][0]
    assert lift["travel"] == pytest.approx(0.15, rel=1e-5)
    before = node.cookCount()
    assert worker.run_job(str(tmp_path), scene.hou)["state"] == "done"
    assert node.cookCount() - before <= 5              # only the checks cook again


def test_learn_accepts_a_smooth_branch(scene, tmp_path):
    deformer(scene)
    write_job(tmp_path, "learn")
    result = worker.run_job(str(tmp_path), scene.hou)
    assert result["state"] == "done", result
    model = fit.Model.load(str(tmp_path / "model.npz"))
    assert model.names == ["lift", "push"]
    # the model's moves are from the shape at the sliders' current values
    guess = bend(0.5, 0.25) + model.predict([0.8, 0.9])
    assert np.abs(guess - bend(0.8, 0.9)).max() < result["verdict"]["limit"]


def rewired(lift, push, more):
    return (bend(lift, push), QUADS[:-1] if lift > 0.9 else QUADS)


def seeded(lift, push, more):
    return bend(lift, push) + 0.01 * np.random.default_rng(more[1]).random((len(REST), 1))


def over_time(lift, push, more):
    return bend(lift, push) + 0.001 * more[0].frame


@pytest.mark.parametrize("function, words", [
    (rewired, "rewired"), (seeded, "two different shapes"), (over_time, "changes with the frame")])
def test_learn_refuses_with_the_reason(scene, tmp_path, function, words):
    deformer(scene, function)
    write_job(tmp_path, "learn")
    result = worker.run_job(str(tmp_path), scene.hou)
    assert result["state"] == "refused" and words in result["message"], result
    assert not (tmp_path / "model.npz").exists()


def test_a_copy_that_differs_from_the_artists_scene_is_refused(scene, tmp_path):
    deformer(scene)
    write_job(tmp_path, "xray", expect={"sha": "0" * 64})
    assert "same shape as your scene" in worker.run_job(str(tmp_path), scene.hou)["message"]


def test_stop_and_the_time_allowed(scene, tmp_path):
    deformer(scene)
    write_job(tmp_path, "xray")
    (tmp_path / "stop").write_text("")
    assert worker.run_job(str(tmp_path), scene.hou)["state"] == "stopped"
    (tmp_path / "stop").unlink()
    write_job(tmp_path, "xray", max_seconds=60)
    ticks = iter(range(0, 100000, 10))                 # every cook "takes" ten seconds
    result = worker.run_job(str(tmp_path), scene.hou, clock=lambda: next(ticks))
    assert result["state"] == "needs_yes" and "minutes" in result["message"]


# -- the artist's side --------------------------------------------------------------------------
def asked(scene, **more):
    return job.plan(scene.hou, "/obj/geo1/deform",
                    [{"parm": "/obj/geo1/deform/lift", "lo": 0, "hi": 1},
                     {"parm": "/obj/geo1/deform/push", "lo": 0, "hi": 1}], **more)


def test_learning_is_off_until_switched_on(scene, monkeypatch):
    deformer(scene)
    monkeypatch.delenv("SYNAPSE_LEARN", raising=False)
    with pytest.raises(job.PlanRefusal, match="switched off"):
        asked(scene)


def test_the_plan_reads_only(scene, monkeypatch):
    deformer(scene)
    monkeypatch.setenv("SYNAPSE_LEARN", "1")
    before = scene.fingerprint()
    with scene.read_only():
        planned = asked(scene, mode="learn", seconds_per_cook=2.0)
    assert scene.fingerprint() == before
    assert planned["points"] == len(REST) and planned["sha"]
    assert "second Houdini" in planned["text"] and "minutes" in planned["text"]
    with pytest.raises(job.PlanRefusal, match="needs your yes"):
        job.start(scene.hou, planned)


class Process:
    def __init__(self, code=None):
        self.code, self.killed = code, False

    def poll(self):
        return self.code

    def kill(self):
        self.killed = True


def test_start_copies_the_scene_and_never_saves_over_it(scene, monkeypatch, tmp_path):
    deformer(scene)
    monkeypatch.setenv("SYNAPSE_LEARN", "1")
    shot = tmp_path / "shot.hip"
    shot.write_text("the artist's file")
    hip = type(scene.hou.hipFile)

    def save_as_backup(self):
        (tmp_path / "backup").mkdir(exist_ok=True)
        made = tmp_path / "backup" / "shot_bak1.hip"
        made.write_text("copy")
        return str(made)

    monkeypatch.setattr(hip, "path", lambda self: str(shot))
    monkeypatch.setattr(hip, "saveAsBackup", save_as_backup, raising=False)
    monkeypatch.setattr(hip, "isNewFile", lambda self: False, raising=False)
    ran = []

    def popen(command, **kwargs):
        ran.append(command)
        return Process()

    running = job.start(scene.hou, asked(scene), yes=True, hython="hython", popen=popen)
    assert shot.read_text() == "the artist's file"
    assert os.path.dirname(running.scene_copy) == str(tmp_path) and os.path.exists(running.scene_copy)
    assert ran[0][0] == "hython" and ran[0][1].endswith("run.py")
    compile(open(ran[0][1]).read(), "run.py", "exec")
    data = store.read_json(os.path.join(running.folder, "job.json"))
    assert data["original"] == str(shot) and data["hip"] == running.scene_copy
    assert running.poll()["state"] == "running"
    running.stop()
    assert os.path.exists(os.path.join(running.folder, "stop"))
    running.process.code = 1
    assert running.poll()["state"] == "stopped"
    assert not os.path.exists(running.scene_copy)


def test_a_process_that_never_started_says_so(tmp_path):
    got = job.Job(str(tmp_path), Process(3), str(tmp_path / "x.synapse_1.hip")).poll()
    assert got["state"] == "failed" and "licence" in got["message"]


# -- the fast copy --------------------------------------------------------------------------------
class Note:
    def setText(self, text):
        self.text = text

    def setPosition(self, place):
        self.place = place


class Template:
    def __init__(self, name, label, components, default_value=(), min=0.0, max=1.0, **more):
        self.name, self.default = name, default_value[0]


@pytest.fixture
def builder(scene, monkeypatch):
    """What the stand-in doesn't have yet: spare sliders, sticky notes, template classes."""
    notes = []
    base = type(scene.obj).__mro__[-3]                  # NodeBase

    class Group(list):
        pass

    monkeypatch.setattr(base, "parmTemplateGroup", lambda self: Group(), raising=False)
    monkeypatch.setattr(base, "setParmTemplateGroup",
                        lambda self, group: [scene.add_spare(self, t.name, t.default) for t in group],
                        raising=False)

    def sticky(self):
        notes.append(Note())
        return notes[-1]

    monkeypatch.setattr(base, "createStickyNote", sticky, raising=False)
    object.__setattr__(scene.hou, "FloatParmTemplate", Template)
    object.__setattr__(scene.hou, "Vector2", lambda x, y: (x, y))
    return notes


def test_the_copy_is_built_beside_the_original_which_is_untouched(scene, builder):
    node = deformer(scene)
    parent = node.parent()
    wiring = {n.path(): n.inputs() for n in parent.children()}
    spec = write_job_data = [
        {"parm": f"/obj/geo1/deform/{n}", "name": n, "lo": 0.0, "hi": 1.0, "value": 0.5}
        for n in ("lift", "push")]
    with scene.building():
        subnet = network.build_network(scene.hou, node, {"sliders": spec}, "$HIP/ml/synapse/x",
                                       "typepoint", "off by little")
    assert subnet.name() == "deform_fast"
    assert {n.path(): n.inputs() for n in parent.children() if n.path() != subnet.path()} == wiring
    inside = {c.name(): c for c in subnet.children()}
    assert set(inside) == {"rest", "model", "solve", "apply", "normals", "range_warning", "OUT_FAST"}
    assert subnet.parm("s0").keyframes()[0].expression() == 'ch("../deform/lift")'
    assert inside["rest"].parm("file").unexpandedString() == "$HIP/ml/synapse/x/rest.bgeo.sc"
    assert inside["solve"].parm("class").evalAsString() == "detail"
    assert 'ch("../s0"), ch("../s1")' in inside["solve"].parm("snippet").unexpandedString()
    assert inside["apply"].inputs() == (inside["rest"], inside["model"], inside["solve"])
    assert inside["range_warning"].parm("severity1").evalAsString() == "warn"
    assert "off by little" in builder[0].text


class Geometry:
    """Records what write_model_geometry puts in a geometry."""
    made = []

    def __init__(self):
        self.point, self.detail, self.count, self.saved = {}, {}, 0, ""
        Geometry.made.append(self)

    def createPoints(self, positions):
        self.count = len(positions)

    def addAttrib(self, kind, name, default):
        pass

    addArrayAttrib = addAttrib

    def setPointFloatAttribValuesFromString(self, name, data, float_type=None):
        self.point[name] = np.frombuffer(data, np.float32).reshape(self.count, 3)

    def setGlobalAttribValue(self, name, value):
        self.detail[name] = value

    def saveToFile(self, path):
        self.saved = path


def a_model(kind, degree=2, sliders=2):
    rng = np.random.default_rng(2)
    z = rng.random((11, sliders)) * 2 - 1
    pw = fit.powers(sliders, degree)
    return fit.Model([f"s{i}" for i in range(sliders)], [-2.0] * sliders, [3.0] * sliders, kind,
                     0.6, z, rng.standard_normal((11, 3)) * 0.1, pw,
                     rng.standard_normal((len(pw), 3)), rng.standard_normal(15),
                     rng.standard_normal((3, 15)))


def written(scene, model, tmp_path):
    object.__setattr__(scene.hou, "Geometry", Geometry)
    Geometry.made.clear()
    network.write_model_geometry(scene.hou, model, str(tmp_path / "model.bgeo.sc"))
    return Geometry.made[0]


@pytest.mark.parametrize("kind", sorted(vex.KINDS))
def test_the_wrangles_own_text_computes_the_models_numbers(scene, tmp_path, kind):
    """The VEX is compiled as C++ with stand-ins for its few functions, fed the written model
    file's attributes, and run. It is not the VEX compiler: that only exists on the PC."""
    import shutil
    import subprocess
    if not shutil.which("g++"):
        pytest.skip("no C++ compiler here")
    model = a_model(kind)
    geo = written(scene, model, tmp_path)
    x = [0.7, -1.3]
    detail = []
    for name, value in geo.detail.items():
        values = value if isinstance(value, tuple) else (value,)
        detail.append('{"%s", {%s}}' % (name, ", ".join(repr(float(v)) for v in values)))
    solve = vex.solve_code(["s0", "s1"]).replace("float x[] = array(", "vec x = make(")
    solve = solve.replace("f[]@synapse_w = w;", "out_w = w;")
    solve = solve.replace("i@synapse_outside", "out_outside")
    for name in ("centres", "weights", "powers", "poly", "lo", "hi", "z", "w"):
        solve = solve.replace(f"float {name}[]", f"vec {name}")
    program = r"""
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <map>
#include <string>
#include <vector>
typedef std::vector<double> vec;
static std::map<std::string, vec> DETAIL = {%s};
struct Attr { vec v; operator int() const { return (int)v.at(0); }
  operator double() const { return v.at(0); } operator float() const { return (float)v.at(0); }
  operator vec() const { return v; } };
static Attr detail(int, const char* name) { return Attr{DETAIL.at(name)}; }
static double ch(const char* path) { return std::string(path) == "../s0" ? %r : %r; }
template <class... A> vec make(A... a) { return vec{a...}; }
static void resize(vec& v, int n) { v.resize(n); }
using std::exp; using std::sqrt; using std::log; using std::abs; using std::max;
int main() {
  vec out_w; int out_outside = 0;
  %s
  for (double v : out_w) printf("%%.17g ", v);
  printf("\n%%d\n", out_outside);
}
""" % (", ".join(detail), x[0], x[1], solve)
    (tmp_path / "solve.cpp").write_text(program)
    subprocess.run(["g++", "-std=c++17", "-o", str(tmp_path / "solve"), str(tmp_path / "solve.cpp")],
                   check=True)
    lines = subprocess.run([str(tmp_path / "solve")], capture_output=True, text=True,
                           check=True).stdout.split("\n")
    weights = np.array(lines[0].split(), float)
    # the apply wrangle: mean + sum of strength x stored shape, per point
    offset = geo.point["mean"] + sum(w * geo.point[f"b{c}"] for c, w in enumerate(weights))
    assert np.allclose(offset, model.predict(x), atol=1e-5)
    assert lines[1] == "0"


class Fast:
    def __init__(self, scene, model, rest, error):
        self.scene, self.model, self.rest, self.error = scene, model, rest, error

    def node(self, name):
        return self

    def cook(self):
        pass

    def errors(self):
        return ()

    def geometry(self):
        x = [self.scene.hou.parm(f"/obj/geo1/deform/{n}").eval() for n in ("lift", "push")]
        points = (self.rest + self.model.predict(x) + self.error).astype(np.float32)

        class Out:
            def pointFloatAttribValuesAsString(self, name):
                return points.tobytes()

        return Out()


@pytest.mark.parametrize("error, seconds, state, words", [
    (0.0, (1.0, 0.01), "done", ""),
    (0.05, (1.0, 0.01), "refused", "does not match"),
    (0.0, (1.0, 0.9), "refused", "times faster")])
def test_the_built_copy_is_checked_against_the_real_branch(scene, builder, monkeypatch, tmp_path,
                                                          error, seconds, state, words):
    deformer(scene)
    write_job(tmp_path, "learn")
    object.__setattr__(scene.hou, "Geometry", Geometry)
    real, fast = seconds
    now = [0.0]
    slow = {"cooking": True}

    def clock():
        now[0] += (real if slow["cooking"] else fast) / 2
        return now[0]

    def fake_build(hou, target, data, folder, normals, note):
        slow["cooking"] = False
        model = fit.Model.load(str(tmp_path / "model.npz"))
        rest = bend(0.5, 0.25).astype(np.float32)
        return Fast(scene, model, rest, error)

    monkeypatch.setattr(network, "build_network", fake_build)
    from stand_in.geometry import Geometry as Real
    monkeypatch.setattr(Real, "saveToFile", lambda self, path: None, raising=False)
    result = worker.run_job(str(tmp_path), scene.hou, build=network.prove, clock=clock)
    assert result["state"] == state and words in result.get("message", ""), result
    assert (tmp_path / "model.onnx").exists()
    if state == "done":
        assert result["speedup"] == pytest.approx(100, rel=0.01)


def test_a_branch_that_writes_a_file_when_it_cooks_is_not_measured(scene, tmp_path):
    node = deformer(scene)
    with scene.building():
        writer = node.parent().createNode("file", "cache_out")
        writer.parm("filemode").set("write")
        node.setInput(0, writer)
    write_job(tmp_path, "xray")
    result = worker.run_job(str(tmp_path), scene.hou)
    assert result["state"] == "refused" and "writes a file" in result["message"], result


def test_a_disk_that_fills_up_is_named(scene, tmp_path, monkeypatch):
    deformer(scene)
    write_job(tmp_path, "xray")

    def full(path, sample):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(store, "write_sample", full)
    result = worker.run_job(str(tmp_path), scene.hou)
    assert result["state"] == "failed" and "No space left" in result["message"]


def test_after_a_yes_the_copy_knows_when_the_original_moved_on(scene, builder, tmp_path):
    node = deformer(scene)
    with scene.building():
        scene.add_spare(node, "seed", 3.0)              # not one of the learned sliders
    data = write_job(tmp_path, "learn")
    data["fingerprint"] = network.fingerprint(scene.hou, node, data["sliders"])
    store.write_json(str(tmp_path / "job.json"), data)
    with pytest.raises(network.BuildRefusal, match="nothing to build"):
        network.build(scene.hou, str(tmp_path))
    store.write_json(str(tmp_path / "result.json"), {
        "state": "done", "claim": "On 64 settings it never saw.", "normals": "",
        "verdict": {"typical": 0.001, "worst_at": {"lift": 0.2}}, "speedup": 12.0})
    object.__setattr__(scene.hou, "text", type("Text", (), {
        "expandString": staticmethod(lambda s: str(tmp_path.parent))})())
    with scene.building():
        built = network.build(scene.hou, str(tmp_path))
    copy = scene.hou.node(built["node"])
    assert "12 times faster" in builder[0].text and "never saw" in builder[0].text
    assert copy.node("rest").parm("file").unexpandedString() == f"$HIP/{tmp_path.name}/rest.bgeo.sc"
    assert built["source_check"] in ("same", "cannot_tell")
    scene.set(node, lift=0.9)                           # moving a learned slider is not a change
    assert network.status(scene.hou, copy)["state"] != "changed"
    scene.set(node, seed=4.0)
    moved = network.status(scene.hou, copy)
    assert moved["state"] == "changed" and "seed" in " ".join(moved["reasons"])
    with pytest.raises(network.BuildRefusal, match="changed since"):
        network.build(scene.hou, str(tmp_path))


def test_an_unforeseen_error_still_leaves_a_result(scene, tmp_path, monkeypatch):
    deformer(scene)
    write_job(tmp_path, "xray")
    monkeypatch.setattr(worker, "run_xray", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        worker.run_job(str(tmp_path), scene.hou)
    assert store.read_json(str(tmp_path / "result.json"))["state"] == "failed"


def test_a_branch_inside_a_locked_asset_is_refused_before_anything_starts(scene, monkeypatch):
    node = deformer(scene)
    monkeypatch.setenv("SYNAPSE_LEARN", "1")
    for name in ("isInsideLockedHDA", "isEditableInsideLockedHDA"):
        monkeypatch.setattr(type(node), name, lambda self, n=name: n == "isInsideLockedHDA",
                            raising=False)
    with pytest.raises(job.PlanRefusal, match="locked asset"):
        asked(scene, mode="learn")


def test_measurements_are_not_reused_for_sliders_in_another_order(scene, monkeypatch, tmp_path):
    node = deformer(scene)
    monkeypatch.setenv("SYNAPSE_LEARN", "1")
    hip = type(scene.hou.hipFile)
    monkeypatch.setattr(hip, "isNewFile", lambda self: False, raising=False)
    planned = asked(scene)
    old = write_job(tmp_path, "xray")
    old["sliders"].reverse()
    old["fingerprint"] = network.fingerprint(scene.hou, node, planned["sliders"])
    store.write_json(str(tmp_path / "job.json"), old)
    with pytest.raises(job.PlanRefusal, match="can't be reused"):
        job.start(scene.hou, planned, yes=True, hython="hython", resume=str(tmp_path))
