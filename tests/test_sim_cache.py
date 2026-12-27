"""Caches by prompt: estimate, start with a yes, watch, stop, automatic or manual.

No Houdini. The fake nodes take their parameters (names, types, menus, tuple sizes)
from the 22.0.508 catalogue, so a name that build does not have fails here. Files are
real files under tmp_path. Not proven here: that the background cook works, or that it
reads the scene copy with the right $HIP (tests/assay_h22_sim_cache.py, in Houdini).
"""
import functools
import json
import os
import re
from pathlib import Path

import pytest

from synapse.sims import cache_control as C
from synapse.sims import cache_job as J

REPO = Path(__file__).resolve().parents[1]
PATH = "/obj/crate/fall_cache"


@functools.lru_cache(maxsize=None)
def _types(category):
    path = REPO / "rag" / "catalog" / "h22.0.508" / f"{category}.json"
    return json.loads(path.read_text(encoding="utf-8"))["types"]


class Named:
    def __init__(self, name, **kw):
        self._name = name
        self.__dict__.update(kw)

    def name(self):
        return self._name


def _items(*states):
    """One item for each frame. All of them sit in a batch, which is not listed itself."""
    batch = Named("batch")
    return [Named(f"w{i}", state=f"workItemState.{s}", batchParent=batch)
            for i, s in enumerate(states)]


class Parm:
    def __init__(self, node, name, value, menu=None, labels=None):
        self.node, self._name, self.value = node, name, value
        self.menu, self.labels, self.keys = menu, labels or menu, ()

    def eval(self):
        return self.value

    def evalAsString(self):
        return self.menu[self.value] if self.menu else self.node.text(self._name, None)

    def evalAsStringAtFrame(self, frame):
        return self.node.text(self._name, frame)

    def unexpandedString(self):
        return self.value

    def keyframes(self):
        return self.keys

    def menuItems(self):
        return tuple(self.menu or ())

    def menuLabels(self):
        return tuple(self.labels or ())

    def set(self, value):
        if self.menu:                   # as measured in 22.0.508
            by_token = isinstance(value, str) or all(t.isdigit() for t in self.menu)
            value = self.menu.index(str(value)) if by_token else value
            assert 0 <= value < len(self.menu)
        self.value = value
        self.node.hou.edits.append((self.node.path(), self._name, value))


class Tuple_:
    def __init__(self, node, name, values):
        self.node, self._name, self.values = node, name, list(values)
        self.driven = set()             # components that hold an expression

    def __iter__(self):
        return iter([Named(f"{self._name}{i + 1}",
                           deleteAllKeyframes=lambda i=i: self.driven.discard(i))
                     for i in range(len(self.values))])

    def eval(self):
        return tuple(self.values)

    def set(self, values):              # an expression stays in place, as in 22.0.508
        assert len(values) == len(self.values)
        self.values = [old if i in self.driven else new
                       for i, (old, new) in enumerate(zip(self.values, values))]
        self.node.hou.edits.append((self.node.path(), self._name, tuple(values)))


class Node:
    def __init__(self, hou, category, type_name, name, parent):
        self.hou, self.category, self.type_name = hou, category, type_name
        self._name, self._parent, self.kids, self.wires = name, parent, [], []
        self.parms, self.tuples, self.data = {}, {}, {}
        for spec in _types(category)[type_name]["parms"]:
            pname, size, default = spec["name"], spec["num_components"], spec.get("default")
            if size > 1:
                self.tuples[pname] = Tuple_(self, pname, default or [0] * size)
                continue
            value = default[0] if isinstance(default, list) and default else default
            if spec["type"] == "Menu":
                menu = spec.get("menu_tokens") or ["0", "1", "2"]
                labels = spec.get("menu_labels") or ["Automatic", "Read Files", "Write Files"]
                self.parms[pname] = Parm(self, pname, value or 0, menu, labels)
            else:
                self.parms[pname] = Parm(self, pname, value)
        hou.nodes[self.path()] = self

    def path(self):
        return f"{self._parent}/{self._name}" if isinstance(self._parent, str) \
            else f"{self._parent.path()}/{self._name}"

    def name(self):
        return self._name

    def type(self):
        return Named(self.type_name, category=lambda: Named(self.category))

    def parent(self):
        return self._parent

    def children(self):
        return list(self.kids)

    def inputs(self):
        return list(self.wires)

    def parm(self, name):
        return self.parms.get(name)

    def parmTuple(self, name):
        return self.tuples.get(name)

    def createNode(self, type_name, name=None):
        kid = Node(self.hou, "Top", type_name, name or type_name + "1", self)
        if type_name == "ropfetch":     # $FSTART and $FEND
            kid.tuples["range"].values, kid.tuples["range"].driven = [1.0, 240.0, 1.0], {0, 1}
        self.kids.append(kid)
        return kid

    def userData(self, key):
        return self.data.get(key)

    def setUserData(self, key, value):
        self.data[key] = value

    def parmTemplateGroup(self):
        return []

    def setParmTemplateGroup(self, group):
        for folder in group:
            for name, items, labels, default in folder:
                self.parms[name] = Parm(self, name, default, list(items), list(labels))

    # what the catalogue's default expressions come to
    def text(self, name, frame):
        p = self.parms

        def expand(raw):
            f = self.hou.now if frame is None else frame
            raw = self.hou.expand(raw).replace("$OS", self._name)
            return raw.replace("$F4", f"{int(f):04d}").replace("$F", str(int(f)))

        if name == "cachedir":
            tail = f"/v{p['version'].value}" if p["enableversion"].value else ""
            return f"{expand(p['basedir'].value)}/{expand(p['basename'].value)}{tail}"
        return expand(p[name].value) if isinstance(p[name].value, str) else str(p[name].value)

    # TOP side
    def dirtyAllWorkItems(self, remove_files):
        assert remove_files is False
        self.hou.items = []

    def cookWorkItems(self, block=True):
        assert block is False
        if self.hou.cook_error:
            raise RuntimeError(self.hou.cook_error)
        self.hou.cooks.append({"hip": self.parms["externalhip"].value,
                               "use": self.parms["useexternalhip"].value,
                               "sethip": self.parms["sethip"].value,
                               "range": self.tuples["range"].eval(),
                               "batchall": self.parms["batchall"].value,
                               "rop": self.parms["roppath"].value,
                               "frames": self.parms["framegeneration"].evalAsString(),
                               "process": self.parms["pdg_cooktype"].evalAsString(),
                               "mode": self.parms["pdg_cachemode"].labels[
                                   self.parms["pdg_cachemode"].value]})
        self.hou.items = _items("Cooking")

    def getPDGNode(self):
        if self.hou.deleted:
            raise type("ObjectWasDeleted", (Exception,), {})()
        return Named("n", workItems=self.hou.items)

    def getPDGGraphContext(self):
        return self.hou.context


class Network:
    """The geometry object the cache lives in."""

    def __init__(self, hou):
        self.hou = hou

    def path(self):
        return "/obj/crate"

    def node(self, name):
        return self.hou.nodes.get(f"/obj/crate/{name}")

    def createNode(self, type_name, name):
        return Node(self.hou, "Sop", type_name, name, self)


class Source:
    def __init__(self, points=1000):
        self.points, self.dirty, self.volumes = points, True, False

    def needsToCook(self):
        return self.dirty

    def geometry(self):
        assert not self.dirty, "an estimate must never cook"
        attrib = Named("P", size=lambda: 3, dataType=lambda: Named("Float"))
        return Named("g", intrinsicValue=lambda n: self.points if n == "pointcount" else 0,
                     containsPrimType=lambda t: self.volumes,
                     pointAttribs=lambda: [attrib], vertexAttribs=lambda: [],
                     primAttribs=lambda: [])


class HipFile:
    def __init__(self, hou, folder):
        self.hou, self.folder = hou, folder
        self.name, self.new, self.backup = f"{folder}/shot.hip", False, "returns"

    def isNewFile(self):
        return self.new

    def path(self):
        return self.name

    def setName(self, name):
        self.name = name

    def saveAsBackup(self):
        if self.backup == "nothing":
            return None
        os.makedirs(f"{self.folder}/backup", exist_ok=True)
        path = f"{self.folder}/backup/shot_bak1.hip"
        Path(path).write_text("copy")
        cache = self.hou.nodes[PATH]
        self.hou.copied = {n: cache.parms[n].value for n in ("basedir", "basename", "file")}
        if self.backup == "renames":
            self.name = path
        return path if self.backup == "returns" else None


class Hou:
    def __init__(self, folder):
        self.nodes, self.edits, self.cooks, self.items = {}, [], [], []
        self.deleted, self.cook_error, self.copied, self.now = False, "", None, 7
        self.folder = folder
        self.context = Named("c", cooking=True, cancelled=0)
        self.context.cancelCook = self._cancel
        self.slow_to_close = False
        self.hipFile = HipFile(self, folder)
        self.text = Named("t", expandString=self.expand)
        self.primType = Named("p", VDB="vdb", Volume="volume")

    def _cancel(self):
        self.context.cancelled += 1
        self.context.cooking = self.slow_to_close

    def frame(self):
        return float(self.now)

    def node(self, path):
        return self.nodes.get(path)

    def expand(self, raw):
        return (raw.replace("$HIPNAME", "shot").replace("$HIPFILE", self.hipFile.path())
                .replace("$HIP", self.folder))

    def MenuParmTemplate(self, name, label, items, menu_labels, default_value, help):
        return (name, items, menu_labels, default_value)

    def FolderParmTemplate(self, name, label, parm_templates):
        return parm_templates


@pytest.fixture()
def scene(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "_JOBS", {})
    monkeypatch.setattr(C, "_ASKED", {})
    hou = Hou(tmp_path.as_posix())
    cache = Node(hou, "Sop", "filecache::2.0", "fall_cache", Network(hou))
    cache.wires = [Source()]
    cache.tuples["f"].values = [1.0, 4.0, 1.0]
    return hou, cache


def _write(hou, version=1, frames=(1, 2, 3, 4), size=1000):
    folder = Path(hou.folder, "geo", "shot.fall_cache", f"v{version}")
    folder.mkdir(parents=True, exist_ok=True)
    for f in frames:
        (folder / f"shot.fall_cache_v{version}.{f:04d}.bgeo.sc").write_bytes(b"x" * size)
    return folder


def _finish(hou, state="CookedSuccess"):
    hou.items = _items("CookedSuccess", state)
    hou.context.cooking = False


# ------------------------------------------------------------------ ask first


def test_an_estimate_changes_nothing_and_cooks_nothing(scene):
    hou, _cache = scene
    out = C.estimate(PATH, hou_module=hou)
    assert out["state"] == "estimated" and out["mode"] == "manual"
    assert (out["frames"], out["first"], out["last"], out["version"]) == (4, 1, 4, 1)
    assert out["folder"] == "$HIP/geo/shot.fall_cache/v1"
    assert "bytes" not in out and "can't tell the size" in out["says"]
    assert hou.edits == [] and hou.cooks == [] and os.listdir(hou.folder) == []


def test_start_without_a_yes_returns_the_question(scene):
    hou, _cache = scene
    for confirmed in (False, "yes", 1, None):
        out = C.start(PATH, confirmed, hou_module=hou)
        assert out["state"] == "needs_yes" and out["says"].endswith("Start it?")
    for part in ("frames 1 to 4 (4 files)", "$HIP/geo/shot.fall_cache/v1", "size",
                 "No existing files are replaced"):
        assert part in out["says"]
    assert hou.edits == [] and hou.cooks == []


def test_a_yes_starts_one_background_batch_from_a_copy_of_the_scene(scene):
    hou, cache = scene
    C.start(PATH, hou_module=hou)
    out = C.start(PATH, True, hou_module=hou)
    assert out["ok"] and out["state"] == "running"
    copy = f"{hou.folder}/backup/shot_bak1.hip"
    assert hou.cooks == [{"hip": copy, "use": 1, "sethip": 1, "range": (1.0, 4.0, 1.0),
                          "batchall": 1, "rop": PATH, "mode": "Write Files",
                          "frames": "1", "process": "2"}]
    assert hou.copied["basedir"] == f"{hou.folder}/geo"         # pinned in the copy
    assert cache.parms["basedir"].value == "$HIP/geo"           # and put back
    assert hou.hipFile.path() == f"{hou.folder}/shot.hip"
    assert C.start(PATH, True, hou_module=hou)["state"] == "running" and len(hou.cooks) == 1


# ------------------------------------------------------------------ never over old files


def test_a_used_version_is_never_written_into(scene):
    hou, cache = scene
    old = _write(hou, 1, size=2000)
    _write(hou, 3)
    out = C.start(PATH, hou_module=hou)
    assert out["version"] == 4 and out["overwrites"] == 0 and out["bytes"] == 8000
    assert cache.parms["version"].value == 1                    # asking does not bump it
    C.start(PATH, True, hou_module=hou)
    assert cache.parms["version"].value == 4 and len(os.listdir(old)) == 4


@pytest.mark.parametrize("explicit", [True, False])
def test_replacing_files_needs_a_yes_to_that_question(scene, explicit):
    hou, cache = scene
    if explicit:
        cache.parms["filemethod"].value = 1
        cache.parms["file"].value = "$HIP/geo/shot.fall_cache/crate.$F4.bgeo.sc"
        name = "crate.{:04d}.bgeo.sc"
    else:
        cache.parms["enableversion"].value = 0
        name = "shot.fall_cache.{:04d}.bgeo.sc"
    folder = Path(hou.folder, "geo", "shot.fall_cache")
    folder.mkdir(parents=True)
    (folder / name.format(1)).write_text("old")
    # A yes with no question on screen does not count.
    out = C.start(PATH, True, hou_module=hou)
    assert out["state"] == "needs_yes" and "can replace 1 cache file already" in out["says"]
    # One more old file since the question: asked again.
    (folder / name.format(2)).write_text("old")
    out = C.start(PATH, True, hou_module=hou)
    assert out["state"] == "needs_yes" and out["overwrites"] == 2 and hou.cooks == []
    assert C.start(PATH, True, hou_module=hou)["state"] == "running"
    assert C.status(PATH)["frames_written"] == 0                # old files are not progress
    (folder / name.format(1)).write_text("new frame")
    assert C.status(PATH)["frames_written"] == 1


def test_a_changed_frame_range_is_asked_again(scene):
    hou, cache = scene
    C.start(PATH, hou_module=hou)
    cache.tuples["f"].values = [1.0, 400.0, 1.0]
    out = C.start(PATH, True, hou_module=hou)
    assert out["state"] == "needs_yes" and out["frames"] == 400 and hou.cooks == []


def test_files_that_appear_while_starting_stop_it(scene, monkeypatch):
    hou, cache = scene
    real = hou.hipFile.saveAsBackup
    monkeypatch.setattr(hou.hipFile, "saveAsBackup", lambda: (_write(hou, 1), real())[1])
    out = C.start(PATH, True, hou_module=hou)
    assert out["state"] == "refused" and "New files appeared" in out["says"]
    assert hou.cooks == [] and os.listdir(f"{hou.folder}/backup") == []


# ------------------------------------------------------------------ automatic or manual


def test_every_node_is_manual_until_set(scene):
    hou, cache = scene
    cache.wires[0].dirty = False
    assert C.run_automatic(PATH, hou_module=hou)["state"] == "needs_yes" and hou.cooks == []
    out = C.set_mode(PATH, "auto", hou_module=hou)
    assert out["state"] == "auto" and "Nothing has started" in out["says"] and hou.cooks == []
    assert C.start(PATH, hou_module=hou)["state"] == "needs_yes"    # start always asks
    assert C.run_automatic(PATH, hou_module=hou)["state"] == "running" and len(hou.cooks) == 1
    assert "keeps going" in C.set_mode(PATH, "manual", hou_module=hou)["says"]
    C.stop(PATH)
    assert C.run_automatic(PATH, hou_module=hou)["state"] == "needs_yes" and len(hou.cooks) == 1


def test_the_setting_is_a_step_of_the_request_that_asked(scene, monkeypatch):
    from contextlib import nullcontext
    from synapse.core import undo_record
    hou, labels = scene[0], []
    monkeypatch.setattr(C.J, "undo_group", lambda _hou, label: labels.append(label) or nullcontext())
    undo_record.forget()
    request = undo_record.begin("make this cache automatic")
    C.set_mode(PATH, "auto", hou_module=hou)                # a button, or an outside program
    with undo_record.panel_call():
        C.set_mode(PATH, "manual", hou_module=hou)
    undo_record.forget()
    assert labels == ["SYNAPSE: set cache to auto", "SYNAPSE: set cache to manual (request %s, step 1)" % request.id]


def test_automatic_asks_when_size_is_unknown_large_or_files_would_go(scene):
    hou, cache = scene
    C.set_mode(PATH, "auto", hou_module=hou)
    source = cache.wires[0]
    assert C.run_automatic(PATH, hou_module=hou)["state"] == "needs_yes"        # not cooked
    source.dirty, source.volumes = False, True
    assert C.run_automatic(PATH, hou_module=hou)["state"] == "needs_yes"        # volumes
    source.volumes, source.points = False, 10 ** 9
    monkey = J.shutil.disk_usage
    J.shutil.disk_usage = lambda p: Named("u", free=10 ** 15)
    try:
        assert C.run_automatic(PATH, hou_module=hou)["state"] == "needs_yes"    # large
    finally:
        J.shutil.disk_usage = monkey
    source.points = 1000
    cache.parms["enableversion"].value = 0
    folder = Path(hou.folder, "geo", "shot.fall_cache")
    folder.mkdir(parents=True)
    (folder / "shot.fall_cache.0001.bgeo.sc").write_text("old")
    assert C.run_automatic(PATH, hou_module=hou)["state"] == "needs_yes"        # overwrite
    assert hou.cooks == []


def test_an_odd_mode_value_is_manual_and_a_bad_mode_is_refused(scene):
    hou, cache = scene
    assert C.set_mode(PATH, "always", hou_module=hou)["state"] == "refused"
    assert C.set_mode(PATH, "manual", hou_module=hou)["ok"] and hou.edits == []
    cache.parms[C.MODE_PARM] = Parm(cache, C.MODE_PARM, 0, ["AUTO"])
    assert C.estimate(PATH, hou_module=hou)["mode"] == "manual"


# ------------------------------------------------------------------ watch and stop


def test_status_follows_the_job_to_the_end(scene):
    hou, _cache = scene
    assert C.status()["state"] == "none" and C.status(PATH)["state"] == "none"
    C.start(PATH, True, hou_module=hou)
    _write(hou, 1, frames=(1, 2))
    out = C.status(PATH)
    assert out["state"] == "running" and "2 of 4 frames" in out["says"]
    _write(hou, 1)
    _finish(hou)
    out = C.status()
    assert out["state"] == "idle" and out["jobs"][0]["state"] == "complete"
    assert os.listdir(f"{hou.folder}/backup") == []             # our copy is gone
    assert not hou.nodes["/obj/crate/fall_cache_synapse_cache/write_cache"].parms[
        "useexternalhip"].value


@pytest.mark.parametrize("how,state,words", [
    ("CookedFail", "failed", "reported an error"),
    ("CookedCancel", "stopped", "Stopped"),
    ("CookedSuccess", "failed", "frames are missing"),
    ("deleted", "lost", "deleted"),
    ("idle", "failed", "no longer running")])
def test_a_job_that_goes_wrong_says_so(scene, monkeypatch, how, state, words):
    hou, _cache = scene
    C.start(PATH, True, hou_module=hou)
    _write(hou, 1, frames=(1,))
    if how == "deleted":
        hou.deleted = True
    elif how == "idle":
        hou.items, hou.context.cooking = [], False
        assert C.status(PATH)["state"] == "running"             # still inside the grace time
        monkeypatch.setattr(C._JOBS[PATH], "_t0", -10 ** 9)
    else:
        _finish(hou, how)
    out = C.status(PATH)
    assert out["state"] == state and words in out["says"] and "1 of 4 frames" in out["says"]


def test_stop_cancels_and_keeps_what_was_written(scene):
    hou, _cache = scene
    assert C.stop(PATH)["state"] == "none"
    C.start(PATH, True, hou_module=hou)
    _write(hou, 1, frames=(1, 2, 3))
    out = C.stop(PATH)
    assert out["state"] == "stopped" and "3 of 4 frames were written" in out["says"]
    assert hou.context.cancelled == 1
    assert "already ended" in C.stop(PATH)["says"] and hou.context.cancelled == 1


@pytest.mark.parametrize("how,state", [("CookedSuccess", "complete"), ("CookedFail", "failed")])
def test_a_job_is_not_over_until_the_cook_has_closed(scene, monkeypatch, how, state):
    """Items report done before Houdini's cook does. A new wedge and a delete in between can hang it."""
    hou, _cache = scene
    C.start(PATH, True, hou_module=hou)
    _write(hou, 1)
    _finish(hou, how)
    hou.context.cooking = True
    assert C.status(PATH)["state"] == "running"
    assert len(os.listdir(f"{hou.folder}/backup")) == 1
    hou.context.cooking = False
    assert C.status(PATH)["state"] == state
    assert os.listdir(f"{hou.folder}/backup") == []


def test_a_cook_that_never_closes_does_not_hold_the_job_for_good(scene, monkeypatch):
    hou, _cache = scene
    C.start(PATH, True, hou_module=hou)
    _write(hou, 1)
    _finish(hou)
    hou.context.cooking = True
    assert C.status(PATH)["state"] == "running"
    monkeypatch.setattr(C._JOBS[PATH], "_settling", -10 ** 9)
    assert C.status(PATH)["state"] == "complete"


def test_a_stop_says_stopping_until_the_cook_has_closed(scene):
    hou, _cache = scene
    hou.slow_to_close = True
    C.start(PATH, True, hou_module=hou)
    _write(hou, 1, frames=(1,))
    out = C.stop(PATH)
    assert out["ok"] and out["state"] == "running" and out["says"].startswith("Stopping")
    assert C.stop(PATH)["says"].startswith("Stopping") and hou.context.cancelled == 1
    assert C.start(PATH, True, hou_module=hou)["says"].startswith("Stopping") and len(hou.cooks) == 1
    hou.context.cooking = False
    assert C.status(PATH)["state"] == "stopped"


def test_a_stop_that_fails_is_not_reported_as_stopped(scene, monkeypatch):
    hou, _cache = scene
    C.start(PATH, True, hou_module=hou)
    monkeypatch.setattr(hou.context, "cancelCook", lambda: 1 / 0)
    out = C.stop(PATH)
    assert not out["ok"] and out["state"] == "running" and "couldn't stop" in out["says"]


# ------------------------------------------------------------------ what it will not do


def test_refusals_say_why_and_touch_nothing(scene, monkeypatch):
    hou, cache = scene

    def refused(words):
        out = C.start(PATH, True, hou_module=hou)
        assert out["state"] == "refused" and words in out["says"], out
        assert hou.cooks == []

    cache.tuples["f"].values = [1.0, 4.0, 0.5]
    refused("in-between frames")
    cache.tuples["f"].values = [4.0, 1.0, 1.0]
    refused("empty")
    cache.tuples["f"].values = [1.0, 4.0, 1.0]
    wires, cache.wires = cache.wires, []
    refused("nothing wired")
    cache.wires = wires
    hou.hipFile.new = True
    refused("Save the scene once")
    hou.hipFile.new = False
    cache.parms["filemethod"].value = 1
    cache.parms["file"].value = "$HIP/one.bgeo.sc"
    refused("Add $F")
    cache.parms["filemethod"].value = 0
    _write(hou, 1)
    monkeypatch.setattr(J.shutil, "disk_usage", lambda p: Named("u", free=10))
    refused("Not enough disk space")
    monkeypatch.undo()
    cache.type_name = "filecache"
    refused("I can only cache File Cache SOPs")
    assert C.start("/obj/nope", True, hou_module=hou)["says"] == "I can't find a node at /obj/nope."


def test_an_unreadable_folder_is_not_taken_for_an_empty_one(scene, monkeypatch):
    hou, _cache = scene

    def denied(path):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(J.os, "listdir", denied)
    assert "can't read the cache folder" in C.start(PATH, True, hou_module=hou)["says"]


@pytest.mark.parametrize("backup", ["nothing", "renames", "cook"])
def test_a_failed_start_puts_the_version_back(scene, backup):
    hou, cache = scene
    _write(hou, 1)
    if backup == "cook":
        hou.cook_error = "no scheduler"
    else:
        hou.hipFile.backup = backup
    out = C.start(PATH, True, hou_module=hou)
    assert out["state"] == "refused" and cache.parms["version"].value == 1
    assert hou.hipFile.path() == f"{hou.folder}/shot.hip"
    assert hou.cooks == [] and C.status(PATH)["state"] == "none"


def test_a_backup_that_returns_nothing_is_still_found(scene):
    hou, _cache = scene
    hou.hipFile.backup = "silent"
    assert C.start(PATH, True, hou_module=hou)["state"] == "running"
    assert hou.cooks[0]["hip"].endswith("shot_bak1.hip")


def test_a_single_frame_uses_the_current_frame(scene):
    hou, cache = scene
    cache.parms["trange"].value = 0
    assert "writes frame 7 to" in C.start(PATH, hou_module=hou)["says"]


# ------------------------------------------------------------------ the model's tool


def test_the_tool_has_no_yes_and_no_mode():
    from synapse.mcp._tool_registry import TOOL_DEFS
    _n, command, build, _desc, schema, read_only, *_ = next(
        t for t in TOOL_DEFS if t[0] == "synapse_sim_cache")
    assert command == "sim_cache" and not read_only
    assert set(schema["properties"]) == {"node", "action"}
    assert tuple(schema["properties"]["action"]["enum"]) == C.TOOL_ACTIONS
    assert build({"node": PATH, "action": "run", "confirmed": True, "mode": "auto"}) == \
        {"node": PATH, "action": "run"}


def test_the_tool_cannot_start_a_manual_cache_and_hides_outside_folders(scene):
    hou, cache = scene
    cache.parms["basedir"].value = "/elsewhere/caches"
    out = C.for_tool(PATH, "run", hou_module=hou)
    assert out["state"] == "needs_yes" and "/elsewhere" not in json.dumps(out)
    assert "/elsewhere/caches" in C.start(PATH, hou_module=hou)["says"]     # the artist sees it
    assert hou.cooks == []


def test_large_models_get_the_tool_and_the_small_roster_does_not(monkeypatch):
    from synapse.panel import worker_policy as wp
    from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
    for name in ("SYNAPSE_WORKER_TOOL_ALLOWLIST", "SYNAPSE_WORKER_TOOL_MODE"):
        monkeypatch.delenv(name, raising=False)
    full = get_anthropic_tools_for_worker()
    assert "synapse_sim_cache" in {t["name"] for t in full}
    assert "synapse_sim_cache" not in wp.COMPACT_WORKER_TOOLS
    for mode in ("strict", "demo", "proposal"):
        assert not wp.is_tool_allowed_for_worker("synapse_sim_cache", profile=mode)[0]


@pytest.mark.parametrize("tool_input", [
    {"node": PATH, "parm": "synapse_cache_mode", "value": "auto"},
    {"node": PATH, "parm": "fall_cache/Synapse Cache Mode", "value": 1},
    {"node": PATH, "parms": {"synapse_cache_mode": "auto"}}])
def test_a_model_cannot_set_a_cache_to_automatic(tool_input):
    from synapse.panel import worker_policy as wp
    allowed, reason = wp.is_tool_allowed_for_worker("houdini_set_parm", tool_input=tool_input)
    assert not allowed and reason == wp.CACHE_MODE_REFUSAL
    assert wp.CACHE_MODE_PARM == C.MODE_PARM


def test_the_handler_runs_on_the_main_thread_and_refuses_in_words(scene, monkeypatch):
    from synapse.core.errors import SynapseUserError
    from synapse.server import handlers_sim_cache as H
    from synapse.server import main_thread
    hou, _cache = scene
    calls = []
    monkeypatch.setattr(H, "hou", hou)
    monkeypatch.setattr(H, "HOU_AVAILABLE", True)
    monkeypatch.setattr(main_thread, "run_on_main",
                        lambda fn, timeout=None, label=None: (calls.append(label), fn())[1])
    handler = H.SimCacheHandlerMixin()
    out = handler._handle_sim_cache({"node": PATH, "action": "run"})
    assert out["state"] == "needs_yes" and calls == ["sim_cache:run"]
    with pytest.raises(SynapseUserError, match="can't find a node"):
        handler._handle_sim_cache({"node": "/obj/nope", "action": "estimate"})
    with pytest.raises(SynapseUserError, match="action must be one of"):
        handler._handle_sim_cache({"node": PATH, "action": "delete"})


def test_every_houdini_name_used_is_in_the_508_symbol_table():
    table = json.loads((REPO / "python/synapse/cognitive/tools/data/h22.0.508_symbol_table.json")
                       .read_text(encoding="utf-8"))["symbols"]
    known = {s.rsplit(".", 1)[-1] for s in table}
    source = "".join((REPO / "python/synapse/sims" / f).read_text(encoding="utf-8")
                     for f in ("cache_job.py", "cache_control.py"))
    called = set(re.findall(r"\.([a-z]+[A-Z]\w*)\(", source))
    assert called and called <= known, sorted(called - known)


def test_artist_text_is_plain():
    source = (REPO / "python/synapse/sims/cache_control.py").read_text(encoding="utf-8")
    assert "\u2014" not in source and "\u2013" not in source


def test_a_cache_that_ended_is_news_until_somebody_is_told(scene):
    hou, _cache = scene
    assert not C.news() and C.writing() == ()
    C.start(PATH, True, hou_module=hou)
    C.status(PATH)
    assert C.news() and C.writing() == (PATH,)
    _write(hou, 1)
    _finish(hou, "CookedSuccess")
    assert C.writing() == () and C.news()                      # looking is not telling
    C.status()
    assert not C.news()


# ------------------------------------------------------------------ smart cache: pre-cook, check


@pytest.fixture()
def smart(scene, monkeypatch):
    """The fingerprint itself is tested in test_smart_cache.py; here it is a switch."""
    from synapse.sims import smart_cache as S
    hou, cache = scene
    upstream = {"value": 1, "blind": []}
    # Shaped like the real one: schema, tuples (as _keys returns them), and normal() applied.
    monkeypatch.setattr(S, "fingerprint", lambda node, hou, frames=None: S.normal({
        "schema": S.FINGERPRINT_SCHEMA,
        "nodes": {"0": {"path": "/obj/crate/src", "type": "Sop/x",
                        "parms": {"v": upstream["value"],
                                  "k": {"keys": [(1.0, 'ch("../x")|1.0|[0.0, None]')]}}}},
        "blind": list(upstream["blind"]), "own": {"f": (1.0, 10.0, 1.0)}, "houdini": "22.0.508",
        "cut_off": False}))
    monkeypatch.setattr(S, "log_path", lambda hou: None)
    cache.tuples["f"].values = [1.0, 10.0, 1.0]
    return hou, cache, upstream


def _precook_done(hou, frames=(1, 2, 3)):
    _write(hou, 1, frames, size=500)
    _finish(hou)
    return C.status(PATH, hou_module=hou)


def test_a_precook_asks_first_and_then_writes_only_its_frames(smart):
    hou, cache, _up = smart
    out = C.precook(PATH, hou_module=hou)
    assert out["state"] == "needs_yes" and "frames 1 to 3" in out["says"] and hou.cooks == []
    out = C.precook(PATH, confirmed=True, hou_module=hou)
    assert out["state"] == "running" and hou.cooks[-1]["range"] == (1.0, 3.0, 1.0)
    out = _precook_done(hou)
    assert out["state"] == "complete" and "Measured: 3 frames" in out["says"]
    assert "Forecast for all 10 frames" in out["says"]
    rec = json.loads(cache.data["synapse_cache_records"])[-1]
    assert rec["kind"] == "precook" and rec["ended"] == "complete"
    assert len(rec["actual"]["frames"]) == 3 and rec["actual"]["peak_memory"] is None


def test_a_cache_after_an_unchanged_precook_keeps_its_frames_and_writes_the_rest(smart):
    hou, _cache, _up = smart
    C.precook(PATH, hou_module=hou)
    C.precook(PATH, confirmed=True, hou_module=hou)
    _precook_done(hou)
    out = C.start(PATH, hou_module=hou)
    assert out["state"] == "needs_yes" and out["version"] == 1 and out["first"] == 4
    assert "3 frames the pre-cook already wrote" in out["says"] and "cooks those 3" in out["says"]
    assert "Measured" in out["says"]
    out = C.start(PATH, confirmed=True, hou_module=hou)
    assert out["state"] == "running", out["says"]
    assert hou.cooks[-1]["range"] == (4.0, 10.0, 1.0)


def test_a_change_upstream_after_the_precook_writes_a_new_version(smart):
    hou, _cache, up = smart
    C.precook(PATH, hou_module=hou)
    C.precook(PATH, confirmed=True, hou_module=hou)
    _precook_done(hou)
    up["value"] = 2
    out = C.start(PATH, hou_module=hou)
    assert out["version"] == 2 and out["first"] == 1
    assert os.path.isdir(Path(hou.folder, "geo", "shot.fall_cache", "v1"))      # never deleted


def test_a_short_range_is_not_precooked(smart):
    hou, cache, _up = smart
    cache.tuples["f"].values = [1.0, 3.0, 1.0]
    assert C.precook(PATH, hou_module=hou)["state"] == "refused"


def test_a_cache_from_an_earlier_session_is_still_checked(smart):
    hou, cache, up = smart
    C.start(PATH, hou_module=hou)
    C.start(PATH, confirmed=True, hou_module=hou)
    _write(hou, 1, range(1, 11))
    _finish(hou)
    C.status(PATH, hou_module=hou)
    C._JOBS.clear()                                     # a new session knows only what the node holds
    assert C.status(PATH, hou_module=hou)["state"] == "none"
    assert "Up to date" in C.check_each((PATH,), hou_module=hou)["says"]
    for frame in (5, 6):
        next(Path(hou.folder).rglob(f"*.{frame:04d}.*")).rename(Path(hou.folder) / f"away{frame}")
    said = C.check_each((PATH,), hou_module=hou)["says"]
    assert "2 of 10 frames are not on disk any more" in said and "ended early" not in said
    for frame in (5, 6):
        _write(hou, 1, [frame])
    up["value"] = 2
    assert "Out of date" in C.check_each((PATH,), hou_module=hou)["says"]
    cache.setUserData(C.S.USER_DATA_KEY, "")            # written by hand, or the record is gone
    assert "can't tell" in C.check_each((PATH,), hou_module=hou)["says"]


def test_check_says_up_to_date_out_of_date_or_cant_tell(smart):
    hou, cache, up = smart
    assert C.check(PATH, hou_module=hou)["state"] == "not_cached"
    C.start(PATH, hou_module=hou)
    C.start(PATH, confirmed=True, hou_module=hou)
    _write(hou, 1, range(1, 11))
    _finish(hou)
    assert C.status(PATH, hou_module=hou)["state"] == "complete"
    assert C.check(PATH, hou_module=hou)["state"] == "up_to_date"
    up["blind"] = [{"path": "/obj/crate/w", "why": "its snippet code reads data from outside"}]
    out = C.check(PATH, hou_module=hou)
    assert out["state"] == "cant_tell" and "/obj/crate/w" in out["says"]
    up["value"] = 5
    out = C.check(PATH, hou_module=hou)
    assert out["state"] == "out_of_date" and "/obj/crate/src v 1 → 5" in out["says"]


def test_a_running_cache_reports_measured_frames_and_warns_before_a_limit(smart):
    hou, cache, _up = smart
    C.set_time_limit(PATH, 0.001, hou_module=hou)
    C.start(PATH, hou_module=hou)
    C.start(PATH, confirmed=True, hou_module=hou)
    _write(hou, 1, (1, 2), size=500)
    out = C.status(PATH, hou_module=hou)
    assert out["state"] == "running" and "Measured: 2 frames" in out["says"]
    assert out["forecast"]["label"] == "forecast"
    assert "time limit" in " ".join(out["warnings"]) and "Say stop" in out["says"]


def test_go_live_and_back_is_one_undoable_switch(smart):
    hou, cache, _up = smart
    assert C.go_live(PATH, True, hou_module=hou)["state"] == "live"
    assert cache.parms["loadfromdisk"].value == 0
    assert C.go_live(PATH, False, hou_module=hou)["state"] == "cached"
    assert cache.parms["loadfromdisk"].value == 1


def test_after_an_input_change_the_old_average_size_is_not_trusted(smart, monkeypatch):
    hou, cache, upstream = smart
    C.start(PATH, hou_module=hou)
    C.start(PATH, True, hou_module=hou)
    _write(hou, 1, range(1, 11), size=500)
    _finish(hou)
    C.status(PATH)
    assert "the last cache" in C.estimate(PATH, hou_module=hou)["says"]
    upstream["value"] = 2                                     # e.g. a new grain size upstream
    monkeypatch.setattr(C.J, "_geometry_bytes", lambda src, hou: 5000)
    out = C.estimate(PATH, hou_module=hou)
    assert "inputs changed" in out["says"] and out["bytes"] == int(5000 * C.J.SIZE_SAFETY * 10)


def test_a_finished_cache_says_when_the_scene_moved_on(smart):
    hou, cache, upstream = smart
    C.start(PATH, hou_module=hou)
    C.start(PATH, True, hou_module=hou)
    _write(hou, 1, range(1, 11), size=500)
    _finish(hou)
    assert "Load from Disk" in C.status(PATH)["says"]
    upstream["value"] = 2                                     # friction 30 -> 45 upstream
    out = C.status(PATH)
    assert out["check"] == "out_of_date" and "no longer matches" in out["says"]
    assert "/obj/crate/src" in out["says"]


def test_a_finished_cache_that_cant_tell_doesnt_say_it_no_longer_matches(smart):
    """PC run 3: "it no longer matches the scene. Can't tell whether it is up to date"."""
    hou, cache, up = smart
    C.start(PATH, hou_module=hou)
    C.start(PATH, True, hou_module=hou)
    _write(hou, 1, range(1, 11), size=500)
    _finish(hou)
    up["blind"] = [{"path": "/obj/crate/w", "why": "its snippet code reads data from outside"}]
    out = C.status(PATH)
    assert out["check"] == "cant_tell" and "no longer matches" not in out["says"], out["says"]
    assert "Can't tell" in out["says"] and "/obj/crate/w" in out["says"]


def test_a_stopped_cache_never_feeds_the_next_estimate(smart, monkeypatch):
    hou, cache, upstream = smart
    C.start(PATH, hou_module=hou)
    C.start(PATH, True, hou_module=hou)
    _write(hou, 1, range(1, 4), size=500)
    C.stop(PATH)
    C.status(PATH)
    monkeypatch.setattr(C.J, "_geometry_bytes", lambda src, hou: 5000)
    out = C.estimate(PATH, hou_module=hou)
    assert "the last cache" not in out["says"].split("not the last cache")[0], out["says"]
    assert out["bytes"] == int(5000 * C.J.SIZE_SAFETY * 10)


def test_a_cache_left_behind_by_a_save_under_a_new_name_is_found(smart):
    hou, cache, upstream = smart
    C.start(PATH, hou_module=hou)
    C.start(PATH, True, hou_module=hou)
    _write(hou, 1, range(1, 11), size=500)
    _finish(hou)
    C.status(PATH)
    cache.parms["basename"].value = "renamed_scene.fall_cache"   # $HIPNAME after Save As
    out = C.check(PATH, hou_module=hou)
    assert out["state"] == "moved" and "shot.fall_cache" in out["says"], out["says"]
    assert "Nothing was changed" in out["says"]


def test_after_save_as_the_moved_cache_names_hipname_and_the_new_path(smart, monkeypatch):
    """PC run 3: the reply said only "The cache path changed since"."""
    hou, cache, upstream = smart
    cache.parms["basename"].value = "$HIPNAME.fall_cache"
    C.start(PATH, hou_module=hou)
    C.start(PATH, True, hou_module=hou)
    _write(hou, 1, range(1, 11), size=500)
    _finish(hou)
    C.status(PATH)
    old = type(hou).expand
    monkeypatch.setattr(type(hou), "expand",
                        lambda self, raw: old(self, raw.replace("$HIPNAME", "renamed_scene")))
    out = C.check(PATH, hou_module=hou)
    assert out["state"] == "moved", out["says"]
    assert "$HIPNAME" in out["says"] and "renamed_scene.fall_cache" in out["says"], out["says"]


def test_a_precook_that_cannot_read_upstream_says_so_and_is_never_reused(smart, monkeypatch):
    """Found on 22.0.508: the read failed, the pre-cook logged it and carried on in silence."""
    hou, cache, _up = smart
    from synapse.sims import smart_cache as S

    def boom(*a, **k):
        raise TypeError("Object of type Ramp is not JSON serializable")
    real = S.fingerprint
    monkeypatch.setattr(S, "fingerprint", boom)
    C.precook(PATH, hou_module=hou)
    out = C.precook(PATH, confirmed=True, hou_module=hou)
    assert out["state"] == "running" and out["upstream_read"] is False
    assert "could not read the nodes above it" in out["says"] and "TypeError" in out["says"]
    _precook_done(hou)
    rec = json.loads(cache.data["synapse_cache_records"])[-1]
    assert rec["kind"] == "precook" and "TypeError" in rec["fingerprint"]["unread"]
    monkeypatch.setattr(S, "fingerprint", real)
    q = C.start(PATH, hou_module=hou)
    assert q.get("first") != 4                   # the pre-cook's frames are not trusted
    assert C.check(PATH, hou_module=hou)["state"] != "up_to_date"
