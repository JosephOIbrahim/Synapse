"""SYNAPSE's new work between two layer breaks, with one switch."""
import pytest

pytest.importorskip("pxr")
from synapse.core.errors import SynapseUserError  # noqa: E402
from synapse.panel import record_action  # noqa: E402
from synapse.touched import capture, layer, usd_history  # noqa: E402
from tests.touched.made import changed  # noqa: E402

EXPOSURE = "xn__inputsexposure_vya"


@pytest.fixture
def shot(scene):
    s = scene
    s.key = s.node("/stage", "light", "key", primpath="/lights/key")
    s.display(s.key)
    s.flat = lambda node: node.stage().Flatten().ExportToString()
    s.was = s.flat(s.key)

    def adds(name, after, show=True, kind="light", **values):
        node = s.node("/stage", kind, name, after, **({"primpath": "/lights/" + name} if kind == "light" else {}), **values)
        if show:
            s.display(node)
        with s.building():
            capture.made(node, "create_node", s.hou)
        return node
    s.adds = adds
    return s


def names(switch):
    return [n.name() for n in layer.chain(switch.input(1))][:-1][::-1]


def test_nothing_changes_when_it_goes_in(shot):
    rop = shot.node("/stage", "null", "render", shot.key)
    switch = layer.start(shot.hou)
    assert shot.flat(switch) == shot.was and rop.input(0) == switch and switch.isDisplayFlagSet()
    with pytest.raises(SynapseUserError, match="already there"):
        layer.start(shot.hou)


def test_new_work_goes_in_and_the_switch_takes_it_out(shot):
    switch = layer.start(shot.hou)
    rim = shot.adds("rim", switch, show=False)
    fill = shot.adds("fill", rim)
    with_it = shot.flat(fill)
    assert layer.gather(shot.hou, [rim.path(), fill.path()]) == ([rim.path(), fill.path()], [])
    assert names(switch) == ["rim", "fill"] and switch.isDisplayFlagSet() and shot.flat(switch) == with_it
    layer.flip(shot.hou, False)
    assert shot.flat(switch) == shot.was and "OFF" in switch.comment()
    layer.flip(shot.hou, True)
    assert shot.flat(switch) == with_it


def test_one_node_bypassed_leaves_out_that_one(shot):
    switch = layer.start(shot.hou)
    rim = shot.adds("rim", switch)
    layer.gather(shot.hou, [rim.path()])
    fill = shot.adds("fill", switch)
    layer.gather(shot.hou, [fill.path()])
    rim.bypass(True)
    prims = [str(p.GetPath()) for p in switch.stage().Traverse()]
    assert "/lights/fill" in prims and "/lights/rim" not in prims and "/lights/key" in prims


@pytest.mark.parametrize("case", ["the artist's node first", "a branch", "not shown", "a layer of its own", "named by its path", "not made this turn"])
def test_what_would_change_the_picture_stays_out(shot, case):
    switch = layer.start(shot.hou)
    after, made = switch, None
    if case == "the artist's node first":
        after = shot.node("/stage", "null", "mine", switch)
    if case == "a branch":
        shot.node("/stage", "null", "mine", switch)
    new = shot.adds("new", after, show=case != "not shown", kind="configurelayer" if case == "a layer of its own" else "light")
    if case == "named by its path":
        shot.node("/stage", "fetch", "elsewhere", loppath=new.path())
    made = [] if case == "not made this turn" else [new.path()]
    out = layer.gather(shot.hou, made)
    assert out == ([], made) and names(switch) == []


@pytest.mark.parametrize("typed", ["/stage/new", "../../stage/new"])
def test_a_render_node_that_names_it_keeps_it_out_and_its_own_settings_do_not(shot, typed):
    switch = layer.start(shot.hou)
    new = shot.adds("new", switch)
    own = new.parmsReferencingThis()
    assert {p.name() for p in own} == {"primtype", "treatAsPoint", "treatAsPoint_control"} and not layer._named(new)
    rop = shot.node("/out", "usdrender", "r1", loppath=typed)
    assert rop.parm("loppath") in new.parmsReferencingThis()
    assert layer.gather(shot.hou, [new.path()]) == ([], [new.path()])
    with shot.building():
        rop.parm("loppath").set("/stage/OUT")
    assert layer.gather(shot.hou, [new.path()]) == ([new.path()], [])


def test_off_new_work_is_left_where_it_is_and_said(shot):
    switch = layer.start(shot.hou)
    layer.flip(shot.hou, False)
    rim = shot.adds("rim", switch)
    assert "off in this scene" in record_action.after_turn([rim.path()], shot.hou) and rim.input(0) == switch


def test_a_scene_without_it_is_left_alone(shot):
    rim = shot.adds("rim", shot.key)
    before = shot.fingerprint()
    assert record_action.after_turn([rim.path()], shot.hou) == "" and shot.fingerprint() == before


def test_rewired_it_is_left_alone(shot):
    switch = layer.start(shot.hou)
    with shot.building():
        switch.setInput(0, shot.key)
    before = shot.fingerprint()
    assert "wires" in record_action.do("own_layer_off", {}, shot.hou) and shot.fingerprint() == before


def test_off_says_what_is_still_there(shot):
    switch = layer.start(shot.hou)
    rim = shot.adds("rim", switch)
    layer.gather(shot.hou, [rim.path()])
    changed(shot, shot.key, {EXPOSURE: 5.0})
    mine = shot.node("/stage", "light", "mine", switch.input(1).input(0), primpath="/lights/mine")
    with shot.building():
        switch.input(1).setInput(0, mine)
    said = record_action.do("own_layer_off", {}, shot.hou)
    out, rest = said.split("Still in the scene")
    assert "2 nodes are out" in out and "/stage/mine" in out and "/stage/rim" not in out
    assert "/stage/key" in rest and "/stage/rim" not in rest and "synapse_begin" not in rest


def test_the_history_stays_last(shot):
    history = usd_history.keep(shot.hou)
    switch = layer.start(shot.hou)
    assert history.input(0) == switch and history.isDisplayFlagSet()


def test_with_the_history_after_it_new_work_still_goes_in(shot):
    switch = layer.start(shot.hou)
    history = usd_history.keep(shot.hou)
    shot.set_python(history, lambda author, cook: None)
    rim = shot.adds("rim", history)
    was = shot.flat(rim)
    assert layer.gather(shot.hou, [rim.path()]) == ([rim.path()], []) and names(switch) == ["rim"]
    assert history.input(0) == switch and history.isDisplayFlagSet() and shot.flat(switch) == was


def test_a_node_that_works_on_what_the_one_above_changed_is_not_cut_off(shot):
    move = shot.node("/stage", "xform", "move", shot.key)
    with shot.building():
        move.parm("primpattern").set('`lopinputprims(".", 0)`')
    before = shot.fingerprint()[0]
    for start in (layer.start, usd_history.keep):
        with pytest.raises(SynapseUserError, match="move works on whatever"):
            start(shot.hou)
    assert shot.fingerprint()[0] == before
    with shot.building():
        move.setInput(0, None)
    switch = layer.start(shot.hou)
    rim = shot.adds("rim", switch)
    with shot.building():
        move.setInput(0, rim)
    assert layer.gather(shot.hou, [rim.path()]) == ([], [rim.path()]) and move.input(0) == rim


def test_a_copied_switch_does_not_stop_the_real_one(shot):
    switch = layer.start(shot.hou)
    with shot.building():
        shot.node("/stage", "switch", "copy").setUserData(layer.KEY, "1")
    assert layer.flip(shot.hou, False) == [switch] and layer.off(shot.hou) == [switch.path()]


def test_the_yes_is_for_the_place_that_was_shown(shot):
    late = shot.node("/stage", "null", "late", shot.key)
    text, values, _ = record_action._plan_layer({}, shot.hou)
    shot.display(late)
    assert "after /stage/key" in text
    record_action.do("own_layer", values, shot.hou)
    assert shot.hou.node("/stage/synapse_begin").input(0) == shot.key


def test_a_part_that_fails_leaves_nothing(shot, monkeypatch):
    before = shot.fingerprint()[0]
    monkeypatch.setattr(layer, "_label", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        layer.start(shot.hou)
    assert shot.fingerprint()[0] == before


def test_all_that_adds_to_the_stage_goes_in_and_the_end_stays_after_the_switch(shot):
    switch = layer.start(shot.hou)
    rim = shot.adds("rim", switch)
    links = shot.adds("light_links", rim, kind="pythonscript", python="hou.pwd().editableStage().DefinePrim('/links')\n")
    karma = shot.adds("karma_settings", links, kind="karmarendersettings")
    out = shot.adds("OUTPUT", karma, kind="null")
    with_it, made = shot.flat(out), [n.path() for n in (rim, links, karma, out)]
    assert layer.gather(shot.hou, made) == (made[:3], []) and names(switch) == ["rim", "light_links", "karma_settings"]
    assert out.input(0) == switch and out.isDisplayFlagSet() and shot.flat(out) == with_it
    layer.flip(shot.hou, False)
    assert shot.flat(out) == shot.was


def test_a_render_node_beside_the_end_follows_the_switch(shot):
    switch = layer.start(shot.hou)
    karma = shot.adds("karma_settings", switch, kind="karmarendersettings")
    rop = shot.adds("render", karma, show=False, kind="usdrender_rop")
    out = shot.adds("OUTPUT", karma, kind="null")
    assert layer.gather(shot.hou, [karma.path(), rop.path(), out.path()]) == ([karma.path()], [])
    assert rop.input(0) == switch and out.input(0) == switch


@pytest.mark.parametrize("other", [False, True])
def test_off_with_no_light_left_says_what_karma_does(shot, other):
    if not other:
        shot.key.bypass(True)
    switch = layer.start(shot.hou)
    rim = shot.adds("rim", switch)
    layer.gather(shot.hou, [rim.path()])
    said = record_action.do("own_layer_off", {}, shot.hou)
    assert ("Karma then lights it" in said) is not other


def test_a_receipt_that_was_already_read_gets_the_places_after_it(shot):
    switch = layer.start(shot.hou)
    rim = shot.adds("rim", switch)
    said = record_action.after_turn([rim.path()], shot.hou, True)
    assert "After that check" in said and "display flag is on /stage/SYNAPSE_LAYER now" in said and "/stage/rim" in said
    assert record_action.after_turn([rim.path()], shot.hou, True) == ""


def test_save_as_says_where_the_layer_goes_now(shot):
    was = shot.hip_path
    layer.start(shot.hou)
    assert layer.files(shot.hou) == [layer.ends(layer.switches(shot.hou)[0])[1].parm("savepath").eval()]
    assert record_action.saved_as(was, shot.hou) == "" and record_action.saved_as("", shot.hou) == ""
    shot.hou.hipFile.save("/proj/shot/scene_v002.hip")
    said = record_action.saved_as(was, shot.hou)
    assert "/proj/shot/usd/scene_v002_synapse.usda" in said and "/proj/shot/usd/scene_synapse.usda" in said
    assert record_action.saved_as(was, object()) == ""
    with shot.building():
        layer.switches(shot.hou)[0].input(1).parm("savepath").set("$HIP/mine.usda")
    assert record_action.saved_as(was, shot.hou) == ""


def test_the_turns_receipt_says_where_things_are_in_the_end(shot, monkeypatch):
    pytest.importorskip("PySide6")
    import inspect
    from types import SimpleNamespace

    from synapse.panel import claude_worker
    from synapse.scene_recipes import panel_turn, reader
    from synapse.server import main_thread
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **_: fn())
    monkeypatch.setattr(panel_turn.surface, "enabled", lambda: True)
    switch = layer.start(shot.hou)
    watch = panel_turn.TurnWatch(lambda: reader.snapshot(shot.hou))
    watch.before("houdini_create_node", {})
    rim = shot.adds("rim", switch)
    worker = SimpleNamespace(layer_said=None, _request_scope=SimpleNamespace(created=lambda: [rim.path()]))
    assert claude_worker.ClaudeWorker._own_layer(worker) == "" and worker.layer_said == ""
    text = watch.closing()
    assert "between synapse_begin and synapse_end" in text and "fed by /stage/SYNAPSE_LAYER" not in text
    source = inspect.getsource(claude_worker.ClaudeWorker)
    assert source.index("                _own_layer()\n") < source.index("recipe_watch.closing()")
