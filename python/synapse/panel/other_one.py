"""\"No, the other one\": the change on the wrong thing goes back first, then the model does the right one.

The local model changed the second light and left the first one changed in about half of the tries,
though it had the old values in front of it. So where the line leaves no doubt, SYNAPSE takes its
last request back itself, with the same record that "undo that" uses, and tells the model so.

Two readings, because a change that goes back unasked is worse than one that stays:
``surely`` takes the bare "no, the other one" and nothing beside it, and only it undoes anything.
``corrects`` is wide, and only adds a sentence for the model (``advice``) that says "if".
``put_back`` goes on only when the request right before this one set values on one node and did
nothing else, and all of it can be undone.
"""
from __future__ import annotations

import logging
import re

from synapse.core import undo_record as record

logger = logging.getLogger(__name__)

#: How the sentence for the model starts. ``value_before`` keeps quiet where it stands.
TOOK = "SYNAPSE already took back"
_LONGEST = 30                   # words. A longer line holds more than a correction
_SHOWN = 4

_THE = r"(?:the|my|our|that|this)"
_THING = r"(?!(?:way|ways|direction|side|end|amount|value|number|color|colour|setting|shade|day|time|frame|tool|version|part|half|words?|idea|question|scene|opposite|much|many|bad|good|big|small|high|low|far|fast|bright|dark|warm|cold|strong|important|long|[\w-]+ like)\b)[a-z][\w-]*"
#: What makes a line something else, whatever it says about another thing.
_NOT_ONE = re.compile(
    r"\b(?:also|as well|both|same|likewise|additionally|another|instead of undoing)\b|\btoo\b(?=\W*(?:$|[,.;!?]|please|pls|and))"
    r"|\b(?:keep|leave|hold on to) (?:it|that|this|the|those|them|what)\b(?!.*\bput (?:it|that) back\b)|\bother than\b|\bevery other\b|\bbesides\b"
    r"|^\W*(?:ok(?:ay)? |and |so |well |hm+ |yeah |yes )*(?:nice|perfect|cool|great|good|love|lovely|awesome|sweet|thanks|thank|looks|better|beautiful)\b"
    r"|^\W*(?:ok(?:ay)? |and |so )*(?:now|next|then)\b"
    r"|^\W*(?:and |so |but |wait |hm+ )*(?:is|are|was|were|does|do(?! (?:it|the|that)\b)|did|what|why|how|which|where|when|who|should|would)\b"
    r"|\b(?:nothing|not|isn't|isnt|anything|something|what's|whats) wrong\b|\bwrong with\b"
    r"|\b(?:half|twice|double|percent|less|more|\d+(?:\.\d+)?)\b(?!.*\b(?:wrong|not (?:that|this|the)|(?:i|we) (?:meant|said|wanted))\b)"
    r"|\bor (?:maybe |perhaps )?the other\b|\b(?:never ?mind|nvm|it's fine|its fine|keep going)\b", re.I)
_NO = r"(?:no+|nope|nah|sorry|oops|whoops|wait|ugh|argh|hey|hmm*|um+|uh+|actually|well|ah|oh|bro|mate|please|pls|damn|again|huh)"
_SAYS = tuple(re.compile(says, re.I) for says in (
    # "wrong light", "you got the wrong one", not "find the wrong path"
    r"(?:^\W*(?:the )?|[,.;!]\W*|\b%s\W+|\b(?:that's|thats|that was|it's|its|is|was|got|picked|changed|did|moved|hit|grabbed|on|edited|touched|for) (?:to )?(?:the )?)"
    r"wrong (?:one|(?!path|file|node type)%s)\b" % (_NO, _THING),
    r"\bnot (?:that|this) (?:one\b|%s)" % _THING,
    r"^\W*(?:%s\W+)*not (?:the |my )?%s(?: \w+)?[,.;]\W*(?:the|my|that) " % (_NO, _THING),
    r"^\W*(?:%s\W+)*(?:no|nope|nah)\W+(?:%s\W+)*(?:the|my) %s(?: [\w-]+){0,2}\W*(?:$|[,.;!])" % (_NO, _NO, _THING),
    r"\b(?:that's|thats|that was|you did|you changed|u changed) the other (?:one|%s)\b" % _THING,
    r"\bnot (?:what|the one|which) (?:i|we) meant\b|\bit'?s (?:the|my) [\w -]{2,30}? (?:that|which|i|we) (?:should|needs? to|wanted|meant|was supposed)\b",
    r"^\W*(?:%s\W+)*(?:(?:i|we) (?:meant?|said|wanted|want) |(?:do |change |try |use )?)(?:the )?other (?:one|%s)\b" % (_NO, _THING),
    r"\b\w+ed the wrong %s\b|\bnot the one\b|\bshould(?:'ve| have) been (?:the|my) " % _THING,
    r"\b(?:i|we) (?:\w+ )?(?:meant?|said|wanted|asked for|asked you for|was talking about|was after|was asking about) "
    r"(?:the|my|our)(?: (?!not\b|to\b|should\b|would\b|is\b|was\b|will\b|a\b|\w+er\b)[\w-]+){1,5}(?=\W*(?:$|[,.;!?]| not\b| instead\b))",
    r"\b(?:i|we) (?:meant?|said|asked for) (?!it\b|that\b|this\b|more\b|less\b|up\b|down\b|no\b|stop\b|yes\b|to\b|\w+er\b)[a-z][\w-]*(?=\W*(?:$|[,.;!?]| not\b))",
    # "that changed the crate. i wanted ...", "you moved the teapot, ...", "that's the crate, not the floor"
    r"\b(?:you|u|it|that|this)(?: just|'ve| have)? (?:changed|moved|did|touched|edited|adjusted|picked|grabbed|hit|turned|scaled|rotated|got) "
    r"%s [\w -]{2,30}?(?:[,.;!]| but\b| not\b| instead\b| when\b)" % _THE,
    r"\b(?:that's|thats|that is|that was|this is|you're on|youre on) (?:the|my) [\w -]{2,30}?(?:[,.;!] ?(?:not\b|i\b|the\b|we\b)| not\b)",
))
#: "The key, not the rim" may as well be a new request: only when the refused thing is what was changed.
_REFUSED = re.compile(r"(?:,|\b)\s*not (?:the |that |my )?((?:[\w-]+ ?){1,3})", re.I)


def _plain(line):
    text = re.sub(r"\A\[Context: [^\n]*\]\n", "", line or "").replace("\u2019", "'")
    return " ".join(text.split())


def corrects(line, changed="") -> bool:
    """Does the line say that the wrong thing was changed? ``changed`` names what the last request changed."""
    text = _plain(line)
    if not text or len(text.split()) > _LONGEST or text.startswith("/") or _NOT_ONE.search(text):
        return False
    if any(says.search(text) for says in _SAYS):
        return True
    was = set(re.findall(r"[a-z]{3,}", changed.lower())) - {"the", "light", "and", "for", "stage", "obj"}
    return any(was.intersection(re.findall(r"[a-z]{3,}", found.lower())) for found in _REFUSED.findall(text))


# -- without a doubt -----------------------------------------------------------------------------

_NAY = r"(?:no+|nope|nah)"
_SLIP = r"(?:no+|nope|nah|sorry|oops|whoops|ugh|argh)"
_LEAD = r"(?:no+|nope|nah|sorry|oops|whoops|ugh|argh|wait|um+|uh+)"
#: The whole line, and nothing beside it. "Wrong exposure" and "i meant the exposure" are about the same thing, "wait,
#: the other one" may be the next wish, and "no, the other camera" may follow a change to a light: those go to the
#: model. Don't widen this, because what it reads goes back without a yes.
_BARE = re.compile(
    r"(?:(?:%(slip)s )+(?:i meant )?the other one|(?:%(nay)s )+(?:do|change) the other one"
    r"|(?:i meant|not that one|wrong one) the other one"
    r"|(?:%(lead)s )*(?:(?:that's|thats|that was|you (?:got|did|changed)) )?(?:the )?wrong one)"
    r"(?: (?:please|pls|plz|sorry|instead))?" % {"slip": _SLIP, "nay": _NAY, "lead": _LEAD}, re.I)


def surely(line) -> bool:
    """The line is a bare "no, the other one" and says nothing else."""
    text = _plain(line)
    if "?" in text or len(text) > 80:
        return False
    return bool(_BARE.fullmatch(" ".join(re.sub(r"[,.;:!]+|\s-+\s", " ", text).split())))


def _asked_back(messages) -> bool:
    """SYNAPSE's last reply ended in a question: a bare "no, the other one" or "wrong one" may be its answer."""
    from synapse.panel.claim_check import _message_text
    for message in reversed(messages or ()):
        if isinstance(message, dict) and message.get("role") == "assistant":
            said = re.split(r"\n#{2,} ", _message_text(message) or "")[0]
            return said.rstrip(" *_`\"").endswith("?")
    return False


def put_back(panel, line) -> str:
    """Take the last request back if ``line`` corrects it, show that in the chat, and return what the
    model is told. "" when nothing was undone."""
    kept = getattr(panel, "_other_one", None)
    if kept:                                    # the send failed after it: once is enough
        return kept[1] if kept[0] == line else kept[2]
    from synapse.panel import undo_request
    hou = undo_request._hou()
    undos = getattr(hou, "undos", None)
    known = record.requests(undos)
    last = known[-1] if known else None
    # This line is counted already. One more line in between, and "the wrong one" may be about that.
    if last is None or record.latest() is not last or last.over or record.typed() - last.turn > 1:
        return ""
    # A slash command in between is answered before any line is counted.
    if getattr(panel, "_command_after", None) is last:
        return ""
    if last.made or last.silent or last.unlisted or last.files:
        return ""
    nodes = {step.sets for step in last.did if not step.tidy}
    if len(nodes) != 1 or "" in nodes or not surely(line):
        return ""
    if _asked_back(getattr(panel, "_messages", None)):
        return ""
    if undo_request._elsewhere(panel, last):
        return ""
    plan = record.look(undos)
    if plan.how != record.TAKEN or plan.earlier or plan.request is not last:
        return ""
    did = list(dict.fromkeys(step.words for step in last.did if step.words))
    done = record.take_back(undos)
    if done.how != record.TAKEN:
        logger.warning("the change before a correction was not taken back whole: %s", done.how)
        panel._chat.append_system_message(undo_request.words(done, hou))
        return ""
    what = ", ".join(did[:_SHOWN]) + (" and %d more" % (len(did) - _SHOWN) if len(did) > _SHOWN else "")
    panel._chat.append_system_message("Took back the last change first: %s." % (what or "1 request"))
    fact = "%s its last change (%s), so that is as it was before" % (TOOK, what or "all of it")
    told = ("%s. The artist meant another one: do the request %s there, and don't change the first one again. "
            "If it isn't clear which one, ask" % (fact, _quoted(last.line)))
    panel._other_one = (line, told, fact)
    return told


def _quoted(line):
    line = line.replace('"', "'").replace("[", "(").replace("]", ")")
    return "\"%s\"" % (line if len(line) <= 160 else line[:157].rstrip() + "...")


def advice(line) -> str:
    """For a line that may be a correction: what is left to do, after the values from before."""
    if TOOK in (line or "") or not corrects(line):
        return ""
    return "If the artist says here that the wrong one was changed, set these back to their values from before, and change the right one"
