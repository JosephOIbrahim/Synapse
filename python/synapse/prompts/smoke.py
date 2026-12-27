"""Making something smoke, moving one control a step, checking the smoke, and what its controls do.
Pure text: no Qt, no hou.

Read the way ``cloth`` is: the whole line has to say it, and a name has to be a node of the scene.
Fire, explosions, wind, a color or a second job leave something over, so those lines go to the model.
"It" and a bare "fade slower" can mean the smoke only where SYNAPSE built one. With something else
selected, a yes is asked for first.
"""
from __future__ import annotations

import re
from dataclasses import replace

from . import cloth, commands
from .world import World

MIGHT = re.compile(r"\b(?:smok(?:e|es|ing)|pyro)\b", re.I)
_LONGEST = 200

_SMOKE = r"(?:pyro )?smoke"
_SIM = r"%s[- ](?:sim|simulation|setup|test)" % _SMOKE
_A = cloth._A
_S = cloth._S
_MAKE = r"(?:make|build|create|add|set ?up)(?: me)?"
_GIVE_OFF = r"(?:give off|emit|release|produce)"

_MAKES = tuple(re.compile(says) for says in (
    r"(?:make|have|let) %s (?:%s )?%s%s" % (_S, _GIVE_OFF, _A, _SMOKE),
    r"(?:get|start) %s smoking" % _S,
    r"(?:i|we) (?:want|need|would like|'d like) %s to (?:%s %s)?%s" % (_S, _GIVE_OFF, _A, _SMOKE),
    r"(?:make|turn) %s (?:into )?a smoke (?:source|emitter)" % _S,
    r"(?:%s|simulate|sim) %s(?:%s|%s) (?:(?:com(?:e|ing)|ris(?:e|ing)) )?(?:from|out of|off(?: of)?|on|for|to) %s" % (
        _MAKE, _A, _SIM, _SMOKE, _S),
    r"%s%s (?:from|on|for) %s" % (_A, _SIM, _S),
))
_TEST = re.compile(r"(?:%s %s|(?:i|we) (?:want|need) %s)%s" % (_MAKE, _A, _A, _SIM))
_JUST_SMOKE = re.compile(r"(?:make|create|simulate) (?:me )?%s%s" % (_A, _SMOKE))


def _make(low: str, world: World) -> "dict | None":
    out = {"do": "make", "source": "", "ask": ""}
    if _TEST.fullmatch(low) or _JUST_SMOKE.fullmatch(low) and not world.selection:
        return out
    for says in _MAKES:
        said = says.fullmatch(low)
        # The insides of a smoke aren't a source, as the insides of a cloth aren't one for a cloth.
        hit = said and cloth._meant(said["source"], replace(world, cloths=tuple(world.smokes)))
        if not hit:
            continue
        nodes, certain = hit
        if not nodes:
            return {**out, "ask": cloth.NOTHING}
        if len(nodes) > 1:
            return {**out, "ask": "source", "options": nodes[:9]}
        return {**out, "source": nodes[0], "ask": "" if certain else "sure"}
    return None


# -- a smoke that is there -----------------------------------------------------------------

_THE_SMOKE = r"(?:(?:the|my|this|that|our) )?(?P<which>(?!pyro )[\w./-]+ )?%s(?:[- ](?:sim|simulation|setup|test))?" % _SMOKE
_IT = r"(?:it|this|that|%s)" % _THE_SMOKE
_BIT = r"(?:(?:a (?:bit|little|touch)|slightly) )?"
_SLOWER = r"(?:slower|more slowly|less quickly)"
_FASTER = r"(?:faster|quicker|more quickly)"
_FADE = r"(?:fade(?: out| away)?|disappear|dissipate|vanish)"
#: What the smoke should do -> the control, and whether that is a step up.
_DOES = (
    (r"rise %s(?:%s|more)" % (_BIT, _FASTER), "rise", True), (r"rise %s(?:%s|less)" % (_BIT, _SLOWER), "rise", False),
    (r"%s %s(?:%s|sooner)" % (_FADE, _BIT, _FASTER), "fade", True), (r"%s %s(?:%s|later|less)" % (_FADE, _BIT, _SLOWER), "fade", False),
    (r"(?:last|linger) %slonger" % _BIT, "fade", False),
    (r"churn %smore" % _BIT, "churn", True), (r"churn %sless" % _BIT, "churn", False),
)
_LOOKS = ((r"%sfiner" % _BIT, True), (r"%scoarser" % _BIT, False))
_DETAILED = ((r"(?:%smore detailed|have %smore detail)" % (_BIT, _BIT), True),
             (r"(?:%sless detailed|have %sless detail)" % (_BIT, _BIT), False))
_KNOB = r"(?:the )?(?:smoke(?:'s)? )?(?P<knob>rise|fade|churn)(?: (?:on|in|of) %s)?" % _THE_SMOKE
_STEPS = tuple((re.compile(says), control, up) for says, control, up in (
    *((r"(?:(?:make|let|have) %s |(?:i|we) (?:want|need) %s to |%s should )?%s" % (
        _IT, _IT.replace("<which>", "<which2>"), _IT.replace("<which>", "<which3>"), does),
       control, up) for does, control, up in _DOES),
    *((r"make %s %s" % (_IT, looks), "detail", up) for looks, up in _LOOKS),
    *((r"(?:make )?%s smoke" % looks, "detail", up) for looks, up in _LOOKS),
    *((r"make %s %s" % (_THE_SMOKE, looks), "detail", up) for looks, up in _DETAILED),
    (r"(?:more|add more) detail (?:in|on|to) %s" % _THE_SMOKE, "detail", True), (r"less detail (?:in|on) %s" % _THE_SMOKE, "detail", False),
    (r"(?:raise|increase|turn up|more) %s" % _KNOB, "", True), (r"(?:lower|reduce|decrease|turn down|less) %s" % _KNOB, "", False),
))
_CHECKS = tuple(re.compile(says) for says in (
    r"(?:check|inspect|verify)(?: on)? %s(?: for (?:problems|errors|issues))?" % _THE_SMOKE,
    r"(?:run|do) (?:the |a )?smoke checks?",
    r"is %s (?:ok|okay|alright|all right|working|broken)" % _THE_SMOKE,
    r"what(?:'?s| is) wrong with %s" % _THE_SMOKE,
    r"(?:any|are there(?: any)?) (?:problems|issues|errors) (?:with|in) %s" % _THE_SMOKE,
))
_KNOBS = cloth._KNOBS
_OVERVIEW = tuple(re.compile(says) for says in (
    r"(?:what do|explain|describe|show me|tell me about|what are)(?: all)? (?:the |my |main )*%s(?: sim)? %s(?: do| mean)?" % (
        _SMOKE, _KNOBS),
    r"(?:which|what) %s(?: sim)? %s (?:matter|matter most|should i (?:use|change|know|learn))" % (_SMOKE, _KNOBS),
    r"what do (?:the |these |all the )?%s (?:on|of|in) %s do" % (_KNOBS, _THE_SMOKE),
))
_ON_IT = r"(?: (?:on|in|for|of) %s)?" % _THE_SMOKE
_CONTROL = tuple(re.compile(says) for says in (
    r"what (?:does|do|will|would) (?:(?:changing|raising|lowering) )?(?:the |my )?%s (?:do|mean|control|change|affect)%s" % (
        cloth._NAMED, _ON_IT),
    r"what(?:'?s| is| are) (?:the )?%s%s" % (cloth._NAMED, _ON_IT),
    r"(?:explain|describe|tell me about) (?:the )?%s%s" % (cloth._NAMED, _ON_IT),
))


def _first(said: dict, name: str) -> str:
    return next((v for k, v in said.items() if k.startswith(name) and v), "")


def _near(world: World) -> tuple:
    """The smokes that are selected, inside or out, or whose source is."""
    return tuple(home for home, source in world.smokes.items() for p in world.selection[:1]
                 if any(p == at or p.startswith(at + "/") or at.startswith(p + "/") for at in (home, source) if at))


def _about(got: dict, which: str, world: World) -> "dict | None":
    return cloth._about(got, which, replace(world, cloths=_near(world) if not which and _near(world) else tuple(world.smokes)))


def _step(low: str, world: World) -> "dict | None":
    for says, control, up in _STEPS:
        said = says.fullmatch(low)
        if not said:
            continue
        said = said.groupdict()
        got = _about({"do": "step", "control": control or said["knob"], "up": up}, _first(said, "which"), world)
        if got and not got["ask"] and not MIGHT.search(low) and world.selection and not _near(world):
            got["ask"] = "sure"                         # "it" may be the other thing that is selected
        return got
    return None


def _named(low: str) -> "tuple[str, str]":
    """The control that a question is about, and the smoke it names."""
    from synapse.sims import pyro_guide as guide
    for says in _CONTROL:
        said = says.fullmatch(low)
        key = guide.control(re.sub(r"^(?:%s(?:'s)?|pyro) " % _SMOKE, "", said["what"])) if said else ""
        if key:
            return key, said["which"] or ""
    return "", ""


def _question(low: str, world: World) -> "dict | None":
    for says in _OVERVIEW:
        said = says.fullmatch(low)
        if said:
            got = {"do": "explain", "asked": ""}
            return _about(got, said.groupdict().get("which") or "", world) if world.smokes else {**got, "home": "", "ask": ""}
    key, which = _named(low)
    if key and (MIGHT.search(low) or world.smokes and (key != "detail" or _near(world))):      # "detail" is much else in Houdini
        got = {"do": "explain", "asked": key}
        return _about(got, which, world) if world.smokes else {**got, "home": "", "ask": ""}
    if not world.smokes:
        return None                                     # a smoke made by hand is the model's to look at
    for says in _CHECKS:
        said = says.fullmatch(low)
        if said:
            return _about({"do": "check"}, said.groupdict().get("which") or "", world)
    return _step(low, world)


def read(line: str, world: World) -> "dict | None":
    """What the line asks of a smoke, or None. ``ask`` as in ``cloth.read``."""
    if not line or "\n" in line.strip() or len(line) > _LONGEST:
        return None
    low = commands.plain(line)
    if '"' in low:
        return None                                     # it quotes something
    return _question(low, world) or _make(low, world)


def hears(line: str) -> bool:
    """Whether the words could be about a smoke, before anything in the scene is looked at."""
    low = commands.plain(line or "")
    return bool(MIGHT.search(line or "") or _named(low)[0] or any(says.fullmatch(low) for says, _control, _up in _STEPS))
