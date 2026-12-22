"""History labels are observations. They do not authorize native Undo or Redo."""

import json
import re
import unicodedata


GUIDANCE = (
    "SYNAPSE cannot verify who owns the next step in Houdini. "
    "Check the scene and the next Undo or Redo step first. "
    "A later edit of yours may be next."
)
STOP = "SYNAPSE Revert, Undo and Redo are unavailable. Nothing was changed. " + GUIDANCE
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


_ACTION = re.compile(
    r"\b(?:undo|redo|revert|houdini_(?:undo|redo)|rollback|"
    r"roll\s+(?:(?:it|that|this|the last (?:edit|step|change))\s+)?back|"
    r"take (?:it|that|this) back|put (?:it|that|this) back the way it was|"
    r"(?:ctrl|control|cmd|command)\s*(?:\+|-)\s*(?:shift\s*\+\s*)?[zy])\b"
)
_READ = re.compile(r"^(?:what (?:is|are|does|was)|how (?:do|can|would) i|where is|explain)\b")
_REQUEST = re.compile(r"\b(?:can you|could you|please|then|do it|for me)\b")

_CLAUSE = re.compile(r"(?:[?!.;,]|\b(?:and|also|now|but)\b)\s*(?:/|to )?")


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
    return STOP + (REDO_MEANT_REPEAT if _REPEAT.match(_fold(prompt)) else "")


def requests_history(prompt):
    """Stop recognizable conversational requests locally. Tool refusal is unconditional."""
    text = _fold(prompt)
    if _READ.match(text) and not _REQUEST.search(text):
        # A question can be followed by a separate instruction.
        return any(_ACTION.match(text, clause.end()) for clause in _CLAUSE.finditer(text))
    return bool(_ACTION.search(text))
