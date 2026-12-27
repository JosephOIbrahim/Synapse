"""Setting something on fire, moving one control a step, checking the fire, and what its controls do.
Pure text: no Qt, no hou.

Read the way ``smoke`` is, and before it: a fire has smoke of its own, so "more smoke" can mean the fire's.
It does when the line says fire, when a fire is selected, or when the scene has a fire and no smoke.
Explosions, a color, wind or a second job leave something over, so those lines go on to the next reader.
"""
from __future__ import annotations

import re
from dataclasses import replace

from . import cloth, commands
from .smoke import _BIT, _FADE, _FASTER, _GIVE_OFF, _LONGEST, _SLOWER, _first
from .world import World

MIGHT = re.compile(r"\b(?:fire|campfire|bonfire|flames?|ablaze|alight|burn(?:s|ing)?|ignite|blaze)\b", re.I)

_FIRE = r"(?:pyro )?(?:fire|flames?|blaze|campfire|bonfire)"
_SIM = r"(?:pyro )?fire[- ](?:sim|simulation|setup|test)"
_A = r"(?:(?:a|an|some|the|new|simple|basic|quick|small|little) )*"
_S = cloth._S
_MAKE = r"(?:make|build|create|add|set ?up|start|light)(?: me)?"
_WANT = r"(?:i|we) (?:want|need|would like|'d like)"
_BURN = r"(?:burn|catch fire|be on fire|go up in flames|burst into flames)"

_MAKES = tuple(re.compile(says) for says in (
    r"(?:set|light|put) %s (?:on fire|ablaze|alight)" % _S,
    r"set fire to %s" % _S,
    r"(?:ignite|burn) %s" % _S,
    r"(?:make|have|let) %s %s" % (_S, _BURN),
    r"(?:make|have|let) %s %s %s%s" % (_S, _GIVE_OFF, _A, _FIRE),
    r"(?:get|start) %s burning" % _S,
    r"%s %s to %s" % (_WANT, _S, _BURN),
    r"(?:make|turn) %s (?:into )?(?:a |on )?fire(?: source| emitter)?" % _S,
    r"(?:%s|simulate|sim) %s(?:%s|%s) (?:coming |rising )?(?:from|out of|off(?: of)?|on|for|to) %s" % (_MAKE, _A, _SIM, _FIRE, _S),
    r"%s%s (?:from|on|for) %s" % (_A, _SIM, _S),
))
#: The small ring. A campfire is no other thing's fire, so it is made beside what is selected.
_TEST = re.compile(r"(?:%s|%s) %s(?:%s|campfire|bonfire)" % (_MAKE, _WANT, _A, _SIM))
#: This may be the ring, or the selected thing on fire.
_JUST_FIRE = re.compile(r"(?!light the )(?:%s|%s|simulate) %s(?:pyro )?(?:fire|flames)" % (_MAKE, _WANT, _A))


def _source(nodes: tuple, certain: bool) -> dict:
    out = {"do": "make", "source": "", "ask": ""}
    if not nodes:
        return {**out, "ask": cloth.NOTHING}
    if len(nodes) > 1:
        return {**out, "ask": "source", "options": nodes[:9]}
    return {**out, "source": nodes[0], "ask": "" if certain else "sure"}


def _make(low: str, world: World) -> "dict | None":
    if _TEST.fullmatch(low):
        return {"do": "make", "source": "", "ask": ""}
    if _JUST_FIRE.fullmatch(low):
        return _source(world.selection, False) if world.selection else {"do": "make", "source": "", "ask": ""}
    for says in _MAKES:
        said = says.fullmatch(low)
        # The insides of a fire or a smoke aren't a source.
        hit = said and cloth._meant(said["source"], replace(world, cloths=(*world.fires, *world.smokes)))
        if hit:
            return _source(*hit)
    return None


# -- a fire that is there ------------------------------------------------------------------

_THE_FIRE = r"(?:(?:the|my|this|that|our) )?(?P<which>(?!pyro )[\w./-]+ )?%s(?:[- ](?:sim|simulation|setup|test))?" % _FIRE
_IT = r"(?:it|this|that|%s)" % _THE_FIRE
_ITS_SMOKE = r"(?:the |its |the fire's )?smoke(?: (?:on|in|of|from) %s)?" % _THE_FIRE
_TALLER = r"(?:taller|higher|longer|bigger|larger)"
_SHORTER = r"(?:shorter|lower|smaller)"
_OPEN = r"(?:(?:make|let|have) %s |(?:i|we) (?:want|need) %s to |%s should )?" % (
    _IT, _IT.replace("<which>", "<which2>"), _IT.replace("<which>", "<which3>"))
_KNOB = r"(?:the )?(?:(?:fire|flame)(?:'s)? )?(?P<knob>rise|churn|fade|flame (?:lifespan|height|size)|lifespan)(?: (?:on|in|of) %s)?" % _THE_FIRE
#: What the line says -> the control, and whether that is a step up. "It bigger" is anyone's, so a size needs the fire named.
_STEPS = tuple((re.compile(says), control, up) for says, control, up in (
    (r"make %s %s%s" % (_THE_FIRE, _BIT, _TALLER), "flames", True), (r"make %s %s%s" % (_THE_FIRE, _BIT, _SHORTER), "flames", False),
    (r"%s%s %s" % (_BIT, _TALLER, _THE_FIRE), "flames", True), (r"%s%s %s" % (_BIT, _SHORTER, _THE_FIRE), "flames", False),
    (r"%s(?:burn|reach) %s%s" % (_OPEN, _BIT, _TALLER), "flames", True), (r"%s(?:burn|reach) %s%s" % (_OPEN, _BIT, _SHORTER), "flames", False),
    (r"make %s %s(?:smokier|more smoky)" % (_IT, _BIT), "smoke", True), (r"make %s %sless smoky" % (_IT, _BIT), "smoke", False),
    (r"(?:add |give (?:me |it )?|raise |increase |turn up )?(?:%smore )?%s" % (_BIT, _ITS_SMOKE), "smoke", True),
    (r"(?:lower |reduce |decrease |turn down )?(?:%sless )?%s" % (_BIT, _ITS_SMOKE), "smoke", False),
    (r"make %s %s(?:thicker|denser|heavier)" % (_ITS_SMOKE, _BIT), "smoke", True),
    (r"make %s %s(?:thinner|lighter|less dense)" % (_ITS_SMOKE, _BIT), "smoke", False),
    (r"%s(?:rise|climb) %s(?:%s|more)" % (_OPEN, _BIT, _FASTER), "rise", True), (r"%s(?:rise|climb) %s(?:%s|less)" % (_OPEN, _BIT, _SLOWER), "rise", False),
    (r"make %s %sfaster" % (_THE_FIRE, _BIT), "rise", True), (r"make %s %sslower" % (_THE_FIRE, _BIT), "rise", False),
    (r"make %s %s(?:more ragged|wilder)" % (_IT, _BIT), "churn", True), (r"make %s %s(?:less ragged|smoother|calmer)" % (_THE_FIRE, _BIT), "churn", False),
    (r"(?:make|let) %s %s %s(?:%s|sooner)" % (_ITS_SMOKE, _FADE, _BIT, _FASTER), "fade", True),
    (r"(?:make|let) %s (?:%s %s(?:%s|later|less)|(?:last|linger) %slonger)" % (_ITS_SMOKE, _FADE, _BIT, _SLOWER, _BIT), "fade", False),
    (r"make %s %sfiner" % (_IT, _BIT), "detail", True), (r"make %s %scoarser" % (_IT, _BIT), "detail", False),
    (r"make %s %smore detailed" % (_THE_FIRE, _BIT), "detail", True), (r"make %s %sless detailed" % (_THE_FIRE, _BIT), "detail", False),
    (r"(?:add )?more detail (?:in|on|to) %s" % _THE_FIRE, "detail", True), (r"less detail (?:in|on) %s" % _THE_FIRE, "detail", False),
    (r"(?:raise|increase|turn up|more) %s" % _KNOB, "", True), (r"(?:lower|reduce|decrease|turn down|less) %s" % _KNOB, "", False),
))
_BARE = re.compile(_ITS_SMOKE)                          # "the smoke" alone asks for nothing
_CHECKS = tuple(re.compile(says) for says in (
    r"(?:check|inspect|verify)(?: on)? %s(?: for (?:problems|errors|issues))?" % _THE_FIRE,
    r"(?:run|do) (?:the |a )?fire checks?",
    r"is %s (?:ok|okay|alright|all right|working|broken)" % _THE_FIRE,
    r"what(?:'?s| is) wrong with %s" % _THE_FIRE,
    r"(?:any|are there(?: any)?) (?:problems|issues|errors) (?:with|in) %s" % _THE_FIRE,
))
_KNOBS = cloth._KNOBS
_OVERVIEW = tuple(re.compile(says) for says in (
    r"(?:what do|explain|describe|show me|tell me about|what are)(?: all)? (?:the |my |main )*fire(?: sim)? %s(?: do| mean)?" % _KNOBS,
    r"(?:which|what) fire(?: sim)? %s (?:matter|matter most|should i (?:use|change|know|learn))" % _KNOBS,
    r"what do (?:the |these |all the )?%s (?:on|of|in) %s do" % (_KNOBS, _THE_FIRE),
))
_ON_IT = r"(?: (?:on|in|for|of) %s)?" % _THE_FIRE
_CONTROL = tuple(re.compile(says) for says in (
    r"what (?:does|do|will|would) (?:(?:changing|raising|lowering) )?(?:the |my )?%s (?:do|mean|control|change|affect)%s" % (cloth._NAMED, _ON_IT),
    r"what(?:'?s| is| are) (?:the )?%s%s" % (cloth._NAMED, _ON_IT),
    r"(?:explain|describe|tell me about) (?:the )?%s%s" % (cloth._NAMED, _ON_IT),
))


def _near(world: World) -> tuple:
    """The fires that are selected, inside or out, or whose source is."""
    return tuple(home for home, source in world.fires.items() for p in world.selection[:1]
                 if any(p == at or p.startswith(at + "/") or at.startswith(p + "/") for at in (home, source) if at))


def _about(got: dict, which: str, world: World) -> "dict | None":
    return cloth._about(got, which, replace(world, cloths=_near(world) if not which and _near(world) else tuple(world.fires)))


def _step(low: str, world: World) -> "dict | None":
    from synapse.sims import fire_guide as guide
    if _BARE.fullmatch(low):
        return None
    for says, control, up in _STEPS:
        said = says.fullmatch(low)
        if not said:
            continue
        said = said.groupdict()
        got = _about({"do": "step", "control": control or guide.control(said["knob"]), "up": up}, _first(said, "which"), world)
        if got and not got["ask"] and not MIGHT.search(low) and world.selection and not _near(world):
            got["ask"] = "sure"                         # "it" may be the other thing that is selected
        return got
    return None


def _named(low: str) -> "tuple[str, str]":
    """The control that a question is about, and the fire it names."""
    from synapse.sims import fire_guide as guide
    for says in _CONTROL:
        said = says.fullmatch(low)
        key = guide.control(re.sub(r"^(?:fire(?:'s)?|pyro) ", "", said["what"])) if said else ""
        if key:
            return key, said["which"] or ""
    return "", ""


def _question(low: str, world: World) -> "dict | None":
    said_fire, near = re.search(r"\bfire\b|\blifespan\b", low), _near(world)
    for says in _OVERVIEW:
        said = says.fullmatch(low)
        if said:
            got = {"do": "explain", "asked": ""}
            return _about(got, said.groupdict().get("which") or "", world) if world.fires else {**got, "home": "", "ask": ""}
    if not world.fires:
        key, _which = _named(low) if said_fire else ("", "")
        return {"do": "explain", "asked": key, "home": "", "ask": ""} if key else None
    if not (MIGHT.search(low) or near or not world.smokes):
        return None                                     # the scene's smoke is meant
    key, which = _named(low)
    if key and (said_fire or near or key not in ("detail", "smoke")):
        return _about({"do": "explain", "asked": key}, which, world)
    for says in _CHECKS:
        said = says.fullmatch(low)
        if said:
            return _about({"do": "check"}, said.groupdict().get("which") or "", world)
    return _step(low, world)


def read(line: str, world: World) -> "dict | None":
    """What the line asks of a fire, or None. ``ask`` as in ``cloth.read``."""
    if not line or "\n" in line.strip() or len(line) > _LONGEST:
        return None
    low = commands.plain(line)
    if '"' in low:
        return None                                     # it quotes something
    return _question(low, world) or _make(low, world)


def hears(line: str) -> bool:
    """Whether the words could be about a fire, before anything in the scene is looked at."""
    low = commands.plain(line or "")
    return bool(MIGHT.search(line or "") or _named(low)[0] or any(says.fullmatch(low) for says, _control, _up in _STEPS))
