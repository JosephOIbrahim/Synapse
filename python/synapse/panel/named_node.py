"""The node the artist named is the node that changes.

5.109.0 on Joe's PC: in a long chat about /stage/dress, twelve requests named /stage/four
and none changed it. Eleven edits went to /stage/dress. The request reached the model whole;
the model wrote the node its earlier calls were full of. A reply can own up to that and
the work is still wrong, so this is decided in code, before the edit is sent.

``stray`` holds an edit back when the request is one plain order about one node it names,
and the edit is for another node of the same type. The model gets the named node's path and
what it holds now. Holding a right edit is worse than missing a wrong one, so ``plain`` is a
short list of what may stand in such a request, not a list of what may not: a second order,
a second node in any words ("and the fill light to 3") or a comparison, and nothing is held.
The way past a mistaken stop is to name the other node, and the ending says so.

``note`` is the line under a reply when a request named a node and nothing it did touched
that node, whatever the reply says.
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

REASON = "request_names_another_node"
_SHOWN = 4
_LOOK_SECONDS = 5.0

_PATH = r"/(?:obj|stage|mat|out|img|shop|tasks|ch)/[\w/.-]*\w"
_REF = r"[`'\"\u201c]?(?P<path>" + _PATH + r")(?![\w/])[`'\"\u201d]?"
#: "the four node", "node four". What it is called has to be a node beside the edited one.
_BARE = (r"(?:the\s+)?(?:node\s+(?:called\s+|named\s+)?[`'\"\u201c]?(?P<after>[A-Za-z_]\w*)|"
         r"[`'\"\u201c]?(?P<name>[A-Za-z_]\w*)[`'\"\u201d]?\s+node\b)")
_VERB = (r"(?:set|change|update|edit|adjust|fix|delete|remove|bypass|unbypass|disable|enable|hide|move|rotate|scale|"
         r"resize|raise|lower|increase|decrease|brighten|darken|dim|soften|rename|reset|turn|make|give|put|switch|use|"
         r"assign|swap|replace|clear|add|keyframe|animate|bump|reduce|drop|tweak|nudge)")
_ORDER = re.compile(r"\b" + _VERB + r"\b|\b(?:should|needs?|must|has to)\b", re.I)
# The node is where the change goes: "on X", "for X", "delete X", "X should be".
_BEFORE = re.compile(r"\b(?:on|in|inside|of|for|set|change|update|edit|adjust|fix|delete|remove|bypass|unbypass|disable|enable|"
                     r"hide|move|rotate|scale|resize|raise|lower|brighten|darken|dim|soften|rename|reset|turn|make|give|"
                     r"bump|reduce|drop|tweak|nudge|clear|keyframe|animate)\s+(?:the\s+)?$", re.I)
_AFTER = re.compile(r"^(?:'s\b|\s+(?:should|needs?|must|has to)\b)", re.I)
# ... or it is only what the change is measured by, or what must stay.
_ONLY_TOLD = re.compile(r"\b(?:like|as|match\w*|same|cop(?:y|ies|ied)|from|than|except|but|not|never|without|keep|keeps|leave|"
                        r"leaves|unlike|before|after|above|below|under|between|instead|look at|read|check|see|"
                        r"reference|relative|based)\b|\b(?:half|twice|times|percent)\s+(?:of\s+)?(?:the\s+)?$|n[\u2019']t\b|\bto\b.*\bof\s+(?:the\s+)?$", re.I)
_FROM_TO = re.compile(r"\bfrom\s+\S+\s+to\b", re.I)      # "from brass to stone on /stage/four" is about /stage/four
# A new thing "for /stage/four" is not a change on it.
_NEW = re.compile(r"\b(?:make|create|add|build|place|insert|put|drop)\s+(?:a|an|another|one|two|three|some)\b", re.I)
_ANY_PATH = re.compile(r"(?<![\w/])/\w[\w/.-]*")
# The request is about more nodes than the one it names.
_MORE = re.compile(r"\b(?:others?|another|rest|elsewhere|everything|everywhere|every|each|all|both|duplicate|"
                   r"nodes|lights|cameras|cams|materials|shaders|sops|lops|neighbou?rs?|siblings?|upstream|downstream|"
                   r"whatever|whichever|selected|selection)\b", re.I)
_ENTRIES = re.compile(r"\b(?:every|each|all|both)\s+(?:the\s+|of\s+the\s+)?(?:\w+\s+)?(?:entry|entries|rows?)\b", re.I)
# Another node in words: "the fill light", "the second transform", "the main one".
_A_NODE = re.compile(r"\b(?:the|a|an|my|your|its|this|that)\s+(?:[\w'-]+\s+){0,3}?(?:lights?|lamps?|cam|camera|transforms?|"
                     r"xform|assign|assignment|shader|network|setup|key|fill|rim|kicker|bounce|practical|sun|dome|sky|geo|"
                     r"one|twin|partner)\b", re.I)
# What brings in a second thing to do, or a reason that is about something else.
_AND_THEN = re.compile(r"\b(?:plus|as\s+well|along|while|so|until|once|because|since|when|if|where|or|now\s+\w+|by\s+\w+ing|"
                       r"with(?!\s+parms\b))\b|[(+&/|]|\s[-\u2013\u2014]\s|\u2014", re.I)
_PIECE = re.compile(r"\s*[,;]\s*(?:(?:and|then|but)\s+)*|\s+(?:(?:and|then|but|&)\s+)+|:\s+", re.I)
_CLOSER = re.compile(r"\W*(?:please\s+)?(?:(?:tell|show)\s+me|let\s+me\s+know|answer|reply|respond|confirm|report\s+back|"
                     r"thanks|thank\s+you|thx|please\W*$)\b", re.I)
_STILL_CLOSING = re.compile(r"(?!.*\b(?:to|at|" + _VERB + r")\b)\s*(?:the|its|your|what|which|whether|how)\b", re.I)
_INTRO = re.compile(r"\s*(?:(?:on|in|inside)\s+(?:the\s+)?)?$", re.I)
#: "matspecpath2 to /materials/stone": one more setting of the same node, if it has that one.
_SETTING = re.compile(r"\s*(?:its\s+|the\s+)?([A-Za-z]\w*)(?:\s+(?:to|at|=))?\s+(?!.*\b(?:on|of|for|from)\b)\S", re.I)
_NOT_A_NAME = frozenset(("a an the this that same new null node every each any other which what right wrong current "
                         "first second third last next previous selected input output display").split())
_CONTEXT = re.compile(r"\A\[Context: [^\]\n]*\]\n")


def _sentences(text):
    return [s for s in re.split(r"(?<=[.!?;])\s+|\n+", _CONTEXT.sub("", text or "")) if s.strip()]


_ASKS_FOR_IT = re.compile(r"\W*(?:can|could|would|will)\s+you\b", re.I)


_QUESTION = re.compile(r"\W*(?:what|which|why|how|where|who|when|is|are|does|do|did|has|have)\b", re.I)


def ordered(request):
    """What the request orders a change on: ``(paths, names)``. Names are single words a
    node may have; the scene has to say whether one does."""
    paths, names = [], []
    for sentence in _sentences(request):
        if sentence.rstrip().endswith("?") and not _ASKS_FOR_IT.match(sentence):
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


def _pointed_at(request):
    """The one path the request holds, in wording ``ordered`` doesn't know ("stone for entry 2
    on /stage/four please"), or []. Not one it only compares with, or asks about."""
    found = []
    for sentence in _sentences(request):
        if _QUESTION.match(sentence):
            continue
        found += [m.group("path") for m in re.finditer(_REF, sentence, re.I) if not _ONLY_TOLD.search(
            _FROM_TO.sub("", re.split(r"[,:]\s", sentence[:m.start()])[-1]))]
    every = set(re.findall(_PATH, _CONTEXT.sub("", request or "")))
    return found[:1] if len(every) == 1 else []


def _related(one, other):
    return one == other or one.startswith(other + "/") or other.startswith(one + "/")


def plain(request):
    """``(path, name, settings)`` when the request is one order about one node: its path, or
    a bare name with path "", and the other settings it lists, which that node must have.
    None for anything else."""
    text = _CONTEXT.sub("", request or "")
    if _MORE.search(_ANY_PATH.sub(" ", _ENTRIES.sub(" ", text))):
        return None
    paths, names = ordered(request)
    if len(paths) + len(names) != 1 or any(p != (paths or [""])[0] for p in re.findall(_PATH, text)):
        return None
    said = [s for s in _sentences(request) if not _CLOSER.match(s) and (
        not s.rstrip().endswith("?") or _ASKS_FOR_IT.match(s))]
    if len(said) != 1:
        return None
    pieces, closing = [], False
    for piece in filter(str.strip, _PIECE.split(said[0])):
        if _CLOSER.match(piece):
            closing = True
        elif not piece.strip(" .!?") or (closing and _STILL_CLOSING.match(piece)):
            continue        # "reply with the path and the new value"
        else:
            pieces.append(piece)
    ref = re.compile(_REF if paths else _BARE, re.I)
    here = ref.search(pieces[0]) if pieces else None
    if here is None:
        return None
    # "On /stage/four, set ...": the order is the next piece.
    alone = _INTRO.match(pieces[0][:here.start()]) and not pieces[0][here.end():].strip(" .!?")
    order, rest = (pieces[1:2], pieces[2:]) if alone else (pieces[:1], pieces[1:])
    words = _ANY_PATH.sub(" ", ref.sub(" ", " ".join(order + rest)))
    if not order or _A_NODE.search(words) or _AND_THEN.search(words):
        return None
    settings = [_SETTING.match(p) for p in rest]
    if not all(settings):
        return None
    return (paths or [""])[0], (names or [""])[0], [m.group(1) for m in settings]


def _hinted(request, node, named):
    """The request may mean ``node``: a word of its path that the named node's doesn't have,
    also inside "fill light" for fill_light, or the panel's own line holds it."""
    context = _CONTEXT.match(request or "")
    if context and any(_related(node, p) for p in re.findall(_PATH, context.group(0))):
        return True
    said = _ANY_PATH.sub(" ", _CONTEXT.sub("", request or "")).lower()
    words, run = set(re.findall(r"[a-z]+", said)), re.sub(r"[^a-z]", "", said)
    for part in set(node.split("/")) - set(named.split("/")):
        for token in re.findall(r"[a-z]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", part).lower()):
            if len(token) > 1 and (token in words or (len(token) > 4 and token in run)):
                return True
    return False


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
    if tool not in ("houdini_set_parm", "houdini_set_parms", "houdini_set_keyframe", "houdini_delete_node"):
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
            logger.debug("%s could not be read", name, exc_info=True)
            continue
        said.append("%s is %s" % (name, value if len(value) <= 80 else value[:79] + "\u2026"))
    return said[:_SHOWN]


def _look(fn):
    import hou

    from synapse.server.main_thread import run_on_main
    return run_on_main(lambda: fn(hou), timeout=_LOOK_SECONDS, record_stall=False, record_wait=False,
                       label="panel:named_node")


def _same_type(one, other):
    return one.type().nameWithCategory() == other.type().nameWithCategory()


def stray(request, tool, given, made=()):
    """``{"named", "node", "holds"}`` when this edit is for another node than the one the
    request is about, else None. ``made``: nodes this request created. A look that fails
    holds nothing back."""
    edited = _edited(tool, given)
    about = plain(request) if edited else None
    if about is None:
        return None
    path, name, settings = about

    def look(hou):
        for node, parms in edited:
            there = hou.node(node)
            named = _node_at(hou, path or "%s/%s" % (node.rsplit("/", 1)[0], name))
            if there is None or named is None or not _same_type(named, there):
                continue
            known, node = named.path(), there.path()
            if (_related(known, node) or any(_related(node, str(m)) for m in made or ())
                    or _hinted(request, node, known) or any(named.parm(n) is None for n in settings)):
                continue
            return {"named": known, "node": node, "holds": _held(named, parms)}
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


def way_on(found):
    return "If you meant %s, name it in the request. If not, start a new chat for this one." % found["node"]


def stopped(found, changed=()):
    """The ending when the model sends the same wrong edit again. ``changed``: the nodes this
    request did change."""
    if any(_related(found["named"], str(c)) for c in changed or ()):
        said = "I changed %s, and then stopped: I kept trying to change %s too." % (found["named"], found["node"])
    else:
        said = "I stopped: you named %s, and I kept trying to change %s instead." % (found["named"], found["node"])
    return "%s That edit was not made. %s" % (said, way_on(found))


def refused(call):
    """The panel kept this edit back because the request names another node."""
    result = call.get("result")
    return (call.get("is_error") is True and isinstance(result, dict)
            and result.get("reason") == REASON and result.get("dispatched") == "no")


#: What these changed does not show in their input and result.
_CHANGES_ANYTHING = ("execute", "batch", "recipe", "instantiate", "scene_template", "assemble", "propose")


def _only_looked(call):
    """A sim cache call that changed no node: an estimate, a status, a stop, or a run that
    came back with a question. Its tool counts as a change, because a run can start a job."""
    if call.get("name") != "synapse_sim_cache":
        return False
    result = call.get("result") if isinstance(call.get("result"), dict) else {}
    return (call.get("input") or {}).get("action") != "run" or result.get("state") in ("needs_yes", "refused")


def note(request, calls, held=None):
    """The line for a request that named a node and never touched it, or "". ``held``: the
    last edit ``stray`` kept back, which also knows a node named without its path."""
    from synapse.panel.claim_check import _changes_scene, _receipt_call
    from synapse.panel.turn_check import _changed_node
    from synapse.panel.unlooked import _paths_in
    paths = [p.rsplit(".", 1)[0] for p in ordered(request)[0]]
    if held and not any(_related(held["named"], p) for p in paths):
        paths.append(held["named"])
    unsure = [] if paths else [p.rsplit(".", 1)[0] for p in _pointed_at(request)]
    paths = paths or unsure
    if not paths:
        return ""
    ran = [c for c in map(_receipt_call, calls or ()) if _changes_scene(c.get("name")) and c.get("is_error") is False]
    if any(part in str(c.get("name")) for c in ran for part in _CHANGES_ANYTHING) or not (ran or held):
        return ""
    touched = _paths_in(ran)
    if any(_related(p, t) for p in paths for t in touched):
        return ""
    changed = list(dict.fromkeys(filter(None, (
        _changed_node(c.get("name"), c.get("input") or {}, c.get("result")) for c in ran
        if not _only_looked(c)))))
    names, others = " and ".join(paths[:3]), ", ".join(changed[:3])
    if unsure and not _like(paths[0], changed):
        return ""
    about = plain(request) if len(paths) == 1 else None
    if not held and not (about and _like(paths[0], changed, request, about[2])):
        # A brighter table may well be a change to its shader: say where it went, no more.
        return "\n\n%s itself did not change. This request changed %s." % (names, others) if changed else ""
    line = "Check: you named %s, and this request did not change it." % names
    if changed:
        line += " It changed %s." % others
    if held:
        line += " An edit to %s was stopped." % held["node"]
    return "\n\n" + line


def _like(path, changed, request="", settings=()):
    """One of the changed nodes is of the same type as the one at ``path``, and the request
    has no word for it."""
    def look(hou):
        named = _node_at(hou, path)
        if named is None or any(named.parm(n) is None for n in settings):
            return False
        others = [hou.node(c) for c in changed]
        return any(o is not None and _same_type(named, o) and not _hinted(
            request, o.path(), named.path()) for o in others)
    try:
        return bool(_look(look))
    except Exception:  # noqa: BLE001
        logger.debug("the changed nodes were not compared", exc_info=True)
        return False
