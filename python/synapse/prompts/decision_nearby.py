"""A closer reading of questions about saved decisions, for the trial only (SYNAPSE_DECISIONS_NEARBY, panel/decision_action.py).

Without the trial, decision_questions.py reads them alone, unchanged since 5.115.0. Here a decision is given in code
only when it covers every word of the question that says something, and more ways to name a thing are known.
"""
from __future__ import annotations

import re
from typing import Optional

from synapse.prompts.decision_questions import (_AS_BEFORE, _ASKING, _CLEAR, _FILLER, _LONGEST, _LOOSE, _NAMES_IT, _OPENS, _SAME, _SURE,
                                                _WE, _WH, MAYBE, OPEN, SURE, Asked, Match, asks)
from synapse.prompts.decisions import _ORDER, _any, fold, mentions, without_whose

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
#: Words of the asking that say nothing about the thing: "how often", "what did we set the key to".
_ASKS_HOW = re.compile(r"(?<=\bhow )often\b|(?<=\bdid we )(?:set|put)\b|(?<=\bhave we )(?:set|put)\b")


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


def leans(line: str) -> bool:
    """"Set it to what we agreed": work after an earlier decision, and no new one."""
    low = fold(line).strip()
    return bool(_ORDER.match(low) and _AS_BEFORE.search(low)) or mentions(without_whose(line))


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
