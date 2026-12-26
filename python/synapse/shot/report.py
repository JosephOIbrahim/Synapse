"""The form of the two answers. Plain data: no Qt, no hou, no pxr.

The reading side states facts here, and the panel puts them into words. A field that says what was
not read is never left out: an unfinished read must not look like a clean one.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Tuple

# -- check this shot ------------------------------------------------------------------------

# Which group a line stands under.
WILL_BITE, UNSURE, STANDS_IN = "will bite", "unsure", "stands in"

# WILL_BITE
BARE = "no material"                    # no shape of it has one
BROKEN = "broken material"              # target: the material path that leads nowhere or shades nothing
CLIPPED = "clipped"                     # target: "near" or "far"; whole: nothing of it is left in the picture
SEES_NOTHING = "camera sees nothing"    # path: the camera
LIGHT_MISSES = "light misses"           # path: a rectangle, disk or spot light with every object behind it
FILE = "missing file"                   # target: the file; setting: where it is named
# UNSURE. BROKEN, CLIPPED, LIGHT_MISSES and FILE stand here when the read can't be certain.
PART = "part has a material"
NO_CAMERA = "no camera"                 # path: "" or the one that is named and isn't there
NO_LIGHT = "no light"                   # nothing on the stage lights anything
LINKED_TO_NOTHING = "linked to nothing"  # a light whose links reach no object. It doesn't count as a light
NO_OBJECTS = "no objects"
# STANDS_IN
BOX, PROXY = "drawn as a box", "only a proxy"

#: What this check never looks at. The answer says so every time.
NOT_CHECKED = ("noise", "motion blur", "whether caches are current")


@dataclass(frozen=True)
class Line:
    group: str
    kind: str
    path: str                           # a prim path; "" when the line is about the whole shot
    target: str = ""
    setting: str = ""
    whole: bool = False
    node: str = ""                      # the Houdini node a click goes to, "" when it isn't known


@dataclass(frozen=True)
class Report:
    lines: Tuple[Line, ...] = ()
    node: str = ""                      # the render node
    source: str = ""                    # the node whose stage was read: what feeds it
    frame: float = 0.0
    camera: str = ""
    read: int = 0                       # objects looked at to the end
    total: int = 0                      # objects there are; 0 with ``finished`` off: not even counted
    finished: bool = False
    unread: Tuple[Tuple[str, str], ...] = ()    # (path, why): in the shot, and not read
    not_checked: Tuple[str, ...] = NOT_CHECKED
    no_aim: Tuple[str, ...] = ()        # lights without an aim to check (dome, distant, sphere)
    why: str = ""                       # no answer at all, and why
    stopped: bool = False               # by the artist
    choose: Tuple[str, ...] = ()        # several render nodes: which one?
    would_cook: Tuple[str, ...] = ()    # it has to be cooked first, and nobody said yes yet
    seconds: float = 0.0


# -- what changed ---------------------------------------------------------------------------

# Kinds of change. ``COMPARED`` is what ``mark`` reads. It and ``NOT_COMPARED`` change only together with it.
ADDED, GONE, VALUE, MOVED, WIRED, BOUND_TO = "added", "gone", "value", "moved", "wired", "material"

COMPARED = (
    "objects, lights, cameras and materials that are there or gone, and whether they are shown",
    "where an object, a light or a camera stands (its own transform, so a moved group is one change)",
    "every setting of a light and of a light filter, with what it is linked to",
    "every setting of a camera",
    "the material that an object or a part of it has",
    "every input of a shader that a material uses, and how the shaders are wired",
    "render settings, with the camera, the size and the passes",
    "the files that textures and assets come from, and the variants that are picked",
    "Karma's settings on objects and groups, how a shape is subdivided and whether it is double sided",
    "which copies an instancer places, and how many",
)
NOT_COMPARED = (
    "point positions and other geometry data such as normals or UVs",
    "an object's display color and any setting of it that isn't named as compared",
    "where the copies of an instancer stand or how they are turned and sized",
    "the settings of things of a type this Houdini doesn't know",
    "what is inside textures",
    "other frames than the marked one and which value clips are read",
    "layers of other departments that were replaced in place",
)


@dataclass(frozen=True)
class Change:
    kind: str
    path: str
    setting: str = ""                   # as an artist reads it: "exposure", not "inputs:exposure"
    before: Any = None                  # None: it had no such thing
    after: Any = None
    node: str = ""


@dataclass(frozen=True)
class Difference:
    changes: Tuple[Change, ...] = ()
    name: str = ""                      # the mark it was compared with
    marked: str = ""                    # when that was, local time, ISO
    names: Tuple[str, ...] = ()         # every mark beside this scene, newest first
    node: str = ""
    source: str = ""
    frame: float = 0.0
    marked_frame: float = 0.0
    marked_node: str = ""
    finished: bool = False
    unread: Tuple[Tuple[str, str], ...] = ()
    not_compared: Tuple[str, ...] = NOT_COMPARED
    why: str = ""                       # no answer, and why. "no mark" when nothing was marked yet
    stopped: bool = False
    choose: Tuple[str, ...] = ()
    would_cook: Tuple[str, ...] = ()
    seconds: float = 0.0


@dataclass(frozen=True)
class Marked:
    name: str = ""
    file: str = ""
    frame: float = 0.0
    node: str = ""
    finished: bool = False              # off: nothing was written
    replaced: bool = False              # never True unless the caller said that it may
    why: str = ""
    stopped: bool = False
    choose: Tuple[str, ...] = ()
    would_cook: Tuple[str, ...] = ()
    more: Mapping[str, Any] = field(default_factory=dict)
