"""Whether a line tells something, or asks two things. Then no built-in answer about the scene is all of its answer.

"The key stays at 3" asks nothing, though it names a light and says that something doesn't change. "Which camera
does it use and at what size" asks twice, and an answer to one half leaves the artist waiting for the other. Such a
line goes to the model, which can say both, or say yes.

Only the words are looked at here, never the scene.
"""
from __future__ import annotations

import re

from . import dive_plain

_WH = r"(?:what|whats|what's|which|who|whos|who's|where|wheres|where's|why|whys|how|hows|when(?='?s? (?:is|are|was|were|does|do|did|has|have|can|could|would|will|should)\b)|when's|wats|wheres|wat|y)"
_AUX = (r"(?:might|may|shall|mind|is|are|was|were|does|do|did|has|have|can|could|would|will|should|isnt|isn't|arent|aren't|doesnt|doesn't|didnt|didn't|wont|won't|cant|can't|hasnt|hasn't|"
        r"any|anything|anyone|anybody)")
_LOOK = (r"(?:show|tell|find|check|trace|track|follow|list|see|look|give|get|explain|describe|identify|name|report|summari[sz]e|summary|sum|recap|draw|plot|read|walk|"
         r"analy[sz]e|dive|compare|measure|verify|catch|fill me|bring me|figure|work out|remind|help|inspect|audit|run|x-?ray|confirm|debug|diagnose)")
_LEAD = (r"(?:(?:hey|hi|hello|ok|okay|so|and|but|also|plus|or|then|now|please|pls|plz|just|quick|quickly|quick one|quick question|synapse|yo|um|uh|hmm|well|right|sorry|actually|wait|"
         r"maybe|btw|first|again|like|seriously|honestly|question|for real|out of curiosity|dumb question|random|to be clear|sanity check|again)\b[ ,:-]*)*")
_ASKS = re.compile(
    r"%s(?:(?:from|by|on|in|to|at|for|with|of) )?(?:%s\b(?! (?:i|we|you) (?:want|like|need|said|have|settled|agreed)\b)|%s\b(?! (?:not|n't)\b)|%s\b|"
    r"(?:do |did )?(?:you |u )?(?:know|happen to know)\b|(?:i|we|id|i'd|im|i'm|ive|i've)\b.{0,40}\b(?:to (?:know|see|find|understand|check|work out|figure)|wondering|wonder|curious|no idea|not sure|"
    r"(?:dont|don't|cant|can't) (?:know|see|get|tell|figure|find|understand|work out))\b|no (?:idea|clue)\b|wondering\b|curious\b|"
    r"(?:\w+ ){0,2}(?:source|status|progress|eta)\W*$|(?:the )?(?:source|origin|status|progress|eta|dependenc\w+|blast radius)\b|"
    r"(?:if|when|before|once|after|since|about to|gonna|going to|planning to|thinking of|with|on|for|in|from)\b.*\b(?:%s|will|would|does|do|is|are|can)\b(?! (?:i|we)\b)(?<!\bi do)(?=.*\w)(?:.*\b(?:break\w*|chang\w*|mov\w*|affect\w*|us(?:e|es|ing)|follow\w*|go(?:es)?|fall\w*|suffer\w*|update\w*|come\w*|set\w*|driv\w*|react\w*|lose|die\w*|recook\w*|cook\w*|matter\w*|notice|wrong|else)\b)|"
    r".*\b(?:will|would|does|do|is|are|did|has|can) (?:anything|anyone|anybody|something|any \w+)\b)" % (_LEAD, _WH, _AUX, _LOOK, _WH), re.I)
#: Where one part of a line ends. A point inside a number or a path is none.
_CUT = re.compile(r"[?!;:]+|,|\.+(?=\s|$)|\s[-\u2013\u2014]+\s|\u2014|\b(?:and|but|then|so|also|plus|or|as well as|along with|together with)\b|&", re.I)

_TOUCHED = dive_plain._TOUCHED
#: The artist did something and says what came of it.
_I_DID = re.compile(r"(?<!whatever )(?<!whatever else )(?<!no matter what )\b(?:i|ive|i've|im|i'm|we|we've|weve)\b(?: \w+){0,3}? %s\b|^\W*(?:%s)(?:ing|ed)?\b" % (_TOUCHED, _TOUCHED), re.I)
_NO_USE = re.compile(
    r"\bnothing(?:'s|s)? (?:\w+ ){0,2}?(?:happen|chang|mov|updat|differ|react|respond|show|appear|com|turn|bec[ao]m|went|go|got)\w*|\b(?:does|do|did|doing) (?:\w+ ){0,2}?nothing\b|"
    r"\b(?:any|no|zero|without) (?:\w+ )?(?:effect|difference|change|result|impact|reaction|response)\b|\bdo(?:ing)? (?:anything|a thing|squat|jack|shit)\b|"
    r"\b(?:isnt|isn't|arent|aren't|doesnt|doesn't|dont|don't|didnt|didn't|wont|won't|not|cant|can't) (?:\w+ ){0,2}?(?:work\w*|tak(?:e|ing) effect|respond\w*|react\w*|updat\w*|show\w*|stick\w*|affect\w*|register\w*|pick\w* up)\b|"
    r"\b(?:lights|does|do|changes|moves|drives|affects|adds|gives) nothing\b|\b(?:hasnt|hasn't|havent|haven't|didnt|didn't) (?:\w+ ){0,2}?(?:chang\w*|mov\w*|budg\w*|react\w*|updat\w*)\b|"
    r"\bsits there\b|\b(?:is|are|its|it's) (?:\w+ )?(?:there|on|at \S+|wired|connected|enabled)\b.*\b(?:but|yet|and)\b.*\b(?:still|stays?|no|not|nothing)\b|"
    r"\bignor(?:es|ed|ing)\b|\bstill (?:\w+ ){0,2}?(?:the same|identical|looks?|see\w*|gr[ae]y|black|white|flat|red|blue|green|dark|bright|warm|cold|cool|soft|sharp|rough|shiny|noisy|tiny|huge|too \w+)\b|\b(?:looks?|stays?|its|it's) (?:\w+ )?(?:the same|identical|unchanged)\b|\bdead\b|\buseless\b", re.I)
#: It is settled, or an order to leave it. A complaint says none of this.
_SETTLED = re.compile(
    r"\b(?:stay|stays|staying|remain|remains|keep|keeps|keeping|kept|leave|leaves|leaving|hold|holds|holding|lock|locks|locked|freeze|frozen|final|finali[sz]ed|approved|approves|signed off|sign[- ]off|"
    r"settled|decided|agreed|agree|confirmed|intentional|intentionally|on purpose|deliberate|deliberately|by design|never|always|forever|for good|permanent\w*|untouched|off limits|hands off|"
    r"from now on|from here on|going forward|no matter what|regardless|as is|as-is|sticks?|sticking|stuck with|set in stone|done with|call(?:ing)? (?:it|that|the \w+) done|good (?:as|where)|"
    r"we're (?:at|on|going|using|good|happy)|were (?:going with|good with|happy with)|going with|happy with|(?:client|supe|supervisor|director|lead|production|vfx sup\w*) (?:\w+ )?(?:want\w*|like\w*|love\w*|ask\w*|pick\w*|said|approved|signed|chose)|"
    r"(?:not|no longer) (?:\w+ )?(?:touching|changing|moving|redoing|going)|(?:dont|don't|do not|nobody|no one|no-one) (?:\w+ )?(?:touch\w*|chang\w*|mov\w*|mess\w*|edit\w*|alter\w*)|gets? touched|should(?:n't|nt)?|must|"
    r"(?:is|are) (?:fine|good|perfect|right|correct|spot on|ok|okay|done|great)\b|fyi|for the record|just so you know|heads up|note that|remember)\b", re.I)
#: A complaint even beside "stays": the thing is there, and the picture is as it was.
_DOES_NOTHING = re.compile(r"\bsits there\b|\b(?:is|are) (?:\w+ )?(?:there|on|wired|connected|enabled)\b.*\b(?:but|yet)\b", re.I)
#: Said of the days to come, or of a thing that is well: no complaint ends like this.
_FOR_GOOD = re.compile(r"\b(?:(?:i|we)(?:'?ve)? \w+(?:ed|t) nothing|unchanged\W+(?:please|pls|plz|thanks|thank)|again(?=\W*$)|not to be|from (?:now|here) on|no matter what|for (?:this|the) (?:shot|sequence|show|version|whole)|after (?:today|dailies|this|lunch|tonight|the review|final\w*)|final|approved|locked|signed off|passed(?: \w+)?|on purpose|intentional\w*|by design|"
                       r"(?:thats|that's|which is|and it's|and its|this is) (?:\w+ )?(?:fine|ok|okay|good|how|what|intended|meant|right|correct|expected|the (?:idea|point|plan))|meant to|supposed to|as (?:planned|intended|agreed)|should(?:n't|nt)?|must(?:n't|nt)?)\b", re.I)
_COPULA = re.compile(r"\b(?:is|are|was|were|'s|its|it's|thats|that's|we're|were|goes|sits|gets|got|does|has|have|had|matches|means|carries|drives|drive|feeds|lives|needs|wants|belongs|runs|comes|came|"
                     r"covers|uses|works|reads|handles|should|must|will|can|only)\b|\w'(?:s|re|ll)\b", re.I)


def _parts(line: str) -> list:
    """``(start, end, text)`` of the parts between commas, points and joining words."""
    out, at = [], 0
    for cut in [*_CUT.finditer(line), None]:
        end = cut.start() if cut else len(line)
        if line[at:end].strip():
            out.append((at, end, line[at:end].strip()))
        at = cut.end() if cut else end
    return out


_JUST_SO = re.compile(r"\b(?:just )?so (?:you|u|ya|we all|everyone) (?:know|knows)\b", re.I)


def asks(line: str) -> bool:
    """Whether any part of the line is a question, or tells SYNAPSE to look."""
    line = _JUST_SO.sub("fyi", line)
    return "?" in line or any(_ASKS.match(text) for _a, _b, text in _parts(line))


def settles(line: str) -> bool:
    """"The key stays at 3", "leave the seed alone": it is told, and nothing is asked."""
    if asks(line):
        return False
    if _FOR_GOOD.search(line):
        return True
    return bool(_SETTLED.search(line)) and not ((_I_DID.search(line) or _DOES_NOTHING.search(line)) and _NO_USE.search(line))


#: "The desk should be red" can still ask for the red. These can't.
_HOLDS = re.compile(r"\b(?:unchanged\W+(?:please|pls|plz|thanks|thank)|fyi|for the record|just so you know|heads up|spot on|rightly so|(?:as|how) (?:\w+ )?intended|(?:is|are|was|were) meant to be (?:on|off|there|that way|like (?:that|this)|so)|keeper|(?:it'?s|they'?re|that'?s|it is) (?:all )?done|as it is|as is|as-is|(?:i|we)(?:'?ve| have)? (?:already )?(?:done|finished)|(?:we|i)(?:'re|re|'m|m| are| am) (?:keeping|leaving|holding|sticking))\b|"
                    r"(?<!can't )(?<!cant )(?<!not )(?<!n't )(?<!wont )\b(?:stays?|staying|remains?|untouched|approved|signed off|settled|locked|hands off|off limits|no matter what|set in stone|intentional\w*|on purpose|call (?:it|that|the \w+) (?:done|final)|"
                    r"(?:is|are|its|it's|as) final|leave (?:it|that|this|the \w+) (?:alone|as|at|where|there|be)|(?:dont|don't|do not|nobody|no one|never) (?:\w+ )?(?:touch\w*|chang\w*|mov\w*|mess\w*|edit\w*|alter\w*))\b|"
                    r"^\W*(?:keep|leave) .*\b(?:at|on) -?[\d.]+", re.I)


#: "The desk is approved, now build the rig": there is work in it.
_MAKES = re.compile(_LEAD + r"(?:make|build|create|add|set ?up|put|give|generate|scatter|start|assign|apply|swap|do|new|(?:i|we) (?:want|need) (?:an?|some|three|proper|studio))\b", re.I)


#: "What are the lights set to": a question about how things are. No new setup answers it.
_HOW_IT_IS = re.compile(_LEAD + r"(?:(?:can|could|would|will) (?:you|u) )?(?:(?:what|which) (?:(?!(?:i|it|we|he|she|they|this|that|the|my|our)\b)\w+ ){0,2}?(?:is|are|was|were|does|do)\b|(?:whats|what's|who|whos|who's)\b|"
                        r"(?:where|why) (?:is|are|was|were|does|do|did)\b|how (?:many|much|big|long|bright|warm)\b|(?:summari[sz]e|describe|explain|compare)\b)", re.I)


def asks_how_it_is(line: str) -> bool:
    """A question about what is there already, with no order to make something beside it."""
    parts = [text for _a, _b, text in _parts(line)]
    return any(_HOW_IT_IS.match(text) for text in parts) and not any(_MAKES.match(text) for text in parts)


def holds(line: str) -> bool:
    """The line says that a thing is to stay as it is, whatever else could be built of its words."""
    return not asks(line) and bool(_HOLDS.search(line)) and not any(_MAKES.match(text) for _a, _b, text in _parts(line)) and not (_I_DID.search(line) and _NO_USE.search(line))


def states(line: str) -> bool:
    """The line only tells something. "I moved it and nothing changed" asks why, without the word."""
    if asks(line):
        return False
    if _FOR_GOOD.search(line) or _SETTLED.search(line):
        return settles(line)
    if _NO_USE.search(line) or _I_DID.search(line) and dive_plain._NULL.search(dive_plain.flat(line)):
        return False
    return bool(_COPULA.search(line))


#: "Sum up the scene and tell me how many samples": the second half wants one value.
COUNTS = re.compile(r"\b(?:and|also|plus|,)\W.*\b(?:how (?:many|much|long|big)|which|what (?:is )?(?:the )?\w+ (?:is|are))\b", re.I)
_JOIN = re.compile(r"(?:\b(?:and|also|plus|as well as|along with|together with)\b|&|\+)\s*", re.I)
#: What may follow "and" without asking for more: what came of it, thanks, a second verb for the same thing.
_NO_MORE = re.compile(r"\W*(?:$|(?:thanks|thank you|cheers|ta|ty|please|pls|why|so on|all that|stuff|such|everything|nothing|no|not|still|it|its|it's|yet|that)\b)", re.I)
_SECOND = re.compile(r"(?<!\w)(?:what|whats|what's|where|wheres|where's|who|whos|who's|why|how|which)\b", re.I)
#: "Tell me what", "no idea where", "it's what", "from which", "or what": the word belongs to the question before it.
_LEANS = re.compile(r"\b(?:tell|show|see|know|find|out|me|idea|clue|sure|wondering|wonder|check|understand|from|of|to|on|in|by|at|is|are|for|or|than|matter|figure|if|depends|exactly|explain|remember|about|with)\W*$", re.I)


#: "What breaks if i delete noise1 or tint_2": two nodes, and an answer names one.
_ANOTHER = re.compile(r"\b[oO][rR] (?:(?:the|my|on|in|at|of) )*(?=[\w/]*[A-Za-z_/])(?:/[\w/]+|[A-Za-z_]\w*[\d_]\w*|[A-Z][A-Z\d_]+)\b|"
                      r"\b(?:[A-Za-z]\w*[\d_]\w*|[A-Z][A-Z\d_]+) [oO][rR] (?!(?:not|so|what|something|anything|else)\b)(?:(?:the|my|on|in|at|of) )*[A-Za-z]\w+\W*$")
_WHO_ELSE = re.compile(_LEAD + r"(?:(?:where|wheres|where's|who|whos|who's|which|how (?:many|much|big|long))\b(?!.*\b(?:wrong|mistake)\b)|what(?:'?s| is) (?:the|my) .*\b(?:at|set to|value)\b)", re.I)


#: "Remind me", "any idea", "can you check": it asks for the answer to the rest.
_ONLY_ASKS = re.compile(_LEAD + r"(?:(?:can|could|would|will) (?:you|u) )?(?:(?:remind|tell|show|help)(?: me)?(?: out)?|explain|check(?: (?:it|that|this))?|any (?:idea|clue|ideas)|(?:do )?(?:you|u) know|look|see)\W*(?:please|pls|for me|quickly)?", re.I)
_INS_AND_OUTS = re.compile(r"\b(input|output)s? (?:and|&|or) (?:input|output)s?\b", re.I)


#: "What engine are we on, i need the samples too". "Render status and cache status".
_TOO = re.compile(r"\b(?:i|we) (?:also )?(?:need|want) (?:the|to)\b.*\b(?:too|also|as well)\b|\b(?:i|we) also (?:need|want)\b", re.I)
_TWO_STATES = re.compile(r"\b(status|progress|eta|source|origin)\b.*(?:\band\b|,|&|\bplus\b).*\b\1\b", re.I)


def asks_twice(line: str) -> bool:
    """Two questions, or one about two things. A first sentence that only tells doesn't count."""
    line = _TAIL_END.sub("", _CLARIFIES.sub("", _INS_AND_OUTS.sub(r"\1s", line)))
    parts = [p for p in _parts(line) if not _ONLY_ASKS.fullmatch(p[2])]
    asked = [n for n, (_a, _b, text) in enumerate(parts) if _ASKS.match(text)]
    if len(asked) > 1 and not all(_same_ask(parts[a][2], parts[b][2], line) for a, b in zip(asked, asked[1:])):
        return True
    if len(asked) < 2 and len([m for m in _SECOND.finditer(line) if not _LEANS.search(line[:m.start()])]) > 1:
        return True
    if _TOO.search(line) and asked or _TWO_STATES.search(line):
        return True
    if _ANOTHER.search(line) and (asked or "?" in line):
        return True
    if asked and _WHO_ELSE.match(parts[asked[0]][2]) and _NO_USE.search(line[:parts[asked[0]][0]]):
        return True                                 # "nothing moved, and where does it come from"
    first = parts[asked[0]][0] if asked else 0
    if not asked and not line.rstrip().endswith("?"):
        return False
    return any(join.start() > first and not _NO_MORE.match(line[join.end():]) and not _NO_USE.search(line[join.end():]) for join in _JOIN.finditer(line))


#: "Which node, i mean" and "is it driven, and by what" say the same question better.
_CLARIFIES = re.compile(r"[\s,.;?!-]*(?:\bwhich \w+,? )?\bi mean\b.*$", re.I)
_TAIL_END = re.compile(r"\W+(?:and|or)? ?(?:(?:from|by|to|on|in|with) )?(?:what|which|where|who|whom|how|why)(?: (?:node|one|exactly|then|if so))*\W*$", re.I)


#: "Is it safe to delete it, what would break" is one question, and so is "why is it there, where is it from".
_SAFE = re.compile(r"\b(?:safe|ok|okay|alright|fine) to\b|\b(?:can|could|may) i (?:\w+ )?(?:delete|remove|bin|bypass|rename|kill|change|move)\b|\b(?:if|before) i\b", re.I)
_BREAKS = re.compile(r"\b(?:break\w*|los(?:e|es|ing)|depend\w*|us(?:e|es|ing)|affect\w*|need\w*|fall\w*|rel(?:y|ies)|chang\w*|mov\w*|goes|go|else)\b", re.I)
_WHENCE = re.compile(r"\b(?:where|who|what)(?:'?s| is| does| did)? (?:it|this|that|they)?\b.*\b(?:from|set|sets|setting|put|puts|doing|did)\b", re.I)


#: Not about how near the camera comes.
_OFF_THE_PATH = re.compile(_LEAD + r"(?:how (?:high|tall|big|wide|heavy|many|long is the)|what(?:'?s| is| are)? (?:the )?(?:lens|focal|aperture|size|res\w*|fps|frame range)|who|why)\b", re.I)


def asks_past_the_path(line: str) -> bool:
    """"How near does the camera get, also how high is the desk": the picture of the path shows the first."""
    asked = [text for _a, _b, text in _parts(line) if _ASKS.match(text)]
    return len(asked) > 1 and any(_OFF_THE_PATH.match(text) for text in asked)


def _same_ask(one: str, two: str, line: str) -> bool:
    """"Check smoke_cache, is it up to date", "do you know what sets it": the first only opens the second."""
    if _SAFE.search(one) and _BREAKS.search(two) or _SAFE.search(two) and _BREAKS.search(one) or re.match(_LEAD + r"why (?:is|are) there\b", one, re.I) and _WHENCE.search(two):
        return True
    if re.match(r"(?:is|are|was|did|does|do|has|have) (?:it|this|that|they|those|these)\b", two, re.I) and re.search(r"\bor (?:\w+ )?" + re.escape(two[:12]), line, re.I):
        return True                                 # "does it come from somewhere or is it typed in"
    if re.search(r"\b(?:walk|talk|take|guide|run) me through (?:it|this|that)\b", two, re.I):
        return True
    if re.search(r"\b(?:cant|can't|dont|don't) (?:find|see|tell|know|figure|understand|get)\b(?: \w+){0,3}$", two, re.I):
        return True
    return bool(re.match(_LEAD + r"(?:(?:can|could|would|will|do|did) (?:you|we|i|u)\b|%s\b|(?:i|we|id|i'd|im|i'm)\b|no (?:idea|clue)|wondering|curious|know)" % _LOOK, one, re.I)) and len(one.split()) <= 6 and not _SECOND.search(one) and (
        len(one.split()) <= 3 or bool(re.search(r"\b(?:it|its|it's|this|that|they|them)\b", two, re.I)))
