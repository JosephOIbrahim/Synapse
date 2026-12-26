"""Who uses a slider that has nothing to show itself, as one on a control null.

    readers_of(node, parms, hou, meter) -> Readers

A null in /obj makes no picture. What it changes is wherever its settings are read: a wrangle in one
object, a light on the stage, an object parented to it. ``why`` asks here for those places and then
looks at the way from each of them to what is seen. A control that only drives another control is
followed on to where that one is read.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Tuple

from . import walk
from .code_refs import only_in_a_comment
from .scene_code import SceneCode
from .walk import ask

_MOST = 200                             # controls that drive controls, followed one after the other


@dataclass(frozen=True)
class User:
    """One place that uses the change. ``unsure`` says why it may not."""
    node: Any
    parm: Any = None                    # the setting that reads it, None when the node takes it by a wire
    unsure: str = ""

    @property
    def path(self) -> str:
        return (self.parm or self.node).path()


@dataclass
class Readers:
    users: List[User] = field(default_factory=list)
    maybe: List[Tuple[str, str]] = field(default_factory=list)  # (setting, why it can't be told)
    ends: List[str] = field(default_factory=list)   # controls that read it and that nothing reads
    missed: str = ""                                # code that was not read


def is_control(node: Any) -> bool:
    """A null object: its transform and its sliders do nothing until something takes them."""
    return walk.category(node) == "Object" and walk.type_name(node) == "null"


def _passes_on(user: User) -> bool:
    """Whether what reads it is only one more slider, on a null or an object."""
    return is_control(user.node) or user.parm is not None and walk.is_added(user.parm) and \
        (walk.type_name(user.node) == "null" or walk.category(user.node) == "Object")


def readers_of(node: Any, parms: List[Any], hou: Any, meter: walk.Meter) -> Readers:
    code, out = SceneCode(hou, meter), Readers()
    code.read_around(node)
    code.read_all()
    out.missed = code.missed
    seen, todo = {(parms[0] if parms else node).path()}, [(node, list(parms))]
    asked = todo[0]
    while todo and len(seen) < _MOST:
        holder, settings = todo.pop(0)
        fresh = [u for u in _direct(holder, settings, code) if u.path not in seen]
        if not fresh and (holder, settings) != asked:
            out.ends.append((settings[0] if settings else holder).path())
        for user in fresh:
            meter.look(user.node)
            seen.add(user.path)
            if _passes_on(user):
                todo.append((user.node, [user.parm] if user.parm is not None else []))
            else:
                out.users.append(user)
    names = {node.name()} | {p.name() for p in parms} | {ask(ask(p, "tuple"), "name", "") for p in parms}
    try:
        out.maybe = [row for row in code.may_read(names, seen, False)]
        if parms:
            out.maybe += [(path, f"it takes {node.path()}, and which of its settings it reads can't be told")
                          for path in code.takes(node) if path not in seen]
    except walk.OverBudget as limit:
        out.missed = out.missed or f"stopped at the limit: {limit}. Code that works a path out while it runs was not all read"
    return out


def _direct(node: Any, parms: List[Any], code: SceneCode) -> List[User]:
    found = {}

    def add(user: User) -> None:
        if not walk.same(user.node, node) and (user.path not in found or found[user.path].unsure):
            found[user.path] = user
    for parm in code.meter.each(parms or ask(node, "parms", ()) or (), 20):
        for reader in ask(parm, "parmsReferencingThis", ()) or ():
            if not only_in_a_comment(reader, parm):
                add(User(reader.node(), reader))
        if parms:
            for reader, _proof, _sure in code.of_setting(parm):
                add(User(reader.node(), reader))
    if not parms:
        for reader, _proof, _sure in code.of_node(node):
            add(User(reader.node(), reader))
    if not parms or not all(walk.is_added(p) for p in parms):       # its transform goes to its children
        if walk.category(node) == "Object":
            for feed in walk.readers(node):
                if walk.category(feed.node) == "Object":
                    add(User(feed.node))
        for reader in ask(node, "parmsReferencingThis", ()) or ():
            if not any(p.path() == reader.path() for p in (u.parm for u in found.values()) if p is not None):
                add(User(reader.node(), reader, "" if walk.category(node) != "Object" else
                         f"it names {node.path()}, and which of its settings it uses can't be told"))
    return list(found.values())
