"""Does a reply say something was saved for later, when nothing was?

"Noted, I'll remember that." is a claim: the artist stops keeping it in their
own head. This reads the reply for words that say a decision, note or rule was
kept, and asks whether a call in this request kept one. Text and call records
only: no tools, no Qt, no hou.

A sentence that can be read two ways is not a claim: offers, questions,
refusals, conditions, files and caches, and talk about an earlier decision.
"""
from __future__ import annotations

import re
from typing import List

#: The tools that write a decision or a memory entry that lasts. synapse_light_by_role
#: stores its own rule too, and says so in its result.
SAVING_TOOLS = frozenset({"synapse_decide", "synapse_add_memory", "synapse_memory_write"})
_SAVES_ON_THE_SIDE = "synapse_light_by_role"

NOTHING_SAVED = ("Nothing was saved in this request. To keep it, say it as a decision, "
                 "for example: the camera stays at 35mm.")
#: The same above an offer to save the line, which says how.
NOTHING_SAVED_YET = "Nothing was saved in this request."
NOT_CONFIRMED = ("Saving was not confirmed. Ask what was decided before relying on it.")

_ADV = (r"(?:(?:also|now|then|just|already|successfully|duly|officially|formally|safely|"
        r"gone\s+ahead\s+and|made\s+sure\s+and)\s+)*")
_IT = r"(?:it|that|this|those|these|both)"
_WHOSE = r"(?:(?:the|your|my|our|this|that|a)\s+)?(?:(?:project|show|shot|scene|team|studio)(?:'s)?\s+)?"
#: Where a kept thing goes.
_PLACE = (r"(?:(?:on|in|into|to|onto)\s+" + _WHOSE +
          r"(?:(?:standing|naming|lighting|render(?:ing)?|camera|house)\s+)?"
          r"(?:decisions?(?:\s+(?:list|log|record|book))?|records?|file|memory|notes|rules?(?:\s+list)?|"
          r"rule\s*book|log|ledger|books)\b(?!\s+(?:node|prim|wrangle|light)s?\b))")
_PAST = (r"(?:saved|noted|recorded|logged|remembered|memori[sz]ed|stored|filed|registered|"
         r"jotted(?:\s+(?:it|that|this))?(?:\s+down)?|written\s+(?:it\s+|that\s+|this\s+)?down|"
         r"wrote\s+(?:it\s+|that\s+|this\s+)?down|documented)")
#: "committed", "added", "put", "written": a claim only with a place to go.
_MOVED = r"(?:added|committed|put|written|wrote|entered|placed|pinned|captured|locked)"

#: "I added it to memory", "added a note": words about a record, not about a new node.
_FILING = re.compile(r"\badded\b(?=\s+(?:(?:it|that|this)\s+)?" + _PLACE
                     + r"|\s+(?:a|an)\s+(?:\w+\s+)?(?:note|record|memo|entry)\b(?!\s+(?:node|light|null)))", re.I)

_CLAIMS = [re.compile(p, re.I) for p in (
    # "I've saved", "we have noted", "I also wrote that down", "I made a note"
    r"\b(?:I|we)(?:'ve|\s+have)?\s+" + _ADV + _PAST + r"\b",
    r"\b(?:I|we)(?:'ve|\s+have)?\s+" + _ADV + r"(?:made|taken|took|added|left)\s+(?:a\s+)?(?:\w+\s+)?"
    r"(?:note|record|memo|entry)\b",
    r"\b(?:I|we)(?:'ve|\s+have)?\s+" + _ADV + _MOVED + r"\b[^.!?]{0,60}?\s" + _PLACE,
    # "I'll remember", "I won't forget", "I will keep that in mind", "SYNAPSE will remember"
    r"(?:\b(?:I|we)(?:'ll|\s+will)|\bSYNAPSE\s+will|^\W*will)\s+(?:(?:now|also|be\s+sure\s+to|make\s+sure\s+(?:to|I))\s+)?"
    r"(?:remember|memori[sz]e|save|record|log|store|note|make\s+(?:a\s+)?note|jot|write\s+(?:it|that|this)\s+down|"
    r"(?:keep|bear|hold)\b[^.!?]{0,40}?\b(?:in\s+mind|on\s+(?:record|file)|noted|saved|remembered)|"
    r"add\b[^.!?]{0,40}?" + _PLACE + r")\b",
    r"\b(?:I|we)\s+(?:won't|will\s+not|shan't)\s+forget\b|\b(?:I|we)\s+(?:have|'ve)\s+got\s+that\s+"
    r"(?:noted|saved|written\s+down)\b|\b(?:will\s+be|'ll\s+be|gets?)\s+(?:remembered|saved|recorded|logged|stored|noted)\b",
    # "Saved: ...", "Got it, logged that ...", "Okay, noted."
    r"(?:^\W*|[,:]\s+|\band\s+|\b(?:done|ok(?:ay)?|sure|understood|got it)\b\W+)" + _ADV +
    r"(?:saved|noted|recorded|logged|stored|filed(?:\s+away)?|remembered|jotted(?:\s+down)?|written\s+down)"
    r"(?=\s*(?:$|[.!,:;)\u2013\u2014-])|\s+(?:that|this|it|as|to|in|into|under|on|for|the|your|a|and|both|why)\b)",
    r"(?:^\W*|[,:]\s+)" + _ADV + r"(?:added|committed|entered|written)\s+(?:(?:that|this|it)\s+)?" + _PLACE,
    r"(?:^\W*|[,:]\s+)(?:making|made|taking)\s+(?:a\s+)?note\b|(?:^\W*|[,:]\s+)(?:saving|logging|recording|noting|storing)\s+"
    + _IT + r"\b",
    r"^\W*(?:(?:new|your|the|that)\s+)?(?:decision|rule|preference)\s+(?:is\s+|has\s+been\s+)?(?:saved|noted|recorded|logged|stored|set)\b",
    r"\b(?:I|we)(?:'ve|\s+have)?\s+" + _ADV + r"(?:set|made|recorded)\s+(?:the|this|that|your|a)\s+(?:decision|rule|preference)\b",
    r"\bgot\s+" + _IT + r"\s+(?:noted|saved|recorded|logged|written\s+down)\b",
    r"(?:\bis|'s)\s+now\s+(?:a\s+)?(?:saved|recorded|stored|logged)\s+(?:decision|rule|preference|note)\b",
    r"\bconsider\s+" + _IT + r"\s+(?:noted|saved|recorded|logged|remembered|done\s+and\s+noted)\b",
    r"\bduly\s+noted\b",
    r"\b(?:I|we)(?:'ll|\s+will)\s+(?:now\s+)?(?:treat|consider)\s+[^.!?]{1,40}?\s+(?:as\s+)?(?:fixed|locked|settled|final|decided)\b",
    r"(?:^\W*|[,:]\s+|\b(?:I'm|I\s+am)\s+)lock(?:ing|ed)\s+(?:" + _IT + r"\s+)?in\b(?!\s+(?:place|the\s+\w+\s+node))"
    r"|\b(?:that's|that\s+is|it's|it\s+is)\s+(?:now\s+)?locked\s+in\b(?!\s+place)",
    # "has been stored", "is now on record", "it's in memory", "went into the log"
    r"(?:\b(?:is|are|has\s+been|have\s+been|was|were|gets|got)|(?:it|that|this|note|decision|rule|choice|preference)'s|\bnow)\s+"
    r"(?:(?:now|also|safely|officially|duly|been)\s+)*(?:saved|noted|recorded|logged|remembered|stored|"
    r"filed|written\s+down)\b",
    r"(?:\b(?:is|are|sits|lives|went|goes|has\s+gone)|(?:it|that|this)'s|\b(?:has|have)\s+been\s+" + _MOVED +
    r"|\b(?:is|are|was|were|got)\s+(?:(?:now|also)\s+)?" + _MOVED + r"|^\W*" + _ADV + r"now)\s+(?:(?:now|also|officially)\s+)*" + _PLACE,
    r"\b(?:I|we)\s+(?:now\s+)?have\s+" + _IT + r"\s+(?:noted|saved|recorded|written\s+down|on\s+(?:record|file))\b",
    r"\b(?:choice|decision|rule|preference|call)\s+(?:is\s+)?(?:now\s+)?locked\s+in\b(?!\s+place)",
)]

#: Before the claim, these make it an offer, a condition, a refusal or a question.
_UNSURE = re.compile(
    r"\b(?:if|whether|unless|once|when|whenever|until|can|could|would|may|might|should|shall|"
    r"want|like\s+me|let\s+me\s+know|happy\s+to|need(?:s|ed)?\s+to|how\s+to|in\s+order\s+to)\b|\blet's\b", re.I)
_NOT = re.compile(r"\b(?:not|no|nothing|none|never|neither|nor|unable|fail\w*|cannot|without)\b|n't\b", re.I)
#: After a claim: "I'll remember it if you say so", "saved? no."
_IF_AFTER = re.compile(r"\b(?:if\s+you|once\s+you|when\s+you\s+(?:confirm|say|tell)|unless\s+you)\b", re.I)
_EARLIER = re.compile(
    r"\b(?:earlier|previously|yesterday|already|back\s+then|a\s+while\s+ago|(?:last|previous|prior|an?\s+earlier)\s+"
    r"(?:week|month|session|time|turn|request|message|conversation|chat|shot|monday|tuesday|wednesday|thursday|friday)|"
    r"(?:days?|weeks?|months?)\s+ago|(?:on|back\s+in)\s+(?:monday|tuesday|wednesday|thursday|friday|january|february|"
    r"march|april|june|july|august|september|october|november|december|\d{4}-\d\d))\b", re.I)
_REPORTS = re.compile(r"\b(?:you(?:'ve)?\s+(?:said|asked|told|wrote|mentioned|typed|saved|recorded|noted)|"
                      r"according\s+to|as\s+(?:noted|saved|recorded|logged|stored)|the\s+(?:log|record|note|decision)\s+says)\b", re.I)
#: A file, or something the scene keeps: saving it is not keeping a decision.
_THING = re.compile(
    r"\$[A-Z]\w*|(?:^|\s)(?:[A-Za-z]:)?[\\/][\w.$-]+[\\/]|\.(?:hip\w*|usd[acz]?|exr|png|jpe?g|tiff?|bgeo(?:\.sc)?|"
    r"vdb|abc|fbx|obj|hda|json|py|txt|md|mov|mp4|log)\b|"
    r"\b(?:(?<!on )(?<!to )files?(?!\s+(?:it|that|this)\b)|hips?|hip\s*file|caches?|cached|renders?|rendered|images?|EXRs?|presets?|"
    r"networks?|USDs?|stages?|disk|folders?|director(?:y|ies)|paths?|snapshots?|flipbooks?|geometry|HDAs?|assets?|"
    r"checkpoints?|backups?|cop(?:y|ies)|versions?|exports?|sequences?\s+of|keyframes?|keys?\s+(?:at|on)|attributes?|"
    r"points?|primitives?|console|reports?|screenshots?|thumbnails?|clipboard|shelf|desktop\s+layout|the\s+scene|nodes?|subnets?|layers?)\b", re.I)
#: "saved the decision", "saved that the cache stays on disk": the words name a decision.
_A_DECISION = re.compile(r"^\W*(?:(?:the|your|that|this|a)\s+)?(?:\w+\s+){0,2}?(?:decision|rule|preference|choice|note\b)|"
                         r"^\s*that\s+(?=\w+\s+\w+)", re.I)
_TIME_SAVED = re.compile(r"^\s*(?:you|us|me|time|a\s+(?:step|click|trip)|some|\d+\s*(?:GB|MB|seconds?|minutes?))\b", re.I)


def _sentences(text: str) -> List[str]:
    from synapse.panel.change_claims import _plain
    parts = re.split(r"(?<=[.!?;])\s+|\n+|\s*[\u2013\u2014]\s*|\s+-{1,2}\s+|\s+(?=\()"
                     r"|,\s+(?=(?:but|though|although)\b)"
                     r"|,\s+(?=(?:(?:do|would)\s+you|want|shall|should\s+I|anything|can\s+I|ok(?:ay)?\?|right\?))",
                     _plain(text or ""))
    return [p.strip() for p in parts if p and p.strip()]


def _is_claim(sentence: str, match) -> bool:
    before, said, after = sentence[:match.start()], match.group(), sentence[match.end():]
    # "I set it, and saved ..." : only the words since the last break colour the claim.
    lead = re.split(r"[,:]\s+(?=(?:and\s+|so\s+)?(?:I|we)\b)|\b(?:but|so)\b", before + " ")[-1]
    lead = re.sub(r"\bno\s+(?:problem|worries)\b", "", lead, flags=re.I)
    said_without_forget = re.sub(r"\b(?:won't|will\s+not|shan't)\s+forget\b", "", said)
    if _UNSURE.search(lead) or _NOT.search(lead) or _NOT.search(said_without_forget):
        return False
    if re.match(r"\W*(?:nothing|none|no\b|not\b)", after, re.I) or _IF_AFTER.search(after):
        return False
    if re.match(r"\s*(?:in|out|on)\s+to\b", after):
        return False        # "I logged in to check"
    if _EARLIER.search(sentence) or _REPORTS.search(sentence):
        return False
    if re.search(r"\bsaved?$", said, re.I) and _TIME_SAVED.match(after):
        return False
    if _A_DECISION.match(after) or re.search(r"\b(?:remember|forget)$", said, re.I):
        return True         # a file is saved, not remembered
    # A file or a scene thing near the claim: in its subject, or in what follows it up to a new clause.
    object_ = re.split(r",\s+|\s+(?:and|so)\s+(?=(?:I|we|the|it)\b)", after)[0]
    if re.match(r"\s*:", object_) and not re.match(r"\s*:\s*(?:\$|[A-Za-z]:|/)", object_):
        object_ = ""        # "Saved: <the decision itself>"
    subject = lead.rsplit(",", 1)[-1]
    return not _THING.search(" ".join((subject, said, object_)))


def claims_save(reply: str) -> bool:
    """True when the reply says something was, or will be, kept."""
    for sentence in _sentences(reply):
        if sentence.endswith("?"):
            continue
        for pattern in _CLAIMS:
            if any(_is_claim(sentence, m) for m in pattern.finditer(sentence)):
                return True
    return False


def without_filing(text: str) -> str:
    """``text`` with "added to memory" reworded, so it isn't read as a new node."""
    return _FILING.sub("filed", text or "")


def _kept(call) -> bool:
    """This call saved something that lasts."""
    result = call.get("result") if isinstance(call.get("result"), dict) else {}
    if call.get("is_error") is not False:
        return False
    if call.get("name") == _SAVES_ON_THE_SIDE:
        stored = result.get("decision")
        return isinstance(stored, dict) and stored.get("recorded") is True
    return (call.get("name") in SAVING_TOOLS
            and result.get("recorded") is not False and result.get("written") is not False)


def save_finding(reply: str, calls, saved_by_panel: bool = False) -> str:
    """``"unsaved"`` when the reply says it kept something and no call did,
    ``"unconfirmed"`` when a save's answer was lost, else "". ``calls`` are this
    request's, with gateway calls read as the tool they ran. ``saved_by_panel``:
    the panel saved the decision itself before the model ran."""
    if saved_by_panel or any(_kept(c) for c in calls or ()) or not claims_save(reply):
        return ""
    for call in calls or ():
        result = call.get("result")
        if (call.get("name") in SAVING_TOOLS and isinstance(result, dict)
                and result.get("outcome") == "unknown_outcome"):
            return "unconfirmed"
    return "unsaved"


def flags(reply: str, saved: bool) -> bool:
    """The reply gets the line, given whether anything was saved."""
    return not saved and claims_save(reply)
