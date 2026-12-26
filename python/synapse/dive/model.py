"""Does the model file fit the node that uses it, and does the data that arrives fit the model?

    check(node, budget=None, hou=None) -> ModelAnswer       one node that uses .onnx files
    scene(root, budget=None, hou=None) -> SceneAnswer       every such node under ``root``
    users(root, meter, hou) -> nodes                        the same nodes, without opening a file

Nothing runs the model and nothing cooks. The file is opened by ``model_file``, the node's settings
are read, and what arrives is read only where Houdini already holds it. A thing is FOUND only when
ONNX Runtime refuses it: the tests hand the same settings and data to ONNX Runtime and it has to
agree. What it would accept and still looks odd is NOT_CHECKED, with the reason.

What a tensor is made of on Houdini's side comes from SideFX's pages for the two ONNX nodes: tensors
are matched to the model by their place and never by name, -1 is an open size, the first 0 ends the
shape, and the sizes multiplied have to give as many numbers as arrive.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from . import model_file, walk
from .facts import FOUND, NOT_CHECKED, NOT_FOUND, PROVEN, RULED_OUT, UNKNOWN, Budget, Check, Unread
from .measured import READ, UNSURE, holds
from .model_file import ModelFile, Tensor

#: ONNX Runtime 1.20.1 is what SideFX's licences page lists for Houdini 22. The operator set and file
#: version it takes are in ONNX Runtime's own compatibility table, and were tried with that release.
RUNTIME, MOST_OPSET, MOST_IR = "1.20.1", 21, 10
#: Domains ONNX Runtime brings itself, though not every operator in them on every machine.
_BUILT_IN = ("com.microsoft", "com.ms.", "ai.onnx", "org.pytorch.aten")
_SCENE_NODES = 40


@dataclass(frozen=True)
class Pair:
    """One tensor, on the model's side and on the node's."""
    side: str                           # "input" or "output"
    index: int                          # from 1, as the node counts
    name: str                           # what the model calls it
    model: str = ""                     # "any x 3", "" when the model has no such tensor
    model_type: str = ""                # "float32"
    node: str = ""                      # the shape the node is set to, "" when it has none there
    node_type: str = ""
    arrives: str = ""                   # "2,500 points x 4: P and pscale"
    wrong: Tuple[str, ...] = ()         # what doesn't fit: "node" (not there), "shape", "type", "arrives"


@dataclass(frozen=True)
class ModelAnswer:
    asked: str
    target: str
    state: str                          # PROVEN: something doesn't fit. UNKNOWN: nothing found, some not checked
    label: str = ""                     # what the artist calls the node
    headline: str = ""
    expects: str = ""                   # what the model takes and gives, in one sentence
    checks: Tuple[Check, ...] = ()
    pairs: Tuple[Pair, ...] = ()
    files: Tuple[ModelFile, ...] = ()
    frame: Optional[float] = None
    unread: Tuple[Unread, ...] = ()
    notes: Tuple[str, ...] = ()
    looked: int = 0
    seconds: float = 0.0

    @property
    def found(self) -> Tuple[Check, ...]:
        return tuple(c for c in self.checks if c.state == FOUND)


@dataclass(frozen=True)
class SceneAnswer:
    asked: str
    target: str
    state: str                          # PROVEN when at least one node uses a model
    uses: Tuple[ModelAnswer, ...] = ()
    training: Tuple[Check, ...] = ()    # what the training nodes write, and who reads it
    whole: bool = True                  # False: a limit was reached before every node was seen
    frame: Optional[float] = None
    unread: Tuple[Unread, ...] = ()
    notes: Tuple[str, ...] = ()
    looked: int = 0
    seconds: float = 0.0


# ------------------------------------------------------------------ which nodes, which settings


@dataclass(frozen=True)
class _File:
    parm: str
    what: str = "model"                 # "encoder", "decoder" on a node with several


@dataclass(frozen=True)
class _Kind:
    files: Tuple[_File, ...] = (_File("modelfile"),)
    how: str = ""                       # the comparison to make, "" when only the file can be looked at
    when: Tuple[Tuple[str, str], ...] = ()      # (menu, token): the node uses a model only then
    own: Tuple[str, str] = ()           # (menu, token): otherwise it takes one that comes with Houdini


_CUSTOM = (_File("onnxmodelpath"),)
#: From rag/catalog/h22.0.508: every node type with a setting for an .onnx file.
KINDS: Dict[Tuple[str, str], _Kind] = {
    ("Sop", "onnx"): _Kind(how="tensors"),
    ("Cop", "onnx"): _Kind(how="images"),
    ("Sop", "ml_regressioninference"): _Kind(how="regression"),
    ("Sop", "ml_regressioninferencecore"): _Kind(how="regression"),
    ("Sop", "ml_volumetileinference"): _Kind(how="tiles"),
    ("Sop", "ml_volumeupres"): _Kind(),
    ("Sop", "ml_deform"): _Kind(),
    ("Sop", "agentaddmldeformer"): _Kind(),
    ("Sop", "apex::addmldeformer"): _Kind(),
    ("Sop", "neuralterraingenerate"): _Kind(own=("models", "custom")),
    ("Sop", "neuralpointsurface"): _Kind(_CUSTOM, own=("model", "custom")),
    ("Sop", "mpmsurface"): _Kind(_CUSTOM, when=(("surfacingmethod", "neuralpointsurfacing"),), own=("model", "custom")),
    ("Sop", "particlefluidsurface"): _Kind(_CUSTOM, when=(("surfmethod", "nps"),), own=("model", "custom")),
    ("Cop", "ml_computervisioninference"): _Kind(how="vision"),
    ("Cop", "neural_cellularautomatacore"): _Kind(),
    ("Cop", "neural_cellularautomatadecode"): _Kind(own=("modelsource", "1")),
    ("Cop", "neural_layertodepth_moge2"): _Kind(own=("model", "custom")),
    ("Cop", "neural_layertomask_sam2"): _Kind((_File("encoder", "encoder"), _File("decoder", "decoder")), own=("model", "custom")),
}


def kind_of(node: Any) -> Optional[_Kind]:
    return KINDS.get((walk.category(node), walk.type_name(node)))


class _Unset(Exception):
    """A setting that can't be read without a cook, or that isn't there."""


def _setting(node: Any, name: str, text: bool = False) -> Any:
    """A setting's value. An expression could cook other nodes, so it is only worked out on a node
    Houdini has cooked already."""
    parm = node.parm(name)
    if parm is None:
        raise _Unset("%s has no setting called %s" % (node.name(), name))
    if walk.holder(parm).driven == "an expression" and not walk.cooked(node):
        raise _Unset("An expression drives %s, and %s has not cooked" % (name, node.name()))
    value = walk.ask(parm, "evalAsString" if text else "eval")
    if value is None:
        raise _Unset("%s could not be read" % name)
    return value


def _parts(node: Any, name: str) -> Tuple[int, ...]:
    """The numbers of a setting with more than one."""
    values = walk.ask(node.parmTuple(name), "eval")
    if values is None:
        raise _Unset("%s on %s could not be read" % (name, node.name()))
    return tuple(int(v) for v in values)


def _is(node: Any, choice: Sequence[str]) -> bool:
    return not choice or str(_setting(node, choice[0], text=True)) == choice[1]


# ------------------------------------------------------------------ words


def count(n: int, one: str, many: str = "") -> str:
    return "%s %s" % (format(n, ","), one if n == 1 else many or one + "s")


def _listed(words: Sequence[str]) -> str:
    words = [w for w in words if w]
    return words[0] if len(words) == 1 else "%s and %s" % (", ".join(words[:-1]), words[-1]) if words else ""


#: Names an exporter makes up for a size it leaves open. They tell an artist nothing.
_NO_NAME = re.compile(r"[A-Za-z]$|unk_|dynamic|dyn_|s\d+$|\?|.{15}", re.I)


def sizes(shape: Optional[Sequence[Any]]) -> str:
    """"batch x 3", "any x 3 x 64 x 64"."""
    if shape is None:
        return "any shape"
    if not shape:
        return "one value"
    out = []
    for size in shape:
        if isinstance(size, str):
            out.append("any" if _NO_NAME.match(size) else size)
        else:
            out.append("any" if size is None or size < 0 else format(size, ","))
    return " \u00d7 ".join(out)


def tensor_words(t: Tensor) -> str:
    if t.kind != "tensor":
        return "a %s" % t.kind if t.kind != "unknown" else "something the file doesn't describe"
    return " ".join(p for p in (sizes(t.shape), t.type) if p)


def _typed(shape: Sequence[Any]) -> str:
    """As it is typed into the node's shape setting."""
    return ", ".join(str(s) if isinstance(s, int) and s >= 0 else "-1" for s in shape)


def expects(model: ModelFile) -> str:
    takes = _listed(["%s (%s)" % (t.name or "one without a name", tensor_words(t)) for t in model.inputs[:6]])
    gives = _listed(["%s (%s)" % (t.name or "one without a name", tensor_words(t)) for t in model.outputs[:6]])
    more = " and %s more" % count(len(model.inputs) - 6, "input") if len(model.inputs) > 6 else ""
    return "It takes %s%s and gives %s." % (takes or "no input", more, gives or "nothing")


# ------------------------------------------------------------------ the file


def _found(name, says, path="", proof="", fix="", *, ground: str) -> Check:
    """``ground``: what the finding rests on, see measured.py. A rule nobody has seen hold in Houdini leaves
    the question open, and the answer still says what doesn't match."""
    if not holds(ground):
        return Check(name, NOT_CHECKED, says, path, ("%s %s" % (proof, UNSURE)).strip(), fix)
    return Check(name, FOUND, says, path, proof, fix)


def _fits(name, says, path="", proof="") -> Check:
    return Check(name, RULED_OUT, says, path, proof)


def _open(name, says, path="", proof="") -> Check:
    return Check(name, NOT_CHECKED, says, path, proof)


def file_checks(model: ModelFile, node: Any) -> List[Check]:
    """What can keep ONNX Runtime from loading the file, whatever the node is set to."""
    at, short = node.path(), os.path.basename(model.path.replace("\\", "/")) or model.path
    if model.state == model_file.MISSING:
        return [_found("file", "The model file %s isn't there." % short, at, model.says, "Point Model File on %s to a file that exists." % node.name(), ground=READ)]
    if not model.ok:
        return [_found("file", "%s is not a model that can be loaded. %s" % (short, model.says), at, "", "Get the model file again, or export it again.", ground=READ)]
    out = [_fits("file", "%s can be read as an ONNX file." % short, at)]
    ours = "Houdini 22 comes with ONNX Runtime %s, by SideFX's licences page" % RUNTIME
    if not model.ir:
        out.append(_found("version", "%s doesn't say which file version it is, and ONNX Runtime refuses that." % short, at, "", "Export the model again.", ground="M06"))
    elif model.ir > MOST_IR:
        out.append(_found("version", "%s is newer than Houdini's ONNX Runtime can load: file version %d, and it takes up to %d." % (short, model.ir, MOST_IR), at,
                          ours + ".", "Export the model again with IR version %d or lower." % MOST_IR, ground="M06"))
    if not model.opsets:
        out.append(_found("opset", "%s doesn't say which set of operators it uses, and ONNX Runtime refuses that." % short, at, "", "Export the model again.", ground="M06"))
    elif model.opset > MOST_OPSET:
        out.append(_found("opset", "%s is newer than Houdini's ONNX Runtime can load: operator set %d, and it takes up to %d." % (short, model.opset, MOST_OPSET), at,
                          ours + ".", "Export the model again with opset_version=%d or lower." % MOST_OPSET, ground="M06"))
    if len(out) == 1:
        out.append(_fits("opset", "Operator set %d and file version %d are ones that ONNX Runtime %s takes." % (model.opset, model.ir, RUNTIME), at, ours + "."))
    strange = [o for o in model.foreign if not o.startswith(_BUILT_IN)]
    if strange:
        out.append(_found("operators", "%s uses %s that ONNX Runtime doesn't have: %s." % (short, "an operator" if len(strange) == 1 else "operators", _listed(strange[:4])),
                          at, "They belong to another library, and the file doesn't define them.", "Export the model again with ONNX's own operators only.", ground="M15"))
    for away in model.external:
        if away.exists is False:
            out.append(_found("weights", "The model keeps its weights in %s, and that file isn't beside it." % away.location, at, "",
                              "Copy %s into the folder of %s." % (away.location, short), ground=READ))
        elif away.cut_short:
            out.append(_found("weights", "%s, which holds the model's weights, is cut short." % away.location, at,
                              "It has %s and the model reads up to %s." % (count(away.size, "byte"), format(away.needs, ",")), "Copy %s again." % away.location, ground=READ))
        elif away.exists is None:
            out.append(_open("weights", "Whether the model's weights in %s are there" % (away.location or "another file"), at, "%s." % away.why.capitalize()))
        else:
            out.append(_fits("weights", "The weights in %s are there." % away.location, at))
    return out


# ------------------------------------------------------------------ one tensor


@dataclass(frozen=True)
class Feed:
    """The numbers that arrive for one input, as far as they could be counted."""
    total: Optional[int] = None
    rows: int = 0                       # points or primitives
    unit: str = ""                      # "point" or "primitive" when each gives a row
    parts: Tuple[Tuple[str, int], ...] = ()     # ("P", 3), ("pscale", 1)
    says: str = ""                      # "2,500 points \u00d7 4: P and pscale"
    why: str = ""                       # why it wasn't counted
    path: str = ""                      # the node it comes from
    size: Tuple[int, ...] = ()          # an image's or a volume's resolution
    bad: bool = False                   # ``why`` is itself what is wrong, as an attribute that isn't there

    @property
    def per(self) -> int:
        return sum(n for _, n in self.parts)


@dataclass(frozen=True)
class Slot:
    """One input or output as the node is set up."""
    index: int
    name: str = ""
    type: str = ""                      # "" when it couldn't be read
    shape: Optional[Tuple[int, ...]] = None     # up to the first 0; None when it couldn't be read
    feed: Feed = Feed()


def _product(shape: Sequence[Any]) -> int:
    out = 1
    for size in shape:
        out *= size if isinstance(size, int) and size >= 0 else 1
    return out


def _is_open(size: Any) -> bool:
    return not isinstance(size, int) or size < 0


def filled(shape: Optional[Sequence[int]], total: Optional[int]) -> Tuple[Optional[Tuple[Optional[int], ...]], bool]:
    """(the shape with its open size worked out, whether the numbers can fill it). A size that
    still can't be told is None."""
    if shape is None:
        return None, True
    opens, fixed = sum(map(_is_open, shape)), _product(shape)
    plain = tuple(None if _is_open(s) else s for s in shape)
    if total is None:
        return plain, True
    if not opens or not fixed:
        return plain, total == fixed
    if total % fixed:
        return plain, False
    return (tuple(total // fixed if s is None else s for s in plain) if opens == 1 else plain), True


def _clash(want: Sequence[Any], have: Sequence[Optional[int]]) -> bool:
    return len(want) != len(have) or any(isinstance(w, int) and h is not None and w != h for w, h in zip(want, have))


def _a_row(want: Sequence[Any], feed: Feed) -> Optional[int]:
    """How many numbers the model wants for each point, when its shape reads that way: the last size
    is fixed, and what comes before is open or the number of points."""
    if not feed.unit or not feed.parts or len(want) < 2 or _is_open(want[-1]):
        return None
    before = want[:-1]
    if not all(_is_open(s) or s in (1, feed.rows) for s in before):
        return None
    return want[-1] if any(map(_is_open, before)) or _product(before) == feed.rows else None


def _drop(feed: Feed, want: int, slot: Slot, node: str) -> str:
    """The attribute that is one too many, when leaving out exactly one makes it fit."""
    extra = [name for name, size in feed.parts if feed.per - size == want]
    if len(extra) == 1:
        return "Take %s out of Data %d on %s." % (extra[0], slot.index, node)
    more = want - feed.per
    if more > 0:
        return "Add %s per %s to Data %d on %s, in the order the model was trained with." % (count(more, "number"), feed.unit, slot.index, node)
    return "Change Data %d on %s so it gives %s per %s." % (slot.index, node, count(want, "number"), feed.unit)


def compare_input(want: Tensor, slot: Slot, node: str, at: str = "", only: bool = True) -> Tuple[List[Check], Pair]:
    """One input of the model against the node's settings and what arrives."""
    called = "Input %d%s" % (slot.index, " (%s)" % want.name if want.name else "")
    who = "The model" if only else called
    feed, wrong, out = slot.feed, ["arrives"] if slot.feed.bad else [], []
    cell = lambda *bad: Pair("input", slot.index, want.name, *_shape_type(want), *_slot_words(slot), feed.why if feed.bad else feed.says,
                             tuple(dict.fromkeys([*wrong, *bad])))
    if want.kind != "tensor":
        out.append(_found("kind", "%s wants a %s, and the node can only send a tensor." % (who, want.kind if want.kind != "unknown" else "kind of value it doesn't describe"),
                          at, "", "Export the model again with tensors as inputs.", ground="M01"))
        return out, cell("node")
    if want.type and slot.type:
        if want.type == slot.type:
            out.append(_fits("type", "%s is %s on both sides." % (called, want.type), at))
        else:
            wrong.append("type")
            can = want.type in _TOKENS
            out.append(_found("type", "%s wants %s. The node sends %s." % (who, want.type, slot.type), at, "ONNX Runtime doesn't convert one into the other.",
                              "Set Input Tensor Element Data Type %d on %s to %s." % (slot.index, node, _TOKENS[want.type]) if can
                              else "The node can't send %s. Export the model again with float32 inputs." % want.type, ground="M04"))
    else:
        out.append(_open("type", "The type of %s" % called, at, "The model doesn't say it." if not want.type else "The node's setting could not be read."))
    if not want.shape:                          # ONNX Runtime can't tell "one value" from "not said"
        if not filled(slot.shape, feed.total)[1]:
            wrong.append("shape")
            out.append(_found("shape", _holds(slot, node), at, feed.says,
                              "Set Input Tensor Shape %d on %s to %s." % (slot.index, node, "-1, %d" % feed.per if feed.unit and feed.per else "-1"), ground="M03"))
        out.append(_open("shape", "The shape of %s" % called, at,
                         "The model wants one value there, and ONNX Runtime doesn't hold the node to it." if want.shape == () else "The model doesn't say which one it wants."))
        return out, cell(*wrong)
    have, fills = filled(slot.shape, feed.total)
    suits = filled(want.shape, feed.total)[1]   # whether what arrives can take the shape the model wants
    row = _a_row(want.shape, feed)
    refused = not fills or (have is not None and _clash(want.shape, have)) or not suits
    set_it = "Set Input Tensor Shape %d on %s to %s." % (slot.index, node, _typed(want.shape))
    needs_set = slot.shape is None or tuple(-1 if _is_open(s) else s for s in want.shape) != tuple(slot.shape)
    if refused:
        if row is not None and feed.per != row:
            wrong += ["arrives"] + (["shape"] if slot.shape is not None and _clash(want.shape, filled(slot.shape, None)[0]) else [])
            fix = " ".join([_drop(feed, row, slot, node), *([set_it] if needs_set else [])])
            out.append(_found("shape", "%s wants %s per %s. The node sends %d." % (who, count(row, "number"), feed.unit, feed.per), at, _sum(feed), fix, ground="M03"))
        elif suits:
            wrong.append("shape")
            says = "%s wants %s. The node is set to %s." % (who, sizes(want.shape), sizes(slot.shape))
            if slot.shape is not None and len(want.shape) == len(slot.shape) and any(map(_is_open, want.shape[:-1])) and want.shape[-1] != slot.shape[-1] \
                    and not _is_open(want.shape[-1]) and not _is_open(slot.shape[-1]) and not _clash(want.shape[:-1], filled(slot.shape, None)[0][:-1]):
                says = "%s wants rows of %s. Input Tensor Shape %d on the node says %s." % (who, format(want.shape[-1], ","), slot.index, format(slot.shape[-1], ","))
            elif not fills:
                says = _holds(slot, node)
            out.append(_found("shape", says, at, "What arrives fits the model: %s." % feed.says if feed.total is not None else "", set_it, ground="M03"))
        else:
            wrong.append("arrives")
            out.append(_amount(who, want, slot, node, at, set_it if needs_set else ""))
        return out, cell(*wrong)
    if have is None:
        out.append(_open("shape", "Whether the shape set for %s fits" % called, at, "The node's setting could not be read."))
    elif feed.bad:
        pass                                    # said already, as a finding of its own
    elif feed.total is None or None in have:
        out.append(_open("data", "Whether the right amount arrives for %s" % called, at,
                         feed.why and feed.why + "." or "More than one size is open, so ONNX Runtime can only tell when it runs."))
    elif row is not None and feed.per != row:
        rows = feed.total // row
        out.append(_open("rows", "%s sends %s per %s and the model takes them %d at a time, so %s become %s that don't line up with the %ss" % (
            called, count(feed.per, "number"), feed.unit, row, count(feed.rows, feed.unit), count(rows, "row"), feed.unit), at, "ONNX Runtime accepts that."))
        wrong.append("arrives")
    elif feed.total == 0:
        out.append(_open("empty", "%s gets nothing: %s has no %ss" % (called, walk_name(feed.path), feed.unit or "number"), at, "ONNX Runtime accepts that."))
        wrong.append("arrives")
    else:
        out.append(_fits("shape", "%s fits: %s." % (called, sizes(have)), at, feed.says))
        if feed.size:
            out.append(_open("axes", "Whether %s has its axes and channels in the order the model learned" % called, at, "The model file doesn't say it."))
    return out, cell(*wrong)


def _holds(slot: Slot, node: str) -> str:
    more = "a multiple of " if any(map(_is_open, slot.shape)) else ""
    return "Input Tensor Shape %d on %s holds %s%s. %s arrive." % (slot.index, node, more, count(_product(slot.shape), "number"), format(slot.feed.total, ","))


def walk_name(path: str) -> str:
    return path.rstrip("/").rpartition("/")[2] or "the geometry"


def _sum(feed: Feed) -> str:
    return "%s: %s." % (count(feed.rows, feed.unit), " + ".join("%s %d" % part for part in feed.parts)) if feed.parts else ""


def _amount(who: str, want: Tensor, slot: Slot, node: str, at: str, set_it: str) -> Check:
    """Too many or too few numbers for any shape the model takes."""
    feed, fixed, opens = slot.feed, _product(want.shape), any(map(_is_open, want.shape))
    where = walk_name(feed.path)
    if feed.unit and feed.parts and not opens and want.shape[-1] == feed.per and fixed % feed.per == 0:
        points = fixed // feed.per
        return _found("amount", "%s wants exactly %s. %s arrive." % (who, count(points, feed.unit), format(feed.rows, ",")), feed.path or at, _sum(feed),
                      "Give %s %s before %s, or export the model with an open first size." % (where, count(points, feed.unit), node), ground="M03")
    says = "%s wants %s, which is %s%s. %s arrive." % (who, sizes(want.shape), "a multiple of " if opens else "", count(fixed, "number"), format(feed.total, ","))
    if len(feed.size) == 2:
        across = _across(want.shape)
        fix = "Turn on Resample Size on %s and set it to %d x %d." % (node, *across) if across and across != feed.size else "Check the number of channels that %s sends." % where
    elif len(feed.size) == 3:
        fix = "Change the resolution of the volume on %s, or the tile the model was trained on." % where
    else:
        fix = "Change Data %d on %s, or the %ss that arrive, so the amount matches." % (slot.index, node, feed.unit or "number")
    return _found("amount", says, feed.path or at, feed.says, " ".join(p for p in (fix, set_it) if p), ground="M03")


def _across(want: Sequence[Any]) -> Optional[Tuple[int, int]]:
    """(width, height) of the picture a model takes, when its shape can only be read one way."""
    rest = [s for s in want]
    if len(rest) == 4:
        rest = rest[1:]
    if len(rest) != 3 or any(map(_is_open, rest)):
        return None
    first, last = rest[0] <= 4, rest[2] <= 4
    if first == last:
        return None
    tall, wide = rest[1:] if first else rest[:2]
    return wide, tall


_TOKENS = {"float32": "Float32", "float16": "Float16", "int32": "Int32", "int8": "Int8", "uint8": "UInt8",
           "int64": "Int64", "float64": "Float64", "bool": "Bool"}


def _slot_words(slot: Slot) -> Tuple[str, str]:
    return ("not read" if slot.shape is None else sizes(slot.shape)), slot.type


def _shape_type(t: Tensor) -> Tuple[str, str]:
    return (sizes(t.shape), t.type) if t.kind == "tensor" else (tensor_words(t), "")


def compare_output(gives: Tensor, slot: Slot, node: str, at: str = "", only: bool = True) -> Tuple[List[Check], Pair]:
    called = "Output %d%s" % (slot.index, " (%s)" % gives.name if gives.name else "")
    who = "The model" if only else called
    wrong, out = [], []
    cell = lambda: Pair("output", slot.index, gives.name, *_shape_type(gives), *_slot_words(slot), "", tuple(wrong))
    if gives.kind != "tensor":
        out.append(_found("kind", "%s gives a %s, and the node can only take a tensor." % (who, gives.kind if gives.kind != "unknown" else "kind of value it doesn't describe"), at, "", "Export the model again with tensors as outputs.", ground="M01"))
        wrong.append("node")
        return out, cell()
    if gives.type and slot.type and gives.type != slot.type:
        wrong.append("type")
        out.append(_found("type", "%s gives %s. The node expects %s." % (who, gives.type, slot.type), at, "",
                          "Set Output Tensor Element Data Type %d on %s to %s." % (slot.index, node, _TOKENS[gives.type]) if gives.type in _TOKENS
                          else "The node can't take %s. Export the model again with float32 outputs." % gives.type, ground="M04"))
    elif gives.type and slot.type:
        out.append(_fits("type", "%s is %s on both sides." % (called, gives.type), at))
    if gives.shape is None or slot.shape is None:
        out.append(_open("shape", "The shape of %s" % called, at, "The model doesn't say it." if gives.shape is None else "The node's setting could not be read."))
        return out, cell()
    if not _clash(gives.shape, filled(slot.shape, None)[0]):
        out.append(_fits("shape", "The shape set for %s is one the model can give." % called, at))
        return out, cell()
    wrong.append("shape")
    says = "%s gives %s. The node expects %s." % (who, sizes(gives.shape), sizes(slot.shape))
    fix = "Set Output Tensor Shape %d on %s to %s." % (slot.index, node, _typed(gives.shape))
    if _never(gives.shape, slot.shape):
        out.append(_found("shape", says, at, "No size of the open parts makes the two hold the same amount of numbers.", fix, ground="M03"))
    else:
        out.append(_open("rows", says.rstrip("."), at, "Both can hold the same amount of numbers, so it may run and come out in the wrong order. " + fix))
    return out, cell()


def _never(a: Sequence[Any], b: Sequence[Any]) -> bool:
    """Whether the two shapes can't hold the same amount of numbers, whatever the open sizes are."""
    open_a, open_b, one, other = any(map(_is_open, a)), any(map(_is_open, b)), _product(a), _product(b)
    if open_a and open_b:
        return False
    if open_a:
        return bool(one) and other % one != 0 or not one and other != 0
    if open_b:
        return bool(other) and one % other != 0 or not other and one != 0
    return one != other


# ------------------------------------------------------------------ the two ONNX nodes


def compare(model: ModelFile, inputs: Sequence[Slot], outputs: Sequence[Slot], node: str, at: str = "",
            batched: bool = False) -> Tuple[List[Check], List[Pair]]:
    """The whole node: how many, in which order, and each one. ``model`` has been read well.
    ``batched``: the node runs the model on a part of the data at a time, so the first size is free."""
    out: List[Check] = []
    pairs: List[Pair] = []
    if batched and any(t.shape and not _is_open(t.shape[0]) for t in model.inputs):
        out.append(_open("batch", "Whether the batches of %s have the first size the model wants" % node, at, "Max Batch Size cuts the data into batches."))
    for side, wants, slots in (("input", model.inputs, inputs), ("output", model.outputs, outputs)):
        if batched:
            wants = [replace(t, shape=(None, *t.shape[1:])) if t.shape else t for t in wants]
            slots = [replace(s, shape=(-1, *s.shape[1:])) if s.shape else s for s in slots]
        verb, title = ("takes", "Inputs") if side == "input" else ("gives", "Outputs")
        if len(wants) != len(slots) and (side == "input" or len(slots) > len(wants)):
            out.append(_found("count", "The model %s %s. The node has %s." % (verb, count(len(wants), side), len(slots)), at, _listed([w.name for w in wants[:6]]),
                              "Press Set Up Shapes from Model on %s, or set Number of %s to %d. Then fill in Data for each." % (node, title, len(wants)), ground="M01"))
        elif len(wants) != len(slots):
            out.append(_open("count", "The model gives %s and the node takes the first %d" % (count(len(wants), "output"), len(slots)), at,
                             "The rest is left out."))
        else:
            out.append(_fits("count", "The node has as many %ss as the model, %d." % (side, len(wants)), at))
        step = compare_input if side == "input" else compare_output
        for i, want in enumerate(wants):
            if i < len(slots):
                checks, pair = step(want, slots[i], node, at, len(wants) == 1)
                out += checks
                pairs.append(pair)
            else:
                pairs.append(Pair(side, i + 1, want.name, *_shape_type(want), wrong=("node",) if side == "input" else ()))
        pairs += [Pair(side, s.index, "", "", "", *_slot_words(s), s.feed.says, ("node",)) for s in slots[len(wants):]]
        order = _order(side, wants, slots, node, at, any(c.state == FOUND and c.name in ("type", "shape", "amount") for c in out))
        if order:
            out.append(order)
    return out, pairs


def _order(side: str, wants: Sequence[Tensor], slots: Sequence[Slot], node: str, at: str, refused: bool) -> Optional[Check]:
    names = [w.name for w in wants]
    for i, slot in enumerate(slots[:len(wants)]):
        if slot.name and slot.name != names[i] and slot.name in names:
            says = "%s %d on the node is called %s, but the model's %s %d is %s" % (side.capitalize(), slot.index, slot.name, side, slot.index, names[i])
            why = "Houdini matches them by their place, never by name."
            fix = "Put them in the model's order on %s: %s." % (node, _listed(names[:6]))
            if refused:
                return _found("order", says + ".", at, why, fix, ground="M01")
            return _open("order", says, at, "%s The shapes fit, so it runs, with the values going to the wrong %s. %s" % (why, side, fix))
    return None


def _slots(node: Any, prefix: str, side: str, counter: str, feed) -> List[Slot]:
    total = int(_setting(node, counter))
    first = 0 if node.parm("%s%s_name1" % (prefix, side)) is None and node.parm("%s%s_name0" % (prefix, side)) is not None else 1
    out = []
    for i in range(min(total, 64)):
        n = i + first

        def get(what, text=False):
            try:
                return _setting(node, "%s%s_%s%d" % (prefix, side, what, n), text)
            except _Unset:
                return None
        kind = get("dtype", True)
        shape = walk.ask(node.parmTuple("%s%s_shape%d" % (prefix, side, n)), "eval")
        if shape is not None:
            shape = tuple(int(s) for s in shape)
            shape = shape[:shape.index(0)] if 0 in shape else shape
            shape = None if any(s < -1 for s in shape) else shape
        out.append(Slot(i + 1, str(get("name", True) or ""), str(kind) if kind in _TOKENS else "", shape, feed(n) if feed else Feed()))
    return out


# ------------------------------------------------------------------ what arrives


class _Data:
    """The geometry or images that come into one node, read only where Houdini holds them."""

    def __init__(self, node: Any, meter: walk.Meter, hou: Any):
        self.node, self.meter, self.hou, self.problems = node, meter, hou, []
        self.feeds = {f.index: f for f in walk.inputs(node)}
        self._geo: Any = None
        self.path, self.why = "", ""
        feed = self.feeds.get(0)
        if walk.category(node) != "Sop":
            return
        if feed is None or feed.node is None:
            self.why = "Nothing is wired into %s" % node.name()
            self.problems.append(_found("wire", "Nothing is wired into %s." % node.name(), node.path(), "", "Connect the geometry the model should work on.", ground=READ))
            return
        self.path = feed.node.path()
        meter.look(feed.node)
        if not walk.cooked(feed.node):
            self.why = "%s has not cooked, and SYNAPSE doesn't cook it" % feed.node.name()
            meter.skip(self.path, "Houdini has not cooked it. Cook it and ask again")
            return
        self._geo = walk.ask(feed.node, "geometry", None, *((feed.output,) if feed.output else ()))
        if self._geo is None:
            self.why = "%s gives no geometry, which is what a node with an error does" % feed.node.name()

    # -- geometry

    def _find(self, unit: str, name: str) -> Any:
        return walk.ask(self._geo, {"point": "findPointAttrib", "prim": "findPrimAttrib", "detail": "findGlobalAttrib"}[unit], None, name)

    def elements(self, unit: str) -> int:
        return int(walk.ask(self._geo, "intrinsicValue", 0, {"point": "pointcount", "prim": "primitivecount"}[unit]) or 0) if unit != "detail" else 1

    def attributes(self, unit: str, data: str, index: int, parm: str) -> Feed:
        """What the named attributes add up to. ``parm`` is the setting that names them."""
        if self._geo is None:
            return Feed(why=self.why, path=self.path)
        names, source = data.replace(",", " ").split(), walk_name(self.path)
        word = {"point": "point", "prim": "primitive", "detail": "detail"}[unit]
        if not names:
            return Feed(why="%s is empty" % parm, path=self.path)
        if re.search(r"[*?\[\]^!@]", data):
            return Feed(why="%s holds a pattern (%s)" % (parm, data), path=self.path)
        parts, why, rows = [], "", self.elements(unit)
        for name in names:
            attrib = self._find(unit, name)
            if attrib is None:
                other = [w for u, w in (("point", "point"), ("prim", "primitive"), ("detail", "detail")) if u != unit and self._find(u, name) is not None]
                self.problems.append(_found(
                    "attribute", "There is no %s attribute called %s on %s." % (word, name, source), self.path,
                    "%s is a %s attribute there." % (name, other[0]) if other else "",
                    "Promote %s to a %s attribute before %s." % (name, word, self.node.name()) if other else "Make %s before %s, or change %s." % (name, self.node.name(), parm), ground="M09"))
                why = "%s is missing" % name
            elif str(walk.ask(attrib, "dataType", "")).rpartition(".")[2] in ("String", "Dict"):
                self.problems.append(_found("attribute", "%s on %s holds text, and a model takes numbers." % (name, source), self.path, "", "Change %s." % parm, ground="M09"))
                why = "%s holds text" % name
            elif walk.ask(attrib, "isArrayType", False):
                many = walk.ask(self._geo, "floatListAttribValue", None, attrib) if unit == "detail" else None
                if many is None:
                    why = "%s is an array, whose length can differ" % name
                else:
                    parts.append((name, len(many)))
            else:
                parts.append((name, int(attrib.size())))
        if why:
            return Feed(why=why, path=self.path, bad=not why.endswith("differ"))
        per = sum(n for _, n in parts)
        many = "" if unit == "detail" else "%s \u00d7 " % count(rows, word)
        return Feed(rows * per, rows, "" if unit == "detail" else word, tuple(parts), "%s%d: %s" % (many, per, _listed(names)), "", self.path)

    def volumes(self, data: str, parm: str) -> Feed:
        if self._geo is None:
            return Feed(why=self.why, path=self.path)
        names, source = data.replace(",", " ").split(), walk_name(self.path)
        if not names or re.search(r"[*?\[\]^!@]", data):
            return Feed(why="%s %s" % (parm, "holds a pattern (%s)" % data if names else "is empty"), path=self.path)
        if self.elements("prim") > 100_000:
            return Feed(why="%s holds too many primitives to look for volumes in" % source, path=self.path)
        held = {}
        for prim in walk.ask(self._geo, "prims", ()) or ():
            self.meter.tick()
            if walk.ask(prim, "resolution") is None:
                continue
            attrib = walk.ask(self._geo, "findPrimAttrib", None, "name")
            held.setdefault(str(walk.ask(prim, "attribValue", "", attrib) if attrib is not None else ""), prim)
        total, size = 0, ()
        for name in names:
            prim = held.get(name)
            if prim is None:
                there = _listed([n for n in held if n][:6])
                self.problems.append(_found("volume", "There is no volume called %s on %s." % (name, source), self.path,
                                            "It has %s." % there if there else "It has no named volume.", "Change %s, or name the volume %s." % (parm, name), ground="M13"))
                return Feed(why="%s is missing" % name, path=self.path, bad=True)
            if str(walk.ask(prim, "type", "")).rpartition(".")[2] != "Volume":
                return Feed(why="%s is a VDB, which has no fixed box of voxels" % name, path=self.path)
            res = tuple(int(n) for n in prim.resolution())
            if size and res != size:
                self.problems.append(_found("volume", "The volumes %s don't have the same resolution." % _listed(names), self.path, "%s is %s." % (name, sizes(res)),
                                            "Resample them to one resolution before %s." % self.node.name(), ground="M13"))
                return Feed(why="The volumes differ in resolution", path=self.path, bad=True)
            size = res
            total += _product(res) * int(walk.ask(prim, "channelCount", 1) or 1)
        return Feed(total, says="%s voxels: %s" % (sizes(size), _listed(names)), path=self.path, size=size)

    # -- images

    def image(self, wire: int) -> Tuple[Optional[Tuple[int, int, int]], str, str]:
        """((width, height, channels) or None, why not, the node it comes from)."""
        feed = self.feeds.get(wire)
        if feed is None or feed.node is None:
            return None, "Nothing is wired into input %d" % (wire + 1), ""
        path = feed.node.path()
        self.meter.look(feed.node)
        if not walk.cooked(feed.node):
            self.meter.skip(path, "Houdini has not cooked it. Cook it and ask again")
            return None, "%s has not cooked, and SYNAPSE doesn't cook it" % feed.node.name(), path
        layer = walk.ask(feed.node, "layer", None, feed.output)
        res, channels = walk.ask(layer, "bufferResolution"), walk.ask(layer, "channelCount")
        try:
            return (int(res[0]), int(res[1]), int(channels)), "", path
        except (TypeError, IndexError, ValueError):
            return None, "%s holds no image that could be read" % feed.node.name(), path


def _sop_feed(data: _Data):
    node = data.node

    def feed(n: int) -> Feed:
        try:
            kind, names = str(_setting(node, "input_type%d" % n, True)), str(_setting(node, "input_data%d" % n, True))
        except _Unset as why:
            return Feed(why=str(why), path=data.path)
        if kind == "volume":
            return data.volumes(names, "Data %d" % n)
        if kind not in ("point", "prim", "detail"):
            return Feed(why="Input Type %d has a value SYNAPSE doesn't know" % n, path=data.path)
        return data.attributes(kind, names, n, "Data %d" % n)
    return feed


_CHANNELS = {"float": 1, "float2": 2, "float3": 3, "float4": 4}


def _cop_feed(data: _Data):
    """An image goes through two lists: the node's inputs, then the tensors made from them."""
    node = data.node
    try:
        names = [str(_setting(node, "node_input_name%d" % (i + 1), True)) for i in range(int(_setting(node, "node_inputs")))]
    except _Unset as why:
        names, broken = [], str(why)
    else:
        broken = ""

    def one(name: str) -> Tuple[Optional[Tuple[int, int, int]], str, str]:
        n = names.index(name) + 1
        size, why, path = data.image(n - 1)
        if size is None:
            return None, why, path
        wide, tall, channels = size
        kind = str(_setting(node, "input%d_type" % n, True))
        if kind == "geo":
            return None, "%s takes geometry" % name, path
        if kind == "float4" and str(_setting(node, "inputrgbatreatment%d" % n, True)) == "discarda":
            channels = 3
        elif kind in _CHANNELS:
            channels = _CHANNELS[kind]
        if _setting(node, "resample_enable%d" % n):
            to = _parts(node, "resample_size%d" % n)
            if min(to) < 1:
                return None, "Resample Size %d leaves a side open" % n, path
            wide, tall = to
        return (wide, tall, channels), "", path

    def feed(n: int) -> Feed:
        if broken:
            return Feed(why=broken)
        try:
            wanted = str(_setting(node, "model_input_data%d" % n, True)).replace(",", " ").split()
            if not wanted:
                return Feed(why="Data %d is empty" % n)
            total, size, path = 0, (), ""
            for name in wanted:
                if name not in names:
                    data.problems.append(_found("wire", "Data %d on %s names %s, and the node has no input called that." % (n, node.name(), name), node.path(),
                                                "Its inputs are %s." % (_listed([x for x in names if x]) or "without names"), "Change Data %d, or rename the input." % n, ground=READ))
                    return Feed(why="%s is not an input of the node" % name, bad=True)
                got, why, path = one(name)
                if got is None:
                    return Feed(why=why, path=path)
                total += got[0] * got[1] * got[2]
                size = got[:2]
            if _setting(node, "model_input_customchannel%d" % n):
                return Feed(why="Channel Size %d changes how many channels are sent" % n, path=path)
        except _Unset as why:
            return Feed(why=str(why))
        return Feed(total, says="%d \u00d7 %d pixels \u00d7 %d: %s" % (*size, total // (size[0] * size[1]), _listed(wanted)), path=path, size=size)
    return feed


# ------------------------------------------------------------------ the other nodes


def _regression(node: Any, model: ModelFile, data: _Data) -> Tuple[List[Check], List[Pair]]:
    """ML Regression Inference sends its inputs as one row of numbers, as ML Example Output wrote
    them. ONNX Runtime refuses the row when the model was trained on another length."""
    at, out, feeds = node.path(), [], []
    packed = str(_setting(node, "batch", True)) != "single"
    for i in range(int(_setting(node, "inputs"))):
        n = i + 1
        if str(_setting(node, "inputtype%d" % n, True)) == "volume":
            names, parm = str(_setting(node, "inputvolumename%d" % n, True)), "Volume Name %d" % n
            feeds.append(Feed(why="", path="") if packed else data.volumes(names, parm))
        else:
            names, parm = str(_setting(node, "inputpointattribute%d" % n, True)), "Point Attribute %d" % n
            feeds.append(Feed() if packed else data.attributes("point", names, n, parm))
    pairs = []
    if len(model.inputs) != 1 or model.inputs[0].kind != "tensor" or not model.inputs[0].shape:
        out.append(_open("shape", "Whether what arrives fits the model's %s" % count(len(model.inputs), "input"), at, "SYNAPSE knows this only for models with one input of a known shape."))
        pairs += [Pair("input", i + 1, t.name, *_shape_type(t)) for i, t in enumerate(model.inputs)]
    else:
        want = model.inputs[0]
        # The first size counts examples, when there is more than one size.
        row = want.shape[1:] if len(want.shape) > 1 else want.shape
        if len(want.shape) > 1 and not _is_open(want.shape[0]):
            # "The model expects a fixed batch size of 1, which is not supported" (22.0.508)
            says = "The first size of the model is fixed at %d, and %s only runs models that leave it open." % (want.shape[0], node.name())
            fix = "Export the model again with an open first size (dynamic_axes in PyTorch)."
            out.append(_open("shape", "Whether %s takes a model whose first size is fixed at %d" % (node.name(), want.shape[0]), at, "That was seen in Single mode only. " + fix)
                       if packed else _found("shape", says, at, "Houdini refuses such a model on this node.", fix, ground="M11"))
        fixed = None if any(map(_is_open, row)) else _product(row)
        total = None if any(f.total is None for f in feeds) else sum(f.total for f in feeds)
        says = " + ".join(f.says for f in feeds if f.says)
        wrong: Tuple[str, ...] = ()
        if packed:
            out.append(_open("shape", "Whether each packed piece holds the %s the model wants" % (count(fixed, "number") if fixed else "numbers"), at, "The packed pieces were not opened."))
        elif total is None or fixed is None:
            why = next((f.why for f in feeds if f.why), "The model leaves the length of a row open")
            out.append(_open("shape", "Whether the right amount arrives", at, why + "."))
        elif total != fixed:
            wrong = ("arrives",)
            points = [f for f in feeds if f.unit]
            fit = len(feeds) == len(points) == 1 and not fixed % feeds[0].per
            out.append(_found("amount", "The model wants %s. The node sends %s." % (count(fixed, "number"), format(total, ",")), at, says + ".",
                              "It would fit with %s instead of %s." % (count(fixed // feeds[0].per, "point"), format(feeds[0].rows, ",")) if fit
                              else "Make Point Attribute, Volume Name and the number of points the same as when the examples were written.", ground="M11"))
        else:
            out.append(_fits("amount", "%s arrive, as the model wants." % count(total, "number"), at, says))
        pairs.append(Pair("input", 1, want.name, *_shape_type(want), "one row", "", says, wrong))
    more, made = _regression_outputs(node, model, at, {f.rows for f in feeds if f.unit})
    return out + more, pairs + made


def _regression_outputs(node: Any, model: ModelFile, at: str, points: Any = ()) -> Tuple[List[Check], List[Pair]]:
    taken, per_point, words = 0, [], []
    for i in range(int(_setting(node, "outputs"))):
        n, size = i + 1, int(_setting(node, "outputtuplesize%d" % (i + 1)))
        if str(_setting(node, "outputtype%d" % n, True)) == "volume":
            res = _parts(node, "outputvolumeresolution%d" % n)
            taken += _product(res) * size
            words.append("%s voxels \u00d7 %d" % (sizes(res), size))
        else:
            per_point.append(size)
            words.append("%s per point" % count(size, "number"))
    pairs = [Pair("output", i + 1, t.name, *_shape_type(t), " + ".join(words) if not i else "") for i, t in enumerate(model.outputs)]
    if len(model.outputs) != 1 or not model.outputs[0].shape or any(map(_is_open, model.outputs[0].shape[1:] or model.outputs[0].shape)):
        return [_open("output", "Whether the outputs set on the node add up to what the model gives", at, "The model leaves the size open, or gives more than one output.")], pairs
    shape = model.outputs[0].shape
    gives, left = _product(shape[1:] or shape), 0
    left = gives - taken
    if len(per_point) > 1 and left > 0:
        return [_open("output", "Whether the outputs set on the node add up to %s" % count(gives, "number"), at, "More than one of them is a point attribute.")], pairs
    if left < 0 or (not per_point and left) or (per_point and (left <= 0 or left % max(per_point[0], 1))):
        pairs[0] = replace(pairs[0], wrong=("shape",))
        said = "%s don't add up to that" % " + ".join(words)
        return [_found("output", "The model gives %s, and %s." % (count(gives, "number"), said), at, "",
                       "Set Tuple Size and Volume Resolution on %s to what the targets had when the examples were written." % node.name(), ground="M18")], pairs
    if per_point and len(set(points)) == 1 and list(points)[0] and list(points)[0] * per_point[0] != left:
        return [_open("output", "Whether the outputs set on the node can hold the %s the model gives" % count(gives, "number"), at,
                      "%s arrive now, and they would hold %s." % (count(list(points)[0], "point"), format(list(points)[0] * per_point[0] + taken, ",")))], pairs
    return [_fits("output", "The outputs set on the node can hold the %s the model gives." % count(gives, "number"), at)], pairs


def _tiles(node: Any, model: ModelFile, _data: _Data) -> Tuple[List[Check], List[Pair]]:
    at = node.path()
    tile, pad, fields = (int(_setting(node, n)) for n in ("tilesize", "padding", "inputfields"))
    side = tile + 2 * pad
    sends = fields * side ** 3
    words = "%s \u00d7 %s voxels" % (count(fields, "field"), sizes((side,) * 3))
    want = model.inputs[0] if len(model.inputs) == 1 else None
    pairs = [Pair("input", i + 1, t.name, *_shape_type(t), words if not i else "") for i, t in enumerate(model.inputs)]
    pairs += [Pair("output", i + 1, t.name, *_shape_type(t)) for i, t in enumerate(model.outputs)]
    if want is None or not want.shape or len(want.shape) < 4 or any(map(_is_open, want.shape[1:])):
        return [_open("shape", "Whether the tile fits the model", at, "The model leaves the size of a tile open, or takes more than one input.")], pairs
    wants = _product(want.shape[1:])
    if wants == sends:
        return [_fits("shape", "A tile holds as many numbers as the model wants, %s." % format(wants, ","), at, words)], pairs
    pairs[0] = replace(pairs[0], wrong=("shape",))
    cube = want.shape[-1] if len(set(want.shape[-3:])) == 1 else 0
    fix = "Change Tile Size, Input Padding or Input Fields on %s until they do." % node.name()
    if cube > 2 * pad and _product(want.shape[1:-3]) == fields:
        fix = "Set Tile Size on %s to %d, with Input Padding at %d." % (node.name(), cube - 2 * pad, pad)
    return [_found("shape", "The model wants tiles of %s. The node cuts %s." % (sizes(want.shape[1:]), words), at,
                   "That is %s numbers against %s." % (format(wants, ","), format(sends, ",")), fix, ground="M12")], pairs


def _vision(node: Any, model: ModelFile, data: _Data) -> Tuple[List[Check], List[Pair]]:
    at = node.path()
    size, why, path = data.image(0)
    custom = str(_setting(node, "resolution", True)) == "1"
    if custom:
        size, why = _parts(node, "customresolution"), ""
    words = "%d \u00d7 %d pixels" % size[:2] if size else ""
    pairs = [Pair("input", i + 1, t.name, *_shape_type(t), words if not i else "") for i, t in enumerate(model.inputs)]
    pairs += [Pair("output", i + 1, t.name, *_shape_type(t)) for i, t in enumerate(model.outputs)]
    want = _across(model.inputs[0].shape) if len(model.inputs) == 1 and model.inputs[0].shape else None
    if want is None or size is None:
        return [_open("shape", "Whether the picture has the size the model wants", at, why + "." if why else "The model leaves it open, or it can be read in two ways.")], pairs
    if want == size[:2]:
        return [_fits("shape", "The picture has the size the model wants, %d \u00d7 %d." % want, at)], pairs
    if sorted(want) == sorted(size[:2]):
        return [_open("shape", "Whether width and height are the right way round", at, "The model doesn't say which is which.")], pairs
    pairs[0] = replace(pairs[0], wrong=("shape",))
    return [_found("shape", "The model wants a picture of %d \u00d7 %d. It gets %d \u00d7 %d." % (*want, *size[:2]), at, "",
                   "Set Inference Resolution on %s to Custom Resolution, %d x %d." % (node.name(), *want), ground="M17")], pairs


# ------------------------------------------------------------------ the answer


_FIRST = ("file", "version", "opset", "operators", "weights", "count", "wire", "attribute", "volume", "order", "kind", "type", "shape", "amount", "output")
_DOUBTS = ("order", "rows", "empty")


def _model_path(node: Any, file: _File) -> str:
    text = str(_setting(node, file.parm, True)).strip()
    return text


def check(node: Any, budget: Optional[Budget] = None, hou: Any = None, wants: bool = False) -> ModelAnswer:
    """``wants``: the question was what the model expects, so that is what the headline says."""
    meter = walk.Meter(budget)
    return _check(node, meter, walk._hou(hou), wants, {})


def _check(node: Any, meter: walk.Meter, hou: Any, wants: bool, read: Dict[str, ModelFile], alone: bool = True) -> ModelAnswer:
    kind, at = kind_of(node), node.path()
    asked = "%s %s" % ("What does the model expect on" if wants else "Does the model fit on", at)
    base = dict(asked=asked, target=at, label=walk.label(node), frame=walk.ask(hou, "frame"))
    if kind is None:
        return ModelAnswer(state=NOT_FOUND, headline="%s uses no model file." % node.name(), **base)
    checks: List[Check] = []
    pairs: List[Pair] = []
    files: List[ModelFile] = []
    notes: List[str] = []
    try:
        meter.look(node)
        for file in kind.files:
            _one_file(node, kind, file, meter, hou, read, checks, pairs, files, notes, alone)
    except _Unset as why:
        checks.append(_open("settings", "The settings of %s" % node.name(), at, "%s." % why))
    except walk.OverBudget as why:
        meter.skip(at, "stopped at the limit, %s" % why)
        checks.append(_open("limit", "Everything on %s" % node.name(), at, "The question took %s." % why))
    said = walk.failure(node)
    if said:                                    # a node that failed says needsToCook() too (measured, 22.0.508)
        notes.append("Houdini's own message on %s, from %s: %s" % (
            node.name(), "its last cook" if walk.cooked(node) else "the last time it tried", said))
    if walk.bypassed(node):
        notes.append("%s is bypassed, so the model isn't used at all." % node.name())
    if walk.locked(node):
        notes.append("%s sits inside a locked asset. Its settings can only be changed on the asset, or after unlocking it." % node.name())
    checks.sort(key=lambda c: (c.state != FOUND, _FIRST.index(c.name) if c.name in _FIRST else 99))
    checks = list(dict.fromkeys(checks))
    good = [f for f in files if f.ok]
    if good:
        checks.append(_open("run", "Whether every operator runs on the chosen Execution Provider", at, "The model was not run."))
    return ModelAnswer(state=_state(checks, bool(good), wants), headline=_headline(node, checks, files, kind, wants), checks=tuple(checks), pairs=tuple(pairs), files=tuple(files),
                       expects=" ".join(("%s: " % f.what.capitalize() if len(kind.files) > 1 else "") + expects(m) for f, m in zip(kind.files, files) if m.ok),
                       unread=tuple(meter.budget.unread), notes=tuple(notes), looked=meter.budget.used_nodes, seconds=meter.seconds, **base)


def _one_file(node, kind, file, meter, hou, read, checks, pairs, files, notes, alone) -> None:
    at = node.path()
    if kind.own and not _is(node, kind.own):
        notes.append("%s takes a model that comes with Houdini, not a file of yours." % node.name())
        checks.append(_open("file", "The %s of %s" % (file.what, node.name()), at, "It comes with Houdini."))
        return
    path = _model_path(node, file)
    if not path:
        checks.append(_found("file", "%s has no model file." % node.name(), at, "", "Choose an .onnx file in %s." % _label(node, file.parm), ground=READ))
        return
    if re.match(r"\w{2,}:", path):              # shfs: and its like are places inside Houdini
        checks.append(_open("file", "What is in %s" % path, at, "It is a place inside Houdini and not a file on disk."))
        return
    if path not in read:
        meter.tick()
        model = model_file.read(path, stop=lambda: meter.late)
        meter.tick()                            # cut off by the question's own time: that says nothing about the file
        read[path] = model
    model = read[path]
    files.append(model)
    checks += file_checks(model, node)
    notes += ["%s." % u for u in model.unread]
    if not model.ok:
        if model.state == model_file.MISSING and alone:
            _who_writes(path, node, meter, hou, checks)
        return
    if not kind.how:
        pairs += [Pair("input", i + 1, t.name, *_shape_type(t)) for i, t in enumerate(model.inputs)]
        pairs += [Pair("output", i + 1, t.name, *_shape_type(t)) for i, t in enumerate(model.outputs)]
        checks.append(_open("shape", "Whether %s sends what the model wants" % node.name(), at, "The node decides that inside, and SideFX doesn't describe it."))
        return
    data = _Data(node, meter, hou)
    if kind.how in ("tensors", "images"):
        cop = kind.how == "images"
        lead = "model_" if cop else ""
        inputs = _slots(node, lead, "input", lead + "inputs", (_cop_feed if cop else _sop_feed)(data))
        outputs = _slots(node, lead, "output", lead + "outputs", None)
        more, rows = compare(model, inputs, outputs, node.name(), at, bool(_setting(node, "domaxbatch")))
    else:
        more, rows = {"regression": _regression, "tiles": _tiles, "vision": _vision}[kind.how](node, model, data)
    checks += more + data.problems
    pairs += rows


def _label(node: Any, parm: str) -> str:
    return walk.ask(walk.ask(node.parm(parm), "parmTemplate"), "label", "") or parm


def _state(checks: Sequence[Check], good: bool, wants: bool) -> str:
    return PROVEN if any(c.state == FOUND for c in checks) or (wants and good) else UNKNOWN


def _headline(node: Any, checks: Sequence[Check], files: Sequence[ModelFile], kind: _Kind, wants: bool) -> str:
    good = [f for f in files if f.ok]
    if wants and good:
        return _wants(good[0]) if len(kind.files) == 1 else "%s uses %s." % (node.name(), count(len(good), "model"))
    found = [c for c in checks if c.state == FOUND]
    if found:
        return found[0].says
    unproven = next((c for c in checks if c.proof.endswith(UNSURE)), None)
    if unproven:
        return "%s %s" % (unproven.says, UNSURE)
    if not good:
        return "%s can't be checked. %s" % (node.name(), next((c.proof for c in checks if c.proof), "The model could not be read."))
    doubt = next((c for c in checks if c.name in _DOUBTS), None)
    if doubt:
        return "%s." % doubt.says
    amounts = [c for c in checks if c.name in ("shape", "amount", "data", "count", "type") and c.state == NOT_CHECKED]
    if amounts:
        return "Nothing that was compared on %s is wrong, and not everything could be compared." % node.name()
    return "The settings of %s and what arrives fit the model." % node.name()


def _wants(model: ModelFile) -> str:
    if not model.inputs:
        return "The model takes no input."
    if len(model.inputs) > 1:
        return "The model wants %s: %s." % (count(len(model.inputs), "input"), _listed([t.name or "one without a name" for t in model.inputs[:6]]))
    want = model.inputs[0]
    if want.kind == "tensor" and want.shape and len(want.shape) == 2 and _is_open(want.shape[0]) and not _is_open(want.shape[1]):
        return "The model wants %s in each row, as %s." % (count(want.shape[1], "number"), want.type)
    return "The model wants %s." % (tensor_words(want).replace(" " + want.type, ", as " + want.type) if want.kind == "tensor" and want.type else tensor_words(want))


# ------------------------------------------------------------------ the whole scene


_WRITERS = {("Top", "ml_trainregression"): "trains", ("Top", "ml_regressionkernel"): "trains",
            ("Sop", "ml_exampleoutput"): "examples", ("Driver", "ml_exampleraw"): "examples"}


def _each(root: Any, meter: walk.Meter, hou: Any):
    """Every node under ``root``, the shallow ones first. Nodes that take a model aren't opened:
    what is inside one belongs to it. Material networks hold none."""
    todo = [root]
    for place in todo:
        for node in walk.children(place, hou):
            meter.look(node)
            yield node
            if kind_of(node) is None and walk.category(node) != "Vop" and walk.type_name(node) not in ("materiallibrary", "matnet") \
                    and walk.ask(node, "childTypeCategory") is not None:
                todo.append(node)


def _uses(node: Any) -> bool:
    kind = kind_of(node)
    if kind is None:
        return False
    try:
        return all(_is(node, choice) for choice in kind.when)
    except _Unset:
        return True


def users(root: Any, meter: walk.Meter, hou: Any) -> Iterator[Any]:
    return (n for n in _each(root, meter, hou) if _uses(n))


def _path(text: str) -> str:
    return os.path.normcase(os.path.normpath(text)) if text else ""


def _writes(node: Any) -> Dict[str, str]:
    """The files a training or example node reads and writes, as its settings name them."""
    if _WRITERS[(walk.category(node), walk.type_name(node))] == "examples":
        return {"examples": str(_setting(node, "sopoutput", True))}
    out = {"model": "%s/%s.onnx" % (_setting(node, "modelsfolder", True), _setting(node, "modelbasename", True))}
    if walk.type_name(node) == "ml_trainregression":
        if _setting(node, "modelexportappendepoch"):
            out.pop("model")                    # then the name has a number in it that isn't known here
        out["data"] = "%s/%s.raw" % (_setting(node, "datasetfolder", True), _setting(node, "datasetbasename", True))
    return out


def _who_writes(path: str, node: Any, meter: walk.Meter, hou: Any, checks: List[Check]) -> None:
    """A missing model that a training node in this scene is set to write: that is the next move."""
    try:
        for other in _each(hou.node("/"), meter, hou):
            if _WRITERS.get((walk.category(other), walk.type_name(other))) != "trains":
                continue
            try:
                hit = _path(_writes(other).get("model", "")) == _path(path)
            except _Unset:
                continue
            if hit:
                checks[-1] = replace(checks[-1], proof="%s is set to write it, and it hasn't yet." % other.path(), fix="Cook %s to train the model." % other.name())
                return
    except walk.OverBudget:
        meter.skip("/", "the search for a node that writes the model stopped at the limit")


class _Share(Budget):
    """For one node of many: the clock of the whole question, stop included, and a count of its own."""

    def __init__(self, whole: walk.Meter):
        self._whole, self._from = whole, whole.seconds
        super().__init__(nodes=whole.budget.nodes)

    @property
    def seconds(self) -> float:
        left = self._whole.budget.seconds
        return left if left < 0 else max(left - self._from, 0.05)

    @seconds.setter
    def seconds(self, _value: float) -> None:
        """The whole question's clock decides."""


def scene(root: Any, budget: Optional[Budget] = None, hou: Any = None) -> SceneAnswer:
    hou = walk._hou(hou)
    meter = walk.Meter(budget)
    nodes, writers, whole = [], [], True
    try:
        for node in _each(root, meter, hou):
            if _uses(node):
                nodes.append(node)
            elif (walk.category(node), walk.type_name(node)) in _WRITERS:
                writers.append(node)
    except walk.OverBudget as why:
        whole = False
        meter.skip(root.path(), "stopped after %s, %s" % (count(meter.budget.used_nodes, "node"), why))
    read: Dict[str, ModelFile] = {}
    uses = []
    for node in nodes[:_SCENE_NODES]:
        if meter.seconds > meter.budget.seconds:
            whole = False
            meter.skip(node.path(), "the question reached its limit before this node was checked")
            continue
        uses.append(_check(node, walk.Meter(_Share(meter)), hou, False, read, alone=False))
    notes = ["%s more nodes use a model. They are not listed." % (len(nodes) - _SCENE_NODES)] if len(nodes) > _SCENE_NODES else []
    unread = list(meter.budget.unread) + [u for use in uses for u in use.unread]
    return SceneAnswer("Which models does %s use" % ("the scene" if root.path() == "/" else root.path()), root.path(), PROVEN if uses else NOT_FOUND, tuple(uses),
                       tuple(_training(writers, uses, whole, meter)), whole, walk.ask(hou, "frame"), tuple(dict.fromkeys(unread)), tuple(notes),
                       meter.budget.used_nodes, meter.seconds)


def _when(path: str) -> Optional[float]:
    try:
        return os.stat(path).st_mtime
    except (OSError, ValueError):
        return None


def _training(writers: Sequence[Any], uses: Sequence[ModelAnswer], whole: bool, meter: walk.Meter) -> List[Check]:
    """Only what file names and dates show. How good a model is, or what it learned, isn't here."""
    made, out = {}, []
    readers = {}
    for use in uses:
        for file in use.files:
            readers.setdefault(_path(file.path), []).append(use.target)
    for node in writers:
        try:
            made[node.path()] = (node, _writes(node))
        except _Unset as why:
            out.append(_open("training", "What %s writes" % node.name(), node.path(), "%s." % why))
    examples = {_path(files["examples"]): node for node, files in made.values() if files.get("examples")}
    for at, (node, files) in made.items():
        name = node.name()
        if meter.late:                          # each looks at files, which may lie on a slow drive
            out.append(_open("training", "What %s and the ones after it write" % name, at, "The question reached its limit."))
            break
        if "examples" in files:
            there = _when(files["examples"])
            out.append(_found("examples", "%s has not written its examples: %s isn't there." % (name, files["examples"]), at, "", "Press Save to Disk on %s." % name, ground=READ) if there is None
                       else _fits("examples", "%s has written its examples to %s." % (name, files["examples"]), at))
            continue
        if "data" in files:
            writer = examples.get(_path(files["data"]))
            there = _when(files["data"])
            if there is None:
                out.append(_found("data", "%s trains on %s, which isn't there." % (name, files["data"]), at, "",
                                  "Press Save to Disk on %s." % writer.name() if writer is not None else "Point Data Set Folder and Base Name to the examples.", ground=READ))
            elif writer is not None:
                out.append(_fits("data", "%s trains on what %s writes." % (name, writer.name()), at))
        if "model" not in files:
            out.append(_open("feeds", "Which node reads what %s trains" % name, at, "Its file names carry the epoch."))
            continue
        used = readers.get(_path(files["model"]), [])
        if used:
            out.append(_fits("feeds", "%s reads the model %s trains." % (_listed([walk_name(u) for u in used[:4]]), name), at, files["model"]))
        elif whole:
            out.append(_found("feeds", "No node reads the model %s trains, %s." % (name, files["model"]), at, "", "", ground=READ))
        old, new = _when(files["model"]), _when(files.get("data", ""))
        if old is not None and new is not None and new > old:
            out.append(_found("older", "%s is older than the examples it is trained on." % files["model"], at, "By the dates of the two files.", "Cook %s to train on them." % name, ground=READ))
    return out


__all__ = ["KINDS", "Feed", "ModelAnswer", "Pair", "SceneAnswer", "Slot", "check", "compare", "expects", "file_checks", "filled", "kind_of", "scene", "sizes", "users"]
