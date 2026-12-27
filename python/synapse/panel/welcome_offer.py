"""What an empty prompt box offers: up to three things SYNAPSE can do with the scene that is open, with no model.

``read`` looks at the scene on Houdini's main thread and cooks nothing. ``beside`` reads the files kept beside it
and belongs on another thread. ``choose`` is plain Python. An offer is there only when a press would do the work:
no "Check this shot" without a render node for Solaris, no "What changed" without a mark of this shot.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, replace
from typing import Callable, Optional, Tuple

logger = logging.getLogger(__name__)

MOST = 3
AGAIN = 10.0                            # seconds until the scene is looked at once more while the welcome shows
QUICK = .05                             # a scene that took longer is looked at again only when another one opens
LONGEST_NAME = 28


@dataclass(frozen=True)
class Offer:
    text: str
    line: str                           # what a press sends, as if it were typed
    tip: str


@dataclass(frozen=True)
class Facts:
    scene: str = ""                     # its file, "" while it was never saved
    empty: bool = True
    render: bool = False                # one or more render nodes, each with a Solaris node to render
    frame: float = 0.0                  # the one that a check would read
    mark: str = ""                      # the newest mark of this shot
    marked_frame: float = 0.0
    earlier: bool = False               # a conversation that can be brought back
    seconds: float = 0.0


def read(hou) -> Facts:
    """On Houdini's main thread."""
    began = time.perf_counter()
    from synapse.server.shot_marks import _scene
    from synapse.shot import source
    places = [hou.node(path) for path in ("/obj", "/stage", "/out")]
    empty = not any(place is not None and place.children() for place in places)
    found = None if empty else source.find(hou)
    render = found is not None and not found.why
    return Facts(_scene(hou) or "", empty, render, found.frame if render and not found.choose else float(hou.frame()),
                 seconds=time.perf_counter() - began)


def beside(facts: Facts, conversation: Optional[str] = None) -> Facts:
    """The marks and the earlier conversation. Files only, so never on the main thread."""
    try:
        from synapse.server import session_store
        facts = replace(facts, earlier=bool(session_store.has_previous_conversation(path=conversation or None)))
    except Exception:  # noqa: BLE001 -- not offered
        logger.debug("no earlier conversation could be looked up", exc_info=True)
    if facts.scene and facts.render:
        from synapse.shot import mark_file
        try:
            newest = next(iter(mark_file.of_shot(mark_file.heads(facts.scene)[0], facts.scene)), None)
        except OSError:
            newest = None
        if newest is not None:
            facts = replace(facts, mark=newest.name, marked_frame=newest.frame)
    return facts


def name(facts: Facts) -> str:
    """The scene the offers are about, in a few words."""
    if facts.scene:
        return re.split(r"[\\/]", facts.scene)[-1]
    return "This scene is empty." if facts.empty else "This scene isn't saved yet."


def choose(facts: Facts, *, typed: bool = True, setups: bool = True) -> Tuple[Offer, ...]:
    """``typed``: the panel answers typed lines itself. ``setups``: the Build list is switched on."""
    offers = []
    if facts.render:
        offers.append(Offer("Check this shot", "/check",
                            "What will bite before this shot renders, and what was not checked. Changes nothing."))
        if facts.mark:
            name = facts.mark if len(facts.mark) <= LONGEST_NAME else facts.mark[:LONGEST_NAME - 1] + "\u2026"
            away = abs(facts.frame - facts.marked_frame) > 1e-4
            offers.append(Offer("What changed since \u201c%s\u201d%s" % (
                                name, ", frame %.10g" % facts.marked_frame if away else ""), "/changes",
                                "What differs from the look you marked as %s. Changes nothing.%s" % (
                                facts.mark, " It was marked at frame %.10g, so go to that frame first."
                                % facts.marked_frame if away else "")))
        elif facts.scene and typed:
            offers.append(Offer("Mark this look", "mark this look",
                                "Keeps this look in a file beside the scene, to ask later what changed since."))
    if facts.empty and setups:
        offers.append(Offer("Build a Solaris setup", "/build",
                            "Pick a light rig, camera, Karma settings or material from a list."))
    if facts.earlier:
        offers.append(Offer("Bring back the last conversation", "/restore-session",
                            "The conversation before this one."))
    if not facts.empty:
        offers.append(Offer("Write a scene report", "/report",
                            "What is in this scene, what is broken and where. Changes nothing."))
    return tuple(offers[:MOST])


def look(on_ready: Callable[[Facts], None], conversation: Optional[str] = None, timeout: float = 2.0) -> None:
    """Read the scene from a thread of its own and hand the facts to ``on_ready`` there. A busy Houdini gives none."""
    from synapse.server.main_thread import run_on_main

    def work():
        try:
            import hou
            facts = run_on_main(lambda: read(hou), timeout=timeout, record_stall=False, record_wait=False)
            on_ready(beside(facts, conversation))
        except Exception:  # noqa: BLE001 -- the welcome stands without offers
            logger.debug("the welcome has no offers", exc_info=True)
    threading.Thread(target=work, name="synapse-welcome-offer", daemon=True).start()


def due(moved: bool, found: Optional[Facts], since: float) -> bool:
    """Whether to look again: another scene, or a while later in a scene that was quick to read.
    ``found`` is None while the first look has no answer yet, or Houdini was too busy to give one."""
    return moved or since >= AGAIN and (found is None or found.seconds <= QUICK)
