"""An order to put a setting back to what was decided: "put the key back to the approved exposure".

:func:`hear` reads one line, and only when every word of it is known. It picks no value and no
light: it says which names and settings the line gives, and the saved decisions say the rest
(panel/restore.py). Any other word, a number, a "not" or a second job leaves the line to go where
it goes anyway. No Qt, no hou.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from synapse.prompts import decision_uses as U

#: Longer lines hold more than one order.
LONGEST = 220


@dataclass(frozen=True)
class Heard:
    #: The groups of things named, each a tuple of paths that fit the name: "rim" can be two lights.
    nodes: "tuple[tuple[str, ...], ...]" = ()
    keys: frozenset = frozenset()           # "exposure", "focal length"; empty: no setting was named
    kinds: frozenset = frozenset()          # "light", "camera", where only the kind was named
    missing: str = ""                       # a light or camera that isn't there
    aside: "tuple[str, ...]" = ()           # the parts of the line that nothing is done about, in the artist's words
    loose: bool = False                     # not every word was understood: only worth a question when something is off


# -- the words ------------------------------------------------------------------------------

_PEOPLE = r"(?:the |our |my )?(?:clients?|directors?|cd|sup|supe|supervisors?|vfx sup\w*|cg sup\w*|dp|dop|lead|team|show|studio|producers?|production|agency|brand)"
_WHO = r"(?:%s|everyone|everybody|(?:we|they|you)(?: all| both)?|i|he|she|(?:the )?\w+ and i|(?!(?:nobody|noone|one|who|never|not|no|is|was|are|were|be|been|it|that|this|has|had|have|got|should|«\w*)\b)[a-z]+)" % _PEOPLE
_DONE = r"(?:agreed(?: up)?(?: on)?|decided(?: on(?! (?:review|dailies|the|our|last|\w+day))| upon)?|settled(?: on)?|approved|signed(?: it)? off(?: on(?! (?:review|dailies|\w+day)))?|locked(?: in(?! (?:review|dailies|the|our|last))| down)?|okayed|ok'd|picked|chose|confirmed)"
_LIKED = r"(?:%s|liked|wanted|asked for|loved)" % _DONE
_TIME = (r"(?:already|originally|last (?:week|night|time|friday|monday|tuesday|wednesday|thursday)|yesterday|today|this (?:morning|week|afternoon)|earlier(?: today| this week)?|"
         r"(?:in|at|during|on|from|before|after|over|since) (?:(?:the|our|last|latest|first|final|client|noon|morning|yesterdays?|todays?|team|lookdev|lighting|that|this|next) ){0,3}"
         r"(?:mon|tues|wednes|thurs|fri|satur|sun)?(?:day|dailies|reviews?|meeting|session|calls?|rounds?|notes?|review notes|playblast|walkthrough|standup|sync|approval|render(?: queue)?|test|change|edit|pass|tweak|commit|merge|week|night|lunch|handoff|delivery))")
_WHEN = r"(?: %s)*" % _TIME
#: "... before the render", "from last week's dailies": when, and never what.
_TAIL = re.compile(r" (?:(?:in|from|during) (?:(?:the|our|last|latest|client|yesterdays?|todays?|team|lookdev|lighting|that|this) ){0,3}(?:mon|tues|wednes|thurs|fri|satur|sun)?(?:day|dailies|reviews?|meeting|session|calls?|rounds?|notes?|walkthrough|week)"
                   r"|before (?:(?:the|our|this) )?(?:noon |next |client |final )?(?:reviews?|render queue|renders?|delivery|handoff|dailies|meeting|lunch)"
                   r"|before (?:we|i) (?:render|send|submit|deliver|ship|start|wrap|leave|go|(?:send|deliver|submit) (?:the |this )?(?:shot|it)|do anything else)"
                   r"|across the (?:board|scene|shot)|by mistake|by accident|wise)(?![\w'])")
_ADVERB = r"(?:(?:have|had|has|all|both|already|originally|finally) )*"
#: What was decided can stand for a thing, a setting or a value.
_HEAD = r"(?:«[ns]\d*»|one|ones|number|value|values|look|looks|amount|setting|settings|stuff|things?|version|state|setup|everything|all|ones?)"
_POINT = re.compile(
    r"\b(?:(?:what(?:ever)?|where(?:ver)?|how|the way|as|like) (?:(?:%(who)s %(adv)s%(liked)s)|(?:it |they |that )?(?:was |were |is |had been |has been |got )?(?:already |originally )?%(done)s)"
    r"|(?:the )?(?:«[ns]\d*» )*%(head)s (?:that |which )?%(who)s %(adv)s%(liked)s"
    r"|(?:where|what) the decision (?:was|is|said|says)|(?:to|per|with|match) (?:the|our|that|its|%(people)ss?) decision(?: (?:we|they) made)?)(?: (?:it|them)(?! (?:back|again|to|up)\b))?%(when)s(?![\w'])" % {
        "who": _WHO, "adv": _ADVERB, "liked": _LIKED, "done": _DONE, "head": _HEAD, "people": _PEOPLE, "when": _WHEN})
#: "The team signed off on key2's exposure", before "set it back to that".
_SAID = re.compile(r"^(?:%s) %s%s (?:the |our |my )?(?:«[ns]\d*» ?)+$" % (_WHO, _ADVERB, _DONE))
#: "The client's approved exposure", "the agreed-on level".
_ADJECTIVE = re.compile(r"\b(?:%s )?(?:previously |originally )?(?:approved|cleared|agreed(?: upon| on)?|decided(?: on)?|signed off|locked(?: in| down)?|settled|okayed|confirmed)\b" % _PEOPLE)

_CLASSES: Mapping[str, frozenset] = {c: frozenset(words.split()) for c, words in {
    "d": "a an the my our its it's this these those on at of for in across from whole entire full every each",
    "t": "it them that",
    "o": "to",
    "v": "restore reinstate",
    "r": "reset revert return",
    "w": "set put bring",
    "u": "use apply",
    "g": "get make fix match",
    "e": "go move take give turn change switch roll snap dial kick pop pull push drop come knock shove crank flip",
    "q": "undo",
    "b": "back again home",
    "f": "restoring restored resetting reverting returning fixing",
    "m": "need needs should must wants want",
    "h": "has have be",
    "k": "light lights lamp lamps lighting rig scene shot",
    "l": "look looks settings setting stuff everything all things thing value values level levels ones one number amount version setup state numbers only completely right",
    "y": "please pls plz thanks thank thx ty cheers ok okay hey hi yo now just exactly can could would will you synapse alright kindly",
    "i": "is are was were isn been got gets",
    "x": "off gone lost wrong drifted nudged bumped moved changed touched shifted slipped broken broke drift drifting changes edit edits somebody someone "
         "anybody whoever who something",
}.items()}
_CLASS = {word: c for c, words in _CLASSES.items() for word in words}
_POLITE = re.compile(r"\b(?:(?:can|could|may) (?:we|i) (?:please )?(?:have|get)|(?:i|we)(?:'d| would) (?:like|love)|(?:i|we) (?:want|need)|(?:can|could|will|would) (?:you|we)(?: please)? do (?:that|it|this)(?: for me)?|do (?:that|it)|for me|if you can|lets|let's)\b")
_LIGHT_ROLE = r"(?:key|fill|rim|kicker|dome|sun|sky|hdri|bounce|moon|backlight|practical)"
#: What the whole line may be about, in a first look that needs no scene.
_MAYBE = re.compile(r"\b(?:approv\w+|agreed|decided|decision|settled|signed|locked|okayed|ok'd|confirmed|liked|loved|wanted|picked|chose|asked)\b")
_GOES = re.compile(r"\b(?:back|again|to|restor\w+|reinstate|reset|revert|return|undo|use|apply|match|put|needs?|at|on|set|fix|where)\b")


def _fold(line: str) -> str:
    low = " ".join(unicodedata.normalize("NFKC", line or "").replace("\u2019", "'").casefold().split())
    low = re.sub(r"\bf[ -]stop\b", "fstop", low)
    low = re.sub(r"\bmm\b", "focal", low)                     # "the decided mm"
    low = re.sub(r"\bback (?:up|down|over) (?=to\b)", "back ", low)
    low = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", low)
    low = re.sub(r"(?<![\w'])u(?![\w'])", "you", low)
    low = re.sub(r"([,;:.!])(?=\s|$)", r" \1", low)
    return re.sub(r"(?<=\w)'s\b(?<!let's)(?<!it's)", "", re.sub(r"(?<=s)'(?=\s)", "", low))


def maybe(line: str) -> bool:
    """Worth reading the saved decisions for."""
    low = _fold(line)
    return 0 < len(low) <= LONGEST and bool(_MAYBE.search(low) and _GOES.search(low) or re.search(r"\b(?:restor\w+|reinstate|sign off|cleared|%s (?:\w+ )?(?:version|number|values?|settings?|look|level|figure|pick|choice|call|one|lock))\b" % _PEOPLE, low))


def points_back(line: str) -> bool:
    """It speaks of going back to something decided, whether or not the rest of the line can be read."""
    low = _fold(line)
    return bool(_MAYBE.search(low)) and bool(re.search(r"\b(?:back|again|restor\w*|reinstat\w*|reset|revert|return|undo)\b", low) or _POINT.search(low))


def spoken(name: str) -> str:
    """"key_light2" and "KeyLight2" as they are said: "key light 2"."""
    return " ".join(re.findall(r"[a-z]+|\d+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower()))


def _named(text: str, things: Sequence[Mapping[str, Any]]) -> "tuple[str, list, str]":
    """(the line with a mark where each thing stood, the paths behind each mark, a light that isn't there)."""
    marks: list = []

    def put(pattern: str, paths) -> None:
        nonlocal text

        def swap(_hit):
            marks.append(tuple(paths))
            return "«n%d»" % (len(marks) - 1)
        text = re.sub(r"(?<![\w«/])%s(?![\w»/]| \d)" % pattern, swap, text)
    by_name: dict = {}
    for thing in things:
        for said in {thing["name"].lower(), spoken(thing["name"])}:
            by_name.setdefault(said, []).append(thing["path"])
    for said in sorted(by_name, key=len, reverse=True):
        if said not in _CLASS and said not in _SETTINGS_ALONE:
            put(re.escape(said) + r"(?:s(?= (?:exposure|intensity|brightness|level|lens|focal|color|temp)))?(?: ?lights?| ?lamps?)?", dict.fromkeys(by_name[said]))
    # A part of a name: "rim" for rim_left and rim_right, "left rim" for one of them.
    parts: dict = {}
    for thing in things:
        for word in spoken(thing["name"]).split():
            if len(word) > 2 and word not in _CLASS and word not in _SETTINGS_ALONE and word not in _KIND_WORDS and not _ADJECTIVE.fullmatch(word):
                parts.setdefault(word, set()).add(thing["path"])
    if any("back" in spoken(t["name"]).split() for t in things):
        put(r"back ?(?:light|lamp)", [t["path"] for t in things if "back" in spoken(t["name"]).split()])
    if parts:
        one = r"(?:%s)" % "|".join(sorted(map(re.escape, parts), key=len, reverse=True))

        def run(hit):
            fits = set.intersection(*(parts[w] for w in re.findall(one, hit.group())))
            if not fits:
                return hit.group()
            marks.append(tuple(t["path"] for t in things if t["path"] in fits))
            return "«n%d»" % (len(marks) - 1)
        text = re.sub(r"(?<![\w«/])%s(?: %s)*(?: ?lights?| ?lamps?)?(?![\w»/]| \d)" % (one, one), run, text)
    gone = re.search(r"(?<![\w«/])%s(?: ?lights?)?(?:[ _]?\d+)?(?![\w»/])" % _LIGHT_ROLE, text)
    missing = gone.group() if gone else ""
    if gone:
        marks.append(())
        text = text[:gone.start()] + "«n%d»" % (len(marks) - 1) + text[gone.end():]
    return text, marks, missing


_KIND_WORDS = {"camera": "camera", "cameras": "camera", "cam": "camera", "cams": "camera"}
_LIGHTS = frozenset("light lights lamp lamps lighting rig".split())
#: Setting words that are also parts of node names.
_SETTINGS_ALONE = frozenset("exposure intensity brightness level focus lens focal aperture roughness metalness color colour temperature samples width height resolution look finish".split())
#: The decided thing in general. "Look" and "level" are no single setting here.
_NOT_ONE = frozenset(("color|roughness",))


def _settings(text: str) -> "tuple[str, list]":
    keys: list = []
    for pattern, those in U._SETTING:
        if those in _NOT_ONE or those == frozenset(("color", "roughness")):
            continue

        def swap(hit, those=those):
            if hit.group() in ("file", "map", "size", "metal", "finish", "res"):
                return hit.group()
            keys.append(those)
            return "«s%d»" % (len(keys) - 1)
        text = pattern.sub(swap, text)
    return text, keys


def _clauses(text: str) -> list:
    return [c.strip() for c in re.split(r"\s*(?:[,;:!]+|\.(?=\s|$)|\s[-\u2013\u2014]+\s|\band\b|&|\+|\bso\b|\bthen\b|(?=\b(?:because|cause|cuz|coz|bc)\b)|(?=\bsince (?:it|its|it's|the|we|i|someone|somebody|«))|(?<=\S)(?=\?))\s*", text) if c and c.strip(" ?")]


_N = r"[dknstpal]"          # what can stand around a name
_ORDER = re.compile(
    r"[yd]*(?:"
    r"v[dknstlpaoP]*b?[dknstlpaoP]*"                                # restore the approved look
    r"|e(?=.*b.*[pPa])[dknstlpaobP]*|[rwg](?=.*(?:b|o[dkns]*[pa]|P)|.*P)[dknstlpaobPhge]*"         # put the key back to the approved exposure
    r"|u[dknst]*[pa][dknstlpao]*"                                   # use the approved exposure on the key
    r"|(?=.*[pP a])[dknstlpa]*m(?=.*[bfvrwge]|[dknsl]*[pa])(?:o)?[dknstlpaobfvrwgehP]*"      # the key needs to go back to approved
    r"|(?=.*b)[dknstlpaobP]+"                                       # key back to the approved exposure
    r"|[dknsl]*[nk][dknsl]*o[dkns]*[pa][dknslpa]*"                  # key2 to the level we all agreed on
    r"|[dkns]*n[dkns]*[vr]o[dkns]*[pa][dknsl]*"                     # rim restore to decided
    r"|q(?=.*x)[dknstlxbo]*"                                        # undo the drift on the dome
    r"|[vrw]?[dt]*b[to]*)y*")
_REMARK = re.compile(r"(?:y*[dknstlpaPh]*i*x[dknstlpaoPixb]*|S)y*")
_BESIDE = re.compile(r"[dknslpPya]*|l[dt]*|y*[rv]ty*")


#: A reason beside the order may be in any words, as long as it can't be a second job, a condition or a "but".
_TELLS = re.compile(r"(?:(?:because|cause|cuz|coz|bc|since|as|so|sorry|and|now|ok|okay|yeah|ugh|oops|well) )*(?:"
                    r"(?:it|its|it's|the|this|that|that's|thats|these|those|there|he|she|we|we're|were|i|i'm|im|i've|they|they're|someone|somebody|something|nobody|whoever|my|our|a|an|some|everything|all|both|"
                    r"camera|cam|lights|clients?|sup|supe|supervisor|director|lead|dp|«n\d+»|«s\d+») .*?\b(?:is|isn't|isnt|was|wasn't|were|are|aren't|been|got|had|has|have|didn't|don't like|dont like|"
                    r"looks?|feels?|reads?|went|made|lost|broke|overwrote|overrode|wrecked|forgot|blew|cut|put|depends|(?!need)[a-z]{3,}ed|overwritten|broken|too (?:hot|bright|dark|dim|cold|warm|soft|low|high|much|far|strong))\b.*"
                    r"|(?:was|got|went|looks?|looking|still|too|way too|accidentally|probably|drifted|forgot|changed|moved|nudged|bumped|shifted|drifting|overwritten|never (?:reset|touched|changed)|blowing|eating|washing|flattening)\b.*"
                    r"|(?:it's|its|that's|they're|i'm|we're) .*|no idea .*|ignore the (?:experiments?|tests?|tweaks?)|(?:and )?(?:nothing else|just that))")
_MORE_THAN_A_REASON = re.compile(
    r"\d(?!\d*»)|\b(?:if|unless|until|till|instead|except|but|though|although|however|half|halfway|partly|than|also|then|next|please|pls|can|could|should|would|will|must|want|wants|wanted|wanna|need|needs|like to|let's|lets|"
    r"prefer|rather|maybe|perhaps|wait|waiting|hold|later|yet|first|once|when|whenever|or|either|which|what|how|why|who|whether|i'll|we'll|they'll|he'll|she'll|gonna|going|to do|goes|gets|becomes?|moves|meant|mean|mind|a new|new one|another|scrap|forget|cancel\w*|never ?mind|kidding|revers\w+|revok\w+|withdr\w+|unapprov\w+|retract\w+|reject\w+|den(?:y|ied)|declin\w+|expired|obsolete|outdated|dead|void|moot|superseded|replaced|better|shown|a few|one|two|three|four|five|six|seven|eight|nine|ten|zero|deciding|debat\w+|asking|wondering|testing you|"
    r"not (?:doing|sure|ready|approved yet|final)|(?:is|are|was|looks?|it's|its) (?:\w+ )?(?:fine|good|great|ok|okay|perfect|right|correct|better|nice)|ready|asked|told|said|says|only for|just for|"
    r"new (?:value|number|decision|exposure|level)|approves|approving|decide|agree|stays?|keep|keeps|leave|plus|too please|as well|no longer|anymore|changed (?:his|her|their|my|our) minds?)\b")
_HANDS_OFF = re.compile(r"(?:and )?(?:don't|dont|do not|leave|not|without) (?:touch(?:ing)?|chang(?:e|ing)|mov(?:e|ing)|mess(?:ing)? with)?[dthe ]*(?:«n\d+»|anything else|the rest|the others?|others?|any other|lights?|camera| |,|or|and|the|alone)+")


#: A verb in its plain form orders something, unless a small word makes it a noun: "the last change", "in a test".
_ORDERS_MORE = re.compile(
    r"(?<!\bthe )(?<!\ba )(?<!\ban )(?<!\blast )(?<!\bthis )(?<!\bthat )(?<!\bmy )(?<!\bour )(?<!\bhis )(?<!\bher )(?<!\btheir )(?<!\bin )(?<!\bsome )(?<!» )(?<!\bcamera )(?<!\bcam )(?<!\bhdri )(?<!\bprevious )(?<!\bfix )(?<!\blatest )(?<!\bwrong )(?<!\bnew )(?<!\bold )"
    r"\b(?:fix|render|delete|save|lock|add|make|set|turn|move|bring|raise|lower|match|copy|create|remove|switch|change|check|try|use|apply|run|cook|bake|export|open|close|load|import|place|swap|replace|tell|show|give|"
    r"build|hide|mute|solo|kill|disable|enable|bypass|rename|duplicate|link|unlock|unlink|publish|submit|send|start|stop|undo|redo|restore|reset|revert|return|warm|cool|soften|sharpen|brighten|darken|dim|lift|drop|push|pull|rotate|"
    r"scale|aim|point|animate|key it|keyframe|increase|decrease|reduce|double|halve|boost|bump|tweak|adjust|update|reload|refresh|cache|sim|simulate|explain|find|list|compare|take|get|do|go|come)\b")
_LOOKS_LIKE_ONE = re.compile(r"\b(?:didn't|don't|doesn't|did not|to) (?:check|test|see|try|like)\b|\bput\b|\bnever reset\b")


_ABOUT_THE_DECISION = re.compile(r"\b(?:%s|approv\w+|agree\w*|decid\w+|decisions?|settled|signed|sign|locked|okayed|ok'd|confirm\w*|liked|loved|picked|chose\w*|notes?)\b" % _PEOPLE)


def _only_a_reason(clause: str) -> bool:
    if re.fullmatch(r"(?:since (?:the )?(?:last |this )?\w+|not (?:the|this|that) (?:new|current|latest|other)(?: (?:one|value|look|version|setting))?)", clause):
        return True
    # A reason may speak of the scene in any words. What speaks of the decision, or of who made it, has to be understood.
    if _ABOUT_THE_DECISION.search(clause):
        return False
    return bool(_HANDS_OFF.fullmatch(clause)) or bool(_TELLS.fullmatch(clause)) and not _MORE_THAN_A_REASON.search(clause) and not (
        _ORDERS_MORE.search(_LOOKS_LIKE_ONE.sub(" ", clause)) or re.search(r"\btoo$", clause))


def _shape(clause: str) -> "str | None":
    """One letter for each word, None with a word that isn't known."""
    out = []
    for token in clause.split():
        if token == "«p»":
            out.append("p")
        elif token == "«P»":
            out.append("P")
        elif token == "«a»":
            out.append("a")
        elif token.startswith("«n"):
            out.append("n")
        elif token.startswith("«s"):
            out.append("s")
        elif token == "«S»":
            out.append("S")
        elif token in _KIND_WORDS:
            out.append("k")
        elif token in _CLASS:
            out.append(_CLASS[token])
        elif token != "wise":
            return None
    return "".join(out)


def _adjectives(clause: str) -> str:
    """"The approved exposure" and "to approved" point back. "Get the key approved" doesn't."""
    def swap(hit):
        before, after = clause[:hit.start()].rstrip(), clause[hit.end():].lstrip()
        if re.search(r"(?:^| )an?$", before) or not after and hit.group() in ("locked", "locked in", "settled", "confirmed") and " back " not in before + " ":
            return hit.group()                          # "needs an approved exposure", "set it to locked"
        if re.match(r"(?:«[ns]|%s)" % "|".join(r"%s\b" % w for c in "lk" for w in _CLASSES[c] | (_KIND_WORDS.keys() if c == "k" else set())), after) \
                or re.search(r"(?:^|\b)(?:to|at|on|as)(?: the)?$", before):
            return "«a»"
        return hit.group()
    return _ADJECTIVE.sub(swap, clause)


# -- the looser reading ---------------------------------------------------------------------

_BACK_VERB = r"(?:roll|bring|put|set|take|wind|swap|change|dial|snap|pull|get|turn|switch|kick|pop|drop|move|push|flip|drag|throw|walk|step|crank|send|have|go|come|slide|nudge|tune|ease|lower|raise|dim)"
_DECIDED_WORD = r"(?:approved|agreed|decided|signed|locked|settled|cleared|confirmed|chosen|okayed|«[pPaS]»)"
#: An order to go back, in any words around it.
_GO_BACK = re.compile(
    r"\b(?:restore|reinstate|revert|reset|return|undo|recover|reapply|back out|roll ?back|%(verb)s (?:\S+ ){0,6}?(?:back|home))\b"
    r"|\b(?:needs?|has|have|ought|got|supposed) to (?:\S+ ){0,3}?(?:back|return|match)\b|\b(?:needs?|has|have|ought|supposed|should|must)(?: to)? (?:be|match|sit|read) (?:at|on|back|to|what|where|how|as|the|like|«P»)|^(?:\S+ ){0,4}?back (?:to|at|on|where|how|as|the way)\b"
    r"|\b(?:go|get|put|set|bring|take|dial|snap) (?:\S+ ){0,4}?to (?:\S+ ){0,2}?%(done)s|\buse (?:\S+ ){0,2}?%(done)s|\bmatch\b|^(?:please )?(?:fix|correct|sort) (?:it|that|this)\b"
    r"|^(?:the |my |our )?«n\d+»(?: «s\d+»)? to (?:\S+ ){0,3}?%(done)s" % {"verb": _BACK_VERB, "done": _DECIDED_WORD})
#: A clause that tells what happened or what somebody said, and orders nothing.
_TOLD = re.compile(r"(?:(?:and|so|but|because|since|ok|well) )*(?:i|we|he|she|they|it|someone|somebody|nobody|who|whoever|everyone|everybody|nothing|there|that|this|(?:\S+ ){1,4}?(?:is|are|was|were) (?:\S+ )?back|imagine|suppose|say|%s|(?:the |my |our )?(?:«\w+» )*(?:is|was|isn't|isnt|wasn't|went|got|has been|came|stays?))\b(?!'| to\b)" % _PEOPLE)
_DECIDED_THING = re.compile(r"\b(?:approv\w*|agreed|decided|decision|settled|signed|locked|the lock|okayed|ok'd|confirmed|chosen|picked|chose|cleared|%s (?:\w+ )?(?:version|number|value|setting|settings|look|level|figure|pick|choice|call|one|notes?|number))\b|«[pPaS]»" % _PEOPLE)
#: What makes such a clause something else than an order to go back, or more than one.
_ELSE = re.compile(
    r"\d|\b(?:if|unless|until|till|except|but|though|although|however|half|halfway|partly|partway|almost|nearly|slightly|a (?:bit|touch|little|hair|tad|notch)|than|also|then|plus|too|as well|instead|or|and|maybe|perhaps|wait|later|yet|"
    r"after|once|when|whenever|while|why|how come|who|which|whether|compare\w*|difference|between|versus|vs|like|same as|copy|paste|tonight|tomorrow|next|on \w+day|nobody|nothing|never|not|no|without|don't|dont|new|another|different|second|"
    r"remember|save|note|tell|show|explain|list|find|see|check|make sure|render\w*|delete|remove|add|create|duplicate|rename|hide|mute|solo|disable|enable|bypass|publish|export|cache|bake|animate|keyframe|warm\w*|cool\w*|soft\w*|sharp\w*|"
    r"brighten|brighter|darken|darker|hotter|increase|decrease|reduce|double|halve|keep|leave|hold|stays?|good|great|fine|nice|perfect|right|left|behind|front|better|past|beyond|above|below|over|under|away|off|from|"
    r"file|hip|folder|texture|material|shader|sim|comp|edit|plate|animation|spot|place|position|dead|broken|failing|ready|list|minus|up from|approve|approving|agree|decide|lock)\b")
#: After the decision, the order goes on with something else and no comma: "… to approved the client reversed it".
_RUNS_ON = re.compile(r"\b(?:it|it's|i|i'm|im|we|they|he|she|there|is|are|was|were|been|be|has|had|decided|decision|approval|client|director|sup|lead|dp)\b")
_WHERE_IT_STOOD = re.compile(r"\b(?:move|walk|slide|pull|push|drag|step)\b.*\b(?:where|spot|place|from)\b")
#: "The fill went off the client number": what is wrong, told against what was decided.
_OFF_FROM = re.compile(r"(?:\S+ )*?(?:is|isn't|isnt|are|aren't|was|went|got|has|wandered|drifted|moved|changed|slipped|strayed|crept|off|whole rig is)\b.*\b(?:off|from|not|isn't|isnt|without|away|past|different)\b.*")
#: Small words that say nothing more about the order.
_FILLER = frozenset("quick one real right just now asap again immediately exactly fully properly straight all way what was were is are be been it its that them this these to of on in at with by for as per we i our my the a an please "
                    "original previous last earlier old figure number reference target same where how state mark point position's standard spec official figure amount one current good known there here so out changes".split())


def _unknown(clause: str) -> int:
    """How many words of it nobody has an idea of."""
    return sum(1 for w in re.sub(r"«[^»]*»", " ", _DECIDED_THING.sub(" ", clause)).split()
               if w not in _FILLER and w not in _CLASS and w not in _KIND_WORDS and not re.fullmatch(_BACK_VERB + "|" + _PEOPLE + "|needs?|should|must|match|supposed|fix", w))


def _loosely(line: str, things: Sequence[Mapping[str, Any]]) -> "Heard | None":
    """The order in words that the strict reading doesn't know: "wind the camera back to the approved lens". Only the
    clause that orders may be in other words, two at most. Every other clause has to be a reason. The question it leads
    to says how the line was read, and comes only when something is off. Anything else goes where it went before."""
    text = _fold(line)
    wish = r"\b(?:can|could|would|will) you (?:please |pls |just |quickly )*"
    parts = [p for p in re.split(r"(?<=\?)\s*", text) if p.strip()]
    if any("?" in p and not re.search(wish, p) for p in parts):
        return None
    text = re.sub(wish + r"|\b(?:please|pls|plz|thanks|thank you|thx|ok|okay|hey|quick one|asap|for me)\b|\bi(?:'d| would) like (?:you )?to\b|\bi (?:want|need) (?:you )?to\b|\blet's\b|\blets\b", " ", text.replace("?", " . ").rstrip(" !."))
    text = re.sub(r"\bsign off\b", "signed off", " ".join(text.split()))
    if re.search(r"\b(?:after|later|tonight|tomorrow|not yet|skip|cancel|abort|stop|forget|ignore|old|older)\b|\bback from (?:the |our |its )?%s\b|\b(?:move|walk|slide|pull|push|drag|step)\b.*\b(?:where|spot|place)\b" % _DECIDED_WORD, text):
        return None
    text, marks, _missing = _named(text, things)
    text, settings = _settings(text)
    joined = re.sub(_POINT, lambda hit: (" «P» " if re.match(r"(?:what|where|how|the way|as|like|to|per|with|match)\b", hit.group()) else " «p» ") + _inside(hit.group()), text)
    orders, aside, decided = [], [], False
    for clause in _clauses(joined):
        bare = _inside_out(clause)
        shape = _shape(" ".join(_TAIL.sub(" ", " " + _adjectives(bare)).split()))
        known = shape is not None and not re.search(r"\bfrom (?:the )?«[pPa]»", bare)
        ordered = _GO_BACK.search(bare) and not _TOLD.match(bare) and not _WHERE_IT_STOOD.search(bare)
        if re.fullmatch("y*", shape or "-"):
            continue
        if re.fullmatch(r"(?:all |the )*(?:lights?|lamps?|rig|lighting) off", bare) or re.search(r"\b(?:undo|reset|revert|return|recover)\b (?:(?!to\b)\S+ ){0,3}?%s" % _DECIDED_WORD, bare):
            return None                                 # "reset the approved exposure" can mean either way
        if re.match(r"(?:fix|correct|sort) ", bare) and not any(_OFF_FROM.fullmatch(_inside_out(c)) and _DECIDED_THING.search(c) for c in aside):
            return None
        if known and ("i" in shape or "x" in shape) and _REMARK.fullmatch(shape) and not ordered:
            aside.append(clause)
        elif ordered and (known and not ("i" in shape or "x" in shape) or not _ELSE.search(_TAIL.sub(" ", " " + re.sub(r"«[^»]*»", " ", _DECIDED_THING.sub(" ", bare)))) and _unknown(_TAIL.sub(" ", " " + bare)) <= 2):
            if _RUNS_ON.search(re.split(r"«[pP]»", clause)[-1] if re.search("«[pP]»", clause) else re.split(_DECIDED_WORD, clause, maxsplit=1)[-1] if re.search(_DECIDED_WORD, clause) else ""):
                return None
            if len(re.findall("«[pP]»", clause)) > 1:
                return None
            orders.append(clause)
        elif known and _BESIDE.fullmatch(shape) or _OFF_FROM.fullmatch(bare) and _DECIDED_THING.search(bare) and not _ORDERS_MORE.search(bare) and not re.search(r"\d(?!\d*»)|\b(?:if|but|new|approves?|better|now it)\b", bare):
            aside.append(clause)
        elif re.fullmatch(r"not (?:what|how|where|the way) (?:it|this|that) is(?: now| today| right now)?", bare) or _only_a_reason(" ".join(bare.split())):
            aside.append(clause)
        else:
            return None
        decided = decided or bool(_DECIDED_THING.search(clause))
    if not orders or len(orders) > 2 or not (decided or re.search(r"\b(?:restore|reinstate)\b", " ".join(orders))):
        return None
    numbers = _numbers(" ".join(orders)) or _numbers(" ".join(aside))
    if len({marks[n] for n in numbers}) > 1 or any(not marks[n] for n in numbers) or any(marks[n] and marks[n] != marks[numbers[0]] for n in _numbers(" ".join(aside)) if numbers):
        return None
    free = re.sub(r"«[^»]*»", " ", " ".join(orders + aside))
    kinds = {"camera"} if re.search(r"\b(?:camera|cam)\b", free) else {"light"} if re.search(r"\b(?:lights|lighting)\b", free) else set()
    if numbers and kinds == {"camera"} and not all("cam" in t["name"].lower() or t.get("kind") == "camera" for t in things if t["path"] in marks[numbers[0]]):
        return None
    if numbers and re.search(r"\b(?:lights|lighting|everything|rig|all)\b", re.sub(r"«[^»]*»", " ", " ".join(orders + aside))) or not decided and not numbers:
        return None
    keys = [int(n) for c in orders for n in re.findall(r"(?<=[«~ ])s(\d+)(?=[» ])", c)]
    if not numbers and not kinds and not keys and not re.search(r"\b(?:looks?|rig|setup|everything|all|values?|settings?|levels?)\b", free):
        return None                                     # nothing says what should go back
    if not numbers and not kinds and any(_unknown(c) for c in orders):
        return None                                     # "put the chair back to the approved color"
    return Heard((marks[numbers[0]],) if numbers else (), frozenset(k for n in keys for k in settings[n]), frozenset(kinds) if not numbers else frozenset(), "", _as_typed(line, aside), True)


def hear(line: str, things: Sequence[Mapping[str, Any]]) -> "Heard | None":
    """What a line orders to go back, or None. Read word by word first, and more loosely only after that."""
    if not maybe(line) or "\n" in (line or "").strip() or re.search("[«»~]", line):
        return None
    heard = _word_by_word(line, things) or _loosely(line, things)
    return None if heard and not heard.keys and _ANOTHER_SETTING.search(_named(_fold(line), things)[0]) else heard


#: Settings no reader here knows. "Put the key back to its approved angle" isn't about the exposure that was decided.
_ANOTHER_SETTING = re.compile(
    r"\b(?:angles?|rotations?|rotated?|orientation|direction|cone|spread|shadows?|diffuse|specular|size|width|height|radius|(?<=approved )(?:scale|tilt|pan|roll)|falloff|penumbra|"
    r"softness|position|placement|translate|translation|textures?|hdris?|gobo|filters?|samples?|normali[sz]e|visibility)\b|\b(?:aim|point)\b.*\btarget\b")


def _word_by_word(line: str, things: Sequence[Mapping[str, Any]]) -> "Heard | None":
    """``things``: ``{"name", "path"}`` of every light and camera, and of every node that something was
    decided about. None: this isn't such an order, or not every word of the order itself is understood.
    A reason beside it ("somebody cranked it") may be in any words."""
    text = _fold(line)
    sentences = [part for part in re.split(r"(?<=\?)\s+", text.rstrip(" ?!.") + ("?" if text.rstrip().endswith("?") else "")) if part]
    if any("?" in part and not _POLITE.search(part) and not re.match(r"(?:(?:please|hey|ok|can you|could you|would you|will you) )*(?:restore|reset|revert|put|set|bring|roll)\b", part) for part in sentences[:-1]):
        return None                                     # "is the key right? put it back" asks first
    asks = text.rstrip().endswith("?") and not _POLITE.search(sentences[-1])
    text = _POLITE.sub(" please ", text.rstrip(" ?!.").replace("?", " . "))
    text, marks, missing = _named(text, things)
    text, settings = _settings(text)
    listed = _listed(text)
    if listed:
        text = re.sub(r"(«n\d+»(?: «s\w*»)?) ?(?:, and|,|and|&|\+) ?(?:the |my |our )?(?=«n)", r"\1 ", text)
    text = re.sub(r"\b(lights?|lighting|rig) and (?:the )?(camera|cam)\b", r"\1 \2", text)
    points, orders, kinds = 0, 0, set()
    known, told_only = [], []
    joined = re.sub(_POINT, lambda hit: (" «P» " if re.match(r"(?:what|where|how|the way|as|like|to|per|with|match)\b", hit.group()) else " «p» ") + _inside(hit.group()), text)
    for clause in _clauses(joined):
        told = points_to = _adjectives(clause)
        if _SAID.match(_inside_out(clause)):
            told = points_to = "«S»"
        shape = _shape(" ".join(_TAIL.sub(" ", re.sub(r"«in~[^»]*»", " ", told)).split()))
        fits = None
        if shape is not None:
            if re.search(r"\bfrom (?:the )?«[pPa]»", told) and "x" not in shape:
                return None                             # "back from the approved level" goes the other way
            if re.fullmatch("y*", shape):
                continue
            if "i" not in shape and "x" not in shape.replace("q", "", 1) and _ORDER.fullmatch(shape) or shape.startswith("q") and _ORDER.fullmatch(shape):
                fits = "order" if re.search("[bvrwugmfoPe]", shape) else "beside"
                if asks and not re.match(r"y*[vrwugqe]", shape):
                    return None                         # "key back to approved?" asks how things are
            elif _REMARK.fullmatch(shape) and not re.fullmatch(r"(?:all )?(?:the )?(?:lights?|lamps?|rig|lighting) off", clause) or _BESIDE.fullmatch(shape):
                fits = "beside"
        if fits:
            orders += fits == "order"
            points += len(re.findall("[pPaS]", shape))
            known.append((fits, clause))
        elif _only_a_reason(" ".join(re.sub(r"«in~[^»]*»", " ", clause).split())):
            told_only.append((points_to, clause))
        else:
            return None
    if not orders or sum(f == "order" for f, _c in known) > 3:
        return None
    if not points and not any("«a»" in told or "«p»" in told for told, _clause in told_only):
        return None
    # What the order itself names counts. A reason only says what "it" is.
    parts = [c for _f, c in known]
    numbers = _numbers(" ".join(parts))
    others = [n for _t, c in told_only if not _HANDS_OFF.fullmatch(c) for n in _numbers(c) if marks[n]]
    if numbers:
        mine = {marks[n] for n in numbers}
        if any(marks[n] not in mine and not any(set(marks[n]) & set(m) for m in mine) for n in others):
            return None                                 # "..., the fill too" is more than a reason
    elif others:
        if len({marks[n] for n in others}) > 1:
            return None
        numbers = others[:1]
    if re.search(r"\d", re.sub(r"«[^»]*»", "", " ".join(parts))):
        return None
    keys = {k for c in parts for n in re.findall(r"(?<=[«~ ])s(\d+)(?=[» ])", c) for k in settings[int(n)]}
    if not keys:
        keys = {k for _t, c in told_only for hit in re.findall(r"«n\d+» «s(\d+)»|«s(\d+)» (?:on|of) (?:the )?«n", c) for n in hit if n for k in settings[int(n)]}
    plain = re.sub(r"«[^»]*»", " ", " ".join(parts))
    if re.search(r"\b(?:move|push|pull|shove)\b.*\bwhere(?:ver)?\b", text):
        return None                                     # where it stood, not what it was set to
    if not numbers and not keys and re.search(r"\b(?:version|state)\b", text) and not re.search(r"\b(?:looks?|lights?|lighting|rig|scene|shot|setup|cam\w*|values?|settings?|everything)\b", text):
        return None                                     # "go back to the approved version" can mean the file
    for word in re.findall(r"[a-z]+", plain):
        if word in _KIND_WORDS:
            kinds.add("camera")
        elif word in _LIGHTS and word != "rig":
            kinds.add("light")
    nodes = tuple(dict.fromkeys(marks[n] for n in numbers))
    if numbers and re.search(r"(?:^|\W)(?:(?:all|the|every|other|both|and) )*(?:lights|lighting|rig|cameras?|cams?|everything|scene)\b", plain):
        cameras = {t["path"] for t in things if t.get("kind") == "camera" or "cam" in t["name"].lower()}
        if not all(set(marks[n]) <= cameras for n in numbers) or re.search(r"\b(?:lights|lighting|rig|everything)\b", plain):
            return None                                 # "the key and the camera", "the camera to the key's approved value"
    if len(nodes) > 1 and not listed:
        return None                                     # "the fill to the key's approved level"
    lost = missing if any(not marks[n] for n in numbers) else ""
    return Heard(() if lost else nodes, frozenset(keys), frozenset(kinds) if not nodes else frozenset(), lost, _as_typed(line, [c for _t, c in told_only]))


def _as_typed(line: str, clauses: list) -> tuple:
    """The parts of ``line`` that these clauses were read from."""
    parts = [p.strip(" ,;:.!?") for p in re.split(r"(?<=[.,;:!?])\s+|\s+(?=(?:and|so|then|because|cause|cuz|since|[-\u2013\u2014])\s)", line.strip())]
    out = []
    for clause in clauses:
        words = set(re.sub(r"«[^»]*»", " ", clause).split()) - {"and", "so", "then"}
        best = max(parts, key=lambda p: len(words & set(_fold(p).split())) - len(set(_fold(p).split())) / 99)
        if words & set(_fold(best).split()) and best not in out:
            out.append(best)
    return tuple(out) if out or not clauses else (" ".join(line.split()),)


def _inside(phrase: str) -> str:
    """The names and settings inside a pointing phrase still count: "the key exposure we approved"."""
    found = re.findall(r"«[ns]\w*»", phrase)
    return "«in~%s» " % " ".join(f.strip("«»") for f in found) if found else ""


def _inside_out(clause: str) -> str:
    return " ".join(re.sub(r"«in~([^»]*)»", "", clause).split())


def _numbers(text: str) -> list:
    return [int(n) for n in re.findall(r"(?<=[«~ ])n(\d+)(?=[» ])", text)]


def _listed(text: str) -> bool:
    """Several names stand side by side: "the key and the fill"."""
    names = r"«n\d+»(?: «s\w*»)?"
    return any(len(re.findall(r"«n\d+»", hit)) > 1 for hit in re.findall(
        r"%s(?:(?: ,(?: and)?| and| &| \+) (?:the |my |our )?%s)+" % (names, names), text)[:1])
