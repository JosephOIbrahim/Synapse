"""Values out of a sentence, each with the place it was read from.

``Text`` keeps the sentence and marks what has been understood. What is left
over decides whether SYNAPSE may act at once or has to ask first.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable

from synapse.scene_recipes import names
from synapse.scene_recipes.values import COLORS

SIZES = {"720p": (1280, 720), "1080p": (1920, 1080), "1440p": (2560, 1440), "2160p": (3840, 2160),
         "4k": (3840, 2160), "uhd": (3840, 2160), "full hd": (1920, 1080), "fhd": (1920, 1080),
         "hd": (1920, 1080), "qhd": (2560, 1440)}
NUMBER_WORDS = {"dozen": 12, "ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
                "hundred": 100, "thousand": 1000}
NUMBER = r"(?:\d+(?:\.\d+)?|\.\d+)"
_NUM = r"(?<![\w./-])(%s)(?![\w]|\.\d)" % NUMBER

#: A number that labels (take 3, seed 7) or measures (2 metres, 45 degrees) is no count.
NOT_A_COUNT = r"(?<!take )(?<!seed )(?<!frame )(?<!shot )(?<!scene )(?<!spacing )"
NOT_AN_AMOUNT = r"(?! ?(?:cm|met(?:er|re)s?|feet|ft|units?|degrees?)\b)"

#: Words that carry no instruction of their own.
FILLER = frozenset("""
    a about across actually add aim all alright also am an and another any apply around as assign at back be bit
    bring build but by call called can cheers could create d did do done dont drop easy em ever everything
    exactly fine first for from get give go going gonna good got great guys have here hey hi hiya hit how i
    id ill im in is it its ive just kind kindly know lets like look looking looks ll lot m make making
    may maybe me might mind more much my n name named need needs new nice normal now of off ok okay on one
    onto or our out over own perfect please plz pls place point pop possible put quick quickly re read ready
    really right s same see set setup should simple so some something somewhere sort spin standard stick sure
    t tell thanks thank that the their them there these they thing this tho those though throw thru through
    thx to today too try up us usual ve w want wanna wants was way we well what whats will with within work
    would x yeah yep yes you your
    points pointing block blocking prepare still waiting plus neutral pull pulls loving happy dropping afternoon morning day
    quickly empty default into times anywhere havent hasnt yet prep take load must wide angle third help version
    small crowd army pile piece pieces whole works love guess think wondering sec second minute moment chance
    fancy basically kinda sorta literally instead heres ttheres also shall should
    """.split())


#: Written several ways, meant one way.
_SHORT = tuple((re.compile(a, re.I), b) for a, b in (
    (r"(?<!\w)w/(?=\s)", "with"), (r"(?<!\w)w/o(?=\s)", "without"), (r"\bmtls?\b(?![/.])", "material"),
    (r"\b(?:back|edge|hair|rim)[ -]?light(s?)\b", r"rim light\1"), (r"\b(table|desk|counter)[ -]?top\b", r"\1"),
    (r"(?<=\s)/(?=stage\b(?!/))", ""), (r"\bcolour", "color"), (r"\bgrey\b", "gray"), (r"<-", " from ")))


def norm(text: str) -> str:
    """Same length rules everywhere: straight quotes, plain dashes, lower case."""
    text = unicodedata.normalize("NFC", text or "")
    for old, new in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'),
                     ("\u2013", "-"), ("\u2014", " - "), ("\u2192", "->"), ("\u00d7", "x"), ("\u00a0", " ")):
        text = text.replace(old, new)
    for short, full in _SHORT:
        text = short.sub(full, text)
    return " ".join(text.split())


class Text:
    """A sentence, and which of its letters have been understood."""

    def __init__(self, text: str):
        self.said = norm(text)
        self.low = self.said.lower()
        self._free = [True] * len(self.low)
        self.odd = ""                    # a value no setup takes as typed
        self.asked = self.low            # the sentences that ask for something, once known

    def free(self, start: int, end: int) -> bool:
        return all(self._free[start:end])

    def mark(self, start: int, end: int) -> None:
        self._free[start:end] = [False] * (end - start)

    def search(self, pattern: str):
        """The first place nothing else has been read from."""
        for found in re.finditer(pattern, self.low):
            if self.free(*found.span()):
                return found
        return None

    def take(self, pattern: str):
        found = self.search(pattern)
        if found:
            self.mark(*found.span())
        return found

    def take_all(self, pattern: str) -> list:
        found = [m for m in re.finditer(pattern, self.low) if self.free(*m.span())]
        for one in found:
            self.mark(*one.span())
        return found

    @property
    def rest(self) -> str:
        return "".join(c if ok else " " for c, ok in zip(self.low, self._free))

    def left(self, also: Iterable[str] = ()) -> tuple[str, ...]:
        """Words with a meaning that nothing has used."""
        skip = FILLER | set(also)
        return tuple(w for w in re.findall(r"[a-z0-9_./#%-]*[a-z0-9_]", self.rest.replace("'", ""))
                     if w.strip("./-#") and w.strip("./-") not in skip)


# -- values --------------------------------------------------------------------

def focal(text: Text):
    found = text.take(r"(?<![\w.-])(%s)\s*-?\s*(?:mm|mil|mils|millimet(?:er|re)s?)\b(?: (?:lens|focal(?: length)?))?" % NUMBER)
    found = found or text.take(r"\bfocal(?: length)?(?: of| at| is| to|:|=)? ?" + _NUM)
    found = found or text.take(_NUM + r"(?= lens\b)") or text.take(r"\blens(?: of| at| is|:)? ?" + _NUM)
    return float(found.group(1)) if found else None


def size(text: Text):
    found = text.take(r"(?<![\w.])(\d{2,5})\s*(?:x|by|\*)\s*(\d{2,5})(?!\w)")
    if found:
        return int(found.group(1)), int(found.group(2))
    found = text.take(r"(?<![\w.])(\d{3,5}) (?:wide|across)(?: (?:and|by|x))?,? (\d{3,5})(?: (?:high|tall))?\b")
    if found:
        return int(found.group(1)), int(found.group(2))
    found = text.take(r"\bsquare,? (?:at |of )?(\d{3,5})\b|\b(\d{3,5}) square\b")
    if found:
        return (int(found.group(1) or found.group(2)),) * 2
    found = text.take(r"(?<!\w)(%s)(?!\w)" % "|".join(sorted(SIZES, key=len, reverse=True)))
    return SIZES[found.group(1)] if found else None


def engine(text: Text):
    off = text.take(r"\b(?:off|not|no|without|instead of|has no|have no)\b (?:the |a |any )?(?:gpu|xpu|graphics cards?)\b")
    if off:
        text.take_all(r"\b(?:karma )?(?:cpu)\b")
        return "cpu"
    if text.take(r"\b(?:use|using|on) (?:the |my )?(?:graphics )?card\b"):
        return "xpu"
    found = text.take(r"\b(?:karma )?(xpu|cpu|gpu)\b")
    return None if not found else "cpu" if found.group(1) == "cpu" else "xpu"


def rgb(text: Text):
    sep = r"(?:\s*[,/]\s*|\s+)"
    found = text.take(r"(?:\brgb\s*)?[\[(]?(?<![\w.])(%s)%s(%s)%s(%s)(?!\w|\.\d)[\])]?" % (NUMBER, sep, NUMBER, sep, NUMBER))
    if not found:
        return None
    three = tuple(float(v) for v in found.groups())
    if not all(0 <= v <= 1 for v in three):
        text.odd = found.group()                    # 0 to 255 is another scale, and the shade would be a guess
    return three if all(0 <= v <= 1 for v in three) else None


#: What stands before a word that says how something looks today, and what makes it a wish.
NOW = re.compile(r"\b(?:is|are|was|were|looks?|reads?|seems?|feels?|came out|comes out|turned|went|got|still|currently|stays?)(?: (?:so|way|too|very|really|kinda|all|a bit|just|still|already|currently|quite|pretty|super|like|in))* (?:cheap )?$|\b(?:its|(?:it|he|she|that|this|\w+)'s) (?:(?:so|way|too|very|really|all|still|already|just) )*$")
WISHES = re.compile(r"\b(?:should|must|needs? to|has to|have to|want|wants|wanted|make|supposed|let's|lets|gotta|could|can|would|please|pls|if|until|once|'d|like (?:it|the|to))\b")


def is_now(low: str, at: int) -> bool:
    """The word at ``at`` says how it looks: "it is red". Not "it should be red" or "I want it to be red"."""
    now = NOW.search(low[:at])
    if not now:
        return False
    clause = re.split(r"[,;:.!?]| but | and (?:i|it|the|we) | so ", low[:now.start()] + " ")[-1]
    return not WISHES.search(clause)


def color(text: Text):
    """A color word on its own. "dark red" is left for a question, since the shade is a guess."""
    names_ = "|".join(COLORS)
    found = text.search(r"(?<!\bdefault )(?<!\bstill )(?<!\bboring )(?<!\bplain default )\b(%s)\b" % names_) or text.search(r"\b(%s)\b" % names_)
    if not found:
        return None
    text.mark(*found.span())
    if is_now(text.low, found.start()):             # "it's gray, make it red"
        for other in re.finditer(r"\b(%s)\b" % names_, text.low):
            if text.free(*other.span()) and not is_now(text.low, other.start()):
                text.mark(*other.span())
                return other.group(1)
    return found.group(1)


def share(text: Text, stem: str):
    """"rough 0.7", "roughness of .3", "0.2 roughness", "fairly rough, 0.7"."""
    found = text.take(r"\b%s\w*\b(?:[ ,:=]|\bis\b|\bof\b|\bat\b|\bto\b|\baround\b|\babout\b)*%s" % (stem, _NUM))
    found = found or text.take(r"(?<![\w./])(%s)%% (?:on (?:the )?)?%s\w*\b" % (NUMBER, stem))
    percent = found and (found.group().find("%") >= 0 or text.take(r"(?<=%s) ?%%" % re.escape(found.group(1)[-1])))
    found = found or text.take(_NUM + r" (?:on (?:the )?)?%s\w*\b" % stem)
    if not found:
        return None
    amount = float(found.group(1)) / (100 if percent else 1)
    if amount > 1:
        text.odd = found.group()
        return None
    return amount


def count(text: Text):
    some = text.take(r"\b(?:a )?(?:few|couple(?: of)?|several) (?:%s)s?\b(?: of)?" % "|".join(NUMBER_WORDS))
    if some:
        text.odd = some.group()
        return None
    many = text.take(r"(?<![\w./-])(\d+) (dozen|hundred|thousand)\b(?: copies(?: of)?| of)?")
    if many:
        return int(many.group(1)) * NUMBER_WORDS[many.group(2)]
    found = text.take(NOT_A_COUNT + r"(?<![\w./-])(\d{1,3}(?:,\d{3})+|\d+)(?![\w./]|,\d)" + NOT_AN_AMOUNT + r"(?: copies(?: of)?| of)?")
    if found:
        return int(found.group(1).replace(",", ""))
    found = text.take(r"\b(?:a |one )?(%s)\b(?: copies(?: of)?| of)?" % "|".join(NUMBER_WORDS))
    return NUMBER_WORDS[found.group(1)] if found else None


#: Who or what the work is for. A name given to one of these is not a name for the camera, and
#: a client's name must not end up in the scene.
_JOB = (r"(?:client|customer|brand|agency|company|studio|production|producer|director|supervisor|team|artist|friend|boss|"
        r"job|gig|project|show|film|movie|feature|series|episode|spot|ad|advert|commercial|campaign|promo|trailer|teaser|"
        r"pitch|product|sequence|account)s?")
#: What a setup makes, in the words used for it.
_MADE = r"(?:cam|camera|view|shot|angle|lens|mat|mtl|material|shader|look|finish|glaze|paint|hda|otl|asset|tool)"
_JOB_CALLED = re.compile(r"\b%s(?:'s)?(?: (?!%s\b)[\w']+){0,3} ?$" % (_JOB, _MADE))
_IS_CALLED = re.compile(r"\b(?!(?:it|this|that|which|one|name)\b|%s\b)\w+(?: is| was| are|'s) $" % _MADE)   # "the drink is called"
_FOR_THEM = re.compile(r"\b(?:for|at|from|by|with)\b(?:(?!\b%s\b)[^.;,:!?])* $" % _MADE)
_JOB_NEXT = re.compile(r"(?:'s)? %s\b(?! ?(?:light|cam))" % _JOB)
_JOB_WORD = re.compile(_JOB)


def new_name(text: Text):
    """"called cam_a", "name it cam_a", "name: cam_a". Keeps the capitals that were typed.
    "The client is called Acme" names no camera."""
    for found in re.finditer(r"\b(?:name(?:d)?|call(?:ed)?)\b( (?:it|this|that|the \w+|one|should be|is|to))?\s*[:=]?\s*"
                             r"['\"]?([a-z_][a-z0-9_]*)\b['\"]?(?![/.-]\w)", text.low):
        if not text.free(*found.span()):
            continue
        given, whose = found.group(2), (found.group(1) or "").strip()
        if _JOB_WORD.fullmatch(given) or _JOB_WORD.fullmatch(whose.rpartition(" ")[2]) or (
                whose in ("", "is", "to", "should be") and _JOB_CALLED.search(text.low[:found.start()])):
            continue
        if _IS_CALLED.search(text.low[:found.start()]):
            continue
        # "For the guys at a place called Acme": the name is theirs. Asked, unless it says camera or material itself.
        if whose == "" and _FOR_THEM.search(text.low[:found.start()]) and not any(
                re.fullmatch(_MADE, p) for p in re.findall(r"[a-z]+", given)):
            continue
        if given in FILLER or given in ("camera", "material", "shader"):
            return None
        text.mark(*found.span())
        return text.said[found.start(2):found.end(2)]
    return None


def loose_name(text: Text, taken: "Iterable[str] | None" = None):
    """A name typed bare: it has an underscore, nothing in the scene is called that, and a part of it
    says what it is for: "cam_wide", "crate_paint". "acme_launch" may be the client's, so it is left over
    and the artist is asked. ``taken`` is the names in the scene; without it, the line's own words count."""
    known = {t.lower() for t in taken or ()}
    parts = {p for t in known for p in re.split(r"[_\W\d]+", t) if len(p) > 2}
    for found in re.finditer(r"(?<![\w/.-])([a-z][a-z0-9]*(?:_[a-z0-9]+)+)(?![\w/.-]*/|\w)", text.low):
        start, end = found.span()
        pointed = re.search(r"\b(?:on|onto|at|to|of|for|over|frame|see|light)\s+(?:(?:the|this|that|my)\s+)?$", text.low[:start])
        if not text.free(start, end) or found.group(1) in known or pointed or _JOB_NEXT.match(text.low, end):
            continue
        around = parts if taken is not None else set(re.findall(r"[a-z]{3,}", text.low[:start] + " " + text.low[end:]))
        if any(re.fullmatch(_MADE, p) or p in around for p in re.findall(r"[a-z]+", found.group(1))):
            text.mark(start, end)
            return text.said[start:end]
    return None


# -- things in the scene --------------------------------------------------------

def mentions(text: Text, things, *, types=None):
    """``((start, end, path), ...)`` in order, only where nothing else was read."""
    found = [m for m in names.mentions(text.said, things, types=types) if text.free(m[0], m[1])]
    # A plain word that is also the name of a prim ("the floor") counts after a
    # word that points at something.
    for hit in re.finditer(r"\b(?:the|on|onto|over|across|for|at|of|frame|see|light)\s+(?:the |this |that |my )?"
                           r"([a-z][a-z0-9_]*)\b", text.low):
        start, end = hit.span(1)
        if text.free(start, end) and not any(a < end and start < b for a, b, _ in found):
            match = names.find(hit.group(1), things, types=types)
            if match.status == names.ONE:
                found.append((start, end, match.path))
    return tuple(sorted(found))
