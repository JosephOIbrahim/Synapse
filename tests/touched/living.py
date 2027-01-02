"""A stand-in scene with an undo list that works, and with what Houdini 22.0.508 does by itself: the display flag moves to
the last node when its node goes, and a Merge closes up (release probe of January 2)."""
import contextlib
import copy
import re

from synapse.core import undo_record
from synapse.touched import back, wiring


class Living:
    def __init__(self, scene, monkeypatch):
        self.scene, self.hou, self.list, self.redo, self.open = scene, scene.hou, [], [], 0
        wiring.forget()
        undo_record.forget()
        monkeypatch.setattr(undo_record, "watcher", lambda undos: wiring.around(self.hou))
        undos = scene.hou.undos
        for name, value in (("group", self.group), ("disabler", self.quietly), ("undoLabels", lambda: tuple(label for label, _ in reversed(self.list))),
                            ("redoLabels", lambda: tuple(label for label, _ in reversed(self.redo))), ("performUndo", self.undo)):
            monkeypatch.setitem(undos.__dict__, name, value)
        from stand_in import node as N
        destroy, wire = N.NodeBase.destroy, N.NodeBase.setInput

        def gone(node, *args, **kwargs):
            parent, after = node._parent, [n for n in node._parent._children if any(src is node for src, _ in n._wires.values())]
            flags = [flag for flag in ("_display", "_render") if node.__dict__.get(flag) and node._category != "Object"]
            destroy(node, *args, **kwargs)
            for other in after:
                self.close(other)
            for flag in flags if parent._children else ():
                parent._children[-1].__dict__[flag] = True

        def wired(node, index, item, output=0):
            wire(node, index, item, output)
            self.close(node)
        rename = N.NodeBase.setName

        def named(node, name, *args, **kwargs):
            """Whatever names the node has its new name from here on, and says nothing of it: the code of what is wired to it
            does in 22.0.508, and references to it are taken to."""
            old = node.name()
            rename(node, name, *args, **kwargs)
            for other in self.scene._all_nodes():
                for key, parm in other._parms.items():
                    for slot in ("value", "expression"):
                        text = getattr(parm, slot)
                        new = re.sub(r"\.\./%s(?=[/\"'])" % re.escape(old), "../" + node.name(), text) if isinstance(text, str) and other._parent is node._parent else text
                        if new != text:
                            setattr(parm, slot, new)
                            self.quiet.add(other.sessionId())
        self.quiet = set()
        monkeypatch.setattr(N.NodeBase, "setName", named)
        monkeypatch.setattr(N.NodeBase, "destroy", gone)
        monkeypatch.setattr(N.NodeBase, "setInput", wired)
        self.ears, self.deaf = {}, False        # session id -> who wants to hear of the node. ``deaf``: no event comes through
        monkeypatch.setitem(self.hou.__dict__, "nodeEventType", type("nodeEventType", (), {"ParmTupleChanged": 1, "ChildCreated": 2}))
        monkeypatch.setattr(N.NodeBase, "addEventCallback",
                            lambda node, kinds, call: self.ears.setdefault(node.sessionId(), []).append(call), raising=False)

    @staticmethod
    def own(node):
        """All there is to a node by itself, its children's names included."""
        d = node.__dict__
        return (d["_name"], d.get("_bypass"), d.get("_display"), d.get("_render"), tuple((i, id(s), o) for i, (s, o) in sorted(d["_wires"].items())), tuple(node._looks()),
                tuple(id(c) for c in d["_children"]), tuple((k, p.value, p.expression) for k, p in sorted(d["_parms"].items())))

    @contextlib.contextmanager
    def telling(self):
        """Every node that is another one afterwards says so, as Houdini's events do."""
        was = {n.sessionId(): self.own(n) for n in self.scene._all_nodes() if n.sessionId() in self.ears}
        self.quiet.clear()
        try:
            yield
        finally:
            for node in () if self.deaf else self.scene._all_nodes():
                id_ = node.sessionId()
                if id_ in was and was[id_] != self.own(node) and id_ not in self.quiet:
                    for call in self.ears[id_]:
                        call(node=node)

    @staticmethod
    def close(node):
        if node._type.startswith("merge"):
            node.__dict__["_wires"] = dict(enumerate(node._wires[i] for i in sorted(node._wires)))

    # -- the undo list
    def keep(self):
        return [(n, {**n.__dict__, "_wires": dict(n._wires), "_children": list(n._children), "_user": dict(n._user),
                     "_parms": {k: copy.copy(p) for k, p in n._parms.items()}}) for n in self.scene._all_nodes()]

    def put(self, kept):
        for node, was in kept:
            node.__dict__.clear()
            node.__dict__.update({**was, "_wires": dict(was["_wires"]), "_children": list(was["_children"]), "_user": dict(was["_user"]),
                                  "_parms": {k: copy.copy(p) for k, p in was["_parms"].items()}})

    @contextlib.contextmanager
    def group(self, label):
        was = self.keep() if not self.open else None
        self.open += 1
        try:
            with self.telling():
                yield
        finally:
            self.open -= 1
            if not self.open:
                self.list.append((label, was))
                del self.redo[:]

    @contextlib.contextmanager
    def quietly(self):
        """No step, but the events come."""
        with self.telling():
            yield

    def undo(self):
        label, was = self.list.pop()
        self.redo.append((label, self.keep()))
        with self.telling():
            self.put(was)

    def again(self):
        label, was = self.redo.pop()
        self.list.append((label, self.keep()))
        with self.telling():
            self.put(was)

    # -- who works
    @contextlib.contextmanager
    def artist(self, label="Change"):
        with self.scene.building(), self.group(label):
            yield

    @contextlib.contextmanager
    def synapse(self, label="SYNAPSE: something"):
        with self.scene.building(), wiring.around(self.hou), self.group(label):
            yield

    def look(self):
        """Everything there is, by session id, without where it lies and without SYNAPSE's records."""
        def source(item):
            return item.sessionId() if hasattr(item, "sessionId") else item.path()
        return {n.sessionId(): (n.name(), n._parent and n._parent.sessionId(), tuple((i, source(s), o) for i, (s, o) in sorted(n._wires.items())),
                                n.__dict__.get("_bypass"), (n.__dict__.get("_display"), n.__dict__.get("_render")),
                                tuple((k, p.value, p.expression) for k, p in sorted(n._parms.items()) if p.value != p.default or p.expression))
                for n in self.scene._all_nodes()}

    def take(self):
        """What the yes does, without settings."""
        with self.scene.building():
            plan = back.plan(self.hou, None, back.OPENED)
            plan.items.clear()
            if plan.any:
                back.do(plan, self.hou)
        return plan.rest

    def why(self, plan=None):
        return dict((plan or wiring.plan(self.hou)).left)
