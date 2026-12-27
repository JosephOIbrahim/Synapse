"""What the main cloth controls do to the picture, with the value each has now.

``explain`` reads the scene and changes nothing. ``control`` and ``complaint`` turn an
artist's words into a key of the tables, for ``prompts.cloth``. The effects come from
SideFX's pages on the Vellum Solver, Vellum Constraints and Vellum tips. Nothing here is a
promise about a look: only the shot can say that.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

MARK = "synapse_cloth"
#: The row in Commands: title, what it sends, what it says.
ROW = ("Vellum cloth", "make a cloth sim", "A sheet of light cloth falls over a ball.")
CONSTRAINTS, SOLVER = "constraints", "solver"
_NODE = {CONSTRAINTS: "Vellum Constraints", SOLVER: "Vellum Solver"}


@dataclass(frozen=True)
class Control:
    """``parms`` are the ones shown, as ``(name, what Houdini's pane calls it)``."""
    title: str
    said: str                               # how artists name it, as a pattern
    node: str
    parms: tuple[tuple[str, str], ...]
    short: str                              # one line, for the overview
    up: str
    down: str
    watch: str                              # what it costs, or the usual trap


#: The first five are the ones the overview explains.
CONTROLS: dict[str, Control] = {
    "bend_stiffness": Control(
        "Bend stiffness", r"bend(?:ing)?(?: stiffness| strength)?", CONSTRAINTS, (("bendstiffness", "Bend > Stiffness"),),
        "how much the cloth resists folding. Higher gives fewer, broader folds. Lower gives smaller, softer ones.",
        "Up: the cloth holds its shape and folds in fewer, broader bends.",
        "Down: it goes limp and takes smaller folds.",
        "Change it by factors of 10, because small steps hardly show. A finer mesh needs a higher value for the same curve, "
        "and a coarse mesh can't show small folds however low this is. A very high value beside hard pins can make the solve unstable."),
    "iterations": Control(
        "Constraint iterations", r"(?:constraint )?iterations|niter", SOLVER, (("niter", "Constraint Iterations"),),
        "how hard the solver works to reach the stiffness you set. Too few and the cloth stretches.",
        "Up: the cloth stretches less and gets closer to the stiffness you set.",
        "Down: faster, and more rubbery.",
        "SideFX suggests starting from the number of edges between the two farthest points, so a finer mesh needs more. "
        "Solve time goes up with it, in every substep."),
    "substeps": Control(
        "Substeps", r"sub[- ]?steps?", SOLVER, (("substeps", "Substeps"),),
        "how many pieces each frame is cut into. More of them catch fast motion and fast collisions.",
        "Up: fast cloth and fast colliders are caught more often instead of passing through.",
        "Down: faster, and more likely to miss a quick collision.",
        "The constraint iterations run again in every substep, so doubling this is close to doubling the solve time. "
        "For cloth that only stretches, more iterations are usually cheaper."),
    "thickness": Control(
        "Thickness", r"(?:cloth )?thickness|pscale", CONSTRAINTS,
        (("dothickness", "Thickness menu"), ("thickness", "Thickness"), ("thicknessscale", "Edge Length Scale")),
        "how far the cloth keeps from itself and from the collider.",
        "Up: layers and the collider keep a wider gap, and thin things are harder to pass through.",
        "Down: the cloth sits closer, and passes through more easily.",
        "It is a radius on each point (pscale), not a rendered thickness. Keep it below the length of the mesh edges, or the cloth starts out "
        "colliding with itself."),
    "stretch_stiffness": Control(
        "Stretch stiffness", r"stretch(?:ing)?(?: stiffness| strength)?", CONSTRAINTS, (("stretchstiffness", "Stretch > Stiffness"),),
        "how strongly the cloth pulls back to its own size.",
        "Up: it pulls back to its rest size harder.",
        "Down: it gives, like elastic.",
        "Change it by factors of 10. If it is already high and the cloth still stretches, this isn't what holds it back: "
        "raise Constraint Iterations."),
    "density": Control(
        "Density", r"(?:cloth )?density|mass|weight", CONSTRAINTS, (("domass", "Mass menu"), ("density", "Density")),
        "how heavy the cloth is for its size.",
        "Up: heavier. Wind moves it less, and it pushes other Vellum pieces harder.",
        "Down: lighter, and easier for wind and other pieces to move.",
        "It only counts while the Mass menu is on one of its two Calculate choices. Weight also changes how strongly the "
        "constraints hold, so look at the stretch again afterwards."),
    "damping": Control(
        "Damping ratio", r"(?:constraint |stretch |bend )?damping(?: ratio)?", CONSTRAINTS,
        (("stretchdampingratio", "Stretch > Damping Ratio"), ("benddampingratio", "Bend > Damping Ratio")),
        "takes the shaking out of stiff cloth.",
        "Up: less jitter where stiff cloth buzzes.",
        "Down: livelier, and more likely to shake.",
        "Keep it below 1. Too much stops the cloth from reaching the shape its stiffness asks for."),
    "velocity_damping": Control(
        "Velocity damping", r"(?:velocity|motion|air) damping", SOLVER, (("veldamping", "Forces > Velocity Damping"),),
        "slows all of the cloth's motion.",
        "Up: everything slows down and settles sooner.",
        "Down: the motion keeps its energy. At 0 it does nothing.",
        "It is blunt. It takes out the motion you want along with the motion you don't."),
    "friction": Control(
        "Friction", r"(?:static |dynamic |self )?friction|static threshold|dynamic scale", SOLVER,
        (("static_threshold", "Static Threshold"), ("dynamic_scale", "Dynamic Scale"), ("friction", "Enable External"), ("selffriction", "Enable Self")),
        "whether the cloth grips the collider or slides off it.",
        "Up: with a higher Static Threshold it grips steeper slopes, and with a higher Dynamic Scale a slide slows down sooner.",
        "Down: it lets go and slides.",
        "Static Threshold is roughly the tangent of the steepest slope that still holds, so 0.5 is about 27 degrees and 1 is 45. "
        "Enable External is for the collider, Enable Self is for cloth on cloth."),
    "self_collisions": Control(
        "Self collisions", r"self[- ]?collisions?", SOLVER, (("doselfcollisions", "Self Collisions"),),
        "whether folds of the cloth stop each other.",
        "On: folds land on each other and pile up.",
        "Off: there is less to solve, and folds pass through each other.",
        "If the cloth cuts through itself at the first frame, it can't untangle cleanly. Fix the start shape first."),
    "wind": Control(
        "Wind", r"(?:built[- ]?in )?wind(?: speed| drag)?", SOLVER,
        (("dowind", "Wind > Activation"), ("wind", "Built-in Wind"), ("windspeed", "Built-in Wind Speed"), ("winddrag", "Built-in Wind Drag")),
        "a steady wind. Built-in Wind is the direction, Built-in Wind Speed scales it.",
        "Up: more speed or more drag carries the cloth further.",
        "Down: at 0 0 0 it acts as still air, which still slows the cloth.",
        "It is the same everywhere and doesn't gust. How a flag flaps also depends on Normal Drag and Tangent Drag, on the Drag part of the "
        "Vellum Constraints node: they need to differ."),
    "ground": Control(
        "Ground plane", r"ground(?: plane| position| height)?", SOLVER, (("useground", "Ground Plane"), ("groundpos", "Ground Position")),
        "a flat floor the cloth can land on.",
        "On: the cloth stops at the height in Ground Position, the middle number.",
        "Off: only the collider stops it.",
        "It is flat, and it is not part of what you render. Uneven ground has to come in as the collider."),
    "layer_shock": Control(
        "Layer shock", r"layer[- ]?shock|layers?", SOLVER, (("layershock", "Layer Shock"),),
        "lets an under layer push the layer above it, and not the other way around.",
        "Up: lower layers count as that many times heavier where layers collide, so the upper one gives way.",
        "Down: the layers push each other more evenly.",
        "It goes by the Layer number on the Vellum Constraints nodes. A single cloth has no lower layer, so there it has nothing to do."),
}
OVERVIEW = tuple(CONTROLS)[:5]
#: Shown as "1 x 1e-4": the number beside the box is a power of ten.
_POWER = {"bendstiffness": "bendstiffnessexp", "stretchstiffness": "stretchstiffnessexp"}

@dataclass(frozen=True)
class Complaint:
    wrong: str                              # what the cloth does, as in "why is the cloth ..."
    wanted: str                             # what it should do, as in "how do I make the cloth ..."
    do: str
    show: tuple[str, ...]                   # controls, the one to change first


_THE_OTHER = r"(?: (?:the|my) (?:collider|collision|object|geometry|geo|ground|table|ball|sphere|body|character)| itself)?"
COMPLAINTS: dict[str, Complaint] = {
    "stretches": Complaint(
        r"(?:stretch(?:y|es|ing|ed)?|rubbery|elastic|saggy|sag(?:s|ging)?)(?: (?:so|too) much| out| a lot)?",
        r"(?:less (?:stretchy|rubbery|elastic|saggy)|stretch less|not stretch|stop stretching)",
        "Raise Constraint Iterations first. If the cloth also moves fast, raise Substeps next.", ("iterations", "substeps", "stretch_stiffness")),
    "limp": Complaint(
        r"limp|floppy", r"stiff(?:er)?|less (?:limp|floppy)|hold its shape",
        "Raise bend stiffness, by a factor of 10 at a time.", ("bend_stiffness",)),
    "stiff": Complaint(
        r"stiff", r"soft(?:er)?|floppier|less stiff|more wrinkl(?:es|y)|more folds|wrinkle more|fold more",
        "Lower bend stiffness, by a factor of 10 at a time. For smaller folds the mesh has to be fine enough to show them.", ("bend_stiffness",)),
    "passes_through": Complaint(
        r"(?:(?:go(?:es|ing)?|pass(?:es|ing)?|fall(?:s|ing)?|clip(?:s|ping)?|pok(?:es|ing)|poke) (?:right |straight )?through%s|"
        r"(?:intersect(?:s|ing)?|penetrat(?:es|ing|e))(?: with)?%s)" % (_THE_OTHER, _THE_OTHER), r"not (?:go|pass|fall|clip|poke) through%s" % _THE_OTHER,
        "Raise Substeps first, which is what fast motion needs. Then look at Thickness, and at whether the two already touch at the first frame.",
        ("substeps", "thickness")),
    "shakes": Complaint(
        r"jitter(?:s|ing|y)?|shak(?:es|ing|y|e)|buzz(?:es|ing)?|vibrat(?:es|ing|e)", r"stop (?:jittering|shaking|vibrating)|less (?:jittery|shaky)",
        "Raise the damping ratio on the part that shakes, stretch or bend, and keep it below 1.", ("damping", "iterations")),
    "restless": Complaint(
        r"(?:never|not) settl(?:es|ing)|moving forever", r"settle(?: down| faster| sooner)?|come to rest|calm(?:er| down)|stop moving",
        "Raise Velocity Damping a little at a time.", ("velocity_damping",)),
    "slides": Complaint(
        r"(?:slid(?:es|ing|e)|slip(?:s|ping|pery)?)(?: off| down)?%s" % _THE_OTHER,
        r"(?:not (?:slide|slip)|stop (?:sliding|slipping))(?: off| down)?%s|grip(?: more| better)?%s|less slippery" % (_THE_OTHER, _THE_OTHER),
        "Raise Static Threshold so the cloth grips steeper slopes.", ("friction",)),
    "light": Complaint(r"light", r"heav(?:y|ier)", "Raise Density.", ("density",)),
    "heavy": Complaint(r"heavy", r"light(?:er)?", "Lower Density.", ("density",)),
    "slow": Complaint(
        r"slow to (?:solve|sim|simulate|cook)", r"(?:sim|simulate|solve|cook) (?:faster|quicker)",
        "Substeps and Constraint Iterations multiply each other, so lower those first and watch the stretch. A coarser mesh also has less to solve.",
        ("substeps", "iterations")),
}


def control(said: str) -> str:
    """The control these words name, or ""."""
    said = re.sub(r"\s+", " ", said.lower()).strip()
    return next((key for key, c in CONTROLS.items() if re.fullmatch(c.said, said)), "")


def complaint(said: str, wanted: bool = False) -> str:
    """The complaint these words make, or "". ``wanted``: they say what the cloth should do,
    so "stiff" asks for the opposite of what it does in "why is it so stiff"."""
    said = re.sub(r"\s+", " ", said.lower()).strip()
    return next((key for key, row in COMPLAINTS.items() if re.fullmatch(row.wanted if wanted else row.wrong, said)), "")


# -- the values in the scene -----------------------------------------------------------

def _nodes(home: Any) -> dict:
    """The cloth's own nodes by role. A role is left out when its node is gone."""
    if home is None:
        return {}
    try:
        kept = json.loads(home.userData(MARK) or "{}")
    except ValueError:                              # edited by hand: then no value is shown
        return {}
    nodes = {role: home.node(kept[role]) for role in _NODE if isinstance(kept, dict) and kept.get(role)}
    return {role: node for role, node in nodes.items() if node is not None}


def _shown(node: Any, name: str) -> str:
    """One value as an artist reads it in the pane, or "" when the node hasn't got it."""
    many = node.parmTuple(name)
    if many is None:
        return ""
    many = list(many)
    if len(many) > 1:
        return " ".join("%g" % p.eval() for p in many)
    parm = many[0]
    kind = parm.parmTemplate().type().name()
    if kind == "Toggle":
        return "on" if parm.eval() else "off"
    if kind == "Menu":
        items, labels = parm.menuItems(), parm.menuLabels()
        token = parm.evalAsString()
        return labels[items.index(token)] if token in items and len(labels) == len(items) else token
    value = "%g" % parm.eval()
    power = node.parm(_POWER[name]) if name in _POWER else None
    return "%s x 1e%s" % (value, power.evalAsString()) if power is not None else value


def _now(key: str, nodes: dict) -> str:
    """The value of every parameter of the control, in words. "" without the node."""
    c = CONTROLS[key]
    node = nodes.get(c.node)
    if node is None:
        return ""
    idle = _idle(node) if key == "thickness" else ""
    shown = [(label, _shown(node, name)) for name, label in c.parms if name != idle]
    return ", ".join("%s is %s" % pair for pair in shown if pair[1])


def _idle(node: Any) -> str:
    """Of the two thickness numbers, the one the menu leaves unused."""
    menu = node.parm("dothickness")
    return "thickness" if menu is not None and menu.evalAsString().startswith("calc") else "thicknessscale"


def _one(key: str, nodes: dict) -> str:
    c = CONTROLS[key]
    now, node = _now(key, nodes), nodes.get(c.node)
    where = "On %s: %s." % (node.path(), now) if now else "On the %s node: %s." % (
        _NODE[c.node], ", ".join(label for _name, label in c.parms))
    return "**%s**\n\n%s\n\n- %s\n- %s\n\n%s" % (c.title, where, c.up, c.down, c.watch)


def explain(home: Any, hou: Any, asked: str = "") -> str:
    """``asked`` is a key of ``CONTROLS`` or ``COMPLAINTS``, or a control's name in words. "" gives the main ones."""
    nodes = _nodes(home)
    if asked in COMPLAINTS:
        row = COMPLAINTS[asked]
        return "%s\n\n%s" % (row.do, "\n\n".join(_one(key, nodes) for key in row.show))
    key = asked if asked in CONTROLS else control(asked)
    if key:
        return _one(key, nodes)
    lines = []
    for key in OVERVIEW:
        c, now = CONTROLS[key], _now(key, nodes)
        lines.append("- **%s**%s: %s" % (c.title, " (%s)" % now if now else "", c.short))
    *rest, last = (c.title.lower() for k, c in CONTROLS.items() if k not in OVERVIEW)
    head = "The five cloth controls to reach for first%s." % (", in %s" % home.path() if nodes else "")
    return "%s\n\n%s\n\nThe others are %s and %s. Ask about any of them, such as \u201cwhat does friction do on the cloth\u201d." % (
        head, "\n".join(lines), ", ".join(rest), last)
