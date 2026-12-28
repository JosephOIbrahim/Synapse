"""What an order says about the decisions saved earlier, read from its words alone.

:func:`points_back` finds an order for something settled ("back to the approved level"), and
:func:`touches` the decisions that go along with an order when there are too many for all of
them. No value is picked here: the model is given the decisions in the artist's own words.
"""
from __future__ import annotations

import re
from typing import Iterable, List

from synapse.prompts import decision_notes as notes
from synapse.server import decision_guard as guard


def _words(text: str) -> frozenset:
    return frozenset(text.split())


# -- the closed vocabulary ----------------------------------------------------------------

_FILLER = _words("""a an the this that these those its it my our your me us i we you please pls thanks thank ok okay hey hi
    now just again too kindly can could would lets let to at of on in for with like as back where how
    one ones value number way setting settings thing""")
_VERBS = _words("set put bring give make restore reset reapply revert return change adjust tweak apply use need want tint pick choose")
_DETERMINERS = _words("a an the this that these those my our your its")

_WHO = r"(?:(?:the )?(?:client|director|sup|supervisor|dp|lead|review)|we|they|it)"
_DID = (r"(?:said|say|left|liked|like|wanted|want|asked|set|put|promised|discussed|agreed|decided|approved|locked|chose|picked|"
        r"landed on|settled on|signed off|signed|was (?:signed off|approved|agreed|locked|settled)|use|shoot|render|deliver|had|have)")


def _phrase(pattern: str) -> "re.Pattern[str]":
    return re.compile(r"(?<!\S)(?:%s)(?!\S)" % pattern)


#: A phrase that points back at something settled.
_POINTS = tuple(map(_phrase, (
    r"(?:like|as|how|what|where|the way|the (?:number|value|level|one|setting|look)) %s (?:had |have |always )?%s(?: it| on)?" % (_WHO, _DID),
    r"(?:where|how|the way) it belongs",
    r"(?:like|as) (?:always|usual|discussed|promised)",      # "as before" and "restore" can mean the last tweak
    r"(?:the )?(?:client|director|sup|supervisor|dp) (?:approved|signed off|signed|agreed|wanted|had|locked)(?: it)?",
    r"(?:we|they) (?:had )?(?:signed off|signed|agreed|locked|picked|chose|landed on|settled on|decided)(?: on| it)?",
    r"usual|normal|standard|agreed|approved|signed off|locked|settled|decided|chosen|picked|confirmed|proper|correct|(?:right|final)(?= (?:value|level|number)(?!\S))")))
_MAKES = _phrase(r"(?:add|create|drop in|put in|throw in|build|make|need|want|give me)(?: me)?(?: a| an)? (?:second|third|new|another|extra|a|an)|add|create|drop in|put in|(?<!the )(?<!this )(?<!that )(?<!my )(?<!our )new|an? (?:usual|normal|standard)|another|one more|set up (?:a|an)")
#: It asks, shows or checks: no order for a value.
_ASKS = _words("what whats which how when where who why did do does is are was were has have had remind tell show list check confirm compare")
_POLITE = _words("please pls hi hey ok okay now just and so , . can could would you kindly i want to")
_PREPARES = _phrase(r"set up|prep|prepare|ready|finali[sz]e")
_SET_FOR = re.compile(r"(?<!\S)set (?:\S+ ){1,3}(?:up (?=for\b)|(?=for (?:the|this) (?:render |plate |final )?pass\b))")
_SCOPE = _phrase(r"(?:for|on|in) (?:this|the|our) (?:show|shot|scene|project|job|film|pass|render pass|plate pass)|(?:this|the|our) shows?")

#: A setting as an order or a decision says it.
_SETTING = tuple((_phrase(words), frozenset(keys.split("|"))) for words, keys in (
    (r"sensor width|sensor|film ?back", "sensor width"), (r"focus distance|focus", "focus distance"),
    (r"focal length|focal|lens(?:es)?|millimet\w+", "focal length"), (r"fstop|aperture|dof", "f-stop"),
    (r"exposures?|stops?", "exposure"), (r"intensity|brightness", "intensity"), (r"level|strength", "exposure|intensity"),
    (r"(?:color )?temperature|color temp|temp|kelvin", "color temperature"), (r"colou?rs?|tint|hue", "color"),
    (r"roughness|finish|gloss(?:iness)?|shine", "roughness"), (r"metalness|metal", "metalness"),
    (r"sample count|samples?|sampling|spp", "samples"), (r"(?:frame |delivery )size|resolution|res|size", "width|height"),
    (r"width", "width"), (r"height", "height"), (r"engine", "engine"), (r"start frame", "start frame"), (r"end frame", "end frame"),
    (r"seed", "seed"), (r"hdri|texture|map|file", "file"), (r"motion blur", "motion blur"), (r"denoiser", "denoiser"), (r"look", "color|roughness")))

#: The words for a kind of node; the narrower kinds come first.
_KINDS = {"camera": "camera cameras cam cams", "dome": "dome domes domelight domelights skydome sky",
          "sun": "sun suns sunlight", "render": "render renders karma rendering final finals delivery deliverable deliverables plate plates",
          "cache": "cache caches filecache filecaches", "material": "material materials shader shaders mat mats",
          "smoke": "smoke pyro", "light": "light lights lamp lamps"}
_KIND = {word: kind for kind, words in _KINDS.items() for word in words.split()}
#: The settings a new thing of a kind takes.
_HOME = {"camera": {"focal length", "f-stop", "focus distance", "sensor width"},
         "render": {"samples", "width", "height", "engine", "motion blur", "denoiser"},
         "cache": {"start frame", "end frame"}, "light": {"exposure", "intensity", "color temperature"}}
_HOME["dome"] = _HOME["sun"] = _HOME["light"]
#: Parameter names for a setting, where the guard's own list doesn't say them.
_PARMS = {"width": ("resolutionx", "resx", "res1"), "height": ("resolutiony", "resy", "res2")}


# -- reading a line -----------------------------------------------------------------------

def _tokens(text: str) -> list:
    low = guard._fold(text or "")
    low = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", low)
    low = re.sub(r"\bf ?stop\b", "fstop", low).replace("depth of field", "dof")
    return re.findall(r"[a-z0-9_]+(?:\.\d+)?|[^\sa-z0-9_]", low)


def _canon(word: str) -> str:
    one = notes._ONE.get(word) or notes._ONE.get(word.rstrip("s"))
    return one or (word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word)


class Line:
    """What each word of a line is."""

    def __init__(self, tokens: list):
        self.tokens, self.left = tokens, [t if t not in ",.!;:" else "" for t in tokens]
        self.kinds, self.keys, self.plural = [], [], False
        said = " ".join(t or "#" for t in self.left)
        if _SET_FOR.search(said):                           # "set X up for the pass"
            self.left[self.left.index("set")] = "ready"
            if "up" in self.left:
                self.left[self.left.index("up")] = ""
        self.prepares, self.makes = self._take(_PREPARES, drop=False), ""
        said = " ".join(t or "#" for t in self.left)
        for hit in _MAKES.finditer(said):                   # the kind right after them is what is made
            after = next((t for t in said[hit.end():].split() if t not in _FILLER), "")
            self.makes = self.makes or _KIND.get(after, "")
        self._take(_MAKES)
        self._take(_PREPARES)
        self._take(_SCOPE)
        self.points = any([self._take(p) for p in _POINTS])
        for words, keys in _SETTING:
            self.keys += [keys] * self._take(words)
        self.works = bool(set(tokens) & _VERBS)
        self._rest()

    def _take(self, pattern, drop: bool = True) -> int:
        said = " ".join(t or "#" for t in self.left)
        hits = list(pattern.finditer(said))
        if drop:
            for hit in hits:
                first = said[:hit.start()].count(" ")
                for i in range(first, first + hit.group().count(" ") + 1):
                    self.left[i] = ""
        return len(hits)

    def _rest(self) -> None:
        words = [t for t in self.tokens if t not in ("please", "pls", "can", "could", "you", "ok", "okay", "hey")]
        ordered = len(words) > 1 and words[0] in ("render", "cache", "light") and words[1] in _DETERMINERS      # "cache the cloth": a verb
        for word in self.left:
            if word in _KIND and not (ordered and word == words[0]):
                self.kinds.append(_KIND[word])
                self.plural |= word.endswith("s") and word[:-1] in _KIND


def points_back(line: str) -> bool:
    """An order for something that was settled, in words that point back at it: "the key like the client approved it"."""
    tokens = _tokens(line)
    if len(line) > 200 or "?" in tokens or any(t.isdigit() or t[:1].isdigit() and "." in t for t in tokens) \
            or next((t for t in tokens if t not in _POLITE), "") in _ASKS:
        return False
    return Line(tokens).points


def names_in(text: str) -> set:
    """The things a line is about: "key", "fill"."""
    return {_canon(p) for t in _tokens(text) for p in [t, *t.split("_")] if p in ("key", "fill", "rim") or _canon(p) not in notes._WORK
            and p not in _FILLER | _VERBS | {"is", "are", "no", "not", "now", "out", "longer"} and not p[:1].isdigit() and p.isalnum()}


_SETTLED = r"(?:usual|normal|standard|agreed|approved|signed(?: |-)?off|signed|locked|settled|decided|chosen)"
#: A line that ends by pointing back: "the sun's color as approved", "back to the agreed level".
_ENDS_BACK = re.compile(r"\S (?:(?:as|like|how|where|what) (?:%s (?:had |have |always )?%s(?: it| on)?|before|last time|always|discussed|promised|%s)|"
                        r"(?:back )?(?:to|on) (?:the |its |our )?(?:%s|show)(?: (?:one|level|value|look|color|setting|number|lens|exposure|intensity|brightness))?|"
                        r"back to what was %s|back to (?:what|the (?:one|level|value|look|color|setting|number|lens|exposure|intensity|brightness)) %s (?:had |have )?%s(?: on)?)$"
                        % (_WHO, _DID, _SETTLED, _SETTLED, _SETTLED, _WHO, _DID))
_STATES = re.compile(r"\b(?:is|are|stays?|remains?|always|never|must|will)\b")
#: It says what holds or what somebody does, or names a choice: that can be a new decision.
_HOLDS = re.compile(r"\b(?:keep\w*|hold\w*|no|not|dont|from now on|leave|we|they|go|goes|runs?|uses?|gets?|renders? (?:on|at|in|with)|shoots?|delivers?|has|have|wants?|remember|cpu|gpu|xpu|off)\b|\bon$|\d")


def _before_the_pointer(line: str) -> "tuple[str, bool]":
    """The line without its "as approved" or "like always" at the end, and whether it had one."""
    low = re.sub(r"(?:[ .!,]|\b(?:please|pls|now|again))+$", "", " ".join(_tokens(line)))
    back = _ENDS_BACK.search(low)
    return (low[:back.start() + 1] if back else low).strip(), bool(back)


def only_points_back(line: str) -> bool:
    """An order for what was settled earlier. It says nothing that could be saved."""
    said, back = _before_the_pointer(line)
    return back and not _STATES.search(said) and not _HOLDS.search(said)


#: The whole line is "set the key back to the approved level", maybe after "the client approved it".
_ORDERS_BACK = re.compile(r"(?:(?:the )?(?:client|director|dp|sup|supervisor) (?:approved|signed off|signed|agreed)(?: on)?(?: it| that)?(?: off)?(?: ,| and| so)? )?"
                          r"(?:please )?(?:set|put|bring|take|turn|dial) (?:the |my |our )?[\w/]+(?: light)?(?: (?:exposure|intensity|level|brightness))? back (?:up |down )?(?:to|on) "
                          r"(?:that|(?:the |its )?%s|that (?:level|value)|(?:the |its )?%s (?:level|value|exposure|intensity|brightness|look)|what %s %s)(?: please)?[ .!]*" % (_SETTLED, _SETTLED, _WHO, _DID))


def orders_back(line: str) -> bool:
    """An order for what was settled and not a word more, so there is nothing new to save."""
    return bool(_ORDERS_BACK.fullmatch(" ".join(_tokens(line))))


# -- the decisions ------------------------------------------------------------------------

#: ", and the old number is out": a value that was left behind.
_GONE = re.compile(r"[,;.] ?(?:and |but )?(?:the )?-?[\d.]+(?: ?[a-z]+)? (?:is|was) (?:out|gone|dead|history|retired|too [a-z]+)\b|[,;] ?(?:and |but )?[\w ]*?\b(?:is|was) (?:retired|out|gone|dead)\b|, ?no more [\w ]+")
#: "one stop lower", "up by 2": an amount, not where it stands. "No brighter than that" is a limit.
_BY_AMOUNT = re.compile(r"(?<!no )(?<!not )(?<!any )(?<!never )\b(?:lower|higher|brighter|dimmer|darker|warmer|cooler|wider|tighter|longer|rougher|smoother|half|twice|double)\b"
                        r"|\b(?:up|down) (?:by )?[\d.]+|(?:\d|\bone|\btwo|\bthree|\ba) ?stops?\b")
#: What was decided is off or open again, whatever number stands beside it.
OVER = re.compile(r"\b(?:mistakes?|wrong|reject\w*|supersed\w*|overrul\w*|overrid\w*|on hold|hold off|rethink\w*|reconsider\w*|revisit\w*|under review|"
                  r"up for|up in the air|in question|undecided|tbd|not final|temporary|placeholder|pending|until(?! [\w ]*\b(?:says?|tells?|otherwise|changes?)\b)|lapsed|doubts?)\b")
_EVERY = re.compile(r"\b(?:every|all|any|each|new|whole|always|we (?:shoot|use|render|deliver)|the show|this show|this job|this film)\b")


def _key_of(parm: str) -> str:
    plain = guard._plain(parm)
    wide = next((key for key, names in _PARMS.items() if plain in names), "")
    return wide or next((key for key, _words, names, _home in guard._SETTINGS if plain in names), plain)


#: A number with its sign. In "1.5-2" the dash is no sign.
_SAID = re.compile(r"(?:(?<![\w.)])-)?(?:\d+(?:\.\d+)?|\.\d+)")


#: Digits that are part of a name: "light1", "area_light_03", "domelight12", "light 1". In "f2.8" they are the value.
_IN_A_NAME = re.compile(r"\b(?!ev\d)(?:[a-z]\w*_[a-z]*|[a-z]{2,}-?|[a-egh-su-z])\d\w*\b(?!\.\d)|\b(?:light|lamp|camera|cam) \d+\b(?!\.\d)")


def _no_names(low: str) -> str:
    """The words with the digits of names blanked, at the same places."""
    return _IN_A_NAME.sub(lambda m: re.sub(r"\d", "#", m.group()), low)


def _said_numbers(low: str) -> list:
    return [float(n) for n in _SAID.findall(low)]


class _Held:
    """One decision: what it speaks of."""

    def __init__(self, row: dict):
        said = guard._fold(row.get("decision") or "")
        #: The numbers that it says are out, and those that it leaves standing.
        self.out = {n for hit in _GONE.finditer(_no_names(said)) for n in _said_numbers(hit.group())}
        self.row, self.low = row, _GONE.sub("", said)
        self.numbers = _said_numbers(_no_names(self.low))
        tokens = _tokens(self.low)
        read = Line(tokens)
        self.words = {_canon(w) for t in tokens for w in [t, *t.split("_")] if w not in notes._WORK}
        self.kinds = set(read.kinds)
        guarded = {_key_of(t["parm"]) for t in row.get("guards") or () if t.get("parm")}
        self.keys = set().union(*read.keys, guarded)
        if "exposure" in self.low:                          # "stays at exposure 3" says nothing of the intensity
            self.keys -= {"intensity"} - guarded
        if not self.keys and notes._colors(self.low) != ([], []):      # copper's roughness is no color
            self.keys.add("color")
        if notes._side(notes._KINDS["shine"], self.low) != (0, set()):
            self.keys.add("roughness")
        for said_as, keys in ((r"\d ?mm\b", {"focal length"}), (r"\bf ?/ ?\d", {"f-stop"}), (r"\b\d{3,5} ?(?:px )?wide\b", {"width"}),
                              (r"\b\d{3,5} ?(?:x|by) ?\d{3,5}\b", {"width", "height"})):
            if re.search(said_as, self.low):
                self.keys |= keys
        if not self.keys and self.words & {"key", "fill", "rim", "sun", "sky", "lamp"} and len(self.numbers) == 1:
            self.keys = {"exposure"}                        # "the fill goes to 2.5"
        self.keys &= set().union(*(keys for _p, keys in _SETTING))
        self.wide = row.get("scope") == "project" or bool(_EVERY.search(self.low)) or read.plural


def _still_standing(decisions: List[_Held]) -> List[_Held]:
    """A number that one decision puts out ends the other decisions for it on the same thing."""
    ended = [other for held in decisions if held.out for other in decisions
             if other is not held and other.words & held.words and other.keys & held.keys and held.out & set(other.numbers)]
    return [held for held in decisions if held not in ended]


def shown(parm: str) -> str:
    """The name the tools take: a light's "exposure", not its USD encoding."""
    hit = re.fullmatch(r"xn__(?:inputs|karma)?(\w+?)_[a-z0-9]{2,4}", parm)
    return hit.group(1) if hit else parm


def touches(line: str, rows: Iterable[dict]) -> List[dict]:
    """The standing decisions (newest first) that share a thing, a kind of thing or a setting with this
    order, at most three. It says nothing about whether the order needs them."""
    tokens = _tokens(line)
    if not tokens or len(line) > 200 or "?" in tokens or any(t[:1].isdigit() for t in tokens) \
            or next((t for t in tokens if t not in _POLITE), "") in _ASKS:
        return []
    read = Line(tokens)
    if not (read.works or read.makes or read.prepares or read.points or set(tokens) & {"add", "make", "build", "need", "back", "like", "at"}):
        return []
    keys, named = set().union(*read.keys), names_in(line)
    kinds = set(read.kinds) | ({read.makes} - {""}) | {_KIND[t] for t in tokens if t in _KIND}
    out = []
    for age, held in enumerate(_still_standing([_Held(r) for r in rows])):
        score = 2 * len(named & held.words) + len(keys & held.keys) + len(kinds & (held.kinds | {k for k in _HOME if held.wide and _HOME[k] & held.keys}))
        if score:
            out.append((-score, age, held.row))
    return [row for _s, _a, row in sorted(out, key=lambda o: o[:2])[:3]]
