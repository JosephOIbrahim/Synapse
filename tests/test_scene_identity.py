"""A scene's saved decisions follow its file when SYNAPSE did not see it copied or renamed."""
import contextlib
import json
import shutil
from pathlib import Path

import pytest

from synapse.memory import store as module
from tests.test_memory_lifecycle import remember, saved, seat  # noqa: F401 -- fixture

from synapse.host import memory_lifecycle as lifecycle

KEY = lifecycle.SCENE_ID_KEY


class Obj:
    """/obj, as far as the scene id sees it."""
    def __init__(self):
        self.data, self.writes, self.undoable, self.quiet = {}, 0, 0, False

    def userData(self, key):
        return self.data.get(key)

    def setUserData(self, key, value):
        self.data[key] = value
        self.writes += 1
        self.undoable += not self.quiet


@pytest.fixture
def scene(seat):  # noqa: F811
    """The seat's hou with an /obj, and "files" that keep its user data."""
    fake, hip = module.hou, seat.hip
    state = {"obj": Obj()}
    files = {}

    @contextlib.contextmanager
    def disabler():
        state["obj"].quiet = True
        try:
            yield
        finally:
            state["obj"].quiet = False

    fake.node = lambda path: state["obj"] if path == "/obj" else None
    fake.undos = type("Undos", (), {"disabler": staticmethod(disabler)})
    hip.name = hip.path
    fake.frame = lambda: 1.0

    def save(path):
        saved(path)
        files[str(path)] = dict(state["obj"].data)
        hip.fire("AfterSave", path)

    def open_(path):
        hip.fire("BeforeLoad")
        state["obj"] = Obj()
        state["obj"].data = dict(files.get(str(path), {}))
        seat.values["JOB"] = str(Path(path).parent)
        hip.fire("AfterLoad", path)

    def copy(source, target):
        """In the file browser: SYNAPSE hears nothing."""
        saved(target)
        files[str(target)] = dict(files.get(str(source), {}))

    def new():
        hip.fire("BeforeClear")
        state["obj"] = Obj()
        hip.current = str(seat.root / "untitled.hip")
        hip.fire("AfterClear")

    seat.values["JOB"] = str(seat.root / "show")
    return type("Scene", (), dict(
        seat=seat, root=seat.root / "show", fake=fake, save=staticmethod(save),
        open=staticmethod(open_), copy=staticmethod(copy), new=staticmethod(new),
        obj=property(lambda self: state["obj"])))()


def decide(scene, text):
    """What handle_memory_decide does for a scene decision."""
    owner = lifecycle.ensure_current_memory()
    record = remember(owner, scene.seat.hip.current, text)
    lifecycle.remember_scene(scene.fake, owner)
    return record


def reach():
    owner = lifecycle.ensure_current_memory()
    return {m.content for m in owner._decisions_in_reach()}


def lineage():
    return json.loads((module._global_synapse.storage_dir / "scene_lineage.json").read_text())


def test_nothing_is_written_until_a_scene_decision_is_saved(scene):
    scene.save(scene.root / "v001.hip")
    reach()
    scene.open(scene.root / "v001.hip")
    reach()
    assert scene.obj.writes == 0


def test_the_id_is_random_written_once_and_adds_no_undo_step(scene):
    scene.save(scene.root / "v001.hip")
    decide(scene, "warm key")
    decide(scene, "cool fill")
    (value,) = scene.obj.data.values()
    assert lifecycle._SCENE_ID.fullmatch(value) and list(scene.obj.data) == [KEY]
    assert (scene.obj.writes, scene.obj.undoable) == (1, 0)
    assert list(lineage()["ids"]) == [value]


@pytest.mark.parametrize("how", ["copied", "renamed", "saved without SYNAPSE"])
def test_a_scene_synapse_did_not_see_saved_keeps_its_decisions(scene, how):
    first = scene.root / "v001.hip"
    scene.save(first)
    decide(scene, "warm key")
    scene.save(first)
    other = scene.root / "v002.hip"
    scene.copy(first, other)
    if how == "renamed":
        first.unlink()
    scene.open(other)
    assert reach() == {"warm key"}
    assert len(lineage()["ids"][scene.obj.data[KEY]]) == 2


def test_a_scene_already_open_when_synapse_starts_is_matched(scene):
    first, other = scene.root / "v001.hip", scene.root / "v002.hip"
    scene.save(first)
    decide(scene, "warm key")
    scene.save(first)
    scene.copy(first, other)
    scene.open(other)
    lifecycle._release(module._global_synapse)
    (module._global_synapse.storage_dir / "scene_lineage.json").write_text(json.dumps(
        {"schema": 1, "scenes": {}, "ids": {scene.obj.data[KEY]: [lifecycle._key(first)]}}))
    module._global_synapse = None
    assert {m.content for m in module.get_synapse_memory()._decisions_in_reach()} == {"warm key"}


def test_a_moved_project_folder_keeps_its_decisions(scene):
    first = scene.root / "v001.hip"
    scene.save(first)
    decide(scene, "warm key")
    scene.save(first)
    elsewhere = scene.seat.root / "scratch.hip"
    scene.seat.values["JOB"] = ""
    scene.save(elsewhere)                      # lets go of the project's store
    moved = scene.seat.root / "moved"
    shutil.copytree(scene.root, moved)
    shutil.rmtree(scene.root)
    scene.copy(first, moved / "v001.hip")
    scene.open(moved / "v001.hip")
    assert reach() == {"warm key"}


def test_a_listed_scene_does_not_take_over_a_later_versions_decisions(scene):
    first, second = scene.root / "v001.hip", scene.root / "v002.hip"
    scene.save(first)
    decide(scene, "warm key")
    scene.save(first)
    scene.save(second)                         # Save As inside SYNAPSE
    decide(scene, "cool fill")
    scene.save(second)
    assert reach() == {"warm key", "cool fill"}
    scene.open(first)
    assert reach() == {"warm key"}
    assert lineage()["ids"][scene.obj.data[KEY]] == [lifecycle._key(first), lifecycle._key(second)]


def test_an_untitled_scene_is_listed_by_its_first_save(scene):
    decide(scene, "warm key")
    value = scene.obj.data[KEY]
    path = module._global_synapse.storage_dir / "scene_lineage.json"
    assert not path.exists()
    first, other = scene.root / "v001.hip", scene.root / "copy.hip"
    scene.save(first)
    assert lineage()["ids"] == {value: [lifecycle._key(first)]}
    scene.copy(first, other)
    scene.open(other)
    assert reach() == {"warm key"}


def test_file_new_does_not_carry_the_id(scene):
    scene.save(scene.root / "v001.hip")
    decide(scene, "warm key")
    old = scene.obj.data[KEY]
    scene.new()
    assert not scene.obj.data
    decide(scene, "other scene")
    assert scene.obj.data[KEY] != old


def test_a_file_without_ids_still_loads_and_bad_ids_are_refused(scene):
    hip = scene.root / "v001.hip"
    scene.save(hip)
    owner = lifecycle.ensure_current_memory()
    path = owner.storage_dir / "scene_lineage.json"
    path.write_text(json.dumps({"schema": 1, "scenes": {}}))
    assert lifecycle.scene_hip_paths(owner) == {lifecycle._key(hip)}
    for ids in ([], {"not-an-id": []}, {"a" * 32: "path"}, {"a" * 32: [1]}):
        path.write_text(json.dumps({"schema": 1, "scenes": {}, "ids": ids}))
        with pytest.raises(RuntimeError, match="lineage"):
            lifecycle.scene_hip_paths(owner)


def test_a_save_as_keeps_the_ids_already_listed(scene):
    scene.save(scene.root / "v001.hip")
    decide(scene, "warm key")
    value = scene.obj.data[KEY]
    scene.save(scene.root / "v002.hip")
    assert len(lineage()["ids"][value]) == 2


@pytest.mark.parametrize("broken", ["read", "write"])
def test_a_scene_that_cannot_be_named_blocks_nothing(scene, monkeypatch, broken, caplog):
    def refuse(*args, **kwargs):
        raise OSError("refused")
    scene.save(scene.root / "v001.hip")
    monkeypatch.setattr(Obj, "userData" if broken == "read" else "setUserData", refuse)
    record = decide(scene, "warm key")
    scene.open(scene.root / "v001.hip")
    assert record.content in reach() and "refused" in caplog.text


def test_a_store_that_cannot_be_written_blocks_nothing(scene, monkeypatch, caplog):
    first, other = scene.root / "v001.hip", scene.root / "v002.hip"
    scene.save(first)
    decide(scene, "warm key")
    scene.save(first)
    scene.copy(first, other)

    def refuse(*args, **kwargs):
        raise OSError("read-only store")
    monkeypatch.setattr(lifecycle, "_write_lineage", refuse)
    scene.open(other)
    assert reach() == set()                    # not matched, but bound and usable
    assert not module._global_synapse._memory_binding_error and "read-only store" in caplog.text


@pytest.mark.parametrize("scope, named", [("scene", True), ("project", False)])
def test_only_a_scene_decision_names_the_scene(scene, monkeypatch, scope, named):
    from synapse.session import tracker
    scene.save(scene.root / "v001.hip")
    monkeypatch.setattr(tracker, "HOU_AVAILABLE", True)
    monkeypatch.setattr(tracker, "hou", scene.fake, raising=False)
    bridge = tracker.SynapseBridge()
    bridge.refresh_memory_owner()
    result = bridge.handle_memory_decide(
        {"decision": "Keep the key warm", "reasoning": "asked", "scope": scope})
    assert result.get("recorded"), result
    assert (KEY in scene.obj.data) is named
