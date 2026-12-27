"""Parameters: values, expressions, keyframes, channel references."""
from __future__ import annotations

import math
import re

from . import _strict as S
from .catalog import components, instance_of

_KINDS = {"Float": S.parmTemplateType.Float, "Int": S.parmTemplateType.Int,
          "String": S.parmTemplateType.String, "Toggle": S.parmTemplateType.Toggle,
          "Menu": S.parmTemplateType.Menu, "Ramp": S.parmTemplateType.Ramp,
          "Button": S.parmTemplateType.Button, "Data": S.parmTemplateType.Data}
_SKIP = ("Folder", "Label", "Separator")
# the folder that says how many entries a multiparm has, and the entries it counts
COUNTERS = {
    "numobj": ("enable#", "objpath#", "group#", "expand#"),
    "num_files": ("enable#", "filepath#", "mute#", "timeoffset#", "timescale#"),
    "nummaterials": ("enable#", "primpattern#", "matspecmethod#", "matspecpath#"),
    "materials": ("enable#", "matflag#", "matnode#", "matpath#", "assign#", "geopath#"),
    "numattr": ("enable#", "name#", "class#", "type#", "size#", "value#v", "string#", "default#v"),
    "ptrenames": ("frompt#", "topt#"), "vtxrenames": ("fromvtx#", "tovtx#"),
    "primrenames": ("frompr#", "topr#"), "detailrenames": ("fromdtl#", "todtl#"),
}
_CH = re.compile(r"""\bchs?f?i?\(\s*["']([^"']+)["']\s*\)""")
_ONE_CH = re.compile(r"""^\s*(?:hou\.)?chs?\(\s*["']([^"']+)["']\s*\)\s*$""")
_POINTS = re.compile(r"""\bnpoints\(\s*["']([^"']+)["']\s*\)""")
_TIME = re.compile(r"\$F|\$T\b|\$T$|\$FF|hou\.frame\(|hou\.time\(|@Frame|@Time")


class State:
    """What one parameter holds."""

    def __init__(self, template, spec, component, default):
        self.template, self.spec, self.component = template, spec, component
        self.default = default
        self.value = default
        self.expression = None
        self.came_with = None      # the expression a new node of this type has here
        self.language = S.exprLanguage.Hscript
        self.keys = []
        self.locked = False
        self.disabled = self.hidden = False             # as the rules say now
        self.shown_disabled = self.shown_hidden = False     # as Houdini last worked it out
        self.typed = None          # (frame, value) typed over an animation, gone at another frame
        self.scripted = False      # a script put it there, and then it stays with its frame


def template_default(spec, index):
    default = spec.get("default")
    kind = spec.get("type")
    if isinstance(default, list):
        default = default[index] if index < len(default) else (default[0] if default else None)
    if kind == "Toggle":
        return int(bool(default))
    if kind == "Menu":
        return int(default or 0)
    if kind == "String":
        return default if isinstance(default, str) else ""
    if kind == "Int":
        return int(default or 0)
    if kind == "Float":
        return float(default or 0.0)
    return default


def build(specs, number=1):
    """name -> State for every parameter the catalog lists. Multiparm entries come on demand."""
    out = {}
    for spec in specs:
        if spec["type"] == "Folder" and spec["name"] in COUNTERS:
            out[spec["name"]] = State(spec["name"], {**spec, "type": "Int"}, 0, 1)
            continue
        if spec["type"] in _SKIP or "#" in spec["name"]:
            continue
        for i, name in enumerate(components(spec, spec["name"])):
            out[name] = State(spec["name"], spec, i, template_default(spec, i))
    return out


def multi_instance(specs, name):
    """The State for 'filepath2' from the template 'filepath#', or None."""
    for spec in specs:
        if "#" not in spec["name"] or spec["type"] in _SKIP:
            continue
        parts = components(spec, spec["name"])
        for i, part in enumerate(parts):
            if instance_of(part, name) is not None:
                return State(spec["name"], spec, i, template_default(spec, i))
    return None


class Ramp(S.Strict):
    _hou = "hou.Ramp"

    def __init__(self, keys=(0.0, 1.0), values=(0.0, 1.0), basis=None):
        self._k, self._v = tuple(keys), tuple(values)
        self._b = basis or ("linear",) * len(self._k)

    def keys(self):
        return self._k

    def values(self):
        return self._v

    def basis(self):
        return self._b

    def lookup(self, x):
        if isinstance(self._v[0], (tuple, list)):
            return tuple(float(__import__("numpy").interp(x, self._k, [v[i] for v in self._v]))
                         for i in range(3))
        return float(__import__("numpy").interp(x, self._k, self._v))

    def __eq__(self, other):
        return isinstance(other, Ramp) and (self._k, self._v, self._b) == (other._k, other._v, other._b)

    def __hash__(self):
        return hash((self._k, str(self._v)))


#: What a key set by hand holds as its expression, seen in 22.0.508.
BY_HAND = "bezier()"


@S.hou_class("hou.BaseKeyframe")
class Keyframe(S.Strict):
    """Stands for hou.Keyframe and hou.StringKeyframe."""

    def __init__(self, value=None):
        self._frame, self._value, self._expression, self._language = 1.0, value, None, None

    def frame(self):
        return self._frame

    def setFrame(self, frame):
        self._frame = float(frame)

    def expression(self):
        if self._expression is None:
            raise S.OperationFailed("keyframe has no expression")
        return self._expression

    def setExpression(self, expression, language=None):
        self._expression, self._language = expression, language

    def isExpressionSet(self):
        return self._expression is not None

    # value() and setValue() are hou.Keyframe's, not BaseKeyframe's: added below


def _kf_value(self):
    return self._value


def _kf_set_value(self, value):
    self._value = value


Keyframe.value, Keyframe.setValue = _kf_value, _kf_set_value
Keyframe._hou = "hou.Keyframe"


@S.hou_class("hou.ParmTemplate")
class ParmTemplate(S.Strict):
    def __init__(self, spec, name):
        self._spec, self._name = spec, name

    def name(self):
        return self._name

    def label(self):
        return self._spec.get("label", "")

    def type(self):
        return _KINDS.get(self._spec["type"], S.parmTemplateType.Data)

    def _made_by_a_script(self):
        return "_control_" in self._name

    def numComponents(self):
        return self._spec.get("num_components", 1)

    def conditionals(self):
        """The catalog does not keep grey-out rules, so a test gives its own as "disable_when"."""
        rule = self._spec.get("disable_when")
        return {S.parmCondType.DisableWhen: rule} if rule else {}


@S.hou_class("hou.FloatParmTemplate")
class FloatParmTemplate(ParmTemplate):
    def minValue(self):
        return float(self._spec.get("min", 0.0))

    def maxValue(self):
        return float(self._spec.get("max", 10.0))


class _Menu:
    """What the templates that can have a menu share."""

    def itemGeneratorScript(self):
        """The catalog does not say which menus a script makes. In Solaris those beside a value are."""
        return "import loputils" if self._made_by_a_script() else ""

    def menuItems(self):
        return () if self._made_by_a_script() else tuple(self._spec.get("menu_tokens", ()))

    def menuLabels(self):
        return () if self._made_by_a_script() else tuple(self._spec.get("menu_labels", ()))


@S.hou_class("hou.IntParmTemplate")
class IntParmTemplate(ParmTemplate, _Menu):
    pass


@S.hou_class("hou.StringParmTemplate")
class StringParmTemplate(ParmTemplate, _Menu):
    pass


@S.hou_class("hou.MenuParmTemplate")
class MenuParmTemplate(ParmTemplate, _Menu):
    pass


_TEMPLATES = {"Float": FloatParmTemplate, "Int": IntParmTemplate, "String": StringParmTemplate, "Menu": MenuParmTemplate}


@S.hou_class("hou.Parm")
class Parm(S.Strict):
    def __init__(self, node, name):
        self._node, self._name = node, name

    def __eq__(self, other):
        return isinstance(other, Parm) and other._node is self._node and other._name == self._name

    def __hash__(self):
        return hash((id(self._node), self._name))

    def __repr__(self):
        return f"<hou.Parm {self.path()}>"

    @property
    def _state(self):
        return self._node._pstate(self._name)

    # -- identity -------------------------------------------------------------------------------
    def node(self):
        return self._node

    def name(self):
        return self._name

    def path(self):
        return f"{self._node.path()}/{self._name}"

    def description(self):
        return self._state.spec.get("label", "")

    def parmTemplate(self):
        kind = _TEMPLATES.get(self._state.spec["type"], ParmTemplate)
        return kind(self._state.spec, self._state.template)

    def componentIndex(self):
        return self._state.component

    def tuple(self):
        state = self._state
        if "#" in state.template:
            number = re.search(r"\d+", self._name).group()
            whole = state.template.replace("#", number)
            return self._node.parmTuple(whole)
        names = components(state.spec, state.template)
        return ParmTuple(self._node, state.template, tuple(names))

    # -- reading --------------------------------------------------------------------------------
    def eval(self):
        return self._evaluate(self._node._scene.frame, set())

    def evalAtFrame(self, frame):
        return self._evaluate(float(frame), set())

    def evalAsString(self):
        if self.parmTemplate()._made_by_a_script():       # whether this runs the menu's script isn't measured
            self._node._scene._asks_the_stage(self._node, "evalAsString() on a menu made by a script")
        state, value = self._state, self.eval()
        if state.spec.get("menu_tokens") and state.spec["type"] == "Menu":     # an Int with a menu gives its number
            tokens = state.spec.get("menu_tokens", [])
            return tokens[value] if 0 <= value < len(tokens) else str(value)
        return value if isinstance(value, str) else _text(value)

    def evalAsFloat(self):
        return float(self.eval())

    def evalAsInt(self):
        return int(self.eval())

    def evalAsRamp(self):
        return self.eval()

    def evalAsNode(self):
        return self._node.node(self.evalAsString())

    def unexpandedString(self):
        state = self._state
        if state.spec["type"] != "String":
            raise S.OperationFailed(f"{self.path()} is not a string parameter")
        if state.expression is not None or state.keys:
            raise S.OperationFailed(f"{self.path()} has an expression")
        return state.value

    def rawValue(self):
        state = self._state
        if state.expression is not None:
            return state.expression
        if state.keys:
            key = state.keys[0]
            return key._expression if key._expression is not None else _text(key._value)
        return state.value if isinstance(state.value, str) else _text(state.value)

    def expression(self):
        state = self._state
        if state.expression is not None:
            return state.expression
        if len(state.keys) > 1:                             # seen in 22.0.508, also with two that are alike
            raise S.OperationFailed("Parameter must have exactly one keyframe")
        if state.keys and state.keys[0].isExpressionSet():
            return state.keys[0].expression()
        raise S.OperationFailed(f"{self.path()} has no expression")

    def expressionLanguage(self):
        self.expression()
        return self._state.language

    def keyframes(self):
        state = self._state
        for text, language in [(state.expression, state.language)] + [(k._expression, k._language) for k in state.keys]:
            if text is not None:            # it works the expressions out (docs/SCENE_RECIPES.md)
                self._node._scene._working_out(self, text)
                if language == S.exprLanguage.Python and "stage" in text.lower():
                    self._node._scene._asks_the_stage(self._node, "keyframes()")
        if state.expression is not None and not state.keys:
            key = Keyframe()
            key.setExpression(state.expression, state.language)
            return (key,)
        return tuple(state.keys)

    def menuItems(self):
        self._node._scene._asks_the_stage(self._node, "menuItems()")
        return tuple(self._state.spec.get("menu_tokens", ()))

    def menuLabels(self):
        self._node._scene._asks_the_stage(self._node, "menuLabels()")
        return tuple(self._state.spec.get("menu_labels", ()))

    def isDisabled(self):
        """What the last updateParmStates() found, however long ago that was."""
        return self._state.shown_disabled

    def isPending(self):
        """A value typed over an animation and not keyed, on the frame it was typed at."""
        typed = self._state.typed
        return typed is not None and typed[0] == self._node._scene.frame

    def setPending(self, value):
        """A script's value over an animation, with no key. Seen in 22.0.508: it is back when the frame is."""
        self._writable("setPending")
        self._state.typed = (self._node._scene.frame, value)
        self._state.scripted = True
        self._node._scene._changed(self._node, f"pending {self.path()}")

    def isSpare(self):
        return bool(self._state.spec.get("spare"))

    def overrideTrack(self):
        return None

    def isOverrideTrackActive(self):
        return False

    def containingFolders(self):
        return ()                               # the stand-in's settings are in no tab

    def isHidden(self):
        return self._state.shown_hidden

    def isLocked(self):
        return self._state.locked

    def pressButton(self, arguments=None):
        """Its callback isn't run: only that it can be pressed."""

    def isAtDefault(self, compare_temporary_defaults=True, compare_expressions=False):
        state = self._state
        if state.came_with is not None:         # an expression the node type brings, compared as text or by its value
            return state.expression == state.came_with or not compare_expressions and self.eval() == state.default
        return state.expression is None and not state.keys and state.value == state.default

    def isTimeDependent(self):
        return self._time_dependent(set())

    def isMultiParmInstance(self):
        return "#" in self._state.template

    def multiParmInstancesCount(self):
        # as measured in 22.0.508: it counts parameters, not entries
        owner = self._state.template
        return sum(1 for name, s in self._node._parms.items()
                   if "#" in s.template and owner in (s.spec["name"], s.template))

    # -- references -----------------------------------------------------------------------------
    def _source_text(self):
        state = self._state
        if state.expression is not None:
            return state.expression
        texts = [k._expression for k in state.keys if k._expression is not None]
        if texts:
            return " ".join(texts)
        if isinstance(state.value, str):
            return " ".join(re.findall(r"`([^`]*)`", state.value))
        return ""

    def _resolve(self, path):
        head, _, leaf = path.rpartition("/")
        node = self._node.node(head) if head else self._node
        if node is None or node._pstate_or_none(leaf) is None:
            return None
        return Parm(node, leaf)

    def _referenced_parms(self):
        found = (self._resolve(p) for p in _CH.findall(self._source_text()))
        return [p for p in found if p is not None]

    def _referenced_nodes(self):
        """Nodes named by this parameter: channel references and node paths."""
        nodes = [p._node for p in self._referenced_parms()]
        nodes += [n for n in map(self._node.node, _POINTS.findall(self._source_text())) if n is not None]
        state = self._state
        if state.spec["type"] == "String" and state.expression is None and state.value:
            text = state.value
            key = state.template.lower()
            is_path = text.startswith(("/", "../", "op:")) or "path" in key or "objpath" in key
            if is_path and "`" not in text and "$" not in text:
                target = self._node.node(text[3:] if text.startswith("op:") else text)
                if target is not None:
                    nodes.append(target)
        return nodes

    def getReferencedParm(self):
        """The parameter this one is a plain channel reference to, or itself."""
        state = self._state
        text = state.expression
        if text is None and len(state.keys) == 1:
            text = state.keys[0]._expression
        if text is None and isinstance(state.value, str) and state.value.count("`") == 2 \
                and state.value.startswith("`") and state.value.endswith("`"):
            text = state.value[1:-1]
        found = _ONE_CH.match(text or "")
        target = self._resolve(found.group(1)) if found else None
        return target.getReferencedParm() if target is not None and target != self else self

    def parmsReferencingThis(self):
        return tuple(parm for node in self._node._scene._all_nodes()
                     for parm in node._parm_objects()
                     if parm != self and self in parm._referenced_parms())

    # -- evaluation -----------------------------------------------------------------------------
    def _time_dependent(self, seen):
        state = self._state
        if len(state.keys) > 1 or _TIME.search(self._source_text()):
            return True
        if isinstance(state.value, str) and state.expression is None and _TIME.search(state.value):
            return True
        seen.add((id(self._node), self._name))
        return any(p._time_dependent(seen) for p in self._referenced_parms()
                   if (id(p._node), p._name) not in seen)

    def _evaluate(self, frame, seen):
        key = (id(self._node), self._name)
        if key in seen:
            raise S.OperationFailed(f"recursive reference at {self.path()}")
        seen = seen | {key}
        state = self._state
        kind = state.spec["type"]
        if state.typed is not None and state.typed[0] == frame:
            value = state.typed[1]
        elif state.expression is not None:
            value = self._expr(state.expression, state.language, frame, seen)
        elif state.keys:
            value = self._keyed(frame, seen)
        elif kind == "String":
            value = self._expand(state.value, frame, seen)
        else:
            value = state.value
        if kind == "String":
            return value if isinstance(value, str) else _text(value)
        if kind in ("Int", "Toggle", "Menu"):
            return int(value or 0)
        if kind == "Float":
            return float(value or 0.0)
        return value

    def _keyed(self, frame, seen):
        keys = sorted(self._state.keys, key=lambda k: k.frame())
        before = [k for k in keys if k.frame() <= frame] or keys[:1]
        after = [k for k in keys if k.frame() > frame]
        a = before[-1]
        if a.isExpressionSet() and a._value is None:
            return self._expr(a.expression(), a._language or self._state.language, frame, seen)
        if not after or isinstance(a._value, str):
            return a._value
        b = after[0]
        t = max(0.0, (frame - a.frame()) / (b.frame() - a.frame()))
        return a._value + (b._value - a._value) * t

    def _variables(self, frame):
        hip = self._node._scene.hip_path
        name = hip.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        return {"HIPNAME": name, "HIP": hip.rsplit("/", 1)[0], "OS": self._node.name(),
                "FF": _text(float(frame)), "F": str(int(frame)), "T": _text((frame - 1) / 24.0)}

    def _expand(self, text, frame, seen):
        def backtick(found):
            body = found.group(1)
            one = _ONE_CH.match(body)
            if one:
                target = self._resolve(one.group(1))
                return "" if target is None else _text(target._evaluate(frame, seen))
            try:
                return _text(self._expr(body, S.exprLanguage.Hscript, frame, seen))
            except S.OperationFailed:
                if re.match(r"\s*\w+\s*\(", body):
                    return ""      # a function the stand-in does not speak
                raise S.OperationFailed("Expression stack error")   # seen in 22.0.508 on text that is no expression
        text = re.sub(r"`([^`]*)`", backtick, text)
        variables = self._variables(frame)

        def variable(found):
            name, width = found.group(1), found.group(2)
            if name not in variables:
                return found.group(0)
            return variables[name].zfill(int(width)) if width else variables[name]
        return re.sub(r"\$\{?(HIPNAME|HIP|OS|FF|F|T)(\d?)\}?", variable, text)

    def _expr(self, text, language, frame, seen):
        self._node._scene._working_out(self, text)
        def channel(path, string=False):
            target = self._resolve(path)
            if target is None:
                return "" if string else 0.0
            return target._evaluate(frame, seen)
        names = {"ch": channel, "chs": lambda p: channel(p, True), "chf": channel,
                 "sin": lambda d: math.sin(math.radians(d)),
                 "cos": lambda d: math.cos(math.radians(d)),
                 "abs": abs, "min": min, "max": max, "floor": math.floor, "fit": _fit,
                 "npoints": self._npoints}
        if language == S.exprLanguage.Python:
            module = type("h", (), {"ch": staticmethod(channel), "frame": staticmethod(lambda: frame),
                                    "pwd": staticmethod(lambda: self._node)})
            names["hou"] = module
        else:
            variables = self._variables(frame)
            text = re.sub(r"\$(FF|F|T)\b", lambda m: variables[m.group(1)], text)
            text = re.sub(r"\bif\s*\(", "if_(", text)         # HScript's if(condition, one, other)
            names["if_"] = lambda condition, one, other: one if condition else other
        try:
            return eval(text, {"__builtins__": {}}, names)  # test-authored expressions only
        except S.OperationFailed:
            raise
        except Exception as error:
            raise S.OperationFailed(f"cannot evaluate '{text}': {error}")

    def _npoints(self, path):
        """The number of points of another node, which cooks it."""
        geo = self._node._scene._pull(self._node.node(path))
        return 0 if geo is None else geo.count("point")

    # -- writing --------------------------------------------------------------------------------
    def _writable(self, what):
        self._node._scene._mutating(f"{what} {self.path()}")
        self._node._check_permission()
        if self._state.locked:
            raise S.PermissionError(f"{self.path()} is locked")

    def set(self, value):
        self._writable("set")
        state = self._state
        kind = state.spec["type"]
        if isinstance(value, Parm):
            value = f"`ch(\"{value.path()}\")`" if kind == "String" else None
            if value is None:
                raise S.OperationFailed("use setExpression to reference a parameter")
        if state.spec.get("menu_tokens") and kind in ("Menu", "Int") and isinstance(value, str):
            tokens = state.spec.get("menu_tokens", [])
            if value not in tokens:
                raise S.OperationFailed(f"'{value}' is not a choice of {self.path()}")
            value = tokens.index(value)
        elif kind in ("Int", "Toggle", "Menu"):
            value = int(value)
        elif kind == "Float":
            value = float(value)
        elif kind == "String" and not isinstance(value, str):
            raise S.OperationFailed(f"{self.path()} takes a string")
        frame = self._node._scene.frame
        if state.keys and not any(k.isExpressionSet() and k.expression() != BY_HAND for k in state.keys):
            if self._node._scene.world.set_adds_key:
                key = Keyframe(value)
                key.setFrame(frame)
                key.setExpression(BY_HAND, S.exprLanguage.Hscript)
                state.keys = [k for k in state.keys if k.frame() != frame] + [key]
            else:
                state.typed = (frame, value)
        else:
            state.value, state.expression, state.keys = value, None, []
        self._node._scene._changed(self._node, f"set {self.path()}")

    def setExpression(self, expression, language=None):
        self._writable("setExpression")
        state = self._state
        state.expression, state.keys = expression, []
        state.language = language or state.language
        self._node._scene._changed(self._node, f"expression {self.path()}")

    def setKeyframe(self, key):
        self._writable("setKeyframe")
        state = self._state
        if not key.isExpressionSet() and state.spec["type"] in ("Float", "Int"):
            by_hand, key = key, Keyframe(key.value())       # as Houdini does
            key.setFrame(by_hand.frame())
            key.setExpression(BY_HAND, S.exprLanguage.Hscript)
        state.keys = [k for k in state.keys if k.frame() != key.frame()] + [key]
        state.expression = None
        self._node._scene._changed(self._node, f"keyframe {self.path()}")

    def deleteAllKeyframes(self):
        self._writable("deleteAllKeyframes")
        self._state.keys, self._state.expression = [], None
        self._node._scene._changed(self._node, f"delete keys {self.path()}")

    def revertToDefaults(self):
        self._writable("revertToDefaults")
        state = self._state
        state.value, state.expression, state.keys = state.default, None, []
        self._node._scene._changed(self._node, f"revert {self.path()}")

    def lock(self, on):
        self._node._scene._mutating(f"lock {self.path()}")
        self._state.locked = bool(on)
        self._node._scene._changed(self._node, f"lock {self.path()}")

    def disable(self, on):
        self._node._scene._mutating(f"disable {self.path()}")
        self._state.disabled = bool(on)


@S.hou_class("hou.ParmTuple")
class ParmTuple(S.Strict):
    def __init__(self, node, name, names):
        self._node, self._name, self._names = node, name, names

    def __len__(self):
        return len(self._names)

    def __getitem__(self, i):
        if isinstance(i, slice):        # measured in 22.0.508: a ParmTuple takes one whole number
            raise TypeError("in method 'ParmTuple___getitem__', argument 2 of type 'int'")
        return Parm(self._node, self._names[i])

    def __iter__(self):
        return (Parm(self._node, n) for n in self._names)

    def __eq__(self, other):
        return isinstance(other, ParmTuple) and other._node is self._node and other._name == self._name

    def __hash__(self):
        return hash((id(self._node), self._name))

    def name(self):
        return self._name

    def node(self):
        return self._node

    def eval(self):
        return tuple(p.eval() for p in self)

    def set(self, values):
        for parm, value in zip(self, values):
            parm.set(value)

    def isAtDefault(self):
        return all(p.isAtDefault() for p in self)

    def isDisabled(self):
        return all(p.isDisabled() for p in self)

    def isTimeDependent(self):
        return any(p.isTimeDependent() for p in self)


def type_by_hand(parm, value):
    """For tests: what typing in the pane does to an animated setting while no key is set."""
    parm._state.typed, parm._state.scripted = (parm._node._scene.frame, value), False
    parm._node._scene._changed(parm._node, f"typed {parm.path()}")


def _fit(value, omin, omax, nmin, nmax):
    t = 0.0 if omax == omin else min(1.0, max(0.0, (value - omin) / (omax - omin)))
    return nmin + (nmax - nmin) * t


def _text(value):
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    return str(value)
