"""History labels are observations. They do not authorize native Undo or Redo.

One road does press Undo: the artist types "undo that" in the panel (panel/undo_request.py). It
goes by marks only SYNAPSE's own steps carry, not by what a label says. No tool can take it."""

import json
import re
import unicodedata


GUIDANCE = (
    "SYNAPSE cannot verify who owns the next step in Houdini. "
    "Check the scene and the next Undo or Redo step first. "
    "A later edit of yours may be next."
)
# For the model or outside program whose undo call was refused. It names no key, so that
# nobody is sent to press one before looking.
STOP = "SYNAPSE Revert, Undo and Redo are unavailable. Nothing was changed. " + GUIDANCE
# For the artist who typed the order.
TYPED_STOP = (
    "To undo, click in Houdini's window and press Ctrl+Z. To redo, use Edit > Redo there. "
    "Look at the next step first: a later edit of yours may be next. "
    "To take back all that SYNAPSE did for your last request, type \"undo that\". Nothing was changed."
)
# The answer to a question about undo. Every edit is one tool call, and shared/bridge.py puts
# one undo group around each call. core/undo_record.py takes back a whole request.
ANSWER = (
    "Yes. Type \"undo that\" and SYNAPSE takes back all it did in the scene for your last request. "
    "Houdini's own Undo works too: click in Houdini's window, outside this panel, and press Ctrl+Z. "
    "To redo, use Edit > Redo.\n\n"
    "- **One edit is one step.** With Ctrl+Z, a request that made several edits takes several presses. "
    "SYNAPSE's steps have its name in them. Tidying new nodes after a build adds a step only when it "
    "draws or changes a box or a note.\n"
    "- **The newest step goes first.** If you changed something after SYNAPSE did, yours is next. "
    "\"Undo that\" then changes nothing and names your step.\n"
    "- **Files stay.** Undo doesn't take back files on disk, renders or caches."
)
PARTIAL = (
    "Changes may remain. SYNAPSE did not step through history. "
    "Inspect the scene and Houdini's next Undo step before retrying."
)


def refusal_result(tool_use_id, policy_reason=None):
    """Keep the stricter policy reason without inviting a substitute write."""
    refusal = {"error": STOP, "outcome": "refused",
               "dispatched": "no", "reason": "history_unavailable"}
    if policy_reason:
        refusal["policy"] = policy_reason
    return {"type": "tool_result", "tool_use_id": tool_use_id,
            "is_error": True, "content": json.dumps(refusal, sort_keys=True)}


def includes_history(name, payload=None, depth=0):
    """Check both tool and command names before dispatching even the first batch item."""
    if not isinstance(name, str):
        return False
    name = name.strip().casefold()
    if name in {"undo", "redo", "houdini_undo", "houdini_redo"}:
        return True
    if name not in {"synapse_batch", "batch_commands"} or not isinstance(payload, dict):
        return False
    if depth >= 32:
        return True  # a recursive or opaque batch cannot establish absence
    commands = payload.get("commands")
    return isinstance(commands, (list, tuple)) and any(
        isinstance(item, dict)
        and includes_history(item.get("type"), item.get("payload"), depth + 1)
        for item in commands
    )


# Every way to say it becomes the one word UNDO, so the rules below read as sentences.
_BEFORE = r"(?:how|the way|before|where|what|the (?:last|previous|old))\b"
# "Redo the lighting with softer shadows" is work, and no step of Houdini's history.
_DO_OVER = (r" (?:the|this|these|my|our) (?!(?:[\w-]+ ){0,3}(?:last|previous|edits?|changes?|steps?|moves?)\b)"
            r"[\w-]+(?: [\w-]+){0,3} (?:with|using|on|for|so|but|from|at)\b")
_ACTION = re.compile(
    # "Reverse it" is Undo only as a whole line: "select the curve and reverse it" is work.
    r"^\W*(?:(?:please|pls|ok|okay|no|nah|nope|now|wait|oops|actually|just),? )*(?:reverse|rewind|back) (?:it|that|this)(?: out)?(?=(?: please| pls| now)*\W*$)|"
    r"/?\bhoudini_(?:undo|redo)\b|(?<!\w)/(?:undo|redo|revert)\b|"
    r"\b(?:undo+|un-do|redo(?!" + _DO_OVER + r")|re-do|revert|rollback|udno|unod|undp|uundo|unndo|revret|revrt|reod|"
    r"(?:ctrl|cntrl|ctl|cmd)\s*[-+]?\s*(?:shift\s*[-+]?\s*)?[zy]|"
    r"(?:control|command)(?:\s*[-+]\s*(?:shift\s*[-+]\s*)?[zy]| [zy](?=\W*$| (?:it|that|this|please)\b))|"
    r"roll\s+(?:(?:it|that|this|everything|the last (?:edit|step|change))\s+)?back|"
    r"take (?:it|that|this) back(?! to (?!" + _BEFORE + r"))|"
    r"put (?:it|that|this|everything) back(?= (?:the way|how|like) (?:it|things|everything) (?:was|were)\b)|"
    r"(?:go|step) back (?:one|a|two|\d)(?: steps?)?(?!\w| (?:frame|metre|meter|unit|inch|foot|feet|cm|percent))|"
    r"(?:reverse|rewind)(?= (?:(?:the|your|my) (?:last|previous|latest) (?:(?:two|three|few|\d+) )?(?:edits?|changes?|steps?|things?)|your (?:changes?|edits?))\b)|"
    r"restore the (?:previous|last|old) (?:state|version)(?= (?:please|pls)\b|\W*$|,)|"
    r"(?:undoing|reverting)(?= (?:it|that|this|the last)\b))(?!\w)")
_HISTORY = re.compile(r"\bUNDO\b|\b(?:undone|undoable|undoing|reverted|rolled back)\b")
_DONE_TO = re.compile(r"\b(?:want|need|like) (?:it|that|this|these|those|everything|the last \w+) (?:undone|reverted|rolled back)\b")
_WIPE = re.compile(r"\b(?:clear|wipe|empty|purge|flush|delete) (?:out )?(?:the |my |houdini'?s? )*UNDO (?:history|stack)\b")

_FILLER = (r"(?:please|pls|plz|just|now|then|ok|okay|no|nope|nah|wait|oops|whoops|sorry|hey|hi|synapse|actually|well|right|"
           r"yeah|yes|argh|ugh|hmm+|damn|dammit|shit|crap|so|also|again|quickly|quick|kindly|totally|maybe|all|to|and|or|but|"
           r"go ahead|(?:can|could|would|will) you|you (?:can|could|should|must|need to|have to)|i want|i need|i'd like|i would like|"
           r"we (?:need|want|should|have)|we'd like|you to|let's|lets|let us|try|help me|feel free|(?:why|how) (?:don't you|about you|not)|"
           r"(?:do|hit|press|push|click|use|run|call|execute|spam)(?: (?:an?|the|one))?)")
_ORDERED = re.compile(r"(?:%s\W+)*UNDO\b" % _FILLER)
# "Undo is broken", "undo history": the thing, not the order.
_THE_THING = re.compile(
    r"\W*(?:(?:history|stack|button|steps?|key|hotkey|groups?|entr(?:y|ies)|blocks?|labels?|function|feature)\b|"
    r"(?:is|isn't|was|wasn't|does|doesn't|did|didn't|do|don't|has|hasn't|won't|will|would|can't|can|could|should|"
    r"works?|worked|keeps?|kept|seems?|took|takes|removed|broke|brought|made|only|not working)\b)")
# "That broke it undo that": no comma, but the words after it say it is an order,
# unless the word before makes it somebody else's doing or a remark.
_RUN_ON = re.compile(r"(?<!\S)(?P<before>\S+) (?:(?:do|hit|press|push|click|use|run)(?: (?:an?|the))? )?UNDO(?=\W*$| (?:it|that|this|these|those|everything|the last|your|please|pls|plz|now|for me|twice)\b)")
_NOT_AN_ORDER = frozenset((
    "i i'll i'd we we'll they he she who which don't dont not never no without can could will would should did does do is are "
    "was the a an any one each every my your our his their houdini's to for of by with after before when if into in on "
    "or via gonna from about than always there won't can't cannot "
    "pressed clicked tried used hitting pressing").split())
_TOLD_TO = re.compile(r"\b(?:(?:sure|remember|want you|need you|like you|asked you|told you|you need|you have|you ought|time) to|"
                      r"(?<!do )(?<!when )(?<!if )you (?:should|must|better|had better)) (?:%s )?UNDO\b" % _FILLER)
_SENTENCE = re.compile(r"[^?!.;\n]+(?:[?!.;\n]+|$)")
_CUT = re.compile(r"\s*(?:[,:]|\s-+\s|\b(?:and|then|also|now|but|or|so)\b)\s*")
_JOINED = re.compile(r"\s*\b(?:and|or|then|so|also)\b\s*")
_ASKS = re.compile(
    r"\W*(?:(?:so|and|but|ok|okay|hey|hi|synapse|wait|also|quick question|just curious)\W+)*"
    r"(?:(?:what|where|how|why|who|which|when)(?:'s|s)?\b(?! (?:don't you|about you|not)\b)|any\b|"
    r"(?:is|are|isn't|aren't|does|do|doesn't|don't (?:i|we|you)|did|didn't|has|have|was|were|should|"
    r"(?:can|could|will|would)(?! you\b)|(?:can|could|will|would) you (?:even|ever|always|still|also)|tell me|explain)\b(?! (?:an?|the) UNDO)|"
    r"can you UNDO (?:things|stuff|edits|changes|your (?:own )?(?:edits|changes|work))\W*$|no UNDO\W*\?)")


_REPEAT = re.compile(
    r"^(?:(?:can|could|would) you )?(?:please )?redo (?:it|that|this|the last (?:edit|step|change))"
    r"(?: again| please)?[.!?]*$")
REDO_MEANT_REPEAT = (
    " If you wanted that work done again, say what to do, for example "
    "\"make another sphere\"."
)


def _fold(prompt):
    return " ".join(unicodedata.normalize("NFKC", prompt or "").casefold().split())


def stop_message(prompt):
    """The refusal. "Redo that" can also mean "do it again", so say how to ask for that."""
    return TYPED_STOP + (REDO_MEANT_REPEAT if _REPEAT.match(_fold(prompt)) else "")


def _read(prompt):
    return _ACTION.sub(" UNDO ", _fold(prompt).replace("\u2019", "'")).replace("  ", " ").strip()


def _orders(sentence):
    asks = _ASKS.match(sentence)
    # In "how do I move it and undo it" the "and" goes on asking; in "where is it, undo" the comma ends that.
    asks_how = asks and not re.match(r"\W*(?:explain|tell me|where|what)\b", sentence)
    starts, last = [] if asks else [0], None
    for last in _CUT.finditer(sentence):
        if not (asks_how and _JOINED.fullmatch(last.group())):
            starts.append(last.end())
    for start in starts:
        ordered = _ORDERED.match(sentence, start)
        if ordered and not _THE_THING.match(sentence, ordered.end()):
            return True
    if asks:
        return False
    return bool(_TOLD_TO.search(sentence) or _DONE_TO.search(sentence) or _WIPE.search(sentence)
                or any(hit["before"].strip("\"'(") not in _NOT_AN_ORDER for hit in _RUN_ON.finditer(sentence)))


def requests_history(prompt):
    """An order to undo or redo, which SYNAPSE stops before any model reads it. A question, or a
    line that only has the word in it, goes on. Tool refusal is unconditional either way."""
    text = _read(prompt)
    return "UNDO" in text and any(_orders(hit.group().strip()) for hit in _SENTENCE.finditer(text)) or bool(
        _DONE_TO.search(text))


def asks(prompt):
    """A question about undo, and no order."""
    text = _read(prompt)
    return bool(_HISTORY.search(text)) and not requests_history(prompt) and (
        text.endswith("?") or any(_ASKS.match(hit.group().strip()) for hit in _SENTENCE.finditer(text)))


# What ANSWER covers. One word outside this list, such as a node's name, and the question needs
# the scene or more than these facts, so the model gets it.
_COVERED = frozenset((
    "UNDO undone undoable undoing reverted synapse houdini i you we me us my your yours it its this that these those "
    "is are am be does do did done can could will would should have has need want there here a an any the way "
    "how what what's whats where where's wheres if when many much times time often one two each every all several "
    "everything something anything things stuff only just always also ever even still or and so but to of on in at by for "
    "with from as after not no hit press pressing click use using button key hotkey shortcut step steps separately single "
    "edit edits change changes changed work works working make makes made did request requests own support possible safe "
    "happens happen go goes get back bring brings remove removes take takes delete deletes stack disk file files render "
    "renders rendered cache caches cached write writes wrote written saved save hey hi ok okay please right yes "
    "quick question curious wait able panel").split())
# "What did you change", "what is next": about this scene, now.
_THIS_SCENE = re.compile(r"\b(?:did (?:you|i|we|it|that)\W+(?:UNDO|change|make|remove|delete|do)|what (?:did|has|have)|have you UNDO|should i|undone (?:it|that)\?)\b")


def answers(prompt):
    """Whether ANSWER says all that this question about undo asks for."""
    text = _read(prompt)
    return asks(prompt) and not _THIS_SCENE.search(text) and set(re.findall(r"[A-Za-z][A-Za-z']*", text)) <= _COVERED
