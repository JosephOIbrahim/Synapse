"""Taking back what SYNAPSE set, and taking its records out of the scene, by prompt. Pure text: no Qt, no hou.

"Undo", "revert" and "take it back" are Houdini's Undo (core/manual_history), so only a line that says whose
changes are meant is read here.
"""
from __future__ import annotations

import re

from . import commands, dive, words
from .world import World

TAKE_BACK, STRIP = "take_back", "records_strip"
HISTORY, NO_HISTORY = "usd_history", "usd_history_off"
LAYER, LAYER_ON, LAYER_OFF = "own_layer", "own_layer_on", "own_layer_off"

_OURS = r"(?:synapse|the ai|the assistant|you)"
_WHOSE = r"(?:synapse's|synapse|the ai's|the ai|your)"
_NEWEST = r"(?:latest|last|most recent)"
_DID = r"(?:changed|did|set|edited|touched|(?:has|have|had|you've|'ve) (?:changed|done|set|edited|touched))"
_AT = r"(?: (?:to|on|in|for|from) (?P<at>[\w/.' -]+?))?"
_WHEN = r"(?: (?:from |of |made )?(?P<today>today|this morning|since this morning)| (?:from |in |with |for )?(?P<request>(?:the|my) %s request))?" % _NEWEST
_TAKE = re.compile(
    r"take back (?:(?:all(?: of)?|the|every one of) )*(?:%s (?P<newest>%s )?(?:changes?|edits?|settings?|work)|"
    r"(?:(?:everything|all|anything)(?: that)?|what|whatever) (?:%s |you've |you )%s|"
    r"(?:changes?|edits?|settings?) (?:%s (?:made|did|set)|(?:made |set )?by %s))%s%s"
    % (_WHOSE, _NEWEST, _OURS, _DID, _OURS, _OURS, _AT, _WHEN))
_STRIP = re.compile(
    r"(?:strip|remove|delete|clear|wipe|take out) (?:(?:all(?: of)?|the|every one of) )*(?:synapse's|synapse) (?:change |edit )?(?:records?|history)"
    r"(?: (?:from|in|out of) (?:(?:this|the|my) )?(?:whole )?(?:scene|file|hip|hip file|shot))?")
_WORK = r"(?:synapse's|the ai's|your) (?:own )?(?:work|changes|layer|layer of work)"
_SWITCH = {                         # what the other prompts of this file ask for, word for word
    HISTORY: r"(?:keep|write|put|save) (?:synapse's |your |the )?(?:change )?history in (?:the |my )?usd(?: files?)?",
    NO_HISTORY: r"(?:stop (?:keeping|writing|putting|saving) (?:synapse's |your |the )?(?:change )?history in (?:the |my )?usd(?: files?)?|"
                r"(?:keep|take|leave) (?:synapse's |your |the )?(?:change )?history out of (?:the |my )?usd(?: files?)?)",
    LAYER: r"(?:keep|put) (?:synapse's|the ai's|your) (?:new )?work on (?:its|your|a|their) (?:own )?(?:usd )?layer(?: of (?:its|your) own)?",
    LAYER_ON: r"(?:turn|switch) (?:on %s|%s (?:back )?on)|(?:show|unmute) %s(?: again)?" % (_WORK, _WORK, _WORK),
    LAYER_OFF: r"(?:turn|switch) (?:off %s|%s off)|(?:hide|mute) %s" % (_WORK, _WORK, _WORK)}
_SLASH = {"usd-history": {"": "keep the history in the usd", "off": "stop keeping the history in the usd"},
          "own-layer": {"": "keep synapse's work on its own layer", "on": "turn synapse's work on", "off": "turn synapse's work off"}}
_SCENE = re.compile(r"(?:(?:this|the|my) )?(?:whole )?(?:scene|file|shot|hip)")
_PICKED = re.compile(r"(?:this|that|it|these|(?:the |my )?(?:selected|selection)(?: node| light| one)?|(?:this|that) (?:node|light|camera|one))")


def _named(at: str, world: World) -> "tuple[str, ...]":
    """The nodes these words can name: "key light" is key_light, and a node called key too."""
    bare = re.sub(r" (?:node|light|camera)$", "", at)
    return tuple(dict.fromkeys([*dive.named(at, world)[0], *dive.spoken((at, bare), world), *dive.named(bare, world)[0]]))


def read(line: str, world: World) -> "tuple | None":
    """``(action, values, asks, options)``, or None when the line is about something else."""
    low = commands.plain(line)
    if len(low) > 200:
        return None
    if _STRIP.fullmatch(low):
        return STRIP, {}, None, ()
    for action, words_ in _SWITCH.items():
        if re.fullmatch(words_, low):
            return action, {}, None, ()
    said = _TAKE.fullmatch(low)
    if not said:
        return None
    when = "request" if said["request"] or said["newest"] else "today" if said["today"] else "all"
    values, at = {"window": when}, (said["at"] or "").strip()
    if not at or _SCENE.fullmatch(at):
        return TAKE_BACK, values, None, ()
    if _PICKED.fullmatch(at):
        nodes = tuple(world.selection)
    else:
        at = re.sub(r"^(?:the|my|this|that|node) ", "", at)
        given = re.search(re.escape(at), words.norm(line), re.I)       # Houdini names keep their capitals
        at = given.group(0) if given else at
        nodes = _named(at, world) or ((at,) if at.startswith("/") else ())
        if not nodes:                       # what is selected has another name, so it is only offered
            return TAKE_BACK, values, "node", tuple(world.selection)[:9]
    if len(nodes) == 1:
        return TAKE_BACK, {**values, "node": nodes[0]}, None, ()
    return TAKE_BACK, values, "node", nodes[:9]


def might(line: str) -> bool:
    low = commands.plain(line)
    return bool(_STRIP.fullmatch(low) or _TAKE.fullmatch(low) or any(re.fullmatch(w, low) for w in _SWITCH.values()))


def slash(line: str) -> str:
    """The line a slash command stands for, or "". "/take-back key" is about key, "/take-back" about the selection."""
    said = re.fullmatch(r"\s*/(usd-history|own-layer)(?:\s+(\w+))?\s*", line or "", re.I)
    if said:
        return _SLASH[said[1].lower()].get((said[2] or "").lower(), "")
    said = re.fullmatch(r"\s*/(take-back|strip-records)(?:\s+(.*\S))?\s*", line or "", re.I | re.S)
    if not said:
        return ""
    rest = said[2] or ""
    if said[1].lower() == "strip-records":
        return "" if rest else "strip synapse's records"
    if rest.lower() in ("today", "all", "everything"):
        return "take back synapse's changes" + (" today" if rest.lower() == "today" else "")
    return "take back synapse's changes to %s" % (rest or "this")
