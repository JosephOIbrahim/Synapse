"""The shapes every part of the scene-recipe package agrees on. No hou, no pxr.

A recipe turn runs in five steps, each owned by one module:

1. ``surface``  the tool text the model sees; it returns a recipe id and values
2. ``reader``   reads the scene into ``SceneFacts`` (the only input a recipe gets)
3. ``library``  ``Recipe.prepare(facts, values)`` returns a ``BuildPlan`` or a ``Refusal``
4. ``engine``   builds the plan as one undo step
5. ``reader`` + ``receipt``  read the scene back, judge ``BuildPlan.checks``, write the text

The model never writes step 5. A check that could not be read is ``UNKNOWN``,
and UNKNOWN never counts as met.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Protocol, Union, runtime_checkable

MET, NOT_MET, UNKNOWN = "met", "not_met", "unknown"

#: Every kind of check the reader can judge, with the params it needs.
#: Node paths are absolute. ``at`` is the LOP whose cooked stage is read.
CHECK_KINDS: Mapping[str, tuple[str, ...]] = {
    "node": ("path", "type"),                     # exists; type compared without its ::version
    "wire": ("source", "target", "input"),        # target's input holds source, output 0
    "parm": ("path", "parm", "value"),            # evaluated value (floats: 1e-4 relative)
    "display": ("path",),                         # this node holds the network's display flag
    "no_errors": ("paths",),                      # no node reports an error after cooking
    "prim": ("at", "prim", "type"),               # composed prim is active, defined, of this type
    "prim_attr": ("at", "prim", "attr", "value"), # composed attribute value
    "rel": ("at", "prim", "rel", "target"),       # relationship targets exactly this path
    "bound": ("at", "prim", "material"),          # computed binding, and the material has a surface
    "geometry": ("at", "root"),                   # at least one drawable prim with points under root
    "copies": ("at", "root", "count"),            # instancers under root draw exactly this many copies
    "kept": ("at", "prims"),                      # prims from before the build still compose here
}


@dataclass(frozen=True)
class Check:
    """One line of a recipe's checklist. ``says`` is the artist's wording."""
    kind: str
    says: str
    params: Mapping[str, Any]

    def __post_init__(self):
        if self.kind not in CHECK_KINDS:
            raise ValueError("unknown check kind: %s" % self.kind)
        if set(self.params) != set(CHECK_KINDS[self.kind]):
            raise ValueError("%s needs %s" % (self.kind, ", ".join(CHECK_KINDS[self.kind])))


@dataclass(frozen=True)
class CheckResult:
    check: Check
    status: str          # MET | NOT_MET | UNKNOWN
    found: str = ""      # what the scene says instead, in plain words; "" when met


@dataclass(frozen=True)
class NodeFact:
    path: str
    type: str                               # full name, "light::2.0"
    inputs: tuple[tuple[int, str, int], ...] = ()   # (input, source path, source output)
    display: bool = False


@dataclass(frozen=True)
class PrimFact:
    path: str
    type: str


@dataclass(frozen=True)
class SceneFacts:
    """What a recipe may know. ``None`` means "could not be read", never "none"."""
    parent: str                             # network to build in, "/stage"
    parent_exists: bool
    category: str | None                    # child category, "Lop"
    editable: bool | None                   # False inside a locked asset
    display: str | None                     # display node path; None with display_known True: none set
    display_known: bool
    nodes: tuple[NodeFact, ...] = ()
    prims: tuple[PrimFact, ...] | None = None        # composed at the display node
    bounds: tuple[tuple[float, float, float], tuple[float, float, float]] | None = None
    #: world bounds (min, max) of prims a recipe asked about, by prim path
    prim_bounds: Mapping[str, Any] = field(default_factory=dict)
    #: SOP sources a recipe asked about: path -> {"exists", "category", "has_geometry"}
    sources: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    up_axis: str | None = None              # "Y" | "Z"
    cameras: Mapping[str, tuple[float, float, float]] = field(default_factory=dict)     # prim -> where it stands


@dataclass(frozen=True)
class Slot:
    """One typed value the model fills in. Validated by SYNAPSE, not trusted."""
    name: str
    kind: str       # choice | number | integer | flag | name | prim_path | node_path | color | resolution
    says: str       # tool text, short
    required: bool = False
    default: Any = None
    choices: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None


@dataclass(frozen=True)
class Refusal:
    """Nothing was written. ``why`` and ``next_step`` are shown to the artist."""
    code: str
    why: str
    next_step: str = ""


@dataclass(frozen=True)
class InnerNode:
    """A node built inside one of the plan's nodes (a shader in a Material Library)."""
    inside: str          # id of a node in ``BuildPlan.nodes``
    type: str
    name: str
    parms: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Unlock:
    """Values Houdini refuses until a parameter's own callback has run.

    Setting a menu from a script does not run its callback; ``press`` does.
    """
    node: str            # id of a new node in ``BuildPlan.nodes``
    press: str           # the parameter whose callback runs first
    parms: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BuildPlan:
    """Everything the engine needs, and everything the receipt is judged against.

    ``nodes`` and ``connections`` use synapse_solaris_build_graph's own shape.
    The display node, when there is one, is listed first with ``existing: true`` and
    is never changed. Every other node is new, but for a light put before the render
    settings: the nodes on both sides of it are listed too, and the later one reads it.
    """
    recipe: str
    title: str                               # "Solaris light rig"
    parent: str
    values: Mapping[str, Any]                # validated, defaults filled in
    nodes: tuple[Mapping[str, Any], ...]
    connections: tuple[Mapping[str, Any], ...]
    display: str                             # id of the node that takes the display flag
    checks: tuple[Check, ...]
    inner: tuple[InnerNode, ...] = ()
    unlocks: tuple[Unlock, ...] = ()
    still_open: tuple[str, ...] = ()         # what the recipe does not do, plain words
    chosen: tuple[str, ...] = ()             # values SYNAPSE picked, not the artist


@runtime_checkable
class Recipe(Protocol):
    id: str
    title: str
    summary: str                 # one line of tool text: when to use it, and when not
    slots: tuple[Slot, ...]

    def prepare(self, facts: SceneFacts, values: Mapping[str, Any]) -> Union[BuildPlan, Refusal]:
        """Pure: no hou, no pxr, no I/O. ``values`` are already validated."""


@dataclass(frozen=True)
class Change:
    """One difference between two reads of a network."""
    kind: str      # added | removed | rewired | parm | display | retyped
    path: str
    detail: str = ""


@dataclass(frozen=True)
class Receipt:
    """Read from the scene. ``text()`` lives in ``receipt.render_text``."""
    outcome: str                             # built | partial | refused | failed | changed | unchanged
    title: str
    made: tuple[str, ...] = ()               # node paths found in the scene
    display: str | None = None
    results: tuple[CheckResult, ...] = ()
    changes: tuple[Change, ...] = ()
    still_open: tuple[str, ...] = ()
    chosen: tuple[str, ...] = ()
    elsewhere: tuple[Change, ...] | None = None   # changes outside what was asked for; None: not read
    why: str = ""                            # refused and failed only
    next_step: str = ""
    undo: str = ""                           # the true undo sentence for this outcome
    may_remain: bool = False                 # failed, and new nodes may still be in the scene

    @property
    def met(self) -> int:
        return sum(r.status == MET for r in self.results)

    def to_dict(self) -> dict:
        return asdict(self)
