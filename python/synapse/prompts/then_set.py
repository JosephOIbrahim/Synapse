"""\"Is the rim too dark? If so raise it to 7": a check on a light, and the value it gets when that holds.

Such a line opens as a question and names no "exposure" beside its number, so a reader that looks for one of
the two takes it for a question, or for an order without a value. This one looks for the check, the light and
one number that is ordered. A word about another setting ("height", "roughness") or a unit, a step ("by 2"),
a "don't" and a remark ("I set it to 7") all end it. The model finds out whether the condition holds; this
only says which number was stated.
"""
from __future__ import annotations

import re

_N = r"(?:[-\u2212]|minus |negative )?(?:\d+(?:\.\d+)?|\.\d+)(?![\w%/:]|\.\d)"
_LIGHT = re.compile(r"\b(?:\w+_lights?\d*|(?:key|fill|rim|kicker|dome|sun|sky|hdri|moon|bounce|practicals?|backlight|spotlight|(?<!the )lamp|lights?(?! years?)|lighting)(?:_\w+|\d+)?)\b(?! (?:frames?|shot|setup))")
#: Another setting, another thing or a unit. With one of these the number may not be the light's level.
_OTHER = re.compile(
    r"\b(?:rough\w*|metal\w*|spec(?:ular)?|ior|bump map|normals?|displace\w*|opacity|alpha|transparen\w*|albedo|diffuse|emission|coat|sheen|"
    r"height|taller|shorter|rotat\w*|spin|angles?|degrees?|deg|aim\w*|tilt\w*|pan|position|translat\w*|units?|met(?:er|re)s?|cm|mm|m|ft|feet|inch(?:es)?|"
    r"closer|further|farther|distance|away|scale\w*|size\w*|bigger|smaller|larger|width|radius|length|spread|cone|penumbra|soft\w*|sharp\w*|blur\w*|focal|focus|"
    r"f-?stop|aperture|shutter|iso|camera|cam|lens|samples?|spp|noise|noisy|grain\w*|bounces|depth|resolution|res|pixels?|px|frames?|fps|seconds?|"
    r"intensity|intensities|multiplier|gain|gamma|kelvin|temp(?:erature)?|colou?r\w*|warm\w*|cool\w*|hue|saturat\w*|tint\w*|percent|"
    r"density|fog|volume|smoke|fire|flames?|sim|substeps?|viscosity|speed|velocity|count|copies|number of|seed|version|v\d+|take \d|"
    r"time|minutes?|hours?|days?|o'?clock|pm|am|x|y|z|rx|ry|rz|tx|ty|tz)\b")
_STEP = re.compile(r"\b(?:by|another|extra|plus) (?:about |around |like )?(?:a |an )?\.?\d|\bstops?\b|\bev\b|\bhalf\b|\bdouble\b|\btwice\b|\bnotch|\d\s*/\s*\d|\b(?:up|down) \.?\d|(?<![\w.])\+\d")
#: The words that open the condition, and what stands for it in the order.
_OPENS = r"(?:if|when(?:ever)?|once|unless|in case|should(?= (?:the|my|our|it|that|this)\b)|only if|only when|as long as|provided|assuming)"
_CONDITION = re.compile(r"\b%s\b|\?" % _OPENS)
_TIES = re.compile(r"\b(?:only )?(?:if|when|in case) (?:so|yes|yeah|yep|yup|not|no|true|needed|necessary|you (?:agree|think so|can|can't|see (?:it|that)(?: too)?)|(?:it|that|he|they)(?:'s| is| does| isn't| is not| doesn't| are| do)(?: not)?(?: (?:true|right|so|the case|then))?)"
                   r"(?=\s*(?:$|[,.;:!?\u2013\u2014-]|then\b|please\b|and\b|just\b|you\b|can\b|could\b|go\b|(?:set|put|raise|lower|lift|bring|push|pull|bump|boost|drop|dim|brighten|darken|take|turn|crank|dial|knock|ease|get|give|make|change|move|reduce|cut)\b))"
                   r"|\b(?:in that case|if that's so|or else)\b")
_VERB = (r"(?:set|put|raise|lower|lift|bring|push|pull|bump|boost|drop|dim|brighten|darken|take|turn|crank|dial|knock|ease|get|give|change|move|"
         r"reduce|increase|decrease|cut|nudge|tone|make|have|go|goes|want|need|restore|reset|return|kick|jump|call|lock|try|use|do|let|slam|park|leave)")
_FILLER = r"(?:exactly|exposure|an exposure of|a|like|about|around|roughly|say|level|brightness|maybe|a flat)"
_ORDERED = re.compile(
    r"\b(?:to|at|=|exposure|then|on)\s+(?:%(f)s )?(?P<a>%(n)s)|(?:->|=>|\u2192|=)\s*(?P<b>%(n)s)|"
    r"\b(?:make|give|call|put|set|want|need|do|go|use|try|leave|park)(?: (?:it|that|this|them|him|her|for|with|(?:the|my|our) [\w ]{1,20}?|\w+)){0,2}? (?:%(f)s )?(?P<c>%(n)s)|"
    r"^\W*(?:then |so |just |make (?:it|that) |ok |yes )*(?P<d>%(n)s)(?: (?:then|please|pls|will do|would do|is fine|works|instead|on (?:it|the \w+)))*\W*$|"
    r"(?P<e>%(n)s) (?:will do|would do|on (?:it|the \w+)|please|pls)\b|\bcrank (?:it )?to (?P<g>%(n)s)" % {"f": _FILLER, "n": _N})
_COMPARED = re.compile(r"\b(?:(?:under|below|above|over|than|past|exceeds?|between|near|within|already|still|currently|sitting|sits|reading|reads|is|are|was|be|it's|that's|isn't|equals?)(?: (?:at|on|set to|still|already|about|around|like|exactly|or))*) $")
_NOT_ORDERED = re.compile(r"\b(?:don't|dont|do not|never|not to|without|no need|instead of|rather than|nobody|hands off|leave (?:it|the \w+) (?:alone|be)|untouched)\b")
_LEFT = re.compile(r"\bleave (?:the |my |that |this )?\w+(?: light)? (?:alone|be|as)\b|\b(?:don't|dont|do not) (?:touch|change)\b")
#: "I set it to 7", "did you put it at 7", "she wants 7": told or asked.
_TOLD = re.compile(r"\b(?:i|we|he|she|they|someone|somebody|you|who|which|that)(?:'d|'ve| have| had| just| already| only| did)* (?:set|put|had|left|raised|lowered|made|got|changed|pushed|took|dropped|brought|bumped|used|went|was|were|tried)\b"
                   r"|\b(?:did|have|has|had|was|were) (?:you|i|we|he|she|they|it|someone|somebody|anyone|the \w+)\b|\b(?:because|cause it was|since i|yesterday|earlier|last (?:night|week)|this morning|used to)\b"
                   r"|\b(?!(?:you|that|which|it|this)\b)[a-z]+(?:'ll| will| might| may| am going to| are going to|'m going to| gonna| plan to)\b(?! do\b)")
_ASKS_ME = re.compile(r"\b(?:should|shall|can|could|do|would|must|may) (?:i|we)\b|\b(?:would|will|does|could) (?:setting|raising|putting|going|it|that|a|the \w+ at)\b[^.!?]*\d[^.!?]*\?")
_POLITE = re.compile(r"\b(?:can|could|would|will|mind) you\b|\bplease\b|\byou mind\b")
_CLAUSE = re.compile(r"[,;:!?]+|\.(?!\d)|\.{2,}|\s[-\u2013\u2014]+\s(?!\d)|\b(?:and|but)\b")


def value(text: str) -> "float | None":
    """The number a light's Exposure gets when the check in the line holds, or None for any other line.
    ``text`` is lower case, with single spaces."""
    text = text.replace("\u2019", "'").replace("\u2212", "-").strip()
    if not re.search(r"\d", text) or not _CONDITION.search(text) or not _LIGHT.search(text) or len(text) > 240:
        return None
    if _OTHER.search(text) or _STEP.search(text) or _TOLD.search(text) or _LEFT.search(text) or _ASKS_ME.search(text):
        return None
    found = set()
    for sentence in re.findall(r"(?:[^.!?]|\.(?=\d))+[.!?]*", text):
        for clause in _CLAUSE.split(_TIES.sub(" , ", sentence)):
            opens = re.search(r"\b%s\b" % _OPENS, clause)
            order, check = (clause[:opens.start()], clause[opens.start():]) if opens else (clause, "")
            for part, inside in ((order, False), (check, True)):
                for hit in _ORDERED.finditer(part.strip()):
                    name = hit.lastgroup
                    before = part.strip()[:hit.start(name)]
                    if _COMPARED.search(re.sub(r"\b%s $" % _FILLER, "", before)):
                        continue
                    if inside and not re.search(r"\b%s\b" % _VERB, before):     # "if the rim is at 5": what is checked
                        continue
                    if _NOT_ORDERED.search(before):
                        return None
                    if sentence.rstrip().endswith("?") and not _POLITE.search(sentence) and not _TIES.search(sentence):
                        if re.search(r"\b%s\b" % _VERB, before):
                            return None             # "is it too dark, or set it to 7?"
                        continue                    # "is the fill at 5?"
                    found.add(float(re.sub(r"minus |negative ", "-", hit[name])))
    return round(found.pop(), 4) if len(found) == 1 else None
