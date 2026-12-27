"""A scene's saved decisions follow its file when SYNAPSE did not see it copied or renamed."""
import contextlib
import json
import shutil
from pathlib import Path

import pytest

from synapse.memory import store as module
from synapse.memory.models import Memory, MemoryType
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

    def destroyUserData(self, key):
        del self.data[key]


class Decided(Obj):
    """A node that a decision can be about."""
    def __init__(self, path, data=()):
        super().__init__()
        self._path, self.data = path, dict(data)

    def path(self):
        return self._path

    def sessionId(self):
        return id(self)


@pytest.fixture
def scene(seat):  # noqa: F811
    """The seat's hou with an /obj, and "files" that keep its user data."""
    fake, hip = module.hou, seat.hip
    state = {"obj": Obj()}
    files, nodes = {}, []
    root = type("Root", (), {"allSubChildren": lambda self, *a: tuple(nodes)})()

    @contextlib.contextmanager
    def disabler():
        state["obj"].quiet = True
        try:
            yield
        finally:
            state["obj"].quiet = False

    fake.node = lambda path: {"/obj": state["obj"], "/": root}.get(path) or next((n for n in nodes if n.path() == path), None)
    fake.nodeBySessionId = lambda sid: next((n for n in nodes if id(n) == sid), None)
    fake.undos = type("Undos", (), {"disabler": staticmethod(disabler)})
    hip.name = hip.path
    fake.frame = lambda: 1.0

    def save(path):
        hip.fire("BeforeSave")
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

    def merge(source, brings=()):
        """Houdini puts the merged file's user data in place of the open scene's (measured in 22.0.508)."""
        hip.fire("BeforeMerge")
        state["obj"].data = {**state["obj"].data, **files.get(str(source), {})}
        nodes.extend(brings)
        hip.fire("AfterMerge")

    def new():
        hip.fire("BeforeClear")
        state["obj"] = Obj()
        hip.current = str(seat.root / "untitled.hip")
        hip.fire("AfterClear")

    seat.values["JOB"] = str(seat.root / "show")
    return type("Scene", (), dict(
        seat=seat, nodes=nodes, root=seat.root / "show", fake=fake, save=staticmethod(save),
        open=staticmethod(open_), copy=staticmethod(copy), new=staticmethod(new), merge=staticmethod(merge),
        obj=property(lambda self: state["obj"])))()


def decide(scene, text):
    """What handle_memory_decide does for a scene decision."""
    owner = lifecycle.ensure_current_memory()
    record = remember(owner, owner._memory_binding.hip_path, text)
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


# -- copied for another shot -----------------------------------------------------------------

SHOW = "/show/shots/"


@pytest.mark.parametrize("first, second", [
    ("sh010/sh010_v001.hip", "sh010/sh010_v002.hip"),
    ("sh010/sh010.hip", "sh010/sh010_v2.hiplc"),
    ("sh010/lgt.v009.hip", "sh010/LGT.v010.hip"),
    ("sh010/v001/lgt.hip", "sh010/v002/lgt.hip"),
    ("sh010/sh010_v001.hip", "sh010/backup/sh010_v001_bak3.hip"),
])
def test_a_version_is_the_same_shot(first, second):
    assert lifecycle.same_shot(SHOW + first, SHOW + second) and lifecycle.same_shot(SHOW + second, SHOW + first)


@pytest.mark.parametrize("first, second", [
    ("sh010/sh010_v001.hip", "sh020/sh020_v001.hip"),
    ("sh010/scene.hip", "sh020/scene.hip"),
    ("sh010.hip", "sh020.hip"),
    ("sh010_v001.hip", "sh020_v001.hip"),
    ("scene1.hip", "scene2.hip"),
    ("scene.hip", "scene_closeup.hip"),
])
def test_what_can_be_another_shot_is_not_called_the_same(first, second):
    assert not lifecycle.same_shot(SHOW + first, SHOW + second)


def part():
    copies, files = lifecycle.part_from_other_shots()
    return {m.content for m in copies}, [Path(f).name for f in files]


@pytest.fixture
def two_shots(scene):
    """sh010 with a decision, and its file copied to sh020 and opened there."""
    first, second = scene.root / "sh010" / "sh010_v001.hip", scene.root / "sh020" / "sh020_v001.hip"
    job = str(scene.root)
    open_ = scene.open

    def opened(path):
        open_(path)
        scene.seat.values["JOB"] = job
        lifecycle.ensure_current_memory(cause="load")
    scene.root.mkdir(parents=True, exist_ok=True)
    scene.save(first)
    decide(scene, "warm key")
    scene.save(first)
    scene.copy(first, second)
    type(scene).opened = staticmethod(opened)
    type(scene).first, type(scene).second = first, second
    return scene


def test_a_copy_for_another_shot_says_once_what_came_along(two_shots):
    two_shots.opened(two_shots.second)
    assert part() == ({"warm key"}, ["sh010_v001.hip"])
    assert part() == (set(), [])
    two_shots.opened(two_shots.second)
    assert part() == (set(), []) and reach() == {"warm key"}


def test_the_two_shots_part_ways(two_shots):
    two_shots.opened(two_shots.second)
    part()
    decide(two_shots, "cool fill")
    two_shots.opened(two_shots.first)
    assert part() == (set(), []) and reach() == {"warm key"}
    decide(two_shots, "no rim")
    two_shots.opened(two_shots.second)
    assert reach() == {"warm key", "cool fill"}


@pytest.mark.parametrize("how", ["saved", "copied"])
def test_a_new_version_is_not_asked_about(two_shots, how):
    second = two_shots.first.with_name("sh010_v002.hip")
    two_shots.opened(two_shots.first)
    two_shots.save(second) if how == "saved" else two_shots.copy(two_shots.first, second)
    two_shots.opened(second)
    assert part() == (set(), []) and reach() == {"warm key"}


def test_a_save_as_for_another_shot_is_asked_about_when_it_is_opened(two_shots):
    two_shots.opened(two_shots.first)
    third = two_shots.root / "sh030" / "sh030_v001.hip"
    two_shots.save(third)
    two_shots.opened(third)
    assert part() == ({"warm key"}, ["sh010_v001.hip"])


def test_a_copy_of_the_copy_brings_only_its_own(two_shots):
    two_shots.opened(two_shots.second)
    old = two_shots.obj.data[KEY]
    part()
    assert two_shots.obj.writes == 0                # opening a file never changes it
    decide(two_shots, "cool fill")
    two_shots.save(two_shots.second)
    assert two_shots.obj.data[KEY] != old and two_shots.obj.undoable == 0
    third = two_shots.root / "sh030" / "sh030_v001.hip"
    two_shots.copy(two_shots.second, third)
    two_shots.opened(third)
    assert part() == ({"warm key", "cool fill"}, ["sh020_v001.hip"])


def test_a_scene_that_began_untitled_is_not_a_copy(scene):
    scene.new()
    decide(scene, "warm key")
    scene.save(scene.root / "a.hip")
    scene.open(scene.root / "a.hip")
    assert part() == (set(), []) and reach() == {"warm key"}


def test_two_scenes_that_began_untitled_share_nothing(scene):
    scene.new()
    decide(scene, "warm key")
    scene.save(scene.root / "a.hip")
    scene.new()
    scene.save(scene.root / "b.hip")
    assert reach() == set()


@pytest.mark.parametrize("own", [True, False])
def test_a_merged_file_does_not_bring_its_id(scene, own):
    other, here = scene.root / "other.hip", scene.root / "here.hip"
    scene.save(other)
    decide(scene, "warm key")
    scene.save(other)
    scene.new()
    scene.save(here)
    if own:
        decide(scene, "cool fill")
    before = dict(scene.obj.data)
    scene.merge(other)
    assert scene.obj.data == before
    scene.save(here)
    assert reach() == ({"cool fill"} if own else set())


def test_what_was_decided_in_a_merged_scene_is_offered_and_not_taken_over(scene):
    from synapse.server.decided_nodes import KEY as MARK
    other, here = scene.root / "other.hip", scene.root / "here.hip"
    scene.save(other)
    owner = lifecycle.ensure_current_memory()
    owner.store.add(Memory(content="key at 5.5", memory_type=MemoryType.DECISION, hip_file=str(other), targets=[
        {"node": "/stage/key", "parm": "exposure", "value": 5.5}, {"node": "/stage/gone", "parm": "x", "value": 1}]))
    lifecycle.remember_scene(scene.fake, owner)
    scene.save(other)
    scene.new()
    scene.save(here)
    decide(scene, "cool fill")
    note = json.dumps({"session": 1, "names": ["/stage/key"]})
    mine, came = Decided("/stage/fill", {MARK: json.dumps({"session": 2, "names": ["/stage/fill"]})}), Decided("/stage/key1", {MARK: note})
    scene.nodes.append(mine)
    scene.merge(other, [came])
    assert reach() == {"cool fill"} and MARK in mine.data and MARK not in came.data
    offered, files = lifecycle.merged_decisions()
    assert [t["node"] for t in offered[0].targets] == ["/stage/key1"] and [Path(f).name for f in files] == ["other.hip"]
    assert reach() == {"cool fill"} and lifecycle.merged_decisions() == ([], [])
    lifecycle.take_in(offered)
    assert reach() == {"cool fill", "key at 5.5"} and MARK in came.data
    scene.open(other)
    with pytest.raises(RuntimeError, match="another scene"):
        lifecycle.take_in(offered)


# -- saved under another name while others listen ---------------------------------------------

@pytest.fixture
def counted(scene):
    """The open panel counts the decisions at AfterSave, and Houdini calls it before the memory's own hook."""
    def panel(event):
        if event == "AfterSave":
            lifecycle.ensure_current_memory()
    scene.seat.hip.callbacks.insert(0, panel)
    return scene


@pytest.mark.parametrize("order", ["decide", "decide, open", "decide, save", "decide, save, open"])
def test_a_save_as_keeps_the_decision_with_the_panel_open(counted, order):
    first, copy = counted.root / "v001.hip", counted.root / "other_name.hip"
    counted.save(first)
    for step in order.split(", "):
        decide(counted, "warm key") if step == "decide" else counted.save(first) if step == "save" else counted.open(first)
    counted.save(copy)
    assert reach() == {"warm key"}
    counted.open(copy)
    assert reach() == {"warm key"}


@pytest.mark.parametrize("start", ["untitled", "saved"])
def test_a_save_into_another_project_keeps_the_decision_with_the_panel_open(counted, start):
    if start == "untitled":
        counted.new()
    else:
        counted.save(counted.root / "v001.hip")
    decide(counted, "warm key")
    counted.seat.values["JOB"] = ""
    counted.save(counted.seat.root / "elsewhere" / "v001.hip")
    assert reach() == {"warm key"}


@pytest.mark.parametrize("then", ["open", "new"])
def test_a_save_that_failed_does_not_hand_its_decision_to_the_next_scene(scene, then):
    """Houdini says that a save begins, and nothing when it fails. Then the panel counts for the next scene."""
    def panel(event):
        if event in ("AfterSave", "AfterLoad", "AfterClear"):
            lifecycle.ensure_current_memory()
    scene.seat.hip.callbacks.insert(0, panel)
    first, other = scene.root / "v001.hip", scene.root / "other.hip"
    scene.save(other)
    scene.new()
    scene.save(first)
    decide(scene, "warm key")
    scene.seat.hip.fire("BeforeSave")
    scene.open(other) if then == "open" else scene.new()
    assert reach() == set()


def test_a_file_reopened_without_its_id_gets_the_same_one_at_its_next_save(scene):
    first, copy = scene.root / "v001.hip", scene.root / "copy.hip"
    scene.save(first)
    decide(scene, "warm key")
    value = scene.obj.data[KEY]
    scene.open(first)
    assert not scene.obj.data                       # opening changes nothing
    scene.save(first)
    assert scene.obj.data[KEY] == value and scene.obj.undoable == 0
    scene.copy(first, copy)
    scene.open(copy)
    assert reach() == {"warm key"}


def test_another_scene_saved_over_the_file_takes_no_id(scene):
    first = scene.root / "v001.hip"
    scene.save(first)
    decide(scene, "warm key")
    scene.new()
    scene.save(first)
    assert not scene.obj.data


def test_whether_the_file_knows_the_scene(scene):
    first = scene.root / "v001.hip"
    scene.save(first)
    decide(scene, "warm key")
    assert not lifecycle.id_is_in_file(scene.fake)
    scene.save(first)
    assert lifecycle.id_is_in_file(scene.fake)
    scene.open(first)
    assert lifecycle.id_is_in_file(scene.fake)


def test_a_file_opened_before_synapse_started_is_known_by_its_id(scene):
    scene.obj.data[KEY] = "a" * 32
    saved(scene.root / "v001.hip")
    scene.seat.hip.current = str(scene.root / "v001.hip")
    lifecycle.ensure_current_memory()
    assert lifecycle.id_is_in_file(scene.fake)
