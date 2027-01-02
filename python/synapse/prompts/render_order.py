"""A line that orders one render now, with all of its own details: frames, size, samples, limits.

"render frames 1-20 at 1280x720, 64 samples, stop after 1 hour, at most 5 gb" was asked about as a decision
to keep, because a limit and a rule are said in the same words. A limit in an order is that one render's. So
the details are taken out first, and only what is left is judged: is it an order, a question, an edit, a rule?

``read`` -> the values, or None. Words only: no scene. What the line names and a render can't take (a camera,
"200 mb") is in ``unused``, so that the question can say it. Nothing starts from here: a render asks twice.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from . import words

_LONGEST = 600
_COUNTS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
           "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45, "forty-five": 45,
           "fifty": 50, "sixty": 60, "ninety": 90, "half an": 0.5, "half a": 0.5}
_COUNT = r"(\d+(?:\.\d+)?|%s)" % "|".join(sorted(_COUNTS, key=len, reverse=True))
_MISTYPED = re.compile(r"\b(?:rnder|rendr|redner|rneder|rener|reder)\b")

# -- what an order says about its own render ------------------------------------------------

_LEAD = (r"(?:(?:and|but|please|pls|just|make sure|with|it|that|to|if|has to|must|should|needs to|don't|dont|do not|let|run|running|leave|going|time|disk|space|size|runtime|"
         r"stops?|stopping|kills?|quits?|finish(?:es)?|ends?|done|abort|caps?|capped|limit(?:ed)?|keep|stay|max(?:imum)?|goes|takes?|taking|use|using|of|is|at|=|:|"
         r"no|not|more|longer|bigger|larger|less|fewer|than|most|up|under|below|within|inside|past|over|after|by|in|for|like|about|exceed(?:ing|s)?)[ :=]+)")
_CAPS = (r"\b(?:stops?|stopping|kills?|quits?|finish\w*|ends?|abort|caps?|capped|limit(?:ed)?|max(?:imum)?|most|than|up to|under|below|within|inside|past|over|exceed\w*|for|keep)\b")
_TAIL = r"(?: (?:limit|max(?:imum)?|tops?|cap|or less|or under|at most|on disk|of disk(?: space)?|of space|total|disk limit|time limit)\b)*"
_TIME = re.compile(r"(%s{0,14})\b%s ?-?(h|hours?|hrs?|min|mins|minutes?)\b(?: and (a half|\d+ ?(?:min|mins|minutes?)))?(%s)" % (_LEAD, _COUNT, _TAIL))
_DISK = re.compile(r"(%s{0,14})\b(\d+(?:\.\d+)?) ?(gb|gigs?|gigabytes?|tb|mb|megs?)\b(%s)" % (_LEAD, _TAIL))
_SPAN = r"(\d{1,6}) ?(?:-|to|through|thru|until|till|\.\.+) ?(?:f(?:rame)? ?)?(\d{1,6})(?: ?(?:x|by|step(?: of)?|every) ?(\d{1,3})\b(?! ?x))?(?!\d| ?(?:mm|gb|mb|gigs?|h|hrs?|hours?|min|mins|minutes?|samples|spp|fps)\b)"
_FRAMES = (r"(?<![\w.])(?:fra?me?s?|frame range|range|fr|f)(?: range)?:? ?(?:from )?%s" % _SPAN,
           r"(?<![\w./x:-])%s(?![\w.]*x\d)" % _SPAN,
           r"(?<![\w.])(?:frames?|fr|f) ?#?(\d{1,6})\b(?! ?(?:x|by|frames?)\b)")
_ONE_FRAME = re.compile(r"\b(?:the |this |my |our )?(current|this|first|last|middle|final) frame\b|\bframe (?:i'm|im|i am|we're|we are) on\b")
_SAMPLES = (r"(?<![\w.])(\d{1,5}) ?(?:samples|samps?|smpls?|spp)\b(?: (?:per|a) pixel)?", r"\b(?:samples|spp)(?: ?(?:at|of|to|=|:))? ?(\d{1,5})\b")
_HEIGHT = r"(?<![\w.])(\d{3,4})p\b"
_WIDE = r"(?<![\w.])([1-8](?:\.\d)?)k\b"
_SCALES = {"half": 0.5, "1/2": 0.5, "quarter": 0.25, "1/4": 0.25, "third": 1 / 3, "full": 1.0}
_SCALE = r"(?<![\w/])(half|1/2|quarter|1/4|third|full)[ -]?(?:res(?:olution)?|size)\b"
_PREVIEW = r"\b(?:previews?|tests?|drafts?|quick look|check render|(?:wedge|noise|look) check|playblast)\b"
_FINAL = r"\b(?:finals?|final[ -]quality|beauty|hero quality)\b"
_WHEN = r"\b(?:over ?night|tonight|right now|(?<!from )now|asap|today|before (?:lunch|dinner|i go|i leave|dailies|the review)|while i(?:'m| am) (?:at lunch|out|away))\b"
#: The farm renders through the scene's own camera, so a named one is told, not taken.
_CAMERA = (r"(?:(?:through|thru|from|via|with|using|on|the|camera|cam|=) (?:the |my )?)?(?:(?<![\w/])/[\w/]*cam\w*|\b(?!cam(?:era)?s?\b)\w*cam(?:era)?(?:[_-]\w+|\d\w*|[a-d])?\b)|"
           r"\b(?:camera|cam) ?(?:=|:)? ?(?!(?:is|and|at|for|in|with|on|to|please)\b)[\w/]+\b|\b(?:\w+ ){0,1}(?:camera|cam|angle)\b")

# -- what is left: an order, or something else -----------------------------------------------

_NOT_THE_VERB = (r"(?!\W*(?:times?|settings?|setup|workspace|window|node|rop|region|view|stats|farm|delegate|engine|pass|passes|layers?|products?|gallery|report|status|"
                 r"is|are|was|were|has|had|looks?|looked|took|takes|keeps?|came|crash\w*|fail\w*|hangs?|stuck|finished|done|missing|remaining)\b)")
#: "Fire off a render" is an order. "Make a fire and render it" asks for a fire first, and the model does both.
_OPENS = (r"(?:(?:hey|hi|ok|okay|alright|right|so|now|and|also|then|next|please|pls|plz|just|quick(?:ly)?|go|go ahead and|let's|lets|let me|see|get|"
          r"hit|can|could|would|will|you|u|we|i|i'd|i'll|id|want|need|like|love|to|give|gimme|make|do|run|start|launch|kick|off|fire(?= (?:off|up|render|an?|the|my|this|one|another)\b)|set|up|have|queue|submit|send|prep|prepare|"
          r"me|us|a|an|the|this|my|our|one|single|another|new|little|short|small|full|whole|clean|proper|rough|fast|shot|scene|sequence|farm|local|re|for|job|of|in|"
          r"playblast-level|low|res|proxy|quality)[\s,.:;!-]+)*")
_RENDERS = re.compile(r"^\W*%s(?:re-?)?render(?:ing)?\b%s" % (_OPENS, _NOT_THE_VERB))
#: "The render finally came through" tells of one. "The render, 1080p, 64 samples" orders one.
_TELLS = re.compile(r"^\W*(?:(?:so|and|ok|now) )*(?:the|my|our|this|that|your) (?:\w+ )?render\b")
_KICKS_OFF = re.compile(r"\W*(?:(?:ok|okay|now|please|pls|go ahead and|can you|let's|lets) )*(?:kick off|start|run|launch|fire off|do|give me) (?:the|a|my|our|another) (?:%s|%s)[\s,.!]*(?:(?:now|please|pls|of (?:the|this) (?:shot|scene|sequence))[\s,.!]*)*" % (_PREVIEW, _FINAL))
_THEN_RENDERS = re.compile(r"[,.;:!-]\s*(?:and |now |please |pls |just )*render (?:it|this|that|the (?:shot|scene|sequence|range|frames?)|frames?)\b")
_SAYS_RENDER = re.compile(r"\brender(?:s|ing)?\b")
#: Without the word, an order needs more details of a render, and nothing that is another job.
_OTHER_JOB = re.compile(r"\b(?:cach\w*|sims?|simulat\w*|export\w*|flipbook\w*|playblast|sav(?:e|es|ed|ing)|bak(?:e|es|ed|ing)|lights?|materials?|shaders?|timeline|playbar|fps|viewport|"
                        r"node|settings?|scatter|copies|build|create|add|import|text|write|comp|sequence length|aovs?|layers?)\b")
_APART = re.compile(r"\bas (?:its|their|an?|the) (?:\w+ )?(?:own )?(?:pass|layer|aov)\b|\bseparate(?:ly)?\b")
_LASTING = re.compile(
    r"\b(?:from now on|from here(?: on)?|going forward|moving forward|always|never|ever|every (?:time|render|shot|final|test|preview)|all (?:the |our )?(?:renders|finals|tests|previews|shots)|each (?:render|shot)|any (?:render|shot|final|test|preview)|"
    r"(?:keep|leave|hold) (?:it|that|them|this) (?:that way|there|like that|so|at that)|that way|for good|for the (?:rest|whole|entire)|rules?|decisions?|decided|agreed|approved|locked|signed off|standard|"
    r"stays?|remains?|remember|permanent(?:ly)?|no exceptions?|polic(?:y|ies)|convention|whenever|default|by default|until further|(?:for|on|across) (?:the|this|our) (?:show|project|job|sequence|film)|as of (?:now|today)|settled|official(?:ly)?|"
    r"renders|finals|nobody|everyone|we (?:only|use|render|deliver|keep))\b")
_LATER = re.compile(r"\b(?:tomorrow|later|next (?:week|time|month)|(?:mon|tues|wednes|thurs|fri|satur|sun)day|soon|eventually|someday|not yet|hold off|wait|unless|once|when|until|till|if|"
                    r"after|before|going to|gonna|will be|planning|plan to|might|maybe|should)\b")
_NO = re.compile(r"\b(?:no|not|don't|dont|do not|without|nothing|isn't|won't|can't|cannot|shouldn't|stop|cancel|kill|avoid|instead|rather|except|skip)\b")
_FINE = re.compile(r"\b(?:no (?:rush|hurry|worries|big deal|fuss)|nothing (?:fancy|special)|(?:is|are) (?:fine|ok|okay|enough|plenty)|if (?:you can|possible|that's ok)|when you can|only those(?: \w+)?|just (?:one|the one)|just those)\b")
_ASKED = re.compile(r"^\W*(?:(?:so|and|but|hey|ok|wait|well)[ ,]+)*(?:what|which|how|why|who|when|where|is|are|does|do(?! (?:a|an|the|one|me|it|this)\b)|did|has|have|was|were|should|will|any|am)\b")
_POLITE = re.compile(r"\b(?:can|could|would|will) (?:you|u|we|i get)\b|\bplease\b|\bpls\b")
_TELL_ME = re.compile(r"\b(?:can|could|would|will) (?:you|u) (?:please |just )?(?:tell|explain|say|describe|remind|check|see|show)\b|\b(?:can|could) (?:we|i) (?:use|see|even|still|ever|render)\b")
_ONLY_WORDS = re.compile(r"[^\W\d_]{2,}")
_LIKE_A_VALUE = re.compile(r"\d|_|/|^(?:first|last|middle|every|other|low|tiny|small)$")
_ALSO = frozenset(("render", "rendering", "rerender", "frame", "frames", "range", "karma", "xpu", "cpu", "shot", "scene", "stage", "sequence", "start", "kick", "run",
                   "fire", "launch", "job", "still", "image", "picture", "final", "quality", "size", "res", "resolution", "pixels", "disk", "space", "limit", "time",
                   "queue", "submit", "single", "full", "entire", "u", "asap", "cheers", "hiya", "gonna", "farm", "local", "samples", "only", "those", "two", "tight",
                   "rush", "worries", "re-render", "through", "from", "until", "stop", "keep", "under", "max", "cap"))


def _number(said: str) -> float:
    return float(_COUNTS[said]) if said in _COUNTS else float(said)


def _limits(low: str, values: dict, unused: list) -> str:
    def time(found):
        lead, count, unit, more, tail = found.groups()
        if not (re.search(_CAPS, lead) or tail.strip()) or "time_limit_minutes" in values:
            return found.group()
        hours = unit.startswith("h")
        minutes = _number(count) * (60 if hours else 1)
        if more:
            minutes += (30 if hours else 0.5) if more == "a half" else int(re.match(r"\d+", more).group())
        values["time_limit_minutes"] = max(1, int(minutes))
        return " , "

    def disk(found):
        lead, count, unit, tail = found.groups()
        if "disk_limit_gb" in values:
            return found.group()
        gigabytes = float(count) * (1024 if unit == "tb" else 1)
        if unit.startswith("m") or gigabytes < 1 or gigabytes != int(gigabytes):
            unused.append("%s %s" % (count, unit))      # the limit is whole gigabytes, and a rounded one isn't what was asked
        else:
            values["disk_limit_gb"] = int(gigabytes)
        return " , "
    return _DISK.sub(disk, _TIME.sub(time, low))


def frames(text: words.Text, values: dict) -> None:
    for pattern in _FRAMES:
        span = text.take(pattern)
        if span:
            first, last, step = (*span.groups(), None, None)[:3]
            values["frames"] = first if last is None else "%s-%s%s" % (first, last, "x" + step if step else "")
            return
    one = _ONE_FRAME.search(text.low)
    if one and text.free(*one.span()):
        text.mark(*one.span())
        which = one.group(1) or "current"
        values["frames"] = {"this": "current", "final": "last"}.get(which, which)


def _size(text: words.Text, values: dict) -> None:
    square = text.take(r"(?<![\w.])([1-8])k square\b")
    size = (int(square.group(1)) * 1024,) * 2 if square else words.size(text)
    if size:
        values["resolution"] = size
        return
    tall, wide = text.take(_HEIGHT), text.take(_WIDE)
    if tall:
        values["resolution"] = (round(int(tall.group(1)) * 16 / 9 / 2) * 2, int(tall.group(1)))
    elif wide:
        values["resolution"] = ("wide", int(float(wide.group(1)) * 1024))
    else:
        scale = text.take(_SCALE)
        if scale:
            values["resolution"] = ("times", _SCALES[scale.group(1)])


@dataclass(frozen=True)
class Order:
    values: dict
    left: tuple = ()            # words that nothing used
    rest: str = ""              # the line without its render's own details


def _cameras(text: words.Text) -> list:
    """Cameras that the line names, by any name: "/cameras/wide", "cam2", "the hero cam", "the view I'm looking through"."""
    named = [] if not re.search(r"\bthis view\b|\blooking through\b", text.low) else ["the view you look through"]
    for found in text.take_all(_CAMERA):
        name = re.sub(r"^(?:(?:through|thru|from|via|with|using|on|the|my|this|that|a|=) )+", "", found.group().strip())
        name = re.sub(r"^(?:camera|cam) ?[=:]? ?(?=.)", "", name) if not name.endswith(("cam", "camera", "angle")) else name
        if name not in ("cam", "camera", "angle"):
            named.append(name)
    return named


def read(line: str) -> "Order | None":
    """The one render that this line orders, or None when it orders none."""
    low = _MISTYPED.sub("render", words.norm(line or "").lower().replace("preveiw", "preview"))
    if not 0 < len(low) <= _LONGEST:
        return None
    named = bool(_SAYS_RENDER.search(low))
    if not named and not re.search(r"\d|%s|%s" % (_PREVIEW, _FINAL), low):
        return None
    values: dict[str, Any] = {}
    unused: list = []
    text = words.Text(_limits(low, values, unused))
    frames(text, values)
    _size(text, values)
    for pattern in _SAMPLES:
        samples = text.take(pattern)
        if samples:
            values["samples"] = int(samples.group(1))
            break
    preview = text.take_all(_PREVIEW)
    final = text.take_all(_FINAL)
    if preview and not final:
        values["purpose"] = "preview"
    details = len(values) + bool(final)
    text.take_all(_WHEN)
    unused += _cameras(text)
    text.take_all(_FINE.pattern)
    rest = " ".join(text.rest.split())
    if not _is_an_order(low, rest, named, details, values):
        return None
    left = text.left(_ALSO)
    if len(left) > 4 and not details:
        return None                             # "render" and much else: more than an order for a render
    unused += [w for w in left if len(left) <= 2 or _LIKE_A_VALUE.search(w)]
    if unused:
        values["unused"] = tuple(dict.fromkeys(unused))
    return Order(values, left, rest)


def _is_an_order(low: str, rest: str, named: bool, details: int, values: dict) -> bool:
    if _LASTING.search(rest) or _NO.search(rest) or _LATER.search(rest) or _TELL_ME.search(low):
        return False
    if (_ASKED.match(low) or low.rstrip().endswith("?")) and not _POLITE.search(low):
        return False
    if _KICKS_OFF.fullmatch(low):
        return True
    if named:
        if _APART.search(rest) or not details and _TELLS.match(rest):
            return False
        return bool(_RENDERS.match(rest) or details and _THEN_RENDERS.search(" , " + rest) or
                    details >= 2 and re.search(r"\brender\b%s" % _NOT_THE_VERB, rest) and len(_ONLY_WORDS.findall(rest)) <= 6)
    if _OTHER_JOB.search(rest):
        return False
    # "final. 1001 to 1088. 2048x1152. 200 samples": no verb, and nothing else it could be.
    return ("frames" in values or "purpose" in values) and details >= 3 and bool(set(values) & {"samples", "resolution"})
