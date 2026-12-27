"""One dive question, read on Houdini's main thread: which node and setting were meant, then the answer.

The panel and the ``houdini_dive`` tool both ask here, so both understand a name the same way.
Nothing is changed, and nothing cooks unless the caller passes a budget that says it may. When a
name fits several things the reply is a list to choose from, never a pick.
"""
from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional, Tuple

from synapse.dive.facts import CANNOT_TELL, CHANGED, CREATED, NEEDS_COOK, NOT_FOUND, OPAQUE, UNKNOWN, Budget

KINDS = ("trace", "why", "reach", "model", "who")
_MOST = 9


@dataclass(frozen=True)
class Reply:
    """Either an ``answer``, a list to ``choose`` from, or words that say why there is none."""
    kind: str
    answer: Any = None
    stage: bool = False
    setting_of: str = ""                    # the node, when the answer is about one of its settings
    says: str = ""
    choose: str = ""                        # "node" or "what"
    options: Tuple[str, ...] = ()
    note: str = ""                          # said beside the answer
    would_cook: Tuple[str, ...] = field(default=())


class Limit(Budget):
    """A budget that also looks whether the artist ended it, with Esc in Houdini.

    The engine compares its clock with ``seconds`` at every node it reads, which makes that the
    one place that is asked often enough. After a stop it reads as used up."""

    def __init__(self, stopped: Optional[Callable[[], bool]] = None, **more):
        self._stopped, self.was_stopped = stopped, False
        super().__init__(**more)

    @property
    def seconds(self) -> float:
        if not self.was_stopped and self._stopped is not None and self._stopped():
            self.was_stopped = True
        return -1.0 if self.was_stopped else self._seconds

    @seconds.setter
    def seconds(self, value: float) -> None:
        self._seconds = value


def _call(thing: Any, method: str, *args: Any, default: Any = None) -> Any:
    from synapse.dive import walk
    return walk.ask(thing, method, default, *args)


def _spelled(text: str) -> str:
    return re.sub(r"[\s_:-]+", "", text.lower())


_CHANNELS = {"red": "r", "green": "g", "blue": "b"}


def _part(said: str) -> str:
    """"Size X", "x size" and "size in x" as one word, with the axis or the color channel last."""
    words = [w for w in said.lower().split() if w not in ("in", "the", "axis", "channel")]
    if len(words) > 1 and len(words[0]) == 1:
        words = [*words[1:], words[0]]
    return _spelled(" ".join(words))


def settings(node: Any, said: str) -> list:
    """The settings on a node that ``said`` names, by name or by label. One entry for a vector."""
    want, exact, near = _spelled(said), [], []
    groups = _call(node, "parmTuples", default=()) or ()
    for group in groups:
        name = group.name()
        if name == said and not any(_label(g) == want and g.name() != name for g in groups):
            return [group]
        if name.endswith("_control") or "_control_" in name:
            continue                                # the menu beside a USD setting, not the setting
        usd = re.fullmatch(r"xn__(?:inputs)?([A-Za-z]+?)_\w{2,4}", name)
        label = _call(_call(group, "parmTemplate"), "label", default="") or ""
        if want in (_spelled(name), _spelled(usd.group(1)) if usd else ""):
            exact.append(group)
        elif want == _spelled(label):
            near.append(group)
    if not exact and not near:
        want = _part(said)
        for group in _call(node, "parmTuples", default=()) or ():
            label = _spelled(_call(_call(group, "parmTemplate"), "label", default="") or "")
            for parm in group if want and len(group) > 1 else ():
                last = parm.name()[-1:]
                if "%s%s" % (label, last) == want or _spelled(parm.name()) == want:
                    near.append(parm)
            if want in _CHANNELS and len(group) >= 3 and group[0].name()[-1:].lower() == "r":
                near += [parm for parm in group if parm.name()[-1:].lower() == _CHANNELS[want]]
        if near:
            return near
    if not exact and not near:
        for group in _call(node, "parms", default=()) or ():
            if group.name().lower() == said.lower():
                return [group]
    if exact and near and any(_label(g) != want for g in exact):
        return _likelier([*exact, *near])           # "scale" is Uniform Scale's name, and the label of another
    return exact or _likelier(near)


def _label(group: Any) -> str:
    return _spelled(_call(_call(group, "parmTemplate"), "label", default="") or "")


def _likelier(groups: list) -> list:
    """Of settings that share a name, the ones that are no on/off switch, and of those the one that was changed."""
    if len(groups) < 2:
        return groups
    values = [g for g in groups if not str(_call(_call(g, "parmTemplate"), "type", default="")).endswith("Toggle")] or groups
    moved = [g for g in values if any(_call(p, "isAtDefault", default=True) is False for p in (g if hasattr(g, "__iter__") else (g,)))]
    return moved if len(moved) == 1 else values


def pane(node: Any) -> frozenset:
    """Every way ``settings`` would find a setting on this node, spelled without spaces."""
    keys = set()
    for group in _call(node, "parmTuples", default=()) or ():
        name = group.name()
        if name.endswith("_control") or "_control_" in name:
            continue
        label = _spelled(_call(_call(group, "parmTemplate"), "label", default="") or "")
        usd = re.fullmatch(r"xn__(?:inputs)?([A-Za-z]+?)_\w{2,4}", name)
        keys.update((_spelled(name), label, _spelled(usd.group(1)) if usd else ""))
        parts = tuple(group)
        if len(parts) >= 3 and all(p.name()[-1:].lower() == c for p, c in zip(parts, "rgb")):
            keys.update(_CHANNELS)
        for parm in parts if len(parts) > 1 else ():
            keys.update((_spelled(parm.name()), label + parm.name()[-1:].lower() if label else ""))
    return frozenset(keys - {""})


def carried(node: Any) -> Tuple[str, ...]:
    """The attributes and groups on what a geometry node gives, when it is there without a cook."""
    from synapse.dive import trace, walk
    if walk.category(node) == "Object":
        node = walk.result(node).node
    if node is None or walk.category(node) != "Sop" or not walk.cooked(node):
        return ()
    return tuple(trace._names(_call(node, "geometry")))


def _one_parm(group: Any) -> Any:
    """A setting with one number is that number."""
    if not hasattr(group, "parmTemplate") and not hasattr(group, "__len__"):
        return group
    parts = list(group) if not callable(getattr(group, "eval", None)) or hasattr(group, "__len__") else [group]
    return parts[0] if len(parts) == 1 else group


def sliders(node: Any) -> list:
    """The sliders an artist put on a node, or the plain number sliders it came with."""
    from synapse.dive import walk
    own, all_, fresh = [], [], set()
    for parm in _call(node, "parms", default=()) or ():
        template = _call(parm, "parmTemplate")
        kind = str(_call(template, "type", default="")).rpartition(".")[2].lower()
        if kind not in ("float", "int") or walk.hidden(parm, fresh):
            continue
        all_.append(parm)
        if _call(parm, "isSpare", default=False) is True:
            own.append(parm)
    return own or all_


def _is_lop(node: Any) -> bool:
    from synapse.dive import walk
    return walk.category(node) == "Lop"


def _prim_of(node: Any) -> str:
    """The primitive a light, camera or edit node writes, when it names exactly one."""
    for name in ("primpath", "primpattern"):
        parm = _call(node, "parm", name)
        path = str(_call(parm, "evalAsString", default="") or "").strip() if parm is not None else ""
        if re.fullmatch(r"(?:/[\w-]+)+", path):
            return path
    return ""


def _stage_home(hou: Any, network: str) -> Any:
    """The Solaris network the artist is in, or /stage."""
    from synapse.dive import trace
    here = _call(hou, "node", network) if network else None
    for place in (here, _call(here, "parent")):     # the network, or a node in it
        if place is not None and trace._is_lop_network(place):
            return place
    return _call(hou, "node", "/stage")


def read(hou: Any, kind: str, path: str, what: str = "", *, budget: Optional[Budget] = None, network: str = "",
         slider: bool = False, setting: bool = False) -> Reply:
    """``path``: a node, a setting, or for a trace a primitive on the stage. ``setting``: for a trace, ``what`` is a
    setting on the node and not a value it passes on."""
    if kind not in KINDS:
        raise ValueError("ask must be trace, why, reach, model or who")
    budget = budget if budget is not None else Budget()
    path = path.strip().rstrip("/") if path.strip() != "/" else "/"
    node = _call(hou, "node", path)
    if kind == "model":
        return _model(hou, node, path, what, budget)
    if kind == "who":
        return _who(hou, node, path, what, budget, network)
    if node is None:
        parm = _call(hou, "parm", path) or _call(hou, "parmTuple", path)
        if parm is not None:
            return _of_setting(hou, kind, parm, budget)
        if kind != "trace" or not path.startswith("/"):
            return Reply(kind, says="There is no node or setting at %s." % path, choose="node")
        return _trace_prim(hou, path, what, budget, network)
    if kind == "trace" and setting:
        parm, _note, reply = _named(kind, node, what)
        if reply:
            return reply
        if parm is not None:
            return _of_setting(hou, kind, parm, budget)
    reply = {"trace": _trace, "why": _why, "reach": _reach}[kind](hou, node, what, budget, network, slider)
    if kind == "trace" and what and getattr(reply.answer, "state", "") == NOT_FOUND:
        parm, _note, _other = _named(kind, node, what)      # "what drives sizex on box1" means the setting
        if parm is not None:
            return _of_setting(hou, kind, parm, budget)
    return reply


def _of_setting(hou: Any, kind: str, parm: Any, budget: Budget) -> Reply:
    node = parm.node()
    if kind == "trace":
        at = _one_parm(parm)
        path = at.path() if callable(getattr(at, "path", None)) else "%s/%s" % (node.path(), at.name())
        return _done(kind, _engine(kind)(path, "", budget=budget, hou=hou), _is_lop(node), node.path())
    return _done(kind, _engine(kind)(_one_parm(parm), budget=budget, hou=hou), _is_lop(node), node.path())


def _engine(kind: str) -> Callable:
    from synapse.dive import reach, trace, why
    return {"trace": trace.trace, "why": why.why, "reach": reach.reach}[kind]


def _done(kind: str, answer: Any, stage: bool, setting_of: str = "", note: str = "") -> Reply:
    cook = tuple(getattr(answer, "would_cook", ()) or ()) if answer.state == NEEDS_COOK else ()
    return Reply(kind, answer, stage, setting_of, note=note, would_cook=cook)


# -- trace --------------------------------------------------------------------------------

_WHICH = re.compile(r"\d+ prims have .+?: (.+?)\. Which one\?")
_LIGHTING = ("exposure", "intensity", "colortemperature", "material", "focallength", "fstop", "visibility", "purpose")


def _trace_on_stage(hou: Any, at: Any, what: str, budget: Budget) -> Reply:
    answer = _engine("trace")(at, what, budget=budget, hou=hou)
    if answer.state == UNKNOWN and not answer.steps:
        which = next((m for m in map(_WHICH.search, answer.notes) if m), None)
        if which:
            prims = [p for p in re.split(r",\s*", which.group(1)) if p.startswith("/")]
            return Reply("trace", stage=True, choose="node", options=tuple(prims[:_MOST]))
    if answer.state == NOT_FOUND and what.endswith("material"):
        from synapse.dive import material_entries
        shown = at if _is_lop(at) else _call(at, "displayNode")
        why = material_entries.on_the_way(shown) if shown is not None else None
        if why:
            answer = replace(answer, notes=(why, *answer.notes))
    return _done("trace", answer, True)


def _trace_prim(hou: Any, prim: str, what: str, budget: Budget, network: str) -> Reply:
    home = _stage_home(hou, network)
    if home is None:
        return Reply("trace", says="There is no node at %s, and no Solaris network to look for a primitive in." % prim, choose="node")
    return _trace_on_stage(hou, home, "%s %s" % (prim, what), budget)


def _trace(hou: Any, node: Any, what: str, budget: Budget, network: str, _slider: bool) -> Reply:
    from synapse.dive import trace, walk
    if trace._is_lop_network(node) and not _is_lop(node):
        return _trace_on_stage(hou, node, what, budget)
    if _is_lop(node):
        prim = _prim_of(node)
        if prim and not what.startswith("/"):
            # "The exposure on key" is about the light in the picture, so everything below key counts.
            reply = _trace_on_stage(hou, node.parent(), "%s %s" % (prim, what), budget)
            if reply.answer is None or reply.answer.state != NOT_FOUND:
                return reply
            return _done("trace", _engine("trace")(node, "%s %s" % (prim, what), budget=budget, hou=hou), True)
        return _trace_on_stage(hou, node, what, budget)
    if walk.category(node) == "Object" and _spelled(what) in _LIGHTING:
        held = settings(node, what) or settings(node, "light_" + what)
        if held:
            now = str(walk.ask(held[0][0], "evalAsString", "") or "") if len(held) == 1 and len(held[0]) == 1 and not walk.holder(held[0][0]).driven else ""
            return Reply("trace", says="%s on %s is a setting of the object itself%s. SYNAPSE follows light, camera and material values "
                                       "in Solaris." % (what, node.path(), ", and it is %s" % now if now else ""))
    return _done("trace", _engine("trace")(node, what, budget=budget, hou=hou), False)


# -- why and reach --------------------------------------------------------------------------

def _named(kind: str, node: Any, what: str, hou: Any = None, budget: Optional[Budget] = None, network: str = ""):
    """``(setting, note, reply)``: the setting meant, or a list to choose from. With ``hou``, a node inside that is
    called so is answered about, never the one around it."""
    found = settings(node, what)
    if len(found) == 1:
        return _one_parm(found[0]), "", None
    if found:
        return None, "", Reply(kind, choose="what", options=tuple("%s/%s" % (node.path(), g.name()) for g in found[:_MOST]))
    near: list = []
    inside, closed = called(hou, node, what, near) if hou is not None else ((), "")   # "the lift in rig_a" is a node in it, at any depth
    if len(inside) == 1:
        reply = read(hou, kind, inside[0], budget=budget, network=network)
        if closed:                                  # there may be another one of that name
            reply = replace(reply, note=" ".join(x for x in (reply.note, "Not looked into for another %s: %s." % (what, closed)) if x))
        return None, "", reply
    if inside:
        return None, "", Reply(kind, choose="node", options=inside[:_MOST], says="Not looked into: %s." % closed if closed else "")
    if near:                                        # "the lift" may be no_lift. It's asked, never taken
        return None, "", Reply(kind, choose="node", options=tuple(near[:_MOST]), says=(
            "There is no node called %s in %s." % (what, node.path()) if not closed else
            "There is no node called %s in what Houdini has loaded of %s. Not looked into: %s." % (what, node.path(), closed)))
    if closed:
        return None, "", Reply(kind, says="There is no setting called %s on %s, and no node called that in what Houdini has loaded of it. "
                                          "Not looked into: %s." % (what, node.name(), closed))
    if hou is not None and _call(node, "children"):
        return None, "", Reply(kind, says="There is no setting and no node called %s in %s." % (what, node.path()))
    return None, "There is no setting called %s on %s, so all of %s was looked at." % (what, node.name(), node.name()), None


#: The nodes one search by name looks at. A scene with more than this is said to be read in part.
_SEARCHED = 20000


def called(hou: Any, top: Any, name: str, near: Optional[list] = None) -> tuple:
    """``called_in_pieces`` in one go."""
    pieces = called_in_pieces(hou, top, name, near)
    while True:
        try:
            next(pieces)
        except StopIteration as done:
            return done.value


def called_in_pieces(hou: Any, top: Any, name: str, near: Optional[list] = None, rest: Any = tuple, left: Any = lambda: 1.0) -> Any:
    """``(paths, what was not looked into)``: the nodes called ``name`` below ``top``, or in the whole scene for None,
    nearest the top first. It goes into locked assets, which the list a line is read against leaves out. With ``near``,
    "wrangle" finds wrangle1 too, and the names that hold the word in another way ("no_lift") are put in that list.
    A generator: it pauses whenever ``rest()`` says so, and stops when ``left()`` seconds are gone."""
    from synapse.server import deep_path
    want = name.strip().lower()
    if not re.fullmatch(r"[a-z_][\w.-]*", want):
        return (), ""
    opener, found, numbered, seen = deep_path.Opener(hou), [], [], 0
    queue = deque([top] if top is not None else [n for n in (_call(hou, "node", p) for p in ("/obj", "/stage", "/mat", "/out")) if n is not None])
    while queue:
        for child in opener.children(queue.popleft()):
            yield from rest()
            seen += 1
            if left() <= 0:
                return tuple(found or numbered), "the nodes after the first %d, for lack of time" % seen
            if seen > _SEARCHED:
                return tuple(found or numbered), "the nodes after the first %d" % _SEARCHED
            if child.name().lower() == want:
                found.append(child.path())
            elif near is not None and re.sub(r"\d+$", "", child.name().lower()) == want:
                numbered.append(child.path())       # "the wrangle in geo1" is wrangle1
            elif near is not None and want in re.split(r"[_.-]|\d+", child.name().lower()):
                near.append(child.path())
            queue.append(child)
    return tuple(found or numbered), deep_path.closed_line(opener.closed)


def _why(hou: Any, node: Any, what: str, budget: Budget, _network: str, _slider: bool) -> Reply:
    parm, note, reply = _named("why", node, what, hou, budget, _network) if what else (None, "", None)
    if reply:
        return reply
    answer = _engine("why")(parm if parm is not None else node, budget=budget, hou=hou)
    return _done("why", answer, _is_lop(node), node.path() if parm is not None else "", note)


def _reach(hou: Any, node: Any, what: str, budget: Budget, _network: str, slider: bool) -> Reply:
    parm, note, reply = _named("reach", node, what, hou, budget, _network) if what else (None, "", None)
    if reply:
        return reply
    if parm is None and slider and not what:
        rows = sliders(node)
        if len(rows) == 1:
            parm = rows[0]
        elif 1 < len(rows) <= _MOST:
            return Reply("reach", choose="what", options=tuple(p.path() for p in rows))
        else:
            note = "%s has %s sliders, so all of %s was looked at. Name one to see only that." % (
                node.name(), len(rows) or "no", node.name())
    answer = _engine("reach")(parm if parm is not None else node, budget=budget, hou=hou)
    return _done("reach", answer, _is_lop(node), node.path() if parm is not None else "", note)


# -- who ------------------------------------------------------------------------------------

def _who(hou: Any, node: Any, path: str, what: str, budget: Budget, network: str) -> Reply:
    """Who touched it. On the stage the value is traced to the setting that holds it, and that setting is asked
    about. Nothing here cooks, whatever the budget would allow."""
    from synapse.dive import trace
    if node is None:
        parm = _call(hou, "parm", path) or _call(hou, "parmTuple", path)
        if parm is not None:
            return _asked_who(hou, parm.node(), parm.name())
        if not path.startswith("/") or _stage_home(hou, network) is None:
            return Reply("who", says="There is no node or setting at %s." % path, choose="node")
        if not what:
            return Reply("who", says="Name a value on %s, such as exposure." % path, choose="node")
        return _who_on_stage(hou, _trace_prim(hou, path, what, budget, network), None, path, what, [])
    if not what:
        answer = _touched(hou, node, "")
        if _is_lop(node) and _prim_of(node):
            answer = replace(answer, unknown=(*answer.unknown, "This is about what %s itself holds. Nodes further down can "
                                                               "change what you see." % node.name()))
        return _done("who", answer, _is_lop(node))
    own = settings(node, what)
    if trace._is_lop_network(node) and not _is_lop(node):
        return _who_on_stage(hou, _trace_on_stage(hou, node, what, budget), None, path, what, [])
    if _is_lop(node) and _prim_of(node) and not what.startswith("/"):
        prim = _prim_of(node)
        reply = _trace_on_stage(hou, node.parent(), "%s %s" % (prim, what), budget)
        if not own or reply.choose or getattr(reply.answer, "state", "") != NOT_FOUND:
            return _who_on_stage(hou, reply, node, prim, what, own)
    if len(own) > 1:
        return Reply("who", choose="what", options=tuple("%s/%s" % (node.path(), g.name()) for g in own[:_MOST]))
    if not own:
        if _is_lop(node):                           # no setting here: it may be a value of something on the stage
            reply = _trace_on_stage(hou, node, what, budget)
            if reply.choose or getattr(reply.answer, "state", NOT_FOUND) != NOT_FOUND:
                return _who_on_stage(hou, reply, None, node.path(), what, [])
        return _done("who", _touched(hou, node, what), _is_lop(node))
    return _asked_who(hou, node, _one_parm(own[0]).name())


def _touched(hou: Any, node: Any, setting: str) -> Any:
    from synapse.touched import read as touched
    return touched.who(node, setting, hou)


def _asked_who(hou: Any, node: Any, setting: str) -> Reply:
    return _done("who", _touched(hou, node, setting), _is_lop(node), node.path())


def _who_on_stage(hou: Any, traced: Reply, node: Any, prim: str, what: str, own: list) -> Reply:
    """``traced``: where the value comes from. ``node``: the node that was named, if one was, and ``own``
    the settings on it that the words fit."""
    from synapse.touched import read as touched
    if traced.choose:
        return replace(traced, kind="who")
    answer = traced.answer
    steps = list(getattr(answer, "steps", ()) or ())
    tells = [s for s in steps if s.did in (CREATED, CHANGED, OPAQUE)]
    decides = tells[-1] if tells and steps[0].did != CANNOT_TELL else None
    value = "%s on %s" % (touched.safe(what), touched.safe(prim, 200))
    if decides is not None and decides.setting:
        parm = _call(hou, "parm", decides.setting) or _call(hou, "parmTuple", decides.setting)
        if parm is not None:
            found = _touched(hou, parm.node(), parm.name())
            if node is None or parm.node().path() != node.path():
                found = replace(found, says="%s is set by %s. %s" % (value[:1].upper() + value[1:], touched.safe(parm.node().name()), found.says))
            return _done("who", found, True, parm.node().path())
    if answer is None:
        why = traced.says or "SYNAPSE can't tell where %s comes from." % value
    elif answer.state == NEEDS_COOK:
        why = "Houdini hasn't worked the stage out, and this question doesn't cook it, so I can't tell which setting %s comes from." % value
    elif answer.state == NOT_FOUND:
        why = "There is no %s that SYNAPSE can find." % value
    elif decides is None:
        why = "SYNAPSE can't tell where %s comes from." % value
    else:
        why = "%s is set by %s, but the setting that holds it can't be named." % (value[:1].upper() + value[1:], touched.safe(_name_of(decides.path)))
    held = (_call(hou, "node", decides.path) if decides is not None else None) or node
    rows: tuple = ()
    if held is not None:
        there = _touched(hou, held, _one_parm(own[0]).name() if len(own) == 1 and held is node else "")
        why, rows = "%s What the records on %s say, which may not be about this value: %s" % (why, touched.safe(held.name()), there.says), there.rows
    return _done("who", touched.Touched(touched.CANNOT_TELL, why, rows, path=held.path() if held is not None else prim), True)


def _name_of(path: str) -> str:
    return path.rstrip("/").rpartition("/")[2]


# -- models ---------------------------------------------------------------------------------

def _model(hou: Any, node: Any, path: str, what: str, budget: Budget) -> Reply:
    """``what``: "scene" for every node that uses a model, "expects" for what the file wants, "" for
    whether it fits. A node that uses none is looked into, and then the scene around it."""
    from synapse.dive import model
    if node is None:
        parm = _call(hou, "parm", path)
        node = parm.node() if parm is not None else None
    if node is None:
        return Reply("model", says="There is no node at %s." % path, choose="node")
    if what == "scene":
        return _done("model", model.scene(node, budget, hou), False)
    note = ""
    if model.kind_of(node) is None:
        found, whole = _users(node, budget, hou)
        if not found and path != "/":
            note = "%s uses no model file." % node.name()
            found, whole = _users(_call(hou, "node", "/"), budget, hou)
        if len(found) != 1:
            none = ("No node in this scene uses a model file." if whole else
                    "No node that uses a model file was found before the search stopped at its limit, so there may be one further down.")
            return Reply("model", says=" ".join(p for p in (note, "" if found else none) if p),
                         choose="node" if found else "", options=tuple(n.path() for n in found[:_MOST]))
        node = found[0]
        if not whole:
            note = "The search stopped at its limit, so other nodes may use a model too."
        elif note:
            note = "%s The only node in the scene that does is %s." % (note, node.path())
        budget.used_nodes = 0                       # the search is done, and the check is a few nodes
    return _done("model", model.check(node, budget, hou, what == "expects"), False, note=note)


def _users(root: Any, budget: Budget, hou: Any) -> Tuple[list, bool]:
    from synapse.dive import model, walk
    found: list = []
    try:
        for node in model.users(root, walk.Meter(budget), hou):
            found.append(node)
    except walk.OverBudget:
        return found, False
    return found, True


__all__ = ["KINDS", "Limit", "Reply", "read", "settings", "sliders"]
