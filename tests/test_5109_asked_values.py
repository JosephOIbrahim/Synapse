"""The values the artist typed are compared with the scene once the reply is done."""
from types import SimpleNamespace

import pytest

from test_task_history import worker_class  # noqa: F401 -- a fixture

from synapse.panel import asked_values


class Parm:
    def __init__(self, name, value, menu=(), label="", animated=False):
        self._name, self.value, self._menu, self._label, self._keys = name, value, menu, label or name, animated

    def name(self):
        return self._name

    def eval(self):
        return self.value

    def evalAsString(self):
        return str(self.value)

    def unexpandedString(self):
        return self.value

    def keyframes(self):
        return (1,) if self._keys else ()

    def parmTemplate(self):
        template = SimpleNamespace(label=lambda: self._label, type=lambda: SimpleNamespace(
            name=lambda: "Menu" if self._menu else "Float"))
        if self._menu:
            template.menuItems = lambda: tuple(t for t, _l in self._menu)
            template.menuLabels = lambda: tuple(l for _t, l in self._menu)
        return template

    def menuItems(self):
        return tuple(t for t, _l in self._menu)

    def menuLabels(self):
        return tuple(l for _t, l in self._menu)


class Node:
    def __init__(self, path, inputs=(), wired=(), **values):
        self._path, self._names, self._wired = path, inputs, list(wired)
        self._tuples = {}
        for name, value in values.items():
            value = value if isinstance(value, Parm) else (
                [Parm(name + "xyz"[i], v) for i, v in enumerate(value)] if isinstance(value, tuple) else Parm(name, value))
            self._tuples[name] = value if isinstance(value, list) else [value]

    def path(self):
        return self._path

    def parms(self):
        return [p for t in self._tuples.values() for p in t]

    def parm(self, name):
        return next((p for p in self.parms() if p.name() == name), None)

    def parmTuple(self, name):
        return self._tuples.get(name)

    def parmTemplateGroup(self):
        return SimpleNamespace(entries=lambda: ())

    def inputNames(self):
        return tuple(self._names)

    def inputLabels(self):
        return tuple(self._names)

    def inputs(self):
        return tuple(self._wired)

    def inputConnections(self):
        return tuple(SimpleNamespace(inputIndex=lambda i=i: i, inputNode=lambda n=n: n, outputIndex=lambda: 0)
                     for i, n in enumerate(self._wired) if n is not None)


KIND = [("prim", "Primitive"), ("poly", "Polygon"), ("polymesh", "Polygon Mesh")]


def scene():
    ramp = Node("/mat/clay/ramp", varname="Cd")
    nodes = [
        Node("/obj/prop/knob", type=Parm("type", "prim", KIND), rad=(0.1, 0.1, 0.1), t=(0.0, 0.1, 0.0), rows=96, cols=192),
        Node("/obj/prop/base", size=(12.0, 7.0), rows=2, cols=2, divs=Parm("divs", 5.0, animated=True)),
        Node("/obj/prop/solver", timescale=1.0, f=(1.0, 72.0, 1.0)),
        Node("/stage/lamp", primpath="/lights/lamp", expo=Parm("expo", 0.0, label="Exposure"), t=(0.0, 1.0, 0.0)),
        Node("/stage/rim", primpath="/lights/rim", expo=Parm("expo", 2.0, label="Exposure"), t=(0.0, 1.0, 0.0)),
        ramp,
        Node("/mat/clay/surface", ("inputMaterial", "diffuseGain", "diffuseColor"), (ramp,), specularRoughness=0.35,
             diffuseColor=(0.18, 0.18, 0.18)),
    ]
    by_path = {n.path(): n for n in nodes}
    return SimpleNamespace(node=by_path.get), list(by_path)


def said(request):
    hou, touched = scene()
    return asked_values.missed(hou, request, touched)


@pytest.mark.parametrize("request_text, line", [
    ("In /obj/prop, create a sphere node called knob: type polymesh, rad 0.1 0.1 0.1, rows 96, cols 192.",
     "type on /obj/prop/knob is"),
    ("Create a sphere called knob: rad 0.3 0.3 0.3, rows 96.", "rad on /obj/prop/knob is 0.1 0.1 0.1. You asked for 0.3 0.3 0.3"),
    ("On the node /obj/prop/base, use rows 40, cols 2.", "rows on /obj/prop/base is 2. You asked for 40"),
    ("Set timescale on /obj/prop/solver to 0.5.", "timescale on /obj/prop/solver is 1. You asked for 0.5"),
    ("Set the f parameter of /obj/prop/solver to 1 48 1.", "f on /obj/prop/solver is 1 72 1. You asked for 1 48 1"),
    ("Set the Exposure of /stage/lamp to 4.5", "Exposure on /stage/lamp is 0. You asked for 4.5"),
    ("In /stage, add a light node called lamp: primpath /lights/key, t 0 1 0.", "primpath on /stage/lamp is"),
    ("On these two lights, /stage/lamp and /stage/rim, set expo to 2.", "expo on /stage/lamp is 0. You asked for 2"),
    ("Connect the resultRGB output of ramp into the diffuseColor input of surface.",
     "/mat/clay/ramp goes into input 0 inputMaterial of /mat/clay/surface. You asked for input 2 diffuseColor"),
    ("Set specularRoughness 0.2 on /mat/clay/surface.", "specularRoughness on /mat/clay/surface is 0.35. You asked for 0.2"),
])
def test_a_planted_miss_is_named(request_text, line):
    lines = said(request_text)
    assert len(lines) == 1 and lines[0].startswith(line), lines


@pytest.mark.parametrize("request_text", [
    "In /obj/prop, create a sphere node called knob: rad 0.1 0.1 0.1, rows 96, cols 192.",
    "Create a sphere called knob: type prim, t 0 0.1 0.",
    "Create a sphere called knob, type Primitive.",
    "On the node /obj/prop/base, use rows 2, cols 2, size 12 7.",
    "Set timescale on /obj/prop/solver to 1.",
    "Set timescale on /obj/prop/solver to 1.0, and set its f to 1 72 1.",
    "Set the f of /obj/prop/solver to (1, 72, 1).",
    "Set the Exposure of /stage/rim to 2.",
    "Set the Exposure of /stage/rim to 2 and make the knob look nice.",
    "On these two lights, /stage/lamp and /stage/rim, set t to 0 1 0.",
    "Connect ramp into the first input of /mat/clay/surface.",
    "Connect ramp into input 0 of surface.",
    "Set divs on /obj/prop/base to 9.",                                   # animated: no one value to compare
    "Raise rows on /obj/prop/base by 4 and set cols to about 6.",
    "Set rows on /obj/prop/base to 40 if it looks too rough.",
    "Don't set rows 40 on /obj/prop/base.",
    "Make a grid called base with rows of small stones, 4 of them.",
    "Set timescale on /obj/prop/solver to 50%.",
    "On /obj/prop/solver, set the timescale to twice what it was, so f 3 plays longer.",
    "Create a wrangle called knob with this snippet: rows = 12; t = 4;",
    "Change rows on /obj/prop/base from 40 to 2.",
    "Move the base up a bit and set the lamp to a warm color.",
    "Set rows on /obj/prop/missing to 12.",
    "Use t 3 seconds after rad 5 cm.",
    # What follows is about another node, one that isn't in the scene or has no name.
    "In /obj/prop, build knob (rows 96, cols 192), then cap (rows 12, cols 8).",
    "On /obj/prop/base, use rows 2. Then create a tube with rows 30.",
    "On /obj/prop/base, use rows 2. On cap, set rows 30.",
    "Set the type of /obj/prop/knob to 1.",                               # a menu's position or its token
])
def test_a_good_or_unclear_request_gets_no_line(request_text):
    assert said(request_text) == []


@pytest.mark.parametrize("request_text", [
    # Found by a tester who hadn't seen the code. Every value here is in the scene.
    "Set rows 2, cols 2 on base, then set rows 96 on knob.",
    "Set rows 2 on base and rows 96 on knob.",
    "Set rows on base to 50. Actually, 2.",
    "Set rows on base to 40. Undo that and go back to 2.",
    "Set rows 2 on base, and on the second one rows 30.",
    "Set t 0 1 0 on lamp. Its partner gets t 0 -1 0.",
    "On lamp set t 0 1 0. The fill light: t 1 1 1.",
    "On base set rows 2 and cols 2, then make cap with the same rows and cols 40.",
    "On base set rows 2. Later shots may want rows 40.",
    "Set rows 2 on base. For knob, rows 30 would be overkill, keep it.",
    "Set t on lamp to 0 5 0 relative to where it is now.",
    "Set rows on knob to 10^2.",
    "Set timescale on solver to 85 mm.",
    "Create two nodes called knob and base. Set rows 30.",
    "Set rows on knob and base to 96 and 2 respectively.",
    "Connect knob into input 0 of surface. Then connect ramp into input 0 of surface.",
    "On /stage/rim change expo 3 to 2.",
    "Change rows 10 to 2 on base.",
    "Set expo 3 on lamp. Then crank it up until the face reads.",
    "Set rows 10 on base and then increase rows until the bend is smooth.",
    "Set rows 10 on base. Tweak it until it looks right.",
    "On knob set rows 96, base gets rows 2.",
    "Connect ramp into input 1 of surface. Move ramp to the first input.",
    "Set timescale on solver to 0.5, then double it.",
    "Set timescale on solver to 4. Halve it.",
    "Set timescale on solver to 3, then lower it by 2.",
    "Set timescale on solver to 0.5. Add 0.5 more.",
    "Set timescale on solver to 40. Change that to 1.",
    "Set timescale on solver to 2 minus 1.",
    "Set timescale on solver to 2 x 3.",
    "Set rows on knob and base to 96 and 2.",
    "Set t on lamp and rim to 0 1 0 and 2 1 0.",
    "Set rows on base to 40, cols 3. Swap those two.",
    "Connect ramp into the diffuseColor input of surface, then put a clamp after ramp.",
    "Connect ramp into the diffuseColor input of surface. Then insert a blur between them.",
])
def test_a_line_is_never_about_the_wrong_node_or_an_old_value(request_text):
    assert said(request_text) == []


@pytest.mark.parametrize("request_text, line", [
    ("Set rows on knob and base to 2.", "rows on /obj/prop/knob is 96. You asked for 2"),
    ("Set base's rows to 40.", "rows on /obj/prop/base is 2. You asked for 40"),
    ("Can you set rows on base to 40?", "rows on /obj/prop/base is 2. You asked for 40"),
    ("Set rows on base from 10 to 40.", "rows on /obj/prop/base is 2. You asked for 40"),
    ("Create a grid called base. Set rows 40, cols 2.", "rows on /obj/prop/base is 2. You asked for 40"),
    ("Set cols on base to 2; also set rows on base to 40.", "rows on /obj/prop/base is 2. You asked for 40"),
    ("On base use rows 40. Put the display flag on it.", "rows on /obj/prop/base is 2. You asked for 40"),
    ("Set cols 2 on base and rows 30 on knob.", "rows on /obj/prop/knob is 96. You asked for 30"),
])
def test_other_ways_to_say_it(request_text, line):
    assert said(request_text) == [line]


def test_said_twice_the_last_one_counts():
    assert said("On /obj/prop/base, use rows 40. On /obj/prop/base, use rows 2.") == []


def test_two_nodes_with_one_name_are_not_guessed():
    one, two = Node("/obj/a/knob", rows=2), Node("/obj/b/knob", rows=3)
    hou = SimpleNamespace(node={"/obj/a/knob": one, "/obj/b/knob": two}.get)
    assert asked_values.missed(hou, "Set rows 9 on knob.", ["/obj/a/knob", "/obj/b/knob"]) == []


def test_a_question_and_an_untouched_scene_get_nothing():
    assert asked_values.note("Is rows on /obj/prop/base 40?", ["/obj/prop/base"]) == ""
    assert asked_values.note("Set rows on /obj/prop/base to 40.", []) == ""


def test_the_line_is_added_under_the_reply(worker_class, monkeypatch):  # noqa: F811
    from test_5108_wiring import run, text
    monkeypatch.setattr(asked_values, "note", lambda request, touched, told=None: "\n\nCheck: %s %s." % (request[:3], touched))
    edit = ("tool_use", [{"type": "tool_use", "id": "a", "name": "houdini_set_parm",
                          "input": {"node": "/stage/cam", "parm": "tx", "value": 2}}])
    shown, _worker, _model = run(worker_class, "Set tx of /stage/cam to 2.", [edit, text("I set tx to 2.")],
                                 answer={"node": "/stage/cam", "parm": "tx", "value": 2, "changed": True})
    assert "Check: Set " in shown


def _shown(monkeypatch, request_text, reply, *calls):
    """What the artist sees after a turn whose calls are ``(tool, input, failed)``."""
    import sys

    import test_5109_reopened_chat as chat
    from synapse.server import main_thread
    hou, _touched = scene()
    monkeypatch.setitem(sys.modules, "hou", hou)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **_kw: fn())
    results = {str(i): (failed, {"error": "Unknown parameter"} if failed else dict(given))
               for i, (_tool, given, failed) in enumerate(calls)}
    script = [("tool_use", [chat._call(str(i), tool, **given)], None) for i, (tool, given, _failed) in enumerate(calls)]
    worker = chat._turn(request_text, *script, chat.say(reply), tools=results,
                        edits=[given["node"] for _tool, given, failed in calls if not failed])
    return chat._emitted(worker), worker, chat


ROWS = ("houdini_set_parm", {"node": "/obj/prop/base", "parm": "rows", "value": 40}, True)
COLS = ("houdini_set_parm", {"node": "/obj/prop/base", "parm": "cols", "value": 2}, False)
MISS = "Check: rows on /obj/prop/base is 2. You asked for 40."


def test_the_line_is_still_there_when_the_chat_is_opened_again(monkeypatch, tmp_path):
    shown, worker, chat = _shown(monkeypatch, "Set rows on /obj/prop/base to 40, and set cols on /obj/prop/base to 2.",
                                 "I set cols on /obj/prop/base to 2.", COLS)
    assert shown.count(MISS) == 1
    assert chat._reopened(worker._messages, tmp_path)[-1][1].count(MISS) == 1


def test_a_failed_call_and_its_missing_value_are_one_line(monkeypatch):
    shown, _worker, _chat = _shown(monkeypatch, "Set rows on /obj/prop/base to 40, and set cols on /obj/prop/base to 2.",
                                   "Done. I set the rows and cols on /obj/prop/base.", ROWS, COLS)
    assert MISS in shown and shown.count("Check:") == 1, shown


def test_a_last_call_that_failed_is_not_named_twice():
    from synapse.panel.claim_check import reply_note
    from test_claim_check_results import _res, _turn, _use
    messages, _answer = _turn([(_use(1, ROWS[0], **ROWS[1]), _res(1, "Unknown parameter", True))], "Done.")
    told = [("/obj/prop/base", frozenset(["rows"]))]
    assert "failed" in reply_note("Done.", messages) and "failed" not in (reply_note("Done.", messages, told) or "")


@pytest.mark.parametrize("text", [
    "Set rows on base to 40, then rows 2.", "Set cols on base to 40. Then its cols 2.", "Set rows on base to 40. On it, rows 2.",
    "Please set cols on base to 40. New value: cols 2.", "Set rows on base to 40. Set rows on base to 2.",
    "Set rows on base to 40. Set rows on base to 48.", "Set rows on base to 40. Then change it.",
    "With rows 40 on base, this would change the area.", "Could the light on lamp use expo 4",
    "Connect ramp into input 1 of surface. Then change it to the first input.",
    "Connect ramp into input 1 of surface and then use input 0.",
    "Connect ramp into input 1 of surface, then into the first input.",
    "Connect ramp into input 2 of surface, then connect it into input 0 of surface.",
    "Connect ramp into input 2 of surface, then connect ramp into input 0 of surface.",
    "Set t on lamp to 0 4 0 then set ty on lamp to 1", "Set ty on lamp to 5 then set t on lamp to 0 1 0",
    "Set size on base to 4 4, then set sizex on base to 12 and sizey to 7",
    "Set Exposure of /stage/lamp to 3, then set expo on lamp to 0", "Set expo on rim to 5. Then set the Exposure of rim to 2.",
    "Please create a new node on base with rows 10 and cols 10", "Set rows on base to +4", "Connect ramp into input 1 of surface.",
    "Make a node on base with rows 40 and cols 40.", "Make a node called crate on base with rows 40.",
    "Set t to 0 5 0 on lamp's camera.", "Set expo to 1 on rim's material.", "Set rows to 40 on base's input.",
    "On the input of base, set rows to 40.", "Set t on knob to 0 1 0 relative to base", 'Set primpath on lamp to "/lights/$OS"',
    "Set expo to 1 on rim material.", "Use a duplicate called floor of base with rows 40.",
    "Set rows 40 on base inside /obj/test_geo.", "Set rows to 40 on base in /obj/sandbox.", "In /stage, set rows on base to 40.",
    "Set primpath on lamp to Default.",
])
def test_a_second_value_or_a_maybe_means_no_line(text):
    assert said(text) == []


def test_the_network_of_the_node_may_be_named():
    assert len(said("In /obj/prop, set rows on base to 40.")) == len(said("Set rows to 40 on base in /obj/prop.")) == 1


def test_every_failure_is_named_when_the_reply_says_done():
    from synapse.panel.unlooked import note
    from test_claim_check_results import _res, _turn, _use
    from synapse.panel.claim_check import reply_note, request_calls
    turn = [(_use(i, "houdini_set_parm", node="/obj/prop/" + n, parm="t", value=1), _res(i, "Unknown parameter", True))
            for i, n in enumerate(("base", "knob", "solver"))]
    messages, _answer = _turn(turn, "Done.")
    both = (reply_note("Done.", messages) or "") + note("Done.", request_calls(messages))
    assert "the last change" in both and "on /obj/prop/base failed; " in both and "on /obj/prop/knob failed." in both, both
    assert "/obj/prop/solver failed" not in both
    messages, _answer = _turn(turn[-1:], "Done.")
    assert note("Done.", request_calls(messages)) == ""


def test_a_failure_the_values_do_not_cover_keeps_its_line(monkeypatch):
    other = ("houdini_set_parm", {"node": "/obj/prop/solver", "parm": "substeps", "value": 4}, True)
    shown, _worker, _chat = _shown(monkeypatch, "Set rows on /obj/prop/base to 40. Set substeps on /obj/prop/solver to 4.",
                                   "I set the rows and the substeps.", other, COLS)
    assert MISS in shown and "what did not work" in shown, shown


def test_a_node_nothing_touched_gets_its_value_line_only(monkeypatch):
    shown, _worker, _chat = _shown(
        monkeypatch, "Set cols on /obj/prop/base to 2. Set timescale on /obj/prop/solver to 0.5.",
        "I set cols on /obj/prop/base to 2. I set the timescale on /obj/prop/solver to 0.5.", COLS)
    assert "timescale on /obj/prop/solver is 1. You asked for 0.5" in shown and shown.count("Check:") == 1, shown


def test_a_menu_the_reply_got_wrong_gets_one_line(monkeypatch):
    from synapse.panel import menu_claims
    menus = [{"node": "/obj/prop/knob", "label": "type", "entries": KIND, "held": "prim"}]
    told = []
    hou, touched = scene()
    monkeypatch.setitem(__import__("sys").modules, "hou", hou)
    monkeypatch.setattr("synapse.server.main_thread.run_on_main", lambda fn, **_kw: fn())
    assert "type on /obj/prop/knob" in asked_values.note("Set type on /obj/prop/knob to polymesh.", touched, told)
    reply = "The type is polygon mesh on knob."
    assert menu_claims.wrong(reply, menus) and not menu_claims.wrong(reply, menus, told)


def test_a_wire_that_failed_gets_one_line():
    from synapse.panel.claim_check import failed_edits
    told = [("/mat/clay/surface", frozenset(["/mat/clay/ramp", "input diffuseColor", "input 2"]))]
    call = {"name": "houdini_connect_nodes", "is_error": True, "result": "no such input",
            "input": {"source": "/mat/clay/ramp", "target": "/mat/clay/surface", "target_input": 2}}
    assert failed_edits([call]) and not failed_edits([call], told)
    assert failed_edits([dict(call, input=dict(call["input"], source="/mat/clay/other"))], told)
    assert failed_edits([dict(call, input=dict(call["input"], target_input=1))], told)      # another input
    no_input = {k: v for k, v in call["input"].items() if k != "target_input"}
    assert failed_edits([dict(call, input=no_input)], told)                                 # that is the first input


BASE = "/obj/prop/base"
TOLD = [(BASE, frozenset(["rows"]))]


def _failed(tool, **given):
    return {"name": tool, "is_error": True, "result": "Unknown parameter", "input": given}


@pytest.mark.parametrize("call", [
    _failed("houdini_set_keyframe", node=BASE, parm="rows", value=40),
    _failed("houdini_set_expression", node=BASE, parm="rows", expression="ch('cols')"),
    _failed("houdini_set_parm", node=BASE, parms={"rows": 40, "orient": 1}),
    _failed("houdini_set_parm", node=BASE, parm=["rows", "cols"], value=1),        # not a name: judged as before
])
def test_another_failure_on_the_same_setting_is_still_named(call):
    from synapse.panel.claim_check import failed_edits
    assert failed_edits([call], TOLD) == failed_edits([call]) != []


def test_a_failed_call_through_the_gateway_is_covered_too():
    from synapse.panel.claim_check import last_failure_told
    call = {"name": "synapse_call_tool", "is_error": True, "result": "Unknown parameter",
            "input": {"name": "houdini_set_parm", "args": {"node": BASE, "parm": "rows", "value": 40}}}
    assert last_failure_told(TOLD, [call]) and not last_failure_told([], [call])


def test_an_earlier_failure_is_named_when_the_last_one_has_its_line():
    from synapse.panel import unlooked
    fine = {"name": "houdini_set_parm", "is_error": False, "result": {}, "input": {"node": BASE, "parm": "cols", "value": 2}}
    calls = [fine, _failed("houdini_set_parm", node="/obj/prop/solver", parm="substeps", value=4),
             _failed("houdini_set_parm", node=BASE, parm="rows", value=40)]
    line = unlooked.note("Done. I set the rows and the substeps.", calls, told=TOLD)
    assert "/obj/prop/solver failed" in line and BASE not in line


def test_another_claim_about_the_same_node_is_still_named():
    from synapse.panel import unlooked
    fine = [{"name": "houdini_set_parm", "is_error": False, "result": {}, "input": {"node": BASE, "parm": "cols", "value": 2}}]
    told = [("/obj/prop/solver", frozenset(["timescale"]))]
    assert "touched /obj/prop/solver" in unlooked.note("I set /obj/prop/solver.substeps to 8.", fine, told=told)
    assert "touched" in unlooked.note("I set the substeps on /obj/prop/solver to 8 with timescale at 1.", fine, told=told)
    assert "touched" not in unlooked.note("I set the timescale on /obj/prop/solver to 0.5.", fine, told=told)
    assert "touched" not in unlooked.note("I set /obj/prop/solver.timescale to 0.5.", fine, told=told)


def test_a_wrong_size_is_dropped_only_for_the_node_that_has_its_line():
    from synapse.panel.claim_check import reply_note
    from test_claim_check_results import _res, _turn, _use
    read = {"tuple_values": [{"parm": "sizex", "tuple": "size", "value": [1, 1]}]}
    messages, _ = _turn([(_use(1, "houdini_set_parm", node="/obj/prop/knob", parm="sizex", value=1), _res(1, read))], "x")
    reply = "The size is now 5x5 on /obj/prop/knob."
    assert "size is 5" in (reply_note(reply, messages, [(BASE, frozenset(["size"]))]) or "")
    assert not reply_note(reply, messages, [("/obj/prop/knob", frozenset(["size"]))])


@pytest.mark.parametrize("after", [
    "Too heavy. Back to the old one.", "Drop the resolution back afterwards.", "Restore the previous value.",
    "After testing, return to two.", "Then reset the node.", "Then match it to the cols.", "Make it lighter.",
    "Show me, and after that shrink them down to two.", "Only two are needed though.",
    "Name it floor and connect nothing, keep two.", "Add a note and go to two.",
])
def test_words_that_may_change_the_value_later_mean_no_line(after):
    assert said("Set rows on /obj/prop/base to 40. " + after) == []
    assert said("Set rows on /obj/prop/base to 40 for now, we'll settle on two.") == []


@pytest.mark.parametrize("after", [
    "Then check that it looks right.", "Then save it.", "Don't change anything else.",
    "Tell me what you set.", "Let me know when it's done.", "Take a screenshot.",
])
def test_words_that_leave_the_value_alone_keep_the_line(after):
    assert len(said("Set rows on /obj/prop/base to 40. " + after)) == 1
