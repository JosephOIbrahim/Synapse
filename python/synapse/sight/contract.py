"""What passes between the parts of sight. No hou, no Qt, no cv2, no numpy.

Sight compares a picture from before a prompt's change with one from after it.
docs/SIGHT.md has the whole design. The three rules every part keeps:

* It never raises into its caller. A problem is a status and a reason.
* "Could not tell" is an answer. Nothing turns it into "nothing changed".
* It reports what the pictures show, never what caused it.
"""
from __future__ import annotations

from dataclasses import dataclass, field

CHANGED = "changed"          # a difference above the noise was found
UNCHANGED = "unchanged"      # both pictures were compared and none was found
UNCLEAR = "unclear"          # compared, or tried to, and cannot say
NOT_LOOKED = "not_looked"    # no comparison was tried; ``why`` says the reason
STATUSES = (CHANGED, UNCHANGED, UNCLEAR, NOT_LOOKED)

#: Most lines handed to a receipt.
RECEIPT_LINES = 4


@dataclass(frozen=True)
class View:
    """What decides whether two viewport pictures can be compared at all."""

    viewer: str                       # Scene Viewer pane name
    viewport: str
    network: str                      # what the viewer shows, such as /stage
    camera: str                       # camera path, "" for a free view
    transform: tuple                  # view and projection numbers, rounded
    size: tuple                       # the viewport's own pixels, (width, height)
    frame: float
    renderer: str                     # Hydra renderer, "" outside Solaris
    shown: str = ""                   # the node whose result the viewer shows
    display: tuple = ()               # shading, lighting, exposure and visibility choices


@dataclass(frozen=True)
class Shot:
    """One picture on disk, or why there is none."""

    path: str = ""
    view: View | None = None
    took_ms: float = 0.0              # time spent on Houdini's main thread
    why: str = ""                     # set exactly when path is ""


@dataclass(frozen=True)
class Region:
    """One area that differs. Positions are fractions, x from the left, y from the top."""

    box: tuple                        # (x0, y0, x1, y1)
    share: float                      # changed pixels over all pixels
    kind: str                         # "brighter", "darker", "color" or "shape"
    stops: float | None = None        # linear renders only: a viewport picture is not exposure
    points: tuple = ()                # up to 3 points well inside it, for naming what is there
    name: str = ""                    # what Houdini says is there now, "" when unknown


@dataclass(frozen=True)
class Finding:
    """The answer about one pair of pictures."""

    status: str
    why: str = ""                     # for UNCLEAR and NOT_LOOKED
    share: float = 0.0
    regions: tuple = ()               # largest first
    more_regions: int = 0
    whole_picture: bool = False       # the change covers nearly all of it
    tiny: bool = False                # with UNCLEAR: something differs, too small to be sure of
    picture: str = ""                 # before, after and marked areas, side by side
    ran_on: str = ""                  # "cpu" or "gpu"
    took_ms: float = 0.0
    # Added after the first release; both have defaults, so older callers are as before.
    checks: tuple = ()                # ``Check`` of the closing picture alone
    moved: bool = False               # with UNCLEAR: the view changed, so nothing was compared


@dataclass(frozen=True)
class SightNote:
    """What a receipt gets. ``lines`` hold scene names as they are: escape them."""

    status: str
    lines: tuple = ()
    picture: str = ""
    timing: dict = field(default_factory=dict)
    closing: tuple = ()               # those of ``lines`` about one picture, not a change


# -- checks on one picture, and on the scene it shows ------------------------------

OK = "ok"
FAULT = "fault"
UNSURE = "unsure"            # could not tell, or it may be meant. Never read as OK
ANSWERS = (OK, FAULT, UNSURE)


@dataclass(frozen=True)
class Check:
    """One question about a picture or its scene. ``facts`` holds the numbers and scene
    names its line is written from; ``words.check_lines`` writes it."""

    name: str                         # retina.picture_checks.CHECKS, or framing.CHECKS
    answer: str
    facts: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Frames:
    """One job over a run of frames. ``rows`` has one dict for every frame asked for, in
    order: "frame", "status" and what the job says. A "change" row's status is one of
    CHANGED, UNCHANGED, "broken" (new pixels that hold no number, and nothing else),
    UNCLEAR, "missing" (its "why" names the end) or "unread"; a "fireflies" row's is
    "clean", "fireflies" (with "count"), or the last four."""

    job: str                          # "change" or "fireflies"
    rows: tuple = ()
    why: str = ""                     # set when nothing ran; rows is then empty
    ran_on: str = ""                  # "cpu", "gpu" or "both"
    why_cpu: str = ""
    took_ms: float = 0.0
