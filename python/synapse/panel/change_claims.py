"""Does a reply say it changed a setting, and was the request an edit?

Text only: no tools, no Qt, no hou. ``claim_check`` decides whether a call
backs what is found here. When a sentence can be read two ways the answer is
"no claim": a false note costs the artist's trust in the true ones.

``request_kind`` reads what the artist typed:

* ``"edit"``: asks for a scene change ("Set the radius to 1.75", "can you make
  it blue", "yes" after an offer to change something)
* ``"read"``: asks a question ("What is the radius?", "Tell me ...")
* ``"other"``: neither ("thanks", "radius 1.75 please")

``change_claims`` returns the claims as ``(strength, earlier, numbers)``:

* ``"said"``: the reply says SYNAPSE did it ("I set", "Updated the intensity
  to 3", "Done, now set to 1.75")
* ``"state"``: the reply says how things are now ("The radius is now 1.75").
  After a question that is an answer, so it counts after an edit request only.
* ``"reading"``: "The radius is set to 1.75", with no "now". After a read call
  it can be the plain truth, so ``claim_check`` leaves it alone then.
* ``"set"``: a reply that opens with "Set the radius to 2". After an edit
  request it is a report; after "how do I ...?" it is the instruction asked for.
* ``"done"``: a bare "Done." It names no change, so it too counts only
  after an edit request.
"""
from __future__ import annotations

import re
from typing import List, Tuple

# --- the request -----------------------------------------------------------

_EDIT_VERB = (
    r"(?:set|change|make|turn|increase|decrease|reduce|raise|lower|move|rotate|scale|resize|"
    r"rename|recolou?r|colou?r|tint|brighten|darken|dim|enable|disable|toggle|switch|adjust|"
    r"update|modify|double|halve|triple|bump|nudge|shift|offset|hide|unhide|bypass|swap|replace|"
    r"reset|apply|assign|position|align|cent(?:er|re)|aim|tweak|flip|add|create|insert|place|"
    r"delete|remove|connect|disconnect|wire|build|put|drop|lock|unlock|fix|give|try|use|undo|redo|revert)")
_POLITE = (r"(?:(?:ok(?:ay)?|please|now|then|and|also|just|so|next|instead|great|thanks|hey|"
           r"can you|could you|would you|will you|go ahead and|i want you to|i need you to|"
           r"i'd like you to|let's)[\s,]+)*")
_STARTS_EDIT = re.compile(r"^\W*" + _POLITE + _EDIT_VERB + r"\b", re.I)
_COMPARED = re.compile(r"^\W*" + _POLITE + r"(?:(?:a|much|even)\s+(?:bit\s+|little\s+|lot\s+)?)?"
                       r"(?:brighter|darker|bigger|smaller|larger|higher|lower|wider|narrower|"
                       r"closer|further|faster|slower|more|less)\b", re.I)
# "On the light change the colour". Not "the light set to blue looks nice".
_PLACED_EDIT = re.compile(r"^\W*" + _POLITE + r"(?:in|on|for|at|under|with|inside|/\S+)\s.*\b"
                          + _EDIT_VERB + r"\b", re.I)
_HAS_EDIT = re.compile(r"\b" + _EDIT_VERB + r"\b", re.I)
_WANTS = re.compile(r"\b(?:should be|to be|needs? to be|i want|i need|i'd like)\b", re.I)
_READS = re.compile(
    r"^\W*" + _POLITE + r"(?:what|which|where|when|who|why|how|is|are|was|were|does|do|did|has|"
    r"have|am|tell|explain|describe|show|list|check|verify|confirm|see|look|inspect|read|find|"
    r"summari[sz]e|compare|count|report)\b", re.I)
_NEGATED = re.compile(r"\b(?:don't|do not|without|never|no need to)\b", re.I)
# "Make a list", "write a snippet": the work is words, and "Done." is true.
_WORDS_WORK = re.compile(
    r"\b(?:list|summary|plan|table\s+of|snippet|code|vex|script|expression|explanation|report|"
    r"notes?|repl(?:y|ies)|answers?|draft|outline|description|breakdown|guess|suggestions?|sense)\b", re.I)
_YES = re.compile(r"^\W*(?:yes|yep|yeah|sure|ok(?:ay)?|please|do (?:it|that|so)|go ahead|go for it|"
                  r"please do|again|try again|do it again|sounds good)"
                  r"(?:[\s,]+(?:please|thanks|do it|do that|go ahead|again))*\W*$", re.I)
_CONTEXT = re.compile(r"^\[Context: [^\n]*\]\n")


def request_kind(text: str, last_reply: str = "") -> str:
    """``"edit"``, ``"read"`` or ``"other"`` for what the artist typed.
    ``last_reply`` is SYNAPSE's reply before it, read only for a plain "yes"."""
    text = _CONTEXT.sub("", (text or "").replace("’", "'")).strip()
    if not text or text.startswith("[SYNAPSE "):
        return "other"
    if _YES.match(text):
        return "edit" if _HAS_EDIT.search(last_reply or "") else "other"
    if _WORDS_WORK.search(text) or _NEGATED.search(text):
        return "read"
    reads = False
    for sentence in re.findall(r"[^.!?;\n]+(?:\.(?=\S)[^.!?;\n]+)*[.!?;]*", text):
        asks = bool(_READS.match(sentence))
        parts = re.split(r",|\b(?:and|then)\b", sentence)
        if any(_STARTS_EDIT.match(part) or _COMPARED.match(part) for part in parts):
            return "edit"
        if not asks and not sentence.rstrip().endswith("?") and (
                _PLACED_EDIT.search(sentence) or _WANTS.search(sentence)):
            return "edit"
        reads = reads or asks or sentence.rstrip().endswith("?")
    return "read" if reads else "other"


# --- the reply -------------------------------------------------------------

_DID = (r"(?:set|changed|updated|adjusted|modified|moved|renamed|increased|decreased|reduced|"
        r"raised|lowered|scaled|rotated|resized|enabled|disabled|turned(?!\s+to\b)|switched|toggled|applied|"
        r"assigned|doubled|halved|tripled|brightened|darkened|dimmed|hid(?:den)?|unhid|bypassed|"
        r"tinted|recolou?red|colou?red|swapped|replaced|reset|positioned|repositioned|aligned|"
        r"dropped(?=\s+(?:to|from|by)\b)|cent(?:er|r)ed|nudged|shifted|bumped|tweaked|flipped|locked|unlocked)")
_ADVERB = r"(?:(?:also|now|then|just|successfully|already|since|previously|gone ahead and)\s+)*"
# "I set", "I've changed", "I made it blue", "I found the sphere and set ..."
_FIRST = re.compile(
    r"\b(?:I|we)(?:'ve| have)?\s+(?:[^,;:]{1,80}?,?\s+and\s+)?" + _ADVERB
    + r"(?:" + _DID + r"|made\s+(?:the|it|its|your|that|this|a|an|both|all)(?=\s))\b(?P<rest>.*)",
    re.I)
# What follows the verb when nothing in the scene was meant.
_NOT_THE_SCENE = re.compile(
    r"^\s*(?:up|out|aside|about|on(?:\s+to)?|together)\b(?!\s+the\s+(?:display|render|bypass|"
    r"template|visib))"
    r"|^(?:\s+[\w']+){0,4}\s+(?:mind|answer|plan|list|summary|approach|logic|reasoning|mistake|"
    r"typo|assumption|guess|note|notes|copy|reply|response|point|choice|decision|reminder|goal|"
    r"wording)\b", re.I)
_OPEN = (r"^\W*(?:(?:done|ok(?:ay)?|sure|great|all set|all done|got it|yes|alright|"
         r"perfect|absolutely|certainly|of course)\b\W*)?" + _ADVERB)
# "Updated the intensity to 3", "- Changed the radius"; "Changed parameters:" is a heading.
_BARE_VERB = re.compile(
    _OPEN + r"(?!set\b)" + _DID + r"\s+(?:(?:the|it|its|your|both|all|on|off)\b|.*\b(?:to|by|from)\b)"
    r"(?P<rest>.*)", re.I)
# "Set intensity to 3." is a report only as the reply's opening; later on, or
# with advice around it, it is an instruction.
_BARE_SET = re.compile(_OPEN + r"set\s+[^,;:]{1,60}?\s+to\s+(?P<rest>.*)", re.I)
_ADVICE = re.compile(r"\b(?:you|your|yourself|manually|then|steps?|panel|pane|editor|field|"
                     r"slider|tab)\b|^\s*\d+[.)]\s", re.I | re.M)
# "Done, now set to 1.75", "Radius set to 1.75", "The radius has been changed to 2"
_PASSIVE = re.compile(
    r"\b(?:has|have)\s+(?:now\s+|also\s+)?been\s+(?:successfully\s+)?" + _DID + r"\b"
    r"|^\W*(?:done|all set|ok(?:ay)?)\b\W+(?:it(?:'s| is)\s+)?(?:now\s+)?" + _DID + r"\s+to\b"
    r"|^\W*(?:now\s+|the\s+)?(?:[\w'-]+\s+){0,4}?(?:is\s+|are\s+|was\s+|were\s+)?(?:now\s+)?"
    + _DID + r"(?:\s+(?:to|from)\b|\W*$)", re.I)
_NOW = re.compile(r"\b(?:is|are|it's|has|reads)\s+now\b|\bnow\s+(?:is|are|has|reads|sits|uses)\b"
                  r"|\b(?:is|are|it's)\s+[^,;:]{1,30}?\s+now\W*$", re.I)
_NOW_NOT = re.compile(r"\bnow\s+(?:possible|able|unclear|ready|time|safe|your|up\s+to)\b", re.I)
_IS_SET = re.compile(r"\b(?:is|are|was|were)\s+" + _DID + r"\b", re.I)
# Says how it came to be, or how it is by nature: a description, not a claim.
_DESCRIBES = re.compile(r"\b(?:by|when|default|currently|loaded|in\s+houdini)\b", re.I)
# "Locked by another user", "disabled by the asset": someone else's doing.
_BY_ANOTHER = re.compile(r"\bby\s+(?:(?:the|an?|its|your|another|some)\s+)?(?:\w+\s+)?(?:assets?|hda|users?|artist|"
                         r"someone|somebody|you|houdini|expressions?|channels?|references?|layers?|decisions?|policy|locks?)\b", re.I)
_EXPLAINS = re.compile(r"\bbecause\b|\b(?:which|that)(?: is|'s) why\b", re.I)
_YES_WORD = (r"(?:(?:ok(?:ay)?|sure(?: thing)?|great|yes|yep|yeah|absolutely|certainly|definitely|of course|"
             r"perfect|alright|got it|no problem|all good|there you go)\b\W+)*")
_BARE_DONE = re.compile(
    r"^\W*" + _YES_WORD + r"(?:(?:it's|that's|this is|it is|that is|all)\s+(?:now\s+|all\s+)?)?"
    r"(?:done|finished|completed?|all set|(?:the\s+|your\s+)?(?:task|changes?|edits?|updates?)\s+"
    r"(?:(?:is|are|has been|have been)\s+)?(?:now\s+)?(?:done|completed?|finished|made|applied)|"
    + _DID + r")(?:\s+now|\s+for you)?\W*$"
    r"|^\W*" + _YES_WORD + r"(?:done|all set)\s*[,:;\u2013\u2014-]", re.I)
# "... and nothing else changed" says the edit went no further, not that there was none.
_NOTHING_ELSE = re.compile(
    r"[,;]?\s*(?:\b(?:and|but)\s+)?\b(?:nothing\s+else(?:\s+(?:in\s+the\s+\w+\s+)?(?:was\s+|has\s+been\s+|has\s+)?"
    r"(?:changed|touched|moved|affected))?|(?:everything\s+else|the\s+rest)\s+(?:is|was|stays?|remains?)\s+(?:\w+\s+)?"
    r"(?:the\s+same|unchanged|as\s+(?:it\s+was|is)|untouched))\b", re.I)
# Where the words about the edit end and its reason or its limits begin.
_CLAUSE_END = re.compile(r"[,;:]|\s(?:so|because|since|which|and|but|without|while)\b", re.I)

_HYPOTHETICAL = re.compile(
    r"\b(?:if|when|whenever|once|until|unless|whether|would|could|should|can|may|might|will|"
    r"must|shall|to\s+(?:have|be))\b|\b(?:I|we|it|you)'(?:ll|d)\b|\b(?:let me know|say)\b|\b(?:before|after|that|which|"
    r"what|how|where|do|did|does)\s+(?:I|we|it)\b", re.I)
_EARLIER = re.compile(
    r"\b(?:earlier|previous(?:ly)?|before|already|a moment ago|(?:last|first|prior)\s+"
    r"(?:step|turn|time|request|message|edit|change)|above)\b", re.I)
_SAME = re.compile(r"\b(?:already|unchanged|nothing|no\s+changes?|not|no\s+need|still|"
                   r"remains?|stays?|same)\b|n't\b", re.I)
_FAILED = re.compile(
    r"\b(?:fail\w*|cannot|unable|errors?|not found|refused|denied|not applied|no such|"
    r"(?:could|did|has|have|'ve)\s+not)\b|\b(?:could|did|has|have|ca)n't\b", re.I)
_NO_FAILURE = re.compile(r"\b(?:no|without(?: any)?|zero)\s+(?:errors?|failures?)\b", re.I)
# "Want me to set it?" means nothing was done; "want anything else?" does not.
_OFFER = re.compile(r"\b(?:do you want me|want me to|would you like me|should I|shall I|"
                    r"I need to know|tell me which|which one)\b"
                    r"|^\W*(?:what|which|who|where)\b.*\?$", re.I)
_MORE = re.compile(r"\b(?:else|also|another|further|more|too|as well|next)\b", re.I)
_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?")


def _plain(text: str) -> str:
    """The reply's own words: no code blocks, block quotes or quoted lines."""
    text = text.replace("’", "'")
    text = re.sub(r"```.*?(?:```|\Z)", "\n", text, flags=re.S)
    text = re.sub(r"^\s*>.*$", "", text, flags=re.M)
    # One quoted word is a name or value ("`rad`"); a quoted sentence is not ours.
    text = re.sub(r"([`\"“])([^`\"“”\n]*)[`\"”]",
                  lambda m: m.group(2) if len(m.group(2).split()) <= 2 else "that text", text)
    return re.sub(r"\*+|(?<!\w)_+|_+(?!\w)", "", text)


_ALREADY_SO = re.compile(
    r"\b(?:is|are|was|were|it's|that's)\s+already\b|\balready\s+(?:set|at|on|off|enabled|"
    r"disabled|has|have|uses?)\b", re.I)


def already_claims(reply: str) -> List[tuple]:
    """The numbers of each sentence that says the asked-for state was there
    before ("It is already set to 1.75"). True only if something read it."""
    out = []
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", _plain(reply or "")):
        if (_ALREADY_SO.search(sentence) and not sentence.rstrip().endswith("?")
                and not _HYPOTHETICAL.search(sentence) and not _FAILED.search(sentence)):
            out.append(tuple(float(n) for n in _NUMBER.findall(sentence)))
    return out


# -- an edit was asked for and no call made one -------------------------------------------
#
# The patterns above know the wordings they were written for. When nothing at all ran, "I
# scattered 200 points", "The null is in place" and "Normals added." are most likely false,
# so any sentence that reports finished work counts. "That node was removed." can be true too,
# so these only get the model asked again (``truth_gate``). ``did_the_work`` finds the ones
# with no other reading.

_IRREGULAR = (r"set|reset|put|made|built|rebuilt|gave|given|did|done|split|cut|took|taken|ran|hid|hidden|"
              r"wrote|written|drew|drawn|bent|spun|laid|shrunk|spread|undid|undone|redid|redone|found and \w+")
_PAST_VERB = (r"(?:(?!(?:need|want|look|check|tri|assum|notic|understand|recommend|suggest|expect|mention|search|scann?|"
              r"review|inspect|examin|compar|skip|stopp?|paus|block|refus|reject|wait|follow|lock|mut|allow|protect)\w*)"
              r"\w{2,}ed|" + _IRREGULAR + ")")
_REPORTS_WORK = re.compile(
    r"\b(?:I|we)(?:'ve| have)?\s+(?:(?:also|now|then|just|successfully|gone ahead and|went ahead and)\s+)*" + _PAST_VERB + r"\b"
    r"|\b(?:has|have)\s+(?:(?:now|also|just|both|all)\s+)*been\s+(?:\w+ly\s+)?" + _PAST_VERB + r"\b"
    r"|\b(?:was|were)\s+(?:(?:now|also|just)\s+)*(?:\w+ly\s+)?" + _PAST_VERB + r"\b"
    r"|^\W*(?:(?:now|also|just|successfully)\s+)?(?!(?:set|reset|put|cut|split|spread)\b)" + _PAST_VERB + r"\s+(?:(?:the|a|an|it|its|your|all|both|these|those|this|that)\b|/\S|\d)"
    r"|^\W*(?:(?!(?:is|are|was|were|be|isn't|aren't)\b)[\w'/.-]+\s+){1,6}" + _PAST_VERB + r"\W*$"
    r"|\b(?:in place|good to go|all set|all done|there(?:'s| is| are) now|(?:is|are) (?:ready|live|done|complete))\b"
    r"|\bnow\s+(?:has|have|is|are|sits?|reads?|shows?|uses?|looks?|faces?|points?|feeds?|contains?|includes?)\b"
    r"|\b(?:is|are|has|have)\s+now\b|\b(?:is|are|at)\s+(?:\S+\s+){1,3}now\b"
    r"|\bthere you (?:go|have it)\b|\bhere(?:'s| is| are) (?:the|your) (?:new|updated|finished|changed)\b"
    r"|\bwent through\b|[\u2713\u2714\u2705]"
    r"|^\W*(?:done|fixed|sorted)\b|^\W*(?:finished|completed?)\W*(?:$|[.,!:;])", re.I)
_PLEASANTRY = re.compile(r"^\W*(?:no\s+(?:problem|worries)|not\s+a\s+problem)\b\W*|\W*\bno\s+(?:errors?|problems?|issues?|warnings?)\W*$", re.I)
_SAYS_NOT = re.compile(r"\b(?:no|not|nothing|never|none|cannot|unable|without|already|still|unchanged|fail\w*)\b|n't\b", re.I)
_INTENDS = re.compile(r"\b(?:I'll|I will|let me|I'm going to|I am going to|I'm about to)\b(?!\s+know)"
                      # "Setting the intensity to 3 now.", not "Raising the exposure is the usual way."
                      r"|^\W*(?:now\s+)(?!(?:nothing|something|anything|everything)\b)\w+ing\s+(?:the|a|an|it|your|/\S).*"
                      r"|^\W*(?!(?:nothing|something|anything|everything)\b)\w+ing\s+(?:the|a|an|it|your|/\S)"
                      r"(?!.*\b(?:is|are|will|would|can|makes?|gives?|helps?)\b)"
                      r"[^.]*(?:\bnow\b|\u2026|\.\.\.|\bto\s+\S+\W*$)", re.I)
_WAITS = re.compile(r"\b(?:if|once|when|after|unless|which|tell me|let me know|say)\b|\?", re.I)


# Verbs that make or move something, said of oneself: nothing else can be meant.
_I_MADE = re.compile(
    r"\b(?:I|we)(?:'ve| have)?\s+(?:(?:also|now|then|just|successfully|gone ahead and|went ahead and)\s+)*"
    r"(?:placed|put|gave|given|scattered|subdivided|copied|duplicated|mirrored|extruded|merged|bevel(?:l)?ed|"
    r"smoothed|inserted|attached|parented|fixed|rebuilt|wrapped|keyed|instanced|stacked|arranged|grouped|"
    r"textured|tilted|aimed|pointed|undid|undone|reverted|restored|sorted|added|created|built|deleted|removed|"
    r"connected|wired)\s+(?:back\s+)?(?:the|a|an|it|its|your|all|both|these|those|this|that|one|two|\d|/)", re.I)
_NOT_MADE = re.compile(r"\b(?:put|gave|given|placed|added|sorted|created|built|grouped|arranged|aimed|pointed)\s+(?:\w+\s+){0,3}?(?:lists?|steps?|"
                       r"options?|answers?|notes?|plans?|names?|details?|summary|example|request|question|reasons?|"
                       r"warnings?|repl(?:y|ies)|explanations?|causes?|suggestions?|alternatives?|findings?|comparison|context)\b"
                       r"|\bwrapped\s+(?:this|that|it)\s+up\b|\bwithout\s+(?:touching|changing|editing)\b"
                       r"|\bpointed\s+(?:it|that|this)\s+out\b", re.I)
# Finished, whatever the work was: "I took care of it.", "Consider it done."
_ALL_DONE = re.compile(r"\b(?:I|we)(?:'ve| have)?\s+(?:(?:also|now|just)\s+)*(?:took|taken)\s+(?:care\s+of\b|(?:it|that|the\s+\w+)\s+(?:up|down)\s+to\b)"
                       r"|^\W*" + _YES_WORD + r"(?:all sorted|(?:consider )?(?:it|that)(?:'s| is)?(?: now| all)* (?:done|sorted|handled|taken care of)"
                       r"|(?:that|it|this)(?:'s| has| is)(?: now)? been (?:taken care of|sorted|handled)|(?:that|this) should (?:do it|do the trick|be it))(?:\s+(?:now|for you))?\W*$", re.I)


# "Roughness: 0.2." as the answer to "set it to 0.2".
_VALUE_LINE = re.compile(r"^\W*(?:[\w'/.-]+\s+){0,3}[\w'/.-]+\s*[:=]\s*-?\d+(?:\.\d+)?\W*$")


def did_the_work(reply: str) -> bool:
    """The reply says in the first person that SYNAPSE made or moved something."""
    text = _NOTHING_ELSE.sub("", _plain(reply or ""))
    if _FAILED.search(_NO_FAILURE.sub("", text)):
        return False
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", text):
        if _ALL_DONE.search(sentence) and not _EARLIER.search(sentence):
            return True
        said = _I_MADE.search(sentence)
        if (said and not sentence.rstrip().endswith("?") and not _HYPOTHETICAL.search(sentence[:said.start()])
                and not _NOT_MADE.search(sentence) and not _EARLIER.search(sentence)):
            return True
    return False


def reports_work(reply: str) -> List[Tuple[bool, tuple]]:
    """``(earlier, numbers)`` of each sentence that says work is finished. Read only when an
    edit was asked for and no call changed anything, where every such sentence is false."""
    out = []
    text = _NOTHING_ELSE.sub("", _plain(reply or ""))
    if (_FAILED.search(_NO_FAILURE.sub("", text)) or _ALREADY_SO.search(text)
            or any(s.rstrip().endswith("?") and not _MORE.search(s) for s in re.split(r"(?<=[.!?])\s+|\n", text))):
        return out      # it says what failed, what was so before, or asks the artist something
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", text):
        sentence = _PLEASANTRY.sub("", sentence.strip())
        if not sentence or sentence.endswith("?") or _SAYS_NOT.search(sentence):
            continue
        said = _REPORTS_WORK.search(sentence) or _ALL_DONE.search(sentence) or _VALUE_LINE.match(sentence)
        if said and not _HYPOTHETICAL.search(sentence[:said.start()]):
            out.append((bool(_EARLIER.search(sentence)), tuple(float(n) for n in _NUMBER.findall(sentence))))
    return out


def only_promises(reply: str) -> bool:
    """The reply says the work comes next ("I'll set that now.") and asks for nothing."""
    text = _plain(reply or "")
    return bool(any(_INTENDS.search(s.strip()) for s in re.split(r"(?<=[.!?;])\s+|\n+", text))
                and not _WAITS.search(text) and not _SAYS_NOT.search(_PLEASANTRY.sub("", text)))


def _until_clause_end(sentence: str, claim: str) -> str:
    """The sentence up to the end of the clause that holds the claim's verb."""
    head = re.match(r"\W*(?:\S+\s+){0,4}?" + _ADVERB + r"(?:" + _DID + r"|made)\b", claim, re.I)
    at = sentence.find(claim) + (head.end() if head else 0) if claim in sentence else 0
    end = _CLAUSE_END.search(sentence, max(at, 0))
    return sentence[:end.start()] if end else sentence


def change_claims(reply: str) -> List[Tuple[str, bool, tuple]]:
    """The changes ``reply`` claims: ``(strength, earlier, numbers)`` each,
    where ``earlier`` marks a claim about an earlier turn ("in the last step")."""
    text = _plain(reply or "")
    if _FAILED.search(_NO_FAILURE.sub("", text)):
        return []       # it says something did not work: the artist is told
    text = _NOTHING_ELSE.sub("", text)
    found: List[Tuple[str, bool, tuple]] = []
    has_code = "```" in (reply or "")
    advice = bool(_ADVICE.search(text))
    offers = any(_OFFER.search(s) and not _MORE.search(s)
                 for s in re.split(r"(?<=[.!?])\s+|\n", text))
    same = bool(_SAME.search(text))
    opening = True
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", text):
        sentence = sentence.strip()
        if not sentence:
            continue
        numbers = tuple(float(n) for n in _NUMBER.findall(sentence))
        earlier = bool(_EARLIER.search(sentence))
        first_line, opening = opening, opening and bool(_BARE_DONE.match(sentence))
        if sentence.endswith("?"):
            continue
        said, strength = _FIRST.search(sentence), "said"
        if said is None:
            said = _BARE_VERB.match(sentence)
        if said is None and first_line and not advice:
            said, strength = _BARE_SET.match(sentence), "set"
        if said is not None:
            if (not _HYPOTHETICAL.search(sentence[:said.start("rest")])
                    and not _NOT_THE_SCENE.match(said.group("rest"))
                    and not re.search(r"\b(?:no|not|nothing)\b", _until_clause_end(
                        _PLEASANTRY.sub("", sentence), said.group(0)), re.I)):
                found.append((strength, earlier, numbers))
            continue
        if same or offers:
            continue
        state = _PASSIVE.search(sentence)
        if state is None and not _NOW_NOT.search(sentence):
            state = _NOW.search(sentence)
        weak = _IS_SET.search(sentence)
        state = state or weak
        if _BARE_DONE.match(sentence) and not (state and numbers):
            if not has_code:
                found.append(("done", False, ()))
            continue
        if state is None or _HYPOTHETICAL.search(sentence[:state.end()]) or _BY_ANOTHER.search(sentence):
            continue
        opens_done = re.match(r"\W*(?:done|all set)\b", sentence, re.I)
        # "is set to" without "now" may be a plain reading of the scene.
        plain = weak and not opens_done and not re.search(r"\bnow\b", sentence, re.I)
        # "It is dark because the exposure is now -5" explains what a read found.
        plain = plain or (not opens_done and _EXPLAINS.search(sentence))
        if plain and _DESCRIBES.search(sentence):
            continue
        found.append(("reading" if plain else "said" if opens_done else "state",
                      earlier, numbers))
    return found
