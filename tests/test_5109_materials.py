"""Materials land from one request: numbered entries are made, inputs go by name."""
from types import SimpleNamespace

import pytest

try:    # before test_set_parm_batch, which brings an empty stand-in for the tests that follow
    import PySide6.QtWidgets  # noqa: F401
except ImportError:
    pass

from test_node_undo_grouping import _MockNode, env  # noqa: F401 -- a fixture
from test_set_parm_batch import _P, _install, _set, _writes

from synapse.server import multiparm, wiring


class Folder:
    """A parameter template that holds others."""

    def __init__(self, name, *children):
        self._name, self._children = name, children

    def name(self):
        return self._name

    def parmTemplates(self):
        return self._children


def leaf(name):
    return SimpleNamespace(name=lambda: name)


class Count(_P):
    """The parameter that says how many entries there are. Setting it makes or removes them."""

    def __init__(self, parms, held=1, first=1):
        super().__init__("nummaterials", held)
        self._parms, self._held, self._first = parms, 0, first
        self.set(held)

    def isMultiParmParent(self):
        return True

    def multiParmInstancesPerItem(self):
        return 24

    def multiParmInstancesCount(self):
        return 24 * self._held      # measured in 22.0.508: the parameters of every entry together

    def multiParmStartOffset(self):
        return self._first

    def eval(self):
        return self._held

    def path(self):
        return "/stage/dress/nummaterials"

    def set(self, value, *args, **kwargs):
        value = int(value)
        for number in range(self._first, self._first + max(self._held, value)):
            for base in ("primpattern", "matspecpath"):
                name = "%s%d" % (base, number)
                if number >= self._first + value:
                    self._parms.pop(name, None)
                else:
                    self._parms.setdefault(name, _P(name, ""))
        self._held = value


@pytest.fixture
def dress(monkeypatch):
    def make(held=1, first=1):
        parms = {"purpose": _P("purpose", "")}
        parms["nummaterials"] = Count(parms, held, first)
        handlers, groups = _install(monkeypatch, parms, node_type="assignmaterial")
        node = handlers.hou.node("/stage/dress")
        node.parmTemplateGroup = lambda: SimpleNamespace(entries=lambda: (
            leaf("purpose"), Folder("tab", Folder("nummaterials", leaf("primpattern#"), leaf("matspecpath#")))))
        return handlers, parms, groups
    return make


FOUR = {"%s%d" % (base, n): "/%s/%d" % (base, n) for n in range(1, 5) for base in ("primpattern", "matspecpath")}


def test_four_materials_in_one_call_make_room_for_themselves(dress):
    handlers, parms, groups = dress()
    out = _set(handlers, parms=dict(FOUR))
    assert parms["nummaterials"].eval() == 4 and out["also_set"]["nummaterials"] == 4
    assert {n: v for n, v in _writes(parms).items() if n in FOUR} == {n: [v] for n, v in FOUR.items()}
    assert set(groups) == {"synapse_set_parm"}


def test_the_count_can_come_in_the_same_call(dress):
    handlers, parms, _groups = dress()
    _set(handlers, parms={"primpattern3": "/set/c", "nummaterials": 3})
    assert parms["nummaterials"].eval() == 3 and _writes(parms)["primpattern3"] == ["/set/c"]


def test_a_gap_is_refused_and_says_what_to_send(dress):
    from synapse.core.errors import ParameterError
    handlers, parms, _groups = dress()
    with pytest.raises(ParameterError) as err:
        _set(handlers, parms={"primpattern1": "/set/a", "primpattern4": "/set/d"})
    assert "send nummaterials 4 in the same `parms`" in str(err.value)
    assert parms["nummaterials"].eval() == 1 and _writes(parms).get("primpattern1") is None


def test_a_call_that_fails_puts_the_count_back(dress):
    from synapse.core.errors import ParameterError
    handlers, parms, _groups = dress()
    with pytest.raises(ParameterError):
        _set(handlers, parms={"primpattern2": "/set/b", "nosuch": 1})
    assert parms["nummaterials"].eval() == 1 and "primpattern2" not in parms


def test_a_wrong_name_never_leads_to_fewer_entries(dress):
    from synapse.core.errors import ParameterError
    handlers, parms, _groups = dress(held=3)
    for name in ("primpattern2x", "primpattern2"):
        assert multiparm.hint(handlers.hou.node("/stage/dress"), [name]) == ""
    with pytest.raises(ParameterError):
        _set(handlers, parms={"primpattern2x": "/set/b"})
    assert parms["nummaterials"].eval() == 3


def test_a_count_too_low_for_its_entries_is_refused_as_the_scene_is(dress):
    from synapse.core.errors import ParameterError
    handlers, parms, _groups = dress()
    with pytest.raises(ParameterError) as err:
        _set(handlers, parms={"nummaterials": 2, "primpattern4": "/set/d"})
    assert "; nummaterials is 1, so" in str(err.value) and parms["nummaterials"].eval() == 1


def test_a_list_that_starts_at_zero(dress):
    handlers, parms, _groups = dress(held=1, first=0)
    _set(handlers, parms={"primpattern1": "/set/b"})
    assert parms["nummaterials"].eval() == 2


def test_a_failed_call_puts_a_longer_list_back(dress):
    from synapse.core.errors import ParameterError
    handlers, parms, _groups = dress(held=2, first=0)
    with pytest.raises(ParameterError):
        _set(handlers, parms={"primpattern2": "/set/c", "nosuch": 1})
    assert parms["nummaterials"].eval() == 2 and "primpattern2" not in parms


def test_a_list_at_zero_knows_its_last_entry(dress):
    handlers, _parms, _groups = dress(held=2, first=0)
    node = handlers.hou.node("/stage/dress")
    assert multiparm.hint(node, ["primpattern1"]) == ""
    assert "send nummaterials 4" in multiparm.hint(node, ["primpattern3"])
    assert [(c.name(), n) for c, n in multiparm.room(node, [("primpattern2", "/a")])] == [("nummaterials", 3)]


def test_an_empty_list_gets_its_first_entry(dress):
    handlers, parms, _groups = dress(held=0)
    _set(handlers, parms={"primpattern1": "/set/a"})
    assert parms["nummaterials"].eval() == 1


def test_a_list_inside_a_list_is_left_alone(dress):
    handlers, parms, _groups = dress()
    node = handlers.hou.node("/stage/dress")
    node.parmTemplateGroup = lambda: SimpleNamespace(entries=lambda: (
        Folder("nummaterials", leaf("primpattern#"), Folder("numvalues#", leaf("value#_#"))),))
    assert multiparm.room(node, [("value1_2", 3)]) == [] and multiparm.hint(node, ["value1_2"]) == ""
    # The inner count belongs to the outer entry, so naming the next one adds that entry.
    assert [n for _c, n in multiparm.room(node, [("numvalues2", 3)])] == [2]
    assert multiparm.room(node, [("numvalues2", 3), ("value2_1", 1)])[0][1] == 2


def test_a_count_is_never_lowered_or_raised_without_end(dress):
    handlers, _parms, _groups = dress(held=3)
    node = handlers.hou.node("/stage/dress")
    assert multiparm.room(node, [("nummaterials", 1), ("primpattern2", "/a")]) == []
    assert multiparm.room(node, [("nummaterials", 5000), ("primpattern4", "/a")]) == []


def test_a_shorter_list_is_refused_while_the_call_names_its_entries(dress):
    handlers, parms, _groups = dress(held=4)
    for more in ({"matspecpath2": "/m/gold"}, {"primpattern1": "/a", "primpattern4": "/d"}):
        with pytest.raises(Exception) as err:
            _set(handlers, parms={"nummaterials": 2, **more})
        assert "would remove 2 of its entries" in str(err.value) and "Nothing was written" in str(err.value)
    assert parms["nummaterials"].eval() == 4 and not _writes(parms).get("matspecpath2")
    _set(handlers, parms={"nummaterials": 4, "matspecpath2": "/m/gold"})       # the same count is no cut
    assert _writes(parms)["matspecpath2"] == ["/m/gold"]


@pytest.mark.parametrize("call", [{"parm": "nummaterials", "value": 2}, {"parms": {"nummaterials": "2", "purpose": "x"}}])
def test_a_shorter_list_on_its_own_says_what_went(dress, call):
    handlers, parms, _groups = dress(held=4)
    parms["matspecpath3"].eval = lambda: "/m/oak"
    out = _set(handlers, **call)
    assert parms["nummaterials"].eval() == 2
    assert out["warning"] == ("nummaterials went from 4 to 2, which removed 2 of its entries: matspecpath3 was /m/oak.")


def test_a_removed_value_that_cannot_be_read_does_not_hide_the_rest(dress):
    class HouError(Exception):
        """hou.OperationFailed has no narrower built-in parent."""

    def broken():
        raise HouError("bad expression")
    handlers, parms, _groups = dress(held=4)
    parms["matspecpath3"].eval, parms["matspecpath4"].eval = broken, lambda: "/m/oak"
    with pytest.raises(Exception, match="would remove 2 of its entries"):
        _set(handlers, parms={"nummaterials": 2, "matspecpath1": "/m/gold"})
    assert "matspecpath4 was /m/oak." in _set(handlers, parms={"nummaterials": 2})["warning"]


def test_a_write_without_a_list_count_does_not_read_the_node_layout(dress):
    handlers, parms, _groups = dress(held=4)
    node = handlers.hou.node("/stage/dress")
    node.parmTemplateGroup = lambda: pytest.fail("read the whole layout")
    assert multiparm.cut(node, [parms["matspecpath2"], parms["purpose"]], ["/m/gold", "x"]) == []


def test_entries_of_a_list_inside_the_shorter_one_count_as_named(dress):
    handlers, parms, _groups = dress(held=3)
    node = handlers.hou.node("/stage/dress")
    node.parmTemplateGroup = lambda: SimpleNamespace(entries=lambda: (
        Folder("nummaterials", leaf("primpattern#"), Folder("numvalues#", leaf("value#_#"))),))
    parms["value3_1"] = _P("value3_1", 1)
    assert multiparm.cut(node, [parms["nummaterials"], parms["value3_1"]], [1, 5])[0]["named"] == ["value3_1"]
    assert multiparm.cut(node, [parms["nummaterials"]], ["later"]) == []


# -- wires ---------------------------------------------------------------------------------

def shader(path, inputs=(), outputs=(), category="Vop"):
    return SimpleNamespace(
        path=lambda: path, inputNames=lambda: tuple(inputs), inputLabels=lambda: tuple(i.title() for i in inputs),
        outputNames=lambda: tuple(outputs), outputLabels=lambda: tuple(o.title() for o in outputs),
        type=lambda: SimpleNamespace(category=lambda: SimpleNamespace(name=lambda: category)))


def test_an_output_goes_by_name_number_or_label():
    image = shader("/mat/a/image", outputs=("resultF", "resultRGB"))
    assert [wiring.output_index(image, w) for w in ("resultRGB", "1", 1, "resultrgb")] == [1, 1, 1, 1]
    with pytest.raises(ValueError, match="no output called 'color'. Its outputs: "):
        wiring.output_index(image, "color")


def test_only_a_shader_with_several_inputs_gets_the_note():
    assert "input 0, inputMaterial" in wiring.unnamed_input_note(shader("/m/s", ("inputMaterial", "diffuseColor")))
    assert wiring.unnamed_input_note(shader("/m/o", ("shader",))) == ""
    assert wiring.unnamed_input_note(shader("/obj/m", ("a", "b"), category="Sop")) == ""


def _pair(environment):
    handler, hou, rec = environment
    nodes = {p: _MockNode(rec, p, p.rsplit("/", 1)[-1]) for p in ("/mat/a/image", "/mat/a/surface")}
    made = []
    image, surface = nodes.values()
    image.outputNames = lambda: ("resultF", "resultRGB")
    image.outputLabels = image.outputNames
    surface.inputNames = lambda: ("inputMaterial", "diffuseGain", "diffuseColor")
    surface.inputLabels = surface.inputNames
    surface.type = lambda: SimpleNamespace(name=lambda: "pxrsurface", category=lambda: SimpleNamespace(name=lambda: "Vop"))
    surface.setInput = lambda index, source, out=0: made.append((index, out))
    hou.node = nodes.get
    return handler, made


def test_a_wire_goes_to_the_named_input(env):  # noqa: F811
    handler, made = _pair(env)
    out = handler._handle_connect_nodes({"source": "/mat/a/image", "target": "/mat/a/surface",
                                         "source_output": "resultRGB", "target_input": "diffuseColor"})
    assert made == [(2, 1)] and (out["target_input"], out["source_output"]) == (2, 1) and "warning" not in out


def test_a_wire_without_an_input_says_where_it_went(env):  # noqa: F811
    handler, made = _pair(env)
    out = handler._handle_connect_nodes({"source": "/mat/a/image", "target": "/mat/a/surface"})
    assert made == [(0, 0)] and "input 0, inputMaterial" in out["warning"]


def test_the_model_is_told_an_input_can_be_a_name():
    from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
    wire = next(t for t in get_anthropic_tools_for_worker() if t["name"] == "houdini_connect_nodes")["input_schema"]["properties"]
    assert wire["target_input"]["type"] == wire["source_output"]["type"] == ["integer", "string"]


# -- the lookup ------------------------------------------------------------------------------

def test_the_count_of_a_list_is_in_the_lookup():
    from synapse.routing.knowledge_compact import _count_names, _parm_line, _visible_parms
    parms = [{"name": "custom_volume", "type": "Folder", "data_type": "Int", "default": 0, "label": "Fog Volume"},
             {"name": "noise#", "type": "Float", "label": "Noise", "folder": ["Fog Volume"]},       # a tab
             {"name": "folder0", "type": "Folder", "data_type": "Int", "label": "Materials"},
             {"name": "nummaterials", "type": "Folder", "data_type": "Int", "label": "Number of Materials"},
             {"name": "enable#", "type": "Toggle", "label": "Enable", "folder": ["Number of Materials"]},
             {"name": "primpattern#", "type": "String", "label": "Primitives", "folder": ["Number of Materials"]}]
    assert _count_names(parms) == {"nummaterials": "primpattern#"}
    shown = {p["name"]: p for p in _visible_parms(parms)[0]}
    assert "folder0" not in shown
    assert "how many there are; set it in the same call as its entries, primpattern#" in _parm_line(shown["nummaterials"], "", False, False, 0)


class Ramp(_P):
    """Its count parameter evaluates to the whole ramp, not to a number."""

    def isMultiParmParent(self):
        return True

    def eval(self):
        points = super().eval()
        return points if isinstance(points, int) else SimpleNamespace(keys=lambda: points)


class Inner(_P):
    def isMultiParmParent(self):
        return True


@pytest.mark.parametrize("many", [False, True])
@pytest.mark.parametrize("name,parm,entry", [
    ("ramp", Ramp("ramp", (0.0, .2, .5, .8, 1.0)), "ramp1pos"),
    ("numvals1", Inner("numvals1", 5), "val1_1")])
def test_a_shorter_ramp_or_inner_list_is_told_and_never_refused(dress, name, parm, entry, many):
    handlers, parms, _ = dress(held=4)
    parms[name] = type(parm)(name, _P.eval(parm))
    parms[entry] = _P(entry, 0.0)
    out = _set(handlers, parms={name: 2, entry: .5}) if many else _set(handlers, parm=name, value=2)
    assert "%s went from 5 to 2, which removed 3 of its entries." % name in str(out)


class RealRamp(Ramp):
    """As ``remap`` on an attribremap in 22.0.508: a ramp object, also after a number is set."""

    def eval(self):
        points = _P.eval(self)
        return SimpleNamespace(keys=lambda: tuple(range(points)))


@pytest.mark.parametrize("many", [False, True])
def test_a_ramp_that_took_its_point_count_is_not_a_mismatch(dress, many):
    handlers, parms, _ = dress()
    parms["remap"] = RealRamp("remap", 5)
    out = _set(handlers, parms={"remap": 2, "purpose": "x"}) if many else _set(handlers, parm="remap", value=2)
    assert out["mismatch"] is False and "went from 5 to 2" in str(out)
    parms["remap"].set = lambda *a, **k: None               # one that didn't take it still is
    assert _set(handlers, parm="remap", value=4)["mismatch"] is True


@pytest.fixture
def remap(dress, monkeypatch):
    """As on a real node: the node's own layout lists the ramp too ("remap#pos")."""
    def make(**kw):
        handlers, parms, _ = dress(**kw)
        parms["remap"] = Ramp("remap", (0.0, .2, .5, .8, 1.0))
        parms["remap1pos"] = _P("remap1pos", 0.0)
        node = handlers.hou.node("/stage/dress")
        listed = node.parmTemplateGroup().entries()
        node.parmTemplateGroup = lambda: SimpleNamespace(entries=lambda: (
            Folder("remap", leaf("remap#pos"), leaf("remap#value")), *listed))
        return handlers, parms
    monkeypatch.setattr(Ramp, "multiParmStartOffset", lambda self: 1, raising=False)
    return make


@pytest.mark.parametrize("sent", [{"remap": 2}, {"remap": 2, "remap1pos": .5}])
def test_a_listed_ramp_that_loses_points_is_told_and_not_refused(remap, sent):
    handlers, _parms = remap()
    out = _set(handlers, parms=sent) if len(sent) > 1 else _set(handlers, parm="remap", value=2)
    assert "remap went from 5 to 2, which removed 3 of its entries." in str(out)


def test_a_ramp_does_not_end_the_guard_of_the_list_after_it(remap):
    handlers, parms = remap(held=4)
    with pytest.raises(Exception, match="nummaterials is 4, and setting it to 2 would remove 2"):
        _set(handlers, parms={"remap": 2, "nummaterials": 2, "primpattern1": "/set/a"})
    assert parms["nummaterials"].eval() == 4 and _writes(parms).get("remap") is None


def test_a_parameter_that_cannot_be_read_does_not_end_it_either(remap):
    _handlers, parms = remap(held=4)
    handlers = _handlers
    parms["remap"].eval = lambda: 1 / 0
    parms["remap"].multiParmStartOffset = lambda: 1 / 0
    node = handlers.hou.node("/stage/dress")
    lost = multiparm.cut(node, [parms["remap"], parms["nummaterials"]], [2, 2])
    assert [(one["count"], one["had"], one["new"]) for one in lost] == [("nummaterials", 4, 2)]
