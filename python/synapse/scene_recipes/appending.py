"""What the recipes share: when it is safe to add nodes, and how a plan grows.

Pure. New nodes go in one chain after the displayed node. Existing nodes are
only ever a wire's source.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .contract import BuildPlan, Check, InnerNode, Refusal, SceneFacts, Slot, Unlock

_NOTHING = "Nothing was changed."
#: What ends a chain for the render. A light below one of these isn't in the settings' stage.
RENDER_ENDS = frozenset(("karmarendersettings", "karmarenderproperties", "rendersettings", "renderproduct", "rendervar",
                         "karmastandardrendervars", "usdrender_rop", "usdrender", "karma", "usd_rop"))


@dataclass(frozen=True)
class SceneRecipe:
    id: str
    title: str
    summary: str
    slots: tuple[Slot, ...]
    prepare: Callable[[SceneFacts, Mapping[str, Any]], "BuildPlan | Refusal"]


def base_type(name: str) -> str:
    return name.split("::")[0]


def leaf(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def is_rop(type_name: str) -> bool:
    return base_type(type_name).split("_")[-1] == "rop"


def number(value: float) -> float:
    """Nine digits: exact enough to aim by, and readable in the parameter pane."""
    return float("%.9g" % value) + 0.0      # + 0.0 turns -0.0 into 0.0


def cannot_append(facts: SceneFacts) -> Refusal | None:
    """Why no recipe may add nodes here, or None. Unknown facts refuse."""
    where = facts.parent
    if not facts.parent_exists:
        return Refusal("scene.no_parent", "There is no network at %s." % where,
                       "Name an existing LOP network, such as /stage.")
    if facts.category is None:
        return Refusal("scene.unread", "SYNAPSE could not read what kind of network %s is." % where, _NOTHING)
    if facts.category != "Lop":
        return Refusal("scene.not_lop", "%s is not a LOP network." % where,
                       "Name a LOP network, such as /stage.")
    if facts.editable is None:
        return Refusal("scene.unread", "SYNAPSE could not tell whether %s can be edited." % where, _NOTHING)
    if not facts.editable:
        return Refusal("scene.locked", "%s is inside a locked asset." % where,
                       "Unlock the asset, or name a network outside it.")
    if not facts.display_known:
        return Refusal("scene.unread", "SYNAPSE could not read which node is displayed in %s." % where, _NOTHING)
    if facts.display is None:
        if facts.nodes:
            return Refusal("scene.no_display", "No node is displayed in %s, so it is not clear where to add "
                           "the new nodes." % where, "Set the display flag on the node to continue from.")
        return None
    shown = next((node for node in facts.nodes if node.path == facts.display), None)
    if shown is None or facts.display.rpartition("/")[0] != where.rstrip("/"):
        return Refusal("scene.unread", "SYNAPSE could not read the displayed node %s." % facts.display, _NOTHING)
    if is_rop(shown.type):
        return Refusal("scene.display_rop", "%s is a render node, and nothing can follow it." % leaf(shown.path),
                       "Set the display flag on the node before it.")
    if facts.prims is None:
        return Refusal("scene.unread", "SYNAPSE could not read the stage at %s." % facts.display,
                       "Check that node for errors.")
    return None


def picture_end(facts: SceneFacts) -> "tuple[str, str] | None":
    """The node before the render nodes that end the chain on display, and the first of those. What comes
    after the settings isn't in their picture. A null at the very end counts when a render node is above it."""
    nodes, path, end, seen = {n.path: n for n in facts.nodes}, facts.display, None, set()
    while path in nodes and path not in seen:
        seen.add(path)
        node, kind = nodes[path], base_type(nodes[path].type)
        if kind not in RENDER_ENDS and (kind != "null" or end) or len(node.inputs) != 1:
            break
        index, above, stream = node.inputs[0]
        if index != 0 or stream != 0 or above not in nodes:
            break
        if kind in RENDER_ENDS:
            end = above, path
        path = above
    return end


def _next(base: str, taken: Callable[[str], bool]) -> str:
    """``base``, or the next free number after it, counted as Houdini does: geo1, geo2."""
    stem = base.rstrip("0123456789")
    name, n = base, int(base[len(stem):] or 0)
    while taken(name):
        n += 1
        name = "%s%d" % (stem, n)
    return name


def missing_prim(facts: SceneFacts, path: str) -> Refusal | None:
    prims = facts.prims or ()
    if any(prim.path == path for prim in prims):
        return None
    near = [p.path for p in prims if leaf(p.path).lower() == leaf(path).lower()][:3]
    return Refusal("scene.no_prim", "There is no %s on the displayed stage." % path,
                   "Did you mean %s?" % " or ".join(near) if near else "Name a prim that is on the stage.")


class Chain:
    """A growing plan. Call ``cannot_append`` first."""

    def __init__(self, facts: SceneFacts):
        self.facts = facts
        self.nodes: list[dict] = []
        self.wires: list[dict] = []
        self.checks: list[Check] = []
        self.inner: list[InnerNode] = []
        self.unlocks: list[Unlock] = []
        self.tail: str | None = None
        self._shown: str | None = None          # what stays on display, when the new nodes go before it
        self._terminal: set[str] = set()
        self._names = {leaf(n.path) for n in facts.nodes if n.path.rpartition("/")[0] == facts.parent.rstrip("/")}
        self._prims = {p.path for p in facts.prims or ()}
        if facts.display is not None:
            # A path holds "/", so this id can never equal a new node's name.
            self.tail = facts.display
            self.nodes.append({"id": self.tail, "existing": True, "path": facts.display})

    def path(self, name: str) -> str:
        return name if name.startswith("/") else self.facts.parent.rstrip("/") + "/" + name

    def free(self, base: str, prim_root: str | None = None) -> str:
        """``base``, or ``base`` with the next free number, as a node and as a prim."""
        return _next(base, lambda name: name in self._names or (
            prim_root is not None and prim_root + "/" + name in self._prims))

    def free_prim(self, path: str) -> str:
        return _next(path, self._prims.__contains__)

    def taken(self, name: str, prim_root: str) -> Refusal | None:
        """For a name the artist gave: a clash is theirs to settle."""
        prim = prim_root + "/" + name
        what = self.path(name) if name in self._names else prim if prim in self._prims else None
        return what and Refusal("scene.name_taken", "%s already exists." % what, "Give another name.")

    def add(self, node_type: str, name: str, parms: Mapping[str, Any] | None = None, terminal=False) -> str:
        """Append a node; returns its path. A terminal node branches off and nothing follows it."""
        self.nodes.append({"id": name, "type": node_type, "name": name, "parms": dict(parms or {})})
        self._names.add(name)
        path = self.path(name)
        self.check("node", "%s is in the network" % name, path=path, type=node_type)
        if self.tail is not None:
            self.wires.append({"from": self.tail, "to": name, "input": 0})
            self.check("wire", "%s follows %s" % (name, leaf(self.tail)),
                       source=self.path(self.tail), target=path, input=0)
        if terminal:
            self._terminal.add(name)
        else:
            self.tail = name
        return path

    def go_before(self, above: str, below: str) -> None:
        """The next node goes on the wire from ``above`` to ``below``; ``close`` finishes that."""
        self._shown, self.tail = self.tail, above
        for path in (above, below):
            if path not in [n["id"] for n in self.nodes]:
                self.nodes.append({"id": path, "existing": True, "path": path})

    def close(self, below: str) -> None:
        self.wires.append({"from": self.tail, "to": below})
        self.check("wire", "%s goes on into %s" % (leaf(self.tail), leaf(below)),
                   source=self.path(self.tail), target=below, input=0)

    def check(self, kind: str, says: str, **params) -> None:
        self.checks.append(Check(kind, says, params))

    def finish(self, recipe: str, title: str, values: Mapping[str, Any], still_open=(), chosen=()) -> BuildPlan:
        shown = self._shown or self.tail
        assert shown is not None
        at = self.path(shown)
        self.check("display", "%s is %sdisplayed" % (leaf(shown), "still " if self._shown else ""), path=at)
        # Terminal nodes are left out: cooking a render node renders.
        self.check("no_errors", "The new nodes have no errors",
                   paths=tuple(self.path(n["id"]) for n in self.nodes
                               if not n.get("existing") and n["id"] not in self._terminal))
        if self.facts.prims:
            self.check("kept", "Everything that was on the stage is still there",
                       at=at, prims=tuple(p.path for p in self.facts.prims))
        return BuildPlan(recipe=recipe, title=title, parent=self.facts.parent, values=dict(values),
                         nodes=tuple(self.nodes), connections=tuple(self.wires), display=shown,
                         checks=tuple(self.checks), inner=tuple(self.inner), unlocks=tuple(self.unlocks),
                         still_open=tuple(still_open) + self._left_behind(), chosen=tuple(chosen))

    def _left_behind(self) -> tuple[str, ...]:
        """Existing render nodes on the displayed chain: the new nodes are a new branch."""
        sources = {n.path: [source for _i, source, _o in n.inputs] for n in self.facts.nodes}

        def upstream(path):
            seen, todo = set(), list(sources.get(path, ()))
            while todo:
                path = todo.pop()
                if path not in seen:
                    seen.add(path)
                    todo.extend(sources.get(path, ()))
            return seen

        if self.facts.display is None or self._shown:
            return ()
        chain = upstream(self.facts.display) | {self.facts.display}
        rops = [leaf(n.path) for n in self.facts.nodes if is_rop(n.type) and upstream(n.path) & chain]
        return tuple("%s renders from before the new nodes and will not see them until you rewire it." % name
                     for name in rops)
