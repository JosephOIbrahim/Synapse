"""What a model file expects, in the panel's words. No Qt and no hou.

``story`` turns ``dive.model``'s answer into a ``View`` with a table: one line for each tensor, the
model on the left and the node on the right. For the whole scene it is one line for each node.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, List, Tuple

from synapse.dive import facts as F
from synapse.dive import model as M
from synapse.panel import dive_words as W


@dataclass(frozen=True)
class Cell:
    """What one side says of a tensor. The parts that don't fit the other side are in ``wrong``."""
    shape: str = ""
    type: str = ""
    arrives: str = ""
    wrong: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Line:
    title: str                              # "Input 1 · positions"
    model: Cell
    node: Cell


@dataclass(frozen=True)
class Table:
    heads: Tuple[str, str]
    lines: Tuple[Line, ...]


@dataclass(frozen=True)
class Use:
    """One node of the scene and the model it uses."""
    path: str
    name: str
    kind: str
    place: str                              # the networks it is in, "" at the shallowest level
    file: str
    says: str
    wrong: bool = False


@dataclass(frozen=True)
class ModelView(W.View):
    tables: Tuple[Table, ...] = ()
    uses: Tuple[Use, ...] = ()


_NOTHING_THERE = "nothing"


def story(answer: Any) -> ModelView:
    return _scene(answer) if isinstance(answer, M.SceneAnswer) else _one(answer)


# -- one node ---------------------------------------------------------------------------


def _one(answer: M.ModelAnswer) -> ModelView:
    node, found, more = W.name(answer.target), list(answer.found), ""
    first = found[0] if found else None
    if first and answer.headline != first.says:             # the question was what the model expects
        more = "It doesn't fit %s: %s" % (node, first.says)
    elif first:
        more = first.proof
    elif answer.expects:
        more = "" if answer.headline.startswith("The model ") else answer.expects
    sections = [W.Section("Also wrong", tuple(W.Item(" ".join(p for p in (c.says, c.fix) if p), _elsewhere(c.path, answer)) for c in found[1:])),
                W.Section("What it was compared on", tuple(W.Item(c.says) for c in answer.checks if c.state == F.RULED_OUT), False),
                W.Section("Not checked", W._not_checked([c for c in answer.checks if c.state == F.NOT_CHECKED]), not found),
                *(_file(f, len(answer.files) > 1) for f in answer.files if f.ok)]
    return ModelView("model", answer.asked, answer.headline, more, W.Item(first.fix, _elsewhere(first.path, answer) or answer.target) if first and first.fix else None,
                     sections=W._sections(sections, answer.unread, answer.notes), foot=W._foot(answer.frame, answer.looked), named=(answer.target,),
                     tables=_tables(answer.pairs, node))


def _elsewhere(path: str, answer: M.ModelAnswer) -> str:
    return "" if path == answer.target else path


def _tables(pairs, node: str) -> Tuple[Table, ...]:
    out = []
    for side, heads in (("input", ("The model wants", "%s sends" % node)), ("output", ("The model gives", "%s expects" % node))):
        lines = tuple(_line(p) for p in pairs if p.side == side)
        if lines:
            out.append(Table(heads, lines))
    return tuple(out)


def _line(p: M.Pair) -> Line:
    title = "%s %d%s" % (p.side.capitalize(), p.index, " \u00b7 " + p.name if p.name else "")
    model = Cell(p.model, p.model_type) if p.model else Cell(_NOTHING_THERE)
    if p.node or p.arrives:
        node = Cell(p.node, p.node_type, p.arrives, p.wrong)
    else:
        node = Cell(_NOTHING_THERE if p.wrong else "", wrong=("shape",) if p.wrong else ())
    if "node" in node.wrong:                                # all of it is one too many, or of the wrong kind
        node = replace(node, wrong=("shape", "type"))
    return Line(title, model, node)


def _size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return "%s %s" % (format(n, ",") if unit == "bytes" else "%.3g" % n, unit)
        n /= 1000


def _file(model: Any, several: bool) -> W.Section:
    """What else the file says about itself. Folded: it is for whoever exports the model."""
    rows = [model.path, "%s, %s." % (_size(model.size), W.count(model.parameters, "parameter"))]
    rows.append("Made with %s." % model.producer if model.producer else "")
    rows.append("Operator set %s, file version %s." % (model.opset or "not said", model.ir or "not said"))
    if model.operators:
        most = ["%s %d" % pair for pair in sorted(model.operators, key=lambda o: -o[1])[:6]]
        rows.append("%s: %s." % (W.count(sum(n for _, n in model.operators), "operator"), W.listed(most) + (" are the most used" if len(model.operators) > 6 else "")))
    rows += ["%s: %s" % (k, str(v)[:160]) for k, v in (model.metadata.items() if hasattr(model.metadata, "items") else model.metadata)][:4]
    title = "The file %s" % W.name(model.path.replace("\\", "/")) if several else "The file"
    return W.Section(title, tuple(W.Item(r) for r in rows if r), False)


# -- the whole scene ----------------------------------------------------------------------


def _scene(answer: M.SceneAnswer) -> ModelView:
    where = "this scene" if answer.target == "/" else W.name(answer.target)
    bad = [u for u in answer.uses if u.found]
    if not answer.uses:
        headline = "No node in %s uses a model file." % where if answer.whole else "No node that uses a model file was found before the search stopped."
    elif len(answer.uses) == 1:
        headline = "One node in %s uses a model%s." % (where, ", and it doesn't fit" if bad else "")
    else:
        headline = "%d nodes in %s use a model." % (len(answer.uses), where)
    more = "" if len(answer.uses) < 2 else "%s something wrong." % ("One of them has" if len(bad) == 1 else "%d of them have" % len(bad)) if bad else ""
    if not answer.whole and answer.uses:
        more = (more + " The search stopped at its limit, so there may be others.").strip()
    training = tuple(W.Item(" ".join(p for p in (c.says, c.fix) if p), c.path) for c in answer.training if c.state != F.NOT_CHECKED)
    open_ = W._not_checked([c for c in answer.training if c.state == F.NOT_CHECKED])
    return ModelView("model", answer.asked, headline, more, _next(bad), sections=W._sections(
        [W.Section("Training", training), W.Section("Not checked", open_)], answer.unread, answer.notes),
        foot=W._foot(answer.frame, answer.looked), named=(answer.target,), uses=tuple(_use(u) for u in answer.uses))


def _next(bad: List[M.ModelAnswer]) -> Any:
    first = next((u for u in bad if u.found[0].fix), None)
    return W.Item(first.found[0].fix, first.target) if first else None


def _use(u: M.ModelAnswer) -> Use:
    parents = u.target.strip("/").split("/")[1:-1]
    files = W.listed([W.name(f.path.replace("\\", "/")) for f in u.files])
    return Use(u.target, W.name(u.target), u.label, " \u203a ".join(parents), files,
               u.headline if u.found or not u.expects else u.expects, bool(u.found))


# -- written out --------------------------------------------------------------------------


def cell_text(cell: Cell) -> str:
    return " ".join(p for p in (cell.shape, cell.type) if p) + (" (%s)" % cell.arrives if cell.arrives else "")


def line_says(line: Line, heads: Tuple[str, str]) -> str:
    """One line of the table, for the copied text and for a screen reader."""
    right = cell_text(line.node)
    said = "%s. %s %s." % (line.title, heads[0], cell_text(line.model))
    if right:
        said += " %s %s%s." % (heads[1], right, ", which doesn't fit" if line.node.wrong else "")
    return said


def use_says(use: Use) -> str:
    return "%s (%s)%s: %s" % (use.path, use.kind, ", " + use.file if use.file else "", use.says)


def table_text(view: ModelView) -> List[str]:
    out: List[str] = []
    for table in view.tables:
        out += ["", *("- " + line_says(line, table.heads) for line in table.lines)]
    if view.uses:
        out += ["", *("- " + use_says(use) for use in view.uses)]
    return out + [""] if out and view.move else out


__all__ = ["Cell", "Line", "ModelView", "Table", "Use", "cell_text", "line_says", "story", "table_text", "use_says"]
