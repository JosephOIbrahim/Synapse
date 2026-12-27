"""What an answer is made of. No Houdini and no Qt in here.

The rule behind every name below: a thing is said only as strongly as it was shown. A step is
CREATED when the data is on the node's output and on none of its inputs. It is CHANGED only when
values were compared and differ. Code that mentions a name is never proof.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Tuple

# -- what a node did to the data (Step.did) ------------------------------------------------------
CREATED = "created"        # on its output, on none of its inputs
CHANGED = "changed"        # values compared with the input they came from, and they differ
REBUILT = "rebuilt"        # the elements no longer line up, so values can't be compared one to one
PASSED = "passed"          # compared, and it is the same data
OPAQUE = "opaque"          # a loop, compiled block, simulation or solver, taken as one step
CANNOT_TELL = "cannot_tell"
DID = (CREATED, CHANGED, REBUILT, PASSED, OPAQUE, CANNOT_TELL)

# -- how a step was reached from the one after it (Step.via) -------------------------------------
WIRE, MERGE_LINK, IMPORT, INSIDE, REFERENCE, FILE = "wire", "object merge", "import", "inside", "reference", "file"

# -- the state of a whole answer (Answer.state) --------------------------------------------------
PROVEN = "proven"          # the origin is shown
PARTLY = "partly"          # some of it is shown; ``unread`` says what is missing
NEEDS_COOK = "needs_cook"  # nothing was read: Houdini would have to cook first. Ask.
NOT_FOUND = "not_found"    # the thing asked about isn't there
UNKNOWN = "unknown"        # it was looked for and can't be told

# -- one possible reason in a "why" answer (Check.state) -----------------------------------------
FOUND, RULED_OUT, NOT_CHECKED = "found", "ruled_out", "not_checked"


@dataclass(frozen=True)
class Unread:
    """A place that was not read, and why. Always shown, never swallowed."""
    path: str
    why: str


@dataclass(frozen=True)
class Step:
    """One node on the way, from the origin (first) to the node that was asked about (last)."""
    path: str
    type: str                       # Houdini's type name, as "attribwrangle"
    label: str                      # what the artist calls it, as "Attribute Wrangle"
    did: str
    proof: str                      # how that is known, in plain words
    value: str = ""                 # the value or range after this node, ready to show
    before: str = ""                # and before it, when there is one
    via: str = WIRE                 # how the next step reaches this one
    setting: str = ""               # the parameter that holds it, as "/obj/a/color1/colorr", when that is shown
    locked: bool = False            # inside a locked asset: seen, not editable
    placed: str = ""                # that asset: the node the artist put there and knows
    source: str = ""                # reach: the node this one was reached from
    off: bool = False               # reach: linked, and off or greyed out as the scene stands

    @property
    def depth(self) -> int:
        """Levels down: /obj/geo1/box1 is 2 below /obj."""
        return max(self.path.strip("/").count("/"), 0)


@dataclass(frozen=True)
class Answer:
    """``trace`` and ``reach`` give one of these."""
    asked: str                      # the question as understood, as "Cd on /obj/geo1/OUT"
    target: str
    state: str
    steps: Tuple[Step, ...] = ()    # only the steps worth showing; PASSED ones are counted in ``passed``
    passed: int = 0
    frame: Optional[float] = None
    unread: Tuple[Unread, ...] = ()
    loses: Tuple[Step, ...] = ()    # USD: opinions that are there and don't win
    notes: Tuple[str, ...] = ()     # limits that apply to this answer
    looked: int = 0                 # nodes read
    seconds: float = 0.0
    would_cook: Tuple[str, ...] = ()  # NEEDS_COOK: what would have to cook
    labels: Tuple[Tuple[str, str], ...] = ()    # settings with an encoded name: (path, what the pane calls it)

    @property
    def origin(self) -> Optional[Step]:
        return self.steps[0] if self.steps and self.steps[0].did in (CREATED, OPAQUE) else None

    @property
    def levels(self) -> int:
        """How many network levels the shown steps span."""
        depths = [s.depth for s in self.steps]
        return max(depths) - min(depths) + 1 if depths else 0


@dataclass(frozen=True)
class Check:
    """One possible reason that a change doesn't show."""
    name: str                       # a short fixed id, as "bypass"
    state: str
    says: str                       # plain words, naming the node
    path: str = ""                  # where to look
    proof: str = ""
    fix: str = ""                   # the artist's next move. SYNAPSE never does it by itself


@dataclass(frozen=True)
class Why:
    asked: str
    source: str                     # the node or setting that was changed
    output: str                     # the node the picture or the view comes from
    state: str                      # PROVEN when a FOUND check is on every way from source to output
    checks: Tuple[Check, ...] = ()
    way: Tuple[str, ...] = ()       # the path from source to output, as far as it goes
    frame: Optional[float] = None
    unread: Tuple[Unread, ...] = ()
    notes: Tuple[str, ...] = ()
    seconds: float = 0.0
    labels: Tuple[Tuple[str, str], ...] = ()    # as in Answer
    would_cook: Tuple[str, ...] = ()            # as in Answer

    @property
    def found(self) -> Tuple[Check, ...]:
        return tuple(c for c in self.checks if c.state == FOUND)

    @property
    def not_checked(self) -> Tuple[Check, ...]:
        return tuple(c for c in self.checks if c.state == NOT_CHECKED)


@dataclass
class Budget:
    """How much one question may read. Going over ends in CANNOT_TELL, never in a guess."""
    seconds: float = 8.0
    nodes: int = 4000
    values: int = 40_000_000        # numbers compared, over the whole question
    cook: bool = False              # True only after the artist said yes
    used_nodes: int = 0
    used_values: int = 0
    unread: list = field(default_factory=list)
    cook_stopped: str = ""          # the node whose cook ended before it was done, with no error


def as_dict(thing: Any) -> Any:
    """Plain data for a tool reply."""
    if hasattr(thing, "__dataclass_fields__"):
        return {k: as_dict(getattr(thing, k)) for k in thing.__dataclass_fields__}
    if isinstance(thing, (tuple, list)):
        return [as_dict(x) for x in thing]
    return thing
