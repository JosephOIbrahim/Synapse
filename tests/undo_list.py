"""A small scene with an undo list that behaves as Houdini's does.

- Groups merge into the outermost one, which names the step.
- A group with no write in it adds nothing.
- A write outside every group is a step of its own.
- A write under ``disabler()`` adds none, and ``areEnabled()`` is False meanwhile.
- A new step empties the redo list. Undo or redo inside a group is refused.

Redoing the creation of a node gives it back as it was when it was undone, what was written
outside the list included (measured in 22.0.508, scripts/first_five_probe.py F7 and F8).
"""
from contextlib import contextmanager
from types import SimpleNamespace


class UndoList:
    def __init__(self):
        self._undo, self._redo, self._open = [], [], None
        self._depth = self._off = 0
        self.on = True

    def areEnabled(self): return self.on and not self._off
    def undoLabels(self): return tuple(label for label, _ in reversed(self._undo))
    def redoLabels(self): return tuple(label for label, _ in reversed(self._redo))

    @contextmanager
    def group(self, label):
        self._depth += 1
        if self._depth == 1:
            self._open = (label, [])
        try:
            yield
        finally:
            self._depth -= 1
            if not self._depth:
                step, self._open = self._open, None
                if step[1]:
                    self._add(step)

    @contextmanager
    def disabler(self):
        self._off += 1
        try:
            yield
        finally:
            self._off -= 1

    def _add(self, step):
        self._undo.append(step)
        self._redo.clear()

    def write(self, label, do, back):
        do()
        if not self.areEnabled():
            return
        if self._open is not None:
            self._open[1].append((do, back))
        else:
            self._add((label, [(do, back)]))

    def put(self, owner, key, value, label="Change"):
        """Set one attribute of an item, as one write."""
        old = getattr(owner, key)
        self.write(label, lambda: setattr(owner, key, value), lambda: setattr(owner, key, old))

    def _step(self, source, target, which):
        if self._depth:
            raise RuntimeError("Cannot undo within an undo group")
        label, writes = source.pop()
        for do, back in (reversed(writes) if which else writes):
            (back if which else do)()
        target.append((label, writes))

    def performUndo(self): self._step(self._undo, self._redo, True)
    def performRedo(self): self._step(self._redo, self._undo, False)


class Color:
    def __init__(self, rgb=(0.8, 0.8, 0.8)): self._rgb = tuple(rgb)
    def rgb(self): return self._rgb


class _Item:
    """What a node, a box and a note share."""
    def __init__(self, hou, parent, name):
        self._hou, self._parent, self._name = hou, parent, name
        self._pos, self._size, self._color, self._box = (0.0, 0.0), (1.0, 0.3), Color(), None

    def _put(self, key, value): self._hou.undos.put(self, key, value)
    def name(self): return self._name
    def position(self): return self._pos
    def setPosition(self, spot): self._put("_pos", tuple(spot))
    def size(self): return self._size
    def setSize(self, size): self._put("_size", tuple(size))
    def color(self): return self._color
    def setColor(self, color): self._put("_color", color)
    def parentNetworkBox(self): return self._box

    def _listed(self, items, there, label):
        def add(): items.append(self)
        def drop(): items.remove(self)
        self._hou.undos.write(label, *((add, drop) if there else (drop, add)))


class Box(_Item):
    _comment = ""

    def comment(self): return self._comment
    def setComment(self, text): self._put("_comment", text)
    def items(self): return [n for n in self._parent._nodes if n._box is self]
    def addItem(self, node): node._put("_box", self)

    def fitAroundContents(self):
        xs, ys = zip(*(n._pos for n in self.items()))
        self.setPosition((min(xs) - 1, min(ys) - 1))
        self.setSize((max(xs) - min(xs) + 3, max(ys) - min(ys) + 3))

    def destroy(self, destroy_contents=False): self._listed(self._parent._boxes, False, "Delete")


class Note(_Item):
    _text = ""

    def text(self): return self._text
    def setText(self, text): self._put("_text", text)
    def destroy(self): self._listed(self._parent._notes, False, "Delete")


class Node(_Item):
    _ids = iter(range(1, 10 ** 9))

    def __init__(self, hou, parent, name, kind, context, inside):
        super().__init__(hou, parent, name)
        self._kind, self._context, self._inside = kind, context, inside
        self._id, self._inputs, self._data = next(self._ids), (), {}
        self._nodes, self._boxes, self._notes = [], [], []

    def path(self): return (self._parent.path() if self._parent else "") + "/" + self._name
    def parent(self): return self._parent
    def sessionId(self): return self._id
    def isNetwork(self): return bool(self._inside)
    def isEditable(self): return True
    def isLockedHDA(self): return False
    def isInsideLockedHDA(self): return False
    def cookCount(self): return 0
    def geometry(self): return None
    def children(self): return tuple(self._nodes)
    def networkBoxes(self): return tuple(self._boxes)
    def stickyNotes(self): return tuple(self._notes)
    def childTypeCategory(self): return SimpleNamespace(name=lambda: self._inside)
    def displayNode(self): return self._nodes[0] if self._nodes else None
    def userData(self, key): return self._data.get(key)
    def userDataDict(self): return dict(self._data)
    def setUserData(self, key, value): self._put("_data", {**self._data, key: value})

    def type(self):
        return SimpleNamespace(name=lambda: self._kind, description=lambda: self._kind.title(),
                               category=lambda: SimpleNamespace(name=lambda: self._context),
                               maxNumInputs=lambda: 4, maxNumOutputs=lambda: 1)

    def createNode(self, kind, name=None):
        node = Node(self._hou, self, name or kind + "1", kind, self._inside, "Sop" if kind == "geo" else "")
        self._hou.undos.write("Create Node", lambda: self._nodes.append(node), lambda: self._nodes.remove(node))
        return node

    def createNetworkBox(self, name): return self._new(Box, name, self._boxes)
    def createStickyNote(self, name): return self._new(Note, name, self._notes)

    def _new(self, kind, name, items):
        item = kind(self._hou, self, name)
        item._listed(items, True, "Create")
        return item

    def destroy(self): self._listed(self._parent._nodes, False, "Delete")

    def setInput(self, index, source, output=0):
        self._put("_inputs", (*self._inputs[:index], source, *self._inputs[index + 1:]))

    def inputs(self): return self._inputs
    def outputs(self): return tuple(n for n in self._parent._nodes if self in n._inputs)
    def inputAncestors(self): return ()

    def inputConnections(self):
        return [SimpleNamespace(inputNode=lambda n=n: n, inputIndex=lambda i=i: i,
                                outputNode=lambda: self, outputIndex=lambda: 0)
                for i, n in enumerate(self._inputs)]


class Hou:
    """``hou``, as far as making nodes and tidying them needs it."""
    class Error(Exception):
        pass

    Color, Vector2 = Color, tuple
    updateMode = SimpleNamespace(AutoUpdate="auto", OnMouseUp="mouse up", Manual="manual")

    def updateModeSetting(self): return self._mode
    def setUpdateMode(self, mode): self.undos.put(self, "_mode", mode, "Change Update Mode")       # a step, as in 22.0.508

    def __init__(self):
        self._mode = "auto"
        self.undos, self.hipFile = UndoList(), SimpleNamespace(clear=self._start)
        self._start()

    def _start(self, suppress_save_prompt=True):
        self.undos.__init__()
        self.roots = {name: Node(self, None, name, name, "Manager", inside)
                      for name, inside in (("obj", "Object"), ("stage", "Lop"))}

    def node(self, path):
        first, *rest = path.strip("/").split("/")
        found = self.roots.get(first)
        for name in rest:
            found = next((n for n in found._nodes if n._name == name), None) if found else None
        return found

    def picture(self):
        """Everything in the scene that an artist, or a saved file, would show."""
        def seen(node):
            return {"at": node._pos, "color": node._color.rgb(), "data": dict(node._data),
                    "in": [n.path() for n in node._inputs], "box": node._box and node._box._name,
                    "boxes": [(b._name, b._comment, b._pos, b._size) for b in node._boxes],
                    "notes": [(n._name, n._text, n._pos) for n in node._notes],
                    "nodes": {n._name: seen(n) for n in node._nodes}}
        return {name: seen(node) for name, node in self.roots.items()}
