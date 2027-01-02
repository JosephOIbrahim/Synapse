"""Nodes: the tree, wires, parameters, flags, cooking, locked assets."""
from __future__ import annotations

import posixpath
import re

from . import _strict as S
from . import catalog
from .parms import COUNTERS, Parm, ParmTuple, build, multi_instance

# child category by (node category, type name)
_INSIDE = {("Manager", "obj"): "Object", ("Manager", "stage"): "Lop", ("Manager", "mat"): "Vop",
           ("Manager", "out"): "Driver", ("Object", "geo"): "Sop", ("Object", "lopnet"): "Lop",
           ("Object", "matnet"): "Vop", ("Object", "subnet"): "Object",
           ("Object", "sopnet"): "Sop", ("Sop", "subnet"): "Sop", ("Sop", "sopnet"): "Sop",
           ("Lop", "subnet"): "Lop", ("Lop", "materiallibrary"): "Vop", ("Lop", "lopnet"): "Lop",
           ("Sop", "lopnet"): "Lop", ("Sop", "matnet"): "Vop", ("Vop", "subnet"): "Vop"}


@S.hou_class("hou.NodeTypeCategory")
class NodeTypeCategory(S.Strict):
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name

    def nodeTypes(self):
        return {k: NodeType(self._name, k) for k in catalog.types(self._name)}

    def __eq__(self, other):
        return isinstance(other, NodeTypeCategory) and other._name == self._name

    def __hash__(self):
        return hash(self._name)


@S.hou_class("hou.OpNodeType")
class NodeType(S.Strict):
    def __init__(self, category, name, library=""):
        self._category, self._name, self._library = category, name, library

    def definition(self):
        """Only a digital asset made with scene.asset has one here."""
        return HDADefinition(self) if self._library else None

    @property
    def _spec(self):
        return catalog.types(self._category).get(self._name, {})

    def name(self):
        return self._name

    def nameComponents(self):
        parts = self._name.split("::")
        version = parts.pop() if len(parts) > 1 and parts[-1][:1].isdigit() else ""
        base = parts.pop()
        namespace = parts.pop() if parts else ""
        return (parts.pop() if parts else "", namespace, base, version)

    def description(self):
        return self._spec.get("label") or self.nameComponents()[2].replace("_", " ").title()

    def category(self):
        return NodeTypeCategory(self._category)

    def minNumInputs(self):
        return self._spec.get("min_inputs", 0)

    def maxNumInputs(self):
        return self._spec.get("max_inputs", 4)

    def hasUnorderedInputs(self):
        return self._spec.get("max_inputs", 4) > 4

    def maxNumOutputs(self):
        return 0 if self._category == "Lop" and self._name.endswith("_rop") else self._spec.get("max_outputs", 1)

    def __eq__(self, other):
        return isinstance(other, NodeType) and (other._category, other._name) == \
            (self._category, self._name)

    def __hash__(self):
        return hash((self._category, self._name))


@S.hou_class("hou.HDADefinition")
class HDADefinition(S.Strict):
    def __init__(self, node_type):
        self._type = node_type

    def libraryFilePath(self):
        return self._type._library

    def nodeTypeName(self):
        return self._type._name


@S.hou_class("hou.NodeConnection")
class NodeConnection(S.Strict):
    """One wire. "input" is the side data comes from, "output" the side it goes to."""

    def __init__(self, dest, input_index, source, output_index):
        self._dest, self._in, self._source, self._out = dest, input_index, source, output_index

    def inputNode(self):
        item = self._source
        while isinstance(item, NetworkDot):
            item = item._wires[0][0] if item._wires else None
        if isinstance(item, SubnetIndirectInput):
            if self._dest._scene.world.indirect_input_node == "none":
                return None
            return item._parent._source(item._number)
        return item

    def outputNode(self):
        if isinstance(self._dest, NetworkDot):
            return next((c.outputNode() for c in self._dest.outputConnections()), None)
        return self._dest

    def inputIndex(self):
        return self._in

    def outputIndex(self):
        return self._out

    def subnetIndirectInput(self):
        return self._source if isinstance(self._source, SubnetIndirectInput) else None

    def inputItem(self):
        return self._source

    def outputItem(self):
        return self._dest

    def inputItemOutputIndex(self):
        return self._out

    def inputName(self):
        # measured: the SOURCE's output name
        if isinstance(self._source, NetworkDot):
            return ""
        if isinstance(self._source, SubnetIndirectInput):
            return str(self._source._number + 1)
        return self._source._output_name(self._out)

    def outputName(self):
        # measured: the receiving input's name
        if isinstance(self._dest, NetworkDot):
            return ""
        return self._dest._input_name(self._in)


@S.hou_class("hou.SubnetIndirectInput")
class SubnetIndirectInput(S.Strict):
    """The numbered dot inside a subnet that stands for one of the subnet's inputs."""

    def __init__(self, parent, number):
        self._parent, self._number = parent, number

    def number(self):
        return self._number

    def parent(self):
        return self._parent

    def input(self):
        return self._parent._source(self._number)

    def path(self):
        return f"{self._parent.path()}/{self._number + 1}"

    def name(self):
        return str(self._number + 1)

    def outputConnections(self):
        return tuple(NodeConnection(item, i, self, 0) for item in self._parent._items()
                     for i, (src, _) in sorted(item._wires.items()) if src == self)

    def __eq__(self, other):
        return isinstance(other, SubnetIndirectInput) and other._parent is self._parent \
            and other._number == self._number

    def __hash__(self):
        return hash((id(self._parent), self._number))


@S.hou_class("hou.NetworkDot")
class NetworkDot(S.Strict):
    """A dot on a wire: one way in, any number of ways out."""

    def __init__(self, scene, parent, name):
        self.__dict__.update(_scene=scene, _parent=parent, _name=name, _wires={}, _pos=(0.0, 0.0))

    def name(self):
        return self._name

    def path(self):
        return f"{self._parent.path()}/{self._name}"

    def parent(self):
        return self._parent

    def position(self):
        return self._pos

    def isPinned(self):
        return False

    def inputItem(self):
        return self._wires[0][0] if self._wires else None

    def inputItemOutputIndex(self):
        return self._wires[0][1] if self._wires else 0

    def inputConnections(self):
        return tuple(NodeConnection(self, 0, src, out) for src, out in self._wires.values())

    def outputConnections(self):
        return tuple(NodeConnection(item, i, self, 0) for item in self._parent._items()
                     for i, (src, _) in sorted(item._wires.items()) if src is self)

    def setInput(self, item_to_become_input, output_index=0):
        self._scene._mutating(f"wire {self.path()}")
        if item_to_become_input is None:
            self._wires.pop(0, None)
        else:
            self._wires[0] = (item_to_become_input, output_index)
        self._scene._undo(f"wire {self.path()}")
        for wire in self.outputConnections():
            if wire.outputNode() is not None:
                self._scene._changed(wire.outputNode(), "wire", record=False)


class NodeBase(S.Strict):
    def __init__(self, scene, parent, name, category, type_name):
        d = self.__dict__
        d.update(_scene=scene, _parent=parent, _name=name, _category=category, _type=type_name,
                 _spec=catalog.types(category).get(type_name, {}), _children=[], _wires={},
                 _pos=(0.0, 0.0), _selected=False, _user={}, _errors=[], _warnings=[],
                 _dots=[], _hard=False, _library="", _display=category == "Object", _render=False, _bypass=False, _template=False,
                 _dirty=True, _cache=None, _cooks=0, _locked_asset=False, _unlocked=False,
                 _matches=True, _synced=True, _delayed=False, _python=None, _comment="",
                 _output_names=None, _input_names=None, _destroyed=False, _cooked_frame=None)
        d["_parms"] = build(self._spec.get("parms", ()))
        d["_child_category"] = _INSIDE.get((category, type_name.split("::")[0]))

    def __repr__(self):
        return f"<hou.{type(self).__name__} {self.path()}>"

    # -- helpers, not part of hou ---------------------------------------------------------------
    def _pstate_or_none(self, name):
        state = self._parms.get(name)
        if state is None:
            state = multi_instance(self._spec.get("parms", ()), name)
            if state is not None and self._instance_exists(state, name):
                self._parms[name] = state
            else:
                state = None
        return state

    def _instance_exists(self, state, name):
        # entries run from 1 to what the counter says, as in Houdini
        number = int(re.search(r"\d+", name).group())
        for counter, templates in COUNTERS.items():
            if counter in self._parms and state.spec["name"] in templates:
                return 1 <= number <= int(self._parms[counter].value)
        return 1 <= number <= 16

    def _pstate(self, name):
        state = self._pstate_or_none(name)
        if state is None:
            raise S.ObjectWasDeleted(f"no parameter {self.path()}/{name}")
        return state

    def _parm_objects(self):
        return [Parm(self, n) for n in self._parms]

    def _walk(self):
        yield self
        for child in self._children:
            yield from child._walk()

    def _ancestors(self):
        node = self._parent
        while node is not None:
            yield node
            node = node._parent

    def _inside_locked(self):
        return any(a._locked_asset and not a._unlocked for a in self._ancestors())

    def _check_permission(self):
        if self._inside_locked():
            raise S.PermissionError(f"{self.path()} is inside a locked asset")

    def _source(self, index):
        entry = self._wires.get(index)
        if entry is None:
            return None
        source = entry[0]
        while isinstance(source, NetworkDot):
            source = source._wires[0][0] if source._wires else None
        if isinstance(source, SubnetIndirectInput):
            return source._parent._source(source._number)
        return source

    def _items(self):
        """Everything in this network a wire can end on."""
        return [*self._children, *self._dots]

    def createNetworkDot(self):
        self._scene._mutating(f"createNetworkDot in {self.path()}")
        dot = NetworkDot(self._scene, self, f"__netdot{len(self._dots) + 1}")
        self._dots.append(dot)
        self._scene._undo(f"dot in {self.path()}")
        return dot

    def networkDots(self):
        return tuple(self._dots)

    def _input_entries(self):
        """(input index, source node or None, output index) for wired inputs, in order."""
        return [(i, self._source(i), self._wires[i][1]) for i in sorted(self._wires)]

    def _output_name(self, index):
        if self._output_names:
            return self._output_names[index]
        return "out" if self._category == "Vop" else f"output{index + 1}"

    def _input_name(self, index):
        names = self._input_names
        if names and index < len(names):
            return names[index]
        return f"input{index + 1}"

    # -- identity and tree ----------------------------------------------------------------------
    def name(self):
        self._alive()
        return self._name

    def _alive(self):
        if self._destroyed:
            raise S.ObjectWasDeleted("the node was deleted")

    def path(self):
        if self._parent is None:
            return "/"
        head = self._parent.path()
        return f"{head.rstrip('/')}/{self._name}"

    def parent(self):
        return self._parent

    def sessionId(self):
        return self._scene._session_ids[id(self)]

    def type(self):
        return NodeType(self._category, self._type, self._library)

    def children(self):
        self._alive()
        if self._delayed and not self._synced:
            return ()
        return tuple(self._children)

    def allSubChildren(self, top_down=True, recurse_in_locked_nodes=True):
        out = []
        for child in self.children():
            below = () if (child._locked_asset and not recurse_in_locked_nodes) \
                else child.allSubChildren(top_down, recurse_in_locked_nodes)
            out += [child, *below] if top_down else [*below, child]
        return tuple(out)

    def _child(self, name):
        for child in self.children():
            if child._name == name:
                return child
        return None

    def node(self, path):
        node = self
        if path.startswith("/"):
            node = self._scene.root
        for part in path.split("/"):
            if part in ("", "."):
                continue
            node = node._parent if part == ".." else node._child(part)
            if node is None:
                return None
        return node

    def relativePathTo(self, base_node):
        return posixpath.relpath(base_node.path(), self.path())

    def comment(self):
        return self._comment

    def position(self):
        return self._pos

    def isSelected(self):
        return self._selected

    # -- wires ----------------------------------------------------------------------------------
    def inputs(self):
        entries = dict((i, s) for i, s, _ in self._input_entries())
        if self._scene.world.indirect_input_node == "none":
            for i, (src, _) in self._wires.items():
                if isinstance(src, SubnetIndirectInput):
                    entries[i] = None
        if not entries:
            return ()
        return tuple(entries.get(i) for i in range(max(entries) + 1))

    def input(self, index):
        inputs = self.inputs()
        return inputs[index] if index < len(inputs) else None

    def inputConnections(self):
        return tuple(NodeConnection(self, i, src, out) for i, (src, out) in
                     sorted(self._wires.items()))

    def outputConnections(self):
        if self._parent is None:
            return ()
        return tuple(NodeConnection(other, i, self, out) for other in self._parent._items()
                     for i, (src, out) in sorted(other._wires.items()) if src is self)

    def outputs(self):
        found, todo = [], list(self.outputConnections())
        while todo:
            wire = todo.pop(0)
            item = wire.outputItem()
            if isinstance(item, NetworkDot):
                todo += item.outputConnections()
            elif item not in found:
                found.append(item)
        return tuple(found)

    def inputNames(self):
        count = self.type().maxNumInputs()
        return tuple(self._input_name(i) for i in range(min(count, 64)))

    def outputNames(self):
        count = self._spec.get("max_outputs", 1)
        return tuple(self._output_name(i) for i in range(min(count, len(self._output_names or "x"))))

    def indirectInputs(self):
        count = max(1, min(4, self.type().maxNumInputs() or 4))
        return tuple(SubnetIndirectInput(self, i) for i in range(count))

    # -- messages and user data -----------------------------------------------------------------
    def errors(self):
        self._scene._asks_the_stage(self, "errors()")
        return tuple(self._errors)

    def warnings(self):
        self._scene._asks_the_stage(self, "warnings()")
        return tuple(self._warnings)

    def userData(self, name):
        return self._user.get(name)

    def userDataDict(self):
        return dict(self._user)

    # -- changing -------------------------------------------------------------------------------
    def setInput(self, input_index, item_to_become_input, output_index=0):
        self._scene._mutating(f"setInput {self.path()}")
        self._check_permission()
        if item_to_become_input is None:
            self._wires.pop(input_index, None)
        else:
            source = item_to_become_input
            if source._parent is not self._parent:
                raise S.OperationFailed("both ends of a wire must be in the same network")
            self._wires[input_index] = (source, output_index)
        self._scene._changed(self, f"wire {self.path()}")

    def setFirstInput(self, item_to_become_input, output_index=0):
        self.setInput(0, item_to_become_input, output_index)

    def setNextInput(self, item_to_become_input, output_index=0):
        self.setInput(max(self._wires, default=-1) + 1, item_to_become_input, output_index)

    def setNamedInput(self, input_name, item_to_become_input, output_name_or_index):
        names = self._input_names or ()
        index = names.index(input_name) if input_name in names else input_name
        if not isinstance(index, int):
            raise S.OperationFailed(f"no input '{input_name}' on {self.path()}")
        out = output_name_or_index
        if isinstance(out, str):
            outs = item_to_become_input._output_names or ("out",)
            out = outs.index(out) if out in outs else 0
        self.setInput(index, item_to_become_input, out)

    def createNode(self, node_type_name, node_name=None, run_init_scripts=True,
                   load_contents=True, exact_type_name=False, force_valid_node_name=False):
        self._scene._mutating(f"createNode in {self.path()}")
        self._check_permission()
        return self._scene._new_node(self, node_type_name, node_name, exact=exact_type_name)

    def destroy(self, disable_safety_checks=False):
        self._scene._mutating(f"destroy {self.path()}")
        self._check_permission()
        for other in self._parent._children:
            other._wires.update({})
            for i, (src, _) in list(other._wires.items()):
                if src is self:
                    del other._wires[i]
        self._scene._changed(self, f"destroy {self.path()}")
        self._parent._children.remove(self)
        self._destroyed = True

    def setName(self, name, unique_name=False):
        self._scene._mutating(f"setName {self.path()}")
        self._name = name
        self._scene._changed(self, f"rename {self.path()}")

    def setPosition(self, vector2):
        self._scene._mutating(f"setPosition {self.path()}")
        self._pos = (float(vector2[0]), float(vector2[1]))
        self._scene._undo(f"move {self.path()}")

    def move(self, vector2):
        self.setPosition((self._pos[0] + vector2[0], self._pos[1] + vector2[1]))

    def moveToGoodPosition(self, *args, **kwargs):
        self.setPosition((self._pos[0] + 1.0, self._pos[1] - 1.0))

    def layoutChildren(self, items=(), horizontal_spacing=-1.0, vertical_spacing=-1.0):
        for i, child in enumerate(self.children()):
            child.setPosition((0.0, -float(i)))

    def setSelected(self, on, clear_all_selected=False, show_asset_if_selected=False):
        self._scene._mutating(f"select {self.path()}")
        if clear_all_selected:
            for node in self._scene._all_nodes():
                node._selected = False
        self._selected = bool(on)

    def setComment(self, comment):
        self._scene._mutating(f"setComment {self.path()}")
        self._comment = comment
        self._scene._undo(f"comment {self.path()}")

    def color(self):
        return self.__dict__.get("_color") or self._scene.hou.Color((0.8, 0.8, 0.8))

    def setColor(self, color):
        self._scene._mutating(f"setColor {self.path()}")
        self._color = color
        self._scene._undo(f"color {self.path()}")

    def setGenericFlag(self, flag, value):
        self._scene._mutating(f"setGenericFlag {self.path()}")
        self._generic = {**self.__dict__.get("_generic", {}), str(flag): bool(value)}
        self._scene._undo(f"flag {self.path()}")

    # -- sticky notes ---------------------------------------------------------------------------
    def stickyNotes(self):
        return tuple(self.__dict__.setdefault("_stickies", []))

    def createStickyNote(self, name=None):
        self._scene._mutating(f"createStickyNote {self.path()}")
        note = StickyNote(self, name or "__stickynote%d" % (len(self.stickyNotes()) + 1))
        self.stickyNotes()
        self._stickies.append(note)
        self._scene._undo(f"sticky note {self.path()}/{note.name()}")
        return note

    # -- network boxes --------------------------------------------------------------------------
    def networkBoxes(self):
        return tuple(self.__dict__.setdefault("_boxes", []))

    def createNetworkBox(self, name=None):
        self._scene._mutating(f"createNetworkBox {self.path()}")
        self.networkBoxes()
        box = NetworkBox(self, name or "__netbox%d" % (len(self._boxes) + 1))
        self._boxes.append(box)
        self._scene._undo(f"network box {self.path()}/{box.name()}")
        return box

    def parentNetworkBox(self):
        return next((b for b in self._parent.networkBoxes() if self in b.items()), None)

    def setUserData(self, name, value):
        self._scene._mutating(f"setUserData {self.path()}")
        self._user[name] = value
        self._scene._undo(f"user data {self.path()}")

    def destroyUserData(self, name, must_exist=True):
        self._scene._mutating(f"destroyUserData {self.path()}")
        self._user.pop(name, None)


class StickyNote:
    """hou.StickyNote, as far as its name and words."""

    def __init__(self, network, name):
        self._network, self._name, self._text = network, name, ""

    def name(self):
        return self._name

    def text(self):
        return self._text

    def setText(self, text):
        self._network._scene._mutating(f"setText {self._network.path()}/{self._name}")
        self._text = text
        self._network._scene._undo(f"note text {self._network.path()}/{self._name}")

    def setSize(self, size):
        self._size = size

    def setPosition(self, position):
        self._position = position

    def destroy(self):
        self._network._stickies.remove(self)


class NetworkBox:
    """hou.NetworkBox, as far as its name, words and what is in it."""

    def __init__(self, network, name):
        self._network, self._name, self._comment, self._items = network, name, "", []

    def name(self):
        return self._name

    def comment(self):
        return self._comment

    def setComment(self, text):
        self._comment = text

    def setColor(self, color):
        self._color = color

    def addItem(self, item):
        self._items.append(item)

    def items(self):
        return tuple(self._items)

    def fitAroundContents(self):
        pass

    def destroy(self, destroy_contents=False):
        self._network._boxes.remove(self)


_BASE = ("relativePathTo name path parent sessionId type children allSubChildren node comment position isSelected "
         "inputs input inputConnections outputConnections outputs inputNames outputNames "
         "indirectInputs errors warnings userData userDataDict setInput setFirstInput "
         "setNextInput setNamedInput createNode destroy setName setPosition move "
         "moveToGoodPosition layoutChildren setSelected setComment setUserData "
         "destroyUserData stickyNotes createStickyNote networkBoxes createNetworkBox "
         "parentNetworkBox color setColor setGenericFlag").split()
for _name in _BASE:
    assert f"hou.Node.{_name}" in S.SYMBOLS, _name


class OpNodeBase(NodeBase):
    """What hou.OpNode adds: parameters, cooking, locking."""

    # -- parameters -----------------------------------------------------------------------------
    def parm(self, path):
        head, _, leaf = path.rpartition("/")
        node = self.node(head) if head else self
        if node is None or node._pstate_or_none(leaf) is None:
            return None
        return Parm(node, leaf)

    def parms(self):
        return tuple(self._parm_objects())

    def allParms(self):
        return self.parms()

    def parmTuple(self, name):
        names = tuple(n for n, s in self._parms.items() if s.template == name)
        if not names:                       # one entry of a multiparm, as "value1v"
            for spec in self._spec.get("parms", ()):
                if "#" in spec["name"] and catalog.instance_of(spec["name"], name) is not None:
                    parts = catalog.components(spec, name)
                    names = tuple(p for p in parts if self._pstate_or_none(p) is not None)
        return ParmTuple(self, name, names) if names else None

    def parmTuples(self):
        seen = dict.fromkeys(s.template for s in self._parms.values() if "#" not in s.template)
        return tuple(self.parmTuple(n) for n in seen)

    def updateParmStates(self):
        """Work out what is greyed out and hidden. Nobody measured whether Houdini also marks the scene
        as changed (ASSUMPTIONS W29), so it is counted here and changes nothing."""
        self._scene._asks_the_stage(self, "updateParmStates()")
        self.__dict__["_refreshed"] = self.__dict__.get("_refreshed", 0) + 1
        for state in self._parms.values():
            state.shown_disabled, state.shown_hidden = state.disabled, state.hidden

    def evalParm(self, path):
        parm = self.parm(path)
        if parm is None:
            raise S.OperationFailed(f"no parameter {path} on {self.path()}")
        return parm.eval()

    def setParms(self, parm_dict):
        for name, value in parm_dict.items():
            target = self.parm(name) or self.parmTuple(name)
            if target is None:
                raise S.OperationFailed(f"no parameter {name} on {self.path()}")
            target.set(value)

    # -- links ----------------------------------------------------------------------------------
    def references(self, include_children=True):
        nodes = self._walk() if include_children else [self]
        found = [t for n in nodes for p in n._parm_objects() for t in p._referenced_nodes()]
        return tuple(dict.fromkeys(t for t in found if t is not self))

    def dependents(self, include_children=True):
        mine = set(self._walk()) if include_children else {self}
        out = [n for n in self._scene._all_nodes() if n not in mine
               and any(t in mine for p in n._parm_objects() for t in p._referenced_nodes())]
        if self._scene.world.dependents_include_wires:
            out += [o for o in self.outputs() if o not in out]
        return tuple(out)

    def parmsReferencingThis(self):
        # seen in 22.0.508: a Light LOP lists these settings of its own too, with nothing pointing at it
        own = ("primtype", "treatAsPoint", "treatAsPoint_control", "treatAsPoint_control") \
            if self._category == "Lop" and self._type.split("::")[0] == "light" else ()
        return tuple(p for n in self._scene._all_nodes() for p in n._parm_objects()
                     if p._node is not self and self in p._referenced_nodes()) + tuple(
                         p for p in map(self.parm, own) if p is not None)

    def _looks(self):
        """Colour, comment and the small flags, each only once it was set."""
        d = self.__dict__
        colour = d.get("_color")
        return [pair for pair in (("setColor", colour and tuple(colour)), ("setComment", d.get("_comment")),
                                  ("setGenericFlag", tuple(sorted(d.get("_generic", {}).items())))) if pair[1]]

    def asCode(self, brief=False, recurse=False):
        """Not Houdini's text, but it holds what that one does: a line for each thing about the node, the two flags included."""
        out = ["# Code for %s" % self.path(), "hou_node = hou_parent.createNode(%r, %r)" % (self._type, self._name),
               "hou_node.setPosition(%r)" % (self._pos,), "hou_node.bypass(%r)" % self._bypass,
               "hou_node.setDisplayFlag(%r)" % self._display, "hou_node.setRenderFlag(%r)" % self._render]
        out += ["hou_node.parm(%r).set(%r, %r, %r)" % (n, p.value, p.expression, [(k.frame(), k._value, k._expression) for k in p.keys])
                for n, p in sorted(self._parms.items())]
        out += ["hou_node.setUserData(%r, %r)" % pair for pair in sorted(self._user.items())]
        out += ["hou_node.setInput(%d, hou_parent.node(%r), %d)" % (i, src.name(), at) for i, (src, at) in sorted(self._wires.items())]
        out += ["hou_node.%s(%r)" % (name, look) for name, look in self._looks()]
        for child in self._children if recurse else ():
            out += child.asCode(brief, True).splitlines()
        return "\n".join(out)

    # -- cooking --------------------------------------------------------------------------------
    def isTimeDependent(self, for_last_cook=False):
        if not for_last_cook:
            self._scene._would_cook(self, "isTimeDependent()")
        return self._scene._time_dependent(self, set())

    def needsToCook(self, time=None):
        return self._scene._needs_cook(self)

    def cookCount(self):
        return self._cooks

    def cook(self, force=False, frame_range=()):
        self._scene._explicit_cook(self, force)

    # -- assets ---------------------------------------------------------------------------------
    def childTypeCategory(self):
        return NodeTypeCategory(self._child_category) if self._child_category else None

    def isNetwork(self):
        return self._child_category is not None

    def isSubNetwork(self):
        return self._child_category is not None

    def isInsideLockedHDA(self):
        return self._inside_locked()

    def isLockedHDA(self):
        return self._locked_asset and not self._unlocked and self._matches

    def isEditableInsideLockedHDA(self):
        return False

    def isEditable(self):
        return not self._inside_locked()

    def matchesCurrentDefinition(self):
        if not self._locked_asset:
            raise S.OperationFailed(f"{self.path()} is not a digital asset")
        return self._matches and not self._unlocked

    def isDelayedDefinition(self):
        return self._delayed and not self._synced

    def syncDelayedDefinition(self):
        # the one change allowed while reading: it loads what is already there
        if self._delayed and not self._synced:
            self._scene.syncs.append(self.path())
            self._synced = True
            if self._scene._undo_enabled:
                self._scene._undo_log.append(f"sync {self.path()}")

    def allowEditingOfContents(self, propagate=False):
        self._scene._mutating(f"allowEditingOfContents {self.path()}")
        self._unlocked = True           # still matches until something inside changes
        self.syncDelayedDefinition()
        self._scene._undo(f"unlock {self.path()}")

    def matchCurrentDefinition(self):
        self._scene._mutating(f"matchCurrentDefinition {self.path()}")
        self._unlocked, self._matches = False, True
        self._scene._undo(f"lock {self.path()}")


_OP = ("asCode parm parms allParms parmTuple parmTuples evalParm setParms references dependents "
       "parmsReferencingThis isTimeDependent needsToCook cookCount cook childTypeCategory "
       "updateParmStates isNetwork isSubNetwork isInsideLockedHDA isLockedHDA isEditableInsideLockedHDA "
       "isEditable matchesCurrentDefinition isDelayedDefinition syncDelayedDefinition "
       "allowEditingOfContents matchCurrentDefinition").split()
for _name in _OP:
    assert f"hou.OpNode.{_name}" in S.SYMBOLS, _name


class Flags:
    """Display, render, bypass and template: SOP and LOP nodes (not every node has flags)."""

    def isDisplayFlagSet(self):
        return self._display

    def isRenderFlagSet(self):
        return self._render

    def spareParms(self):
        return tuple(p for p in self.parms() if p.isSpare())

    def isBypassed(self):
        return self._bypass

    def isTemplateFlagSet(self):
        return self._template

    def setDisplayFlag(self, on):
        self._flag("_display", on, exclusive=True)

    def setRenderFlag(self, on):
        self._flag("_render", on, exclusive=True)

    def setTemplateFlag(self, on):
        self._flag("_template", on)

    def bypass(self, on):
        self._flag("_bypass", on)

    def isMaterialFlagSet(self):
        """On a new surface shader. A guess: off on one made inside a subnet of a library."""
        held = self.__dict__.get("_material")
        return held if held is not None else self._type.startswith("mtlxstandard_surface") and self._parent._type != "subnet"

    def setMaterialFlag(self, on):
        self._flag("_material", bool(on))

    def _flag(self, attr, on, exclusive=False):
        self._scene._mutating(f"flag {self.path()}")
        self._check_permission()
        if exclusive and on:
            for sibling in self._parent._children:
                if getattr(sibling, attr):
                    sibling.__dict__[attr] = False
                    self._scene._changed(sibling, f"flag {sibling.path()}")
        self.__dict__[attr] = bool(on)
        self._scene._changed(self, f"flag {self.path()}")
        if self._parent is not None:
            self._scene._changed(self._parent, "inner flag")

    def displayNode(self):
        return next((c for c in self.children() if c._display), None)


def _flagged(cls):
    for name, value in vars(Flags).items():
        if not name.startswith("__"):
            public = not name.startswith("_")
            if not public or f"{cls._hou}.{name}" in S.SYMBOLS:
                setattr(cls, name, value)
    return cls


@S.hou_class("hou.OpNode")
class OpNode(OpNodeBase):
    pass


@_flagged
@S.hou_class("hou.ObjNode")
class ObjNode(OpNodeBase):
    def renderNode(self):
        return next((c for c in self.children() if c._render), None)

    def isObjectDisplayed(self):
        node = self
        while node is not None and node._category == "Object":
            if not node._display:
                return False
            node = node._parent
        return True


@_flagged
@S.hou_class("hou.VopNode")
class VopNode(OpNodeBase):
    pass
