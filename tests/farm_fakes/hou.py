"""Just enough of ``hou`` to run the farm's real worker without Houdini.

A scene is JSON: ``{"usd": path, "load": "all" | "none", "mask": [paths]}`` for an artist
scene (``"caches": {path: {"state", "says", "missing", "used", "loads"}}`` adds File Cache nodes and
what the smart cache says of them), ``{"nodes": ...}`` for a saved graph. Behaviour comes from ``control.json`` beside
the fake installation and every cook is written to ``cooks.log`` there.
"""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

HOME = Path(os.environ["FARM_FAKE_HOME"])
_LOP, _SOP, _nodes, _scene = object(), SimpleNamespace(name=lambda: "Sop"), {}, {}


class LoadWarning(Exception):
    pass


def control():
    path = HOME / "control.json"
    return json.loads(path.read_text()) if path.is_file() else {}


class Parm:
    def __init__(self, node, name):
        self.node, self.name = node, name

    def deleteAllKeyframes(self):
        pass

    def eval(self):
        return self.node.values.get(self.name)

    def set(self, value):
        self.node.values[self.name] = value


class Node:
    def __init__(self, path, kind):
        self._path, self.kind, self.values, self.item = path, kind, {}, None
        _nodes[path] = self
        if kind == "topnet":
            Node(path + "/localscheduler", "localscheduler")

    def path(self):
        return self._path

    def parm(self, name):
        return Parm(self, name)

    def isBypassed(self):
        return False

    def cookCount(self):
        return self.values.get("used", 0)

    def allSubChildren(self):
        return [n for p, n in list(_nodes.items()) if n is not self and p.startswith(self._path.rstrip("/") + "/")]

    def type(self):
        return SimpleNamespace(name=lambda: self.kind, category=lambda: _LOP if self.kind == "lop" else _SOP)

    def children(self):
        return [n for p, n in list(_nodes.items()) if p.rsplit("/", 1)[0] == self._path]

    def createNode(self, kind, name):
        return Node(self._path + "/" + name, kind)

    def errors(self):
        return ()

    def stage(self):
        from pxr import Usd
        load = Usd.Stage.LoadNone if _scene.get("load") == "none" else Usd.Stage.LoadAll
        if _scene.get("mask"):
            return Usd.Stage.OpenMasked(_scene["usd"], Usd.StagePopulationMask(_scene["mask"]), load)
        return Usd.Stage.Open(_scene["usd"], load)

    def render(self, frame_range):
        node(self.values["loppath"]).stage().Flatten().Export(self.values["lopoutput"])

    def setComment(self, text):
        pass

    def setInput(self, index, other):
        pass

    def setDisplayFlag(self, on):
        pass

    def layoutChildren(self):
        pass

    def cookWorkItems(self, block, tops_only):
        pass

    def generateStaticWorkItems(self, block):
        for other in _nodes.values():
            if other.kind == "usdrenderscene":
                other.item = SimpleNamespace(frame=float(other.values["rangex"]), name=other._path, state="workItemState.Undefined")

    def getPDGNode(self):
        return SimpleNamespace(workItems=[self.item])


def node(path):
    return _nodes.get(path) or (Node("/", "root") if path == "/" else None)


def _clear(**_):
    _nodes.clear()
    _scene.clear()
    for path in ("/obj", "/out", "/stage"):
        Node(path, "manager")


def _load(path, **_):
    _clear()
    saved = json.loads(Path(path).read_text())
    for at, (kind, values) in saved.get("nodes", {}).items():
        Node(at, kind).values = values
    if "usd" in saved:
        _scene.update(saved)
        Node("/stage/OUT", "lop")
    if saved.get("caches"):
        # The smart cache itself is tested on its own; here only its answer counts.
        sys.path.append(str(Path(__file__).resolve().parents[2] / "python"))
        from synapse.sims import cache_control
        cache_control.check = lambda path, hou_module: {
            "state": "up_to_date", "says": path + ": Up to date.", **saved["caches"][path]}
    for at, told in saved.get("caches", {}).items():
        Node(at, "filecache::2.0").values = {"loadfromdisk": told.get("loads", 1), "used": told.get("used", 1)}


def _save(path):
    Path(path).write_text(json.dumps({"nodes": {p: [n.kind, n.values] for p, n in _nodes.items()}}))


hipFile = SimpleNamespace(load=_load, save=_save, clear=_clear)
lopNodeTypeCategory = lambda: _LOP
isUIAvailable = lambda: False
applicationVersionString = lambda: "22.0.508"
licenseCategory = lambda: "fake"
putenv = lambda name, value: None
setFrame = lambda frame: None
_clear()
