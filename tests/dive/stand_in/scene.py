"""A scene a test builds in a few lines, the ``hou`` that looks at it, and the guards."""
from __future__ import annotations

import contextlib
import inspect
import itertools
import re
import sys
import os
import textwrap
import types

from . import _strict as S
from . import catalog, lops, parms, sops
from . import node as N
from .geometry import (Attrib, AttribDataId, Geo, Geometry, Point, PointGroup, Prim, PrimGroup, Vertex)
from .world import World

CookError = sops.CookError
_UNSET = object()
_COOKS = re.compile(r"\bnpoints\(|\bhou\.pwd\(|\bhou\.node\(|\.geometry\(")    # what an expression cooks by asking


class ReadOnlyViolation(AssertionError):
    """Something changed the scene, or cooked without a yes, while only reading was allowed."""


@S.hou_class("hou.LopNetwork")
class LopNetwork(N.OpNodeBase):
    def displayNode(self):
        return next((c for c in self.children() if c._display), None)


_LOP_NETWORK_FLAGS = ("isDisplayFlagSet",)


def _node_class(category, type_name):
    if type_name == "lopnet" or (category == "Manager" and type_name == "stage"):
        return LopNetwork
    return {"Sop": sops.SopNode, "Lop": lops.LopNode, "Object": N.ObjNode,
            "Vop": N.VopNode}.get(category, N.OpNode)


class Scene:
    def __init__(self, world: World = World()):
        self.world = world
        self.frame = 1.0
        self.hip_path = "/proj/shot/scene.hip"
        self.environment = {}
        self.disk = {}           # path -> Geo, what file and filecache nodes read
        self.disk_usd = {}       # path -> Sdf.Layer, what sublayer reads
        self.search_path = {}    # name -> full path, what hou.findFile finds
        self.cooks = []          # path of every node cooked, in order
        self.syncs = []          # path of every delayed asset loaded
        self.violations = []
        self._guard = None       # None, or True when cooking is allowed while read-only
        self._building = 0
        self._undo_enabled = True
        self._undo_log = []
        self._unsaved = False
        self._ids = itertools.count(1)
        self._session_ids = {}
        self._cooking = set()
        self._net_stages = {}
        self.update_mode = S.updateMode.AutoUpdate
        self._lines, self._line_layers = {}, {}
        self.new_file, self.hip_events = False, []
        self.takes = [Take("Main", None, (), self)]
        self.current_take = self.takes[0]
        self.hou = FakeHou(self)
        self.root = self._make(None, "", "Director", "root", N.OpNode)
        self.root.__dict__["_child_category"] = "Manager"
        for name, child in (("obj", "Object"), ("stage", "Lop"), ("mat", "Vop"), ("out", "Driver")):
            top = self._make(self.root, name, "Manager", name, _node_class("Manager", name))
            top.__dict__["_child_category"] = child
        self.obj = self.root.node("obj")
        self.stage = self.root.node("stage")

    # -- building ---------------------------------------------------------------------------------
    def _make(self, parent, name, category, type_name, cls):
        cls = lops.ExportNode if cls is lops.LopNode and type_name.endswith("_rop") else cls
        node = cls(self, parent, name, category, type_name)
        self._session_ids[id(node)] = next(self._ids)
        if parent is not None:
            parent._children.append(node)
        return node

    def _new_node(self, parent, type_name, name=None, exact=False):
        category = parent._child_category
        if category is None:
            raise S.OperationFailed(f"{parent.path()} cannot hold nodes")
        try:
            resolved = type_name if exact and type_name in catalog.types(category) \
                else catalog.resolve(category, type_name)
        except KeyError as error:
            raise S.OperationFailed(str(error.args[0]))
        taken = {c._name for c in parent._children}
        if name is None:
            base = resolved.split("::")[0]
            name = next(f"{base}{i}" for i in itertools.count(1) if f"{base}{i}" not in taken)
        elif name in taken:
            stem = name.rstrip("0123456789")
            name = next(f"{stem}{i}" for i in itertools.count(1) if f"{stem}{i}" not in taken)
        node = self._make(parent, name, category, resolved, _node_class(category, resolved))
        if resolved.split("::")[0] == "materiallibrary":
            node.__dict__["_child_category"] = "Vop"
        if category == "Vop":
            spec = catalog.types(category)[resolved]
            node.__dict__["_input_names"] = [p["name"] for p in spec["parms"]
                                             if p["type"] in ("Float", "Int", "String", "Toggle")
                                             and p["name"] != "signature"]
        self._changed(node, f"create {node.path()}")
        return node

    def bring_in(self, node, parent):
        """A copy of another scene's node, with its settings, user data and what is inside it."""
        new = self._new_node(parent, node._type, node._name, exact=True)
        for name, state in node._parms.items():
            new._pstate(name).__dict__.update({**state.__dict__, "keys": list(state.keys)})
        new._user.update(node._user)
        for child in node._children:
            self.bring_in(child, new)
        return new

    @contextlib.contextmanager
    def building(self):
        """The artist at work: changes made here are not held against the code under test."""
        guard, self._guard = self._guard, None
        self._building += 1
        try:
            yield self
        finally:
            self._guard = guard
            self._building -= 1

    def node(self, parent, type_name, name=None, *inputs, **values):
        """Make a node, wire its inputs in order, set parameters. ``parent`` is a path or node."""
        with self.building():
            parent = self.hou.node(parent) if isinstance(parent, str) else parent
            node = self._new_node(parent, type_name, name)
            for i, source in enumerate(inputs):
                if source is not None:
                    node.setInput(i, self.hou.node(source) if isinstance(source, str) else source)
            self.set(node, **values)
        return node

    def set(self, node, **values):
        """Set parameters by name; a list or tuple sets the whole vector."""
        with self.building():
            # counters first, so entry 2 exists before it is set
            for name in sorted(values, key=lambda n: n not in parms.COUNTERS):
                value = values[name]
                numbers = "".join(ch for ch in name if ch.isdigit())
                if numbers and node.parm(name) is None and node.parmTuple(name) is None:
                    for counter in parms.COUNTERS:
                        if counter in node._parms and node._parms[counter].value < int(numbers):
                            node.parm(counter).set(int(numbers))
                target = node.parmTuple(name) if isinstance(value, (tuple, list)) \
                    else node.parm(name)
                if target is None:
                    raise S.OperationFailed(f"no parameter '{name}' on {node.path()} "
                                            f"({node._type})")
                target.set(value)

    def geo(self, name="geo1", parent="/obj"):
        return self.node(parent, "geo", name)

    def display(self, node):
        """Give a node the display flag (and the render flag, on a SOP)."""
        with self.building():
            node.setDisplayFlag(True)
            if isinstance(node, sops.SopNode):
                node.setRenderFlag(True)
        return node

    def wrangle(self, parent, name, *inputs, snippet="", run=None, **values):
        """An Attribute Wrangle. ``run(geo, cook)`` does what the snippet claims to do."""
        node = self.node(parent, "attribwrangle", name, *inputs, snippet=snippet, **values)
        if run is not None:
            self.set_python(node, run)
        return node

    def set_python(self, node, run):
        """The cook of a node. SOP: run(geo, cook). LOP: run(author, cook)."""
        node.__dict__["_python"] = run
        code = node.parm("python")
        if code is not None and code.isAtDefault():     # the code that a Python LOP shows is the code that runs
            code._state.value = textwrap.dedent(inspect.getsource(run))
        self._changed(node, f"cook of {node.path()}", record=False)

    def add_take(self, name, parent=None, parms=(), current=False):
        """A take holding these parameters (ParmTuples), a child of ``parent`` or of Main."""
        take = Take(name, parent or self.takes[0], parms, self)
        self.takes.append(take)
        if current:
            self.current_take = take
        return take

    def asset(self, parent, name, type_name, build, *inputs, delayed=False, matches=True,
              spare=None, library="/studio/hda/asset.hda"):
        """A locked digital asset. ``build(asset_node)`` makes its inside; ``spare`` gives it
        promoted parameters as name -> default."""
        with self.building():
            parent = self.hou.node(parent) if isinstance(parent, str) else parent
            category = parent._child_category
            cls = {"Sop": sops.SopNode, "Lop": lops.LopNode, "Object": N.ObjNode}[category]
            node = self._make(parent, name, category, type_name, cls)
            node.__dict__["_child_category"] = category
            for key, default in (spare or {}).items():
                self.add_spare(node, key, default)
            for i, source in enumerate(inputs):
                if source is not None:
                    node.setInput(i, source)
            build(node)
            node.__dict__.update(_locked_asset=True, _delayed=delayed, _synced=not delayed,
                                 _matches=matches, _unlocked=not matches, _library=library)
            self._changed(node, f"create {node.path()}")
        return node

    def add_spare(self, node, name, default):
        kind = {str: "String", bool: "Toggle", int: "Int"}.get(type(default), "Float")
        spec = {"name": name, "type": kind, "label": name.title(), "default": default, "spare": True}
        node._parms[name] = parms.State(name, spec, 0, parms.template_default(spec, 0))

    def add_file(self, path, geo):
        self.disk[path] = geo

    def add_usd(self, path, usda):
        from pxr import Sdf
        layer = Sdf.Layer.CreateAnonymous(path.rsplit("/", 1)[-1] + ".usda")
        layer.ImportFromString("#usda 1.0\n" + usda)
        self.disk_usd[path] = layer
        return layer

    def set_error(self, node, message):
        node.__dict__["_forced_error"] = message
        node.__dict__["_errors"] = [message]
        self._changed(node, "error", record=False)

    def set_warning(self, node, message):
        node._warnings.append(message)

    # -- what a test checks -----------------------------------------------------------------------
    def cook_all(self):
        """The artist has been working: everything is cooked. Starts the cook count afresh."""
        for node in list(self._all_nodes()):
            if isinstance(node, (sops.SopNode, lops.LopNode)):
                self._pull(node)
            elif node._category == "Vop":
                node.__dict__["_dirty"] = False
        self.reset_counts()

    def reset_counts(self):
        del self.cooks[:]
        del self.syncs[:]

    def set_frame(self, frame):
        with self.building():
            self.hou.setFrame(frame)

    def _drop_typed(self):
        """A value typed over an animation and not keyed is gone at another frame."""
        for node in self._all_nodes():
            for state in node._parms.values():
                state.typed = state.typed if state.scripted else None

    @contextlib.contextmanager
    def read_only(self, cook=False, check=True):
        """Around the code under test. Any change to the scene raises; so does a cook of a node
        that was not up to date, unless ``cook``. Checked again on the way out, in case the code
        swallowed the error."""
        start = len(self.violations)
        self._guard = bool(cook)
        try:
            yield self
        finally:
            self._guard = None
        if check and self.violations[start:]:
            raise ReadOnlyViolation("; ".join(self.violations[start:]))

    def fingerprint(self):
        """Everything an artist could notice having changed. Equal before and after = untouched."""
        rows = []
        for node in self._all_nodes():
            state = []
            for name, p in sorted(node._parms.items()):
                if p.value != p.default or p.expression or p.keys or p.locked or p.disabled:
                    state.append((name, repr(p.value), p.expression, p.locked, p.disabled,
                                  tuple((k.frame(), repr(k._value), k._expression) for k in p.keys)))
            wires = tuple((i, src.path(), out) for i, (src, out) in sorted(node._wires.items()))
            rows.append((node.path(), node._type, wires, tuple(state), node._display, node._render,
                         node._bypass, node._template, node._pos, node._selected, node._comment,
                         repr(sorted(node._user.items())), node._unlocked))
        return (tuple(rows), len(self._undo_log), tuple(self._undo_log), self.frame, self._unsaved)

    # -- inner workings ---------------------------------------------------------------------------
    def _all_nodes(self):
        return self.root._walk() if hasattr(self, "root") else iter(())

    def _multi_entries(self, node, spec):
        return 16

    def _mutating(self, what):
        if self._guard is not None and not self._building:
            self.violations.append(f"changed the scene: {what}")
            raise ReadOnlyViolation(f"changed the scene while reading: {what}")

    def _working_out(self, parm, text):
        """Under ``read_only``, an expression that asks another node for its result may not be worked out on a
        node that has yet to cook."""
        if self._guard is False and not self._building and not self._cooking and _COOKS.search(text) \
                and self._needs_cook(parm.node()):
            self.violations.append(f"worked out the expression of {parm.path()}, which could cook")

    def _asks_the_stage(self, node, what):
        """Some calls make Houdini compose a LOP's stage when it doesn't hold it yet. That cooks the network and marks
        the scene as unsaved, with nothing said (seen in a window, 22.0.508; which call does it isn't measured)."""
        if self._building or self._cooking or node._category != "Lop" or not self._stale(node):
            return
        self._unsaved = True
        if self._guard is False:
            self.violations.append(f"{what} on {node.path()}, which is not cooked, could compose the stage")

    def _would_cook(self, node, what):
        """A call that brings a node of any kind up to date first (SideFX's page on hou.OpNode)."""
        if self._guard is False and not self._building and not self._cooking and self._needs_cook(node):
            self.violations.append(f"{what} on {node.path()}, which is not cooked, cooks it")

    def _undo(self, what):
        if self._undo_enabled:
            self._undo_log.append(what)
        self._unsaved = True

    def _changed(self, node, what, record=True):
        if record:
            self._undo(what)
            for above in node._ancestors():          # an edit inside an unlocked asset
                if above._locked_asset and above._unlocked:
                    above.__dict__["_matches"] = False
        referencers = {}
        for other in self._all_nodes():
            for p in other._parm_objects():
                state = p._state
                if state.expression or state.keys or (isinstance(state.value, str) and state.value):
                    for target in p._referenced_nodes():
                        referencers.setdefault(id(target), []).append(other)
        queue, seen = [node], set()
        while queue:
            current = queue.pop()
            if id(current) in seen:
                continue
            seen.add(id(current))
            current.__dict__["_dirty"] = True
            queue += [c.outputNode() for c in current.outputConnections()]
            queue += referencers.get(id(current), [])
            queue += [c for c in current._children
                      if any(isinstance(src, N.SubnetIndirectInput) for src, _ in c._wires.values())]
            parent = current._parent
            if parent is not None and (parent._type.startswith("subnet") or parent._locked_asset
                                       or parent._type.startswith("materiallibrary")):
                queue.append(parent)

    def _time_dependent(self, node, seen):
        if id(node) in seen:
            return False
        seen.add(id(node))
        if node._type.startswith("dopimport"):
            return True
        sources = [node._source(i) for i in node._wires]
        for p in node._parm_objects():
            state = p._state
            if state.expression or state.keys or (isinstance(state.value, str) and "$" in state.value):
                if state.spec["type"] == "String" and not (state.expression or state.keys) \
                        and state.template in ("picture",):
                    continue          # an output file name does not make the cook change
                if p.isTimeDependent():
                    return True
                sources += p._referenced_nodes()
        return any(self._time_dependent(s, seen) for s in sources if s is not None)

    def _stale(self, node):
        if node._dirty:
            return True
        if isinstance(node, (sops.SopNode, lops.LopNode)) and node._cooked_frame != self.frame:
            return self._time_dependent(node, set())
        return False

    def _needs_cook(self, node):
        if node._category == "Vop" or node._type.startswith("materiallibrary") and self.world.library_always_dirty:
            return True                      # measured in 22.0.508 on a displayed library, and not on another one
        if self.world.failed_needs_cook and node._errors or \
                self.world.manual_needs_cook and self.update_mode is S.updateMode.Manual:
            return True
        if self.world.time_dependent_needs_cook and self._time_dependent(node, set()):
            return True
        if node._category == "Object":
            shown = node.displayNode()
            return shown is not None and self._needs_cook(shown)
        return self._stale(node)

    def _output(self, node, force=False):
        """Cook if needed and give the data. A failed cook raises CookError."""
        if node._category == "Object":
            shown = node.displayNode()
            return self._output(shown) if shown is not None else Geo()
        stale = self._stale(node)
        if node._hard and node._cache is not None:
            node.__dict__["_dirty"] = False
            return node._cache
        if not (stale or force):
            if node._errors and node._cache is None:
                raise CookError(node._errors[0])
            return node._cache
        if id(node) in self._cooking:
            raise CookError("recursive wiring")
        if stale and self._guard is False:
            self.violations.append(f"cooked {node.path()} without a yes")
        self._cooking.add(id(node))
        try:
            node.__dict__.update(_dirty=False, _cooked_frame=self.frame, _cache=None, _errors=[])
            node.__dict__["_cooks"] += 1
            self.cooks.append(node.path())
            forced = node.__dict__.get("_forced_error")
            if forced:
                raise CookError(forced)
            node.__dict__["_cache"] = self._run(node)
        except CookError as error:
            node.__dict__["_errors"] = [str(error)]
            raise
        except parms.S.OperationFailed as error:
            node.__dict__["_errors"] = [str(error)]
            raise CookError(str(error))
        finally:
            self._cooking.discard(id(node))
        return node._cache

    def _run(self, node):
        if node._bypass:
            source = node._source(0)
            if source is not None:
                return self._output(source)
            return Geo() if isinstance(node, sops.SopNode) else []
        if isinstance(node, lops.LopNode):
            return lops.cook(node)
        geo = sops.cook(node)
        first = node._source(0)
        if self.world.data_ids == "fresh":
            geo = geo.copy()
            geo.renumber()
        elif self.world.data_ids == "stale" and first is not None:
            geo = geo.copy()
            geo.keep_ids_of(self._output(first))
        return geo

    def _pull(self, node):
        try:
            return self._output(node)
        except CookError:
            return None

    def _explicit_cook(self, node, force):
        if self._guard is False and not self._building:
            self.violations.append(f"called cook() on {node.path()} without a yes")
            raise ReadOnlyViolation(f"cook() on {node.path()} without a yes")
        if isinstance(node, (sops.SopNode, lops.LopNode)):
            try:
                self._output(node, force)
            except CookError as error:
                raise S.OperationFailed(str(error))
        else:
            node.__dict__["_dirty"] = False
            node.__dict__["_cooks"] += 1
            self.cooks.append(node.path())

    def _failed(self):
        if self.world.error_geometry == "raise":
            raise S.OperationFailed("the node has errors")
        return None

    def _geometry_of(self, node):
        if self.world.upstream_recooks and not self._stale(node) and not node._display \
                and node.outputs():
            node.__dict__["_dirty"] = True
            guard, self._guard = self._guard, None   # Houdini's own recook, not a change
            try:
                self._pull(node)
            finally:
                self._guard = guard
        geo = self._pull(node)
        return geo if geo is not None else self._failed()

    def _stage_of(self, node):
        layers = self._pull(node)
        if layers is None:
            return self._failed()
        layers = self._shared(layers)
        # Houdini keeps the stage it hands out. Rewinding: one per network, so asking another
        # node changes the one already in hand. Not rewinding: one per node.
        network = node
        if self.world.stage_rewinds:
            while network._parent is not None and network._parent._category == "Lop":
                network = network._parent
            network = network._parent
        key = (id(network), self.frame)
        stage = self._net_stages.get(key)
        if stage is None:
            stage = self._net_stages[key] = lops.compose(layers)
        else:
            wanted = [layer.identifier for layer in reversed(layers)]
            if list(stage.GetRootLayer().subLayerPaths) != wanted:
                stage.GetRootLayer().subLayerPaths = wanted
        return stage

    def _shared(self, layers):
        """LOPs in a row edit one layer: one object with one identifier, filled for whichever node was asked last."""
        if not self.world.active_layer_accumulates:
            return layers
        from pxr import Sdf
        out, seen = [], {}
        for layer in layers:
            if layer.identifier not in self._lines:         # a file, or made by a test
                out.append(layer)
                continue
            line = self._lines[layer.identifier]
            seen[line] = seen.get(line, 0) + 1
            key = (line, seen[line])
            if key not in self._line_layers:
                self._line_layers[key] = Sdf.Layer.CreateAnonymous("LOP.usda")
            self._line_layers[key].TransferContent(layer)
            out.append(self._line_layers[key])
        return out

    def _at_frame(self, frame, call):
        before, self.frame = self.frame, float(frame)
        try:
            return call()
        finally:
            self.frame = before

    def install(self, monkeypatch):
        """Make ``import hou`` give this scene, for the length of a test."""
        monkeypatch.setitem(sys.modules, "hou", self.hou)
        return self


@S.hou_class("hou.Take")
class Take(S.Strict):
    """Which settings a take holds. Values in a take are only kept for those added with
    addParmTuple, and swapped by hou.takes.setCurrentTake."""

    def __init__(self, name, parent, parms, scene=None):
        self._name, self._parent, self._parms = name, parent, list(parms)
        self._scene, self._main = scene, {}

    def name(self):
        return self._name

    def parent(self):
        return self._parent

    def hasParmTuple(self, parm_tuple):
        return parm_tuple in self._parms

    def addChildTake(self, name=None):
        scene = self._scene
        scene._mutating("add take")
        take = Take(name, self, (), scene)
        scene.takes.append(take)
        return take

    def addParmTuple(self, parm_tuple):
        self._scene._mutating("add to take")
        self._parms.append(parm_tuple)
        self._main = {parm: parm.eval() for parm in parm_tuple}

    def destroy(self):
        self._scene._mutating("destroy take")
        self._scene.takes.remove(self)


class _Takes(S.Strict):
    _hou = "hou.takes"

    def __init__(self, scene):
        self._scene = scene

    def currentTake(self):
        return self._scene.current_take

    def rootTake(self):
        return self._scene.takes[0]

    def findTake(self, name):
        return next((t for t in self._scene.takes if t.name() == name), None)

    def takes(self):
        return tuple(self._scene.takes)

    def setCurrentTake(self, take):
        self._scene._mutating("setCurrentTake")
        leaving = self._scene.current_take
        if leaving is not take and leaving._main:       # put back what the other take holds
            for parm, value in leaving._main.items():
                parm.set(value)
        self._scene.current_take = take


class _Hda(S.Strict):
    _hou = "hou.hda"

    def __init__(self, scene):
        self._scene = scene

    def uninstallFile(self, path):
        self._scene._mutating("uninstall")


# == the module the code under test imports ======================================================
class _Undos(S.Strict):
    _hou = "hou.undos"

    def __init__(self, scene):
        self._scene = scene

    @contextlib.contextmanager
    def disabler(self):
        before, self._scene._undo_enabled = self._scene._undo_enabled, False
        try:
            yield
        finally:
            self._scene._undo_enabled = before

    @contextlib.contextmanager
    def group(self, label):
        self._scene._mutating(f"undo group {label}")
        yield

    def areEnabled(self):
        return self._scene._undo_enabled

    def undoLabels(self):
        return tuple(reversed(self._scene._undo_log))


class _HipFile(S.Strict):
    _hou = "hou.hipFile"

    def __init__(self, scene):
        self._scene = scene

    def path(self):
        return self._scene.hip_path

    def name(self):
        return self._scene.hip_path

    def basename(self):
        return self._scene.hip_path.rsplit("/", 1)[-1]

    def hasUnsavedChanges(self):
        return self._scene._unsaved

    def isNewFile(self):
        return self._scene.new_file

    def addEventCallback(self, callback):
        self._scene.hip_events.append(callback)

    def merge(self, other):
        """``other``: another Scene, in place of a file name. As 22.0.508 does it: the nodes come in with their user
        data, a taken name gets a number, and the other scene's root user data replaces what the root had."""
        scene, kinds = self._scene, self._scene.hou.hipFileEventType
        self._tell(kinds.BeforeMerge)
        with scene.building():
            for top in other.root.children():
                for node in top.children():
                    scene.bring_in(node, scene.hou.node(top.path()))
            scene.root._user.update(other.root._user)
        self._tell(kinds.AfterMerge)

    def _tell(self, event):
        for callback in self._scene.hip_events:
            callback(event)

    def isLoadingHipFile(self):
        return False

    def write(self, path):
        """The file on disk, where there is a folder for it. Like the real one it holds the time."""
        self._scene._saves = getattr(self._scene, "_saves", 0) + 1
        if os.path.isdir(os.path.dirname(path)):
            with open(path, "w", encoding="utf-8") as f:
                f.write("%d %r" % (self._scene._saves, self._scene.fingerprint()[0]))

    def save(self, file_name=None, save_to_recent_files=True):
        if file_name:                           # seen in 22.0.508: at BeforeSave the scene has its new name already
            self._scene.hip_path = file_name
        self._tell(self._scene.hou.hipFileEventType.BeforeSave)
        self._scene._mutating("saved the scene")
        self._scene._unsaved, self._scene.new_file = False, False
        self.write(self._scene.hip_path)
        self._tell(self._scene.hou.hipFileEventType.AfterSave)


class Color(tuple):
    """hou.Color, which compares by its numbers."""

    def rgb(self):
        return tuple(self)


class FakeHou(S.Strict):
    _hou = "hou"

    def __init__(self, scene):
        self._scene = scene
        members = {
            "Node": N.NodeBase, "OpNode": N.OpNodeBase, "SopNode": sops.SopNode,
            "LopNode": lops.LopNode, "ObjNode": N.ObjNode, "VopNode": N.VopNode,
            "LopNetwork": LopNetwork, "Parm": parms.Parm, "ParmTuple": parms.ParmTuple,
            "Ramp": parms.Ramp, "Keyframe": parms.Keyframe, "StringKeyframe": parms.Keyframe,
            "BaseKeyframe": parms.Keyframe, "ParmTemplate": parms.ParmTemplate, "FloatParmTemplate": parms.FloatParmTemplate,
            "NodeType": N.NodeType, "OpNodeType": N.NodeType, "HDADefinition": N.HDADefinition,
            "NetworkDot": N.NetworkDot, "Take": Take, "takes": _Takes(scene),
            "AttribDataId": AttribDataId, "NodeTypeCategory": N.NodeTypeCategory,
            "NodeConnection": N.NodeConnection, "SubnetIndirectInput": N.SubnetIndirectInput,
            "Geometry": Geometry, "Attrib": Attrib, "Point": Point, "Prim": Prim,
            "Vertex": Vertex, "PointGroup": PointGroup, "PrimGroup": PrimGroup,
            "parmCondType": S.parmCondType, "hda": _Hda(scene),
            "attribType": S.attribType, "attribData": S.attribData,
            "exprLanguage": S.exprLanguage, "parmTemplateType": S.parmTemplateType,
            "parmData": S.parmData, "numericData": S.numericData, "updateMode": S.updateMode,
            "Error": S.Error, "OperationFailed": S.OperationFailed,
            "ObjectWasDeleted": S.ObjectWasDeleted, "PermissionError": S.PermissionError,
            "LoadWarning": S.LoadWarning, "undos": _Undos(scene), "hipFile": _HipFile(scene),
            "hipFileEventType": S.hipFileEventType,
            "Color": Color, "Vector2": lambda *v: tuple(v if len(v) > 1 else v[0]), "nodeFlag": types.SimpleNamespace(DisplayComment="DisplayComment"),
        }
        for name, value in members.items():
            if f"hou.{name}" not in S.SYMBOLS:
                raise AssertionError(f"stand-in bug: hou.{name} is not a Houdini name")
            self.__dict__[name] = value

    def node(self, path):
        return self._scene.root.node(path) if path.startswith("/") else None

    def findFile(self, name):
        if name not in self._scene.search_path:
            raise S.OperationFailed(f"Unable to find file {name}")
        return self._scene.search_path[name]

    def nodeBySessionId(self, session):
        return next((n for n in self._scene._all_nodes() if n.sessionId() == session), None)

    def root(self):
        return self._scene.root

    def pwd(self):
        return self._scene.obj

    def parm(self, path):
        head, _, leaf = path.rpartition("/")
        node = self.node(head)
        return None if node is None else node.parm(leaf)

    def parmTuple(self, path):
        head, _, leaf = path.rpartition("/")
        node = self.node(head)
        return None if node is None else node.parmTuple(leaf)

    def expandString(self, text):
        return text.replace("$HIPNAME", self._scene.hip_path.rsplit("/", 1)[-1].rsplit(".", 1)[0]).replace(
            "$HIP", self._scene.hip_path.rsplit("/", 1)[0])

    def frame(self):
        return self._scene.frame

    def setFrame(self, frame):
        self._scene._mutating(f"setFrame {frame}")
        if float(frame) != self._scene.frame:
            self._scene._drop_typed()
        self._scene.frame = float(frame)

    def selectedNodes(self):
        return tuple(n for n in self._scene._all_nodes() if n._selected)

    def isUIAvailable(self):
        return False

    def getenv(self, name, default_value=None):
        return self._scene.environment.get(name, default_value)

    def putenv(self, name, value):
        self._scene.environment[name] = value

    def unsetenv(self, name):
        self._scene.environment.pop(name, None)

    def updateModeSetting(self):
        return self._scene.update_mode

    def setUpdateMode(self, mode):
        self._scene._mutating("setUpdateMode")
        self._scene.update_mode = mode

    def applicationVersion(self):
        return (22, 0, 508)

    def applicationVersionString(self):
        return "22.0.508"

    def nodeType(self, category, type_name):
        name = category if isinstance(category, str) else category.name()
        return N.NodeType(name, type_name) if type_name in catalog.types(name) else None

    def preferredNodeType(self, name, parent=None):
        category, _, type_name = name.partition("/")
        try:
            return N.NodeType(category, catalog.resolve(category, type_name))
        except KeyError:
            return None

    def sopNodeTypeCategory(self):
        return N.NodeTypeCategory("Sop")

    def lopNodeTypeCategory(self):
        return N.NodeTypeCategory("Lop")

    def objNodeTypeCategory(self):
        return N.NodeTypeCategory("Object")

    def vopNodeTypeCategory(self):
        return N.NodeTypeCategory("Vop")


for _name, _value in vars(FakeHou).items():
    assert _name.startswith("_") or f"hou.{_name}" in S.SYMBOLS, _name
