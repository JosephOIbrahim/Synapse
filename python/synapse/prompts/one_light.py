"""A typed line that asks for one new light and nothing else, read as a whole.

"Add a rim light" is what many artists type first, and the local model often built a rig for it,
or changed the light that was there. One plain light needs no model. So this hears it, and the
``one_light`` setup makes it: the role, and if they were said the side, what it lights and a name.

The line has to be used up. A word that isn't known here may be a wish the setup would leave out
("warm", "dimmer than the key", "after the grade"), and then the line goes to the model whole.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from synapse.scene_recipes import names
from synapse.scene_recipes.names import PRIM

from . import words
from .world import World

_ROLES = (
    ("rim", r"(?:back ?)?rim ?(?:light|lite)?|back ?(?:light|lite)|kicker(?: ?light)?|kick ?light|(?:hair|edge|separation) ?light"),
    ("key", r"key ?light|main light|key(?= (?:called|named|for|on)\b)|(?<=new )key"),          # "add a key" may be a keyframe
    ("fill", r"fill ?(?:light)?"),
    ("top", r"(?:top|overhead) ?light|overhead"),
    ("dome", r"(?:sky ?)?dome ?(?:light)?|sky ?light|env(?:ironment)? ?light"),
    ("sun", r"sun ?(?:light)?|(?:distant|directional) ?light"),
    ("light", r"(?:area ?)?light"),
)
_ROLE = "|".join("(?P<%s>%s)" % (role, said) for role, said in _ROLES)
#: Letters swapped or left out in the one word that every line here has.
_TYPOS = ((re.compile(r"\b(rim|key|fill|back|top|dome|sun|hair|edge|kicker|area)? ?(?:lihgt|ligth|lgiht|ligt|ligh|lght|liight|lightt)\b"),
           lambda m: (m.group(1) + " " if m.group(1) else "") + "light"),
          (re.compile(r"\bfil(?= light)"), "fill"), (re.compile(r"\b(?:ad|addd|adda)\b"), "add"), (re.compile(r"\bplese|plase|pleae\b"), "please"))

_HELLO = r"(?:hey|hi|hello|yo|ok|okay|so|and|now|right|alright|cool|great|um+|hm+|well|synapse|there|first|next|also|please|pls|plz|just|quick one|let's see)"
_CAN = (r"(?:(?:can|could|will) (?:you|we|i)(?: please| pls| just| maybe| also| quickly)?|would you please|(?:would|do) you mind|mind|"
        r"let'?s|lets|go ahead and|(?:i|we)(?:'d| would) like(?: you)? to|(?:i|we) (?:want|need)(?: you)? to|i wanna|help me)")
_VERB = (r"(?:add(?:ing)?(?: in)?|put(?:ting)?(?: in| up)?|drop(?:ping)?(?: in)?|throw(?:ing)?(?: in| up)?|pop(?:ping)?(?: in)?|stick(?:ing)?(?: in)?|"
         r"slap(?: in| on)?|chuck(?: in)?|toss(?: in)?|place|make|create|build|insert|set up|set me up with|get|get me|give me|give us|gimme|hook me up with|"
         r"have|bring in|whip up|do|use|try|hang|rig up)")
_WANT = (r"(?:(?:i|we)(?: really| just| still| also| think i| think we)? (?:need|want|could use)|could use|(?:i|we)(?:'d| would) (?:like|love)|(?:i|we)'ll take|need|needs|want|wants|"
         r"(?:it|this|(?:the|this|my) (?:scene|shot|stage|set)) (?:really |just |still )?(?:needs|wants|could use))")
_A = r"(?:(?:just |only )?(?:a single|a new|one new|one more|a simple|a basic|a lil|a little|new|a plain|a standard|a quick|some kind of|some sort of|a|an|one|another))"
_HERE = (r"(?:(?:in|into|to|on|for) (?:the |this |my |our )(?:scene|shot|stage|set|setup)|in here|in there|here|there)")
_SOFT = r"(?:please|pls|plz|thanks|thank you|thx|ta|cheers|for me|for us|now|real quick|quickly|if you can|if possible|mate|will you|would you|can you|ok|okay|too|as well|in|going)"
_SIDE = (r"(?:(?:coming |in )?(?:from|on|to|at)(?: the)? (?:(?:camera|cam|screen|frame|far|back) )?(?P<side>left|right)(?:[- ]?hand)?(?: side)?(?: of (?:the )?(?:frame|shot|screen|camera))?|"
         r"(?:camera|cam|screen|frame) (?P<side2>left|right)|(?P<side3>left|right)(?:[- ]?hand)? side)")
_ABOUT = r"(?:(?P<how>on|onto|for|behind|at|to|over|above|aimed at|pointed at|pointing at|hitting|lighting) (?:the |this |my |our )?(?P<about>/?[a-z][\w/]*))"
_NAME = r"(?:(?:and )?(?:(?:call|name) (?:it|this|that)|named?|called) ['\"]?(?P<name>(?!(?:it|this|that)\b)[a-zA-Z_]\w*)['\"]?)"

_ABOVE = r"(?:(?P<above>up top|overhead|from above|from the top|from overhead)(?: (?:of|over) (?:the )?(?P<under>/?[a-z][\w/]*))?)"
#: "we've got no environment at all": what is missing, told.
_NO_LIGHT = re.compile(r"(?:(?:i|we)(?:'ve| have)?(?: got)?|there(?:'s| is)|it has|got) no (?:[\w-]+ ?){1,3}?(?:at all|yet|here|in here|on this)?")

_HEAD = re.compile(r"(?:%s[ ,]+)*" % _HELLO)
#: "put the key light on the left" and "use the key light" are about the one that is there.
_ORDER = re.compile(r"(?:(?:%s )?%s|%s) %s |(?:(?:%s )?(?:add(?: in)?|give me|gimme)|(?:(?:i|we) )?need) (?:the (?=rim|back|fill|kick|hair|edge))?(?!light\b)" % (_CAN, _VERB, _WANT, _A, _CAN))
_BARE = re.compile(r"%s " % _A)
#: "rim light", "backlight, please": the light and nothing else. Never a bare "key", "fill" or "light".
_ALONE = re.compile(r"(?=(?:rim|back|kick|hair|edge|separation|key|main|fill|top|overhead|dome|sky|sun|env|distant|directional)[ a-z]*?(?:light|lite|kicker|dome)\b)(?!.*\b(?:too|as well)\b)")
_THING = re.compile(r"(?:%s)(?= |,|\Z)" % _ROLE)
_NAMED = re.compile(_NAME)
_TAIL = re.compile(r"[ ,]*(?:%s|%s|%s|%s|%s|%s)(?=[ ,]|\Z)" % (_ABOVE, _SIDE, _NAME, _HERE, _SOFT, _ABOUT))
_MAY_HOLD = re.compile(r"\b(?:\w*lights?|\w*light\w*|rim|key|fill|dome|kicker|kick|sun|li?g?h?t\w*)\b")

#: A sentence beside the order may say what looks wrong now. It may not ask for anything.
_TELLS = re.compile(r"\b(?:is|are|isn't|aren't|looks?|feels?|seems?|gets?|getting|reads?|blends?|blending|melts?|melting|disappear\w*|lost|loses|losing|"
                    r"lacks?|sinks?|sinking|merg\w+|fades?|fading|vanish\w*|separat\w+|sits|swallow\w*|'s|falls|falling|flat|dead)\b")
_ASKS_MORE = re.compile(
    r"\b(?:\w*lights?|rim|key|fill|dome|kicker|sun|hdri|lamp|exposure|intensity|stops?|warm\w*|cool\w*|cold\w*|soft\w*|hard\w*|bright\w*|dim\w*|colou?r\w*|"
    r"red|green|blue|orange|yellow|purple|teal|pink|white|amber|gold\w*|tint\w*|kelvin|temperature|bigger|smaller|larger|size|"
    r"render\w*|camera|cam|material\w*|shader\w*|null|node\w*|merge|wire\w*|connect\w*|before|after|until|when|if|unless|later|once|then|also|and then|plus|"
    r"add|make|put|set|move|delete|remove|change|turn|lower|raise|keep|leave|don't|do not|dont|never|without|not|no|should|must|could|would|can|want|need|needs|"
    r"already|client|director|said|says|told|asked|maybe|perhaps|think|wonder\w*|what|which|why|how|who|where|or|instead|rather|\d+)\b|\?")
_REASON = re.compile(r"[ ,]*(?:because|cause|cuz|coz|cos|since|as|so(?: that)?|to|- |, )\s*")
#: "to separate it from the background": what a rim light is for.
_PURPOSE = re.compile(r"[ ,]*(?:just )?(?:so (?:it|the \w+|this|that) (?:pops?|stands? out|separates|reads|isn't lost|doesn't get lost)|to (?:help )?"
                      r"(?:separate|lift|pull|pop|get|peel|split) (?:it|the \w+|this|that)(?: (?:off|out|away))?)"
                      r"(?: (?:from|of|against|off|a bit|a little|the|this|that|background|back|backdrop|wall|bg|table|more|better|dark|shadows?))*\Z")


def _tells(part: str) -> bool:
    """What is wrong now, told in a clause of its own."""
    part = part.strip(" ,-")
    return not part or bool(_NO_LIGHT.fullmatch(part)) or bool(len(part.split()) <= 16 and _TELLS.search(part) and not _ASKS_MORE.search(part))


def _subject(said: str, world: "World | None", told: str = ""):
    if said in ("it", "this", "that") and told:     # "the vase is lost in there, a rim light on it"
        found = {_subject(word, world) for word in re.findall(r"[a-z]\w+", told)} - {None} if world else {said}
        return found.pop() if len(found) == 1 else None
    if world is None:
        return said                                 # which prim it is, the scene says
    things = tuple(k for k in world.things if k.kind == PRIM)
    found = names.find(said, things)
    return found.path if found.status == names.ONE and found.path not in world.lights + world.cameras else None


def _order(part: str, world: "World | None", told: str = "") -> "dict[str, Any] | None":
    """The values of a clause that is wholly an order for one light, else None."""
    said = part.strip(" ,-")
    said = said[_HEAD.match(said).end():]
    order = _ORDER.match(said)
    alone = not order and not told and said == part.strip(" ,-") and _ALONE.match(said)
    bare = None if order else _BARE.match(said) or alone
    if not order and not bare:
        return None
    rest = said[(order or bare).end():]
    thing = _THING.match(rest)
    if not thing:
        return None
    values: dict[str, Any] = {"role": next(role for role, _said in _ROLES if thing.group(role))}
    asked, rest = bool(order or alone), rest[thing.end():]
    while rest.strip(" ,"):
        if _PURPOSE.fullmatch(rest):
            break
        tail = _TAIL.match(rest)
        if tail is None:
            why = _REASON.match(rest)
            if why and why.end() and _tells(rest[why.end():]):
                break
            return None
        got = tail.groupdict()
        side, about, name = got["side"] or got["side2"] or got["side3"], got["about"] or got["under"], got["name"]
        if got["above"]:                            # "a light up top"
            if values["role"] not in ("light", "top"):
                return None
            values["role"] = "top"
        for key, value in (("side", side), ("name", name), ("subject", about and _subject(about, world, told))):
            if value and key in values:
                return None
            if value:
                values[key] = value
        if about and ("subject" not in values or got["how"] == "behind" and values["role"] != "rim"
                      or got["how"] in ("over", "above") and values["role"] != "top"):
            return None
        asked = asked or bool(re.search(r"\b(?:please|pls|plz)\b", tail.group()))
        rest = rest[tail.end():]
    if "side" in values and values["role"] in ("top", "dome"):
        return None
    # "a rim light" alone may answer something, or be half a thought. A place or a please makes it an order.
    return values if asked or len(values) > 1 else None


def says_only_what(line: str) -> bool:
    """No verb in it: "fill light" may be the answer to a question the model just asked."""
    said = words.norm(line or "").lower()
    return not _ORDER.search(said)


def hears(line: str) -> bool:
    """Whether the line asks for one light and nothing else, whatever the scene holds."""
    return _read(line, None) is not None


def read(line: str, world: World) -> "Mapping[str, Any] | None":
    """The values for the ``one_light`` setup, or None when the line is anything else."""
    if not world.recipes or not world.read or world.network_known and not world.on_stage:
        return None
    return _read(line, world)


def _read(line: str, world: "World | None"):
    said = words.norm(line or "")
    if not said or len(said) > 220 or "\n" in (line or "").strip():
        return None
    low = said.lower()
    if not _MAY_HOLD.search(low):
        return None
    for wrong, right in _TYPOS:
        low = wrong.sub(right, low)
    parts = [p for p in re.split(r"(?<=[\w)'\"])\s*[.!?;:]+(?=\s|\Z)\s*|\.{2,}|\s-+\s", low) if p and p.strip(" ,.!?-")]
    orders, told, asked = [], "", low.rstrip().endswith("?")
    for part in parts:
        values = _order(part, world, told)
        named = _NAMED.fullmatch(part.strip(" ,")) if values is None and len(orders) == 1 else None
        if named and "name" not in orders[0]:       # "a rim light. Call it edge"
            orders[0]["name"] = named.group("name")
            continue
        if values is None and "," in part:          # "vase is lost in the back, add a rim"
            before, _comma, after = part.rpartition(",")
            values = _order(after, world, before) if _tells(before) else None
        if values is None and re.search(r"\b(?:so|and)\b", part):
            before, after = re.split(r"\b(?:so|and)\b", part, maxsplit=1)
            values = _order(after, world, before) if before.strip() and _tells(before) else None
        if values is not None:
            orders.append(values)
        elif re.fullmatch(r"[ ,]*(?:%s[ ,]*)+" % _SOFT, part) or _HEAD.fullmatch(part.strip(" ,") + " "):
            continue
        elif not _tells(part):
            return None
        else:
            told += " " + part
    if len(orders) != 1:
        return None
    if asked and not re.search(r"\b(?:%s)\b" % _CAN, low):
        return None                                 # "need a rim light?" asks for an opinion
    values = orders[0]
    if "name" in values:                            # with the capitals that were typed
        typed = re.search(r"\b%s\b" % re.escape(values["name"]), said, re.I)
        values["name"] = typed.group() if typed else values["name"]
    return values
