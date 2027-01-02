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


# -- the words ------------------------------------------------------------------------------

_PEOPLE = r"(?:the |our |my )?(?:clients?|directors?|cd|sup|supe|supervisors?|vfx sup\w*|cg sup\w*|dp|dop|lead|team|show|studio|producers?|production|agency|brand)"
_WHO = r"(?:%s|everyone|everybody|(?:we|they|you)(?: all| both)?|i|he|she|(?:the )?\w+ and i)" % _PEOPLE
_DONE = r"(?:agreed(?: up)?(?: on)?|decided(?: on| upon)?|settled(?: on)?|approved|signed(?: it)? off(?: on)?|locked(?: in| down)?|okayed|ok'd|picked|chose|confirmed)"
_LIKED = r"(?:%s|liked|wanted|asked for|loved)" % _DONE
_WHEN = (r"(?: (?:already|originally|last (?:week|night|time|friday|monday|tuesday|wednesday|thursday)|yesterday|today|this (?:morning|week|afternoon)|earlier(?: today| this week)?|"
         r"on (?:monday|tuesday|wednesday|thursday|friday)|(?:in|at|during) (?:the )?(?:last |yesterdays )?(?:dailies|review|meeting|session)))?")
_ADVERB = r"(?:(?:have|had|has|all|both|already|originally|finally) )*"
#: What was decided can stand for a thing, a setting or a value.
_HEAD = r"(?:«[ns]\d*»|one|ones|number|value|values|look|looks|amount|setting|settings|stuff|things?)"
_POINT = re.compile(
    r"\b(?:(?:what(?:ever)?|where(?:ver)?|how|the way|as|like) (?:(?:%(who)s %(adv)s%(liked)s)|(?:it |they |that )?(?:was |were |is |had been |has been |got )?(?:already |originally )?%(done)s)"
    r"|(?:the )?(?:«[ns]\d*» )*%(head)s (?:that |which )?%(who)s %(adv)s%(liked)s"
    r"|(?:where|what) the decision (?:was|is|said|says)|(?:to|per|with|match) (?:the|our|that|its|%(people)ss?) decision(?: (?:we|they) made)?)(?: (?:it|them)(?! (?:back|again|to|up)\b))?%(when)s(?![\w'])" % {
        "who": _WHO, "adv": _ADVERB, "liked": _LIKED, "done": _DONE, "head": _HEAD, "people": _PEOPLE, "when": _WHEN})
#: "The team signed off on key2's exposure", before "set it back to that".
_SAID = re.compile(r"^(?:%s) %s%s (?:the |our |my )?(?:«[ns]\d*» ?)+$" % (_WHO, _ADVERB, _DONE))
#: "The client's approved exposure", "the agreed-on level".
_ADJECTIVE = re.compile(r"\b(?:%s )?(?:previously |originally )?(?:approved|agreed(?: upon| on)?|decided(?: on)?|signed off|locked(?: in| down)?|settled|okayed|confirmed)\b" % _PEOPLE)

_CLASSES: Mapping[str, frozenset] = {c: frozenset(words.split()) for c, words in {
    "d": "a an the my our its it's this these those on at of for in across from whole entire",
    "t": "it them that",
    "o": "to",
    "v": "restore reinstate",
    "r": "reset revert return",
    "w": "set put bring",
    "u": "use apply",
    "g": "get make fix match",
    "e": "go move take give turn change switch",
    "q": "undo",
    "b": "back again",
    "f": "restoring restored resetting reverting returning fixing",
    "m": "need needs should must wants want",
    "h": "has have be",
    "k": "light lights lamp lamps lighting rig scene shot",
    "l": "look looks settings setting stuff everything all things thing value values level levels ones one number amount",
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
    low = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", low)
    low = re.sub(r"(?<![\w'])u(?![\w'])", "you", low)
    low = re.sub(r"([,;:])(?=\s|$)", r" \1", low)
    return re.sub(r"(?<=\w)'s\b(?<!let's)(?<!it's)", "", re.sub(r"(?<=s)'(?=\s)", "", low))


def maybe(line: str) -> bool:
    """Worth reading the saved decisions for."""
    low = _fold(line)
    return 0 < len(low) <= LONGEST and bool(_MAYBE.search(low) and _GOES.search(low))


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
            put(re.escape(said) + r"(?: ?lights?| ?lamps?)?", dict.fromkeys(by_name[said]))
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


def _settings(text: str) -> "tuple[str, set]":
    keys: set = set()
    for pattern, those in U._SETTING:
        if those in _NOT_ONE or those == frozenset(("color", "roughness")):
            continue

        def swap(hit, those=those):
            if hit.group() in ("file", "map", "size", "metal", "finish", "res"):
                return hit.group()
            keys.update(those)
            return "«s»"
        text = pattern.sub(swap, text)
    return text, keys


def _clauses(text: str) -> list:
    return [c.strip() for c in re.split(r"\s*(?:[,;:!]+|\.(?=\s|$)|\s[-\u2013\u2014]+\s|\band\b|&|\+|\bso\b|\bthen\b)\s*", text) if c and c.strip()]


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
_REMARK = re.compile(r"(?:y*[dknstlpaPh]*i*x[dknstlpaoPix]*|S)y*")
_BESIDE = re.compile(r"[dknslpPya]*")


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
        elif token == "«s»":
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


def hear(line: str, things: Sequence[Mapping[str, Any]]) -> "Heard | None":
    """``things``: ``{"name", "path"}`` of every light and camera, and of every node that something was
    decided about. None: this isn't such an order, or not every word of it is understood."""
    if not maybe(line) or "\n" in (line or "").strip():
        return None
    text = _fold(line)
    asks = text.rstrip().endswith("?") and not _POLITE.search(text)
    if "?" in text.rstrip(" ?!."):
        return None
    text = _POLITE.sub(" please ", text.rstrip(" ?!."))
    text, marks, missing = _named(text, things)
    text, keys = _settings(text)
    if re.search(r"\d", re.sub(r"«n\d+»", "", text)):
        return None
    listed = _listed(text)
    if listed:
        text = re.sub(r"(«n\d+»(?: «s»)?) ?(?:, and|,|and|&|\+) ?(?:the |my |our )?(?=«n)", r"\1 ", text)
    points, orders, kinds = 0, 0, set()
    joined = re.sub(_POINT, lambda hit: " «P» " if re.match(r"(?:what|where|how|the way|as|like|to|per|with|match)\b", hit.group()) else " «p» ", text)
    # The names and settings inside a pointing phrase still count, so they are read from the line before that.
    for clause in _clauses(joined):
        told = clause
        if _SAID.match(told):
            points, told = points + 1, "«S»"
        else:
            told = _adjectives(told)
        shape = _shape(" ".join(told.split()))
        if shape is None:
            return None
        points += len(re.findall("[pPa]", shape))
        if re.search(r"\bfrom (?:the )?«[pPa]»", told) and "x" not in shape:
            return None                                 # "back from the approved level" goes the other way
        if re.fullmatch("y*", shape):
            continue
        if "i" not in shape and "x" not in shape.replace("q", "", 1) and _ORDER.fullmatch(shape) or shape.startswith("q") and _ORDER.fullmatch(shape):
            orders += bool(re.search("[bvrwugmfoPe]", shape))
            if asks and not re.match(r"y*[vrwugq]", shape):
                return None                             # "key back to approved?" asks how things are
        elif not _REMARK.fullmatch(shape) and not _BESIDE.fullmatch(shape):
            return None
    if not points or not orders:
        return None
    for word in re.findall(r"[a-z]+", re.sub(r"«\w+»", " ", joined)):
        if word in _KIND_WORDS:
            kinds.add("camera")
        elif word in _LIGHTS and word != "rig":
            kinds.add("light")
    nodes = tuple(dict.fromkeys(marks[int(i)] for i in re.findall(r"«n(\d+)»", text)))
    if len(nodes) > 1 and not listed:
        return None                                     # "the fill to the key's approved level"
    return Heard(() if missing else nodes, frozenset(keys), frozenset(kinds) if not nodes else frozenset(), missing)


def _listed(text: str) -> bool:
    """Several names stand side by side: "the key and the fill"."""
    names = r"«n\d+»(?: «s»)?"
    return len(re.findall(r"«n\d+»", text)) == sum(len(re.findall(r"«n\d+»", hit)) for hit in re.findall(
        r"%s(?:(?: ,(?: and)?| and| &| \+) (?:the |my |our )?%s)+" % (names, names), text)[:1])
