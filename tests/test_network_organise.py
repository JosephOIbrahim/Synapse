"""Network organiser: planner, studio map, apply against a fake hou."""
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT))

from synapse.core.errors import SynapseUserError
from synapse.server import network_organise as org


def nodes():
    return [
        {"path": "/stage/sphere", "type": "sopimport", "context": "Lop", "description": "SOP Import"},
        {"path": "/stage/mat", "type": "materiallibrary", "context": "Lop", "description": "Material Library"},
        {"path": "/stage/key", "type": "light::2.0", "context": "Lop", "description": "Light"},
        {"path": "/stage/cam", "type": "camera", "context": "Lop", "description": "Camera"},
        {"path": "/stage/OUT", "type": "null", "context": "Lop", "description": "Null"},
    ]


def chain():
    paths = [n["path"] for n in nodes()]
    return [{"from": a, "to": b, "input": 0} for a, b in zip(paths, paths[1:])]


STUDIO = org.default_studio_map()


# ---- pure planner ----------------------------------------------------------
@pytest.mark.parametrize("kind,context,expected", [
    ("sopimport", "Lop", "Modeling"),
    ("materiallibrary", "Lop", "Lookdev"),
    ("principledshader::2.0", "Vop", "Lookdev"),
    ("domelight::2.0", "Lop", "Lighting"),
    ("camera", "Lop", "Camera"),
    ("pyrosolver", "Dop", "FX"),
    ("karmarenderproperties", "Lop", "Render"),
    ("usdrender_rop", "Lop", "Render"),
    ("xform", "Lop", "Layout"),
    ("merge", "Lop", "Shared"),
    ("null", "Sop", "Shared"),
    ("sublayer", "Lop", "Shared"),
    ("somethingunheardof", "Obj", "Shared"),
])
def test_department_mapping(kind, context, expected):
    assert org.department_for(kind, context, STUDIO) == expected


def test_context_restricts_a_department():
    custom = {"departments": [{"name": "Sets", "color": [.4, .4, .4], "match": ["box"], "contexts": ["Obj"]},
                              {"name": "Shared", "color": [.4, .4, .4], "match": [], "contexts": []}],
              "fallback": "Shared"}
    assert org.department_for("box", "Obj", custom) == "Sets"
    assert org.department_for("box", "Sop", custom) == "Shared"


@pytest.mark.parametrize("style", org.DIRECTIONS)
def test_every_direction_places_every_node_deterministically(style):
    first = org.plan_organise(nodes(), chain(), style, STUDIO)
    again = org.plan_organise(list(reversed(nodes())), chain(), style, STUDIO)
    assert set(first["positions"]) == {n["path"] for n in nodes()}
    assert first == again
    assert first["direction"] == style
    assert [s["label"] for s in first["sections"]] == ["Modeling", "Lookdev", "Lighting", "Camera", "Shared"]
    assert all(s["box_name"].startswith("synapse_dept_") for s in first["sections"])


def test_unknown_direction_and_cycles_are_refused():
    with pytest.raises(ValueError):
        org.plan_organise(nodes(), chain(), "spiral", STUDIO)
    loop = chain() + [{"from": "/stage/OUT", "to": "/stage/sphere", "input": 0}]
    with pytest.raises(ValueError, match="cycle"):
        org.plan_organise(nodes(), loop, "vertical", STUDIO)


def test_vertical_stacks_and_horizontal_runs():
    vertical = org.plan_organise(nodes(), chain(), "vertical", STUDIO)
    horizontal = org.plan_organise(nodes(), chain(), "horizontal", STUDIO)
    paths = [n["path"] for n in nodes()]
    assert all(vertical["positions"][a][1] > vertical["positions"][b][1] for a, b in zip(paths, paths[1:]))
    assert all(horizontal["positions"][a][0] < horizontal["positions"][b][0] for a, b in zip(paths, paths[1:]))


def test_origin_offsets_the_plan():
    base = org.plan_organise(nodes(), chain(), "vertical", STUDIO)
    moved = org.plan_organise(nodes(), chain(), "vertical", STUDIO, origin=(10.0, 5.0))
    for p, (x, y) in base["positions"].items():
        assert moved["positions"][p] == (round(x + 10.0, 4), round(y + 5.0, 4))


# ---- studio map -------------------------------------------------------------
def test_default_map_shape_and_writer_round_trip(tmp_path):
    names = [d["name"] for d in STUDIO["departments"]]
    assert names == ["Layout", "Modeling", "Lookdev", "Lighting", "Camera", "FX", "Render", "Shared"]
    assert STUDIO["fallback"] == "Shared"
    assert all(len(d["color"]) == 3 and all(0 <= c <= 1 for c in d["color"]) for d in STUDIO["departments"])
    target = org.write_default_studio_map(tmp_path / "sub" / "studio_colors.json")
    loaded = org.load_studio_map(str(target))
    assert loaded["reason"] == "" and loaded["departments"] == STUDIO["departments"]


def test_user_map_overrides_colour_and_matching(tmp_path):
    custom = org.default_studio_map()
    custom["departments"][4]["color"] = [0.1, 0.2, 0.3]
    custom["departments"][0]["match"].append("sphere")
    path = tmp_path / "studio.json"
    path.write_text(json.dumps(custom))
    loaded = org.load_studio_map(str(path))
    assert loaded["reason"] == "" and loaded["source"] == str(path)
    assert org.department_for("sphere", "Sop", loaded) == "Layout"
    plan = org.plan_organise(nodes(), chain(), "vertical", loaded)
    assert {s["label"]: s["color"] for s in plan["sections"]}["Camera"] == (0.1, 0.2, 0.3)


def test_env_variable_selects_the_user_file(tmp_path, monkeypatch):
    custom = org.default_studio_map()
    custom["departments"][1]["name"] = "Assets"
    custom["fallback"] = "Shared"
    path = tmp_path / "env.json"
    path.write_text(json.dumps(custom))
    monkeypatch.setenv(org.STUDIO_ENV, str(path))
    assert [d["name"] for d in org.load_studio_map()["departments"]][1] == "Assets"


@pytest.mark.parametrize("content", [
    "not json {", "[]", '{"departments": []}',
    json.dumps({"departments": [{"name": "A", "color": [2, 0, 0], "match": []}], "fallback": "A"}),
    json.dumps({"departments": [{"name": "A", "color": [.1, .1, .1], "match": []}], "fallback": "Missing"}),
    json.dumps({"departments": [{"name": "A", "color": [.1, .1, .1]}, {"name": "a", "color": [.1, .1, .1]}]}),
    json.dumps({"departments": [{"name": "A", "color": [.1, .1, .1], "match": [3]}]}),
    pytest.param("x" * 70000, id="too-long"),
])
def test_invalid_user_file_gives_default_and_a_reason(tmp_path, content):
    path = tmp_path / "bad.json"
    path.write_text(content)
    loaded = org.load_studio_map(str(path))
    assert loaded["reason"]
    assert loaded["departments"] == STUDIO["departments"]
    assert org.load_studio_map(str(tmp_path / "missing.json"))["reason"] == ""


# ---- fake native --------------------------------------------------------------
class Color:
    def __init__(self, rgb=(0.8, 0.8, 0.8)):
        self._rgb = tuple(rgb)

    def rgb(self):
        return self._rgb


class Category:
    def __init__(self, name):
        self._n = name

    def name(self):
        return self._n


class NType:
    def __init__(self, name, ctx, desc):
        self._n, self._c, self._d = name, ctx, desc

    def name(self):
        return self._n

    def category(self):
        return Category(self._c)

    def description(self):
        return self._d


def _w(owner):
    """Count a write as inside or outside the undo group."""
    root = owner
    while getattr(root, "_parent", None) is not None:
        root = root._parent
    undos = getattr(root, "undos_ref", None)
    if undos is not None:
        undos.writes_inside += 1 if undos.depth else 0
        undos.writes_outside += 0 if undos.depth else 1


class Box:
    def __init__(self, parent, name):
        self.parent, self._name, self._comment, self._color = parent, name, "", Color()
        self._items, self._pos, self._size = [], (0.0, 0.0), (1.0, 1.0)
        self.destroyed = False

    def name(self): return self._name
    def comment(self): return self._comment
    def setComment(self, c): _w(self.parent); self._comment = c
    def color(self): return self._color
    def setColor(self, c): _w(self.parent); self._color = c
    def items(self): return list(self._items)
    def position(self): return self._pos
    def size(self): return self._size

    def addItem(self, node):
        _w(self.parent)
        if node._box is not None:
            node._box._items.remove(node)
        node._box = self
        self._items.append(node)

    def fitAroundContents(self):
        if self._items:
            xs = [n._pos[0] for n in self._items]
            ys = [n._pos[1] for n in self._items]
            self._pos = (min(xs) - 1, min(ys) - 1)
            self._size = (max(xs) - min(xs) + 3, max(ys) - min(ys) + 3)

    def destroy(self, destroy_contents=False):
        for n in self._items:
            n._box = None
        self.destroyed = True
        self.parent._boxes.remove(self)


class Sticky:
    def __init__(self, parent, name):
        self.parent, self._name, self._text = parent, name, ""
        self._pos, self._size = (0.0, 0.0), (1.0, 1.0)
        self.writes_text = 0

    def name(self): return self._name
    def text(self): return self._text
    def setText(self, t): _w(self.parent); self.writes_text += 1; self._text = t
    def position(self): return self._pos
    def setPosition(self, v): _w(self.parent); self._pos = tuple(v)
    def setSize(self, v): self._size = tuple(v)
    def size(self): return self._size
    def destroy(self): self.parent._notes.remove(self)


class FakeNode:
    _next_sid = 100

    def __init__(self, path, kind="null", ctx="Lop", parent=None, network=False):
        FakeNode._next_sid += 1
        self._sid = FakeNode._next_sid
        self._path, self._type = path, NType(kind, ctx, kind.title())
        self._parent, self._network = parent, network
        self._pos, self._color, self._box, self._inputs = (0.0, 0.0), Color(), None, []
        self._userData, self._boxes, self._notes, self.editable = {}, [], [], True

    def path(self): return self._path
    def parent(self): return self._parent
    def type(self): return self._type
    def isNetwork(self): return self._network
    def isEditable(self): return self.editable
    def position(self): return self._pos
    def sessionId(self): return self._sid
    def setPosition(self, v): _w(self); self._pos = tuple(v)
    def color(self): return self._color
    def setColor(self, c): _w(self); self._color = c
    def parentNetworkBox(self): return self._box
    def inputConnections(self): return list(self._inputs)
    def userData(self, key): return self._userData.get(key)
    def setUserData(self, key, value): _w(self); self._userData[key] = value
    def networkBoxes(self): return list(self._boxes)
    def stickyNotes(self): return list(self._notes)

    def createNetworkBox(self, name):
        _w(self)
        box = Box(self, name)
        self._boxes.append(box)
        return box

    def createStickyNote(self, name):
        _w(self)
        note = Sticky(self, name)
        self._notes.append(note)
        return note


class Conn:
    def __init__(self, src, idx=0):
        self.src, self.idx = src, idx

    def inputNode(self): return self.src
    def inputIndex(self): return self.idx


class FakeUndos:
    def __init__(self, enabled=True):
        self.enabled, self.groups, self.depth = enabled, [], 0
        self.writes_outside = self.writes_inside = 0

    def areEnabled(self): return self.enabled

    def group(self, label):
        undos = self

        class Ctx:
            def __enter__(self_):
                undos.groups.append(label)
                undos.depth += 1

            def __exit__(self_, *a):
                undos.depth -= 1
        return Ctx()


class FakeHou:
    class nodeFlag:
        DisplayComment = "dc"

    def __init__(self, undo=True):
        self.undos = FakeUndos(undo)
        self.stage = FakeNode("/stage", "stage", "Lop", network=True)
        self.by_path = {"/stage": self.stage}
        self.stage.undos_ref = self.undos
        self.stage.children = lambda: [n for p, n in self.by_path.items() if p != "/stage"]

    def add(self, name, kind, ctx="Lop"):
        node = FakeNode("/stage/" + name, kind, ctx, parent=self.stage)
        self.by_path[node.path()] = node
        return node

    def node(self, path): return self.by_path.get(path)
    Vector2 = staticmethod(lambda v: tuple(v))
    Color = staticmethod(lambda v: Color(v))


def scene(undo=True, each=3):
    """The chain, with *each* nodes of every kind: three is the least that gets a box."""
    hou = FakeHou(undo)
    made = {}
    for n in nodes():
        for i in range(each):
            node = hou.add(n["path"].rsplit("/", 1)[1] + (str(i + 1) if i else ""),
                           n["type"].split("::")[0])
            made[node.path()] = node
    paths = list(made)
    for a, b in zip(paths, paths[1:]):
        made[b]._inputs.append(Conn(made[a]))
    return hou, paths


RECEIPT = {"made": ["/stage/key", "/stage/cam"], "set": [{"node": "/stage/key", "parm": "intensity", "value": 2}],
           "request": "a key light and camera"}


def test_apply_colours_boxes_notes_and_records_ownership():
    hou, paths = scene()
    result = org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, RECEIPT)
    assert result["status"] == "updated" and result["direction"] == "vertical"
    assert result["departments"] == ["Modeling", "Lookdev", "Lighting", "Camera", "Shared"]
    assert hou.undos.groups == ["SYNAPSE: Organise network"]          # one undo group
    key = hou.by_path["/stage/key"]
    assert key.color().rgb() == (0.55, 0.50, 0.30)
    assert key.parentNetworkBox().name() == "synapse_dept_lighting"
    assert {b.name() for b in hou.stage.networkBoxes()} == {
        "synapse_dept_" + s for s in ("modeling", "lookdev", "lighting", "camera", "shared")}
    texts = {s.name(): s.text() for s in hou.stage.stickyNotes()}
    assert texts == {"synapse_note_" + label.lower(): "SYNAPSE · %s · 3 nodes" % label
                     for label in result["departments"]}
    # What was typed can name a client, and all of this is saved in the scene.
    saved = [*texts.values(), hou.stage.userData(org.METADATA_KEY)] + [b.comment() for b in hou.stage.networkBoxes()]
    assert not any("a key light and camera" in text for text in saved)
    meta = json.loads(hou.stage.userData(org.METADATA_KEY))
    assert set(meta["notes"]) == set(texts)


def test_apply_is_idempotent():
    hou, paths = scene()
    org.apply_organise(hou, "/stage", paths, "horizontal", STUDIO, RECEIPT)
    again = org.apply_organise(hou, "/stage", paths, "horizontal", STUDIO, RECEIPT)
    assert again["status"] == "unchanged" and again["changed_nodes"] == []


@pytest.mark.parametrize("above, below", [(True, False), (True, True)])
def test_a_note_never_covers_an_artists_node(above, below):
    # 5.108's window check: the yellow note sat on top of the artist's own node.
    hou, paths = scene()
    org.apply_organise(hou, "/stage", paths, "horizontal", STUDIO, RECEIPT)
    note = hou.stage.stickyNotes()[0]
    box = next(b for b in hou.stage.networkBoxes() if org._NOTE_PREFIX + b.name()[len(org._BOX_PREFIX):] == note.name())
    (bx, by), (_, bh) = box.position(), box.size()
    spots = [(bx, by + bh + 0.5)] * above + [(bx, by - 1.0)] * below
    for i, spot in enumerate(spots):
        hou.add("artist%d" % i, "xform")._pos = spot
    org.seat_notes(hou, hou.stage)
    nx, ny, nw, nh = org._rect(note)
    for node in (n for n in hou.stage.children() if n.path().startswith("/stage/artist")):
        x, y, w, h = org._rect(node)
        assert nx >= x + w or x >= nx + nw or ny >= y + h or y >= ny + nh, (note.position(), node.path())
    assert (tuple(note.position())[1] < by) is not below    # below its box when that is free, else further up
    seat = tuple(note.position())
    org.seat_notes(hou, hou.stage)
    assert tuple(note.position()) == seat


def test_only_the_given_nodes_are_touched_and_artist_items_survive():
    hou, paths = scene()
    artist = hou.add("artist", "xform")
    artist._pos, artist._color = (50.0, 50.0), Color((0.1, 0.9, 0.1))
    artist_box = hou.stage.createNetworkBox("my_box")
    artist_box._comment = "mine"
    artist_box.addItem(artist)
    artist_note = hou.stage.createStickyNote("synapse_note_lighting")   # artist note, same name
    artist_note.setText("keep me")
    org.apply_organise(hou, "/stage", paths[:9], "vertical", STUDIO, RECEIPT)
    assert artist._pos == (50.0, 50.0) and artist._color.rgb() == (0.1, 0.9, 0.1)
    assert artist.parentNetworkBox() is artist_box and artist_box.comment() == "mine"
    assert artist_note.text() == "keep me"
    assert hou.by_path["/stage/cam"]._pos == (0.0, 0.0)               # not in node_paths
    assert hou.by_path["/stage/cam"].parentNetworkBox() is None


@pytest.mark.parametrize("direction", ["vertical", "horizontal"])
def test_the_arrangement_steps_aside_from_the_artists_nodes(direction):
    free, paths = scene()
    org.apply_organise(free, "/stage", paths, direction, STUDIO, RECEIPT)
    spots = [free.by_path[p]._pos for p in paths]
    hou, paths = scene()
    for i, spot in enumerate(spots[1:]):          # an artist's node on every later spot
        hou.add("artist%d" % i, "null")._pos = spot
    org.apply_organise(hou, "/stage", paths, direction, STUDIO, RECEIPT)
    placed = [hou.by_path[p]._pos for p in paths]
    assert not set(placed) & set(spots[1:])
    assert [hou.by_path["/stage/artist%d" % i]._pos for i in range(len(spots) - 1)] == spots[1:]


def test_a_node_in_an_artist_box_keeps_its_box():
    hou, paths = scene()
    artist_box = hou.stage.createNetworkBox("review")
    artist_box.addItem(hou.by_path["/stage/key"])
    org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, RECEIPT)
    assert hou.by_path["/stage/key"].parentNetworkBox() is artist_box
    assert hou.by_path["/stage/key"].color().rgb() == (0.55, 0.50, 0.30)


def test_an_artist_box_with_our_name_is_not_edited():
    hou, paths = scene()
    foreign = hou.stage.createNetworkBox("synapse_dept_lighting")
    foreign._comment = "artist wrote this"
    org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, RECEIPT)
    assert foreign.comment() == "artist wrote this" and foreign.items() == []


def test_an_edited_sticky_note_is_left_alone():
    hou, paths = scene()
    org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, RECEIPT)
    note = next(s for s in hou.stage.stickyNotes() if s.name() == "synapse_note_lighting")
    note.setText(note.text() + " (artist addendum)")
    org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, dict(RECEIPT, request="other"))
    assert note.text().endswith("(artist addendum)") and "other" not in note.text()


def test_refuses_when_undo_disabled_or_locked_or_missing():
    hou, paths = scene(undo=False)
    with pytest.raises(SynapseUserError, match="Undo"):
        org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, RECEIPT)
    assert all(n._pos == (0.0, 0.0) for p, n in hou.by_path.items() if p != "/stage")
    hou, paths = scene()
    hou.stage.editable = False
    with pytest.raises(SynapseUserError, match="locked"):
        org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, RECEIPT)
    from synapse.core.errors import NodeNotFoundError
    with pytest.raises(NodeNotFoundError):
        org.apply_organise(hou, "/nope", paths, "vertical", STUDIO, RECEIPT)
    with pytest.raises(SynapseUserError):
        org.apply_organise(hou, "/stage", paths, "spiral", STUDIO, RECEIPT)


def test_missing_nodes_are_skipped_and_none_left_means_unchanged():
    hou, _ = scene()
    out = org.apply_organise(hou, "/stage", ["/stage/ghost"], "vertical", STUDIO, RECEIPT)
    assert out["status"] == "unchanged" and hou.undos.groups == []


def test_invalid_metadata_changes_nothing():
    hou, paths = scene()
    hou.stage.setUserData(org.METADATA_KEY, "{not json")
    with pytest.raises(SynapseUserError, match="metadata"):
        org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, RECEIPT)
    assert hou.undos.groups == []


def test_second_turn_adds_to_existing_boxes_and_empty_owned_box_goes():
    hou, paths = scene()
    org.apply_organise(hou, "/stage", paths[:9], "vertical", STUDIO, RECEIPT)
    org.apply_organise(hou, "/stage", paths[9:], "vertical", STUDIO, RECEIPT)
    assert hou.stage.networkBoxes() and len(hou.stage.networkBoxes()) == 5


# ---- review fixes ---------------------------------------------------------------
def meta(hou):
    return json.loads(hou.stage.userData(org.METADATA_KEY))


def test_all_writes_happen_inside_the_undo_group():
    hou, paths = scene()
    org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, RECEIPT)
    org.apply_organise(hou, "/stage", paths, "horizontal", STUDIO, RECEIPT)
    assert hou.undos.writes_inside > 0 and hou.undos.writes_outside == 0
    assert hou.undos.depth == 0


def test_a_failure_inside_the_group_closes_it_and_is_reported():
    hou, paths = scene()
    boom = hou.by_path[paths[1]]

    def explode(v):
        raise RuntimeError("hou said no")
    boom.setPosition = explode
    with pytest.raises(org.OrganiseWriteError, match="hou said no"):
        org.apply_organise(hou, "/stage", paths, "horizontal", STUDIO, RECEIPT)
    assert hou.undos.depth == 0 and hou.undos.groups == ["SYNAPSE: Organise network"]


def test_validation_failures_never_open_the_group():
    hou, paths = scene()
    hou.stage.setUserData(org.METADATA_KEY, "{bad")
    hou.undos.writes_outside = 0
    with pytest.raises(SynapseUserError):
        org.apply_organise(hou, "/stage", paths, "horizontal", STUDIO, RECEIPT)
    assert hou.undos.groups == [] and hou.undos.writes_outside == 0


def test_load_studio_map_survives_recursion_error(tmp_path):
    f = tmp_path / "deep.json"
    f.write_text("[" * 20000 + "]" * 20000)
    out = org.load_studio_map(str(f))
    assert out["departments"] and out["reason"]


def note_of(hou, name="synapse_note_lighting"):
    return next((s for s in hou.stage.stickyNotes() if s.name() == name), None)


def test_a_deleted_note_is_not_resurrected():
    hou, paths = scene()
    org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, RECEIPT)
    note_of(hou).destroy()
    org.apply_organise(hou, "/stage", paths, "horizontal", STUDIO, RECEIPT)
    org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, RECEIPT)
    assert note_of(hou) is None
    assert "synapse_note_lighting" in meta(hou)["deleted_notes"]
    assert "synapse_note_lighting" not in meta(hou)["notes"]
    assert note_of(hou, "synapse_note_camera") is not None


@pytest.mark.parametrize("kind,expected", [
    ("studio::geo::1.0", "Shared"),
    ("studio::domelight::2.0", "Lighting"),
    ("proparty", "Shared"),
    ("prop", "Shared"),
    ("usd_rop", "Render"),
    ("geometry::rop", "Render"),
    ("Lop/camera", "Camera"),
    ("studio::camera::1.0", "Camera"),
])
def test_department_matches_the_type_core_on_token_boundaries(kind, expected):
    assert org.department_for(kind, "Lop", STUDIO) == expected


def test_namespace_is_not_the_core():
    custom = {"departments": [{"name": "Studio", "color": [.4, .4, .4], "match": ["studio"], "contexts": []},
                              {"name": "Shared", "color": [.4, .4, .4], "match": [], "contexts": []}],
              "fallback": "Shared"}
    assert org.department_for("studio::geo::1.0", "Lop", custom) == "Shared"


def test_nodes_already_in_another_box_get_no_empty_department_box():
    """A build's own section box keeps its nodes; no empty box is left beside it."""
    hou, paths = scene()
    section = hou.stage.createNetworkBox("synapse_section_x")
    for path in paths:
        section.addItem(hou.by_path[path])
    org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, RECEIPT)
    assert hou.stage.networkBoxes() == [section] and hou.stage.stickyNotes() == []
    assert hou.by_path["/stage/key"].color().rgb() == (0.55, 0.50, 0.30)


def test_seat_notes_moves_a_note_back_above_its_box_without_rewriting_text():
    hou, paths = scene()
    org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, RECEIPT)
    mine = hou.stage.createStickyNote("synapse_note_mine")
    note = note_of(hou)
    text, writes = note.text(), note.writes_text
    box = next(b for b in hou.stage.networkBoxes() if b.name() == "synapse_dept_lighting")
    box._pos = (40.0, -7.0)
    org.seat_notes(hou, hou.stage)
    assert note.position() == (40.0, -7.0 + box.size()[1] + 0.3)
    assert note.text() == text and note.writes_text == writes
    assert mine.position() == (0.0, 0.0)


def test_an_artists_backdrop_box_does_not_throw_the_note_away():
    hou, paths = scene()
    org.apply_organise(hou, "/stage", paths, "horizontal", STUDIO, RECEIPT)
    before = [tuple(n.position()) for n in hou.stage.stickyNotes()]
    backdrop = hou.stage.createNetworkBox("backdrop")
    backdrop._pos, backdrop._size = (-5.0, -40.0), (100.0, 80.0)
    org.seat_notes(hou, hou.stage)
    assert [tuple(n.position()) for n in hou.stage.stickyNotes()] == before


# ---- what a note counts, and the least a box holds -------------------------------
def box_of(hou, name="synapse_dept_lighting"):
    return next((b for b in hou.stage.networkBoxes() if b.name() == name), None)


def tidy(hou, paths):
    return org.apply_organise(hou, "/stage", paths, "vertical", STUDIO, {"made": list(paths)})


def lights(count):
    hou = FakeHou()
    return hou, [hou.add("light%d" % i, "light").path() for i in range(count)]


@pytest.mark.parametrize("count", [1, 2])
def test_fewer_than_three_nodes_get_their_colour_but_no_box_and_no_note(count):
    hou, paths = lights(count)
    assert tidy(hou, paths)["departments"] == ["Lighting"]
    assert hou.stage.networkBoxes() == [] and hou.stage.stickyNotes() == []
    assert hou.by_path[paths[0]].color().rgb() == (0.55, 0.50, 0.30)
    assert meta(hou) == {"boxes": {}, "notes": {}, "deleted_notes": []}
    assert tidy(hou, paths)["status"] == "unchanged"


def test_nodes_that_stay_in_an_artists_box_do_not_count_towards_three():
    hou, paths = lights(3)
    hou.stage.createNetworkBox("review").addItem(hou.by_path[paths[0]])
    tidy(hou, paths)
    assert box_of(hou) is None and hou.stage.stickyNotes() == []


def test_a_note_counts_the_nodes_in_its_box_not_the_ones_this_turn_made():
    hou, paths = lights(4)
    tidy(hou, paths[:3])
    tidy(hou, paths[3:])        # one more light, on a later turn
    box_of(hou)._items.append(Sticky(hou.stage, "artist_note"))     # not a node
    tidy(hou, paths[3:])
    assert note_of(hou).text() == "SYNAPSE · Lighting · 4 nodes"


def test_a_box_that_shrank_stays_and_its_note_stays_true():
    hou, paths = lights(3)
    tidy(hou, paths)
    box = box_of(hou)
    for path in paths[:2]:      # the artist takes two out
        box._items.remove(hou.by_path[path])
        hou.by_path[path]._box = None
    camera = hou.add("cam", "camera")
    tidy(hou, [camera.path()])
    assert box_of(hou) is box and note_of(hou).text() == "SYNAPSE · Lighting · 1 node"
    tidy(hou, [hou.add("light9", "light").path()])
    assert len(box.items()) == 2 and note_of(hou).text() == "SYNAPSE · Lighting · 2 nodes"


def test_a_small_box_gets_no_new_note_and_a_deleted_one_stays_gone():
    hou, paths = lights(3)
    tidy(hou, paths)
    note_of(hou).destroy()
    tidy(hou, [hou.add("light9", "light").path()])
    assert len(box_of(hou).items()) == 4 and note_of(hou) is None


def test_an_edited_note_and_a_renamed_box_are_left_alone_while_others_are_counted():
    hou, paths = scene()
    tidy(hou, paths)
    note_of(hou).setText("my words")
    box_of(hou, "synapse_dept_camera").setComment("shot cameras")
    before = {n.name(): n.text() for n in hou.stage.stickyNotes()}
    tidy(hou, [hou.add("null9", "null").path()])
    after = {n.name(): n.text() for n in hou.stage.stickyNotes()}
    assert after == dict(before, synapse_note_shared="SYNAPSE · Shared · 4 nodes")
    assert box_of(hou, "synapse_dept_camera").comment() == "shot cameras"
