"""Which saved decisions an order needs, and the facts the model is told.

A small model doesn't look decisions up, so code picks them: at most two. A wrong value in a
scene is far worse than a missed one, so a value is handed only when every word of the order is
accounted for. Each word is the thing (a node's name, a kind there is one of, or a word the
decision names), a setting the decision is about, a phrase that points back at something
settled, a verb of making, preparing or setting, or filler. One word left over: nothing.

:func:`might` reads the words alone; :func:`pick` needs the scene's node facts. Neither touches
a scene or a store.
"""
from __future__ import annotations

import re
from functools import lru_cache
from itertools import islice
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, NamedTuple, Optional

from synapse.prompts import decision_notes as notes
from synapse.server import decision_guard as guard

MOST = 2
MANY = 20           # an order about more nodes than this is handed nothing

#: ``node`` is None for a thing that the order makes, and for a decision that is only words.
Use = NamedTuple("Use", [("row", dict), ("node", Optional[str]), ("parm", str), ("want", dict), ("new", str)])


class Node(NamedTuple):
    path: str
    type: str                   # the type's own name, lower case
    parms: Iterable[str]        # parameter names; may be read only when first looked at
    ident: Any = None           # the node itself, however it is renamed


def _words(text: str) -> frozenset:
    return frozenset(text.split())


# -- the closed vocabulary ----------------------------------------------------------------

_FILLER = _words("""a an the this that these those its it my our your me us i we you please pls thanks thank ok okay hey hi
    now just again too kindly can could would lets let to at of on in for with like as back where how
    one ones value number way setting settings thing""")
_VERBS = _words("set put bring give make restore reset reapply revert return change adjust tweak apply use need want tint pick choose")
_EVERY_ONE = _words("all every each both")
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
_TYPE = {"camera": r"^cam|camera", "dome": r"dome|envlight", "sun": r"distant|sun", "light": r"light",
         "render": r"rendersettings|renderproperties|^karma|^ifd|usdrender", "cache": r"^filecache|^rop",
         "material": r"standard_surface|principled|openpbr|previewsurface|material", "smoke": r"pyro|smoke"}
#: The settings a new thing of a kind takes.
_HOME = {"camera": {"focal length", "f-stop", "focus distance", "sensor width"},
         "render": {"samples", "width", "height", "engine", "motion blur", "denoiser"},
         "cache": {"start frame", "end frame"}, "light": {"exposure", "intensity", "color temperature"}}
_HOME["dome"] = _HOME["sun"] = _HOME["light"]
#: Parameter names for a setting, where the guard's own list doesn't say them.
_PARMS = {"width": ("resolutionx", "resx", "res1"), "height": ("resolutiony", "resy", "res2")}
_PLAIN = {"focal length": "focalLength", "f-stop": "fStop", "exposure": "exposure", "intensity": "intensity", "samples": "samplesperpixel",
          "width": "resolutionx", "height": "resolutiony", "start frame": "f1", "end frame": "f2", "engine": "engine",
          "color temperature": "colorTemperature"}
#: Settings whose value can be a word.
_CHOICES = frozenset(("engine", "motion blur", "denoiser"))
#: A part of a node's name that can be left out when it is said.
_LEFT_OUT = _words("light lgt cam camera mat mtl")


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

    def __init__(self, tokens: list, names: Iterable[str] = ()):
        self.tokens, self.left = tokens, [t if t not in ",.!;:" else "" for t in tokens]
        self.named, self.kinds, self.keys, self.unknown = [], [], [], []
        self.every = self.plural = False
        for size in (4, 3, 2, 1):                           # a node's name, as it may be written
            for i in range(len(tokens) - size + 1):
                part = self.left[i:i + size]
                name = "".join(part).replace("_", "")
                if name == "back" and self.left[i + 1:i + 2] and self.left[i + 1] in ("to", "on", "at", "where"):
                    continue                                # there is a light "back", and "back to the usual"
                if all(part) and name in names:
                    self.named.append(name)
                    self.left[i:i + size] = [""] * size
        said = " ".join(t or "#" for t in self.left)
        if _SET_FOR.search(said):                           # "set X up for the pass"
            self.left[self.left.index("set")] = "ready"
            if "up" in self.left:
                self.left[self.left.index("up")] = ""
        self.prepares, self.makes = self._take(_PREPARES, drop=False), ""
        self.making = bool(self._take(_MAKES, drop=False))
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
        ordered = len(words) > 1 and words[0] in ("render", "cache", "light") and (
            words[1] in _DETERMINERS or words[1].replace("_", "") in self.named)    # "cache the cloth": a verb
        for i, word in enumerate(self.left):
            if not word or word in _FILLER or word in _VERBS:
                continue
            if word == "get" and set(self.tokens) & {"back", "ready"} or word in ("take", "dial", "go") and "back" in self.tokens:
                continue
            if word in _EVERY_ONE:
                self.every = True
            elif word == "and" and self._joins(i):
                continue
            elif word in _KIND and not (ordered and word == words[0]):
                self.kinds.append(_KIND[word])
                self.plural |= word.endswith("s") and word[:-1] in _KIND
            else:
                self.unknown.append(word)

    def _joins(self, at: int) -> bool:
        """"and" stands between two things: anything else is a second order."""
        def thing(tokens):
            word = next((t for t in tokens if t not in _DETERMINERS), "")
            return word in _KIND or word.replace("_", "") in self.named
        before = self.tokens[:at][::-1]
        return thing(before) and thing(self.tokens[at + 1:])


_STATES = re.compile(r"\b(?:is|are|stays?|remains?|always|never|must|will)\b")


def might(line: str) -> bool:
    """A quick read of the words alone: could this be an order that needs a decision?"""
    tokens = _tokens(line)
    if not tokens or len(line) > 200 or "?" in tokens or any(t.isdigit() or t[:1].isdigit() and "." in t for t in tokens):
        return False
    if next((t for t in tokens if t not in _POLITE), "") in _ASKS:
        return False
    read = Line(tokens)
    return bool(read.points or read.makes or read.prepares or read.keys and read.works)


def asks(line: str) -> bool:
    return next((t for t in _tokens(line) if t not in _POLITE), "") in _ASKS


def names_in(text: str) -> set:
    """The things a line is about: "key", "fill"."""
    return {_canon(p) for t in _tokens(text) for p in [t, *t.split("_")] if p in ("key", "fill", "rim") or _canon(p) not in notes._WORK
            and p not in _FILLER | _VERBS | {"is", "are", "no", "not", "now", "out", "longer"} and not p[:1].isdigit() and p.isalnum()}


_SOMEBODY = re.compile(r"(?<!can )(?<!could )(?<!would )\b(?:you|we|they|it|its|i)\b(?! (?:need|want|would|like)\b)")


_SETTLED = r"(?:usual|normal|standard|agreed|approved|signed(?: |-)?off|signed|locked|settled|decided|chosen)"
#: A line that ends by pointing back: "the sun's color as approved", "back to the agreed level".
_ENDS_BACK = re.compile(r"\S (?:(?:as|like|how|where|what) (?:%s (?:had |have |always )?%s(?: it| on)?|before|last time|always|discussed|promised|%s)|"
                        r"(?:back )?(?:to|on) (?:the |its |our )?(?:%s|show)(?: (?:one|level|value|look|color|setting|number|lens|exposure|intensity|brightness))?|"
                        r"back to what was %s|back to (?:what|the (?:one|level|value|look|color|setting|number|lens|exposure|intensity|brightness)) %s (?:had |have )?%s(?: on)?)$"
                        % (_WHO, _DID, _SETTLED, _SETTLED, _SETTLED, _WHO, _DID))
#: The only sentences that let a decided exposure be written: the whole order has to be one of them. "Bring the key
#: back a stop, as approved", "stop setting the key back to the approved level" and "ok to put it back" are none.
_LEVEL = r"(?:level|value|exposure|brightness)"
#: Somebody settled it. "Back to normal" can be a default, and "set the key to approved" a mark on it.
_BY_SOMEBODY = r"(?:(?:client )?(?:agreed|approved|signed(?: |-)?off|signed)|locked|settled|decided|chosen)"
_LIGHT = r"(?:the |my |our )?(?P<light%d>[a-z][\w.]*(?: [\w.]+){0,3}?)"
_THERE = (r"(?:(?:the |its |our )?%(settled)s %(level)s|what (?:was|we|(?:the )?(?:client|director|sup|supervisor|dp|lead)) %(did)s(?: on)?|"
          r"(?:the )?%(level)s (?:that )?(?:we|(?:the )?(?:client|director|sup|supervisor|dp|lead)) %(did)s(?: on)?)"
          % {"settled": _BY_SOMEBODY, "level": _LEVEL, "did": r"(?:had )?(?:agreed|decided|approved|locked|picked|chose|settled|signed off)"})
_GOES_BACK = re.compile("(?:%s)" % "|".join((
    r"(?:(?:set|put|bring|return|take|dial|move|revert|reset|get) )?%s back to %s" % (_LIGHT % 1, _THERE),
    r"(?:set|put|bring|return|move|revert|reset) %s (?:to|at|back at) %s" % (_LIGHT % 2, _THERE),
    r"(?:set|put|bring|return|move) %s back (?:to )?(?:how|the way) (?:the )?(?:client|director|sup|supervisor|dp|lead) (?:approved|signed off)(?: it)?" % (_LIGHT % 3),
    r"go back to (?:the )?%s %s (?:on|for) %s" % (_BY_SOMEBODY, _LEVEL, _LIGHT % 4),
    r"reapply (?:the )?%s %s (?:on|to) %s" % (_BY_SOMEBODY, _LEVEL, _LIGHT % 6),
    r"(?:go back to|reapply|restore) (?:the )?%s %s %s" % (_BY_SOMEBODY, _LIGHT % 5, _LEVEL))))
_ASKED_FOR = re.compile(r"^(?:(?:please|pls|hey|okay|ok|now|just|and|so|can you|could you|would you|i (?:want|need|would like)(?: you)? to|i (?:want|need)(?= .* back )) ?,? ?)+(?!to\b)")
#: Words beside a light's name that leave it the light's brightness.
_OF_A_LIGHT = _words("light lamp exposure level brightness")


def goes_back(line: str) -> "set | None":
    """The words that name the light, for an order that asks for nothing but to set it back to its decided
    brightness: "set the key back to the approved level", "put the key back how the client approved it". None for any
    other line. The caller holds the words against the light's own name."""
    if "?" in (line or "") and not re.match(r"\W*(?:can|could|would) you\b", line.lower()):
        return None
    low = re.sub(r"(?:[ .!,?]|\b(?:please|pls|now|again))+$", "", " ".join(_tokens(line)))
    said = _GOES_BACK.fullmatch(_ASKED_FOR.sub("", low))
    if not said:
        return None
    words = next(v for v in said.groupdict().values() if v).split()
    return {w for word in words for w in word.split("_")} - _OF_A_LIGHT - {"the"} or None


#: It says what holds or what somebody does, or names a choice: that can be a new decision.
_HOLDS = re.compile(r"\b(?:keep\w*|hold\w*|no|not|dont|from now on|leave|we|they|go|goes|runs?|uses?|gets?|renders? (?:on|at|in|with)|shoots?|delivers?|has|have|wants?|remember|cpu|gpu|xpu|off)\b|\bon$|\d")


def _before_the_pointer(line: str) -> "tuple[str, bool]":
    """The line without its "as approved" or "like always" at the end, and whether it had one."""
    low = re.sub(r"(?:[ .!,]|\b(?:please|pls|now|again))+$", "", " ".join(_tokens(line)))
    back = _ENDS_BACK.search(low)
    return (low[:back.start() + 1] if back else low).strip(), bool(back)


def states(line: str) -> bool:
    """It says how a thing is or stays, as a decision does."""
    return bool(_STATES.search(_before_the_pointer(line or "")[0]))


def only_points_back(line: str) -> bool:
    """An order for what was settled earlier. It says nothing that could be saved."""
    said, back = _before_the_pointer(line)
    return back and not states(line) and not _HOLDS.search(said)


# -- the decisions ------------------------------------------------------------------------

#: ", and the old number is out": a value that was left behind.
_GONE = re.compile(r"[,;.] ?(?:and |but )?(?:the )?-?[\d.]+(?: ?[a-z]+)? (?:is|was) (?:out|gone|dead|history|retired|too [a-z]+)\b|[,;] ?(?:and |but )?[\w ]*?\b(?:is|was) (?:retired|out|gone|dead)\b|, ?no more [\w ]+")
_ANY, _BRIGHT = ("*",), {"exposure", "intensity"}
#: "one stop lower", "up by 2": an amount, not where it stands. "No brighter than that" is a limit.
_BY_AMOUNT = re.compile(r"(?<!no )(?<!not )(?<!any )(?<!never )\b(?:lower|higher|brighter|dimmer|darker|warmer|cooler|wider|tighter|longer|rougher|smoother|half|twice|double)\b"
                        r"|\b(?:up|down) (?:by )?[\d.]+|(?:\d|\bone|\btwo|\bthree|\ba) ?stops?\b")
_NUMBER = re.compile(r"\d|\b(?:%s)\b" % "|".join(guard._NUMBER_WORDS))
#: Words that can stand for a value, or for none any more: "a quarter", "free to be set per shot", "a lot wider".
_LOOSE = re.compile(r"%|\b(?:half|quarter|third|percent|free|open|flexible|unlocked|loose|whatever|any|anything|up to|per shot|chang\w+|adjust\w*|"
                    r"redone|reset|gone|lifted|expired|anymore|unlock\w*|void|cancel\w*|withdrawn|revoked|pulled|off the table|need to|new|different|forget|ignore|scrap|drop|longer|more|less|lower|higher|brighter|dimmer|darker|warmer|cooler|wider|"
                    r"tighter|rougher|smoother|double|twice)\b")
#: What was decided is off or open again, whatever number stands beside it.
OVER = re.compile(r"\b(?:mistakes?|wrong|reject\w*|supersed\w*|overrul\w*|overrid\w*|on hold|hold off|rethink\w*|reconsider\w*|revisit\w*|under review|"
                  r"up for|up in the air|in question|undecided|tbd|not final|temporary|placeholder|pending|until(?! [\w ]*\b(?:says?|tells?|otherwise|changes?)\b)|lapsed|doubts?)\b")
#: Digits that a word goes on with: "5 and a half", "1 point 5", "12 hundred".
_GOES_ON = re.compile(r"\bpoint\b|\d (?:and an? |half|quarter|\d)|\bpercent\b|%|"
                       r"\b(?:hundred|thousand|grand|dozen|(?:thir|four|fif|six|seven|eigh|nine)teen|forty|sixty|seventy|eighty|ninety)\b")
#: Where the subject of a decision ends, and where a remark on it begins.
_VERB = re.compile(r" (?:is|are|was|were|stays?|remains?|holds?|sits?|goes|go|gets?|runs?|ends?|starts?|stops? at|renders?|uses?|has|have|needs?|must|should|will|can|cannot|"
                   r"approved|signed|locked|agreed|settled|matches|match|moves?|now|always|never|at|on|to)\b")
_REMARK = re.compile(r"[,;:.] |[,;:.]$| (?:because|since|so (?:that|it|we)|for the|as (?:it|the)|when|while|but) ")
_PUT_OUT = re.compile(r"\b(?:forget|scrap|drop|lose|kill|dead|no longer|not|instead|was|were|used to|old|over|rather|from)\b")
_WHICH = _words("the a an every all each any both new our this that these those my other of on for in and show scene project shot use as shoot")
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


def _numbers(want: dict) -> set:
    return {float(v) for v in want.values() if isinstance(v, (int, float))}


def _out(low: str) -> set:
    """The numbers that a decision says are out."""
    return {n for hit in _GONE.finditer(low) for n in _said_numbers(hit.group())}


class _Held:
    """One decision: what it speaks of."""

    def __init__(self, row: dict):
        said = guard._fold(row.get("decision") or "")
        self.row, self.out, self.low = row, _out(_no_names(said)), _GONE.sub("", said)
        self.bare = _no_names(self.low)                     # for reading numbers: in "light1" there is none
        self.tokens = _tokens(self.low)
        read = Line(self.tokens)
        self.words = {_canon(w) for t in self.tokens for w in [t, *t.split("_")] if w not in notes._WORK}
        self.names = notes._named(self.low) - set(guard._NUMBER_WORDS) - set(guard._SHARES)
        self.kinds = set(read.kinds)
        self.roles = self.words & {"key", "fill", "rim"}
        #: "the back light", "every hero camera": not every light, not every camera.
        self.which = {_canon(w) for w in re.findall(r"\b([a-z]+) (?:lights?|lamps?|cam(?:era)?s?)\b", self.low)} - _WHICH - set(_KIND)
        guards = [t for t in row.get("guards") or () if t.get("parm") and not t["parm"].startswith("input ")]
        self.guarded = {t["node"] for t in guards}
        wants = [(t["node"], t["parm"], {k: t[k] for k in ("value", "low", "high") if k in t}) for t in guards]
        wants = [w for w in wants if not _numbers(w[2]) & self.out]
        if not re.search(r"\d", self.bare):                 # no number was said: only a choice can be a value
            wants = [w for w in wants if _key_of(w[1]) in _CHOICES]
        #: Two numbers, and one of them is put out in words that aren't read here.
        self.muddled = bool(len(set(_said_numbers(self.bare))) > 1 and _PUT_OUT.search(self.low))
        if {"intensity"} & {_key_of(w[1]) for w in wants} and not re.search(r"exposure|intensity|bright|strength|level", self.low):
            self.muddled = True                             # "the sun at 1": exposure or intensity?
        self.over = bool(OVER.search(self.low))
        self.muddled |= self.over
        self.wants = [] if self.muddled else wants
        self.keys = set().union(*read.keys, {_key_of(parm) for _n, parm, _w in wants})
        if "exposure" in self.low:                          # "stays at exposure 3" says nothing of the intensity
            self.keys -= {"intensity"} - {_key_of(w[1]) for w in wants}
        if not self.keys and notes._colors(self.low) != ([], []):      # copper's roughness is no color
            self.keys.add("color")
        if notes._side(notes._KINDS["shine"], self.low) != (0, set()):
            self.keys.add("roughness")
        for said_as, keys in ((r"\d ?mm\b", {"focal length"}), (r"\bf ?/ ?\d", {"f-stop"}), (r"\b\d{3,5} ?(?:px )?wide\b", {"width"}),
                              (r"\b\d{3,5} ?(?:x|by) ?\d{3,5}\b", {"width", "height"})):
            if re.search(said_as, self.low):
                self.keys |= keys
        if not self.keys and self.words & {"key", "fill", "rim", "sun", "sky", "lamp"} and len(_said_numbers(self.bare)) == 1:
            self.keys = {"exposure"}                        # "the fill goes to 2.5"
        self.keys &= set().union(*(keys for _p, keys in _SETTING))
        #: What it is about stands before its verb; what follows a comma can be a remark: "it reads better on camera".
        self.main = _REMARK.split(self.low, maxsplit=1)[0]
        subject = _VERB.split(re.sub(r"^(?:from now on|from here on|for now)\b ?|^(?:forget|ignore|scrap|drop) ", "", self.main), maxsplit=1)[0]
        about, whole = Line(_tokens(subject)), Line(_tokens(self.main))
        self.subject_kinds, self.main_kinds = set(about.kinds), set(about.kinds or whole.kinds)
        self.main_words = {t.rstrip("s") for t in _tokens(self.main)}
        clear = set().union(*whole.keys) or set().union(*read.keys)
        self.valueish = bool(self.over or _NUMBER.search(self.bare) or _LOOSE.search(self.low))
        #: The settings it can have changed. "Metallic" or "flat" beside a number don't say which, and 5600 is no exposure.
        numbers = _said_numbers(self.bare)
        guessed = _NUMBER.search(self.bare) and (self.keys & {"color", "roughness"} or self.keys & _BRIGHT and any(n > 30 for n in numbers))
        self.sharp = self.keys if clear or not guessed else set()
        if len(clear or self.keys) < 2 and len(set(numbers)) > 1 and re.search(r"\d\D*[,;:] .*\d", self.bare):
            self.muddled, self.wants = True, []     # "roughness approved: 0.35 looked plasticky, 0.6 is the one"
        said_stop = " ".join(self.tokens)
        if re.search(r"\bstops?\b", said_stop) and not re.search(r"\b(?:exposure|fstop)\b", said_stop):
            self.muddled, self.wants = True, []     # "the standard stop is 2.8": a lens's
            self.keys |= {"f-stop", "exposure"}
            self.sharp = self.keys
        self.wide = row.get("scope") == "project" or bool(_EVERY.search(self.low)) or read.plural

    @property
    def valued(self) -> bool:
        return bool(self.wants) or any(map(self.says, self.keys))

    def says(self, key: str) -> Dict[str, Any]:
        """The value its words give for a setting."""
        if self.muddled or not (re.search(r"\d", self.bare) or key in _CHOICES):
            return {}
        low = re.sub(r"\b(go(?:es)?) out\b", r"\1", self.low)     # delivered, not turned down
        if key in ("width", "height"):
            size = guard._amount(low, "resolution").get("value")
            if size:
                return {"value": size[key == "height"]}
            return guard._amount(low, "width") if key == "width" else {}
        return guard._amount(low, key)


def _still_standing(decisions: List[_Held]) -> List[_Held]:
    """A number that one decision puts out ends an older decision for it on the same thing."""
    ended = [other for held in decisions if held.out for other in decisions
             if other is not held and other.words & held.words and other.keys & held.keys
             and held.out & set().union(*(_numbers(w) for w in [w[2] for w in other.wants] + [other.says(k) for k in other.keys]))]
    return [held for held in decisions if held not in ended]


# -- the scene ------------------------------------------------------------------------------

class _Thing(NamedTuple):
    node: Node
    name: str           # flat: "key_L" is "keyl"
    parts: frozenset    # what its name says


class _Scene:
    def __init__(self, nodes: Iterable[Node]):
        self.things, self.names, spare = [], {}, {}
        for node in nodes:
            leaf = node.path.rsplit("/", 1)[-1]
            parts = [p.lower() for p in re.sub(r"(?<=[a-z])(?=[A-Z])", "_", leaf).split("_") if p]
            thing = _Thing(node, "".join(parts), frozenset(_canon(p) for p in parts if p not in _LEFT_OUT))
            self.things.append(thing)
            self.names.setdefault(thing.name, []).append(thing)
            if len(parts) > 1 and parts[-1] in _LEFT_OUT:
                spare.setdefault("".join(parts[:-1]), []).append(thing)
            for kind, ending in (("light", "light"), ("camera", "cam")):
                if re.search(_TYPE[kind], node.type) and not thing.name.endswith(ending):
                    spare.setdefault(thing.name + ending, []).append(thing)
        for name, things in spare.items():
            self.names.setdefault(name, things if len(things) == 1 else [])
        self.parts = set().union(*(t.parts for t in self.things)) if self.things else set()
        self._kinds, self._kept = {}, {}

    def of(self, kind: str) -> list:
        if kind not in self._kinds:
            form = re.compile(_TYPE[kind])
            self._kinds[kind] = [t for t in self.things if form.search(t.node.type) or kind == "smoke" and form.search(t.name)]
        return self._kinds[kind]

    def kept(self, key, make):
        """Worked out once, however many nodes ask."""
        if key not in self._kept:
            self._kept[key] = make()
        return self._kept[key]

    def with_setting(self, keys) -> list:
        return self.kept(frozenset(keys), lambda: [t for t in self.things if any(_has(t.node, _names_for(k)) for k in keys)])

    def is_a(self, thing: _Thing, kind: str) -> bool:
        return bool(re.search(_TYPE[kind], thing.node.type) or kind == "smoke" and re.search(_TYPE[kind], thing.name))


_plain = lru_cache(maxsize=8192)(guard._plain)           # thousands of nodes share their parameter names


def _has(node: Node, names) -> str:
    return next((p for name in names for p in node.parms if _plain(p) == name), "")


def _names_for(key: str) -> tuple:
    return _PARMS.get(key) or next((names for k, _w, names, _h in guard._SETTINGS if k == key), (key,))


def _written(held: _Held, scene: _Scene) -> set:
    """The names of nodes that a decision writes out, suffix and all."""
    tokens = held.tokens
    return {name for size in (4, 3, 2, 1) for i in range(len(tokens) - size + 1)
            for name in ["".join(tokens[i:i + size]).replace("_", "")]           # "every camera" writes out no node called so
            if not (held.wide and name in _KIND)                                # "crowd plates" writes out no crowd cache
            and any(not held.valued or _has(t.node, _names_for(k)) for t in scene.names.get(name, ()) for k in held.keys)}


def _about(held: _Held, thing: _Thing, written: set, scene: _Scene) -> bool:
    """The decision is about this node, or about every node of its kind."""
    if any(thing in scene.names[name] for name in written):
        return True
    light = scene.is_a(thing, "light")
    named = held.kinds & {"dome", "sun"}
    if light and named and not any(scene.is_a(thing, kind) for kind in named):
        return False                            # the kind of light it names decides, whatever it guards
    if written:
        return False
    if held.roles:
        if not held.roles & thing.parts:
            return False
        if held.wide:
            return True
    if held.which - thing.parts and thing.node.path not in held.guarded:
        return False
    of_kind = any(scene.is_a(thing, kind) for kind in held.kinds)
    theirs = scene.kept(thing.node.type, lambda: set().union(*(t.parts for t in scene.things if t.node.type == thing.node.type)))
    others = (held.words & theirs) - set(_KIND) - thing.parts
    by_setting = not held.kinds and held.keys <= _HOME["camera"] | _HOME["render"]
    if held.wide:
        return not others and (of_kind or by_setting)
    if thing.node.path in held.guarded and len(held.guarded) == 1:
        return True
    if held.words & thing.parts:                # every part of the name said, and no other node's
        return thing.parts <= held.words and 1 == scene.kept(("named", id(held)), lambda: sum(t.parts <= held.words and bool(t.parts) for t in scene.things))
    if others or not (of_kind or by_setting):
        return False
    kin = [t for kind in held.kinds for t in scene.of(kind)] or scene.with_setting(held.keys)
    return kin == [thing]


def _meant(read: Line, scene: _Scene) -> "tuple | None":
    """``(things the order names, words only a decision can place)``, or None when one isn't clear."""
    things = []
    for name in read.named:
        if not scene.names[name]:
            return None
        if len(scene.names[name]) > 1:
            return None
        things += scene.names[name]
    for kind in sorted(set(read.kinds), key=list(_KINDS).index):
        if any(scene.is_a(t, kind) for t in things):
            continue                            # "the dome light": the second word only describes
        kin = scene.of(kind)
        if len(kin) != 1 and not (kin and (read.every or read.plural)):
            return None
        things += [t for t in kin if t not in things]
    loose = []
    for word in map(_canon, read.unknown):
        cand = [t for t in scene.things if word in t.parts]
        if len(cand) > 1 and not read.every:
            return None
        things += [t for t in cand if t not in things]
        loose.append(word)
    listed = read.every or read.plural or "and" in read.tokens
    if "both" in read.tokens and len(things) != 2:
        return None                             # which two?
    if len(things) > MANY or len(things) > 1 and not listed or not things and loose and not read.keys:
        return None
    return things, loose


# -- picking ------------------------------------------------------------------------------

def pick(line: str, rows: Iterable[dict], nodes: Iterable[Node]) -> List[Use]:
    """The standing decisions (newest first) whose value this order needs, at most two."""
    if not might(line):
        return []
    held = _still_standing([_Held(r) for r in rows])
    tokens = _tokens(line)
    spoken = set().union(*(h.names for h in held)) if held else set()
    listed = {n.rsplit("/", 1)[-1].lower() for h in held for n in h.guarded}

    # Before the scene is read: a word no decision has can only be a node's name, for a decision about every one.
    strange = [w for w in Line(tokens).unknown if _canon(w) not in spoken and w not in listed]
    if not held or len(strange) > (2 if any(h.wide for h in held) else 0):
        return []
    scene = _Scene(nodes)
    read = Line(tokens, scene.names)
    if read.unknown and any(_canon(w) not in spoken and not (read.makes and _canon(w) in scene.parts) for w in read.unknown):
        return []
    if read.making and read.makes in ("", "render"):
        return []                               # it makes something no decision here is about, or renders
    if read.makes:
        found = _for_new(read, held, scene)
    else:
        found = _for_work(read, held, scene)
    covered = [group for group in read.keys if any(group & keys for keys, _u in found)]
    if len(covered) != len(read.keys):
        return []                               # a setting that no decision here is about
    return _most(found)


class _Blank:
    """A node that only has a type and parameter names, for the guard to read a decision against."""

    def __init__(self, kind: str = "", node: Optional[Node] = None):
        names = node.parms if node else [_PLAIN[key] for key in _HOME.get(kind, ()) if key in _PLAIN]
        self._name, self._type = (node.path.rsplit("/", 1)[-1], node.type) if node else (kind, _BLANK.get(kind, kind))
        self._path, self._parms = node.path if node else "/stage/" + kind, [_BlankParm(self, n) for n in names]

    def name(self): return self._name
    def path(self): return self._path
    def type(self): return SimpleNamespace(name=lambda: self._type)
    def parms(self): return self._parms
    def parm(self, name): return next((p for p in self._parms if p.name() == name), None)
    def parmTuple(self, name): return None
    def inputs(self): return ()


class _BlankParm:
    def __init__(self, node, name): self._node, self._name = node, name
    def name(self): return self._name
    def node(self): return self._node
    def eval(self): return "" if self._name == "engine" else 0.0


_BLANK = {"dome": "domelight", "sun": "distantlight", "render": "karmarendersettings", "cache": "filecache"}
_LENGTH = re.compile(r"\d ?(?:(?:cm|mm|m|km|(?:centi|milli|kilo)?met(?:er|re)s?|ft|feet|foot|in|inch(?:es)?|yards?)\b|['\"’”])")


#: Words beside which no value is handed on: a comparison with another light, a decision that no longer holds.
_UNCLEAR = re.compile(r"\b(?:below|under|above|over|than|past|beyond) (?:the |our |its )?(?:key|fill|rim|back|kicker|sun|dome|sky|other|rest|ambient|practical|light|lamp|cam)\w*|"
                      r"\b(?:except|apart from|other than|besides|excluding|(?:the|all) others?)\b|\bno longer\b|\bratio\b|\bnot (?:locked|final|approved|decided)\b")
#: A dash before a number that isn't read as its sign: "exposure - 2" can be 2 or -2.
_SIGN_UNCLEAR = re.compile(r"(?<!\S)- \.?\d|[\u2013\u2014] ?\.?\d")


def _unclear(held: _Held, key: str) -> bool:
    return bool(_UNCLEAR.search(held.low) or key not in guard._NEVER_NEGATIVE and _SIGN_UNCLEAR.search(held.low))


def _value_on(held: _Held, node, key: str) -> Dict[str, Any]:
    """The value the decision gives for a setting of this node, as the guard reads it. It gives none
    for one that holds only for a shot, a time or a case, and none that needs a unit worked out."""
    if held.muddled or _BY_AMOUNT.search(held.low) or _unclear(held, key):
        return {}
    said = re.sub(r"\b(go(?:es)?) out\b", r"\1", _GONE.sub("", held.row.get("decision") or ""), flags=re.I)     # delivered, not turned down
    said = re.sub(r" after (?:the|our|this|that|today's) (?:review|dailies|call|meeting|notes?)\b", "", said, flags=re.I)     # when it was said
    found = guard.find([node], said)
    if found.today:                             # "no more than 4k": what the scene has now, not what was said
        return {}
    want = next(({k: t[k] for k in ("value", "low", "high") if k in t} for t in found.targets if t.get("parm") and _key_of(t["parm"]) == key), {})
    if not want and found.why == "subject" and len(set(_said_numbers(held.bare))) == 1:     # "title cards render at 4096 wide": the caller knows which node that is
        want = held.says(key)
    if key == "color temperature" and any(n < 100 for n in _numbers(want)):
        return {}
    if want:
        want = _of_guard(held, key, want)
    elif key in held.keys:
        said = _labelled(held.bare, key)         # "a 40mm lens at f/2.8"
        want = {"value": said} if said is not None and (said >= 0 or key not in guard._NEVER_NEGATIVE) and not _LIMIT.search(held.low) and not _GOES_ON.search(held.low) else {}
    return want if not _numbers(want) & held.out else {}


def _of_guard(held: _Held, key: str, want: Dict[str, Any]) -> Dict[str, Any]:
    """The value of the decision's own guard. The guard read the words with the scene in sight, so they aren't read a
    second time for another one: where they don't bear its value out, there is none."""
    return want if _certain(held, key, want) and not _unclear(held, key) else {}


_LIMIT = re.compile(r"\b(?:no|not|never|max\w*|min\w*|cap\w*|under|below|above|least|most|over|between|within|if|unless|until|when|frame|shot|take|only)\b|\bto \d")
_LABEL = {"focal length": r"\d ?mm\b|\blens\b|\bfocal\b|\bprime\b", "f-stop": r"\bf ?/? ?\d|\bfstop|\bf[- ]?stop|\baperture\b|\bt ?\d", "samples": r"\bsampl\w+|\bspp\b",
          "color temperature": r"\d ?k\b|\bkelvin\b|\btemp", "exposure": r"\bexposure\b|\bstop\b", "intensity": r"\bintensity\b|\bbrightness\b",
          "roughness": r"\brough|\bfinish\b|\bgloss", "metalness": r"\bmetal"}


def _certain(held: _Held, key: str, want: Dict[str, Any]) -> bool:
    """The value is a number that stands in the decision for this setting, and all of it."""
    if key in _CHOICES or not _numbers(want):
        return True
    low = held.bare
    if key == "focus distance" and _LENGTH.search(held.row.get("decision") or ""):
        return False
    if _GOES_ON.search(low):                    # "point six", "8 percent", "85" said as eighty five
        return False
    sizes = re.findall(r"\d+ ?(?:x|by) ?\d+", low)
    if key in ("width", "height"):
        return True
    if sizes and key == "samples":              # 16 x 16
        return False
    numbers = list(_SAID.finditer(re.sub(r"\d+ ?(?:x|by) ?\d+", lambda m: "#" * len(m.group()), low)))
    if key in ("start frame", "end frame") and len(numbers) == 2:
        return True
    if len({m.group() for m in numbers}) < 2:       # "1k samples" locks whatever is set today
        return bool(numbers) and _numbers(want) == {float(numbers[0].group())}
    said = _labelled(low, key)
    return said is not None and _numbers(want) == {said}


def _labelled(low: str, key: str) -> "float | None":
    """The number that stands with a setting's own word or unit, in a decision that gives several.
    Each number goes with the words up to the next "at", "and" or comma."""
    if re.search(r"\d ?(?:x|by) ?\d", low) or key not in _LABEL:
        return None
    numbers = list(_SAID.finditer(low))
    if len(numbers) < 2:
        return None
    parts, start = [], 0
    for at, number in enumerate(numbers[1:]):
        cuts = [c.start() for c in re.finditer(r"[,;] | (?:at|and|with|but|on|then) ", low[:number.start() + 1])
                if c.start() >= numbers[at].end() - 1]
        if not cuts:
            return None
        parts.append(low[start:cuts[0]])
        start = cuts[0]
    parts.append(low[start:])
    mine = [n for part, n in zip(parts, numbers) if re.search(_LABEL[key], part)]
    return float(mine[0].group()) if len(mine) == 1 else None


def _for_new(read: Line, decisions: List[_Held], scene: _Scene) -> list:
    """``[(settings, (rank, use))]`` for a thing that the order makes."""
    kind = read.makes
    if kind not in _HOME:
        return []
    said = {_canon(w) for w in read.unknown}
    out, shut = [], set()                       # settings that a newer decision speaks of in a way that isn't read here
    for age, held in enumerate(decisions):
        if not held.kinds and not held.keys and _NUMBER.search(held.bare):
            shut |= _HOME[kind]                 # "the whole show on anamorphic 40s": of what?
        if not held.wide and held.valueish and not held.which and not _written(held, scene) and not (held.words & scene.parts) - set(_KIND) - said \
                and (not held.kinds or kind in held.kinds):
            shut |= held.keys & _HOME[kind]     # "the f/8 rule is gone"
        if not held.wide or held.roles or held.which or _written(held, scene) or (held.words & scene.parts) - set(_KIND) - said:
            continue
        if held.kinds and not (kind in held.kinds or kind in ("dome", "sun") and "light" in held.kinds):
            continue
        if not held.keys & _HOME[kind] and not held.sharp and held.valueish:
            shut |= _HOME[kind]                 # "lights are free to be set per shot"
        for key in sorted(held.keys & _HOME[kind]):
            if read.keys and not any(key in group for group in read.keys):
                continue
            want = {} if key in shut else _value_on(held, _Blank(kind), key)
            if not want:
                shut.add(key)
            else:
                parm = next((p for p in (_has(t.node, _names_for(key)) for t in scene.of(kind)[:1]) if p), _PLAIN.get(key, key))
                out.append(({key}, ((held.row.get("scope") == "project", age), Use(held.row, None, parm, want, kind))))
    return out


def _for_work(read: Line, decisions: List[_Held], scene: _Scene) -> list:
    """``[(settings, (rank, use))]`` for work on things that are there."""
    meant = _meant(read, scene)
    if meant is None:
        return []
    things, loose = meant
    asked = set().union(*read.keys)
    out, shut = [], {}
    for age, held in enumerate(decisions):
        for thing in things or scene.things:
            for key in _puts_out(held, thing, scene):
                shut.setdefault((thing.node.path, key), age)
        if any(word not in held.names for word in loose):
            continue
        written = _written(held, scene)
        on = [t for t in things if _about(held, t, written, scene)]
        if not things:                          # nothing named: the one node it can be
            among = scene.with_setting(asked & held.keys) if asked else scene.things if loose else []
            on = list(islice((t for t in among if _about(held, t, written, scene)), 2))
            on = on if len(on) == 1 else []
        rank = (held.row.get("scope") == "project", age)
        several = len(set(_said_numbers(held.bare))) > 1
        for thing in on:
            if held.valued and not _is_its_number(held, thing, scene) or several and any(word not in scene.parts for word in loose):
                continue                        # "the glass IOR", in a decision that also gives a roughness
            if len(things) > 1 and (read.every or read.plural) and not held.wide and not any(thing in scene.names[n] for n in written):
                continue
            if not held.valued:                 # a decision in words: the thing and the aspect it speaks about
                if asked & held.keys:
                    out.append((asked & held.keys, (rank, Use(held.row, None, "", {}, ""))))
                continue
            if not (read.points or read.prepares):
                continue
            for key in sorted(held.keys & asked if asked else held.keys):
                if min(shut.get((thing.node.path, key), age), shut.get((thing.node.path, "*"), age)) < age:
                    continue
                parm = _has(thing.node, _names_for(key))
                if not parm:
                    continue
                mine = [w for node, p, w in held.wants if node == thing.node.path and guard._plain(p) == guard._plain(parm)]
                want = _of_guard(held, key, mine[0]) if mine else _value_on(held, thing.node.ident or _Blank(node=thing.node), key)
                if want:
                    out.append(({key}, (rank, Use(held.row, thing.node.path, parm, want, ""))))
    values: Dict[tuple, list] = {}
    for _keys, ((show, age), use) in out:       # the show's value came later than this scene's: which one holds?
        values.setdefault((use.node, use.parm), []).append((age, show, use.want))
    unclear = {slot for slot, said in values.items() if slot[1] and min(said, key=lambda v: v[0])[1]
               and any(not show and want != min(said, key=lambda v: v[0])[2] for _age, show, want in said)}
    out = [(keys, (rank, use)) for keys, (rank, use) in out if (use.node, use.parm) not in unclear]
    return out if things or len({use.node for _k, (_r, use) in out}) < 2 else []


def _puts_out(held: _Held, thing: _Thing, scene: _Scene) -> Iterable[str]:
    """The settings of this node that the decision may have changed since an older one. It is taken to
    have done so unless it gives a value here that is read, or is plainly about something else: its
    subject is another node by name or another kind of thing, or it names another setting. "The main
    light at 2.5" can be the key, and so can "the daylight is approved at 3.5" be the sun."""
    if held.over and not scene.kept(("named", id(held)), lambda: [t for t in scene.things if _names(held, t, held.words, scene)]):
        return _ANY                             # "that approval is superseded" doesn't say which
    if not (_names(held, thing, held.words, scene) or thing in _written_out(held, scene)):
        if any(thing.parts < t.parts and _names(held, t, held.words, scene) for t in scene.things):
            return ()                           # "key_L" is not "key"
        kinds = held.main_kinds - {"light"} if held.main_kinds & {"dome", "sun"} else held.main_kinds     # "dome light" is one kind
        if held.sharp and not held.sharp & _HOME["render"]:
            kinds = kinds - {"render"}          # "that's final"
        near = bool(thing.parts & held.words)   # "the neon" for neonKey, whatever else is in the line
        if not near and (kinds and not any(scene.is_a(thing, kind) for kind in kinds) or not held.valueish and not kinds):
            return ()
        others = scene.kept(("others", id(held)), lambda: [
            t for t in scene.things if _names(held, t, held.main_words, scene, exact=True) or t in _written_out(held, scene)])
        if others and not near:
            return ()
        if not near and not held.valueish and not held.sharp:
            return ()
    elif thing not in _written_out(held, scene) and any(thing.parts < t.parts and _names(held, t, held.words, scene) for t in scene.things):
        return ()
    keys = held.sharp | (_BRIGHT if held.sharp & _BRIGHT else set())
    if keys and keys <= _BRIGHT | {"f-stop"} and not any(scene.is_a(thing, kind) for kind in ("light", "dome", "sun", "camera")):
        keys = set()                            # "the cache stops at 1175"
    if not _about(held, thing, _written(held, scene), scene):
        return keys or _ANY
    node = thing.node.ident or _Blank(node=thing.node)
    read = {key for key in held.keys if _value_on(held, node, key)} if _is_its_number(held, thing, scene) else set()
    if read & _BRIGHT:                          # "exposure 3" leaves the intensity as it was
        read |= _BRIGHT - held.keys
    return (keys or set(_ANY)) - read


def _names(held: _Held, thing: _Thing, words: set, scene: _Scene, exact: bool = False) -> bool:
    """These words name the node. "The hero light" doesn't name heroCam."""
    parts = {p.rstrip("s") for p in re.sub(r"(?<=[a-z])(?=[A-Z])", "_", thing.node.path.rsplit("/", 1)[-1]).lower().split("_")
             if p and p not in _LEFT_OUT} if exact else thing.parts
    return bool(parts) and parts <= words and _fits(held, thing, scene)


def _named_at(held: _Held, scene: _Scene) -> Dict[str, set]:
    """Where a decision names which nodes, by path. The words of "key_light" don't name a light "key" as well."""
    found, taken, tokens = {}, set(), held.tokens
    for size in (4, 3, 2, 1):
        for i in range(len(tokens) - size + 1):
            name, at = "".join(tokens[i:i + size]).replace("_", ""), set(range(i, i + size))
            if name in _KIND or at & taken:
                continue
            for t in scene.names.get(name, ()):
                if t.name == name:
                    found.setdefault(t.node.path, set()).update(at)
                    taken |= at
    said = {i: {_canon(w) for w in [t, *t.split("_")]} & held.words for i, t in enumerate(tokens) if i not in taken}
    words = set().union(*said.values())
    for t in scene.things:
        if t.parts & words and _names(held, t, words, scene, exact=True):
            found.setdefault(t.node.path, set()).update(i for i, w in said.items() if w & t.parts)
    return found


def _is_its_number(held: _Held, thing: _Thing, scene: _Scene) -> bool:
    """A decision that names several nodes gives this one a number only as one plain list, "the key, fill and rim stay
    at 3", with every other word known, or where its guard holds this one alone. "The key, not the fill, stays at 3" is
    no list."""
    named = scene.kept(("named at", id(held)), lambda: _named_at(held, scene))
    others = set(named) - {thing.node.path}
    if named and _ALL_OF_THEM.search(held.low):
        return False                                    # "all lights but the key", "every light at 2 and the dome at 0"
    if len(set(_said_numbers(held.bare))) > 1:
        if held.wide and "light" in held.kinds and held.kinds & {"dome", "sun"}:
            return False
        return not others and scene.kept(("alone", id(held)), lambda: 2 > len(      # "key 3, fill 2"; "the key light", with a light "key" too
            {t.node.path for t in scene.things if _names(held, t, held.words, scene, exact=True)}))
    if not others:
        return True
    if held.guarded & set(named) == {thing.node.path} and not _LOOSE.search(held.low) and not _ELSE.search(held.low):
        return min(named[thing.node.path]) < next((i for i, t in enumerate(held.tokens) if t[0].isdigit()), 0)
    at = set().union(*named.values())
    if set(held.tokens[max(at):]) & _HOLDING and not any(t[0].isdigit() for t in held.tokens[max(at):]):
        return False                                    # "exposure 3 on the key, the fill stays"
    around = {t for i, t in enumerate(held.tokens) if i not in at and not re.match(r"[\d.]+(?:mm|k|ev)?$", t)}
    return thing.node.path in named and set(held.tokens[min(at):max(at)]) <= _LISTED | {held.tokens[i] for i in at} \
        and around <= _LISTED | _AROUND and ("off" not in around or "signed off" in held.low)


_ALL_OF_THEM = re.compile(r"\b(?:all|every|each|any)(?: (?:the|our|of|other))* (?:lights?|lamps?|cam(?:era)?s?)\b")
_LISTED = _words("and the our light lights lamp lamps , + &")
_HOLDING = _words("is are be stay stays remain hold keep set")
#: The other words of a decision that gives one number to a list of nodes.
_AROUND = _words("""exposure intensity brightness level color temperature temp kelvin k ev stop stops lens lenses focal length mm f fstop aperture / = : . ! -
    is are be stay stays remain hold keep lock locked set approved signed off final agreed decided decision remember note please ok so thanks
    now both each all get at to on for a of camera cameras cam cams client director we""")
#: Beside several nodes: one of them is told something else than the number.
_ELSE = re.compile(r"(?<!signed )(?<!sign )\boff\b|\bas (?:is|it is)\b|\b(?:un(?:changed|touched)|leave\w*|left|follow\w*|later|remove\w*|kill\w*|skip\w*|hidden|hide|alone|retired|muted?|disabled?)\b")


def _fits(held: _Held, thing: _Thing, scene: _Scene) -> bool:
    kinds = held.subject_kinds - {"light"} if held.subject_kinds & {"dome", "sun"} else held.subject_kinds
    return not kinds - {"render"} or any(scene.is_a(thing, kind) for kind in kinds)


def _written_out(held: _Held, scene: _Scene) -> list:
    """The nodes whose whole name stands in the decision, a kind's own word apart."""
    return scene.kept(("written", id(held)), lambda: [
        t for size in (4, 3, 2, 1) for i in range(len(held.tokens) - size + 1)
        for name in ["".join(held.tokens[i:i + size]).replace("_", "")] if name not in _KIND for t in scene.names.get(name, ())
        if t.name == name or _fits(held, t, scene)                              # "the hero light" isn't heroCam
        and not any(k in _KIND and not scene.is_a(t, _KIND[k]) for k in held.tokens[i + size:i + size + 1])])


def _most(found: list) -> List[Use]:
    """One use per setting of a node: the one for this scene beats the show's, else the newest."""
    best: Dict[tuple, tuple] = {}
    for _keys, (rank, use) in found:
        slot = (use.node, use.new, guard._plain(use.parm) if use.parm else use.row["id"])
        if slot not in best or rank < best[slot][0]:
            best[slot] = (rank, use)
    if len({use.node for _rank, use in best.values()}) > 1 and len({use.row["id"] for _rank, use in best.values()}) > MOST:
        return []                               # not some of the lights that were asked for
    picked, rows = [], []
    for _rank, use in sorted(best.values(), key=lambda v: v[0]):
        if use.row["id"] not in rows:
            if len(rows) == MOST:
                continue
            rows.append(use.row["id"])
        picked.append(use)
    return picked


def for_made(kind: str, rows: Iterable[dict], nodes: Iterable[Node]) -> List[Use]:
    """What the show has decided for every new ``kind``: "camera" or "render"."""
    return _most(_for_new(Line(["new", kind]), _still_standing([_Held(r) for r in rows]), _Scene(nodes)))


# -- what the model is told -----------------------------------------------------------------

def shown(parm: str) -> str:
    """The name the tools take: a light's "exposure", not its USD encoding."""
    hit = re.fullmatch(r"xn__(?:inputs|karma)?(\w+?)_[a-z0-9]{2,4}", parm)
    return hit.group(1) if hit else parm


def value(want: Dict[str, Any]) -> str:
    text = lambda v: "%g" % v if isinstance(v, (int, float)) else str(v)  # noqa: E731
    if "value" in want:
        return text(want["value"])
    return " and ".join("%s %s" % (word, text(want[k])) for k, word in (("low", "at least"), ("high", "at most")) if k in want)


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


def facts(uses: List[Use]) -> str:
    """"use these values for this order: /stage/key exposure = 5.5 ("...")"."""
    by_row: Dict[str, list] = {}
    for u in uses:
        by_row.setdefault(u.row["id"], []).append(u)
    out = []
    for those in by_row.values():
        where: Dict[str, list] = {}
        for u in those:
            if u.parm and u.want:
                where.setdefault(u.node or ("new %s" % u.new if u.new else ""), []).append("%s = %s" % (shown(u.parm), value(u.want)))
        parts = ["%s %s" % (w if not w.startswith("new ") else w + ":", ", ".join(dict.fromkeys(v))) if w else ", ".join(v) for w, v in where.items()]
        said = "\u201c%s\u201d" % " ".join((those[0].row.get("decision") or "").split())[:240]
        out.append("%s (%s)" % ("; ".join(parts), said) if parts else said)
    return "use these values for this order: " + "; ".join(out) if out else ""
