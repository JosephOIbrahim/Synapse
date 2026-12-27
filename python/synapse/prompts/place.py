"""An answer by place in the list on screen: "the second one", "last", "bottom of the list". No Qt, no hou.

``pick`` reads a whole answer and ``named`` puts the option's name where a place stood, so that "the
first one, half a stop" can be read like "key_light, half a stop". A place in the picture ("the one
behind her") isn't in the list, and gives nothing.
"""
from __future__ import annotations

import re

_SPANISH = {"uno": "one", "dos": "two", "tres": "three", "cuatro": "four"}
_UNITS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
_ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
_SHORT = ("1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th", "9th", "10th")
_AT = {word: i for words in (_UNITS, _ORDINALS, _SHORT) for i, word in enumerate(words, 1)}
_ORD = "|".join(_ORDINALS + _SHORT)
_NUM = r"10|\d|" + "|".join(_UNITS)
_TOP, _END = r"(?:top(?:most|per)?|upper(?:most)?|start|beginning)", r"(?:last|bottom(?:most)?|final|lowermost|end)"
_THING = r"(?: (?:one|light|lamp|option|choice|entry|item|row|line|node))?"
_LIST = r"(?: (?:(?:on|in|of|from) (?:the|that|your|this) list|(?:on|in) (?:there|the menu)|listed|there|of (?:those|them|these|the lot|the (?:two|three|four|five|six))))?"
#: Each is a place by itself. The longer ones come first.
_PLACES = (
    (re.compile(r"(?:the )?(?P<n>%s)%s (?:from|to|up from) (?:the )?%s%s" % (_ORD, _THING, _END, _LIST)), "from the end"),
    (re.compile(r"(?:the )?(?:next to (?:the )?%s|penultimate|%s but one|second[ -]last)%s%s" % (_END, _END, _THING, _LIST)), "one before the end"),
    (re.compile(r"(?:the )?(?:%s) but (?P<n>two|three|four)%s%s" % (_END, _THING, _LIST)), "but"),
    (re.compile(r"(?:the )?one (?:just |right )?(?:before|above) (?:the )?%s%s%s" % (_END, _THING, _LIST)), "one before the end"),
    (re.compile(r"(?:the )?(?P<n>%s)%s (?:from|down from) (?:the )?%s%s" % (_ORD, _THING, _TOP, _LIST)), "nth"),
    (re.compile(r"(?:the )?one (?:just |right )?(?:after|below|under) (?:the )?(?P<n>%s|%s)%s%s" % (_ORD, _TOP, _THING, _LIST)), "after"),
    (re.compile(r"(?:the )?one (?:just |right )?(?:before|above) (?:the )?(?P<n>%s)%s%s" % (_ORD, _THING, _LIST)), "before"),
    (re.compile(r"(?:the )?(?:(?:one|light|lamp) (?:at|on) (?:the )?)?(?:very )?(?P<end>%s)(?: of)?%s%s" % (_END, _THING, _LIST)), "end"),
    (re.compile(r"(?:the )?(?:(?:one|light|lamp) (?:at|on) (?:the )?)?(?:very )?(?P<top>%s)(?: of)?%s%s" % (_TOP, _THING, _LIST)), "top"),
    (re.compile(r"(?:the )?(?:middle|centre|center)%s%s" % (_THING, _LIST)), "middle"),
    (re.compile(r"(?:the )?(?:very )?(?P<n>%s)%s%s" % (_ORD, _THING, _LIST)), "nth"),
    (re.compile(r"(?:the )?(?:number|no\.?|num|nr\.?|option|#|choice|item|light)? ?#?(?P<n>%s)[.)]?%s" % (_NUM, _LIST)), "nth"),
)
_BEFORE = re.compile(r"^\W*(?:(?:no|yes|yeah|yep|ok|okay|sure|oh|er+m*|um+|uh+|hm+|well|right|sorry|ah|wait|actually|let's|lets|say|go|going|with|for|do|use|take|pick|choose|make it|i'll|i'd|i|we|we'll|"
                     r"want|need|mean|meant|think|said|it's|its|it is|that's|that would be|that'd be|please|pls|just|the light|which is|have|try|probably|maybe|should be|would be|only|gimme|give me|whatever(?:'s| is)|whichever(?:'s| is)|whichever|whatever|numero)\b[\s,.:!-]*)+")
_AFTER = re.compile(r"[\s,.!:-]*(?:\b(?:please|pls|plz|thanks|thank you|ta|cheers|then|i think|i guess|i mean|mate|for me|will do|is fine|works|would be good|if you can|now|only|just that|that one|obviously|clearly|definitely|probably|maybe|of course|actually|i suppose|i reckon|if you (?:can|could|would|will|please|like)|if you'd be so kind|if you don't mind|cheers|bud|buddy|pal|man|boss|sir|lol|haha|again|instead|ok|okay)\b[\s,.!-]*)*$")
_NEAR = tuple(_ORDINALS) + ("last", "bottom", "middle", "number", "option", "final", "light", "list", "penultimate")
_IN_A_NAME = re.compile(r"[a-z]+")


def _spelled(hit) -> str:
    """"Frist", "secnd", "botom": two letters swapped, one left out or one typed twice."""
    word = hit.group()
    if word in _NEAR or word in _AT:
        return word
    for right in _NEAR:
        if len(word) == len(right) and any(word == right[:i] + right[i + 1] + right[i] + right[i + 2:] for i in range(len(right) - 1)) \
                or len(word) == len(right) - 1 and len(word) > 4 and any(word == right[:i] + right[i + 1:] for i in range(1, len(right))) \
                or len(word) == len(right) + 1 and any(word == right[:i] + right[i] + right[i:] for i in range(len(right))):
            return right
    return word


def _plain(line: str) -> str:
    text = " ".join((line or "").lower().replace("\u2019", "'").split())
    text = re.sub(r"\bnumero (\w+)", lambda hit: "number " + _SPANISH.get(hit[1], hit[1]), text)
    return re.sub(r"(?<![\w'])[a-z]{4,}(?![\w'])", _spelled, text)


def _at(kind: str, hit, count: int) -> int:
    """The place, counted from 1, or 0."""
    said = hit.groupdict().get("n") or ""
    n = int(said) if said.isdigit() else _AT.get(said, 1)
    at = {"nth": n, "from the end": count - n + 1, "one before the end": count - 1, "but": count - n, "after": n + 1, "before": n - 1,
          "end": count, "top": 1, "middle": (count + 1) // 2 if count % 2 else 0}[kind]
    return at if 1 <= at <= count else 0


_NEXT_TO = re.compile(r"(?:the )?one (?:just |right |directly |straight )?(?:that )?(?:(?P<up>before|above)|(?:comes )?(?:after|below)) (?:the )?(?P<name>.+?)(?: (?:light|one))?")


#: Alone, a side is where the light stands in the picture.
_SIDES = ("left", "right", "front", "back", "behind", "side", "top", "bottom", "middle", "center", "centre")


def _said_name(text: str, options) -> str:
    """The option that ``text`` names, in full or by one of its words. One letter may be wrong in a full name."""
    fits = [name for name in options if text in (name.lower(), re.sub(r"[_\W]+", " ", name.lower()).strip())]
    fits = fits or [name for name in options if len(text) > 2 and text not in _SIDES and text in re.findall(r"[a-z]+", name.lower())]
    fits = fits or [name for name in options if len(text) > 4 and _one_off(text, name.lower())]
    return fits[0] if len(fits) == 1 else ""


def _one_off(said: str, name: str) -> bool:
    if len(said) == len(name):
        wrong = [i for i in range(len(name)) if said[i] != name[i]]
        return not (set(name) ^ set(said)) and len(wrong) == 2 and wrong[1] == wrong[0] + 1 or len(wrong) == 1 and name[wrong[0]].isalpha() and said[wrong[0]].isalpha()
    short, long = sorted((said, name), key=len)
    return len(long) == len(short) + 1 and any(short == long[:i] + long[i + 1:] for i in range(len(long)) if long[i].isalpha())


def _find(text: str, options) -> str:
    """The option when ``text`` is one place and nothing else."""
    for pattern, kind in _PLACES:
        hit = pattern.fullmatch(text)
        if hit:
            at = _at(kind, hit, len(options))
            return options[at - 1] if at else ""
    beside = _NEXT_TO.fullmatch(text)
    if beside:
        name = _said_name(beside["name"], options)
        at = options.index(name) + (-1 if beside["up"] else 1) if name else -1
        return options[at] if 0 <= at < len(options) else ""
    return _said_name(text, options)


def _names_say_it(text: str, options) -> bool:
    """A name on the list has the word in it, as "table_top" has: then it is no place."""
    said = set(re.findall(r"[a-z]+|\d+", text)) & {"top", "bottom", "last", "first", "middle", "center", "centre", "end", "second", "start", "final", *_UNITS}
    return bool(said - {"one"} & {word for name in options for word in _IN_A_NAME.findall(name.lower())})


def trimmed(line: str) -> str:
    """The answer without what stands around it: "ok, the fill please mate" is "the fill"."""
    return _BEFORE.sub("", _AFTER.sub("", _plain(line)).strip(" .,!:;")).strip(" .,!:;")


def pick(line: str, options) -> str:
    """The option a whole answer picks by its place, or ""."""
    text = _plain(line)
    if not options or "?" in text or _names_say_it(text, options):
        return ""
    inner, short = _AFTER.sub("", text).strip(" .,!:;"), trimmed(line)
    return _find(inner, options) or _find(short, options) or _find(re.sub(r"^the ", "", short), options)


def named(line: str, options) -> str:
    """``line`` with the option's name where its first part gives a place, else as it was."""
    if not options or "?" in line or _names_say_it(_plain(line), options):
        return line
    whole = pick(line, options)
    if whole:
        return whole
    for cut in re.finditer(r"\s*(?:,|;|\.(?=\s)|\s-+\s|\b(?:and|but|by|down|up)\b)\s*", line):
        found = pick(line[:cut.start()], options)
        if found:
            return "%s%s" % (found, line[cut.start():])
        break
    return line
