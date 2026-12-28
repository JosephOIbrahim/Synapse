"""A question about what was decided for one thing: "what did we decide about the key?"

The whole list has its own reader (decisions.py). Words only: no scene, no store, no model.
``read``  -> the words that name the thing and how sure it is, or None when the line asks something else.
``match`` -> the decisions that fit those words, and how well.

Two things count: how the line asks, and whether a saved decision has its words. A decision is given
in code only when it covers every word of the question that says something. A line that is surely
about a decision is else told from the record that none names all of it. Any other question ("how
many samples for finals?", "how strong is the fill in shot 20?") stays the model's, and it is told
what was decided.
"""
from __future__ import annotations

import re
from typing import NamedTuple, Optional

from synapse.prompts.decisions import _ORDER, _any, fold, mentions, without_whose

_LONGEST = 200
SURE, MAYBE, OPEN = "sure", "maybe", "open"

_CLEAR = r"(?:decided?|agreed?|settled?|sign(?:ed)?(?: \w+)? ?off|land(?:ed)?(?= on)|end(?:ed)? up|come to an agreement|made (?:the|a|our) (?:call|decision))"
_LOOSE = (r"(?:lock(?:ed)?(?: in| down)?|approved?|commit(?:ted)? to|cho(?:ose|se|sen)|pick(?:ed)?|ruled?|sa(?:y|id)|told|want(?:ed)?|ask(?:ed)?(?: for)?|insist(?:ed)?(?: on)?|"
          r"go(?:ne)? (?:with|for)|went (?:with|for)|going (?:with|for)|agree|drop(?:ped)?|set|call|land(?:ed)?|stick(?:ing)? (?:with|to))")
_TEAM = (r"(?:the )?(?:\w+ )?(?:client|director|sup|supervisor|dp|team|producer|production|lead|editorial|editor|comp|lighting|layout|lookdev|artist|td)")
_WE = r"(?:we|they|i|anyone|anybody|someone|somebody|%s)" % _TEAM
_OPENS = (r"^(?:(?:ok|okay|so|hey|hi|and|also|now|wait|sorry|um|quick (?:question|one|check)|just checking|remind me(?: again)?|can you (?:tell|remind) me|could you (?:tell|remind) me|"
          r"tell me|do you (?:know|remember)|(?:im |i am )?(?:not sure|cant remember|cannot remember|dont remember|forgot|unsure)|i (?:forget|forgot|cant remember|cannot remember|dont remember|dont know)|any idea)\b[\s,.:-]*)*")
_WH = r"(?:what|whats|which|who|whos|whose|when|why|whys|where|wheres|how|hows)\b"
_ASKING = _any(_OPENS + _WH, _OPENS + r"(?:did|have|has|had|didnt|havent|are|is|was|were|arent|isnt|wasnt|do|does|any)\b", r"\?\W*$", r"\bremind me\b",
               r"^(?:i |im |i am )?(?:not sure|cant remember|cannot remember|dont remember|forgot|forget)\b",
               r"\b(?:right|yeah|yes|no|correct|again|or not)\W*$", r", ?(?:what|which|who|how|where|when)\b")

_SURE = _any(
    _OPENS + _WH + r".*\b(?:did|have|had|has|was|were) (?:%s )(?:\w+ ){0,4}?%s\b" % (_WE, _CLEAR),
    _OPENS + _WH + r"(?: \w+){0,6} (?:we|they|%s) (?:\w+ ){0,2}?%s\b" % (_TEAM, _CLEAR),
    _OPENS + r"(?:who|what (?:was|were|is)) %s\b" % _CLEAR,
    _OPENS + r"(?:did|have|has|had|didnt|havent) %s (?:\w+ ){0,3}?%s\b" % (_WE, _CLEAR),
    _OPENS + r"(?:%s|is there|was there|are there|do we have|have we got|any|show me|give me|read me|find)\b.*\b(?:decisions?|agreements?)\b.*\b(?:about|on|for|regarding|around)\b" % _WH,
    r"\bwhat (?:was|were|is|did) (?:the call|we (?:say|agree|decide|settle))\b|\b(?:where|what) did we (?:land|end up|settle|say)\b|\bwhere (?:we|did we) (?:landed|ended up|land|end up)\b|\bwhose? (?:call|decision) (?:was|is)\b|\bwhos call (?:was|is)\b|\bwho made the\b.*\bcall\b",
    r"\bwhat (?:was|were|is) the (?:calls?|verdict|ruling)\b|\b(?:what|who|when|how|was|were|has|is) (?:\w+ ){0,2}(?:was |were |been |anything |something |that |it |this )(?:ever |already )?(?:agreed|decided|settled|ruled|discussed)\b",
    r"\b(?:at|to|in|on|by|for) (?:what|which) \w+ (?:did|do|have|had) we (?:\w+ )?(?:say|agree|decide|settle)\b|\bon record\b.*\b(?:for|about|on)\b",
    r"\b(?:we|that was|was) agreed (?:was|is) (?:what|which|how)\b|, did we (?:agree|decide|settle|say)\b",
)
_MAYBE = _any(
    _OPENS + _WH + r".*\b(?:did|have|had|has|was|were|are) (?:%s )(?:\w+ ){0,3}?%s\b" % (_WE, _LOOSE),
    _OPENS + r"(?:who|whos)\b (?:\w+ ){0,2}?%s\b" % _LOOSE,
    _OPENS + r"(?:did|have|has|had|didnt|havent) %s (?:\w+ ){0,3}?%s\b" % (_WE, _LOOSE),
    _OPENS + r"(?:%s|is there|do we have|have we got|any)\b.*\b(?:rules?|rulings?|calls?|conventions?|spec|policy)\b" % _WH,
    r"\b(?:supposed|meant) to\b|\bby agreement\b|\bon this (?:show|job|project|one)\b|\bfor this (?:show|job|project)\b",
    r"\bare we (?:still |going |doing |using |on |all )|\bwe (?:still )?(?:going with|on)\b",
    r"\bdid we (?:say|want|go|pick|choose)\b|\bwas (?:chosen|picked|approved)\b|\bwe (?:said|wanted|chose|picked|locked)\b",
    r"\bhow (?:[\w-]+ )+?should\b",                                              # "how hot should the key be"
    # The thing first: "skin roughness, where did that end up?"
    r"[,:] ?(?:where|what|which(?: \w+)?) (?:did|have) (?:we|that|it|they) (?:\w+ )?(?:%s|%s)\W*$" % (_CLEAR, _LOOSE),
    r"\bwas (?:it )?[\w.]*\d[\w.]*\b.*(?:\?|\bright\b|\byeah\b|\byes\b|\bagain\b|$)|\d[\w.]*,? (?:right|yeah|correct)\b",
)
#: "Sample count we agreed for final frames": the thing alone, and no value. It asks.
_NAMES_IT = re.compile(r"^(?:the )?(?:[a-z][\w./-]* ){1,6}(?:that )?we (?:\w+ )?(?:agreed|settled|decided|locked in|landed|chose|picked|signed off)(?: (?:on|to|upon))?"
                       r"(?: (?:for|on|in) (?:the |our |this )?(?:[a-z][\w/-]* ?){1,4}|, ?[a-z ]+)?\W*$")
#: Another show, a choice still to make, work to do, the scene as it is, SYNAPSE's own doing: not this.
_NOT = _any(
    r"\b(?:last|previous|other|old|next|another) (?:show|job|project|film|gig|time|season|shot|studio)\b|\bthe sequel\b",
    r"\b(?:should(?! have| be\b)|shall|lets|help (?:me|us)|havent (?:we )?decided yet|to decide|still deciding|would you|can i|could i|gonna)\b",
    r"\b(?:did|have|had|do|are|were|would|will|can) you\b(?! (?:know|remember|remind|tell))|\byou (?:\w+ )?(?:decided?|chose|choose|picked?|locked|set|made|named|used|changed)\b",
    r"\b(?:and|then|so|but|now) (?:then |please |now |also )?(?:set|make|put|change|move|apply|render(?! (?:in|at|on|with))|add|use|fix|build|match|check|compare|go back|bring|update|create|delete|turn|reset|restore|keep)\b",
    r"\b(?:rule of thumb|rule of thirds|override|error|warning|crash\w*|bug|houdini|file lock|locked asset|hda|license|asset database|plugin)\b",
    r"\b(?:right now|currently|at the moment|at present|just now|presently|as it is now|so slow|selected|visible|viewport)\b",
    r"\b(?:yesterday|last night|overnight|this morning|earlier today|so long|how long did|how big|did .* (?:finish|arrive))\b",
    r"\bhow (?:do|does|can|could|would|to|come my|big|long did)\b(?! we (?:name|call|label|deliver|version))|\bwhat (?:does|do|happens|is an?)\b(?! we)|\bin general\b|\bwhat should\b",
    r"\b(?:wont|doesnt|isnt working|not working|looking (?:black|wrong|weird)|exploding|keeps?|broken|missing|washed out|whats wrong)\b",
    r"^%s(?:is|are|was) (?:the |my |this |that |our )?(?:\w+ ){1,4}(?:locked|selected|connected|loaded|cooked|approved)\b" % r"(?:hey |so |ok )*",
)
#: Plain questions that the words above would turn away: what one thing here should be or looks like.
_WANTED = re.compile(_OPENS + r"(?:how (?!should\b)(?:[\w-]+ ){1,4}?should (?=(?:the|this|that|these|those|our|its|my) )|"
                     r"what (?:do|does) (?=(?:the|our) [\w -]+? (?:look like|get \w+)\b)|what should (?=(?:the|our) |we (?:send|give|hand|name|call|deliver|ship)\b)|"
                     r"how big (?=is (?:a|an|one) [\w-]+ (?:in|on) our\b))")
#: "Do the bulbs cast shadows?" asks. It only starts like an order.
_DOES = re.compile(r"^do (?:the|our|these|those) (?:[\w-]+ ){0,3}?[\w-]+s (?:still )?(?:cast|have|get|use|need|keep|show|carry|go|come|render|look)\b.*\?\W*$")
_WORDY = r"""a an the of for on in to at by with about regarding around as and or if is are was were be been do does did doing done has have had we they i you our my your us
it its that this these those there here what whats which who whos whose when why whys where wheres how hows much many any anything something thing things ok okay so hey hi also now wait sorry um
quick question remind me again can could tell know remember show give read find not no yet already ever exactly actually finally really just please sure forget forgot cant cannot dont unsure idea
decide decided decision decisions agree agreed agreement agreements settle settled lock locked sign signed off approve approved commit committed end ended
choose chose chosen choice pick picked rule ruled rules ruling rulings land landed up all everyone anyone anybody someone somebody team today yesterday earlier before
value setting settings setup supposed meant scene job project got nothing said say told want wanted wants ask asked call called go going went gone with use using used still right yeah yes correct
one ones kept keep stuff handing over us their his her them then than too kind sort like get let see made make come came own should would will may might must shall per each both
only never always every very bit way size type number amount count be being since from into out onto""".split()
_FILLER = frozenset(_WORDY) - {"count"}
#: Words of the asking that say nothing about the thing: "how often", "what did we set the key to".
_ASKS_HOW = re.compile(r"(?<=\bhow )often\b|(?<=\bdid we )(?:set|put)\b|(?<=\bhave we )(?:set|put)\b")
#: Words that artists use for one setting or thing. The first is what they are compared as.
_SAME = {w: row[0] for row in (
    ("focal", "lens", "lenses", "focallength", "mm"), ("exposure", "brightness", "bright", "stops", "stop", "intensity", "hot", "hotter"),
    ("camera", "cam", "shotcam"), ("color", "colour", "colors", "colours", "tint"), ("rough", "roughness"),
    ("dome", "sky", "hdri", "hdr", "env", "environment"), ("sample", "samples", "sampling", "spp"), ("resolution", "res", "rez", "texure", "dimensions"),
    ("cache", "caches", "caching", "cached", "cashe", "cach"), ("texture", "textures", "maps", "map", "texure"), ("final", "finals"),
    ("explosion", "boom", "fireball", "blast"), ("render", "renders", "rendering", "renderer", "rendered"), ("background", "bg"),
    ("deliver", "delivery", "delivering", "delivered", "deliverable", "deliverables", "handoff"), ("name", "naming", "names", "named"),
    ("cloth", "clothes", "fabric", "vellum"), ("simulation", "sim", "sims", "simulations", "simulated", "simming"), ("gpu", "xpu"), ("fps", "framerate"),
    ("material", "shader", "finish", "paint"), ("car", "vehicle"), ("aces", "acescg"), ("folder", "directory", "location", "path")) for w in row}


class Asked(NamedTuple):
    words: frozenset
    how: str            # SURE, MAYBE or OPEN


def _words(text: str) -> set:
    low = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=\d)(?=mm\b)|_", " ", text or "")
    out = set()
    for word in re.findall(r"\d*\.?\d+[a-z]*|[^\W_]+", re.sub(r"\bfocal[ -]length\b", "focal", fold(low))):
        word = "0" + word if word.startswith(".") else word
        if word in _FILLER or (len(word) == 1 and not word.isdigit()):
            continue
        same = _SAME.get(word)
        if same is None and len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            same = _SAME.get(word[:-1], word[:-1])
        out.add(same or word)
    return out


def asks(line: str) -> bool:
    """A question in form, also with no question mark. It never states a decision."""
    low = fold(line).strip()
    if (_NAMES_IT.match(low) and not _ORDER.match(low)) or re.search(r"\bremind me\W*$", low):
        return True
    opens = re.match(_OPENS + r"(?:whats|which|who|whos|whys?|wheres?|how (?:many|much)|(?:did|do|are|have|has|didnt|havent) (?:we|they|anyone)|what (?:did|was|were|is|are|do|have)|when (?:did|was)|(?:is|was|were) (?:it|there|anything)|any (?:reason|word|decision|agreement|idea|record)|"
                     r"i (?:forget|forgot|cant remember|dont remember)|(?:im |i am )?not sure (?:what|which|who|where|how))\b", low)
    return bool(opens) or bool(_SURE.search(low) and re.search(r"(?:[,.:]| -|\bfor|\bon) (?:what|which|how many|who|where) (?:\w+ ){0,3}?(?:did|was|were|is|are|do) (?:we|it|they|the)\b", low))


_AS_BEFORE = re.compile(r"\b(?:what|whatever|where|like|the \w+(?: \w+)?) (?:we|the \w+) (?:\w+ )?(?:agreed|decided|settled|said|signed off|approved|picked|chose)\b(?: (?:on|to|for|earlier|before))*\W*$")


def leans(line: str) -> bool:
    """"Set it to what we agreed": work after an earlier decision, and no new one."""
    low = fold(line).strip()
    return bool(_ORDER.match(low) and _AS_BEFORE.search(low)) or mentions(without_whose(line))


_ASKS_WITHIN = re.compile(
    r"\?|\b(?:did|do|does|are|were|was|is|have|has|had) (?:we|they|it|that|there|anyone|anybody|someone|the \w+ (?:\w+ )?(?:ever |already )?(?:say|decide|agree|approve|pick|want|settle|sign))\b|"
    r"^\W*(?:(?:so|ok|okay|hey|wait|and|but|um|sorry|quick one|quick question|remind me)\W+)*(?:what|whats|which|who|whos|whose|when|whens|why|where|wheres|how|is|are|was|were|did|do|does|has|have|had|any|remind)\b|"
    r"(?<!thats )\b(?:what|which(?: \w+)?|who|how(?: (?!we\b)\w+)?|where|why|when) (?:did|was|were|do|does|has|have)\b|(?:[,.;:]| -) ?(?:what|whats|which|who|whos|whose|how|where|wheres|why|when did)\b|"
    r"\b(?:forget|forgot|remember|recall|wonder|wondering|not sure|unsure|no idea|curious|know|check|confirm|tell me) (?:\w+ ){0,2}?(?:what|which|who|whose|how|where|why|when|if|whether)\b|"
    r"\b(?:right|yeah|yes|correct|or not|or no|or was it|or is it|isnt it|wasnt it|didnt we|arent we|or something(?: else)?)\W*$")


_PLEASE = re.compile(r"\b(?:can|could|would|will) (?:you|we)\b[^?]*\??")


def may_ask(line: str) -> bool:
    """Has a question somewhere in it: too little to say that it is one, enough not to save it unasked.
    "Can you drop the fill to 0.4?" only asks for work."""
    return bool(_ASKS_WITHIN.search(_PLEASE.sub(" ", fold(line))))


def read(line: str) -> Optional[Asked]:
    low = fold(line).strip()
    wanted = _WANTED.match(low)
    if not low or len(low) > _LONGEST or "\n" in (line or "").strip() or _NOT.search(low[wanted.end():] if wanted else low):
        return None
    if (_ORDER.match(low) and not _DOES.match(low)) or mentions(line):     # "set it to what we agreed": work, and the model needs the decision for it
        how = OPEN if leans(line) else None
    elif _SURE.search(low) or _NAMES_IT.match(low):
        how = SURE
    elif _ASKING.search(low) or asks(line):
        how = MAYBE if _MAYBE.search(low) else OPEN
    else:
        how = None
    if how is None:
        return None
    words = _words(_ASKS_HOW.sub(" ", low))
    return Asked(frozenset(words), how) if words else None


def why(line: str) -> bool:
    return bool(re.search(r"\b(?:why|how come|reason)\b", fold(line)))


class Match(NamedTuple):
    rows: list
    share: float        # of the question's words, what the decisions have. One is a full match
    count: int


def match(words, rows: list) -> Match:
    """``rows``: (what the artist can call it by, the decision). The best first. A question about
    two things ("the key and the dome") gets the best for each."""
    have = [(_words(text), row) for text, row in rows]
    left, found, count = set(words), [], 0
    while left and len(found) < 3:
        best = max((len(left & w) for w, _ in have), default=0)
        if not best or (found and best < 2 and len(left) > 1):
            break
        level = [(w, row) for w, row in have if len(left & w) == best and row not in found]
        if len(level) > 3 and best == 1 and len(words) > 1:
            break                                   # one common word, such as "render": says little
        found += [row for _, row in level]
        took = set().union(*(w for w, _ in level)) & left
        count += len(took)
        left -= took
    return Match(found, count / len(words) if words else 0.0, count)


# -- what artists call things -----------------------------------------------------------

#: A property: how a question asks for it, and how a decision or its setting names it.
_PROPERTIES = tuple((re.compile(r"\b(?:%s)\b" % asked), re.compile(kept)) for asked, kept in (
    (r"strong|strength|hot|bright|brightness|power|dim", r"exposure|intensity"),
    (r"colou?r|tint|hue|warm|cool|kelvin|temperature", r"colou?r|temperature|kelvin|tint"),
    (r"shiny|shine|gloss\w*|matte|satin|rough", r"rough"),
    (r"metallic|metalness", r"metal"),
    (r"lens|focal(?:[ -]?length)?|(?:what|which)(?: length)? glass|(?:tighter|wider|longer) glass", r"focal|lens|\d ?mm\b"),
    (r"blur\w*|bokeh|depth of field|dof|aperture|f ?stop", r"f ?stop|fstop|aperture|\bf/?\d"),
    (r"clean|noise|noisy|grain\w*", r"sampl|\bspp\b|denois"),
    (r"big|large|wide|tall|size|pixels?", r"resolution|\bres[xy]?\b|\d{3,5} ?(?:x|by|wide)\b"),
    (r"frame ?rate|fps|per second|frames a second", r"\bfps\b|frame ?rate|frames a second"),
    (r"format|file type", r"\bexr\b|\bpng\b|\btiff?\b|format|\bjpe?g\b"),
    (r"renderer|engine|gpu|cpu", r"engine|karma|\bxpu\b|\bcpu\b|\bgpu\b"),
    (r"folder|disk|saved to", r"folder|disk|directory|path"),
))
#: A thing: how a question calls it, what its node is named, and the settings only its type has.
_THINGS = tuple((re.compile(r"\b(?:%s)\b" % asked), re.compile(node), re.compile(parms or r"(?!)")) for asked, node, parms in (
    (r"key(?: ?light)?|main light", r"key", ""),
    (r"fill(?: ?light)?", r"fill", ""),
    (r"rim(?: ?light)?|edge light|back ?light|hair light|kicker", r"rim|back|kick", ""),
    (r"sun(?: ?light)?|daylight", r"sun", ""),
    (r"sky|dome(?: ?light)?|environment|hdri", r"dome|sky|env", ""),
    (r"camera|cam", r"cam", r"focal|fstop|aperture|focusdistance"),
    (r"picture|image|render|frames?|output", r"render|karma|beauty", r"resolution|samplesperpixel|engine"),
    (r"cache|bake", r"cache", ""),
    (r"floor|ground", r"floor|ground", ""),
))
_ANY_NODE = frozenset("light lights node geo main out null mats".split())
_UNNAMED = _FILLER | frozenset("main final whole".split())
#: Asks how it was, which the decision that stands doesn't say.
_PAST = re.compile(r"\b(?:before|previously|originally|used to|last time)\b")
_JOINED = re.compile(r"\band\b|\bor\b|\bplus\b|&|,")


def _asked_for(low: str) -> list:
    """(the word that asks, how a decision names it) for each property in the question."""
    return [(found[0], named) for asked, named in _PROPERTIES for found in [asked.search(low)] if found]


def _kept(texts, guards) -> str:
    """Where a property can be named. A node's name is left out: "karmarendersettings" says no renderer."""
    return fold(" ".join([*texts, *(parm for _, parm in guards)])).replace("_", " ")


def with_property(line: str, rows: list, called: list) -> list:
    """``rows`` less those that don't have a property the question names, "renderer" or "lens". All of
    them when none has one, or when it asks for two things. ``called``: (words, decision, guards)."""
    low = fold(line)
    asked = [] if _JOINED.search(low) else _asked_for(low)
    has = [d for text, d, guards in called for kept in [_kept([text], guards)]
           if any(word in kept or named.search(kept) for word, named in asked)]
    return [d for d in rows if d in has] or rows


def covers(line: str, words, rows: list) -> bool:
    """``rows``: (the decision's words, [(node name, setting name)]) of the decisions that would be
    given. They have every word of the question that says something, and each property it asks for.
    A node's name alone gives no property: "karmarendersettings" doesn't say which renderer."""
    low = fold(line)
    if not rows or _PAST.search(low):
        return False
    has = [_words(" ".join([text, *("%s %s" % g for g in guards)])) for text, guards in rows]
    kept = _kept([text for text, _ in rows], [g for _, guards in rows for g in guards])
    if not all(word in kept or named.search(kept) for word, named in _asked_for(low)):
        return False
    words = set(words)
    return all(words <= h for h in has) or bool(_JOINED.search(low)) and words <= set().union(*has)


def rank(line: str, words, rows: list) -> tuple:
    """``rows``: (the decision's words, the decision, [(node name, setting name)]). The decisions,
    nearest first, and THE answer or None. An answer needs a property and, in other words of the
    line, a thing that a guarded node confirms, with no other decision as near."""
    low, props = _ASKS_HOW.sub(" ", fold(line)), []
    for asked, kept in _PROPERTIES:
        if asked.search(low):
            props.append(kept)
            low = asked.sub(" ", low)                   # one word can't be both anchors
    things, said, scored = [t for t in _THINGS if t[0].search(low)], _words(low), []
    for age, (text, row, guards) in enumerate(rows):
        kept = fold(" ".join([text, *("%s %s" % g for g in guards)])).replace("_", " ")
        has = _words(kept)
        prop = any(p.search(kept) for p in props)
        confirmed, mentioned = set(), {t for t in things if t[0].search(kept)}
        for thing in things:
            before = re.search(r"([a-z]+) (?:%s)" % thing[0].pattern, low)       # "the witness camera": which one
            if before and before[1] not in _UNNAMED and not _words(before[1]) <= has:
                continue
            for node, parm in guards:
                rest = {w for w in re.split(r"[\W_\d]+", node.lower()) if w and w not in _ANY_NODE and not thing[1].search(w)}
                if (thing[1].search(node.lower()) and _words(" ".join(rest)) <= said) or thing[2].search(parm.lower()):
                    confirmed.add(thing)
        named = any(n and n <= said for n in (_words(node) - _ANY_NODE for node, _ in guards))
        left = low
        for thing in confirmed | mentioned:
            left = thing[0].sub(" ", left)
        sure = (prop and (confirmed or named) and all(t in confirmed or t in mentioned for t in things)
                and _words(left) <= has and not _PAST.search(low))
        score = 2 * prop + 2 * len(confirmed) + len(mentioned - confirmed) + 2 * named + len(set(words) & has)
        scored.append((-score, age, sure, row))
    scored.sort(key=lambda s: s[:2])
    clear = scored and scored[0][2] and (len(scored) == 1 or scored[0][0] < scored[1][0])
    return [s[3] for s in scored], scored[0][3] if clear else None


#: How a question opens. A request has many shapes, so the list goes only with what asks in one of these.
_A_QUESTION = (r"(?:whats|which|who|whos|whose|where|wheres|when|whens|why(?! dont| not)|how(?! about| do you| would you)|"
               r"what(?! about| if| do you| would you)|(?:did|have|had) (?:we|they|anyone|anybody)|(?:is|are|was|were|does|has) (?!it possible|there (?:any|a) way)|"
               r"do (?:we|they)|any (?:decision|rule|word|reason|record)|(?:do we|have we) )\b")
_QUESTION = _any(_OPENS + _A_QUESTION, r"[,:;] ?" + _A_QUESTION,
                 _OPENS + r"(?:the|our|we) .*\b(?:right|yeah|correct)\W*$", r"\bremind me\W*$")
_ASKS_WORK = re.compile(r"\b(?:can|could|would|will) (?:you|u)\b(?! (?:tell|remind|know|remember))|\bplease\b(?! (?:tell|remind))|\bany chance\b|"
                        r"\b(?:who (?:can|could|will|would)(?! have)|whos (?:up for|gonna)|who is (?:up for|going to)|who do (?:i|we) have to)\b(?! (?:tell|remind|know|remember))")
_SCENE_ONLY = re.compile(r"\b(?:nodes?|networks?|parm\w*|python|vex|hscript)\b|/\w")


def takes_the_list(line: str, share: float) -> bool:
    """A question that a saved decision could answer. An order or a request gets none: handed
    decisions with one, a small model refused the work."""
    low = fold(line).strip()
    if (_ORDER.match(low) and not _DOES.match(low)) or mentions(line) or _ASKS_WORK.search(low):
        return False
    if any(_ORDER.match(part.strip()) for part in re.split(r"[?.!;]\s", low)[1:]):
        return False                                # "do the lights need softening? soften them"
    if not (_QUESTION.search(low) or _DOES.match(low) or _NAMES_IT.match(low)):
        return False
    return share > 0 or not _SCENE_ONLY.search(low)


# Without the trial (SYNAPSE_DECISIONS_NEARBY) a line gets no decision unless all of it asks. So this side is closed: a part
# that isn't known as a question, a name or a remark counts as an order.
_CLAUSES = re.compile(r"([?.!;,:]+(?: |$)| - |\b(?:and|or|but|so(?= i can\b)|then|if not|if (?:it|they|thats?|its|this) ?(?:isnt|arent|is not|are not|not))\b)")
#: "Can you tell me", "do you remember": asks, though it is put like a request.
_TELL = re.compile(r"^(?:(?:ok|okay|hey|hi|so|and|also|now|wait|sorry|um|please|pls|just|quickly|again) )*(?:(?:can|could|would|will) (?:you|u) (?:please |just |quickly )*)?"
                   r"(?:(?:tell|remind) me\b(?! to\b)|do you (?:still |happen to |even )?(?:remember|recall|know)\b(?! (?:how )?to\b)|"
                   r"(?:check|confirm|show me|look up|find|find out|see|say) (?:what|which|who|whose|when|where|why|whether|if)\b)")
_STARTS = re.compile(_OPENS + _A_QUESTION)
_BACK_TO = re.compile(r"\bback\b|^(?!the )\w+ (?:the|my|our|all|it)\b")        # "return the lights to what we agreed" names nothing
_DO = frozenset("""apply restore revert reset reapply reinstate enforce implement honour honor overwrite override correct conform sync copy transfer port follow
    stick respect proceed continue carry lock unlock match relight dial adjust change switch move bring take put set make use fix update go render crank raise lower
    drop push pull turn return roll undo redo save write enter give add remove delete replace swap keep leave hold force align bake cache publish resolve repair redo
    sort clean run push tweak tune bump boost dim brighten warm cool swing rotate aim shift scale wire connect assign link build create load import export""".split())
_SAYS = re.compile(r"^(?:%s|%s)$" % (_CLEAR, _LOOSE))
#: The word before a verb that is said of somebody, or asked: "did we set", "to match", "the approved look".
_WHOSE_DOING = frozenset("""we they you to who i he she it anyone anybody someone client director sup supervisor dp team lead producer or the a an our is was are were
    still not already never ever that which what be been get gets got""".split())
#: "Set dressing", "cache size": no verb, whatever stands before it.
_A_THING = frozenset("dressing size scale writes res resolution settings passes pass layers format engine limit count type folder node nodes writer".split())
_NAMED = frozenset("""the a an our my its and or on for in of at with both all each other light lights lighting key fill rim back kicker top dome sun sky hdri camera cam shotcam lens karma
    exposure intensity level levels brightness color colour temperature temp focal length stop aperture focus distance samples resolution size width height engine render renders
    shot shots scene sequence show look grade studio sunset one ones left right first second last new old hero metal skin roughness fog dof motion blur comp fps final finals frames
    preview previews wide wides close up ups""".split())
_REMARK = re.compile(r"^(?:again|please|pls|thanks|thank you|cheers|right|yeah|yes|no|not|exactly|roughly|remember|anyone|out of curiosity|thanks in advance|(?:just )?so i know|(?:the )?\w+ asked|(?:dont|do not) (?:change|touch) (?:anything|a thing)|no changes(?: yet)?)$|"
                     r"^(?:(?:i|ive|im) (?:just )?(?:forgot\w*|forget|cant remember|dont remember|cannot remember|not sure|thought|think)|asking|just asking|just curious|"
                     r"(?:i|we) (?:have to|need to|want to|can|must|should) (?:tell|know|check|see|brief)|(?:the )?\w+ (?:wants?|needs?) to know|"
                     r"(?:the )?\w+ (?:is|was|are|were|keeps?) (?:asking|wondering)|(?:did|has|is|was) (?:it|that))\b")


_LEAVES = re.compile(r"(?:dont|do not) (?:change|touch) (?:anything|a thing)$")


def _does_something(part: str) -> bool:
    """A verb in it says what to do: "restore", also at the end of "what did we approve for the key restore"."""
    words = re.findall(r"[a-z]+", part)
    doing = [i for i, w in enumerate(words) if w in _DO or _SAYS.match(w)]
    if doing and re.match(_OPENS + r"(?:do|does|did)\b", part):
        doing = doing[1:]                           # "does the rim match what we agreed"
    return any(words[i] in _DO and (i == 0 or words[i - 1] not in _WHOSE_DOING) and words[i + 1:] != ["to"]
               and not set(words[i + 1:i + 2]) & _A_THING for i in doing)


def only_asks(line: str) -> bool:
    """The whole line is a question about what was decided. "What did we approve for the key, use that" is an order too, and
    so is "is it where we agreed? if not fix it"."""
    low = fold(line).strip()
    pieces, parts, mark = _CLAUSES.split(low), [], ""
    for i, piece in enumerate(pieces):
        if i % 2:
            mark += piece
        elif piece.strip():
            parts.append((mark, piece.strip()))
            mark = ""
    asks = [bool(_TELL.match(p) or _DOES.match(p + "?") or _QUESTION.search(p) or _NAMES_IT.match(p) and not _BACK_TO.search(p)) for _, p in parts]
    if not any(asks) or leans(line) and not any(_TELL.match(p) or _STARTS.match(p) for _, p in parts):
        return False
    first = asks.index(True)
    for i, (mark, part) in enumerate(parts):
        words = part.split()
        if re.match(r"(?:has|have|is|are) to\b", part):
            return False                                # "it has to be applied"
        if i > first and not asks[i] and set(words) <= _NAMED | {w for w in words if w[0].isdigit()} and not re.search(r"[?.!;]|\b(?:then|so|if|but)\b", mark):
            continue                                # "the key, fill and rim"
        if i > first and mark.strip() == "or" and len(words) < 5 and not _does_something(part) and not _ORDER.match(part):
            continue                                # "xpu or cpu for dailies"
        if not _LEAVES.match(part) and _does_something(part) or not asks[i] and re.search(r"\b(?:needs?|should|must|has to|have to|want|like)\b", part) and not _REMARK.match(part):
            return False
        if i > first and not asks[i] and not _REMARK.match(part):
            return False
        if _ASKS_WORK.search(part) and not _TELL.match(part) and part not in ("please", "pls"):
            return False
    return True


# -- a reply that says there are none ------------------------------------------------------

_KEPT = r"(?:saved|recorded|stored|logged|previous|prior|earlier|existing|standing|past|project|scene)"
_NONE = _any(
    r"\b(?:there (?:are|is|were|was)|i (?:see|found|find|have)|you have|we have|the \w+ has)(?: currently)? no (?:%s )*decisions?\b(?! (?:about|on|for|regarding|that|which|named|match\w*|to)\b)" % _KEPT,
    r"\b(?:there (?:arent|isnt|werent|wasnt)|i (?:dont|didnt|do not|did not) (?:see|find|have)|you (?:dont|do not) have|we (?:dont|do not) have) any (?:%s )*decisions?\b(?! (?:about|on|for|regarding|that|which|named|match\w*|to)\b)" % _KEPT,
    r"\bno decisions? (?:have|has|were|was|are|is)(?: been| yet| currently)* (?:saved|recorded|stored|logged|made|decided)\b",
    r"\b(?:nothing|none) (?:has been|have been|was|is) (?:decided|settled|agreed)(?: yet| so far)?\b(?! (?:about|on|for|regarding)\b)",
    r"\b(?:we|you) (?:havent|have not) (?:decided|saved|recorded|settled|agreed)(?: on)? (?:anything|any decisions?)\b(?! (?:about|on|for|regarding)\b)",
    r"^\W*no (?:%s )*decisions?(?: yet| so far| found)?\W*$" % _KEPT,
)
_UNSURE = re.compile(r"\b(?:if|unless|whether|when|once|would|could|might|may)\b")


def denies(reply: str) -> bool:
    """The reply says that nothing at all was decided. "No decision about the rim" isn't that."""
    for part in re.split(r"(?<=[.!?;])\s+|\n+", reply or ""):
        low = fold(re.sub(r"[*_`]", "", part))
        if not low.endswith("?") and _NONE.search(low) and not _UNSURE.search(low):
            return True
    return False


# -- about SYNAPSE's own last change -------------------------------------------------------

_OWN = re.compile(
    r"\b(?:why|how come|what for)(?: the \w+)? ?(?:did|didnt|have|havent|had|would|are|were|do|dont|d)? ?(?:you|u|synapse)\b|\bwhat (?:made|makes) (?:you|u)\b|"
    r"\bwhat (?:was|is|were|are) your (?:reason\w*|thinking|idea|logic|rationale)\b|\b(?:explain|justify) (?:that|this|it|yourself|your \w+|the (?:last )?(?:change|edit))\b|"
    r"^(?:\W|ok|okay|hm+|wait|um|and|but|so|sorry|hey|huh|erm|no)*(?:why|how come|what for)(?: (?:that|this|it|so|those|these|though|not|and|on earth|the|\d[\w.]*|one|value|number|node|light|change|edit|then|much|high|low|\w+er|just|only|to|instead|of|or))*\W*$|"
    r"^(?:\W|ok|okay|hm+|wait|um|and|but|so|sorry|hey)*(?:why|how come)\b(?!.*\b(?:is|are|does|do|did|was|were|has|have|can|cant|wont|doesnt|isnt|arent|look\w*)\b).*\b(?:not|instead|rather|over|and no)\b|"
    r"^(?:\W|ok|okay|hm+|wait|um|and|but|so|sorry|hey)*(?:why|how come) (?:on|in(?! (?:houdini|general|solaris|karma|usd))|with|to|at|under|via|through|from|by|a|an|another|two|three|use|using|make|making|put|pick|set|add|delete|go|\d[\w.]*)\b(?!.*\b(?:is|are|does|do|did|was|were|has|have|can|cant|wont|doesnt|isnt|arent|look\w*)\b)|"
    r"\b(?:any |whats the |what is the |whats your |what was the |the |is there a |was there a )?(?:reason\w*|logic|thinking|rationale|idea|point|thought) (?:you|u|behind|for|of|to|why you) ?(?:that|this|it|the|your|\d|picked|chose|used|put|made|moved|did|set|went|adding|using|moving|picking|changing|going|making|deleting|putting)|"
    r"(?<!can )(?<!could )(?<!do )(?<!would )\b(?:you|u) (?!know|tell|explain|teach)\w+.*\b(?:why|how come|what for)\W*$|\b(?:did|do) (?:you|u) (?:really |actually )?(?:have|need) to\b|\bwhere did (?:you|u) (?:get|take) (?:that|this|it|the|\d)|"
    r"\bwhat (?:was|is) (?:that|this|it) for\b|\bwhy (?:was|did) (?:that|this|it) (?:changed?|moved?|needed|necessary|done|happen\w*|set)\b")
#: "You" together, and what was settled: the records know.
_TOGETHER = re.compile(r"\b(?:we|us|our|clients?|directors?|supe?s?|supervisor|producer|production|comp|team|rigging|lookdev|layout|they|anyone|everyone)\b|\bwhy would you\b(?!.*\b(?:that|this|it|the)\b)|\b(?:decid|agree|settle|decision|sign(?:ed)? off)\w*")


_WHYISH = re.compile(r"\b(?:whys?|whyd|wy|how come|reas?on\w*|logic|rationale|thinking|what made|what decided|on purpose|explain|justify|whats with|what (?:pushed|drove|led|got) (?:you|u)|(?:idea|thought|thinking) behind|because\W*$|(?:where|how) (?:did|does|do) [^?]* (?:come|came) from|how (?:did )?(?:you|u) (?:decide|pick|cho[o]?se)\w*|what (?:were|was) (?:you|u) (?:going|after|thinking|trying|aiming)|(?:understand|get|follow) (?:the|this|that) [^?]*\b(?:choice|change|thing|move|value)|where (?:that|this|it) comes from|how (?:did )?(?:you|u) (?:got|get|landed|land|came|come|arrived?))\b")


def own_edit(line: str) -> str:
    """For a line right after a change. ``SURE``: it asks why SYNAPSE made it, "why did you do that?".
    ``MAYBE``: a why that names no one else. Which one it is, the model sees better than words do, so
    it is told of both. "": neither."""
    low = fold(line)
    if not low or len(low) > 240 or _TOGETHER.search(low):
        return ""
    return SURE if _OWN.search(low) else MAYBE if _WHYISH.search(low) else ""
