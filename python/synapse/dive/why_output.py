"""Which node the artist is really looking at, and what could keep it off the screen."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Tuple

from . import walk
from .facts import Check
from .measured import MEANS
from .walk import ask
from .why_checks import Reasons, found, lead, not_checked, ruled_out
from .why_ways import BLOCKED, OPEN, UNSURE


@dataclass(frozen=True)
class Seen:
    node: Any                       # None when it can't be told
    how: str                        # said in the answer
    by_flag: bool = True            # a display flag chose it, the caller didn't
    notes: Tuple[str, ...] = ()


def _up(node: Any):
    while node is not None:
        yield node
        node = ask(node, "parent")


def _flagged(network: Any) -> Any:
    shown = ask(network, "displayNode")
    if shown is not None:
        return shown
    return next((k for k in ask(network, "children", ()) or () if ask(k, "isDisplayFlagSet", False)), None)


def object_of(node: Any) -> Any:
    return next((n for n in _up(node) if walk.category(n) == "Object"), None)


def lop_network(node: Any) -> Any:
    """The outermost LOP network the node sits in, however deep in shaders or subnets."""
    found_net, below = None, None
    for n in _up(node):
        if below is not None and walk.category(below) == "Lop":
            found_net = n if walk.category(n) != "Lop" else found_net
            if walk.category(n) != "Lop":
                break
        below = n
    return found_net


def stage_display(hou: Any) -> Any:
    stage = ask(hou, "node", None, "/stage")
    return _flagged(stage) if stage is not None else None


def is_rop(node: Any) -> bool:
    return node is not None and (walk.category(node) == "Driver" or walk.type_name(node) in ("usdrender_rop", "usd_rop"))


def named(output: Any) -> Seen:
    """An output the caller gave. An object means what it displays."""
    if walk.category(output) == "Object":
        shown = ask(output, "displayNode")
        if shown is not None:
            return Seen(shown, f"The output is {shown.path()}, the node {output.path()} displays.", False)
    return Seen(output, f"The output is {output.path()}, as asked.", False)


def in_network(source: Any) -> Seen:
    """The displayed node of the network the change sits in."""
    net = lop_network(source)
    if net is not None:
        shown = _flagged(net)
        if shown is None:
            return Seen(None, f"No node in {net.path()} has the display flag.")
        return Seen(shown, f"The output is {shown.path()}, the node with the display flag in {net.path()}.")
    home = object_of(source)
    if home is None:
        return Seen(None, f"{source.path()} is not in an object or on the stage.")
    if walk.same(home, source):
        return Seen(home, f"The output is the object {home.path()} itself.")
    shown, rendered = ask(home, "displayNode"), ask(home, "renderNode")
    if shown is None:
        return Seen(None, f"No node in {home.path()} has the display flag.")
    notes = ()
    if rendered is not None and not walk.same(shown, rendered):
        notes = (f"The render flag is on another node, {rendered.path()}. This answer is about the viewport.",)
    return Seen(shown, f"The output is {shown.path()}, the node {home.path()} displays.", True, notes)


# ------------------------------------------------------------------ between the output and the eye


def gates(seen: Seen, parms: list, hou: Any, reasons: Reasons, meter: walk.Meter) -> list:
    """[(state, Check or None)] for what stands between the output node and the picture."""
    rop = is_rop(seen.node)
    out = [_updates(seen.node, hou, rop), _object(seen, rop, meter), _range(seen.node, hou, rop)]
    hops = []
    for check, state in out:
        reasons.add(check) if state == OPEN else hops.append((state, check))
    return hops


def _updates(output, hou, rop) -> Tuple[Check, str]:
    if rop:
        return ruled_out("updates", "A render works everything out again, whatever the update mode."), OPEN
    mode = str(ask(hou, "updateModeSetting", ""))
    if not mode:
        return not_checked("updates", "Houdini's update mode could not be read."), OPEN
    if "Manual" not in mode:
        return ruled_out("updates", "Updates are not set to Manual.", proof=f"The update mode is {mode}."), OPEN
    waiting = ask(output, "needsToCook")
    fix = "Set updates back to Auto Update, or press the update button."
    if waiting is False:
        return ruled_out("updates", f"Updates are set to Manual, but {output.path()} is up to date.",
                         output.path(), "Houdini says the node has nothing left to cook."), OPEN
    if waiting is None or walk.time_dependent(output):
        return not_checked("updates", f"Updates are set to Manual, and whether {output.path()} is waiting for "
                           "one can't be told.", output.path(), fix), UNSURE
    # A node goes on saying that it needs to cook after it was updated by hand (measured, 22.0.508).
    return lead("updates", f"Updates are set to Manual, so {output.path()} may still show the old result.",
                output.path(), "The update mode is Manual, and in that mode Houdini says of every changed node that it "
                "has to cook, updated or not.", fix), UNSURE


def _object(seen, rop, meter) -> Tuple[Check, str]:
    """A hidden object is only ever a lead. Its flag counts where objects are shown; an artist who is inside
    the object may still see its geometry, and where the viewport stands isn't read."""
    home = object_of(seen.node)
    if rop or home is None or walk.category(seen.node) not in ("Sop", "Object"):
        return ruled_out("object_off", "The output doesn't depend on an object's display flag."), OPEN
    if not seen.by_flag:
        return ruled_out("object_off", "The output was named, so the object's display flag doesn't decide."), OPEN
    shown = ask(home, "isObjectDisplayed")
    if shown is None:
        return not_checked("object_off", f"The display flag of {home.path()} could not be read.", home.path()), OPEN
    if shown:
        return ruled_out("object_off", f"{home.path()} is displayed.", home.path()), OPEN
    inside = home.path() + "/"
    for node in (home, *(ask(home, "children", ()) or ())[:500]):
        if meter.late:
            break
        user = next((d for d in ask(node, "dependents", ()) or () if d.path() != home.path()
                     and not d.path().startswith(inside)), None)
        if user is not None:
            return lead("object_off", f"{home.path()} is not displayed. {user.path()} reads {node.path()}, and whether "
                        "this change comes through there wasn't followed.", home.path(), fix=f"Turn on the display flag of {home.path()}, or look "
                        f"at {user.path()}."), UNSURE
    return lead("object_off", f"{home.path()} is hidden at object level, so it isn't seen from there. Inside it, the "
                "viewport may still show it.", home.path(), f"Houdini reports {home.path()} as not displayed.",
                f"If you look from object level, turn on the display flag of {home.path()}, or of what it sits in."), UNSURE


def _range(output, hou, rop) -> Tuple[Check, str]:
    span = ask(output, "parmTuple", None, "f")
    if not rop or output.parm("trange") is None or span is None:
        return ruled_out("frame_range", "The output isn't limited to a frame range."), OPEN
    mode = str(ask(output.parm("trange"), "evalAsString", ""))
    first, last = (tuple(ask(span, "eval", ()) or ()) + (None, None))[:2]
    frame = ask(hou, "frame")
    if mode in ("off", "0"):
        return ruled_out("frame_range", f"{output.path()} renders the current frame."), OPEN
    if None in (first, last, frame) or mode not in ("normal", "on", "1", "2"):
        return not_checked("frame_range", f"The frame range of {output.path()} could not be read."), UNSURE
    if first <= frame <= last:
        return ruled_out("frame_range", f"{output.path()} covers frame {frame:g}."), OPEN
    return found("frame_range", f"{output.path()} renders frames {first:g} to {last:g}. You are on frame {frame:g}.",
                 output.path(), f"The start and end frame of {output.path()} leave this frame out.",
                 "Move to a frame in the range, or widen it.", ground=MEANS), BLOCKED


# ------------------------------------------------------------------ takes


def take_gate(output: Any, parm: Any, hou: Any) -> Tuple[Check, str]:
    """A setting that belongs to a take changes only there. It matters when the render uses
    another take than the one on screen."""
    if not is_rop(output) or output.parm("take") is None:
        return ruled_out("take", "The view shows the current take, where the change was made."), OPEN
    name = ask(output.parm("take"), "evalAsString")
    if name is None:
        return not_checked("take", f"Which take {output.path()} renders could not be read.", output.path()), UNSURE
    if name in ("", "_current_"):
        return ruled_out("take", f"{output.path()} renders the current take."), OPEN
    takes = getattr(hou, "takes", None)
    here, there = ask(takes, "currentTake"), ask(takes, "findTake", None, name)
    if here is None or there is None:
        return not_checked("take", f"{output.path()} renders the take {name}, and the takes could not be read.",
                           output.path()), UNSURE

    def owner(take) -> Optional[str]:
        while take is not None:
            above = ask(take, "parent")
            held = ask(take, "hasParmTuple", None, parm.tuple())
            if held is None and above is not None:
                return None
            if held or above is None:
                return take.name()
            take = above
        return None

    mine, theirs = owner(here), owner(there)
    if mine is None or theirs is None:
        return not_checked("take", f"Which take holds {parm.path()} could not be read.", parm.path()), UNSURE
    if mine == theirs:
        return ruled_out("take", f"{output.path()} renders the take {name}, which uses the same value."), OPEN
    return found("take", f"{output.path()} renders the take {theirs if theirs == name else name}, which has its own "
                 f"value for {parm.path()}. You are in the take {here.name()}.", output.path(),
                 f"The value on screen belongs to the take {mine}, the rendered one to {theirs}.",
                 f"Switch to the take {theirs} and change it there.", ground="W08"), BLOCKED
