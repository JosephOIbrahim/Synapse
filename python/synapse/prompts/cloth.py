"""Making something a cloth, checking that cloth, and what its controls do. Pure text: no Qt, no hou.

The whole line has to say it. "This" is the one node selected in Houdini. A name has to be one
object or geometry node of the scene. Anything left over, such as a color, a fabric or a second
job, sends the line to the model as it was typed.
"""
from __future__ import annotations

import re

from synapse.scene_recipes import names
from synapse.scene_recipes.names import NODE

from . import commands
from .world import World

#: ``ask`` when "this" was said and nothing is selected.
NOTHING = "selection"
MIGHT = re.compile(r"\b(?:cloth(?:ify)?|vellum)\b", re.I)
_LONGEST = 200

_SIM = r"(?:[- ](?:sim|simulation|setup))"
_CLOTH = r"(?:(?:vellum )?cloth%s?|piece of cloth)" % _SIM
#: "Cloth" alone on a node may be its material. These say that a simulation is meant.
_SIMMED = r"(?:vellum cloth%s?|cloth%s)" % (_SIM, _SIM)
_A = r"(?:(?:a|an|some|new|simple|basic|quick|small|little|test) )*"
_MAKE = r"(?:make|build|create|add|set ?up|do|start|give)(?: me)?"
_WORDS = r"[\w./-]+(?: [\w./-]+){0,4}?"
_S = r"(?P<source>%s)" % _WORDS

_ONTO = r"(?:on(?:to)?(?: top of)?|over|across|against)"
_LINK = r"(?:,? ?(?:and |that |which |then |so (?:that )?|to |have |let |make |it |is |it's |should )*)"
_COLLIDER = (r"%s(?:(?:falls?|falling|drops?|dropping|lands?|landing|draped?|drapes|draping|laid|lying|laying|resting)(?: it)?(?: down)? %s|over|"
             r"(?:collides?|colliding|interacts?|interacting) (?:with|against)) (?P<collider>%s)" % (_LINK, _ONTO, _WORDS))
_COLLIDER_AS = r"%s(?:with|using|use) (?P<collider_as>%s) as (?:the |a |its )?(?:collider|collision(?: object)?)" % (_LINK, _WORDS)
_TOP = r"(?:the |its )?top(?: edge| row| side| points)?"
_HOLD = r"(?:pin(?:ned|ning)?|held|hanging|hung|attached|fixed)"
_PIN = (r"%s(?:(?P<top>(?:with )?%s (?:it )?(?:up )?(?:at|along|by|on|from) %s|with %s (?:pinned|held|fixed)|pin %s)|"
        r"(?P<group>pinned|pin it|with (?:the |its |my )?pins|(?:pinned |pin it )?(?:with|by|using|to|at) (?:the |its |my )?(?:pins?|pinned)(?: point)? group))" % (
            _LINK, _HOLD, _TOP, _TOP, _TOP))
_TAIL = r"(?: ?(?:%s|%s))?(?: ?%s)?(?: ?(?:%s|%s))?" 


def _tail() -> str:
    """A collider and a pin, in either order, each at most once. A bare "on the table" counts only
    before any pin, since "pin it on the table" isn't about falling."""
    first = _COLLIDER.replace("|over|", "|over|%s|" % _ONTO)
    second = _COLLIDER.replace("<collider>", "<collider2>"), _COLLIDER_AS.replace("<collider_as>", "<collider_as2>")
    return _TAIL % (first, _COLLIDER_AS, _PIN, *second)


_MAKES = tuple(re.compile(says + _tail()) for says in (
    r"make %s (?:(?:in)?to |be |as )?%s%s" % (_S, _A, _CLOTH),
    r"(?:turn|convert|change|get) %s (?:(?:in)?to |to be |as )%s%s" % (_S, _A, _CLOTH),      # without "to" it edits one
    r"(?:make|have|let) %s (?:act|behave|move|simulate|sim|fall|drape) (?:like|as) %s%s" % (_S, _A, _CLOTH),
    r"(?:simulate|sim) %s (?:as|like) %s%s" % (_S, _A, _CLOTH),
    r"(?:i|we) (?:want|need|would like|'d like) %s (?:to be(?:come)? |as )%s%s" % (_S, _A, _CLOTH),
    r"%s %s%s (?:from|out of|using) %s" % (_MAKE, _A, _CLOTH, _S),
    r"(?:%s )?%s%s (?:on|for|from|of|to) %s" % (_MAKE, _A, _SIMMED, _S),
    r"set ?up(?: me)? %s%s (?:on|for) %s" % (_A, _CLOTH, _S),
    r"clothify %s" % _S,
    r"(?:vellum )?cloth(?: sim| simulate)? (?P<source>this|these|it|(?:the )?selected|(?:the )?selection)",
))
_TEST = re.compile(r"(?:%s|drop|simulate) (?:%s%s)|(?:i|we) (?:want|need) %s%s" % (_MAKE, _A, _CLOTH, _A, _SIMMED))

#: What an artist calls the thing that is selected. "This red cloth" is about a color instead.
_THING = (r"(?:node|one|thing|object|obj|geo|geometry|mesh|model|sop|surface|plane|grid|sheet|flag|banner|curtain|drape|cape|cloak|"
          r"scarf|shirt|t-?shirt|dress|skirt|pants|sleeve|robe|coat|jacket|garment|blanket|towel|tarp|sail|tablecloth|napkin|net|piece|shape)")
_PICKED = re.compile(r"(?:this|that|it|these|those|them|(?:the |my )?selection|(?:this|that|these|those) (?P<what>%s)s?|"
                     r"(?:the |my )?(?:selected|currently selected|highlighted)(?: %ss?)?|what(?:'s| is) selected|what i have selected)" % (_THING, _THING))
#: One word with "cloth" in everyday speech: "make a table cloth" asks for a model of one.
_COMPOUND = re.compile(r"\bmake (?:[\w/.-]+ )*(?:table|wash|dish|loin|face|cheese|drop|ground|sack|pillow|bed|back|broad|sail|oil) cloth\b")
_NO_NAME = frozenset("""a an and or not no but the my our your his her their me you all every each some any with without like as if
    into from of for in at by look looks looking more less so too very red green blue black white it's sure cloth vellum""".split())
_GROUND = re.compile(r"(?:the |a )?(?:ground|floor)(?: plane)?")

#: Nodes under /obj that hold no geometry to work with, and the networks whose insides don't either.
_NO_GEOMETRY = re.compile(r"(?:.*cam|camswitcher|.*light|.*light::.*|hlight.*|ambient|blend|bone|null|fetch|sticky|"
                          r".*(?:shader|material|builder|vop|dopnet|matnet|vopnet|shopnet|ropnet|chopnet|cop2?net|topnet|lopnet|library)|mtlx.*)(?:::[\d.]+)?")


def _geometry(world: World) -> tuple:
    """Objects and SOPs an artist could mean, without the insides of a cloth SYNAPSE built."""
    kinds = {k.path: k.type.lower() for k in world.things if k.kind == NODE}
    shut = {path for path, kind in kinds.items() if _NO_GEOMETRY.fullmatch(kind)} | set(world.cloths)

    def usable(path):
        while path.count("/") > 1:
            if path in shut:
                return False
            path = path.rpartition("/")[0]
        return True
    return tuple(k for k in world.things if k.kind == NODE and k.path.startswith("/obj/") and usable(k.path))


def _meant(said: str, world: World, used: str = "") -> "tuple[tuple[str, ...], bool] | None":
    """``(the nodes the words can mean, whether that is certain)``. None: the words name nothing here.
    ``used`` is the line's other thing, which a selection of two may also hold."""
    said = said.strip()
    picked = _PICKED.fullmatch(said)
    if picked:
        return tuple(p for p in world.selection if p != used), True
    whole = {k.path.lower(): k.path for k in world.things if k.kind == NODE and k.path.startswith("/obj/")}
    if said.startswith("/"):
        return ((whole[said],), True) if said in whole else None
    words = re.sub(r"^(?:the|my|our|this|that) ", "", said).split()
    if not words or set(words) & _NO_NAME:
        return None
    found = names.find(" ".join(words), _geometry(world), kinds=NODE, selection=world.selection)
    if not found.options:
        return None
    here = tuple(p for p in found.options if p in world.selection)
    if len(here) == 1:
        return here, True
    # A name spelled another way, or a scene that wasn't read whole, is asked about first.
    return found.options, world.read and not found.why.startswith("read ")


def _make(low: str, world: World) -> "dict | None":
    if _TEST.fullmatch(low) and not _COMPOUND.search(low):
        return {"do": "make", "source": "", "collider": "", "pin": "", "ask": ""}
    if _COMPOUND.search(low):
        return None
    for says in _MAKES:
        said = says.fullmatch(low)
        got = said and _filled(said.groupdict(), world)
        if got:
            return got
    return None


def _filled(said: dict, world: World) -> "dict | None":
    """The nodes behind one way of reading the line. None when a name isn't in the scene."""
    onto = [w for w in (said.get(k) for k in ("collider", "collider_as", "collider2", "collider_as2")) if w]
    if len(onto) > 1:
        return None
    out = {"do": "make", "source": "", "collider": "", "pin": "top" if said.get("top") else "group" if said.get("group") else "", "ask": ""}
    sure, hits = True, ()
    if onto:
        ground = _GROUND.fullmatch(onto[0])
        hit = _meant(onto[0], world)
        if hit is None and not (ground and not out["pin"]):     # without a pin the setup has a ground of its own
            return None
        hits, sure = hit or ((), True)
        if hit and not hits:
            return None                                 # "falling on this", and nothing is selected
        out["collider"] = hits[0] if len(hits) == 1 else ""
    source = _meant(said["source"], world, out["collider"])
    if source is None:
        return None
    nodes, certain = source
    if not nodes:
        if world.selection:
            return None                                 # only the collider is selected, so "nothing" would be false
        return {**out, "ask": NOTHING}
    if len(nodes) > 1 and len(hits) > 1 or nodes == (out["collider"],):
        return None                                     # two open questions, or a thing that falls on itself
    if len(nodes) > 1:
        return {**out, "ask": "source", "options": nodes[:9]}
    out["source"] = nodes[0]
    if len(hits) > 1:
        rest = tuple(p for p in hits if p != nodes[0])
        return {**out, "ask": "collider", "options": rest[:9]} if len(rest) > 1 else {**out, "collider": rest[0]}
    return out if sure and certain else {**out, "ask": "sure"}


# -- questions about a cloth that is there -------------------------------------------------

_THE_CLOTH = r"(?:(?:the|my|this|that|our) )?(?P<which>(?!vellum )[\w./-]+ )?(?:vellum )?cloth(?: sim| simulation| setup)?"
_IS_WRONG = r"(?:ok|okay|alright|all right|working|broken|stable|stretching(?: too much)?|too stretched)"
_CHECKS = tuple(re.compile(says) for says in (
    r"(?:check|test|inspect|verify)(?: on)? %s(?: for (?:problems|errors|issues))?" % _THE_CLOTH,
    r"(?:run|do) (?:the |a )?(?:vellum )?cloth checks?",
    r"(?:check (?:if|whether) %s is|is %s) %s" % (_THE_CLOTH, _THE_CLOTH.replace("<which>", "<which2>"), _IS_WRONG),
    r"what(?:'?s| is) wrong with %s" % _THE_CLOTH,
    r"(?:any|are there(?: any)?) (?:problems|issues|errors) (?:with|in|on) %s" % _THE_CLOTH,
))
_KNOBS = r"(?:controls|settings|parameters|parms|sliders|options|knobs)"
_OVERVIEW = re.compile(
    r"(?:(?:what do|explain|describe|show me|tell me about|walk me through|which are|what are|go over)(?: all)? (?:the |my |main |important |key )*(?:vellum )?cloth(?: sim)? %s(?: do| mean)?|"
    r"(?:which|what) (?:vellum )?cloth(?: sim)? %s (?:matter|matter most|should i (?:use|change|know|learn)|are important)|"
    r"what do (?:the |these |all the )?%s (?:on|of|in) %s do)" % (_KNOBS, _KNOBS, _KNOBS, _THE_CLOTH))
_NAMED = r"(?P<what>[a-z][a-z -]*?)"
_ON_IT = r"(?: (?:on|in|for|of) %s)?" % _THE_CLOTH
_CONTROL = tuple(re.compile(says) for says in (
    r"what (?:does|do|will|would) (?:(?:changing|raising|lowering) )?(?:the |my )?%s (?:do|mean|control|change|affect)%s" % (_NAMED, _ON_IT),
    r"what(?:'?s| is| are) (?:the )?%s(?: for)?%s" % (_NAMED, _ON_IT),
    r"(?:explain|describe|tell me about) (?:the )?%s%s" % (_NAMED, _ON_IT),
))
_TO_CLOTH = r"(?:(?:the|my|this|that) )?(?:vellum )?cloth(?: sim)?"
_VERY = r"(?:(?:so|too|really|very|always|still|just|being|way|much|a bit|a little) )*"
#: ``(wording, whether it says what the cloth should do)``. Else it says what the cloth does.
_COMPLAINTS = tuple((re.compile(says), wanted) for says, wanted in (
    (r"why (?:is|does|did) %s (?:keep )?%s(?P<what>.+)" % (_TO_CLOTH, _VERY), False),
    (r"why (?:won't|doesn't|can't) %s (?P<what>settle(?: down)?|come to rest|hold its shape|stop .+)" % _TO_CLOTH, True),
    (r"how (?:do|can|could|would|should) i (?:make|get|have) %s (?:to )?(?:be |look |feel |move )?%s(?P<what>.+)" % (_TO_CLOTH, _VERY), True),
    (r"how (?:do|can|could|would|should) i (?:stop|prevent|keep) %s (?:from )?%s(?P<what>.+)" % (_TO_CLOTH, _VERY), False),
    (r"%s (?:is|keeps|looks|feels) %s(?P<what>.+)" % (_TO_CLOTH, _VERY), False),
    (r"%s (?P<what>(?:goes|passes|falls|clips|pokes|slides|slips|intersects|penetrates) .+)" % _TO_CLOTH, False),
))


def _picked_cloth(world: World) -> tuple[str, ...]:
    return tuple(home for home in world.cloths if any(p == home or p.startswith(home + "/") for p in world.selection))


def _about(got: dict, which: str, world: World) -> "dict | None":
    """Which cloth is meant: named, selected, or the only one. Of several it is asked."""
    homes = world.cloths
    which = (which or "").strip()
    if which:
        homes = tuple(h for h in homes if h.lower() == which or h.lower().rpartition("/")[2] in (which, *(which + kind for kind in ("_cloth", "_smoke", "_fire"))))
        if not homes:
            return None
    if len(homes) > 1:
        homes = tuple(h for h in _picked_cloth(world) if h in homes) or homes
    if len(homes) == 1:
        return {**got, "home": homes[0], "ask": ""}
    return {**got, "home": "", "ask": "home", "options": homes[:9]}


def _question(low: str, world: World) -> "dict | None":
    from synapse.sims import cloth_guide as guide
    if _OVERVIEW.fullmatch(low):
        got = {"do": "explain", "asked": ""}
        which = _OVERVIEW.fullmatch(low).groupdict().get("which") or ""
        return _about(got, which, world) if world.cloths else {**got, "home": "", "ask": ""}
    if not world.cloths:
        return None                                     # a cloth made by hand is the model's to look at
    for says in _CHECKS:
        said = says.fullmatch(low)
        if said:
            which = next((v for v in said.groupdict().values() if v), "")
            return _about({"do": "check"}, which, world)
    for says in _CONTROL:
        said = says.fullmatch(low)
        what = re.sub(r"^(?:(?:vellum )?cloth(?:'s)?|vellum) ", "", said["what"]) if said else ""
        if said and guide.control(what) and (MIGHT.search(low) or _picked_cloth(world)):
            return _about({"do": "explain", "asked": guide.control(what)}, said["which"] or "", world)
    for says, wanted in _COMPLAINTS:
        said = says.fullmatch(low)
        asked = guide.complaint(said["what"], wanted) if said else ""
        if asked in ("heavy", "light") and re.search(r"\bcloth sim", low):
            continue                                    # a heavy sim is a slow one, which Density doesn't answer
        if asked:
            return _about({"do": "explain", "asked": asked}, "", world)
    return None


def read(line: str, world: World) -> "dict | None":
    """What the line asks of a cloth, or None. ``ask`` is "" when nothing is open. Else it is the
    value to ask for, with its ``options``; ``NOTHING``; or "sure", for a plain yes or no."""
    if not line or "\n" in line.strip() or len(line) > _LONGEST:
        return None
    low = commands.plain(line)
    if '"' in low:
        return None                                     # it quotes something
    return _make(low, world) or _question(low, world)


def hears(line: str) -> bool:
    """Whether the words could be about a cloth, before anything in the scene is looked at."""
    if MIGHT.search(line or ""):
        return True
    from synapse.sims import cloth_guide as guide
    low = commands.plain(line or "")
    return any(said and guide.control(said["what"]) for said in (says.fullmatch(low) for says in _CONTROL))
