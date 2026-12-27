"""Fur and the groom check from the panel: what is read, what the check reads, what is said.

The stand-in Houdini is the one test_groom_setups builds the setup in. Nothing here runs Houdini.
"""
import sys
import types

import pytest

from synapse import groom
from synapse.groom import groom_check, selected, setups
from synapse.prompts import groom as asked
from synapse.prompts import reader
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE, Known
from test_groom_setups import _built
from test_prompt_panel import panel  # noqa: F401 -- fixture

BOX = World(things=(Known("/obj/box1", "geo", NODE),), selection=("/obj/box1",))


# --------------------------------------------------------------------------- reading the line


@pytest.mark.parametrize("line", [
    "add fur to this", "put fur on the selected mesh", "make fur on this mesh", "grow fur on the selection",
    "fur this", "add fur", "can you add fur to this?", "please put some fur on my model", "give this mesh fur",
    "cover this in fur", "make the selected object furry", "Fur the selection.", "i want fur on this",
])
def test_a_fur_request_is_read(line):
    for world in (World(), BOX):
        got = reader.read(line, world)
        assert (got.route, got.action) == (reader.ACT, "fur_setup"), line
    assert reader.might(line)


@pytest.mark.parametrize("line", [
    "check this groom", "check the fur", "check this fur", "check the selected groom", "can you check my fur?",
    "check groom", "run a groom check",
])
def test_a_check_request_is_read(line):
    got = reader.read(line, World())
    assert (got.route, got.action) == (reader.ACT, "groom_check"), line
    assert reader.risk(got) == "look" and reader.might(line)


@pytest.mark.parametrize("line", [
    "how do I add fur?", "how do i add fur to this", "can i add fur to this?", "add fur to this?", "what is fur",
    "don't add fur to this", "do not fur this", "no fur", "make a fur material", "add a fur shader to this",
    "add fur and render it", "add fur to this and then render", "add fur to box1", "add fur to /obj/box1",
    "put fur on the box", "make the fur longer", "add more fur", "make this fur thicker", "comb the fur",
    "delete the fur", "add fur tomorrow", "i added fur yesterday", "add long red fur to this", "fur", "furry",
    "add fur to this with 1000 hairs", "why does the fur check fail?", "check the fur material",
    "check this groom and fix it", "don't check the fur", '"add fur to this"', "add fur to the sand pile",
])
def test_anything_else_is_left_alone(line):
    for world in (World(), BOX):
        assert reader.read(line, world).action not in ("fur_setup", "groom_check"), line


def test_nothing_is_offered_until_it_is_proven(monkeypatch):
    assert groom.PROVEN_IN_HOUDINI is True and len(asked.rows()) == 2
    monkeypatch.setattr(groom, "PROVEN_IN_HOUDINI", False)
    assert asked.rows() == ()
    for line in ("add fur to this", "check this fur"):
        assert reader.read(line, World()).action not in ("fur_setup", "groom_check")


def test_every_row_is_read_as_its_own_action():
    assert [asked.read(request) for _title, request, _says in asked.rows()] == ["fur_setup", "groom_check"]


def test_the_commands_list_has_both_rows(monkeypatch):
    from synapse.panel import command_palette as palette
    rows = {e.label: e.request for e in palette.build_palette_entries(force_rebuild=True)}
    assert rows["Fur on mesh"] == "add fur to this" and rows["Groom check"] == "check this groom"
    monkeypatch.setattr(groom, "PROVEN_IN_HOUDINI", False)
    try:
        assert not {"Fur on mesh", "Groom check"} & {e.label for e in palette.build_palette_entries(force_rebuild=True)}
    finally:
        monkeypatch.undo()
        palette.build_palette_entries(force_rebuild=True)


@pytest.mark.parametrize("picked", ["add fur to this", "check this groom"])
def test_a_picked_row_is_not_sent_to_the_model(picked):
    pytest.importorskip("PySide6")
    from synapse.panel.synapse_panel import SynapsePanel
    sent = []
    SynapsePanel._on_tool_picked(types.SimpleNamespace(_send=lambda p, to_model: sent.append(to_model) or True), picked)
    assert sent == [False]


def test_the_words_after_a_build_say_what_is_still_unread():
    _hou, made, _nodes = _built()
    text = setups.words("fur_on_mesh", made)
    assert "Unchecked" in text and "proven" not in text
    assert made["home"] in text and '"check this fur"' in text and "nothing has been rendered" in text


# --------------------------------------------------------------------------- what the check reads


@pytest.fixture
def reads(monkeypatch):
    seen = []

    def read(hou, node, skin=None, frames=None, **kw):
        seen.append(dict(node=node.path(), skin=skin and skin.path(), frames=frames, **kw))
        return {"facts": {"curves": 100000, "curves_read": 20000, "frames": frames or [40.0],
                          **({"root_distance": {}} if skin else {})},
                "passed": ["Good line."], "failed": ["Bad line."], "unsure": ["Maybe line."],
                "not_checked": ["Skipped line."]}
    monkeypatch.setattr(groom_check, "read_houdini", read)
    return seen


def _selected(hou, *paths):
    hou.selection = [hou.node(p) for p in paths]
    return selected.check_selected(hou)


@pytest.mark.parametrize("pick", ["", "/FUR", "/follow_mesh", "/CONTROLS"])
def test_built_fur_is_read_against_its_live_mesh(reads, pick):
    hou, made, _nodes = _built()
    home = made["home"]
    said = _selected(hou, home + pick)
    assert reads == [dict(node=home + "/FUR", skin=home + "/skin_now", frames=[1.0, 40.0],
                          max_curves=selected.HAIRS_READ, budget_s=selected.SECONDS)]
    assert "against its live mesh" in said and "Read 20,000 of 100,000 hairs" in said
    assert "frames 1 and 40" in said and "Preview Fraction" in said and "12,000" not in said.split("Read")[0]
    order = [said.index(line) for line in ("Bad line.", "Maybe line.", "Good line.", "Skipped line.")]
    assert order == sorted(order) and "—" not in said


def test_a_node_added_after_the_fur_is_still_read_against_the_mesh(reads):
    hou, made, nodes = _built()
    home = hou.node(made["home"])
    after = home.createNode("null", "CACHED")
    after.setInput(0, nodes["FUR"])
    nodes["FUR"].setDisplayFlag(False)                   # Houdini moves the flag itself
    after.setDisplayFlag(True)
    for pick in ("", "/CACHED"):
        _selected(hou, made["home"] + pick)
        assert reads[-1]["node"] == made["home"] + "/CACHED"
        assert reads[-1]["skin"] == made["home"] + "/skin_now" and reads[-1]["frames"] == [1.0, 40.0]


def test_a_step_inside_built_fur_is_read_without_a_skin(reads):
    hou, made, _nodes = _built()
    said = _selected(hou, made["home"] + "/dense")
    assert reads[0]["skin"] is None and reads[0]["frames"] is None
    assert "live mesh" not in said


def test_another_groom_is_read_without_a_skin(reads):
    hou, _made, _nodes = _built()
    hou.obj.createNode("geo", "own_groom")
    _selected(hou, "/obj/own_groom")
    assert (reads[0]["node"], reads[0]["skin"], reads[0]["frames"]) == ("/obj/own_groom", None, None)


@pytest.mark.parametrize("built_on", ["/obj/creature", "/obj/creature/OUT"])
@pytest.mark.parametrize("pick", ["/obj/creature", "/obj/creature/OUT"])
def test_with_the_mesh_selected_its_one_fur_is_read_and_named(reads, built_on, pick):
    from test_groom_setups import FurHou
    hou = FurHou()
    hou.selection = [hou.node(built_on)]
    home = setups.make("fur_on_mesh", hou)["home"]
    said = _selected(hou, pick)
    assert [(r["node"], r["skin"], r["frames"]) for r in reads] == [(home + "/FUR", home + "/skin_now", [1.0, 40.0])]
    assert "You have the mesh %s selected, so I read %s, the one fur" % (pick, home) in said
    assert "Read 20,000 of 100,000 hairs" in said and [n.path() for n in hou.selection] == [pick]
    _selected(hou, home)
    assert "so I read" not in _selected(hou, home)


def test_with_two_furs_on_the_mesh_it_asks_which(reads):
    from test_groom_setups import _make
    hou, made, _nodes = _built()
    hou.obj.createNode("geo", "taken")
    second = hou.obj.createNode                          # Houdini numbers a name that is taken
    hou.obj.createNode = lambda kind, name: second(kind, name + "1" if hou.node("/obj/" + name) else name)
    other = _make(hou)
    said = _selected(hou, "/obj/creature")
    assert not reads and "built 2 furs on /obj/creature" in said and "Select the one to check" in said
    assert made["home"] in said and other["home"] in said and made["home"] != other["home"]


def test_fur_on_another_mesh_or_another_node_of_the_object_is_not_taken(reads):
    hou, _made, _nodes = _built()
    hou.obj.createNode("geo", "rock").createNode("null", "OUT").setDisplayFlag(True)
    hou.node("/obj/creature").createNode("null", "BEFORE")
    for pick in ("/obj/rock", "/obj/rock/OUT", "/obj/creature/BEFORE"):
        assert "so I read" not in _selected(hou, pick) and reads[-1]["node"] == pick


def test_fur_moved_into_a_subnet_is_found(reads):
    hou, made, _nodes = _built()
    home = hou.node(made["home"])
    shelf = hou.obj.createNode("subnet", "shelf")
    hou.obj._children.remove(home)
    shelf._children.append(home)
    home._parent = shelf
    hou.registry.update({n.path(): n for n in [home] + home.children()})
    assert "so I read /obj/shelf/creature_fur," in _selected(hou, "/obj/creature")


def test_rewired_fur_found_from_the_mesh_is_read_without_a_skin(reads):
    hou, made, nodes = _built()
    nodes["follow_mesh"].setInput(2, nodes["SKIN"])
    said = _selected(hou, "/obj/creature")
    assert (reads[0]["node"], reads[0]["skin"]) == (made["home"], None) and "live mesh" not in said


def test_a_rewired_skin_is_not_trusted(reads):
    hou, made, nodes = _built()
    nodes["follow_mesh"].setInput(2, nodes["SKIN"])
    _selected(hou, made["home"])
    assert reads[0]["skin"] is None


@pytest.mark.parametrize("count, says", [(0, "Select one groom"), (2, "Select just one")])
def test_the_check_asks_for_one_thing(reads, count, says):
    hou, made, _nodes = _built()
    assert says in _selected(hou, *[made["home"]] * count) and not reads


def test_something_with_no_hair_says_so(monkeypatch):
    hou, _made, _nodes = _built()
    hou.obj.createNode("geo", "rock")
    monkeypatch.setattr(groom_check, "read_houdini", lambda *a, **k: {
        "facts": {}, "passed": [], "failed": [], "unsure": [], "not_checked": ["6 primitive(s) aren't open curves."]})
    said = _selected(hou, "/obj/rock")
    assert "No hair was read" in said and "fur object" in said


def test_the_reader_takes_a_limit_and_says_what_it_left_out():
    from test_groom_check import _Hou, _Node, _groom_geo, _hairs
    hairs = _hairs()
    rep = groom_check.read_houdini(_Hou(), _Node(lambda f: _groom_geo(hairs)), max_curves=100)
    assert rep["facts"]["curves_read"] == 100 and rep["facts"]["curves"] == 300
    assert any("Read 100 of 300 curves" in line for line in rep["not_checked"])


def test_the_first_cook_does_not_use_up_the_time_for_reading(monkeypatch):
    from test_groom_check import _Hou, _Node, _groom_geo, _hairs
    now = [0.0]
    monkeypatch.setattr(groom_check.time, "monotonic", lambda: now[0])
    hairs = _hairs()

    def slow(frame):
        now[0] += 100.0
        return _groom_geo(hairs)
    rep = groom_check.read_houdini(_Hou(), _Node(slow), budget_s=5.0)
    assert rep["facts"]["curves_read"] == 300


# --------------------------------------------------------------------------- the panel


@pytest.fixture
def drive(panel, monkeypatch):  # noqa: F811
    from synapse.server import main_thread
    monkeypatch.setitem(sys.modules, "hou", sys.modules.get("hou") or types.ModuleType("hou"))
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    panel._spatial_launch = lambda work: work()
    panel._spatial_run_on_main = lambda fn: fn()
    return panel


def test_the_panel_builds_the_fur_with_a_receipt(drive, monkeypatch):
    from synapse.panel import look
    _hou, made, _nodes = _built()
    built, touched = [], []
    monkeypatch.setattr(setups, "make", lambda which, hou: built.append(which) or made)

    def around(call, nodes):
        result, error = call()
        touched.append(nodes(result))
        return result, error, ""
    monkeypatch.setattr(look, "around", around)
    drive._send("add fur to this")
    assert built == ["fur_on_mesh"] and touched == [{"added": [made["home"]]}]
    assert any('"check this fur"' in t for t in map(str, drive.said))


def test_a_refusal_is_said_as_it_is(drive, monkeypatch):
    def refuse(which, hou):
        raise setups.Refused("/obj/a holds packed geometry. Unpack it, then ask again.")
    monkeypatch.setattr(setups, "make", refuse)
    drive._send("add fur to this")
    assert drive.said[-1] == "/obj/a holds packed geometry. Unpack it, then ask again."
    assert not drive._spatial_running


def test_a_failed_build_says_so(drive, monkeypatch):
    def broken(which, hou):
        raise RuntimeError("step failed")
    monkeypatch.setattr(setups, "make", broken)
    drive._send("add fur to this")
    assert drive.said[-1] == "The fur was not built. step failed"


def test_the_panel_says_the_check(drive, monkeypatch):
    monkeypatch.setattr(selected, "check_selected", lambda hou: "Groom check of /obj/a.")
    drive._send("check this fur")
    assert drive.said[-1] == "Groom check of /obj/a." and not drive._spatial_running


def test_a_check_that_breaks_says_so(drive, monkeypatch):
    def broken(hou):
        raise ValueError("odd geometry")
    monkeypatch.setattr(selected, "check_selected", broken)
    drive._send("check this fur")
    assert drive.said[-1].startswith("The groom was not checked.") and "odd geometry" in drive.said[-1]
    assert not drive._spatial_running


def test_a_mesh_that_was_not_read_is_never_called_compared(monkeypatch):
    hou, made, _nodes = _built()
    monkeypatch.setattr(groom_check, "read_houdini", lambda *a, **k: {
        "facts": {"curves": 300, "curves_read": 300, "frames": [1.0]}, "passed": ["Good line."], "failed": [],
        "unsure": [], "not_checked": ["Ran out of time reading the skin."]})
    said = _selected(hou, made["home"])
    assert "against its live mesh" not in said and "The hair was not compared with its live mesh." in said


def test_a_slow_walk_over_the_hairs_still_leaves_time_for_the_skin(monkeypatch):
    from test_groom_check import _Hou, _Node, _groom_geo, _hairs, _skin_geo
    now, whole = [0.0], groom_check._read_prims
    monkeypatch.setattr(groom_check.time, "monotonic", lambda: now[0])

    def slow(*args):
        read = whole(*args)
        now[0] += 5.5
        return read
    monkeypatch.setattr(groom_check, "_read_prims", slow)
    rep = groom_check.read_houdini(_Hou(), _Node(lambda f: _groom_geo(_hairs())), _Node(lambda f: _skin_geo()),
                                   frames=[1, 2], budget_s=5.0)
    assert not any("time" in line for line in rep["not_checked"])
    assert rep["facts"]["frames"] == [1, 2]


def test_a_skin_that_was_asked_for_but_not_read_is_not_called_missing(monkeypatch):
    from test_groom_check import _Hou, _Node, _groom_geo, _hairs, _skin_geo
    monkeypatch.setattr(groom_check, "MAX_SKIN_FACES", 0)
    rep = groom_check.read_houdini(_Hou(), _Node(lambda f: _groom_geo(_hairs())), _Node(lambda f: _skin_geo()))
    assert not any("no mesh to compare" in line for line in rep["not_checked"])
    assert any("The skin wasn't read, so these" in line for line in rep["not_checked"])


@pytest.mark.parametrize("kind, refused", [
    ("cam", True), ("stereocamrig", True), ("hlight::2.0", True), ("envlight", True), ("ambient", True),
    ("pxrdomelight", True), ("lopimportcam", True), ("geo", False), ("subnet", False), ("camel", False)])
def test_cameras_and_lights_are_told_from_meshes(kind, refused):
    assert bool(setups._NOT_MESH.search(kind)) is refused
