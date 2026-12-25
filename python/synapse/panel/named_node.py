"""The node the artist named is the node that changes.

5.109.0 on Joe's PC: in a long chat about /stage/dress, twelve requests named /stage/four
and none changed it. Eleven edits went to /stage/dress. The request reached the model whole;
the model wrote the node its earlier calls were full of. A reply can own up to that and
the work is still wrong, so this is decided in code, before the edit is sent.

``stray`` holds an edit back when the request orders a change on a node it names, and the
edit is for another node of the same type that the request doesn't mention. The model gets
the named node's path and what it holds now. ``note`` is the line under a reply when a
request named a node and nothing it did touched that node, whatever the reply says.

Anything unclear holds nothing: "like /stage/key", "the others", a question.
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

REASON = "request_names_another_node"
_SHOWN = 4

_PATH = r"/(?:obj|stage|mat|out|img|shop|tasks|ch)/[\w/.-]*\w"
_REF = r"[`'\"\u201c]?(?P<path>" + _PATH + r")(?![\w/])[`'\"\u201d]?"
#: "the four node", "node four". What it is called has to be a node beside the edited one.
_BARE = (r"(?:the\s+)?(?:node\s+(?:called\s+|named\s+)?[`'\"\u201c]?(?P<after>[A-Za-z_]\w*)|"
         r"[`'\"\u201c]?(?P<name>[A-Za-z_]\w*)[`'\"\u201d]?\s+node\b)")
_VERB = (r"(?:set|change|update|edit|adjust|fix|delete|remove|bypass|unbypass|disable|enable|hide|move|rotate|scale|"
         r"resize|raise|lower|increase|decrease|brighten|darken|dim|soften|rename|reset|turn|make|give|put|switch|use|"
         r"assign|swap|replace|clear|add|keyframe|animate)")
_ORDER = re.compile(r"\b" + _VERB + r"\b|\b(?:should|needs?|must|has to)\b", re.I)
# The node is where the change goes: "on X", "for X", "delete X", "X should be".
_BEFORE = re.compile(r"\b(?:on|in|inside|of|for|set|change|update|edit|adjust|fix|delete|remove|bypass|unbypass|disable|enable|"
                     r"hide|move|rotate|scale|resize|raise|lower|brighten|darken|dim|soften|rename|reset|turn|make|give|"
                     r"clear|keyframe|animate)\s+(?:the\s+)?$", re.I)
_AFTER = re.compile(r"^(?:'s\b|\s+(?:should|needs?|must|has to)\b)", re.I)
# ... or it is only what the change is measured by, or what must stay.
_ONLY_TOLD = re.compile(r"\b(?:like|as|match\w*|same|cop(?:y|ies|ied)|from|than|except|but|not|never|without|keep|keeps|leave|"
                        r"leaves|unlike|before|after|above|below|under|between|instead|look at|read|check|see|"
                        r"reference|relative|based|half|twice|times|percent)\b|n[\u2019']t\b|\bto\b.*\bof\s+(?:the\s+)?$", re.I)
_FROM_TO = re.compile(r"\bfrom\s+\S+\s+to\b", re.I)      # "from brass to stone on /stage/four" is about /stage/four
# A new thing "for /stage/four" is not a change on it.
_NEW = re.compile(r"\b(?:make|create|add|build|place|insert|put|drop)\s+(?:a|an|another|one|two|three|some)\b", re.I)
_ANY_PATH = re.compile(r"(?<![\w/])/\w[\w/.-]*")
# The request is about more nodes than the one it names.
_MORE = re.compile(r"\b(?:others?|another|rest|elsewhere|everything|everywhere|every|each|all|both|duplicate|"
                   r"nodes|lights|cameras|cams|materials|shaders|sops|lops|neighbou?rs?|siblings?|upstream|downstream|"
                   r"whatever|whichever|selected|selection)\b", re.I)
_NOT_A_NAME = frozenset(("a an the this that same new null node every each any other which what right wrong current "
                         "first second third last next previous selected input output display").split())
_CONTEXT = re.compile(r"\A\[Context: [^\]\n]*\]\n")


def _sentences(text):
    return [s for s in re.split(r"(?<=[.!?;])\s+|\n+", _CONTEXT.sub("", text or "")) if s.strip()]


def ordered(request):
    """What the request orders a change on: ``(paths, names)``. Names are single words a
    node may have; the scene has to say whether one does."""
    paths, names = [], []
    for sentence in _sentences(request):
        if sentence.rstrip().endswith("?") and not re.match(r"\W*(?:can|could|would|will)\s+you\b", sentence, re.I):
            continue
        if not _ORDER.search(sentence) or _NEW.search(sentence):
            continue
        for pattern in (_REF, _BARE):
            for m in re.finditer(pattern, sentence, re.I):
                before = sentence[:m.start()]
                # A path at the very start: "/stage/four: set nummaterials to 2".
                here = _BEFORE.search(before) or _AFTER.match(sentence[m.end():]) or not before.strip(" \t-*\"'")
                if not here or _ONLY_TOLD.search(_FROM_TO.sub("", re.split(r"[,:]\s", before)[-1])):
                    continue
                found = m.groupdict()
                word = found.get("name") or found.get("after")
                if found.get("path"):
                    paths.append(found["path"])
                elif word and word.lower() not in _NOT_A_NAME:
                    names.append(word)
    return list(dict.fromkeys(paths)), list(dict.fromkeys(names))


def _related(one, other):
    return one == other or one.startswith(other + "/") or other.startswith(one + "/")


def _mentions(request, node):
    """The request says this node's path or its name, as a word of its own."""
    said = _CONTEXT.sub("", request or "")
    if any(_related(node, p) for p in re.findall(_PATH, said)):
        return True
    said = _ANY_PATH.sub(" ", said)     # /stage/sand/surface doesn't mention /stage/brass/surface
    return bool(re.search(r"(?<!\w)%s(?!\w)" % re.escape(node.rsplit("/", 1)[-1]), said, re.I))


def _edited(tool, given):
    """``[(node, parameters)]`` a call would edit, for nodes that may exist."""
    if not isinstance(given, dict):
        return []
    if tool == "synapse_solaris_build_graph":
        # A graph node that has an existing node's name takes that node and sets its parameters.
        parent = str(given.get("parent") or "/stage").rstrip("/")
        out = []
        for spec in given.get("nodes") if isinstance(given.get("nodes"), list) else ():
            if isinstance(spec, dict) and isinstance(spec.get("parms"), dict) and spec["parms"]:
                name = str(spec.get("path") or spec.get("name") or spec.get("id") or "")
                out.append((name if name.startswith("/") else "%s/%s" % (parent, name), list(spec["parms"])))
        return out
    if tool not in ("houdini_set_parm", "houdini_set_keyframe", "houdini_delete_node"):
        return []
    node = next((given[k] for k in ("node", "path", "node_path") if isinstance(given.get(k), str)), "")
    if not node.startswith("/"):
        return []
    parms = list(given["parms"]) if isinstance(given.get("parms"), dict) else []
    if isinstance(given.get("parm"), str):
        parms.append(given["parm"])
    return [(node.rstrip("/"), parms)]


def _node_at(hou, path):
    """The node at ``path``, also when it ends in a parameter ("/stage/four.tx")."""
    node = hou.node(path)
    if node is None and "." in path.rsplit("/", 1)[-1]:
        node = hou.node(path.rsplit(".", 1)[0])
    if node is None:
        parm = hou.parm(path)
        node = parm.node() if parm is not None else None
    return node


def _held(node, parms):
    """What the named node has now for these parameters, and which prims a list entry is for."""
    wanted = []
    for name in parms:
        entry = re.fullmatch(r"matspecpath(\d+)", name)
        wanted += [name] + (["primpattern" + entry.group(1)] if entry else [])
    said = []
    for name in dict.fromkeys(wanted):
        parm = node.parm(name)
        if parm is None:
            said.append("it has no %s" % name)
            continue
        try:
            value = str(parm.eval())
        except Exception:  # noqa: BLE001 -- an expression that fails: the name is enough
            continue
        said.append("%s is %s" % (name, value if len(value) <= 80 else value[:79] + "\u2026"))
    return said[:_SHOWN]


def _look(fn):
    import hou

    from synapse.server.main_thread import run_on_main
    return run_on_main(lambda: fn(hou), label="panel:named_node")


def stray(request, tool, given, made=()):
    """``{"named", "node", "holds"}`` when this edit is for another node than the one the
    request names, else None. ``made``: nodes this request created. A look that fails holds
    nothing back."""
    edited = _edited(tool, given)
    if not edited or _MORE.search(_ANY_PATH.sub(" ", _CONTEXT.sub("", request or ""))):
        return None
    paths, names = ordered(request)
    if not (paths or names) or any(_related(node, p) for node, _ in edited for p in paths):
        return None
    edited = [(node, parms) for node, parms in edited
              if not _mentions(request, node) and not any(_related(node, str(m)) for m in made or ())]
    if not edited:
        return None

    def look(hou):
        for node, parms in edited:
            there = hou.node(node)
            if there is None:
                continue
            named = [_node_at(hou, p) for p in paths] or [
                hou.node("%s/%s" % (node.rsplit("/", 1)[0], n)) for n in names]
            named = list({n.path(): n for n in named if n is not None}.values())
            # Two named nodes: which one was meant is the artist's to say.
            if len(named) != 1 or _related(named[0].path(), there.path()):
                continue
            if named[0].type().nameWithCategory() == there.type().nameWithCategory():
                return {"named": named[0].path(), "node": node, "holds": _held(named[0], parms)}
        return None
    try:
        return _look(look)
    except Exception:  # noqa: BLE001 -- no look, no hold
        logger.debug("the node the request names was not compared", exc_info=True)
        return None


def refusal(found):
    """What the model is told. Short, and it ends on the path to use."""
    holds = " On %s, %s." % (found["named"], ", ".join(found["holds"])) if found["holds"] else ""
    return ("Not sent, and nothing changed: the request names %s, not %s.%s Work out this edit for that "
            "node and send it with \"node\": \"%s\"." % (found["named"], found["node"], holds, found["named"]))


def stopped(found):
    """The ending when the model sends the same wrong edit again."""
    return ("I stopped: you named %s, and I kept trying to change %s instead. That edit was not made. "
            "Please send the request again, or start a new chat for it." % (found["named"], found["node"]))


def refused(call):
    """The panel kept this edit back because the request names another node."""
    result = call.get("result")
    return (call.get("is_error") is True and isinstance(result, dict)
            and result.get("reason") == REASON and result.get("dispatched") == "no")


#: What these changed does not show in their input and result.
_CHANGES_ANYTHING = ("execute", "batch", "recipe", "instantiate", "scene_template", "assemble", "propose")


def note(request, calls, held=None):
    """The line for a request that named a node and never touched it, or "". ``held``: the
    last edit ``stray`` kept back, which also knows a node named without its path."""
    from synapse.panel.claim_check import _changes_scene, _receipt_call
    from synapse.panel.turn_check import _changed_node
    from synapse.panel.unlooked import _paths_in
    paths = [p.rsplit(".", 1)[0] for p in ordered(request)[0]]
    if held and not any(_related(held["named"], p) for p in paths):
        paths.append(held["named"])
    if not paths:
        return ""
    ran = [c for c in map(_receipt_call, calls or ()) if _changes_scene(c.get("name")) and c.get("is_error") is False]
    if any(part in str(c.get("name")) for c in ran for part in _CHANGES_ANYTHING) or not (ran or held):
        return ""
    touched = _paths_in(ran)
    if any(_related(p, t) for p in paths for t in touched):
        return ""
    line = "Check: you named %s, and this request did not change it." % " and ".join(paths[:3])
    changed = list(dict.fromkeys(filter(None, (
        _changed_node(c.get("name"), c.get("input") or {}, c.get("result")) for c in ran))))
    if changed:
        line += " It changed %s." % ", ".join(changed[:3])
    if held:
        line += " An edit to %s was stopped." % held["node"]
    return "\n\n" + line
