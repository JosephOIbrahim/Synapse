"""Asking for a simulation SYNAPSE has no tested setup for, such as water or an explosion.
Pure text: no Qt, no hou.

The local model fills in a setting it is handed, and builds no working simulation from a page (0 of 36
in its score, 2026-12-27). So with a model on this machine such a line gets a plain answer: what can be built, and what help there is.
Typing it once more sends it to the model. A cloud model gets the line at once: none was measured.

Read last of the simulations, and narrowly: the whole line has to ask for one. A line that names nodes,
paths or a second job is an artist's own plan, and goes to the model as it was typed.
"""
from __future__ import annotations

import re

from . import commands

_LONGEST = 160

#: How it is named in the reply -> what artists call it. "A water sim" needs no more than these.
_KINDS = (
    ("a water simulation", r"water|fluid|liquid|flip|whitewater|splash(?:es|ing)?|waterfall|river|flood|fountain|milk|blood|rain|puddle"),
    ("an ocean simulation", r"oceans?|sea|waves?"),
    ("a fire simulation", r"fire|flames?|campfire|bonfire|burning|candle flame"),
    ("an explosion", r"explosions?|fireball|blast|mushroom cloud"),
    ("fire or explosions", r"pyro"),
    ("a tornado", r"tornado|vortex|whirlwind"),
    ("a dust simulation", r"dust(?: cloud)?|sandstorm|avalanche"),
    ("a breaking simulation", r"destruction|fractur(?:e|ing)|shatter(?:ing)?|breaking|demolition|collapse|collapsing|crumbling|(?:rbd|bullet)(?: destruction)?|"
                              r"rigid[- ]?bod(?:y|ies)"),
    ("a rope simulation", r"ropes?|wires?|cables?|strings?|chains?"),
    ("a hair simulation", r"hair|fur"),
    ("a balloon simulation", r"balloons?|inflat(?:e|ing|able)"),
    ("a snow, mud or lava simulation", r"snow|mud|lava|clay|honey|slime|mpm"),
    ("a particle simulation", r"particles?|pops?|sparks?|embers|grains?"),
    ("a crowd simulation", r"crowds?"),
)
_ANY = "|".join(kind for _name, kind in _KINDS)
_MAKE = r"(?:make|build|create|add|set ?up|start|do|give|generate|get)(?: me| us)?(?: (?:up|going))?"
_WANT = r"(?:(?:i|we) (?:want|need|would like|'d like)(?: (?:to (?:make|build|create|have|set ?up|see)|you to (?:make|build|create|set ?up)))?)"
_A = r"(?:(?:a|an|some|the|new|simple|basic|quick|small|little|big|large|huge|test|realistic|nice|full|pyro|vellum|houdini|flip|rbd|bullet|pop) )*"
_SIM = r"(?:[- ](?:sim|simulation|setup|effect|fx))"
#: Said on their own, these can only mean the moving thing. "A river" or "some rope" may be a model.
_ALONE = r"(?:explosions?|fireball|splash(?:es)?|fire|flames?|campfire|bonfire|tornado|destruction|avalanche|sandstorm|waterfall|mushroom cloud|sparks?)"
_WHERE = r"(?: (?:from|out of|on|in|into|inside|over|around|under|with|for|near|next to|behind|of|to|at|where|that|which|using|like|coming|falling|pouring|hitting|and|then)\b.*)?"
_THIS = r"(?:[\w./-]+(?: [\w./-]+){0,3}?)"
_DOES = (
    ("a breaking simulation", r"break(?: (?:apart|up|into pieces))?|shatter|crumble|collapse|fall apart|fracture|smash"),
    ("an explosion", r"explode"),
    ("a fire simulation", r"burn|catch fire"),
    ("a water simulation", r"splash|pour"),
    ("a melting simulation", r"melt"),
    ("a balloon simulation", r"inflate"),
)
_ORDERS = tuple(re.compile(says) for says in (
    r"(?:(?:%s|%s) )?%s(?P<kind>%s)%s%s" % (_MAKE, _WANT, _A, _ANY, _SIM, _WHERE),
    r"(?:%s|%s) %s(?P<kind>%s)%s" % (_MAKE, _WANT, _A, _ALONE, _WHERE),
    r"(?:simulate|sim) %s(?P<kind>%s)%s" % (_A, _ANY, _WHERE),
))
_BECOMES = tuple((name, re.compile(says)) for name, does in _DOES for says in (
    r"(?:make|have|let) %s (?:%s)%s" % (_THIS, does, _WHERE),
    r"(?:i|we) (?:want|need|would like|'d like) %s to (?:%s)%s" % (_THIS, does, _WHERE),
    r"simulate %s (?:%sing|breaking|burning|exploding|collapsing|crumbling|smashing|shattering)%s" % (_THIS, r"(?:melt|pour|splash)", _WHERE),
)) + (
    ("a fire simulation", re.compile(r"(?:set|light) %s (?:on fire|ablaze|alight)" % _THIS)),
    ("a breaking simulation", re.compile(r"(?:shatter|destroy|demolish|smash) %s" % _THIS)),
)
#: The artist's own plan, a still or a look, a second job, or a change to a simulation that is there.
_NOT_THIS = re.compile(
    r"/|_|\d|\"|\b(?:nodes?|solver|dopnet|sop|dop|vop|lop|cop|vex|wrangle|python|script|hda|emitter|source|container|collider|constraints?|wire (?:it|them)|connect|"
    r"material|shader|texture|colou?r|(?<!^)lights?|lit|lighting|render|camera|shot|look like|image|picture|matte|title|sound|cache|"
    r"name(?:d)?|rename|delete|remove|instead|slower|faster|bigger|smaller|higher|lower|less|more|existing|my|our|"
    r"not|without|don't|if|why|how|what|which)\b")
MIGHT = re.compile(r"\b(?:%s|break|shatter|crumble|collapse|fall apart|smash|explode|burn|melt|pour|inflate|ablaze|alight|destroy|demolish)\b" % _ANY)


def read(line: str) -> str:
    """The simulation the line asks for, as the reply names it, or ""."""
    if not line or "\n" in line.strip() or len(line) > _LONGEST or line.strip().endswith("?") and not _ASKED.match(line):
        return ""
    low = commands.plain(line)
    if not MIGHT.search(low) or _NOT_THIS.search(low):
        return ""
    for says in _ORDERS:
        said = says.fullmatch(low)
        if said:
            return next(name for name, kind in _KINDS if re.fullmatch(kind, said["kind"]))
    return next((name for name, says in _BECOMES if says.fullmatch(low)), "")


#: "Can you make a fire?" is an order with a question mark.
_ASKED = re.compile(r"\W*(?:can|could|would|will) (?:you|we|synapse)\b", re.I)


def words(name: str) -> str:
    """What SYNAPSE has instead, from the setups that ran in Houdini."""
    from synapse.sims import cloth, fire, pyro
    have = ["**make a sand pile**", "**make a soft-body drop**"]
    have += ["**make a cloth sim**, or select an object and say **make this a cloth**"] if cloth.PROVEN_IN_HOUDINI else []
    have += ["**make a smoke test**, or select an object and say **make this smoke**"] if pyro.PROVEN_IN_HOUDINI else []
    flames = "**make a fire test**, or select an object and say **make this burn**"
    have += [flames] if fire.PROVEN_IN_HOUDINI else []
    if name == "a fire simulation":                 # the fire setup reads its own lines first, so this one asked for more
        new = "" if fire.PROVEN_IN_HOUDINI else " It is new, and hasn't been tested in Houdini yet."
        head = f"SYNAPSE's fire starts from one object in your scene, or from a small ring: {flames}.{new} Your line asks for something else, so nothing was built."
    else:
        head = f"SYNAPSE has no tested setup for {name} yet, so nothing was built."
    return "\n\n".join((
        head,
        "These are tested in Houdini:\n" + "\n".join("- " + row for row in have),
        "If your scene already has a simulation like that, I can help with its settings. Name the node and say what "
        "should change.",
        "To let the model try from scratch, send the same line again. That result is untested, so check it before you "
        "build on it."))
