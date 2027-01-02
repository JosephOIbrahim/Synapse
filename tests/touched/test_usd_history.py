"""The node that notes SYNAPSE's changes in the USD: what it writes, and what it never does."""
import json
import types

import pytest

pytest.importorskip("pxr")
from pxr import Usd  # noqa: E402

from synapse.panel import record_action  # noqa: E402
from synapse.touched import layer, record, strip, usd_history, usd_history_node  # noqa: E402
from tests.touched.made import changed  # noqa: E402

EXPOSURE, INTENSITY = "xn__inputsexposure_vya", "xn__inputsintensity_i0a"


@pytest.fixture
def shot(scene):
    s = scene
    s.key = s.node("/stage", "light", "key", primpath="/lights/key")
    s.out = s.node("/stage", "null", "OUT", s.key)
    s.display(s.out)
    s.path = "/lights/key"
    return s


def written(s, *nodes, text=False):
    """The stage after the node, as a layer of notes over it."""
    stage = Usd.Stage.Open(s.out.stage().Flatten())
    usd_history_node.write(nodes or (s.out, s.key), usd_history_node.scene_of(s.hou.node("/")), stage)
    if text:
        return stage.GetRootLayer().ExportToString()
    return {(str(a.GetPath()), k): v for p in stage.Traverse() for a in p.GetAuthoredAttributes()
            for k, v in a.GetCustomData().get("synapse", {}).items()}


def test_a_value_synapse_set_and_that_still_holds_is_noted(shot):
    change = changed(shot, shot.key, {EXPOSURE: 5.0})
    was = change["set"][EXPOSURE][0]
    assert written(shot) == {("/lights/key.inputs:exposure", change["id"]):
                             {"from": was, "to": 5.0, "date_utc": "2026-12-27", "by": "local model"}}


def test_only_the_latest_record_of_a_setting_is_noted(shot):
    changed(shot, shot.key, {EXPOSURE: 5.0})
    last = changed(shot, shot.key, {EXPOSURE: 6.0})
    assert [k[1] for k in written(shot)] == [last["id"]]


def test_a_value_somebody_changed_since_is_not(shot):
    changed(shot, shot.key, {EXPOSURE: 5.0})
    shot.set(shot.key, **{EXPOSURE: 2.0})
    assert written(shot) == {}


def test_a_copied_record_another_scene_and_junk_are_not(shot):
    changed(shot, shot.key, {EXPOSURE: 5.0})
    text = shot.key.userData(record.KEY)
    twin = shot.node("/stage", "light", "twin", shot.key, primpath="/lights/twin", **{EXPOSURE: 5.0})
    with shot.building():
        twin.setUserData(record.KEY, text)
    assert written(shot, shot.key, twin) == {}
    held = json.loads(text)
    for change in ({"scene": "f" * 32}, {"id": "x"}, {"set": {EXPOSURE: 5}}, {"set": None}, {"when": 3}, {"by": []}):
        with shot.building():
            shot.key.setUserData(record.KEY, json.dumps({**held, "changes": [{**held["changes"][0], **change}]}))
        assert written(shot) == {}, change
    for junk in ("{", "[]", "3", '{"changes": 3}', "[" * 100000):
        with shot.building():
            shot.key.setUserData(record.KEY, junk)
        assert written(shot) == {}, junk[:20]


def test_no_words_names_or_paths_reach_the_file(shot):
    planted = "Harbourline /mnt/secret jdoe"
    changed(shot, shot.key, {EXPOSURE: 5.0}, by="local", tool=planted)
    with shot.building():
        held = json.loads(shot.key.userData(record.KEY))
        held["changes"][0].update(words=planted, by=planted, when="2026-12-27" + planted)
        held["changes"][0]["set"][EXPOSURE][0] = planted
        held["changes"][0]["set"][planted] = [planted, planted]
        shot.key.setUserData(record.KEY, json.dumps(held))
    text = written(shot, text=True)
    assert "2026-12-27" in text and not [w for w in planted.split() if w in text] and "/stage/" not in text


def test_the_script_runs_with_nothing_of_synapse(shot):
    change = changed(shot, shot.key, {EXPOSURE: 5.0})
    node = usd_history.keep(shot.hou)
    code = node.parm("python").eval()
    assert "synapse." not in code.replace("synapse_", "") and "import synapse" not in code
    stage = Usd.Stage.Open(shot.out.stage().Flatten())
    told = []

    class Here:
        def __getattr__(self, name):
            return getattr(node, name)

        def editableStage(self):
            return stage

        def setLastModifiedPrims(self, paths):
            told.append(paths)
    hou = types.SimpleNamespace(node=shot.hou.node, pwd=Here)
    exec(compile(code, "node", "exec"), {"hou": hou})  # noqa: S102 -- what Houdini does with it
    assert change["id"] in stage.GetRootLayer().ExportToString()
    assert told == [[str(p) for p in shot.out.lastModifiedPrims()]]


def test_no_code_synapse_writes_holds_what_houdini_reads_as_an_expression(shot):
    from synapse.core.parm_code import check_unexpanded
    from synapse.touched import request_code
    code = usd_history.CODE.read_text(encoding="utf-8")
    for text in (code, request_code.CLEAN):
        assert check_unexpanded(text)
    assert usd_history.keep(shot.hou).parm("python").eval() == code


def test_the_stand_in_fails_on_backticks_as_houdini_does(shot):
    node = shot.node("/stage", "pythonscript", "notes", shot.out, python='"""a list of ``pairs``"""')
    assert node.stage() is None and "Expression stack error" in node.errors()[0]


def test_a_node_that_does_not_cook_is_taken_out_and_the_stage_stays(shot, monkeypatch, tmp_path):
    tail = shot.node("/stage", "null", "tail", shot.out)
    before, was = shot.fingerprint()[0], shot.out.stage().Flatten().ExportToString()
    (tmp_path / "code.py").write_text("raise ValueError('no')\n", encoding="utf-8")
    monkeypatch.setattr(usd_history, "CODE", tmp_path / "code.py")
    said = record_action.do("usd_history", {"after": shot.out.path()}, shot.hou)
    assert "couldn't cook the new node, so I took it out again" in said and "writes the history" not in said
    assert shot.fingerprint()[0] == before and shot.out.isDisplayFlagSet() and tail.input(0) == shot.out
    assert shot.out.stage().Flatten().ExportToString() == was


def test_a_node_above_that_does_not_cook_is_named_instead(shot):
    shot.set_error(shot.key, "no such light")
    said = record_action.do("usd_history", {"after": shot.out.path()}, shot.hou)
    assert "/stage/OUT doesn't cook" in said and usd_history.nodes(shot.hou) == []


def test_in_manual_mode_it_is_not_cooked_and_that_is_said(shot):
    shot.update_mode = shot.hou.updateMode.Manual
    shot.reset_counts()
    said = record_action.do("usd_history", {"after": shot.out.path()}, shot.hou)
    assert "haven't checked that it cooks" in said and shot.cooks == []


def test_what_cannot_be_done_is_not_asked(shot):
    move = shot.node("/stage", "xform", "move", shot.out)
    with shot.building():
        move.parm("primpattern").set('`lopinputprims(".", 0)`')
    for plan in (record_action._plan_history, record_action._plan_layer):
        text, _, why = plan({}, shot.hou)
        assert text == "" and "/stage/move works on whatever" in why
    with shot.building():
        move.setInput(0, None)
    usd_history.keep(shot.hou)
    layer.start(shot.hou)
    for plan in (record_action._plan_history, record_action._plan_layer):
        text, _, why = plan({}, shot.hou)
        assert text == "" and "already there" in why


def test_only_what_has_a_say_in_the_stage_is_read(shot):
    pick = shot.node("/stage", "switch", "pick", shot.out, shot.node("/stage", "light", "alt", primpath="/lights/alt"), input=0)
    end = shot.node("/stage", "null", "end", pick)
    assert [n.name() for n in usd_history_node.used(end)] == ["pick", "OUT", "key"]
    shot.set(pick, input=1)
    assert [n.name() for n in usd_history_node.used(end)] == ["pick", "alt"]
    shot.set(pick, input=0)
    shot.key.bypass(True)
    assert [n.name() for n in usd_history_node.used(end)] == ["pick", "OUT"]


def test_a_note_never_stops_the_export(shot):
    changed(shot, shot.key, {EXPOSURE: 5.0})

    class Bad:
        def userData(self, key):
            return shot.key.userData(key)

        def parm(self, name):
            raise RuntimeError("its expression fails")
    assert written(shot, Bad()) == {}


def test_it_goes_in_after_what_is_shown_and_out_again(shot):
    tail = shot.node("/stage", "null", "tail", shot.out)
    before = shot.fingerprint()[0][1:]              # without the root: SYNAPSE's log goes on
    node = usd_history.keep(shot.hou)
    assert node.input(0) == shot.out and tail.input(0) == node and node.isDisplayFlagSet()
    assert usd_history.stop(shot.hou) == [] and usd_history.nodes(shot.hou) == []
    assert tail.input(0) == shot.out and shot.out.isDisplayFlagSet()
    assert shot.fingerprint()[0][1:] == before


def test_sent_again_it_moves_to_the_end(shot):
    first = usd_history.keep(shot.hou)
    assert usd_history.keep(shot.hou) == first
    late = shot.node("/stage", "light", "late", first, primpath="/lights/late")
    shot.display(late)
    again = usd_history.keep(shot.hou)
    assert usd_history.nodes(shot.hou) == [again] and again.input(0) == late and late.input(0) == shot.out


def test_an_export_node_stays_below_it(shot, monkeypatch):
    monkeypatch.setattr(shot.hou, "selectedNodes", lambda: (shot.key,), raising=False)
    node = usd_history.keep(shot.hou)
    assert node.input(0) == shot.key and shot.out.input(0) == node


def test_strip_takes_the_node_out(shot):
    changed(shot, shot.key, {EXPOSURE: 5.0})
    path = usd_history.keep(shot.hou).path()
    got = strip.strip(shot.hou)
    assert path in got["cleared"] and usd_history.nodes(shot.hou) == [] and shot.out.isDisplayFlagSet()


def test_a_changed_lens_is_noted_in_usds_own_numbers(shot):
    s = shot
    cam = s.node("/stage", "camera", "cam", s.key, primpath="/cam", focalLength=50.0)
    s.out = s.node("/stage", "null", "OUT2", cam)
    s.display(s.out)
    changed(s, cam, {"focalLength": 85.0})
    (where, _), note = next(iter(written(s, s.out, cam).items()))
    now = s.out.stage().GetPrimAtPath("/cam").GetAttribute("focalLength").Get()
    assert where == "/cam.focalLength" and note["to"] == pytest.approx(now) and note["from"] / note["to"] == pytest.approx(50 / 85, rel=1e-4)
