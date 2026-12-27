""""Cache the sim" where the scene has no File Cache yet: is that what the line asks for, and after which node?

It used to go to the model, which told the artist to press a button that does not exist. The answer is an
offer that waits for a yes, so an odd wording may be heard; a question, a later time, a no, or another job is not.
Pure: ``node`` picks from what ``World`` holds.
"""
from __future__ import annotations

import re

from synapse.scene_recipes.names import NODE

#: Solvers with geometry coming out of them, so a File Cache can stand after one.
SOLVERS = ("pyrosolver", "vellumsolver", "flipsolver", "mpmsolver", "rbdbulletsolver", "whitewatersolver", "ripplesolver")

_TYPO = re.compile(r"\b(?:cahce|chache|cacher|cachee|casche|catche)\b")
_SIM = (r"(?:sims?|simulations?|smoke|fire|flames?|pyro|explosion|fluids?|flip|water|splash|cloth|vellum|rbd|destruction|debris|grains|"
        r"sand|mpm|snow|whitewater|solver|it|this|that|everything|(?:all |every )?(?:the )?frames?)")
_DISK = r"(?:to|on|onto|out|as|into) (?:(?:the|a|my) )?(?:hard )?(?:disk|disc|drive|cache|caches|cached|cache files|files)\b"
_ASKS = re.compile("|".join((
    r"(?:^|\b(?:and|you|to|just|now|then|please|pls|lets|let's|ok|okay|go|so) )cache(?: (?:out|up|all|of))*(?: (?:the|this|that|my|our|all))?(?: \w+)? %s\b" % _SIM,
    r"(?:^|\b(?:and|you|to|just|now|then|please|pls|lets|let's|ok|okay|go|so) )cache(?: out)? %s\b" % _SIM,
    r"\btime to cache\b|^cache(?: now| please| pls)?$",
    r"\b(?:start|begin|kick off|launch|fire off|do|get)(?: \w+)? caching\b",
    r"\b(?:start|begin|kick off|launch|fire off|make|write|run|do|need|want|create)(?: me| out)?(?: (?:the|a|my|this))?(?: \w+){0,2} cache\b",
    r"\b(?:write|save|bake|dump|store|commit|export|put|get|record|stick|send|run)\b.*\b%s\b.* %s" % (_SIM, _DISK),
    r"\b(?:write|bake|dump) out\b.*\b%s\b" % _SIM, r"\bbake (?:the |this |my )?(?:\w+ )?%s\b" % _SIM,
    r"\bget (?:the |this |my )?(?:\w+ )?%s (?:written|cached|baked|dumped)\b" % _SIM,
    r"\b(?:save|hit save) to disk\b")))
#: Another job, another time, or no order at all. Looked for in the part that asks.
_OTHER = re.compile(
    r"\b(?:clear|delete|remove|purge|wipe|clean|folder|director(?:y|ies)|path|location|compression|versions?|play|playback|watch|scrub|load|reload|"
    r"change|set|switch|move|rename|turn|adjust|settings?|preset|screenshot|hip|scene file|scene|project|obj|alembic|usd|geometry file|"
    r"how|why|what|when|where|which|who|should|would it|whether|if|faster|slower|smaller|"
    r"cached|caches (?:are|is)|add|file cache (?:node|sop)|filecache|material|texture|viewport|render(?:s|ed|ing)? (?:the|it|this|with))\b")
_STOPS = re.compile(r"\b(?:don't|dont|do not|not (?:cache|write|save|yet|before|until)|never|no need|stop|cancel|remind|tomorrow|tonight|later|next week|"
                    r"until|till|unless|after (?:i|we|the|that|this)|once (?:i|we|the|it)|before (?:i|we|you)|when (?:i|we|it)|at \d+ ?(?:am|pm|:)|"
                    r"yesterday|already|i(?:'ll| will| might| may)|we(?:'ll| will| might| should| could))\b")
_POLITE = re.compile(r"^(?:(?:hey|hi|ok|okay|so|and|please|pls)\W+)*(?:can|could|would|will) (?:you|we|i)\b|\b(?:would you )?mind \w+ing\b")
_LONGEST = 16


def asked(line: str) -> bool:
    low = _TYPO.sub("cache", " ".join((line or "").replace("\u2019", "'").lower().split()))
    if len(low.split()) > _LONGEST or _STOPS.search(low) or low.endswith("?") and not _POLITE.search(low):
        return False
    parts = [re.sub(r"^(?:%s)\s+" % r"please|pls|ok|okay|hey|right|now|so|and|also|yes|go ahead and", "", p.strip()) for p in re.split(r"[.,;:!?]+|\bthen\b", low)]
    hits = [p for p in parts if _ASKS.search(p)]
    return bool(hits) and not any(_OTHER.search(p) for p in hits)


def solvers(world):
    """The nodes a File Cache can go after, or None when nothing can be said: the scene was not read
    whole, or an older File Cache is in it."""
    base = {k.path: k.type.split("::")[0].lower() for k in world.things if k.kind == NODE}
    if not world.read or world.caches or "filecache" in base.values():
        return None
    inside = tuple(p + "/" for p, kind in base.items() if kind == "dopnet")
    return tuple(p for p, kind in base.items() if kind in SOLVERS and not p.startswith(inside))
