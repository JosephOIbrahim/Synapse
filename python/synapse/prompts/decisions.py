"""Whether a typed line states something to keep. Words only: no scene, no store, no model.

``read``  -> Said(kind, sure). ``save``: something settled. ``both``: that, and work to do now.
``list``: show what was decided. ``undo``: a decision no longer holds. ``""``: none of these.

A line earns points for the ways people say that a thing is settled, and loses them for the
ways the same words describe, order, wonder or remember. Enough points save it. A few make
SYNAPSE ask. A question never states a decision, and neither does an order on its own.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass

SAVE, BOTH, LIST, UNDO = "save", "both", "list", "undo"
_LONGEST = 600
_MAYBE = 3              # with one of the clearer marks: ask
_HOLDS = 3


@dataclass(frozen=True)
class Said:
    kind: str = ""
    sure: bool = True
    guess: bool = False         # none of the clear marks is there; the words are like those of a decision


NONE = Said()


def fold(line: str) -> str:
    """Lower case, straight quotes, no apostrophes: "don't", "dont" and "don’t" read the same."""
    low = unicodedata.normalize("NFKC", line or "").casefold().replace("\u2019", "'")
    low = re.sub(r"\bwe're\b", "we are", low)
    low = re.sub(r"\bcan't\b", "cannot", low)
    low = re.sub(r"\bnvm\b", "never mind", low)
    return " ".join(re.sub(r"(?<=\w)'(?=\w)", "", low).split())


def signed(low: str) -> str:
    """"minus 2", "negative 2" and "is - 2" as "-2". Between two numbers it is no sign: "5 minus 2", "1 \u2013 3"."""
    low = low.replace("\u2212", "-")
    low = re.sub(r"(?<!\d )\b(?:minus|negative) (?=\.?\d)", "-", low)
    # A long dash with a space after it parts two halves of a line, and "stays —35mm" is no minus.
    low = re.sub(r"(\b(?:is|at|to|stays?)|=)( now| still| currently)? (?:[-\u2013] ?|\u2014)(?=\.?\d)(?!\.?\d[\d.]* ?(?:mm|k|kelvin|samples|spp|fps)\b)", r"\1\2 -", low)
    return re.sub(r"(?<=\bexposure )\u2013(?=\.?\d)", "-", low)


def _any(*parts: str) -> "re.Pattern[str]":
    return re.compile("|".join(r"(?:%s)" % p for p in parts))


_POLITE = (r"(?:(?:ok|okay|right|so|hey|hi|well|and|also|now|alright|cool|great|nice|yes|yeah|yep|hello|um|please|pls|"
           r"just|then|btw|fyi|quick one|heads up|folks|all|team|guys|everyone)\b[\s,.:!-]*)*")
_CAN_YOU = r"(?:(?:can|could|would|will) (?:you|we)(?: please| pls| just)? |lets |i (?:want|need) you to |id like you to |go ahead and )?"

# -- questions -----------------------------------------------------------------------------

_ASKS = re.compile(
    _POLITE + r"(?:what|whats|which|who|whos|whose|when|where|wheres|why|how|hows|is|are|was|were|am|do|does|did|has|have|had|"
    r"should|shall|can|could|would|will|may|might|any idea|any (?:standing|other|more)|anything|remind me|tell me|show|list|give me|"
    r"dump|recap|summari[sz]e|run me through|walk me through|isnt|arent|wasnt|doesnt|didnt|wouldnt|shouldnt|wont)\b")
#: "Is" and "will" also open a statement's second half, never its first word, so these stay simple.
_TAG = re.compile(r"[,.] (?:right|ok|okay|yeah|yes|no|correct|isnt it|got it|deal|agreed|cool)\?+$")

# -- the list ------------------------------------------------------------------------------

_DECIDED = (r"(?:decisions?|decided|deciding|calls?|rules?|locks?|locked|lock|agreed?|agreements?|settled|signed off|sign ?offs?|"
            r"on record|on the record|written down|wrote down|noted|pinned|nailed|off limits|off-limits|holding|held|frozen|approved|"
            r"approvals?|committed|saved|standing|remember(?:ed|ing)?|commitments?|set in stone|final|finali[sz]ed|constraints?|conventions?|keeping|"
            r"logged|recorded|established|made up our minds?)")
_HAS_DECIDED = re.compile(r"\b%s\b" % _DECIDED)
_LIST_WORDS = re.compile(r"\b(?:%s|" % _DECIDED + r"""
    what|whats|whatve|which|who|how|many|much|things?|stuff|have|has|had|did|do|does|is|are|was|were|been|we|weve|you|youve|your|us|our|i|me|my|the|a|an|of|so|far|
    show|list|give|hit|thing|marked|presently|running|tally|said|items|see|pull|bring|print|dump|recap|sum|summary|summari[sz]e|rundown|run|walk|through|overview|read|back|remind|tell|get|display|open|view|look|at|
    all|every|everything|anything|any|each|full|whole|current|currently|existing|active|still|now|already|today|yet|up|down|out|
    on|in|into|to|for|from|with|about|this|that|thats|these|those|here|there|it|they|them|and|or|not|be|can|could|would|should|will|
    show|scene|project|shot|job|production|file|hip|sequence|chat|session|log|notes?|book|books|place|
    know|made|make|making|taken|got|get|gotten|put|please|pls|quick|quickly|before|touch|start|starting|new|im|let|lets|just|ok|okay|hey|
    going|by|against|breaking|break|because|happy|good|only|last|latest|recent|past|week|yesterday|morning|supposed|bound|sticking|stick|
    being|exactly|again|one|ones|go|over|want|need|like|theres|there|some|list|lists|catch|speed|come|until|point|date|asked|tracking|track|
    changed?|changing|allowed|cant|cannot|dont|must|mustnt|wed|id|were|then|else|other|where|stand|stands|together)\b""".replace("\n", "").replace("    ", ""))
_ASIDE = re.compile(r"^(?:before|since|as|because|while|for|im|just)\b[^,]*, *|\b(?:before|since|because|bc|so (?:i|that)) (?:i|we|the|my|anyone)\b.*$")
_SCENE_LOCKS = re.compile(r"\b(?:nodes?|parms?|parameters?|hdas?|assets?|channels?|keyframes?|files?|cook(?:s|ed)?|renders?|cach(?:e|es|ed))\b")
_WE_SETTLED = _any(r"\bdecisions?\b", r"\bdecided\b", r"\btally\b.*\bfinal\b", r"\bagreed\b", r"\bsettled\b", r"\bsigned off\b", r"\brules?\b", r"\blocks\b", r"\bcalls\b", r"\bon (?:the )?record\b",
                   r"\bwritten down\b", r"\bnoted\b", r"\boff[ -]limits\b", r"\block(?:ed)? (?:down|in)\b", r"\bpinned\b", r"\bnailed\b", r"\bholding\b", r"\bset in stone\b", r"\bstanding\b",
                   r"\bwhats? (?:is )?(?:locked|approved|final|frozen)\b", r"\beverything (?:thats |that is |we(?:ve)? )?(?:locked|approved|frozen|final)",
                   r"\b(?:you|youre|we|weve|been) (?:\w+ ){0,2}(?:remember\w*|committed|finali[sz]ed|saved|logged|recorded|keeping)\b")


#: The same request in other words. Three things are needed: something decided, a request, and all of it.
_DECIDED_ANYHOW = re.compile(
    r"\bdeci[sd]\w*|\bdecd\w*|\brul(?:ings?|ed|es|ebook)\b|\bconcluded?\b|\bdetermined\b|\bcho(?:sen|ices?)\b|\bcommitted\b|\bcommitments?\b|\bagree\w*|\bsettle\w*|"
    r"\block(?:s|ed)?\b|\bsign(?:ed)? ?-?(?:off|up)s?\b|\bapprov\w+|\bcalls?\b|\bcalled\b|\bland(?:ed)? on\b|\bmade up (?:its|our|their|your|my) minds?\b|\bfix(?:ed)? for\b|\bconstraints\b|\bconventions\b|\bnot up for\b|\bfinal(?:i[sz]ed)?\b")
_ASKS_FOR = re.compile(
    r"\b(?:what|whats|whatve|whatever|which|wich|waht|where (?:did|do|are)|show|list(?:ing)?|give|gimme|tell|print|dump|enumerate|provide|output|recap|rundown|run (?:down|me)|"
    r"catch me up|remind|lay out|pull|hand me|bring|walk me)\b|"
    r"(?:^|[,.:;] ?|\b(?:i|id|ill|we|to|can|could|please|and|let me|lemme|you) )(?:\w+ )?(?:see|review|read|know|need|want|summari[sz]e)\b|"
    r"(?:^|\b(?:the|a|full|complete|quick|short) )(?:summary|status|tally|ledger|record|list)\b")
_THE_LOT = re.compile(
    r"\b(?:all|every\w*|evrything|each|so far|to date|until now|till now|up to now|already|currently|current|as it stands|full|complete\w*|whole|entire|the lot|in full|no omissions|stuff|things|items|"
    r"since we started|decisi?ons|calls|rulings|rules|approvals|locks|constraints|agreements|sign ?-?offs|choices|conventions|we(?:ve)? got down|rulebook|whatever|ledger|tally|(?:what|which) (?:has|have|did|do) (?:we|you)|whats been)\b")
_ONE_THING = re.compile(
    r"\d|\b(?:why|who|whose|when did|how come|cameras?|lens(?:es)?|lights?|keys?|fill|rim|dome|colou?rs?|grade|exposure|roughness|materials?|shaders?|textures?|hero|fog|smoke|sims?|cach\w+|"
    r"renders?|nodes?|parm\w*|files?|hdas?|frames?|fps|samples?|resolution|sky|water|cloth|rig|walls?|floor|scale|seed|substeps?|props?|grain|bokeh|shutter|"
    r"last (?:show|job|project)|should (?:we|i)|if|lunch|coffee|fault|broken|crash\w*|error\w*)\b")


def _asks_for_all(low: str) -> bool:
    bare = re.sub(r"\bon file\b|\b(?:this|the|our|whole) show\b", " ", low)
    bare = re.sub(r"^for\b[^,]*?(?=\bi (?:need|want)\b)", " ", bare).strip()
    bare = re.sub(r"^(?:before|prior to|for|since|as)\b(?:[^,]*,|.*?(?=\b(?:i|id|im|can|could|what|which|show|list|give|need|lay)\b(?! touch| change| start| go| move| do)))", " ", bare)
    bare = re.sub(r"\b(?:before|prior to|so i|since i)\b.*$", " ", bare).strip()
    if not _DECIDED_ANYHOW.search(bare) or not _THE_LOT.search(bare) or _ONE_THING.search(bare) or _ABOUT_ONE.search(bare):
        return False
    if _ASKS_FOR.search(bare):                  # "we all know that everything is settled" asks nothing
        return "?" in low or not re.match(_POLITE + r"(?:everyone|everybody|nobody|we|they|the \w+) (?!lead|artist|sup)(?:all )?\w+", bare) or bool(re.search(r"\bwants?\b.*\bknow\b", bare))
    return len(bare.split()) <= 7 and not re.search(r"\b(?:is|are|was|were|be|must|should|goes|go|stays?|gets?|we|i|they)\b", bare)


#: "A new attribute called age on each point", "what this function calls": the scene's words, and nothing decided.
_OF_THE_SCENE = re.compile(
    r"\b(?:an?|new|another|each|every|these|this|those|two|three)\b(?: \w+){1,3} (?:called|named) \w+|\b(?:attrib\w*|functions?|loops?|wrangles?|vex|vertices|(?:each|every|per|all) points?|points? group|point group)\b|\bcalls? (?:to|out)\b|\b(?:gets?|is|are|be) called\b")
#: "What did i ask you to remember": the same list, by what the artist did.
_TOLD_YOU = re.compile(
    r"^(?:(?:please|show|open|see|view|me|up|pull|bring|the|our|my|your|where|is|can|i|you) )*decisions? (?:log|list|page|history|record)(?: (?:please|pls))?\W*$|"
    r"\b(?:what|whatever|everything|all|things?|stuff|anything|notes|list|the ones)(?: (?:all|that|which|else))?(?: (?:did|have|has|had))? (?:i|we)(?:ve)?(?: (?:have|had|ever))? (?:ask(?:ed)?|t[eo]ll?d?|told|wanted|had|got) (?:you|u|synapse) (?:to )?"
    r"(?:remember|keep in mind|keep track of|hold on ?to|note(?: down)?|write down|memori[sz]e|not forget)(?: (?:so far|for me|please|pls|today|yesterday|earlier|before))*\W*$|"
    r"\bwhat (?:have you|were you|did you get|are you) (?:been )?(?:told|asked) to (?:remember|keep in mind|keep track of|note)(?: (?:so far|for me|please|pls))*\W*$|"
    r"\b(?:what|what all) (?:do|have) you (?:have |got |kept |stored )+in (?:your )?memory(?: (?:so far|for me|please|pls))*\W*$")


def _lists(low: str) -> bool:
    """Asks for the decisions in general. One about a named thing ("about the rim") is a question about that one."""
    if _SCENE_LOCKS.search(low) or not (_WE_SETTLED.search(low) or _PLURAL.search(low)):
        return False
    bare = _ASIDE.sub("", _ASIDE.sub("", low)).strip()
    bare = bare if _HAS_DECIDED.search(bare) or _PLURAL.search(bare) else low
    if not (re.match(_POLITE + r"(?:%s\b|i(?:d| would)? (?:want|need|like) (?:to |the |a )|(?:the |our |all |active |current |standing |any )*%s\b)" % (_LIST_OPENS, _MANY), bare)
            or bare.endswith("?") and _PLURAL.search(bare)):
        return False
    left = re.findall(r"[^\W\d_]{2,}", _LIST_WORDS.sub(" ", bare))
    return len(left) <= (2 if _ALL_OF_IT.search(bare) and not _ABOUT_ONE.search(bare) else 0)


_MANY = r"(?:decisions|rules|calls|locks|choices|sign ?-?offs|approvals|constraints|agreements|restrictions|commitments)"
_PLURAL = re.compile(r"\b%s\b|\bitems\b.*\bsettled\b" % _MANY)
_ALL_OF_IT = re.compile(r"\b(?:%s|everything|every|all|whole|full|list|recap|rundown|summar\w+|tally|items|so far|to date)\b" % _MANY)
_ABOUT_ONE = re.compile(r"\b(?:about|on|for|with|behind|around|regarding) (?:the |our |that )?(?!(?:the|this|that|our|record|so|now|it|me|here|far|project|show|scene|shot|job|sequence|client|file|date|everyone|us|a|an|debate|discussion|grabs|review|each|every|everything|all|notes?|whatever)\b)\w+")
_LIST_OPENS = (r"(?:what|whats|whatve|which|how many|show|list|give|can|could|is there|are there|any|anything|remind|recap|sum|summari[sz]e|"
               r"run|walk|dump|print|pull|bring|read|tell|get|do we|do you|have we|see|let me see|where (?:do|are) we|catch|go over|everything|all|display|view|open|current|hit|ok|so)")

# -- taking one back -----------------------------------------------------------------------

_A_DECISION = (r"(?:decisions?|rules?|calls?|locks?|caps?|limits?|ceilings?|floors?|bans?|notes?|things?|choices?|agreements?|conventions?|polic(?:y|ies)|"
               r"restrictions?|freeze|approvals?|sign ?off|constraints?|what (?:i|we|he|she|they) (?:said|decided|agreed|told)|requirements?|mandates?)")
_TAKES_BACK = _any(
    r"^%s%s(?:you can |we can |lets |feel free to |time to |i |we |ill |we will |im |i would like to )?(?:forget|scrap|drop|cancel|remove|delete|strike|ignore|withdraw|lift|disregard|revoke|retract|void|nix|kill|ditch|undo|"
    r"clear|erase|reverse|rescind|release|relax|lose|scratch|toss|let go of|take back|get rid of|never ?mind|bin|overturn|reopen)\b(?![^,.;]* to -?\d)[^,.;]*\b%s\b" % (_POLITE, _CAN_YOU, _A_DECISION),
    r"^%s%s(?:forget|scrap|disregard|never ?mind|scratch) (?:about )?(?:the |that |what |our )" % (_POLITE, _CAN_YOU),
    r"\b(?:is|are|was|we are|were|im|isnt|arent|not|aint|dont|doesnt|wont)\b[^.;,]*\b(?:not|isnt|arent|aint|dont|doesnt)?\b ?(?:\w+ ){0,4}(?:any ?more|any longer|after all)\b",
    r"\bno longer (?:\w+ ){0,2}(?:locked|final|approved|frozen|fixed|true|holds?|appl(?:y|ies)|valid|stands?|in force|need|have to|bound|required|the case|a rule|banned|off limits|decided|sticking|doing|using|going)\b",
    r"\b(?:un-?(?:approved?|lock(?:ed)?|fr(?:ee|o)zen?|fr(?:ee|o)ze)|unlocking|unfreezing)\b",
    r"\b(?:doesnt|does not|dont|do not|no longer) (?:apply|hold|stand|count)s?\b",
    r"\btake the lock off\b|\b(?:is|its|are) (?:open|up for (?:grabs|discussion|debate)|back on the table|undecided|unlocked)(?: again| now)?\b|\bopen again\b|\bback on the table\b",
    r"\b(?:changed|change) (?:his|her|their|our|my|its) minds?\b[^.;]*\b(?:so|scrap|drop|forget)\b",
    r"\b(?:is|are|was|got) (?:reversed|overturned|overruled|withdrawn|cancelled|canceled|rescinded|lifted|void|dead|scrapped|dropped|revoked)\b",
)
_WHOLE_BACK = re.compile(r"^%s(?:undo|revert|forget|cancel|delete|remove|drop|scrap|never ?mind|ignore)(?: about)?(?: (?:it|that|this|them|all|everything|all of (?:it|that)|please|now|then))*[.!]*$" % _POLITE)


_CALLED_BACK = _any(
    r"\b%s\b[^.;]*\b(?:is|are|was|were|has been|have been|been|got) (?:now |all )?(?:off|revoked|gone|dropped|released|scrapped|void|cancelled|canceled|lifted|not valid|invalid|obsolete|outdated|removed|deleted|withdrawn|retired|dead|over|released|scrapped)\b" % _A_DECISION,
    r"\b%s\b.*(?:[?:,.;-]|\bwe are|\bwe) ?(?:please )?(?:we are |we |just |you can )?(?:drop(?:ping)?|cancel(?:l?ing)?|bin(?:ning)?|delete|deleting|remov(?:e|ing)|scrap(?:ping)?|forget(?:ting)?|releas(?:e|ing)|lift(?:ing)?|kill(?:ing)?|toss|ditch(?:ing)?|strike|unpin)\b" % _A_DECISION,
    r"\b(?:dropping|cancel(?:l?ing)|binning|deleting|removing|scrapping|releasing|lifting|ditching|relaxing|reopening|unpinning) (?:the|that|our|this)\b[^.;]*\b%s\b" % _A_DECISION,
    r"\b(?:client|director|sup|supervisor|editorial|production|they|he|she) (?:has |have |just )?(?:re-?opened|un-?approved|revoked|took back|pulled|reversed|withdrew)\b|\bunpin\b|\bno longer the\b",
)


#: What a line that takes something back can say in its place: that is the news.
_INSTEAD = _any(
    r"\bstays?\b|\bremains?\b", r"\b(?:is|are) (?:the way|the (?:new|official|only) )", r"\bthe (?:new|official) \w+(?: \w+){0,5} (?:is|are)\b",
    r"\bfor the rest of\b|\bfrom (?:now|here) on\b|\bgoing forward\b", r"\bwe (?:use|are using|go with|are going with)\b")


def _instead(low: str) -> bool:
    parts = [part.strip() for part in _CLAUSES.split(low) if part and part.strip()]
    return len(parts) > 1 and any(_INSTEAD.search(p) and not _TAKES_BACK.search(p) and not _CALLED_BACK.search(p) and len(p.split()) > 2 for p in parts)


#: "Actually, scrap ...": said on the way to what the line says. "No" only with its comma: "no drop shadows" is a rule.
_SECOND_THOUGHT = re.compile(r"^\W*(?:(?:(?:ok|okay|so|um|actually|wait|hmm+|on second thought)\b|no(?=\s*[,.;:!-]))[\s,.;:!-]*)+(?=\w)", re.IGNORECASE)


def without_second_thought(line: str) -> str:
    return _SECOND_THOUGHT.sub("", line)


def _takes_back(low: str) -> bool:
    """Broad on purpose: the caller still needs a saved decision that the line is about."""
    low = without_second_thought(low)
    if _WHOLE_BACK.match(low) or re.search(r"\?[ \W]*$", low):
        return False
    return bool(_TAKES_BACK.search(low) or _CALLED_BACK.search(low))


# -- what a line can be besides a decision -------------------------------------------------

#: "Only render 1 to 10" is work for now, unless the line says that this is settled. Naming the client, the
#: final frames or a locked camera says nothing of the kind.
_SETTLED_RUN = (r"\b(?:from now on|no exceptions|always|never(?! mind)|signed (?:it|that|this|them) off|as (?:agreed|approved|decided)|"
                r"(?:thats|that is|its|it is|this is|is) (?:now )?(?:the|our|a) (?:\w+ )?rule|"
                r"(?:thats|that is|its|it is|this is) (?:now |been )?(?:approved|agreed|decided|settled|locked|final|signed off)|"
                r"(?:we|they|everyone|client|director|supervisor|sup|dp|producer) (?:have |has |all )?(?:approved|agreed|decided|signed off)(?! (?:the|all|every|\d))|"
                r"(?:on|for|across) (?:this|our|the whole|the entire) (?:show|project)(?! \w))\b")
#: Said about the whole line, these leave nothing settled in it.
_OPEN = _any(
    r"\bnotes? to (?:self|myself)\b|\b(?:not|never|yet to|cant|cannot) ma(?:de|ke) up (?:my|our|his|her|their) minds?\b",
    r"\b(?:maybe|perhaps|possibly|probably|presumably|might|not sure|unsure|no idea|dunno|dont know|dont remember|cant remember|cannot remember|undecided|tbd|tbc|to be (?:decided|confirmed)|thoughts)\b",
    r"\b(?:i think|i reckon|i guess|i suppose|i feel like|im thinking|we are thinking|thinking (?:of|about)|im tempted|tempted to|leaning|im inclined|inclined to|toying|considering|debating|torn between|on the fence|wondering|i wonder|could go either way|either way)\b",
    r"\b(?:i wish|if only|hopefully|hoping|fingers crossed|wouldnt it|it would be (?:nice|good|great)|would be (?:nice|good|great|cool)|could be worth|worth (?:trying|a try|freezing|looking|considering))\b",
    r"\b(?:what if|suppose|supposing|imagine|say we|hypothetically|in theory|if (?:we|they|he|she|the (?:client|director|sup|dp|producer)|it (?:gets|is)|i|you) [^,.;]*\b(?:then|wed|id|we could|we would|would|might|could|will|well|do we)\b)",
    r"\b(?:should probably|we should|you should|we could|we can probably|id (?:say|like|want|prefer|love|rather|go)|i would (?:say|like|prefer)|would prefer|might want|may want|wants? to (?:see|try|look|talk|discuss)|waiting (?:on|for)|pending|still (?:deciding|discussing|open|waiting|talking|arguing|debating|figuring)|havent (?:made up|decided|settled|agreed|locked|signed)|hasnt (?:made up|decided|settled|agreed|approved|signed|been)|(?:is|are|its|thats|was|been|have) not (?:yet |been )?(?:decided|settled|agreed|locked|final|approved|signed)(?: yet)?|nobody (?:has )?(?:decided|signed|approved|agreed|knows)|yet to)\b",
    r"\bremember (?:the|that) .*\b(?:lol|haha|lmao)\b|\b(?:took|take|takes) it back\b|\b(?:saying|labell?ed|titled|named|called) (?:approved|final|locked)\b",
    r"\b(?:help me|how (?:do|can|would|to)|best practice|is it normal|the difference between|apparently|supposedly|i heard|rumou?r|somewhere about|theres a rule|there was a rule)\b",
    r"\b(?:remember (?:when|how|the time|that time|that (?:show|job|project|shot|one) |back when|those|last)|do you remember|might remember|i remember|remember\?|used to|back in the day|(?:my|our) (?:old|last|previous|former)|(?:on|in) (?:the|our|my) (?:last|previous|old) (?:show|job|project|gig|studio|film|movie|place)|last (?:show|project|job|gig|time)|the old show|years ago|at my last|one day|some ?day|usually|normally|generally|typically|tend to|tends to|most of the time|often)\b",
    r"\b(?:just for (?:this|now|the|a)|for now|for the (?:moment|time being|next|test)\b|temporarily|for a (?:sec|second|minute|moment|test|bit)|as a test|while (?:you|we|i)|until (?:i|we|you|then|after|tomorrow|later)|when youre done|once youre done|for this (?:test|one|render|step|change|edit|part|pass|bit|run)|for the next|this time|till (?:i|we|you)|in the meantime|right now|at the moment|currently|for today|today only|yet, just)\b",
    r"\b(?:then|and then|but then) (?:they|he|she|the client|the director) (?:changed|reversed|un)|\bchanged their minds?\b|\bagain, classic\b",
    r"\b(?:someone|somebody) (?:changed|locked|moved|deleted|set|broke|touched|at)\b|\blocked by\b|\bi (?:cant|cannot|couldnt) (?:edit|change|move|select|open|touch|unlock|find|see|get|save)\b|\b(?:wont|doesnt|didnt|isnt|arent) (?:let|work|working|update|updating|cook|cooking|load|loading|save|saving|open|respond|move|show|showing|render|rendering|connect|look)\b",
    r"\b(?:a|such a|total) mess\b|\bnever (?:correct|right|works?|settles?|match\w*|lines? up|the same|looks?)\b",
    r"\block(?:ed|s|ing)? (?:up|off)\b|\bno matter (?:what|how\w*) (?:i|we)\b|\bback in (?:the|my|school|\d)|\bwere told\b|\bfor this (?:\w+ )?(?:render|version|take|test|preview|angle) only\b|\buntil the \w+ (?!show|end)\w+|\bso far\b(?!,)|\bonly for this (?:angle|render|test|take|preview)\b|"
    r"^(?:please |ok |so |just )*only (?:render|re-?render|sim|simulate|cache|cook|run|play|flipbook)\b(?!.*%s).*\b(?:(?:\d+|an?|one|two|half an) ?(?:hours?|hrs?|h|minutes?|mins?|frames?)|frames? \d+|\d+ ?(?:-|to) ?\d+)\b" % _SETTLED_RUN,
    r"\b(?:should be|must be|has to be|looks? like it(?:s| is)?) (?:a bug|broken|wrong|the reason|because|a mistake)\b|\bthats wrong\b|\bis that (?:why|right|intentional|normal|ok)\b",
    r"\bkeeps? \w+ing\b(?! (?:to|it) (?:at|to))|\b(?:crash|crashes|crashed|crashing|glitch\w*|flicker\w*|fail(?:s|ed|ing)?|errors?|hang(?:s|ing)?|freezes|freezing)\b(?! (?:on the|so|in|was|with|at))|\bwhen(?:ever)? i\b",
)

#: Talk. A line that also says in so many words that a thing is settled can hold some.
_CHATTER = _any(
    r"\b(?:wtf|ugh|argh|driving me|annoying|weird|for some reason|lol|haha|lmao|thanks|thank you|thats all for|good morning|morning!|brb|hold on|one sec|hang on|gimme a)\b",
)
#: Settled once something else has happened, so not yet.
_NOT_YET = _any(
    r"\b(?:until|once|till?|when|as soon as) [^.,;]*\b(?:signed off|signs off|approve[sd]?|locked|final|decided|agreed|settled)\b",
    r"^%sif\b|[,.;] ?(?:so |and |but )?(?:why|what|whats|how|where|wheres|who|which)\b(?! (?:we|ever|the client|they) )|\bany (?:good|tips|tricks|ideas?|chance)\b" % _POLITE,
    r"\bbefore you\b",
)
_NOBODY = re.compile(r"\b(?:nobody|no one|noone|never|nothing|dont|do not|rule|policy|always|no exceptions)\b")

#: Work Houdini can do. A line that opens with one of these is an order.
_WORK = (r"(?:re-?(?:cache|render|sim|build|name|run|cook|export|wire|link|place|set)|set|add|make|create|build|change|move|bump|raise|lower|drop|push|pull|bring|swap|switch|put|turn|render|cache|rename|point|fix|delete|remove|kill|connect|wire|plug|lock|"
         r"scatter|copy|duplicate|save|export|write|load|import|open|undo|redo|try|flip|rotate|scale|resize|scrub|play|cook|simulate|sim|dial|crank|brighten|darken|match|"
         r"increase|decrease|reduce|double|halve|assign|apply|replace|insert|merge|split|group|ungroup|select|hide|unhide|display|bypass|enable|disable|mute|unmute|reset|clean|tidy|"
         r"organi[sz]e|convert|bake|update|adjust|tweak|animate|keyframe|key|parent|unparent|aim|frame|center|centre|align|snap|smooth|subdivide|remesh|extrude|bevel|boolean|"
         r"blast|trim|crop|pipe|feed|hook|link|unlink|reload|refresh|rebuild|generate|give|take|shift|nudge|warm|cool|soften|sharpen|tint|blur|fade|swing|tilt|pan|zoom|submit|"
         r"publish|check|find|look|run|start|stop|pause|resume|continue|finish|do|redo|test|compare|isolate|pin|rig|wedge|randomi[sz]e|offset|shorten|extend|lengthen|cut|go|get|grab|throw|slap|stick|drag|plug|expose|desaturate|saturate|thicken|thin|widen|narrow|tighten|loosen|swap out|dim|flatten|fill|colou?r|paint|shade|relight|let me see|let me look|lets see|lets try)")
_ORDER = re.compile(r"^%s%s(?:quickly |now |also |first )?%s\b(?! (?:to be |is|are|was|were|stays?|will|has|have|goes|never|always|must|comes|light|of|instancing|time|exposure|settings|count|rate|range|size|limit|cap|res|resolution|samples|files?|layers?|passes|names?|sims?|caches|nodes|versions?|frames)\b)" % (_POLITE, _CAN_YOU, _WORK))
#: An order inside a line needs the thing it is for: "publish first" is part of a rule.
_DO_IT = re.compile(r"^%s%s%s (?:up |down |out |off |on |in )?(?:it|the|a|an|them|that|this|these|those|some|one|my|our|\d[\w.]*|me)\b(?! (?:in|down)$)" % (_POLITE, _CAN_YOU, _WORK))
#: The same words said of how to go on: an order now, or a rule. Alone they aren't sure.
_HOLD = re.compile(r"^%s(?:%s)(?:keep|leave|hold|lock|freeze|use|stick|respect|preserve|maintain|treat|limit|cap|dont|do not|never|always|no|avoid|stay)\b" % (_POLITE, _CAN_YOU))

# -- the ways to say that it is settled ----------------------------------------------------

_SCOPE = (r"(?:(?:on|for|in|of|through(?:out)?|across|over)(?: the| this| our)?(?: (?:rest|whole|entire|remainder|duration|length|full|all|of|the|this))* ?"
          r"(?:show|project|job|film|movie|production|sequence|seq|episode|series|season|spot|campaign|commercial|block|act|pipeline|studio|feature|gig))")
_POINTS = tuple((n, _any(*parts)) for n, parts in (
    (4, (
        r"\b(?:house|team|show|studio|standing|new|our|project|lookdev|naming|pipeline|hard|general|golden|department) (?:rule|order|policy|convention|law|standard)\b(?! (?:somewhere|about))",
        r"\b(?:is|are|its|was|been) (?:now |officially |all |already )?(?:confirmed|closed|rejected|banned|mandatory|ratified|validated|fixed)\b|\b(?:approved|confirmed|validated|locked|signed off|agreed|decided|cleared) (?:by|with|at|on|as|for|in)\b|\bconcluded\b|\bsettled (?:it|this|that|on)\b|\b(?:they|he|she|client|director|sup) signed (?:it|that|this)\b|\bnot revisiting\b|\bfor the avoidance of doubt\b|\bmade up (?:my|our|his|her|their) minds?\b|\bi am calling it\b|\bim calling it\b|\ba (?:creative|hard|final) lock\b|\b(?:its|now) official\b|\bthe official\b|\bwe are agree\b|\b(?:studio|show|project)[ -]wide\b|\bdone debating\b|\bis the way (?:now|forward|to go)\b|\boff the table\b|\b(?:is|are) \S+(?: \w+)?, done[.!]*$",
        r"\b(?:decision|call|ruling|verdict|rule|policy|convention|naming|standard|agreed|decided)(?: \w+){0,3} ?: ",
        r"\bfor the (?:rest|remainder|duration) of\b|\bfrom here on\b|\bstanding\b[.!]*$|\bclosed[.!]*$|\bmy call\b|\bnot up for\b|\bwhat we do (?:now|here)\b",
        r"\b(?:remember|keep in mind|bear in mind|note|noted|make a note|take note|for the record|on (?:the )?record|write (?:this|that|it) down|write down|^log|\blog (?:this|that|it)|save (?:this|that|it)? ?as a (?:decision|rule|note)|(?<!the )(?<!a )record)\b(?: that| this| down| going forward|,|:| the fact)* ?(?=\w+ \w+)(?!(?:to me|for me|for (?:the )?artists?)\b)",
        r"\b(?:from now on|from here on(?: out| in)?|going forward|moving forward|from today|from now(?=[.!,]|$)|as of (?:today|now|this)|starting (?:today|now)|henceforth|at all times)\b",
        r"\b(?:decided|we decided|i decided|weve decided|its decided|decision(?: is| made|:)|(?:ive |weve |i |we )?made (?:the|a|my|our) call|final (?:answer|decision|call|word)|the call is|(?:thats|its|is) (?:the|my|our|his|her|their|a) (?:\w+ )?(?:call|decision|rule|convention|standard|policy|law|cap|ceiling|limit|number|look|one we (?:ship|use|go with|keep))\b)",
        r"\b(?:we|weve|we have|i|ive|they|theyve|everyone|all|both|productions?|layout|lookdev|editorial|lighting|fx|comp|team)(?: have| has| all| finally| just| already| and \w+)* (?:agreed|settled|landed|locked|committed|signed off|picked|chose|chosen|ruled|approved|standardi[sz]ed|finali[sz]ed|frozen|froze)\b",
        r"\b(?:settled|agreed|locked|decided|approved|confirmed|final|sorted)[.!]*$",
        r"^%s(?:settled|agreed|locked|decided|approved|confirmed|final|new rule|house rule|rule|policy|convention|standard|\w+ rule|standing (?:order|rule))\b ?(?:on|for|with|from [\w ]+|in|is|here|going forward)*[ ,:!.]" % _POLITE,
        r"\b(?:thats|its|this is|that is|is|are|and) (?:now |officially |all )?(?:final|locked|settled|permanent|frozen|agreed|decided|set in stone|non[- ]negotiable|not up for (?:debate|discussion)|not changing|not negotiable|off limits|off[- ]limits|retired|banned|forbidden)\b(?! (?:render|frame|comp|output|check|pass|image|picture|gather))",
        r"\b(?:no exceptions?|end of (?:story|discussion)|period|full stop|no debate|not negotiable|non[- ]negotiable|done arguing|case closed|set in stone|whatever anyone says|no matter what|no matter who asks|ever\.?$|always\.?$|every time\.?$)",
        r"\b(?:signed off|signs off|sign ?off is in|signed it off|signed that off|has signed|got approved|been approved|been signed|is approved|are approved|was approved|were approved|is locked|are locked|is frozen|are frozen|approved the|approved it|approved this|approved that|gave (?:the|it|us) (?:the |a )?(?:ok|nod|green light|thumbs)|green ?lit|greenlighted|bought off|blessed)\b",
        r"\b(?:we are|were|im|i am|well be|we will be|sticking|staying)(?: \w+){0,2} (?:going with|sticking with|sticking to|staying with|staying on|staying at|committing to|locking|freezing|settling on|standardi[sz]ing on|holding (?:at|to|it)|keeping (?:it|the|all|this|that|to)|not (?:using|doing|converting|touching|changing|building|baking|going|simming|rendering|allowing|having|adding|shipping))\b",
        r"\b(?:sticking|sticks|stick) (?:with|to)\b(?! the ground)",
        # The value or the thing first, then what it is from here: "40mm is the lens for this shot", "3 to 1 is how he is lit".
        r"^%s-?[\d.]+(?: ?(?:to|x|by) ?[\d.]+)?(?: ?%%|[a-z]+)?(?: [a-z]+)? (?:is|are) (?:the|our|this|what|how|where|now|production)\b" % _POLITE,
        r"^%s[\w.-]+(?: \w+){0,2} it is\b(?! (?:not|too|a|an|the)\b)" % _POLITE,
        r"\bis what (?:we|goes|every\w*|gets|ships?|the \w+ gets)\b|\b(?:thats|that is) (?:how|where|what) (?:we|it|they|the \w+)\b|\bwhats (?:gonna|going to) be used\b|\b(?:is|are) how (?:we|this|the|all|every)\b",
        r"\bwe (?:always )?(?:ship|deliver|name|bake|light with|keep|hold|leave) (?:[\w#./]+ ){1,6}?(?:at|in|with|like|alone|as|into)\b|\bwe (?:keep|hold) (?:it|them|that|like)\b",
        r"\b(?:lives?|travels|carries|goes|going) (?:[\w-]+ )?(?:on|in|to|into|through|across|there|with) (?:[\w-]+ )?(?:all|every|each|this (?:show|seq\w*|character)|the show|there|now)\b|\bwhere (?:it|the \w+) lives\b",
        r"\b(?:dont|do not|not to be|nobody) (?:touch|change|move)\w*(?: (?:it|that|them))? ?(?:again|any ?more)?[.!]*$|\bstop second[- ]guessing\b|\bdone changing\b|\bnowhere else\b|\b(?:is|its|are) not up for (?:discussion|debate)\b|\bisnt up for\b|\bfixed rule\b|\bno more changes?\b|\bsame (?:on|for|in) (?:any|every|all)\b|\bgoing with\b|\b(?:it|that|this|they|which) (?:wont|will not|is not going to|isnt going to|not gonna|does not|doesnt) change\b|\bsits at (?:exposure|intensity|roughness|temperature|kelvin|samples) -?[\d.]+ and (?:does not|doesnt|will not|wont) move\W*$|\b(?:take|treat|see) (?:it|this|that) as (?:a |the )?(?:rule|given|standard)\b|\b(?:thats|this is|its) our \w+|\bfor good\b|\bcanon\b|\bpolicy[.!]*$|\b(?:permanent|frozen|sold)[.!]*$|\bacross the board\b|\bthroughout[.!,]*(?:$| )",
        r"\b(?:director|client|art dep\w*|art director|supe?|supervisor|producer|dp) (?:picked|closed|chose|signed|bought|approved|locked|froze|was clear)\b|\bsettled with\b|\b(?:house|show|studio) (?:standard|defaults?)\b",
        r"\b(?:is|are) the (?:[\w-]+ ){1,4}now\b|\bwill be (?:the \w+|-?[\d.]+\w*)[.!]*$|\bnothing (?:else|other)[.!]*$",
        r"\b(?:(?:is|are|its|we are|im|i am) (?:staying|leaving|keeping|holding)|(?<!that )(?:stays|remains)) (?:[\w-]+ ){0,5}(?:at|on|as (?:it|they) (?:is|are)|where (?:it|they) (?:is|are)|-?\d)",
        r"\b(?:is|are|its) (?:good|fine|right|perfect|great|spot on|where (?:i|we) want (?:it|them)) (?:at|on|with)?[^,;]*[,.;]? ?(?:and |so )?(?:leave|keep) (?:it|them|that) (?:there|at that|that way|as is|like that|alone)\b",
        r"\block(?:ed|ing)? (?:it|this|that|them|him|her)? ?(?:in|down)\b",
        r"(?<!that )(?<!always )\b(?:stays|remains|is to (?:stay|remain|be)|are to (?:stay|remain|be)|(?:must|will|shall|all|both|lights|caches|renders|sims|files|names|colou?rs|materials|cameras) (?:stay|remain))\b(?! (?:on|off|black|dark|red|empty|stuck|the same|like that|there|blank|grey|gray|visible|selected|in memory|up|awake|late|here|tuned)? ?(?:when|even|after|if|until|unless|although|though|no matter)\b)",
        r"\b(?:the (?:client|director|sup|supervisor|dp|producer|lead|brand|agency|studio|network|broadcaster|brand team)|producers|clients|directors|dps|sups) (?:\w+ )?(?:wants|insists|requires|demands|hates|rules|says|said|asked for|chose|picked|called|decided|approved|locked|prefers|vetoed)\b",
        r"\b(?:creative|client|sup|supervisor|director|dp|producer|lead|production)s? (?:call|note|decision|direction|request|mandate|number|rule|approved)\b",
        r"\b%s\b.*\b(?:is|are|uses?|only|never|always|no|gets?|we|at|goes)\b|\b(?:is|are|uses?|only|never|always|no|gets?|we|at|goes|with)\b.*\b%s" % (_SCOPE, _SCOPE),
    )),
    (3, (
        r"\b(?:is|are) (?:always|never|only)\b|\b(?:always|never|ever)[.,!]|\b(?:sits?|sitting|between|range is) (?:between )?[\d.]+ (?:and|to) [\d.]+|\bkeep it that way\b|\bsame page\b|\bcaps? at\b|\bthe (?:maximum|minimum|max|min|highest|lowest|most|least)\b|\bno \w+(?: \w+){0,3} (?:over|above|under|below|after|before|in|on|to|for|from)\b|\b(?:no|not) more\b",
        r"\b(?:never|dont ever|do not ever|dont you ever|not ever|must not|mustnt)\b(?! (?:seen|saw|got|had|heard|mind|been|settles?|works?|worked|finish\w*|loads?|loaded|cooks?|cooked|updates?|updated|shows? up|stops?|stopped|ends?|ended|listens?|noticed|knew|thought|understood|tried|used|moves|moved|happens|happened|converge[sd]?|resolve[sd]?|liked|really|quite|did|does|made|asked|wanted|needed|shaded|realised|realized|matches|matched|fails?)\b)",
        r"^%s(?:no|nobody|no one|noone|none|zero|nothing|only|anything|anyone|everyone|everybody|all|every|each|any)\b.*\b(?:goes?|gets?|is|are|has|have|use[sd]?|must|touch\w*|leaves?|ships?|write[sd]?|writes|writing|render\w*|under|over|above|below|through|on|in|for|at|published?|publish\w*|cache[sd]?|sublayers?|starts?|needs?|wears?|lives?|come|comes|before|without|only|allowed|to)\b" % _POLITE,
        r"\b(?:nobody|no one|noone|anyone (?:doing|who|using|caught)|everyone (?:must|uses|has to)|nothing (?:goes|gets|leaves|ships|renders?|is|above|below|over|under))\b",
        r"\b(?:max(?:es|ed)? out|maxes|tops? out|cap(?:s|ped)?(?: is| at| it| for| on|:)|is capped|ceiling|hard limit|upper limit|lower limit|limit (?:is|of|for|\d)|at most|at least|no (?:more|less|fewer|higher|lower|brighter|darker|wider|longer|bigger|smaller) than|never (?:over|above|below|under|more|less|exceeds?)|not (?:over|above|below|under|to exceed)|(?:is|are) the (?:most|max|maximum|minimum|min|least|limit|ceiling|floor|cap)|maximum (?:is|of)|minimum (?:is|of)|max (?:is|of|\d)|min (?:is|of|\d)|tops\b|or (?:under|less|below|fewer)\b|dont go (?:over|above|below|under|past|outside|beyond)|nothing (?:over|above|below|under)|outside (?:that|of that)|anywhere from|somewhere (?:from|between)|lives? between|(?:is|are) allowed|exceeds?)\b",
        r"^%s(?:leave|keep) (?:the |our |my )?[\w ]{2,40} (?:alone|as is|as it is|untouched)[.!]*$|^%s(?:dont|do not|never) (?:ever )?(?:touch|move|change|edit) (?:the|our|my) [\w ]{2,30}[.!]*$" % (_POLITE, _POLITE),
        r"\b(?:only|exclusively)[.!]?$|\b(?:only|everywhere|across the board)\b(?=[ ,.!]|$).*",
        r"\b(?:we|they|artists|lighters|animators|fx|comp|lighting|layout|lookdev) (?:only|always|never|all) \w+",
        r"\b(?:we|i) (?:picked|chose|went with|go with|settled|standardi[sz]e|standardi[sz]ed)\b|\b(?:called|calling) it\b|\blets call it\b",
        r"\b(?:is|are) (?:done|handled|made|built|added|kept|owned|rendered|delivered|named|versioned|padded|stored|written|set) (?:in|by|at|to|with|as|on|under)\b.*\b(?:not|never|only|always|no)\b",
        r"\b(?:is|are|its|thats) (?:the|our|this) (?:look|standard|one|spec|delivery|convention|number|target|starting point|aov set|aovs|format|default|baseline|naming|ruling|plan|hero|approved)\b|\bthats (?:our|the) \w+\b",
        r"\b(?:stay|staying|remain|must (?:always|be|have|go|change|stay)|has to (?:stay|be|remain)|have to (?:stay|be|remain))\b(?! (?:on|off)? ?(?:when|even|after|if|until|unless)\b)",
        r"\b(?:is|are) (?:banned|forbidden|not allowed|out|dead|retired|gone|fixed|frozen|locked|off limits|mandatory|required)\b",
        r", (?:not|and not|never) (?:the |an? |in |on |by |with )?[\w.%]+(?: [\w.%]+){0,3}$",
        r"\b(?:we|the show|this show|production) (?:wont|will not|do not|dont|will never|will always|will only) \w+",
        r"\b(?:is|are) (?:off|on|out) (?:for|on|through|across|in) (?:the )?(?:whole|entire|all|every|this)\b",
    )),
    (2, (
        r"\b(?:every|all|any|each|always|everything|whole|entire)\b",
        r"\b(?:because|bc|since|cause|so that|otherwise|continuity|the rig depends|depends on it|story thing|brand)\b",
        r"^%s(?:the |our |this |that |all |every |each |hero |main |any )?[\w./$ -]{2,60}? (?:is|are|renders?|comes?|goes|gets?|go|runs?|lives?|starts?|begins?|ends?|use|uses|sits?|works?|owns?|covers?|reads?|has|have|holds?|keeps?|happens?|shoots?|delivers?) (?!(?:gorgeous|great|nice|ok|fine|good|bad|too|really|very|so|broken|slow|wrong|weird|blown|missing|gone|empty|black|noisy|still|already|just|all|also|being|almost|ready|done$|up$|about|going|a bit|a little|kind of|sort of|there$|here$|running|cooking|rendering|clipping|crash\w*)\b)" % _POLITE,
        r"\b(?:we|well) (?:use|shoot|render|work|deliver|keep|do|publish|cache|sim|version|name|build|have|put|store|run|start|drop|avoid|comp|light|bake|write|treat|hold|always|convert)\b",
        r"^%s(?:lock|freeze|treat|limit|cap)\b" % _POLITE,
        r"^%s(?:keep|leave|hold|maintain|use|stay|stick)\b.*\b(?:at|to|on|under|below|above|between|alone|within|off|in|for)\b" % _POLITE,
        r"^%s(?:dont|do not|avoid) \w+" % _POLITE,
        r"\bto stay\b|\bfor good\b|\bas is\b|\bnot \d",
        r"\b(?:good enough|enough|exactly what)\b",
        r"\b(?:instead of|rather than|over)\b",
    )),
    (1, (
        r"\d",
        r"\b(?:client|director|sup|supervisor|dp|producer|lookdev|layout|editorial|production|comp|lighting|fx|farm)\b",
        r"\b(?:wants?|asked|said|called|chose|needs?)\b",
    )),
))
#: Plain facts, feelings and reports: the subject acts by itself, or the talk is about work under way.
_MINUS = tuple((n, _any(*parts)) for n, parts in (
    (6, (
        r"^%s(?:i (?:have |just |already |also )?(?:did|modified|changed|tried|moved|set|made|added|turned|deleted|see|got|get|had|was|cant|cannot)|sharpness|somebody|someone)\b" % _POLITE,
        r"\b(?:reads?|looks?) like\b|\bin maya\b|\bdidnt (?:catch|hear|get|see|understand)\b|\bnot (?:thrilled|happy|feeling)\b|\bhas no effect\b|\bdoes not react\b",
        r"^%s(?:im|i am|my|ill|ive (?:been|got|never|just)|hes|shes|theyre) \b(?!.*\b(?:my call|fixing|standing|stays|locking|freezing|decided|calling|keeping|holding|sticking|made the call|settled|signed)\b)" % _POLITE,
        r"^(?!.*\b(?:settled|agreed|decided|signed|locked|final|approved|stays|from now|keep it)\b).*\b(?:gorgeous|love|loving|amazing|beautiful|sick|awesome|stunning|sweet|coffee|lunch|dinner|party|office|weekend|holiday|birthday)\b",
        r"\btook \d+ (?:hours?|minutes?|days?|mins?|hrs?|seconds?)\b|\b(?:finished|overnight|died|blew up|blown up)\b",
        r"\b(?:setup|set up|expression|script|slider|button)\b|\bconstraint\b(?! net)",
        r"\b(?:nobody|no one|noone) ever \w+ed\b|\b(?:cant|cannot) stay (?:empty|this|that|like)\b|\bshould (?:feel|look|read)\b|^\d+ [a-z]+ (?!(?:\w+ ){0,2}(?:is|are|it)\b)",
    )),
    (3, (
        r"\b(?:the producer|the client|they|he|she) keeps?\b",
        r"\b(?:is|its|are) (?:at|on|set to|sitting at) [\d.]+(?: \w+)?$",
        r"\b(?:defaults?|by default|default)\b",
        r"\b(?:noisy|slow|slower|broken|wrong|weird|smearing|clipping)\b(?=[.!]*$)",
        r"\b(?:the|this) (?:scene|file|hip|node|sim|render|hda|viewport|farm) (?:always|never|is always|is never)\b",
        r"\b(?:look|looks|looked|looking|seems?|seemed|feels?|felt)\b",
        r"\b(?:was|were|had) (?:at|on|in|a|the|fine|ok|good|working)\b",
    )),
))
_HAS_SUBJECT = re.compile(r"[^\W\d_]{3,}")
_CLAUSES = re.compile(r"(?:[.;!?](?!\d)(?=\s|$)|,(?!\d)| - | -- |\band\b|\bbut\b|\bbecause\b|\bbc\b|\bso\b(?= (?:it|that|dont|keep|leave|never|always|dont))|\bcause\b)")


def _weigh(low: str) -> tuple:
    """``(says it is settled, says it is a rule, points)``."""
    got = {n: bool(marks.search(low)) for n, marks in _POINTS}
    points = sum(n for n, hit in got.items() if hit) - sum(n for n, marks in _MINUS if marks.search(low))
    return got[4], got[3], points


#: After an order, only these say that its result is to stay. "And always" could be part of the work.
_STAYS_SO = _any(
    r"\b(?:leave|keep|hold|lock|holding|keeping|leaving) (?:it|that|them|this|those|him|her|every|all|the)\b.*\b(?:for (?:the|this|good|all)|from|there|at that|that way|locked|in|on|at|under|below|to|so|forever|permanently|like that)\b",
    r"\b(?:thats|that is|its|this is|which is|it is)\b.*\b(?:level|standard|final|permanent|locked|approved|ceiling|cap|max|maximum|limit|rule|convention|call|number|look|where it stays|how we|what we|the one|official|settled|agreed|decided|for good|holding|staying|signed)\b",
    r"(?<!that )\b(?:stays|stay there|staying|is to stay|remains)\b|\bto stay\b|\b(?:so|then|and) (?:it|that|they) (?:stays?|holds?|never|always|doesnt change)\b",
    r"\b(?:from now on|from here on|from here|going forward|moving forward|no exceptions|never again|for good|permanent(?:ly)?|from today)\b",
    r"\bfor (?:the rest of |the whole |the entire |all of )(?:the |this )?(?:show|project|job|sequence|seq|film|production|episode|series|shoot)\b|\b(?:on|for|across|in) (?:this|the) (?:whole |entire )?(?:show|project|job)\b",
    r"\b(?:signed (?:it |that |this )?off|approved|locked|agreed|decided|settled|final(?:i[sz]ed)?)\b",
    r"\b(?:we are|we|were|well) (?:\w+ ){0,2}(?:never|always|only|not|done|sticking|standardi[sz]\w*|keeping|holding)\b|\b(?:and|,|\.) ?(?:never|dont ever|nobody|no one|no|all|every|everything|nothing)\b.*\b(?:again|anywhere|ever|there|exceptions?|show|move|touch\w*|change[sd]?|all|cache[sd]?|this|seq|past|over|above|on)\b",
    r"\b(?:wants|insists|requires|supervisors?|sups|directors?|clients?|producers?) (?:it|on|that|them|call|note|decision)\b",
    r"\bdont (?:let|ever|touch|change|move)\b.*\b(?:after|again|ever|anyone|anybody|move|that|it)\b",
    r"\b(?:standard|house rule|must|director choice|director\w* call)\b|\bthe (?:rule|standard|cap|limit|ceiling|max|convention) (?:is|for|on)\b|\b(?:is|as) (?:the|our) (?:max|cap|limit|ceiling|standard|rule|new)\b",
)
_NOT_KEPT = _any(r"\b(?:keep|leave|hold)\b[^.;]*\bbut\b", r"\bfor (?:now|this|the next|a|today)\b(?! (?:show|project|job|whole|entire))")


#: Work asked for in the middle of a line.
_REQUEST = _any(
    r"\b(?:please|pls|plz)\b(?! (?:treat|consider|nobody|no one|all|everyone|every|hold everyone|remember|note|respect|stick|keep to|dont|do not|never))",
    r"\b(?:give|get|bring|carry|set|put|make|add|cache|build|name|wire|hook|let) (?:it|me|them|this|one|another|that|us|the)\b(?! (?:final|a day))",
    r"\b(?:i|we|this|that|it|the \w+) (?:need|needs|want|wants) (?!that\b|every|all\b|[^.;]*\b(?:no exceptions|from today|from now on|always|everywhere)\b|to (?:stay|remain|be locked|be kept)\b|versions?|no\b|it to stay|everything|[^.;]*\bto (?:stay|remain) (?:at |on )?(?:-?\d|as it is|where it is|off\b))",
    r"\bneeds? (?:karma|lights?|a|an|some|to be)\b|\bwould (?:do it|fix|solve)\b|\bset (?:one|that|this) up\b|\b(?:second|another) one\b|^(?:just )?need\b",
)
#: SYNAPSE's own switches have their own words.
_OURS = re.compile(r"\blocal[ -]only\b|\b(?:alerts?|updates|notifications?|sight|picture check) (?:on|off|quiet)\b|\bcaches? (?:on|to) (?:auto|manual)\b")
_NEVER = re.compile(r"^%s(?:(?:dont|do not) ever|never|always)\b(?! mind)" % _POLITE)
_YET = re.compile(r"\b(?:yet|till?|until|else|another|for me)\b|^%s(?:dont|do not) .*\banything\b" % _POLITE)
_FOR_GOOD = _any(
    r"\b(?:from now on|from here on|from here|going forward|moving forward|no exceptions|never|for good|permanent(?:ly)?|always|(?<!that )stays|(?<!it )to stay)\b",
    r"\b(?:signed|approved|locked|agreed|decided|settled|final|standard|rule|convention|cap|ceiling|call|policy)\b",
    r"\b(?:for|on|across|in|of) (?:the |this |our )?(?:rest of |whole |entire |all of )?(?:the |this )?(?:show|project|job|sequence|seq|film|production|episode|series)\b",
    r"\bat (?:that|it) now\b|\b(?:leave|keep|hold|lock) (?:it|that|them) (?:there|that way|at that|in)\b",
)


def _parts(low: str) -> list:
    """The line cut where a new thought can begin."""
    return [part.strip() for part in _CLAUSES.split(low) if part and part.strip()]


def _wants_work(low: str) -> bool:
    """Something in the line is to be done now, also when it isn't said first."""
    return bool(_REQUEST.search(low)) or any(_DO_IT.match(part) for part in _parts(low))


def _tasks(low: str) -> list:
    """The parts of a line that takes something back which ask for other work: "and push in"."""
    return [part for part in _parts(low)[1:] if re.match(_POLITE + _CAN_YOU + _WORK + r"\b", part) and not _TAKES_BACK.search(part)
            and not _CALLED_BACK.search(part) and not _WHOLE_BACK.match(part)]


def has_work(line: str) -> bool:
    return bool(_tasks(fold(line)))


def without_work(line: str) -> str:
    low = fold(line)
    for part in _tasks(low):
        low = low.replace(part, " ")
    return low


# -- putting the last edit right -----------------------------------------------------------

_ONE = r"(?:one|ones|light|lights|lamp|cam|camera|node|shot|frame|side|way|prim|material|setting|parm|slider|value|number|axis|direction|end|object|geo|mesh|file|layer|pass)"
#: "No, the key", "I meant the roughness", "wrong one": it says that the edit missed, whenever it is said.
_MISSED = _any(
    r"^\W*(?:(?:ah|oh|um|uh|er|hm+|well|ok|okay|hey)\b\W*)*(?:no|nope|nah|nono|oops|whoops|woops|sorry|my bad|wait|argh|actually no)(?:\W*[,.:;!-]+|(?= (?:no|not|wait|i|we|you|the|that|thats|this|its|it|sorry|my)\b))",
    r"\b(?:i|we) (?:actually |really |just |only )?(?:meant|said|asked (?:for|you)|was (?:talking|asking|thinking|after|on) ?(?:about|for|of)?|wanted|was referring)\b(?! (?:that )?(?:we|its|it is)\b)",
    r"\bwrong \w+|\b(?:the )?other %s\b|\bnot (?:that|this|those|these|it|him|her|there)\b(?: %s)?(?=\W|$)" % (_ONE, _ONE),
    r"\byou (?:\w+ )?(?:changed|moved|picked|grabbed|set|took|did|got|hit|used|touched|swapped|edited|turned|made|went|put|renamed|flipped|scaled|rotated|mixed|misread|misunderstood)\b",
    r"\bshould(?:ve| have| of) been\b|\bwas(?:nt| not)? (?:supposed|meant) to\b|\bback ?wards?\b|\b(?:other|wrong) way (?:round|around)\b|\bmixed (?:up|them|it)\b|\bmisread\b|\bnot what i\b|\bi typed\b|\btypo\b",
)
#: One thing against another. Right after an edit that names the thing that was meant.
_AGAINST = _any(
    r", not (?:the |a |an |on |in |at |to )?[\w./-]+(?: \w+){0,2}[.!;](?: |$)",
    r"(?:^|[\s,.;:(-])not (?:the |a |an |on |in |at |to |by |for |from |my |our )?-?[\w./]+(?: [\w./-]+){0,3}\W*$", r"^\W*not (?:the |a |on |in |at |to |by )?[\w./-]+(?: \w+){0,3}\W*[,.;:-]",
    r"\bonly\W*$|\binstead\b|\brather\b|\b(?:is|was|are|were) the ones?\b|\bthe one (?:that|with|on|in|at|by|near|next|behind|under|called|named)\b|\bexclude\b|\bnot \w+, ",
    r"^\W*(?:its|thats|that is|it is) (?:the|a|an|on|in|my) [\w -]+(?:\W|$)", r"\bby (?:half|a|one|two|\d[\d.]*) (?:a )?(?:stops?|frames?|units?|degrees?|percent)\b",
)
#: Also meant for later: "no, 65mm, and that's the lens for the whole sequence".
_AND_KEEP = _any(
    r"\b(?:from now on|from here on|going forward|moving forward|for good|permanent(?:ly)?|no exceptions|(?<!was )(?<!is )always|(?<!i )(?<!you )never|every ?time|stays?|staying|to stay|remains?|remember)\b",
    r"\b(?:locked|agreed|signed off|approved|decided|settled|house rule|convention|standard|our (?:rule|policy)|(?:is|its|thats) (?:final|the (?:rule|call|limit|cap)))\b",
    r"\b(?:every|all(?: the| our)?|each) (?:shots?|sequences?|scenes?|close ?-?ups?|wides?|finals|renders?|assets?|cameras?|files?|lights?|names?|versions?)\b",
    r"\b(?:for|on|across|in|of|through(?:out)?) (?:the |this |our |all )?(?:rest of |whole |entire |all of )*(?:the |this )?(?:show|project|job|sequence|seq|film|production|episode|series)\b",
    r"\blives? (?:\w+ )?now\b|\b(?:from|starting) (?:now|today|this point|here)\b|\bwhat we (?:ship|deliver|use|run|go|light)\b|\b(?:frozen|canon|standing order|sold|continuity)\b|\bis how (?:we|this|the)\b|\bfor every(?:body|one)\b|\b(?:house|show) \w+\b",
    r"\b(?:leave|keep|hold) (?:it|that|them)(?: (?:there|that way|at that|like that|at|in|on|dry|off)\b|\W*$)",
)


_VERB = re.compile(r"\b(?:is|are|was|were|be|will|has|have|had|goes?|gets?|runs?|stays?|lives?|sits?|uses?|starts?|ends?|does|do|its|thats|we|they|he|she|matches|holds?|wants?|needs?|\w+s it)\b")
_PRAISE = re.compile(r"^\W*(?:good|great|perfect|nice|sold|yes|yep|yeah|ok|okay|cool|done|lovely|right|fine)\b")


def _names_it(low: str) -> bool:
    """It begins with a bare name: "the sim density", "only the far ridge", "off"."""
    head = (_parts(low) or [""])[0]
    return bool(head) and len(head.split()) <= 7 and not _VERB.search(head) and not _PRAISE.match(head) and not _ORDER.match(head)


def corrects(line: str, after_edit: bool = False) -> bool:
    """It says that the last edit missed what was meant. ``after_edit``: the line before this one
    changed the scene, so "the fill, not the key" says which one was meant."""
    low = fold(line)
    return bool(_MISSED.search(low) or after_edit and (_AGAINST.search(low) or _names_it(low)))


def _only_named(line: str) -> bool:
    low = fold(line)
    return not _MISSED.search(low) and not _AGAINST.search(low)


#: Under this a statement hardly settles anything. Above it the line may be a decision that ``read`` misses.
MAY_SETTLE = 0.45
_ONE_OF_THEM = re.compile(r"^\W*(?:the )?(?!f\d)[a-z]+[ _-]?(?:[a-z]|\d{1,2})\W*$")        # "cam A", "cam_B", "light 2"
_ASKED_FOR = re.compile(r"(?:^|[,.;:!?] ?|\b(?:and|so|just|now) )(?:add|copy|make|give|get)\b|\b(?:please|pls|plz|(?:can|could|would) (?:you|we|i|it)|i'?d like|we need|i need|i want)\b")
#: With all it needs beside it, an order: "render frames 1001-1005 at 640x360".
_OPENS_WITH_WORK = re.compile(r"^\W*(?:(?:ok|okay|now|and|then|so|just|hey|synapse)\W+)*(?:render|light|put|set|build|create|scatter|place|import|bring|assign|start|run|do|use)\b")
#: Orders without a value of their own: "render the whole range", and a setup by its name, "light rig with a warm key".
_ORDERS_WORK = re.compile(r"^\W*(?:(?:ok|okay|now|and|then|so|just|hey|synapse)\W+)*render (?:it|this|that|frames?|(?:the )?(?:whole|full|entire|frame|range|shot)|an?|\d+)\b")
_NAMED_SETUP = re.compile(r"^\W*(?:(?:an?|new|another|now|then|and|ok) )*(?:[\w-]+ )?(?:light(?:ing)? (?:rig|setup)|rig|camera|cam|material|mat|shader) (?:with|on|at|for|around)\b")
_COULD_YOU = re.compile(r"\b(?:can|could|would|will) you\b")


def no_new_setup(line: str, after_edit: bool, full: bool = False, unused: bool = False, given: bool = False) -> bool:
    """Whether a new light rig, camera, material or render is the wrong answer to this line, though it names one:
    it puts the last edit right ("not the key, the fill", "cam A"), or may settle something that ``read`` missed
    ("key to fill sits at 4:1 on every night ext"). ``full``: the line gives all that the setup needs to know.
    ``given``: at least some of it. ``unused``: it has words that the setup would leave out."""
    from .decision_words import BIAS, WEIGHTS
    low = fold(line)
    if after_edit:
        if _MISSED.search(_COULD_YOU.sub(" ", low)) or _ONE_OF_THEM.match(low):
            return True
        named = given and _NAMED_SETUP.match(low)
        if not full and not named and (_AGAINST.search(low) or unused and _names_it(low)):
            return True
    ordered = _ASKED_FOR.search(low) or _ORDERS_WORK.match(low) or full and _OPENS_WITH_WORK.match(low)
    return not ordered and settles(line, WEIGHTS, BIAS) >= MAY_SETTLE


_AGAIN = re.compile(r"\b(?:re-?do|do (?:it|that|this|them) (?:over|again))\b")
_STEP_BACK = re.compile(r"\b(?:un-?do|revert|roll ?back|ctrl|cntrl|cmd|control|command|history|steps?)\b")


def do_it_over(line: str, after_edit: bool) -> bool:
    """"I meant the count, can you redo": the work again on the right thing, and no step of Houdini's history."""
    low = fold(line)
    rest = [w for w in _AGAIN.sub(" ", low).split() if len(w) > 2]
    return after_edit and len(rest) > 3 and bool(_AGAIN.search(low)) and not _STEP_BACK.search(low)


# -- work that only mentions a decision -----------------------------------------------------

_SETTLED = (r"(?:agreed|decided|settled|approved|signed[ -]?off|sign[ -]?off|locked(?: in| down)?|picked|chose|chosen|landed|okayed|oked|ok.d|confirmed|discussed|"
            r"ruled|nailed(?: down)?|committed|cleared|green-?lit|said|asked for|wanted|noted|established|finali[sz]ed)")
_PEOPLE = r"client|director|sup|supe|supervisor|dp|dop|producer|agency|lead|team|production|studio"
_WHO = (r"(?:we|they|i|you|he|she|everyone|production|editorial|(?:the |our )?(?:\w+ )?(?:clients?|directors?|art director|sup|supe|supes|supervisor|dp|dop|producer|agency|lead|team|"
        r"lookdev|layout|comp|brand|studio))")
_SOME = r"(?:(?:have|had|has|ve|all|already|both|previously|originally|just|finally|last|once|recently) )*"
_WHEN = (r"(?:(?:,? ?(?:on|to|upon|with|for|in|at|about|as|earlier|before|already|yesterday|today|last (?:week|time|night|review)|this (?:morning|week)|(?:on )?(?:mon|tues|wednes|thurs|fri)day|"
         r"in (?:the )?(?:dailies|review|the meeting)))\b)*")
_RULING = r"(?:decisions?|rules?|rulings?|notes?|limits?|caps?|agreements?|calls?|conventions?|approvals?|sign[ -]?offs?|spec|brief|standards?|polic(?:y|ies)|guidelines?)"
#: Words that point back at a decision, and settle nothing: "the approved level", "what we agreed", "per the note".
_POINTS_BACK = _any(
    r"\b(?:what(?:ever)?|where(?:ver)?|as|like|how|than|which|(?:the|that|those|an|every|any)(?: [\w.-]+){1,4}?)(?: that| which)? %s %s%s\b%s" % (_WHO, _SOME, _SETTLED, _WHEN),
    r"\b(?:back|return|reset|revert|restore)(?: (?:it|this|that|them|the [\w.-]+))? to %s\b%s" % (_SETTLED, _WHEN),
    r"\b(?:as|like|the way) (?:was |it was |its been |previously |already |originally )*%s\b%s" % (_SETTLED, _WHEN),
    r"\b(?:what|the \w+(?: \w+)? (?:that|which)) (?:was|were|got|has been|had been|is|are) (?:already |previously |originally )?(?:agreed|decided|settled|approved|signed off|locked(?: in)?|chosen|picked)\b%s(?=\W*(?:$|,|so\b|and\b|please\b))" % _WHEN,
    r"(?<!thats )(?<!that is )(?<!its )(?<!is )(?<!are )(?<!now )\b(?:the|our|an|that|those|its|his|her|their|my|same|already)(?! (?:\w+ )?(?:%s)s? (?:\w+ )?(?:signed|agreed|decided|settled|approved|confirmed|okayed|locked|chosen)(?: ?off)? ?(?:the|an?|that|this|it|its|on|at|for|to|in|all|every|\d|\W|$))(?: (?!(?:is|are|was|were|be|stays?|gets?|got|has|have)\b)\w+){0,2}? (?:agreed|decided|settled|approved|signed[ -]off|locked(?:[ -](?:in|down))?|chosen|confirmed|okayed)(?:[ -]upon| on)?(?: (?!by\b|with\b|and\b|so\b|for\b|from\b|now\b)[\w.-]+)?" % _PEOPLE,
    r"\b(?:per|as per|following|follows?|according to|based on|given|because of|due to|under|within|inside|in line with|in keeping with|consistent with|respect(?:s|ing)?|honou?r(?:s|ing)?|obeys?|match(?:es|ing)?|meets?|stick(?:s|ing)? (?:to|with)|"
    r"keep(?:s|ing)? (?:to|with|within)|staying (?:in|within|inside|under)|go(?:es|ing)? by|by|to|against|break(?:s|ing)?|violat(?:es|ing)|over|above|past|ignor(?:es|ing)|like in|from|with|on)"
    r" (?:the|our|that|this|his|her|their|my|yesterdays|todays|last \w+)(?: [\w-]+){0,2}? %s\b(?:(?: (?:we|they|he|she|i) (?:\w+ )?(?:set|made|gave|wrote|have|had|got|took|agreed|agreed on))?%s)" % (_RULING, _WHEN),
    r"\b(?:the|our|that|his|her|their|yesterdays)(?: [\w-]+){0,2}? (?:decisions?|rules?|rulings?|agreements?|sign[ -]?offs?|approvals?|limits?|notes?|calls?|conventions?) (?:about|on|for|from|we|they) (?:the |our )?[\w.-]+(?: (?:made|set|gave|had|agreed|agreed on))?",
)
_WISH = re.compile(r"\b(?:should|shouldnt|needs? to|has to|have to|ought to|supposed to|(?:i|we) (?:want|need)|id like|i would like|(?:doesnt|dont|does not|didnt|isnt|not) (?:match|follow|respect|look)\w*|please|pls|(?:can|could|would|will) you)\b")
_FOLLOW = re.compile(r"^%s%s(?:follow|stick (?:to|with)|respect|honou?r|obey|go (?:with|by|back to)|keep (?:to|within|in line)|apply|stay (?:within|under|inside)|make sure|be sure|base|bring|back to|restore|revert|reset|return|correct|conform|fit|get)\b" % (_POLITE, _CAN_YOU))
#: These change something, and never ask for a list: "swap in the hdri everyone agreed on".
_CHANGES = re.compile(r"^%s%s(?:set|add|swap|change|move|raise|lower|drop|bump|turn|replace|apply|use|rename|fix|match|switch|scale|rotate|assign|tint|render)\b" % (_POLITE, _CAN_YOU))
#: The last one of something, and nothing settled: "render the final frame".
_LAST_ONE = re.compile(r"\bfinal (?=(?:frames?|renders?|image|picture|output|layer|node|merge|cook|pass|quality|comp|version|null|(?:frame )?range|lop|rop|stage|geo|mesh|result|look|gather|position|shot|resolution|res|samples?|cache|sim)\b)")


#: Whose decision it is, said after it: ", the lead set that cap". Read as an order, "set" hid the decision.
_WHOSE = re.compile(r"(?<=\w)\s*[,;(]\s*(?:and )?(?:the |our )?(?:%s) (?:set|made|gave(?: us)?) (?:that|this) %s\b\)?" % (_PEOPLE, _RULING), re.I)


def without_whose(line: str) -> str:
    return _WHOSE.sub("", line or "")


def mentions(line: str) -> bool:
    """It asks for work and names an earlier decision while it does: "bring the key back to the
    approved level". Nothing new is settled, unless the rest of the line does that."""
    low = fold(line)
    if not low or len(low) > _LONGEST or not _POINTS_BACK.search(low):
        return False
    rest = " ".join(_POINTS_BACK.sub(" ", low).split())
    if _takes_back(low) and (not _POINTS_BACK.match(low) or _takes_back(rest)):
        return False                                # "forget what we agreed on the lens"
    if not (_ORDER.match(low) or _FOLLOW.match(low) or _FOLLOW.match(rest.lstrip(" ,.;:-")) or _WISH.search(low) or _wants_work(low) or _ORDER.match(rest.lstrip(" ,.;:-")) or _wants_work(rest)):
        return False
    left = by_marks(rest.strip(" ,.;:-"), taken_back=False)
    return not (left.kind in (SAVE, BOTH) and left.sure)


def read(line: str, *, taken_back: bool = True, after_edit: bool = False) -> Said:
    """What the line says about a decision. ``sure`` False: ask before saving. Without ``taken_back``
    a line that seems to withdraw one is read as a statement, for a caller that found none to withdraw.
    A correction of the last edit is work. It is a decision too only where it says that it is to stay."""
    cut = without_whose(line)
    if cut != (line or ""):
        said = read(cut, taken_back=taken_back, after_edit=after_edit)
        if said.kind in (SAVE, BOTH):
            return said                             # else it was part of what was decided
    said = _read(line, taken_back)
    if (said.kind != LIST or _CHANGES.match(fold(line))) and mentions(line):
        return NONE
    if said.kind not in (SAVE, BOTH) or not corrects(line, after_edit):
        return said
    marked = by_marks(line, taken_back=taken_back)      # what the words' weights say alone isn't enough here
    keeps = _AND_KEEP.search(fold(line)) or marked.kind and marked.sure and _only_named(line)
    return Said(BOTH) if keeps and not said.guess else NONE


def _read(line: str, taken_back: bool) -> Said:
    said = by_marks(line, taken_back=taken_back)
    if said.kind not in ("", SAVE) or not is_statement(line):
        return said
    from .decision_words import BIAS, WEIGHTS
    likely = settles(line, WEIGHTS, BIAS)
    if likely > SURE_ABOVE and not _HOLD.match(fold(line)):
        return Said(SAVE)
    if said.kind and not said.sure:
        return said
    if said.kind:
        return said if likely >= DOUBT_BELOW or _SAYS_SO.search(fold(line)) else Said(SAVE, sure=False)
    return Said(SAVE, sure=False, guess=True) if likely > ASK_ABOVE else said


# -- plain statements: "hero res is 4k, proxies 1k" ----------------------------------------

#: Measured on lines held back from the weighing (scripts/train_decision_words.py --check).
ASK_ABOVE, DOUBT_BELOW, SURE_ABOVE = 0.57, 0.3, 0.87
#: Lower once the model has answered and changed nothing: an offer under its reply stops no work.
OFFER_ABOVE, OFFER_ORDER_ABOVE = 0.47, 0.62
_SAYS_SO = re.compile(r"^%s(?:remember|note|noted|for the record|keep in mind|bear in mind|make a note|log|record|decision|decided|rule|new rule|house rule|policy|convention)\b|\b(?:locked|final|approved|agreed|decided|settled|stays?|staying|remains?|leaving|leave it there|always|never|signed)\b" % _POLITE)


#: A question or an order that isn't put as one: "gain at ctrl, any idea whose business that is".
_ASKS_INSIDE = re.compile(r"\b(?:any idea|any clue|no clue|confused|curious|wonder\w*|whose|why|how come|(?:any(?:one|body)|who) knows?|(?:dont|do not) (?:\w+ ){1,5}anything)\b")


def orders(line: str) -> bool:
    low = fold(line)
    return bool(_ORDER.match(low)) and not _A_NAME.match(low)


def might_settle(line: str) -> bool:
    """Close enough to a decision to say, after the reply, that it wasn't saved."""
    from .decision_words import BIAS, WEIGHTS
    if read(line).kind in (SAVE, BOTH):
        return True
    low, likely = fold(line), settles(line, WEIGHTS, BIAS)
    if is_statement(line):
        return likely > OFFER_ABOVE
    # "Render the crowd as its own pass so comp can grade it" can be a rule as well as an order.
    return likely > OFFER_ORDER_ABOVE and not ("?" in low or _ASKS.match(low) or _ASKS_INSIDE.search(low) or _OPEN.search(low))


#: "Render cameras start at 1001", "publish location is assets/geo": a thing's name that begins like an order.
_A_NAME = re.compile(r"^\W*(?:render|frame|cache|key|fill|scale|flip|publish|wedge|comp|sim|light|display|group|export|test|scatter|paint|tint|blur|crop|center|centre|save|build|merge|point|pin|rig|cut|colou?r) "
                     r"(?!(?:the|an?|it|that|this|these|those|them|some|all|every|each|my|our|your|to|at|up|down|out|only|just|and|when|before)\b)"
                     r"(?:[\w./-]+ ){1,5}?(?:is|are|starts?|sits?|goes|lives?|stays?|gets?|runs?|ends?|comes?|belongs?|has|have)\b")


def is_statement(line: str) -> bool:
    """It says something, and doesn't ask, order, wonder, list or take back."""
    low = fold(line)
    return bool(low) and len(low) <= _LONGEST and not low.startswith("/") and "\n\n" not in line and len(_HAS_SUBJECT.findall(low)) > 0 and not (
        ("?" in low and not _TAG.search(low)) or _ASKS.match(low) or _ASKS_INSIDE.search(low) or (_ORDER.match(low) and not _A_NAME.match(low)) or _OPEN.search(low) or _OURS.search(low)
        or _WHOLE_BACK.match(low) or _takes_back(low) or _lists(low) or _asks_for_all(low) or _wants_work(low))


def word_marks(line: str) -> set:
    """Its words, pairs of words and word endings. Numbers, paths and names count as such only."""
    low = re.sub(r"[/$][\w./<>$#-]{3,}", " PATH ", fold(line))
    low = re.sub(r"\b[a-z]*_\w+|\b(?=\w*\d)(?=\w*[a-z])\w{4,}", " NAME ", low)
    low = re.sub(r"-?(?:\d+(?:[.]\d+)?|[.]\d+)", " 0 ", low)
    words = re.findall(r"[a-zA-Z]+|0|[,;:.!?=]", low)
    ends = ["^", *words, "$"]
    return {"w " + w for w in words} | {"b %s %s" % pair for pair in zip(ends, ends[1:])} | {
        "s " + w[-3:] for w in words if len(w) > 4} | {"n%d" % min(len(words) // 4, 6)}


def settles(line: str, weights: dict, bias: float) -> float:
    """0 to 1: how much a statement's words are like those that settle something."""
    known = [weights[m] for m in word_marks(line) if m in weights]
    return 1 / (1 + math.exp(-(sum(known) / len(known) ** .5 + bias))) if known else 0.0


_VALUE_IT_IS = re.compile(r"^%s-?[\d.]+[a-z%%]* it is\W*(?:final|done|then|from now)?\W*$" % _POLITE)


def by_marks(line: str, *, taken_back: bool = True) -> Said:
    """:func:`read` by the ways people say that a thing is settled, alone."""
    low = fold(line)
    if not low or len(low) > _LONGEST or low.startswith("/") or "\n\n" in (line or "") or _OURS.search(low):
        return NONE
    if _TOLD_YOU.search(low) or not _OF_THE_SCENE.search(low) and (_lists(low) or _asks_for_all(low)):
        return Said(LIST)
    if taken_back and _takes_back(low) and not _instead(low):
        return Said(UNDO)
    asks = "?" in low and not _TAG.search(low)
    first = _ORDER.match(low)
    if first and asks:                      # "can you turn it off? we never use it on background"
        head, _, tail = low.partition("?")
        if tail.strip() and "?" not in tail and _STAYS_SO.search(tail) and not _OPEN.search(tail):
            return Said(BOTH)
    if asks or (_ASKS.match(low) and not first):
        return NONE
    if _OPEN.search(low) or (_CHATTER.search(low) and not _weigh(low)[0]) or (_NOT_YET.search(low) and not _NOBODY.search(low)):
        return NONE
    if first:
        low = _LAST_ONE.sub("", low)
        rest = low[first.end():]
        parts = _parts(low)
        after = " , ".join(parts[1:]) if len(parts) > 1 else rest
        if _NOT_KEPT.search(rest):
            return NONE
        if len(parts) > 1:
            return Said(BOTH) if _STAYS_SO.search(after) or any(_weigh(part)[0] for part in parts[1:]) else NONE
        return Said(BOTH) if _STAYS_SO.search(rest) and _FOR_GOOD.search(rest) else NONE
    if len(_HAS_SUBJECT.findall(low)) < 2 and not _VALUE_IT_IS.match(low):
        return NONE
    settled, rule, points = _weigh(low)
    if _wants_work(low):
        return Said(BOTH) if settled and points >= 4 else NONE
    if _HOLD.match(low) and not settled and not (_NEVER.match(low) and points >= 5):    # "keep the fill at 2" may be for this step only
        return Said(SAVE, sure=False) if points >= _HOLDS and not _YET.search(low) else NONE
    if (settled and points >= 4) or (rule and points >= 5):
        return Said(SAVE)
    return Said(SAVE, sure=False) if (settled or rule) and points >= _MAYBE else NONE
