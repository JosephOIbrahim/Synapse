"""Does a line ask what SYNAPSE thinks? "Should the rim be brighter?", "would it help to add a dome?"

Such a line gets an answer and at most an offer: nothing changes before a yes. "Could you make the
key softer?" is polite and still an order. A line that can be read both ways ("could the key be
softer?") counts as a question, since a change nobody asked for costs more than one extra yes. A
line that asks and also orders ("is it too dark? if so raise the key") is an order.
"""
from __future__ import annotations

import re

from synapse.prompts import then_set

_CONTEXT = re.compile(r"\A\[Context: [^\]\n]*\]\n")
_LONGEST = 600                      # a longer line holds something pasted

_FILLER = (r"(?:\W*(?:so|and|but|or|ok(?:ay)?|hey|hi|hm+|um+|uh+|well|now|also|because|honestly|actually|quick (?:one|question)|question|just|maybe|then|oh|yo|"
           r"lol|imo|tbh|real quick|no|yeah|yes|right now|wait|btw|either way|otherwise|regardless|kindly|in that case|if (?:you (?:think so|agree|do|say so)))\b[\s,:.-]*)*")
#: To say, look or judge: no change.
_SAYS = (r"(?:please |just |quickly |maybe |even |ever |still |really |honestly |rather )*(?:tell|explain|describe|check|look|see|find|show me|mind telling|list|say|think|reckon|call|consider|"
         r"recommend|suggest|advise|agree|expect|prefer|trust|worry|bother|believe|go (?:with|for|that|this|higher|lower|wider|tighter|warmer|cooler|darker|brighter)|"
         r"compare|judge|know|remind|confirm|be (?:happy|worried|ok|okay|tempted)|not\b|or\b|stick with|do (?:it|this|that) (?:differently|this way|that way|like))\b|(?:pick|choose)\W*$")
_VERB = (r"(?:set|change|update|edit|adjust|fix|repair|delete|remove|bypass|disable|enable|hide|unhide|move|rotate|scale|resize|raise|lower|increase|decrease|"
         r"brighten|darken|dim|soften|sharpen|rename|reset|turn|make|give|put|switch|use|assign|swap|replace|clear|add|keyframe|animate|bump|reduce|drop|tweak|"
         r"nudge|create|build|wire|connect|disconnect|unplug|plug|hook|copy|duplicate|merge|insert|apply|cook|render|save|export|load|import|reload|lock|unlock|"
         r"group|collapse|tidy|clean|undo|redo|revert|restore|run|start|stop|cache|do|go|try|let'?s|link|mute|flip|invert|double|halve|get|leave|keep|scatter|"
         r"place|throw|sprinkle|push|pull|match|align|cent(?:er|re)|aim|convert|bake|split|kill|dial|tone|boost|crank|shrink|grow|drag|take|pump|slide|spin|"
         r"bring|cut|trim|crop|fade|warm|cool|tint|paint|blur|smooth|subdivide|remesh|speed|slow|mix|loosen|up|stiffen|calm|tame|lighten|deepen|redo|freeze|kick|ditch|lose|nuke|wipe|swing|tilt|pan|zoom|spread|"
         r"stretch|bend|twist|widen|narrow|tighten|loosen|expand|extend|shorten|lengthen|thicken|thin|flatten|bevel|extrude|mirror|clone|toggle|lift|rough|"
         r"polish|shift|knock|yank|ease|pop|stick|drop|sort|have|open|select|light|colou?r|frame|call|name|point|mark|shape|layer|key|please|pls|yep|sure)")
#: "Light feels hot", "color is off": the noun, not the order.
_NOUN = r"(?! (?:is|are|was|looks?|feels?|seems?|reads?|too|kinda|a bit too|on (?:the|this|that)|in (?:the|this|that)|from)\b)"
_ORDER_START = re.compile(_FILLER + r"(?:%s\b%s|(?:i|we)(?:'d| would)? (?:want|need|like|love|prefer|rather)\b(?! to (?:know|understand|see|find|check)\b)|(?:lets|let us|go ahead)\b)" % (_VERB, _NOUN))
_ORDER = re.compile(
    r"\b(?:can|could|would|will|can't|couldn't|won't|wouldn't) (?:you|u|ya) (?!%(says)s)"
    r"|\b(?:can|could|can't|couldn't) we (?!(?!see\b|look\b)%(says)s|even\b|see (?:if|why|what|where|how|whether)\b|afford\b|trust\b|tell\b|use (?:fewer|less)\b)"
    r"|\b(?:please|pls|plz|go ahead|make it so|do it|sort it|fix it|just do (?:it|that|this))\b"
    r"|\bmind (?!you\b|telling\b)\w+ing\b|\bwhy (?:not|don't (?:you|we|u)|dont (?:you|we|u))\b|\bany (?:chance|way) (?:you|u|we|i|of|to|for)\b|\bany chance\W*$|\b(?:can|could) (?:the|this|that|my|our|all)\b[\w' ]* be (?!\w*(?:tired|limited|need|seed|blurred|red)\b)\w{3,}ed\b|\b(?:how|what) about\b"
    r"|\b(?:you|u|we) could\b|\b(?:are|were) you able\b"
    r"|\b(?:can|could) .*\b(?:(?:how|as|like|what) (?:it|they) (?:was|were)|back (?:to|how|where))\b"
    r"|\b(?:is|would) (?:it|there) (?:be )?(?:possible|ok|okay|alright|cool|any way|a way|any chance|too much to ask)\b(?= to (?!see\b|tell\b|know\b|check\b|find\b|look\b)| if (?:you|we)\b| for\b| you\b)"
    r"|\b(?:can|could|may) i (?:get|have|trouble you)\b|\b(?:i|we)(?: would|'d| really| just| do)* (?:want|need|love|like)\b(?= (?:it|them|that|this|the|a|an|more|less|to (?:%(verb)s))\b)"
    r"|\bif (?:it|they|that|those|these)(?:'s|'re| is| are) [\w ]+, (?=\w)|\bif (?:so|yes|yeah|not|it (?:is|does|isn't|doesn't)|they (?:are|do)|that's the case|needed)\b(?! (?:why|how|what|should|would|is|does|which)\b)"
    % {"says": _SAYS, "verb": _VERB}, re.I)
#: "And fix it", "then raise it", after a question that isn't about doing so.
_AND_DO = re.compile(r"\b(?:and|then|but|so|or|think so|reckon so) (?:then |just |also |please )*(?!do (?:you|they|the|i|we|these|those|all|my|any)\b|have (?:you|they|the|i|we)\b|(?:slow|light|dim|warm|cool|thin|flat|narrow|open|smooth|loosen up|key|frame|layer|color)\W*$|slow\b)%s\b%s" % (_VERB, _NOUN))
#: These hold for all that follows: "should I drop the key and add a dome".
_ABOUT_DOING = re.compile(_FILLER + r"(?:should|shouldn't|would|wouldn't|(?:do|don't) (?:you|we)|is it (?:\w+ )?(?:worth|better|smart|wise|cleaner|safe|bad|good|ok|okay|dumb|silly|faster|cheaper|easier)|"
                          r"does it (?:make sense|help|hurt|matter)|(?:i )?wonder|wondering|not sure|i'm not sure|curious|torn|undecided|debating)\b")
_WHAT_YOU_THINK = (r"(?:right|yes|yeah|no|ok|okay|agreed?|thoughts|opinions?|ideas|you agree|(?:do|don't|dont) you (?:think|agree|reckon)|what (?:do|would) (?:you|u|ya) (?:think|reckon|say|do)|"
                   r"what's your (?:take|view|opinion|call)|your (?:take|call|view|opinion)|or (?:is (?:it|that) )?(?:just |only )?me|or (?:no|not)|you think|(?:is|are|does|do|was)(?:n't|nt)? (?:it|they|that|this)|"
                   r"normal|too much|overkill|worth it|good or \w+|yay or nay|yes or no|am i (?:wrong|crazy|imagining \w+)|tell me (?:i'm wrong|honestly))")
_TAG = re.compile(r"\b" + _WHAT_YOU_THINK + r"\W*$")
_SHORT = ("yes", "yeah", "no", "ok", "okay", "right", "normal")
_ASKS = re.compile(
    _FILLER + r"(?:"
    r"(?:should|shouldn't|shouldnt|shall|would|wouldn't|wouldnt|might|could|couldn't|couldnt|can|can't|is|isn't|isnt|are|aren't|arent|was|does|doesn't|doesnt|did|didn't|has|am i|will) (?!be\b|use\b|do with\b|(?:really |absolutely |also |so |just |still )*(?:love|like|prefer|appreciate|kill for|(?:want|need|fancy)(?! to)) (?!to (?:know|see (?:if|why|what|how|whether)|hear|understand|find out|check|learn|ask|discuss|talk|understand|compare)\b|(?:(?:your|some|a|an|any|more|another|second|honest|quick|outside|professional) )*(?:thoughts?|opinions?|feedback|advice|input|suggestions?|ideas?|explanation|critique|guidance|tips|recommendations?)\b|your (?:take|views?|read|notes|eyes?)\b|(?:it|that|this|they|these|those)\b)|do (?:a|an|some)\b(?!.*\?))\w"
    r"|do (?:you|u|we|i|they|these|those|the|my|our|all|any|both)\b|don't you\b|dont you\b|have (?:i|we|you)\b"
    r"|(?:i )?wonder(?:ing)?\b|(?:i'm |im |i am )?(?:not (?:sure|convinced|certain|sold)|unsure|torn|curious|undecided|debating|on the fence|worried)\b|i can't (?:tell|decide)\b|i cant (?:tell|decide)\b|"
    r"i (?:feel|guess|suspect)\b|(?:my )?gut (?:says|feeling)\b|(?:it )?feels like\b|(?:what|how) (?:do|would|should) (?:you|u|we|i)\b|what's (?:your|better|best)\b|which\b|any (?:thoughts|opinion|reason|chance (?!you\b|we\b|i\b|of\b|to\b|for\b))\b|(?:you|u) (?:think|reckon)\b|(?:overall|dose)\b.*(?:\?|\bor\b)|thoughts\b|"
    r"(?:would it|does it) (?:help|hurt|make sense)\b|(?:better|worth|smart|ok|okay|fine|good idea|bad idea|overkill) (?:to|if|with|or|as|for|\w+ing)\b.*\?|(?:too|enough) .*\?"
    r")")
#: "It should be blue": said of the scene, and asked for.
_SHOULD_BE = re.compile(r"\b(?:should|must|has to|have to|needs? to|ought to) (?:be|have|go|look|get|come|sit|read)\b")
#: "Could the size be 4?" gives the value, so it is an order. "Should it be 4?" asks.
_GIVES_IT = re.compile(_FILLER + r"(?:can|could|may) (?!i\b|we\b|you\b).*\b(?:be|go|sit|use|have|get|come|match|look|read|spin|turn|move|start|end|run|show)\b")
_A_VALUE = re.compile(r"(?<![\w.])-?(?:\d+(?:\.\d+)?|\.\d+)(?!\w*_)")
#: "Tame it", "back it out": an order, whatever the verb.
_DO_IT = re.compile(_FILLER + r"(?!(?:is|was|does|did|has|will|can|would|should|could|makes?|made|not|like|think|thinking|leave|if|for|with|on|about|of|than|as|to|because|that|this|what|why|how|when|do|does|don't|dont|are|am|find|see|check|show|list|summari[sz]e|explain|describe|hows|whats|how's|what's|wheres|where's|say|tell|know|hope|guess|read|reads|looks?|feels?|and|or|but|so|either|does|maybe|perhaps|part|half|because|since|when|unless|leaving|keeping|\w+ing)\b)"
                              r"[a-z]+ (?:it|them|em|that one|this one)\b(?! (?:is|was|looks?|feels?|does|did|has|will|would|could|should)\b)")
#: "Smart or weird", "good or gross?" at the end.
_THIS_OR_THAT = re.compile(r"(?:,|\?|\.|\bis (?:it|that|this)\b|\blooks?\b|\bfeels?\b)[\w' ]* or (?:just |too |kinda |is it )*\w+\W*$")
#: "That noise in the corners, overdone?"
_OF_A_THING = re.compile(_FILLER + r"(?:the|that|this|my|our|these|those|\w+ing)\b.*(?:,|\b(?:is|are|looks?|feels?|reads?|seems?)\b)")
#: "How would you set it up", "how can I get it softer": the way is asked for.
_HOW_TO = re.compile(r"\bhow (?:do|does|did|can|could|would|should|to) (?:i|we|you|u|one)\b")
_CAN_IT = re.compile(_FILLER + r"(?:can|could|may)\b")
#: Said so in words.
_NOT_AN_ORDER = re.compile(r"\b(?:not (?:asking|telling) (?:you|u)|(?:don't|dont|do not) (?:do|change|touch) (?:it|anything|that|this)|just (?:asking|curious|wondering)|(?:not|nothing) (?:an order|yet))\b|"
                           r"\bwould (?:you|u) (?!.*\b(?:please|for me)\b).*\b(?:differently|or|instead of)\b")
_HAS_A_VERB = re.compile(r"\b(?:is|are|was|were|be|been|am|has|have|had|does|do|did|works?|looks?|seems?|feels?|shows?|says?|keeps?|gets?|goes|thought|think|know|see|saw|reads?|makes?|"
                         r"sits?|stands?|comes?|needs|wants|likes|thinks|\w+ed|\w+n't|isnt|dont|doesnt)\b|\w'(?:s|m|ve|re)\b(?! thinking)|^\W*(?:it|they|he|she) \w+")
_ASIDE = re.compile(r"\W*(?:thanks?\b.*|thx\b.*|sorry\b.*|just (?:asking|curious|wondering|a thought)\b.*|no rush\b.*|not urgent\b.*|nothing|no|idk|imo|tbh|hm+)\W*")
_SENTENCE = re.compile(r"(?<=[?!])\s*|\.(?=\s|$)\s*|[;\n]+\s*|\s-+\s|\s*[\u2013\u2014]+\s*|\.{2,}\s*")


def _read(line: str) -> str:
    """"asks", "orders", or "" where it isn't clear."""
    text = _CONTEXT.sub("", line or "").strip().lower().replace("\u2019", "'")
    if not text or len(text) > _LONGEST or "`" in text:
        return ""
    if then_set.value(" ".join(text.split())) is not None:       # "check the rim, if it's under 7 set it to 7"
        return "orders"
    if _ORDER.search(_HOW_TO.sub(" ", text)) and not _NOT_AN_ORDER.search(text):
        return "orders"
    asked = unclear = False
    for sentence in (s.strip() for s in _SENTENCE.split(text)):
        if not re.search(r"\w", sentence):
            continue
        parts = [p for p in re.split(r"\s*[,:]\s+", sentence) if re.search(r"\w", p)]
        mine = (_TAG.search(sentence) and (sentence.endswith("?") or len(parts) > 1 and _TAG.match(parts[-1]) and parts[-1] not in _SHORT)
                or any(_ASKS.match(p) for p in parts) or _THIS_OR_THAT.search(sentence) or sentence.endswith("?") and _OF_A_THING.match(sentence))
        if any(_GIVES_IT.match(p) for p in parts) and _A_VALUE.search(text) or any((_ORDER_START.match(p) or _DO_IT.match(p)) and not _ASKS.match(p) for p in parts):
            return "orders"
        if not _ABOUT_DOING.match(sentence) and _AND_DO.search(sentence):
            return "orders"
        if not mine and not sentence.endswith("?"):
            if _SHOULD_BE.search(sentence) or asked and not _HAS_A_VERB.search(sentence) and not _ASIDE.fullmatch(sentence):
                unclear = True
        asked = asked or bool(mine)
    return "asks" if asked and not unclear else ""


def asks(line: str) -> bool:
    """The line asks for an opinion, and nothing in it is an order. When unsure whether anything is asked, False."""
    return _read(line) == "asks"


def both_ways(line: str) -> bool:
    """"Could the key be softer?" can also be a polite order, so the step may be offered at once."""
    return asks(line) and bool(_CAN_IT.match(_CONTEXT.sub("", line).strip().lower()))


def orders(line: str) -> bool:
    """A part of the line is an order, whatever else it asks: "is it too dark, loosen it if you think so"."""
    return _read(line) == "orders"
