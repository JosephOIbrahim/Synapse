"""Did the artist ask for this light's Intensity?

Intensity changes how bright a light is as much as Exposure does. So when a light's Exposure was decided,
a write to its Intensity is held (memory/decision_links.py), unless the artist asked for it. That is read
here, from what was typed and nothing the model says about it.

Lists of what is no order never end, so it is the other way round: one part of the line has to be an order
for Intensity in which every word is known, for this light, and the value has to be the one it gives. In
doubt the answer is no. That costs one question; a light that quietly changed costs more.

Word by word, with no pattern that spans a line: a long pasted line must not hold Houdini up.
"""
from __future__ import annotations

import re
from typing import Any, List, NamedTuple, Optional

from synapse.panel.exposure_hold import plain_text
from synapse.prompts import decision_notes

_LONGEST = 600                  # characters: more than that is no plain order
_WORD = re.compile(r"(?:xn__inputs|inputs:|light_)?(?:intensity|intensities|inten|intesity|intensty|intencity|intensitiy|inetnsity|intnesity)(?:_[a-z0-9]{3})?(?![\w])")
_NUMBER = r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)"
_TOKEN = re.compile(r"/[\w./-]*\w|%s(?:x(?!\w)|%%)?(?!\w)|x\d+(?:\.\d+)?|[^\W\d]\w*(?:'[a-z]+)?|\d\w*|%%|=|\S" % _NUMBER)


def _set(words: str) -> frozenset:
    return frozenset(words.split())


_UP = _set("raise raising increase increasing boost boosting bump bumping crank cranking lift lifting up higher more stronger hotter brighter add adding")
_DOWN = _set("lower lowering decrease decreasing reduce reducing drop dropping cut cutting knock down less weaker dimmer fade fading")
_DO = _set("set setting put putting change changing adjust adjusting make making bring bringing take taking get turn turning dial dialing push pushing pull pulling use using try give go do update switch "
           "needs need wants want should must tweak edit nudge ease move animate keyframe ramp fade match copy balance halve double triple have try play")
_TIMES = {"double": 2.0, "twice": 2.0, "triple": 3.0, "half": 0.5, "halve": 0.5}
#: These ask for a change also without saying which one; "get me the key intensity" doesn't.
_CHANGES = _set("set change changing adjust adjusting tweak edit animate keyframe ramp")
_OPEN = _set("match copy balance")                       # the value comes from another light
_MOVES = _set("animate keyframe ramp fade")              # it has more than one value
_FILLER = _set("please pls plz the a an of on for to at its it's our my this that bit touch little lot tad hair slightly some much just now also hey hi ok okay yes yeah thanks thank cheers "
               "light be by back again me lets let's level value parm parameter setting by times percent and in even actually with as well then so way quite really from like than onto both thx ty teh let sounds good = : , + & - > ( ) \" ' ` *")
_EVERY = _set("all every each everything")
_COUNTED = {w: str(n) for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split()) if n != 1}
_LITTLE = _set("low weak dim dark soft")
_STOPPING = _set("leave keep same stays stay where")
_NOUNS = _set("exposure color colour colors temperature temp tint hue saturation softness size position rotation angle shadow shadows specular diffuse")
_LIGHTS = _set("key fill rim sky sun bounce practical moon softbox spot area strip window lamp dome kicker backlight")
_REFERS = _set("to onto with than like as from")
#: What else a line may be about. Beside an order for Intensity such a part is let be; any other word is not known.
_OTHERS = _set("exposure color colour colors temperature temp tint hue saturation kelvin warm warmer warmth cool cooler cold colder orange amber yellow blue red green white purple pink gold golden teal "
               "soften softer softness harder size bigger smaller larger wider narrower position closer farther further rotate rotation angle shadow shadows specular diffuse dim dark dull flat weak bright hot soft strong")
_ASIDE = _set("leave keep make is are looks look feels feel too same where stays stay off over under left right side")
_POLITE = re.compile(r"\b(?:(?:can|could|would|will) (?:you|we|i)(?: please)?(?: mind)?|(?:i|we)(?:'d| would)? (?:like|love|want|need)(?: you)?(?: to)?|we (?:should|must|have to)|"
                     r"(?:don't|dont|do not) forget to|why not|why don't (?:you|we)|if (?:you can|possible|you could|you don't mind),?|go ahead and|(?:would|is) it (?:be )?possible to|make sure to|you (?:can|should))\b")
_NOT_EXPOSURE = re.compile(r"\b(?:and |but )?(?:not|rather than|not touching|without touching) (?:the |its |any )?exposure\b")
_NO_MATTER = re.compile(r"\binstead\b(?! of)|,? ?\b(?:(?:and |but )?(?:keep|leave) (?:everything|all|anything) (?:else|other settings)(?: (?:as is|as it is|alone|the same))?|without (?:touching|changing) anything else|before (?:we|i) render|(?:and|then) (?:then )?render(?: it| this| the shot)?(?=[ .!]*$))")
_FRAMES = re.compile(r"\b(?:(?:on|at|from|by|until|to|over|for) )?frames? \d+(?: ?(?:to|-|and) ?(?:frame )?\d+)?\b|\bover \d+ frames?\b")
_FROM = re.compile(r"\b(?:from )?(?:intensity )?%s (?=(?:up |down )?to %s)" % (_NUMBER, _NUMBER))
_ADD = re.compile(r"\b(?:add|adding) (%s) (?=(?:more |intensity )*(?:to|on|onto)\b)" % _NUMBER)
_TAKE = re.compile(r"\b(?:take|knock|shave) (%s) off\b" % _NUMBER)
_EXCEPT = re.compile(r"\b(?:except(?: for)?|but not|but|not|other than|apart from|besides) (?:on |for |to )?((?:(?:the|my|our|and|or|,) ?)*)")
_SPLIT = re.compile(r"([;!?]|\.(?!\d)|,(?!\d)|\s[-\u2013\u2014]+\s|\b(?:and|but|then|while|because|since|so|before|after)\b|&)")
_TOO = re.compile(r"\b(?:(?:is|are|looks?|feels?|seems?) )?(?:(?:still|a bit|a little|way|just) )*too (low|weak|dim|dark|soft|high|strong|hot|bright|much)\b")


class _Said(NamedTuple):
    """What one part of the line orders."""
    lights: List[frozenset]     # what each light is called there
    others: List[frozenset]     # the ones it is only measured by
    numbers: List[float]        # to be this
    by: List[float]             # to be changed by this much
    times: Optional[float]      # to be this many times as much
    way: int                    # +1 more, -1 less
    every: bool
    free: bool                  # whatever the value works out to
    moves: bool                 # over time, between two of them
    order: bool


def _one(word: str) -> str:
    word = decision_notes._ONE.get(word, word)
    if word not in ("light", "lights"):
        word = re.sub(r"lights?$", "", word)
    return decision_notes._ONE.get(word) or decision_notes._ONE.get(word.rstrip("s"), word.rstrip("s") if word.endswith("s") and len(word) > 3 else word)


_KNOWN = frozenset(map(_one, _LIGHTS))


def _name(text: str) -> frozenset:
    """The words of a light's name: ``rim_left`` is a rim, and left; ``key2`` isn't ``key1``."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text).lower()
    words = re.findall(r"[^\W\d_]+|\d+", text)
    return frozenset(w for w in ((_one(w) if not w.isdigit() else w.lstrip("0") or "0") for w in words) if w not in ("light", "lights", "lgt", ""))


def _ours(node: str, decision: str) -> frozenset:
    own = _name(str(node or "").rstrip("/").rsplit("/", 1)[-1])
    if own & _KNOWN or not isinstance(decision, str):
        return own
    said = {_one(w) for w in re.findall(r"[a-z]+", plain_text(decision))} & _KNOWN
    return own | said if len(said) == 1 else own


def _text(line: Any) -> str:
    text = re.sub(r"\b([1-9]\d{0,2}),(\d{3})\b(?![.,]?\d)", r"\1\2", plain_text(line))
    text = re.sub(r"\band also\b|&", "and", text)
    text = _ADD.sub(r"raise by \1 ", _TAKE.sub(r"lower by \1", text))
    text = _WORD.sub("intensity", re.sub(r"(?<![\w/])int(?= ?(?:to )?\d)", "intensity", text))
    for said, plain in ((r"\b(?:main|hero|principal) light\b", "key"), (r"\b(?:back|edge|hair) lights?\b", "rim"), (r"\b(?:sun|sky|dome|key|fill|rim)(?= lights?\b)", r"\g<0>")):
        text = re.sub(said, plain, text)
    return _FRAMES.sub(" ", _NO_MATTER.sub(" ", _NOT_EXPOSURE.sub(" ", _POLITE.sub(" ", text))))


def _split(text: str) -> List[str]:
    """The parts of a line, one order each. A part of only names or only numbers belongs to its neighbour:
    "set the key and fill intensity to 4 and 2", "key intensity 8, fill 2"."""
    out: List[List[str]] = []
    glue = ""
    for i, piece in enumerate(_SPLIT.split(text)):
        if i % 2:
            glue = piece.strip()
            continue
        if not piece.strip():
            continue
        if out and glue in ("and", ",", "&") and (_goes_on(piece) and "intensity" in " ".join(out[-1]) or _only_starts(" ".join(out[-1]))):
            out[-1] += ["and", piece]
        else:
            out.append([piece])
    return [" ".join(" ".join(part).split()) for part in out]


def _words(part: str) -> List[str]:
    return [re.sub(r"'s$", "", w) for w in _TOKEN.findall(part)]


def _is_light(word: str) -> bool:
    return _one(word) in _KNOWN or "_" in word.strip("_") or bool(re.fullmatch(r"[a-z]+\d+", word) and (word.startswith("light") or _name(word) & _KNOWN))


def _goes_on(part: str) -> bool:
    words = [w for w in _words(part) if w not in _FILLER]
    return bool(words) and all(_is_light(w) or re.fullmatch(_NUMBER, w) for w in words)


def _only_starts(part: str) -> bool:
    words = [w for w in _words(part) if w not in _FILLER]
    return any(_is_light(w) for w in words) and all(_is_light(w) or w in _DO | _UP | _DOWN for w in words)


def _read(part: str, ours: frozenset, node: str) -> Optional[_Said]:
    """The part as an order, or None when a word in it isn't known."""
    lights, others, seen, numbers, by = [], [], [], [], []
    times, way, every, free, order, moves = None, 0, False, False, False, False
    name: set = set()
    unclear, share = False, None                                # share: 0.2 for 20%, and whether it is of today's value
    refers = last = near = ""
    joined = True                                               # a second light needs an "and"

    def close():
        nonlocal name, refers, joined, unclear
        if name:
            unclear = unclear or not refers and bool(lights) and not joined
            joined = joined and bool(refers)
            (others if refers else lights).append(frozenset(name))
            seen.append((frozenset(name), refers))
            name = set()
        refers = ""
    words = _words(part)
    words = [_COUNTED.get(w, "1" if w == "one" and words[i - 1] in ("to", "at", "be") else w) if i else w for i, w in enumerate(words)]
    if words and words[0] == "zero":                            # "zero the key's intensity"
        words, numbers = words[1:], [0.0]
    moves = bool(_MOVES & set(words))
    if not moves:
        words = _words(_FROM.sub("", " ".join(words)))
    for i, word in enumerate(words):
        after = words[i + 1] if i + 1 < len(words) else ""
        factor = re.fullmatch(r"(%s)x|x(\d+(?:\.\d+)?)" % _NUMBER, word)
        if word in ("intensity", "it", "them"):
            close()
        elif word.startswith("/") and len(word) > 1:
            close()
            name = set(ours) if word.rstrip("/") == str(node).rstrip("/").lower() else {word}
            close()
        elif factor or word == "x" and re.fullmatch(_NUMBER, after):
            close()
            times = float(factor[1] or factor[2]) if factor else float(words.pop(i + 1))
        elif word.endswith("%") and len(word) > 1 or re.fullmatch(_NUMBER, word):
            if name and re.fullmatch(r"\d+", word) and (after in ("intensity", "light") or any(w.isdigit() for w in ours)):
                name.add(word.lstrip("0") or "0")               # "light 2 intensity"
                continue
            close()
            value = float(word.rstrip("%"))
            if word.endswith("%") or after in ("%", "percent"):
                share = (value / 100, "to" if near == "to" else near != "by" and word[0] not in "+-")
            elif after == "times":
                times = value
            elif near == "by" or near != "to" and (last in ("up", "down", "more", "less") or word[0] == "+" or after in ("more", "less", "higher", "lower")):
                by.append(abs(value))
            else:
                numbers.append(value)
        elif word in _TIMES:
            times, order = (1.5 if near == "by" and way > 0 else _TIMES[word]), True
        elif word in _EVERY or word == "lights" and not name:
            close()
            every = True
        elif word == "lights" or word == "light" and name:
            pass
        elif word in _UP | _DOWN | _DO:
            close()
            order = True
            way = 1 if word in _UP else -1 if word in _DOWN else way
            free = free or word in _OPEN
        elif _is_light(word) or word in ours or name and (word in ("left", "right", "front") or re.fullmatch(r"[a-z]|\d+", word) and word != "a") or word in ("left", "right") and after and _is_light(after):
            if not name:
                refers = near if near in _REFERS else "to" if "match" in words[:i] and lights else ""
            name |= _name(word)
        elif word in _FILLER:
            if word in ("and", ",", "&") or word not in ("the", "my", "our"):
                close()
            joined = joined or word in ("and", ",", "&", "both")
        else:
            return None
        if word in _REFERS or word in ("by", "at", "be", "=", ":"):
            near = "to" if word in ("at", "be", "=", ":") else word
        elif word not in ("the", "my", "our", "about", "around"):
            near = ""
        last = word
    close()
    if "copy" in words and others and re.search(r"\b(?:to|onto) (?!match)", " ".join(words)):
        goes, comes = [], []                                    # "copy the key's intensity onto the fill": the fill's changes
        for name_, by_ in seen:
            (goes if by_ in ("to", "onto") else comes).append(name_)
        lights, others = goes, comes
    if others and not lights:                                   # "give 8 intensity to the fill"
        if any(by_ not in ("to", "onto") for _, by_ in seen):
            return None
        lights, others = others, []
    if unclear:
        return None                                             # "the key intensity 2x on the fill"
    if "both" in words and len(lights) != 2:
        return None
    if share:
        times = share[0] if (share[1] == "to" or share[1] and not way) else 1 + share[0] * (way or 1)
    elif times is not None and times > 1 and way < 0:
        times = 1 / times                                       # "cut it by 2x"
    if "back" in words and not way and "dial" in words:
        way = -1
    given = bool(numbers or by or times is not None)
    free = free and bool(others) and not given                  # "match it to the fill"
    return _Said(lights, others, numbers, by, times, way, every, free, moves, given or free or bool(way) or order and bool(_CHANGES & set(words)))


def _number(value: Any) -> Optional[float]:
    while isinstance(value, (list, tuple)) and len(value) == 1:
        value = value[0]
    try:
        return None if isinstance(value, bool) else float(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _fits(said: _Said, at: int, value: Any, was: Any) -> bool:
    """The value is what the order gives. ``was``: today's, where it is known."""
    from synapse.memory.decision_links import same_value
    new, now = _number(value), _number(was)
    if said.free and not said.way:
        return True
    if new is None:
        return False                                            # an expression nobody typed
    if said.numbers:
        several = len(said.numbers) > 1
        if several and len(said.numbers) == len(said.lights):
            return same_value(said.numbers[at], new)
        if several and said.lights and len(said.lights) > 1:
            return False
        return any(same_value(n, new) for n in said.numbers) and (not several or said.moves and len(said.numbers) == 2)
    if now is None:
        return False                                            # nothing to measure "more" by
    if said.times is not None:
        return abs(new - now * said.times) <= 0.02 * max(1e-6, abs(now * said.times)) + 1e-9
    if said.by:
        return any(same_value(now + n * (said.way or 1), new) for n in said.by) or said.way == 0 and any(same_value(now - n, new) for n in said.by)
    return not said.way or (new - now) * said.way > 0


def _lights_in(part: str, ours: frozenset) -> List[frozenset]:
    """The lights a part speaks of, whatever else it says."""
    return [_name(w) for w in _words(part) if _is_light(w) or w in ours and w not in _FILLER]


def _at(said: _Said, parts: List[str], here: int, ours: frozenset, left_out: set) -> Optional[int]:
    """Which of the order's lights is this one, or None when it is about others."""
    if any(name <= ours for name in left_out):
        return None
    if said.lights:
        return next((i for i, name in enumerate(said.lights) if name <= ours), 0 if said.every and not said.lights else None)
    if said.every:
        return 0
    for part in [*reversed(parts[:here]), *parts[here + 1:]]:   # "warm the key and raise its intensity"
        named = _lights_in(part, ours)
        if named:
            return 0 if any(name <= ours for name in named) else None
    return 0


def _aside(part: str, ours: frozenset) -> bool:
    """A part about another setting, in which every word is known: "make the key warmer"."""
    words = [w for w in _words(part) if w not in _FILLER]
    if any(w in _STOPPING for w in words) and not any(w in _NOUNS for w in words):
        return False                                            # "leave it"
    return bool(set(words) & _OTHERS) and all(
        w in _OTHERS or w in _ASIDE or w in _DO or w in _UP or w in _DOWN or w in ("it", "them") or _is_light(w) or w in ours or re.fullmatch(_NUMBER + "[k%]?", w) for w in words)


def _cures(wrong: str, value: Any, was: Any) -> bool:
    """"Set it to 8, it's too dark" is an order, "it is at 8, too bright" isn't."""
    new, now = _number(value), _number(was)
    return new is not None and now is not None and (new > now if wrong in _LITTLE else new < now)


def _spared(text: str) -> Optional[tuple]:
    """(the line without its "except the key and rim", the lights named there), or None when that can't be read."""
    out: set = set()
    while True:
        hit = _EXCEPT.search(text)
        if not hit:
            return text, out
        end, names = hit.end(), []
        for word in re.finditer(r"([a-z_][\w]*)(?:'s)?(?: lights?\b)?(?: intensity\b)?((?: ?,? ?(?:and|or|,) (?:on |the |my )*(?=[a-z_]))?)", text[end:]):
            if word.start() != (names[-1][1] if names else 0) or not _is_light(word[1]):
                break
            names.append((_name(word[1]), word.end()))
            if not word[2]:
                break
        if hit[0].startswith("but ") and not hit[0].startswith("but not") and (not names or text[end + names[-1][1]:].strip(" .!") and not re.match(r" to -?[\d.]", text[end + names[-1][1]:])):
            text = text[:hit.start()] + ", " + text[hit.start() + 4:]
            continue
        if not names:
            return None
        out.update(name for name, _ in names)
        text = text[:hit.start()] + " " + text[end + names[-1][1]:]


def orders(line: Any, node: str, decision: str, value: Any, was: Any = None, any_value: bool = False) -> bool:
    """The line itself asks for this light's Intensity, and for this value where it gives one."""
    if not isinstance(line, str) or len(line) > _LONGEST or not line.strip():
        return False
    text = _text(line)
    if "intensity" not in text or "?" in text and not _POLITE.search(plain_text(line)):
        return False
    ours, spared = _ours(node, decision), _spared(text)
    if spared is None:
        return False
    text, left_out = spared
    parts, asked, skip = _split(text), False, False
    for here, part in enumerate(parts):
        if skip:
            skip = False
            continue
        words = _words(part)
        if all(w in _FILLER for w in words):
            continue
        wrong = _TOO.search(part)
        if wrong and "intensity" in words:                      # "its intensity is too low, raise it"
            then = _read(parts[here + 1], ours, node) if here + 1 < len(parts) and {"it", "that", "them"} & set(_words(parts[here + 1])) else None
            said = then and _read(_TOO.sub(" ", part), ours, node)
            said = said and said._replace(numbers=then.numbers, by=then.by, times=then.times, order=then.order, lights=said.lights or then.lights, every=said.every,
                                          way=then.way or (1 if wrong[1] in _LITTLE else -1))
            skip = True
        else:
            said = _read(part, ours, node)
        if said is None and "intensity" not in words and _aside(part, ours) and not (asked and wrong and not _cures(wrong[1], value, was)):
            continue
        if said is None or "intensity" in words and not said.order:
            return False                                        # a word that isn't known may turn it all round
        at = _at(said, parts, here, ours, left_out)
        if "intensity" in words:
            if at is not None:
                asked = any_value or _fits(said, at, value, was)
        elif asked and at is not None and said.order and not said.lights:
            asked = any_value or _fits(said, at, value, was)    # "set it to 8, make it 3"
    return asked


_SURE = _set("yes yeah yep yup y ok okay sure go do confirm proceed sounds")
_YES = _SURE | _set("please then just now ahead it that good so perfect great thanks , . !")
_OFFERS = re.compile(r"^.*?\b(?:should i|shall i|(?:do you |you )?want me to|would you like me to|like me to|i can|i could|may i|can i)\b")
_HOW_MUCH = re.compile(r"\b(?:what (?:value|level|number|amount|intensity)|how (?:much|high|low|bright|strong|far)|which (?:value|level|number)|(?:to|by) what)\b")
_ABOUT_IT = _set("to by of for what which how much high low bright strong value level number amount intensity should shall i set raise lower go it be the a you like want would do does me light key's change put make is ? , , can 's")
_DONE_WITH_IT = re.compile(r"\b(?:(?:drop|cut|give|lift|push|move|take|bring) it(?: up| out| off)?[ .!]*$|take \d+|add \d+ more)")
_LIKES_IT = re.compile(r"^(?:does |is |how(?:'s|'d| is| does)? ?)?(?:that |it )?(?:look|looks|looking|work|works|better|ok|okay|good|right|enough)(?: (?:ok|okay|good|better|right|enough|now|to you))*\?$")
_WHICH = re.compile(r"\bwhich (?:one|light)\b")


def asked(worker, node: str, decision: str, value: Any, line: str = "", was: Any = None) -> bool:
    """The order, or the order before it when this line only answers or goes on with that one."""
    line = line or getattr(worker, "_order_typed", "") or ""
    if orders(line, node, decision, value, was):
        return True
    if worker is None or not isinstance(line, str) or not 0 < len(line) <= 80:
        return False
    text, ours = _text(line), _ours(node, decision)
    words = _words(text)
    before, reply = _before(worker)
    question = re.split(r"(?<=[.!?])\s+", reply.strip()[-400:].rstrip(" *_)\"'"))[-1]
    if question.endswith("?") and not _LIKES_IT.match(plain_text(question)):
        low = plain_text(question)
        offer = _OFFERS.sub("", low).rstrip("? ")
        if offer != low.rstrip("? ") and orders(offer, node, decision, value, was):
            rest = [w for w in words if w not in _YES]
            return bool(_SURE & set(words)) and (not rest or len(rest) == 1 and re.fullmatch(_NUMBER, rest[0]) is not None and _number(rest[0]) == _number(value))
        if _HOW_MUCH.search(low) and all(w in _ABOUT_IT or w in ours or _is_light(w) and _name(w) <= ours for w in _words(low)) and orders(before, node, decision, value, was, any_value=True):
            return _answers(_read(text, ours, node), ours, value, was)
        if _WHICH.search(low) and len(before) <= _LONGEST and not _lights_in(_text(before), ours) and _lights_in(text, ours) and _read(text, ours, node):
            return orders("%s on %s" % (before.rstrip(" .!?"), line), node, decision, value, was)
        return False
    last = [e for e in getattr(worker, "_earlier_edits", None) or () if re.search("exposure|intensity", str(e.get("parm") or "").lower())]
    if not last or any("intensity" not in str(e["parm"]).lower() or e.get("node") != node for e in last):
        return False
    wrong = _TOO.search(text)                                   # "a bit more", "too much", "back down to 3"
    said = _read(_TOO.sub(" ", text), ours, node)
    if said and wrong and not said.way:
        said = said._replace(way=1 if wrong[1] in _LITTLE else -1)
    return not (said and said.lights) and not _DONE_WITH_IT.search(text) and _answers(said, ours, value, was)


def _answers(said: Optional[_Said], ours: frozenset, value: Any, was: Any) -> bool:
    """These few words give the value."""
    return bool(said and not said.every and (said.numbers or said.by or said.times is not None or said.way)
                and (not said.lights or any(name <= ours for name in said.lights)) and _fits(said, 0, value, was))


def _before(worker) -> tuple:
    """(the artist's message before this one, SYNAPSE's reply to it)."""
    from synapse.panel.claim_check import _message_text, _request_start
    messages = [m for m in getattr(worker, "_messages", None) or () if isinstance(m, dict)]
    earlier = messages[:_request_start(messages)] if messages else []
    if not earlier:
        return "", ""
    said = [m for m in earlier if m.get("role") == "assistant"]
    return _message_text(earlier[_request_start(earlier)]) or "", (_message_text(said[-1]) or "") if said else ""
