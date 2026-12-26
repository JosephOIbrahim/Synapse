"""The reasons a change can fail to show, in the order an artist would rule them out.

Each has a short id, what is said when it isn't there, and what is said when nobody looked.
``Reasons`` collects them for one question and never drops one: a reason that wasn't looked at
stays in the answer as NOT_CHECKED.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

from .facts import FOUND, NOT_CHECKED, RULED_OUT, Check
from .measured import UNSURE, holds

# id: (said when it is ruled out, what it is, for "not checked")
TABLE: Dict[str, Tuple[str, str]] = {
    "locked": ("The setting isn't locked.", "a locked setting"),
    "driven": ("The setting holds a typed value.", "an expression, keyframes or a reference on the setting"),
    "disabled": ("The setting isn't greyed out by another one.", "a setting greyed out by another one"),
    "cancelled": ("No expression on the way multiplies it by 0.", "settings that an expression multiplies by 0"),
    "take": ("No take keeps the change to itself.", "takes"),
    "bypass": ("No bypassed node stops the way.", "bypassed nodes"),
    "frozen": ("No locked geometry stops the way.", "nodes with locked geometry"),
    "flag": ("The display flag is not on an earlier node or another branch.", "the display flag"),
    "upstream": ("The change is on a way to the output.", "whether it feeds the output at all"),
    "switch": ("No switch picks another input.", "switches"),
    "merge_off": ("No merge has this entry turned off.", "entries turned off in a merge"),
    "unused_input": ("No subnet on the way ignores the input.", "subnet inputs nothing uses"),
    "disk": ("Nothing on the way reads a file in place of the network.", "files read in place of the network"),
    "pattern": ("Its group or pattern matches something.", "whether its group or pattern matches anything"),
    "no_effect": ("The node's result differs from its input.", "whether the node changes anything"),
    "overwritten": ("No later node was found to replace the result.", "later nodes that replace the result"),
    "opinion": ("No later USD edit replaces the value.", "later USD edits of the same value"),
    "prim": ("The primitive is on the final stage, active and visible.",
             "whether the primitive is on the final stage, active and visible"),
    "toggle": ("No switch on the primitive turns the value off.", "switches on the primitive that turn the value off"),
    "light": ("The light is on and lights something.", "light linking"),
    "material": ("The material is used by something visible.", "whether anything visible uses the material"),
    "object_off": ("The object is displayed.", "the object's display flag"),
    "frame_range": ("The render covers this frame.", "the render's frame range"),
    "updates": ("Houdini isn't holding back an update.", "whether updates are set to Manual"),
}
ORDER = tuple(TABLE)


def found(name: str, says: str, path: str = "", proof: str = "", fix: str = "", *, ground: str) -> Check:
    """A reason that is really there. ``ground`` says what that rests on, see measured.py; a rule nobody
    has seen hold in Houdini makes it a lead."""
    assert name in TABLE, name
    if not holds(ground):
        return lead(name, f"{says} {UNSURE}", path, proof, fix)
    return Check(name, FOUND, says, path, proof, fix)


def ruled_out(name: str, says: str = "", path: str = "", proof: str = "") -> Check:
    return Check(name, RULED_OUT, says or TABLE[name][0], path, proof or "Read from the scene.")


def not_checked(name: str, why: str, path: str = "", fix: str = "") -> Check:
    what = TABLE[name][1]
    return Check(name, NOT_CHECKED, f"Not checked: {what}. {why}", path, why, fix)


@dataclass(frozen=True)
class Lead(Check):
    """A check that proves nothing yet points somewhere, as "another value is what counts, and where it
    is set could not be followed". The answer then never says that nothing stops the change."""


def lead(name: str, says: str, path: str = "", proof: str = "", fix: str = "", state: str = NOT_CHECKED) -> Lead:
    return Lead(name, state, says, path, proof or says, fix)


class Reasons:
    """One answer's checks. The strongest finding for an id wins; several can be FOUND."""

    _RANK = {FOUND: 0, NOT_CHECKED: 1, RULED_OUT: 2}

    def __init__(self) -> None:
        self._by_id: Dict[str, List[Check]] = {}

    def add(self, check: Check) -> None:
        mine = self._by_id.setdefault(check.name, [])
        if check not in mine:
            mine.append(check)

    def swap(self, old: Check, new: Check) -> None:
        self._by_id[old.name] = [new if c is old else c for c in self._by_id[old.name]]

    def has(self, name: str) -> bool:
        return name in self._by_id

    def default(self, name: str, check: Check) -> None:
        if name not in self._by_id:
            self.add(check)

    def all(self) -> Tuple[Check, ...]:
        """Found ones first, then what wasn't checked, then what was ruled out."""
        flat = [c for name in ORDER for c in self._by_id.get(name, ())]
        return tuple(sorted(flat, key=lambda c: self._RANK[c.state]))
