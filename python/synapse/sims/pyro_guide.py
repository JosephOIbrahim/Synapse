"""The four smoke controls: what each does, its value now, and moving one of them a step.

``explain`` changes nothing. ``step`` changes one control, as one undo step.

Every sentence about an effect carries the key of the probe row it rests on, and ``PROVEN_ROWS`` says
what the probe found. A sentence whose row passed is shown as fact. One whose row failed is left out.
One that wasn't measured is shown after "By SideFX's description": without it an artist would get a name
and a number, and no meaning. So keep each to what SideFX's Pyro pages say, or plain arithmetic on it.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any, Dict

from ..core import undo_record
from ..touched import capture
from .cloth_check import _on
from .cloth_guide import _shown

MARK = "synapse_smoke"
#: The row in Commands: title, what it sends, what it says.
ROW = ("Smoke", "make a smoke test", "A small ring on the floor gives off smoke.")
#: Probe row -> True when it passed in Houdini 22.0.508, False when it failed. Left out: not measured.
#: Rows: rise, fade, half_life, churn, cooling, heat, detail, cost. Filled from scripts/pyro_probe.py by hand. Whether
#: smaller voxels look finer isn't measured.
PROVEN_ROWS: Dict[str, bool] = dict.fromkeys(("rise", "fade", "half_life", "churn", "cooling", "heat", "cost"), True)


#: Measured in 22.0.508 on 2026-12-27 (scripts/pyro_probe.py, step o). At 0.2 it ends well inside the box.
OUTGROWS = ("At a Rise of 0.4 the test ring's smoke reached the top of its limit box at frame 66 and was cut off there. Once yours "
            "has played, say \u201ccheck the smoke\u201d: it tells you whether yours does, and where to give it room.")


@dataclass(frozen=True)
class Control:
    """Sentences are ``(probe row, text)``. ``more`` is what "faster", "more" or "finer" asks for."""
    title: str
    said: str                               # how artists name it, as a pattern
    parm: str
    label: str                              # what Houdini's pane calls it
    toggle: str
    step: float                             # one step up multiplies by this, one down divides
    start: float                            # one step up from off; Churn 0.1 is the least that shows in numbers
    what: tuple
    more: tuple
    less: tuple
    watch: tuple


CONTROLS: Dict[str, Control] = {
    "rise": Control(
        "Rise", r"ris(?:e|ing)|buoyancy(?: scale| lift)?|lift|cooling(?: rate)?", "buoyancylift", "Buoyancy Scale",
        "enable_buoyancy", 2.0, 0.2,
        (("heat", "Heat lifts smoke, and Rise sets how hard."),),
        (("rise", "With more Rise the smoke climbs faster."),),
        (("rise", "With less Rise it climbs slower."),),
        (("cooling", "Smoke loses its lift as it cools. With a lower Cooling Rate it stays hot and climbs for longer."),)),
    "fade": Control(
        "Fade", r"fad(?:e|ing)|dissipation", "dissipation", "Dissipation", "enable_dissipation", 2.0, 0.02,
        (("fade", "Fade is the share of the smoke that disappears every 1/24 second."),),
        (("fade", "With more Fade it is gone sooner."),),
        (("fade", "With less Fade it lingers."),),
        (("half_life", "The number is stronger than it looks. At 0.1, half the smoke is gone in about a quarter of a second, "
                       "and at 0.02 in about 1.4 seconds."),)),
    "churn": Control(
        "Churn", r"churn(?:ing)?|turbulence", "turbulence", "Turbulence", "enable_turbulence", 2.0, 0.25,
        (("churn", "Churn adds large, rolling motion to the smoke."),),
        (("churn", "With more Churn it rolls more."),),
        (("churn", "With less Churn it rolls less."),), ()),
    "detail": Control(
        "Detail", r"detail|voxel size|voxels?", "divsize", "Voxel Size", "", 1 / 1.25, 0.0,
        (("detail", "Voxel Size is the size of the smallest cube the smoke is made of."),),
        (("detail", "Smaller voxels show finer detail."),),
        (("detail", "Larger voxels show less and cook faster."),),
        (("cost", "Half the voxel size puts eight times the voxels in the same space. The solver only works where there is smoke, "
                  "so a small test took 1.1 times as long at half the size and 1.8 times at a quarter. Large smoke pays "
                  "more, so settle the motion with large voxels first."),)),
}


@dataclass(frozen=True)
class Book:
    """The controls of one kind of setup. ``quiet`` ones can be stepped and asked about, and aren't in the overview."""
    name: str
    mark: str
    controls: Dict[str, Control]
    proven: Dict[str, bool]
    example: str
    quiet: tuple = ()


def _smoke() -> Book:
    return Book("smoke", MARK, CONTROLS, PROVEN_ROWS, "make the smoke rise slower")


def notes(text: "str | None") -> dict:
    """What the builder wrote on the object. Empty when it was edited by hand into something else."""
    try:
        kept = json.loads(text or "{}")
    except ValueError:
        return {}
    return kept if isinstance(kept, dict) else {}


def control(said: str, controls: "Dict[str, Control] | None" = None) -> str:
    """The control these words name, or ""."""
    return next((key for key, c in (controls or CONTROLS).items() if re.fullmatch(c.said, said.lower().strip())), "")


def told(*sentences, proven: "Dict[str, bool] | None" = None) -> str:
    """The sentences that may be shown: measured ones first, then the rest under SideFX's name."""
    proven = PROVEN_ROWS if proven is None else proven
    fact = [text for row, text in sentences if proven.get(row) is True]
    read = [text for row, text in sentences if row not in proven]
    return " ".join(fact + (["By SideFX's description:"] + read if read else []))


def _node(home: Any, role: str, mark: str = MARK) -> Any:
    name = notes(home.userData(mark)).get(role) if home is not None else None
    return home.node(name) if name else None


def _now(solver: Any, c: Control) -> str:
    """The value on the solver, "off" when its switch is, or "" without the node."""
    if solver is None:
        return ""
    return "off" if c.toggle and not _on(solver, c.toggle) else _shown(solver, c.parm)


def _half_life(share: float) -> str:
    seconds = -math.log(2) / math.log(1 - share) / 24
    return f"At {share:.3g}, half of the smoke is gone in about {seconds:.2g} seconds once nothing refills it."


def explain(home: Any, asked: str = "", book: "Book | None" = None) -> str:
    """One control, or the overview when ``asked`` is ""."""
    book = book or _smoke()
    solver = _node(home, "solver", book.mark)
    if asked:
        c = book.controls[asked]
        now = _now(solver, c)
        where = f"{c.label} on {solver.path()} is {now}." if now else f"In Houdini it is {c.label} on the Pyro Solver."
        if asked == "rise" and book.mark == MARK and solver is not None:
            where += f" Cooling Rate is {_shown(solver, 'tempcooling')}."
        return "\n\n".join(p for p in (f"**{c.title}**", where, told(*c.what, *c.more, *c.less, *c.watch, proven=book.proven)) if p)
    lines, read = [], []
    for c in (c for key, c in book.controls.items() if key not in book.quiet):
        now, says = _now(solver, c), " ".join(text for row, text in c.what if book.proven.get(row) is not False)
        lines.append(f"- **{c.title}** ({c.label}{', now ' + now if now else ''}){': ' + says if says else ''}")
        read += [c.title for row, _text in c.what if row not in book.proven]
    head = f"The {'three' if len(lines) == 3 else 'four'} {book.name} controls" + (f", in {home.path()}" if solver is not None else "") + "."
    tail = f"Move one at a time, such as \u201c{book.example}\u201d. Leave {'Detail' if 'detail' not in book.quiet else 'the voxel size'} for the end."
    if read:
        tail = f"What is said here about {', '.join(read)} is SideFX's description. {tail}"
    return "\n\n".join((head, "\n".join(lines), tail))


def step(home: Any, hou: Any, key: str, up: bool, book: "Book | None" = None) -> Dict[str, Any]:
    """Move one control one step. ``up`` is faster, more or finer. ``{"changed": bool, "says": str}``."""
    book = book or _smoke()
    c, solver, cache = book.controls[key], _node(home, "solver", book.mark), _node(home, "cache", book.mark)

    def left(says: str) -> Dict[str, Any]:
        return {"changed": False, "says": says + " Nothing was changed."}
    if solver is None:
        return left(f"I can't find the solver of this {book.name}. It may have been renamed or deleted.")
    if _on(cache, "loadfromdisk"):
        return left(f"This {book.name} plays from files on disk, so a change to {c.title} wouldn't show. Turn off Load from Disk on "
                    f"{cache.path()}, then ask again.")
    parm, switch = solver.parm(c.parm), solver.parm(c.toggle) if c.toggle else None
    # Detail is three numbers: the points and the source volumes have the solver's voxel size.
    sized = (("points", "particlesep"), ("rasterize", "voxelsize")) if key == "detail" else ()
    others = [node.parm(name) for node, name in ((_node(home, role, book.mark), name) for role, name in sized) if node is not None]
    driven = next((p for p in (parm, switch, *others) if p is not None and (p.isLocked() or p.keyframes())), None)
    if driven is not None:
        return left(f"{driven.path()} is locked, animated or driven by an expression, so I left it to you.")
    was, value = _now(solver, c), float(parm.eval())
    on = switch is None or bool(switch.eval())
    if value < 0:
        return left(f"{c.label} is {value:.3g}, below 0, which a step can't make sense of.")
    if not up and (not on or value == 0):
        return left(f"{c.title} is already at nothing.")
    if key == "detail" and value == 0:
        return left(f"{c.label} is 0, so there is nothing to step from.")
    if on and value > 0:
        new = value * (c.step if up else 1 / c.step)
    else:
        new = value or c.start
    new = min(1.0, new) if key == "fade" else new
    if on and new == value:
        return left(f"{c.title} is already at its highest, {value:.3g}.")
    with undo_record.build(f"SYNAPSE: {book.name} {c.title.lower()}", hou.undos) as step:
        step.words = f"{c.title} of the {book.name}"
        written = capture.before([p for p in (switch, parm, *others) if p is not None], hou)
        if switch is not None and not on:
            switch.set(1)
        before = [p.eval() for p in others]
        parm.set(new)
        for p, old in zip(others, before):
            p.set(old * new / value)
        capture.after(written, book.name + "_step", hou)
    parts = [f"**{c.title}** was {was} and is now {_now(solver, c)}. It is {c.label} on {solver.path()}."]
    look = list(c.more if up else c.less)
    if key == "fade" and 0 < new < 1:
        look.append(("half_life", _half_life(new)))
    if key == "detail":
        look.append(("cost", f"One step {'finer' if up else 'coarser'} is about {'twice' if up else 'half'} the voxels in the same space."))
    says = told(*look, proven=book.proven)
    parts.append(f"What to look for. {says}" if says else "")
    if key == "detail" and not up:
        size = notes(home.userData(book.mark)).get("size")
        if size and size / new < 10:
            parts.append(f"The source is now only about {size / new:.0f} voxels long. Below 10 its shape can't show.")
    if key == "rise" and up and book.mark == MARK and new >= 2 * c.start:
        parts.append(OUTGROWS)
    first = notes(home.userData(book.mark)).get("start", 1)
    shown = home.isDisplayFlagSet()
    parts.append(f"Go back to frame {first}{'' if shown else ', turn on the display flag of ' + home.path()} and play again to see it." + (
        " Houdini may already be simulating up to the frame you are on." if shown and hou.frame() > first else ""))
    return {"changed": True, "says": "\n\n".join(p for p in parts if p)}
