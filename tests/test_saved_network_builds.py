"""A network saved on one 22.0.x build inserts on another only when it reads back equal."""
import contextlib
import types

import pytest

from synapse.host import saved_networks as sn
from synapse.recipes.library import LibraryError

SNAPSHOT = {"houdini": "22.0.400", "roots": ["light"], "wires": [], "boxes": [], "dots": [], "dependencies": [],
            "nodes": [{"name": "light", "type": "domelight::3.0", "category": "Lop", "position": [0, 0]}]}


class _Item:
    def __init__(self, path):
        self._path, self.children_, self.gone = path, [], False

    def path(self): return self._path
    def name(self): return self._path.rsplit("/", 1)[1]
    def children(self): return [c for c in self.children_ if not c.gone]
    def allSubChildren(self, recurse_in_locked_nodes=False): return self.children()
    def networkDots(self): return ()
    def networkBoxes(self): return ()
    def setPosition(self, value): pass
    def setDisplayFlag(self, value): pass
    def destroy(self): self.gone = True

    def createNode(self, kind, name, run_init_scripts=False):
        self.children_.append(_Item(self._path + "/" + name))
        return self.children_[-1]

    def loadItemsFromFile(self, path):
        self.children_.append(_Item(self._path + "/light"))


@pytest.fixture
def scene(monkeypatch):
    stage = _Item("/stage")
    hou = types.SimpleNamespace(
        build="22.0.508", Vector2=tuple, undos=types.SimpleNamespace(group=lambda label: contextlib.nullcontext()),
        node=lambda path: stage if path == "/stage" else next((c for c in stage.children() if c.path() == path), None),
        nodeTypeCategories=lambda: {"Lop": types.SimpleNamespace(nodeTypes=lambda: {"domelight::3.0": 1})})
    hou.applicationVersionString = lambda: hou.build
    monkeypatch.setattr(sn, "_hou", lambda: hou)
    monkeypatch.setattr(sn, "_main", lambda call: call())
    monkeypatch.setattr(sn, "_dots", lambda nodes, parent: ())
    monkeypatch.setattr(sn, "observe", lambda nodes, parent: dict(SNAPSHOT))
    service = object.__new__(sn.SavedNetworkService)
    service.library = types.SimpleNamespace(load=lambda r, v: {"name": "Key", "snapshot": SNAPSHOT},
                                            version_path=lambda r, v: __import__("pathlib").Path("x"))
    return types.SimpleNamespace(hou=hou, stage=stage, service=service)


def test_same_minor_inserts_and_names_the_source_build(scene):
    result = scene.service.restore("r" * 32, 1)
    assert result["status"] == "inserted" and result["source_houdini"] == "22.0.400"
    assert "22.0.400" in result["message"] and "22.0.508" in result["message"]


def test_same_build_message_is_unchanged(scene):
    scene.hou.build = "22.0.400"
    assert scene.service.restore("r" * 32, 1)["message"] == (
        "Inserted Key in a new subnet. External references remain as listed.")


@pytest.mark.parametrize("build", ["22.5.100", "21.0.671", "23.0.400"])
def test_other_major_minor_is_refused_before_any_node(scene, build):
    scene.hou.build = build
    with pytest.raises(LibraryError, match="22.0.400"):
        scene.service.restore("r" * 32, 1)
    assert scene.stage.children_ == []


@pytest.mark.parametrize("key", ["nodes", "wires", "roots", "boxes", "dots"])
def test_a_changed_node_on_the_new_build_is_removed_and_named(scene, monkeypatch, key):
    monkeypatch.setattr(sn, "observe", lambda nodes, parent: dict(SNAPSHOT, **{key: ["different"]}))
    with pytest.raises(LibraryError, match="saved in Houdini 22.0.400") as err:
        scene.service.restore("r" * 32, 1)
    assert "removed" in str(err.value) and scene.stage.children() == []


def test_missing_type_is_refused_before_any_node(scene):
    scene.hou.nodeTypeCategories = lambda: {"Lop": types.SimpleNamespace(nodeTypes=dict)}
    with pytest.raises(LibraryError, match="domelight"):
        scene.service.restore("r" * 32, 1)
    assert scene.stage.children_ == []


@pytest.mark.parametrize("fails", [False, True])
def test_an_insert_is_one_marked_step_of_the_request_that_asked(scene, monkeypatch, fails):
    from synapse.core import undo_record
    labels, open_ = [], []

    @contextlib.contextmanager
    def group(label):
        open_.append(label)
        yield
        labels.insert(0, open_.pop())
    if fails:
        monkeypatch.setattr(sn, "observe", lambda nodes, parent: {**SNAPSHOT, "wires": ["another"]})
        destroy = _Item.destroy
        monkeypatch.setattr(_Item, "destroy", lambda node: (open_ or pytest.fail("cleaned up in a step of its own")) and destroy(node))
        group = contextlib.contextmanager(lambda label: (yield open_.append(label)))
    scene.hou.undos = types.SimpleNamespace(group=group, areEnabled=lambda: True, undoLabels=lambda: tuple(labels))
    undo_record.forget()
    request = undo_record.begin("put my key network in")
    with undo_record.panel_call():
        if fails:
            with pytest.raises(LibraryError, match="The new subnet was removed"):
                scene.service.restore("r" * 32, 1)
            assert request.made == [] and not request.silent
        else:
            scene.service.restore("r" * 32, 1)
            assert request.steps == labels == ["SYNAPSE insert saved network (request %s, step 1)" % request.id]
            assert [path for path, _ in request.made] == [scene.stage.children()[0].path()]
    undo_record.forget()
