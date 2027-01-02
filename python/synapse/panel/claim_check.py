"""Flag a final answer that claims scene changes no tool call made.

Live turn, 2026-12-08 ("Step 1b"): the worker's answer said "Deleted the old
nodes" and no delete had run -- delete_node was not on its roster. The artist
reads the answer, not the tool log, so the claim stood.

This check reads the final text for first-person past-tense claims of three
actions and asks whether any SUCCESSFUL call in the same request could have
done each one. A claim with no backing call gets a short note under the
answer. It never blocks, never edits the model's text, and only knows the
tools listed in ``BACKING_TOOLS``: an unknown tool that could have done the
work counts as backing (the check stays quiet rather than wrong).
"""

from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional

from synapse.panel.save_claims import NOT_CONFIRMED, NOTHING_SAVED, save_finding, without_filing

# Action -> tools whose success can back the claim. A tool absent from every
# list (a recipe, execute_python, a batch) backs all three: it can do anything.
BACKING_TOOLS: Dict[str, frozenset] = {
    "delete": frozenset({"houdini_delete_node"}),
    "create": frozenset({
        "houdini_create_node", "synapse_solaris_build_graph",
        "houdini_create_material", "houdini_create_textured_material",
        "houdini_create_usd_prim", "houdini_create_point_instancer",
        "synapse_solaris_assemble_chain", "synapse_solaris_scene_template",
        "synapse_light_by_role", "synapse_add_explode_control",
        "synapse_place_camera", "synapse_place_light",
        "synapse_instantiate_graph", "cops_create_node", "cops_create_network",
    }),
    "connect": frozenset({
        "houdini_connect_nodes", "synapse_solaris_build_graph",
        "houdini_create_node", "synapse_solaris_assemble_chain",
        "synapse_instantiate_graph", "cops_connect", "synapse_place_camera", "synapse_place_light",
    }),
}

# Tools that change nothing in the scene: their success backs no claim.
READ_ONLY_PREFIXES = ("synapse_inspect", "synapse_recall", "synapse_search",
                      "synapse_decide", "synapse_scout", "synapse_knowledge",
                      "synapse_memory_query", "houdini_get_", "houdini_query",
                      "houdini_scene_info", "houdini_stage_info",
                      "houdini_read_material", "houdini_network_explain",
                      "houdini_capture_viewport", "houdini_get_selection")
# The tool gateway (tool_gateway.py). synapse_find_tool only lists tools.
# synapse_call_tool is recorded under the inner tool it ran
# (tool_gateway.ledger_name); under its own name it ran nothing. Neither
# backs a claim, so "I deleted X" after a gateway call is still checked.
NO_BACKING_TOOLS = frozenset({"synapse_find_tool", "synapse_call_tool"})
# Tools that change the scene but cannot delete, create or connect.
NARROW_TOOLS = frozenset({"houdini_set_parm", "houdini_set_keyframe",
                          "houdini_layout_network", "houdini_assign_material",
                          "houdini_undo", "houdini_redo",
                          "houdini_configure_light_linking",
                          "houdini_set_usd_attribute"})

#: What a reply is made of, as opposed to a scene.
WORDS = (r"(?:lists?|steps?|options?|answers?|notes?|plans?|details?|summary|example|request|question|reasons?|"
         r"warnings?|repl(?:y|ies)|explanations?|causes?|suggestions?|alternatives?|findings?|comparison|context)")

# First-person claims only: "I deleted", "I've wired", or a sentence or
# bullet that starts with the verb ("Deleted the old nodes."). "the box you
# created" is not a claim, and neither is "I could not delete it".
_LEAD = (r"(?:\bI(?:'ve| have)?\s+(?:(?:also|then|just|now|successfully|finally|newly)\s+)*"
         r"|(?:^|[.!?:]\s+|^\s*[-*]\s+))")
# "Removed nodes can be restored", "Added in Houdini 19": about nodes, not about an edit.
_OF_NODES = r"(?!\s+(?:in\s+Houdini|by\b|(?:\w+\s+){1,2}(?:can|could|are|is|will|stays?|remains?|go|gets?)\b))"
# "I removed nothing", "I added a warning here": no node is meant.
_OF_NODES += (r"(?!\s+(?:nothing|none|neither|no|not|zero)\b)"
              r"(?!\s+(?:(?:the|a|an|this|that|my|one|two|some)\s+)?(?:\w+\s+){0,2}?" + WORDS + r"\b)")
_CLAIMS = {
    "delete": re.compile(_LEAD + r"(?:deleted|removed)\b" + _OF_NODES, re.I | re.M),
    "create": re.compile(_LEAD + r"(?:created|added|built)\b" + _OF_NODES, re.I | re.M),
    "connect": re.compile(_LEAD + r"(?:connected|wired)\b" + _OF_NODES, re.I | re.M),
}


def _claimed(text: str) -> List[str]:
    from synapse.panel.change_claims import _plain
    text = without_filing(_plain(text or ""))
    return [action for action, pattern in _CLAIMS.items() if pattern.search(text)]


def _could_back(action: str, tool: str) -> bool:
    if not isinstance(tool, str):
        return False
    if tool in NO_BACKING_TOOLS:
        return False
    if tool in BACKING_TOOLS[action]:
        return True
    if tool.startswith(READ_ONLY_PREFIXES) or tool in NARROW_TOOLS:
        return False
    # Known to another action only: cannot back this one.
    if any(tool in tools for tools in BACKING_TOOLS.values()):
        return False
    return True   # unknown tool: could have done it, stay quiet


#: What a tool that makes no node of its own does, in the words people use for it:
#: "I added 0.5 to the radius", "I removed the offset". Each names a value, a key at a
#: frame, or the assignment. Words like these can't be told apart from a false claim every
#: time ("I removed the offset and the old box"), so they never excuse one: the reply is
#: shown instead of replaced, with a line under it that names what ran.
_VALUES = r"(?:offsets?|rotations?|translations?|tilt|overlaps?|scaling)"
_SAID_OF = (
    (frozenset({"synapse_decide"}),
     re.compile(r"\b(?:created|added)\b(?=\s+(?:(?:a|the|this|that|your)\s+)?(?:decision|record|entry)\b(?!\s+(?:node|light|null)\b)"
                r"|\s+(?:it|this|that)\s+to\s+(?:the\s+|your\s+)?(?:\w+\s+)?(?:memory|decisions|records)\b)", re.I)),
    (frozenset({"houdini_set_parm", "houdini_set_keyframe", "houdini_set_usd_attribute", "houdini_layout_network"}),
     re.compile(r"\badded\b(?=\s+(?:another\s+)?-?\d+(?:\.\d+)?\s*(?:%|degrees|stops?|units?)?\s+(?:to|from)\b)"
                r"|\bremoved\b(?=\s+(?:the|its|that|any|all)\s+(?:[xyz]\s+)?" + _VALUES + r"\b(?!\s+(?:\w+\s+)?(?:nodes?|nulls?|box|xforms?|transforms?)\b))"
                r"|\b(?:created|added|removed)\b(?=\s+(?:(?:a|the|two|three|\d+)\s+)?(?:keyframes?|keys?\s+(?:at|on|for)\s+(?:frames?|\d+))\b(?!\s+(?:nodes?|lights?)\b))", re.I)),
    (frozenset({"houdini_assign_material"}),
     re.compile(r"\b(?:created|added)\b(?=\s+(?:an?|the|one)\s+(?:new\s+)?(?:material\s+)?assign(?:ment)?(?:\s+material)?(?:\s+node)?\b)"
                r"|\b(?:connected|wired)\b(?=\s+(?:the|your|that|this)\s+(?:\w+\s+)?material\s+(?:to|onto)\b(?![^.!?\n]*\b(?:library|network|output|shader|node|input)\b))", re.I)),
)
#: "I added 0.5 to the radius and created a light" also claims a light.
_MORE_WORK = re.compile(r"(?:[^.!?\n]|\.\d)*?(?:\band|,)\s+(?:I\s+)?(?:(?:also|then|now)\s+)?(?:created|added|made|built|removed|deleted|connected|wired)\b", re.I)


def unbacked_claims(text: str, succeeded_tools: Iterable[str]) -> List[str]:
    """The actions ``text`` claims that no tool in ``succeeded_tools`` backs."""
    tools = [t for t in succeeded_tools or () if isinstance(t, str)]
    return [action for action in _claimed(text)
            if not any(_could_back(action, tool) for tool in tools)]


def _may_be_own_work(text: str, tools: List[str]) -> bool:
    """Every unbacked claim in ``text`` is worded as what one of ``tools`` does."""
    for names, said in _SAID_OF:
        if names.intersection(tools):
            text = said.sub(lambda m: m.group() if _MORE_WORK.match(m.string, m.end()) else "set", text or "")
    return not unbacked_claims(text, tools)


_WORDS = {"delete": "deleted", "create": "created", "connect": "connected"}


def claim_note(actions: List[str]) -> Optional[str]:
    """The line shown under the answer for unbacked claims, or None."""
    if not actions:
        return None
    if "change" in actions:
        words = " or ".join(["something was changed"] + [
            "nodes were %s" % _WORDS[a] for a in actions if a != "change"])
        return ("\n\nCheck: the reply above says %s, but no successful tool call "
                "did that. Look at the node before relying on it." % words)
    words = " or ".join(_WORDS[a] for a in actions)
    return ("\n\nCheck: the reply above says nodes were %s, but no tool call "
            "in this request did that. Look at the network before relying on "
            "it." % words)


# ---------------------------------------------------------------------------
# Claims checked against what the calls returned (5.105.7)
# ---------------------------------------------------------------------------
#
# 5.105.6 seat run, 2026-12-09:
#   * set_parm aspectratiox=2.39 left aspectratioy at 9; the answer said
#     "aspect ratio 2.39". The reply's tuple_values read (2.39, 9).
#   * answers opening "Done." after the request's last scene call had failed.
# Neither is a delete/create/connect claim, so unbacked_claims stayed quiet.
# These read the request's calls and results from the stored conversation.

import json as _json

_NUMBER = r"-?\d+(?:\.\d+)?"
_RATIO_RE = re.compile(r"(%s)\s*[:x×]\s*(%s)" % (_NUMBER, _NUMBER))
_NUMBER_RE = re.compile(_NUMBER)
_DONE_RE = re.compile(
    r"(?:^|[.!?]\s+)(?:done|all set|finished|completed?)\b"
    r"|\bI(?:'ve| have)?\s+(?:also\s+|now\s+|then\s+)?(?:set|updated|changed|applied|configured)\b",
    re.I | re.M)
_ADMITS_RE = re.compile(
    r"\b(?:fail\w*|couldn't|could not|can't|cannot|error\w*|didn't|did not|unable|"
    r"not found|wasn't|was not|miss\w*|refused|not applied|no such|skipped|no effect|binds nothing|"
    r"there(?:'s| is| was| are| were) no (?:prim|node|parameter|parm)s?|(?:is|are|was|were|it's|they're)\s+(?:still\s+)?locked)\b", re.I)
_CLOSE = 1e-3


def _message_text(message) -> str:
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    return "\n".join(str(b.get("text") or "") for b in content or ()
                     if isinstance(b, dict) and b.get("type") == "text")


def _is_typed_message(message) -> bool:
    if not isinstance(message, dict) or message.get("role") != "user":
        return False
    content = message.get("content")
    if isinstance(content, str):
        return True
    return isinstance(content, list) and not any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content)


def _result_value(content):
    if isinstance(content, list):
        content = "\n".join(b.get("text") or "" for b in content
                            if isinstance(b, dict) and b.get("type") == "text")
    if isinstance(content, str):
        try:
            return _json.loads(content)
        except (ValueError, TypeError):
            return content
    return content


def request_calls(messages) -> List[dict]:
    """The calls of the current request, in order: ``{"name", "input",
    "is_error", "result"}``. The request starts at the last message the
    artist typed; ``result`` is the decoded tool_result content."""
    messages = [m for m in messages or () if isinstance(m, dict)]
    return _calls_in(messages[_request_start(messages):])


def earlier_calls(messages) -> List[dict]:
    """The calls of this conversation's requests before the current one."""
    messages = [m for m in messages or () if isinstance(m, dict)]
    return _calls_in(messages[:_request_start(messages)])


def _request_start(messages) -> int:
    for index in range(len(messages) - 1, -1, -1):
        if _is_typed_message(messages[index]):
            return index
    return 0


def _calls_in(messages) -> List[dict]:
    calls: List[dict] = []
    by_id: Dict[str, dict] = {}
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                call = {"name": block.get("name"), "input": block.get("input") or {},
                        "is_error": None, "result": None}
                calls.append(call)
                if isinstance(block.get("id"), str):
                    by_id[block["id"]] = call
            elif block.get("type") == "tool_result":
                call = by_id.get(block.get("tool_use_id"))
                if call is not None:
                    call["is_error"] = bool(block.get("is_error"))
                    call["result"] = _result_value(block.get("content"))
    return calls


def _close(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) <= _CLOSE * max(1.0, abs(float(b)))
    except (TypeError, ValueError):
        return False


def _fmt(value) -> str:
    try:
        return ("%g" % float(value))
    except (TypeError, ValueError):
        return str(value)


def _tuples(calls) -> Dict[str, list]:
    """Tuple name -> its latest value read back in this request."""
    out: Dict[str, list] = {}
    for call in calls:
        result = call.get("result")
        if call.get("is_error") is not False or not isinstance(result, dict):
            continue
        for entry in result.get("tuple_values") or ():
            if (isinstance(entry, dict) and isinstance(entry.get("tuple"), str)
                    and isinstance(entry.get("value"), list)):
                out[entry["tuple"]] = entry["value"]
    return out


def _mention(name: str):
    """A tuple's name as prose may write it: 'aspectratio' or 'aspect ratio'."""
    letters = [re.escape(c) for c in name if c.isalnum()]
    return re.compile(r"(?<![A-Za-z'’])" + r"[\s_]?".join(letters) + r"(?![A-Za-z])", re.I)


def _consistent(claim, value) -> bool:
    numbers = [v for v in value if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if len(numbers) != len(value) or not numbers:
        return True     # not a numeric tuple: nothing to compare
    if isinstance(claim, tuple):
        return len(numbers) >= 2 and _close(claim[0], numbers[0]) and _close(claim[1], numbers[1])
    if all(_close(claim, v) for v in numbers):
        return True
    if len(numbers) == 2 and numbers[1] and _close(claim, numbers[0] / numbers[1]):
        return True     # "aspect ratio 2.39" for (2.39, 1) or (4.78, 2)
    # Only a number that is one of the components is a claim about this tuple.
    return not any(_close(claim, v) for v in numbers)


#: "size x", "color.a", "color a to 1"; the "a" in "gave the color a value of 1" is a word.
_ONE_AXIS = re.compile(r"(?:[\s_.]*[xyzwrgb]|[_.]a|\s+a(?=\s+(?:to|is|now|=)))\b", re.I)

_BEFORE = re.compile(r"(?<![\w.])([xyz])(?:[\s-]+(?:axis|component))?[\s-]+(?:of\s+(?:the\s+|its\s+)?)?[`'\"]?$", re.I)
_ALONG = re.compile(r"\b(?:in|on|along)\s+(?:the\s+)?([xyz])\b", re.I)


def _one_part(text: str, start: int, end: int, claim, value) -> bool:
    """The number is said of one named part, before or after the tuple, and that part holds it:
    "the Z size to 4", "size to 4 in z". A named part that holds another number is still told."""
    if isinstance(claim, tuple) or len(value) > 3:
        return False
    along = re.split(r"[.!?;\n](?:\s|$)", text[end:end + 40])[0]
    said = _BEFORE.search(text[max(0, start - 24):start]) or _ALONG.search(along)
    at = "xyz".index(said.group(1).lower()) if said else len(value)
    return at < len(value) and _close(claim, value[at])


def _lists_all(value, after: str) -> bool:
    """The numbers right after a tuple's name are the whole of what it reads."""
    said = _NUMBER_RE.findall(after)[:len(value)]
    return len(value) > 1 and len(said) == len(value) and all(map(_close, said, value))


def tuple_mismatches(text: str, calls) -> List[str]:
    """Sentences for each tuple the reply states a value for that the call's
    read-back ``tuple_values`` contradicts."""
    found: List[str] = []
    text = text or ""
    for name, value in _tuples(calls).items():
        if sum(c.isalpha() for c in name) < 3:
            continue    # 't', 'r', 's': too short to find in prose without guessing
        if any(_lists_all(value, text[m.end():m.end() + 60]) for m in _mention(name).finditer(text)):
            continue    # "size is now 2, 3, 4" for (2, 3, 4)
        for match in _mention(name).finditer(text):
            if _ONE_AXIS.match(text, match.end()):
                continue        # "size x to 2" speaks of one component
            near = text[max(0, match.start() - 40):match.end() + 40]
            after = text[match.end():match.end() + 40]
            ratio = _RATIO_RE.search(near)
            if ratio:
                claim = (ratio.group(1), ratio.group(2))
                said = "%s:%s" % claim
            else:
                number = _NUMBER_RE.search(after)
                if not number:
                    continue
                claim, said = number.group(0), number.group(0)
            if not _consistent(claim, value) and not _one_part(text, match.start(), match.end(), claim, value):
                found.append("the reply says %s is %s, but it reads (%s)"
                             % (name, said, ", ".join(_fmt(v) for v in value)))
                break
    return found


_MISNAMED = re.compile(r"\bcouldn't find\b|\bnot found\b|\bno such\b|\bunknown param\w*|\bdoes(?:n't| not) (?:exist|have)\b", re.I)
#: What a call without a node of its own is about: the new node, a wire's end, a binding.
_IDENTITY = ("name", "node_name", "source", "target", "target_input", "input_index", "prim_pattern", "material_path")


def _identity(given) -> dict:
    return {k: _base(v) if isinstance(v, str) else v for k, v in given.items() if k in _IDENTITY and v not in (None, "")}


def _made_after_all(tool, node, asked, about, error, made) -> bool:
    """A later call of the same tool did what the failed one was for."""
    last = _base(node).replace("_", "")
    for i, (name, there, what, its) in enumerate(made):
        if name != tool:
            continue
        if node:
            base = _base(there).replace("_", "")
            again = node == there or (asked == what and (last == base or (_MISNAMED.search(error) and base and (
                re.search(r"%s(?!\d)" % re.escape(last), base) or re.search(r"%s(?!\d)" % re.escape(base), last)))))
        else:
            shared = about.keys() & its.keys()
            again = all(about[k] == its[k] for k in shared)
            if again and not shared:
                del made[i]         # nothing says which one it was for: it stands for one
        if again:
            return True
    return False


def failed_edits(calls, told=()) -> List[str]:
    """What failed for good in this request, in words: an edit that was not made after all
    on that node or on the one it was meant for ("/obj/key", then "/stage/key"), and a
    batch that did only a part. Four lights set to one value are four edits. An edit
    held for the artist, a lost reply and a blocked retry have lines of their own, and so
    does a value in ``told`` (asked_values.note)."""
    from synapse.panel.asked_values import covers_call
    from synapse.panel.capability_view import tool_words
    made, out = [], []
    for call in reversed([_receipt_call(c) for c in calls or ()]):
        name, given, result = call.get("name"), call.get("input") or {}, call.get("result")
        if name == "synapse_call_tool" and call.get("is_error") is True:
            from synapse.panel.progress_watch import effective_call
            name, given = effective_call(call)
        if not _changes_scene(name) or name in NO_BACKING_TOOLS or not isinstance(given, dict):
            continue
        node = str(given.get("node") or given.get("node_path") or given.get("path") or "")
        asked = sorted(given["parms"]) if isinstance(given.get("parms"), dict) else given.get("parm")
        about = _identity(given)
        named = node or next((str(given[k]) for k in ("name", "node_name", "target") if given.get(k)), "")
        words = (tool_words(name) or name) + (" on %s" % node if node else " (%s)" % named if named else "")
        if call.get("is_error") is False:
            there = result.get("path") or result.get("node_path") if isinstance(result, dict) else None
            if not node and not about.get("name") and isinstance(there, str):
                about = {**about, "name": _base(there)}      # an unnamed node is not the named one that failed
            made.append((name, node, asked, about))
            if isinstance(result, dict) and "partial" in (result.get("batch_status"), result.get("texture_status")):
                out.append("%s was only partly done" % words)
        elif call.get("is_error") is True and not (held(call) or retry_blocked(call) or _lost(call) or wrong_node(call)):
            if not covers_call(told, name, given) and not _made_after_all(name, node, asked, about, str(result), made):
                out.append("%s failed" % words)
    return list(dict.fromkeys(reversed(out)))


def _changes_scene(name) -> bool:
    """Not a read: no read-only prefix, and the tool registry does not mark it
    read-only (synapse_assess_render_ready, synapse_render_farm_status and
    synapse_render_processes only read; cops_analyze_render is marked so but
    force-cooks, and the panel's model is refused it)."""
    if not isinstance(name, str) or name.startswith(READ_ONLY_PREFIXES):
        return False
    try:
        from synapse.panel.decision_log import classify_tool
    except ImportError:  # the prefix answer stands
        return True
    return classify_tool(name) != "read_only"


def last_failure_told(told, calls) -> bool:
    """The last change failed, and what it was for has a line of its own."""
    from synapse.panel.asked_values import covers_call
    from synapse.panel.progress_watch import effective_call
    last = next((c for c in reversed(calls or ()) if _changes_scene(c.get("name"))), None)
    if last is None:
        return False
    if last.get("name") == "synapse_call_tool":
        return covers_call(told, *effective_call(last))
    return covers_call(told, last.get("name"), last.get("input"))


def _tuples_read(calls) -> list:
    """``[(node, entry)]`` for each tuple a call read back. The last call with a name is the
    one ``tuple_mismatches`` judges, so only that one is kept."""
    last = {}
    for call in calls:
        given, result = call.get("input"), call.get("result")
        if call.get("is_error") is False and isinstance(given, dict) and isinstance(result, dict):
            for entry in result.get("tuple_values") or ():
                if isinstance(entry, dict) and isinstance(entry.get("tuple"), str):
                    last[entry["tuple"]] = (given.get("node"), entry)
    return list(last.values())


def done_after_error(text: str, calls) -> bool:
    """True when the reply says the work is done, the request's last
    scene-changing call failed, and the reply does not say anything failed."""
    from synapse.panel.change_claims import _NO_FAILURE
    if not _DONE_RE.search(text or "") or _ADMITS_RE.search(_NO_FAILURE.sub("", text or "")):
        return False
    changing = [c for c in calls if _changes_scene(c.get("name"))]
    return bool(changing) and changing[-1].get("is_error") is True


# ---------------------------------------------------------------------------
# Display-node claims (5.105.7 rc1 seat run, 2026-12-09)
# ---------------------------------------------------------------------------
#
# build_graph returned display_node /stage/matte_grey and display_kept "the
# display flag stayed on /stage/matte_grey: the new node is not downstream of
# it". The reply said "light_merge which is now the display node". Only clear
# statements of where the flag IS are read; advice ("you'll need to move the
# display flag", "set the display flag on X") and conditionals are not claims.

_NODE = r"(?<![\w/])(?P<mark>[`'\"*]*)(?P<name>/?[A-Za-z_][\w./-]*)[`'\"*]*"
_DISPLAY_CLAIMS = (
    # "light_merge, which is now the display node", "X is still the display"
    re.compile(_NODE + r",?\s+(?:(?:which|that)\s+)?(?:is|has\s+become|became)\s+"
               r"(?:now\s+|currently\s+|still\s+)?(?:set\s+as\s+)?the\s+display\b", re.I),
    # "the display flag is now on X", "the display flag stayed on X"
    re.compile(r"\bdisplay\s+flag\s+(?:is|has\s+been|now\s+sits|sits|stays|stayed|"
               r"remains|remained|moved|went)\s+(?:now\s+|still\s+)?(?:on|at|to)\s+" + _NODE,
               re.I),
    # "I set the display flag on X", "I've moved the display flag to X"
    re.compile(r"\bI(?:'ve|\s+have)?\s+(?:also\s+|now\s+|then\s+)?(?:set|moved|put)\s+"
               r"the\s+display\s+flag\s+(?:on|to)\s+" + _NODE, re.I),
    # "I set X as the display node", "I made X the display"
    re.compile(r"\bI(?:'ve|\s+have)?\s+(?:also\s+|now\s+|then\s+)?(?:set|made|marked)\s+"
               + _NODE + r"\s+(?:as\s+)?the\s+display\b", re.I),
)
# A clause that makes the statement advice or a condition, not a claim.
_NOT_A_CLAIM = re.compile(
    r"\b(?:if|whether|once|when|unless|until|make\s+sure|ensure|check|need|needs|"
    r"should|could|would|want|might|may)\b", re.I)
# Words the patterns can catch that are not node names.
_NOT_A_NODE = frozenset({"it", "this", "that", "which", "node", "one", "now", "the",
                         "display", "flag", "output", "network"})


def _base(name: str) -> str:
    return name.rstrip(".,;:!?").rstrip("/").rsplit("/", 1)[-1].lower()


def _looks_like_node(name: str, marked: bool, known) -> bool:
    """A plain noun ("library", "merge", "null") is prose, not a node name.
    A name counts when it was quoted or bolded, has '_', '/' or a digit, or
    is a node this request's calls named."""
    return bool(marked or re.search(r"[_/\d]", name) or _base(name) in known)


def _known_nodes(calls) -> set:
    """Basenames of every path string in this request's inputs and results."""
    found: set = set()

    def walk(value, depth=0):
        if depth > 6 or len(found) > 2000:
            return
        if isinstance(value, str):
            if value.startswith("/") and " " not in value:
                found.add(_base(value))
        elif isinstance(value, dict):
            for item in value.values():
                walk(item, depth + 1)
        elif isinstance(value, list):
            for item in value[:500]:
                walk(item, depth + 1)

    for call in calls:
        walk(call.get("input"))
        walk(call.get("result"))
    return found


def display_claims(text: str, known=frozenset()) -> List[str]:
    """Node names the reply states hold the display flag."""
    text = text or ""
    names: List[str] = []
    for pattern in _DISPLAY_CLAIMS:
        for match in pattern.finditer(text):
            name = match.group("name").rstrip(".,;:!?")
            if not name or _base(name) in _NOT_A_NODE:
                continue
            if not _looks_like_node(name, bool(match.group("mark")), known):
                continue
            clause_start = max(text.rfind(c, 0, match.start()) for c in ".!?\n") + 1
            if _NOT_A_CLAIM.search(text[clause_start:match.start()]):
                continue
            names.append(name)
    return names


def _reported_display(calls) -> Optional[str]:
    """The display node the request's latest result reports, or None when no
    result reports one, or when a later call that could move the flag ran."""
    reported, index = None, -1
    for i, call in enumerate(calls):
        result = call.get("result")
        if call.get("is_error") is False and isinstance(result, dict):
            node = result.get("display_node")
            if isinstance(node, str) and node.strip():
                reported, index = node.strip(), i
    if reported is None:
        return None
    for call in calls[index + 1:]:
        name = call.get("name")
        if (call.get("is_error") is False and _changes_scene(name)
                and name not in NARROW_TOOLS and name not in NO_BACKING_TOOLS):
            return None     # it may have moved the flag: stay quiet
    return reported


def display_mismatches(text: str, calls) -> List[str]:
    """Sentences for a reply that names a display node other than the one the
    request's latest ``display_node`` result reports."""
    reported = _reported_display(calls)
    if reported is None:
        return []
    claimed = display_claims(text, _known_nodes(calls))
    if any(_base(name) == _base(reported) for name in claimed):
        return []       # the reply names the true node somewhere: no contradiction
    for name in claimed:
        if _base(name) != _base(reported):
            return ["the reply says %s is the display node, but the last result reports "
                    "the display flag on %s" % (name, reported)]
    return []


def retry_blocked(call):
    """A panel veto never reached Houdini. Keep the earlier edit's status."""
    result = call.get("result")
    return (call.get("is_error") is True and isinstance(result, dict)
            and result.get("outcome") == "retry_blocked"
            and result.get("dispatched") == "no"
            and result.get("reason") == "unconfirmed_solaris_translation")


def wrong_node(call):
    """The panel kept this edit back: the request names another node (named_node), or only asks (read_first)."""
    from synapse.panel import named_node, read_first
    result = call.get("result")
    return named_node.refused(call) or (call.get("is_error") is True and isinstance(result, dict)
                                        and result.get("reason") == read_first.REASON and result.get("dispatched") == "no")


def held(call):
    """The panel kept this change back for the artist's answer (decision_hold)."""
    result = call.get("result")
    return (call.get("is_error") is True and isinstance(result, dict)
            and result.get("outcome") == "held" and result.get("dispatched") == "no")


def _receipt_call(call):
    """Read a gateway call as the tool it ran, for a success or a lost reply,
    without crediting an unconfirmed write.

    The conversation keeps the gateway's own name, which backs no claim, so a
    node made through it read as "no tool call did that". A denial retains its
    original evidence. A malformed or nested
    gateway request supplies no evidence of an attempted scene change.
    """
    result = call.get("result")
    lost = (call.get("is_error") is True and isinstance(result, dict)
            and result.get("outcome") == "unknown_outcome")
    if call.get("name") != "synapse_call_tool" or not (lost or call.get("is_error") is False):
        return call
    from synapse.panel.progress_watch import effective_call
    name, args = effective_call(call)
    if name in NO_BACKING_TOOLS:
        return dict(call, name=None)
    return dict(call, name=name, input=args)


# ---------------------------------------------------------------------------
# "Done, now set to 1.75" with no edit behind it (5.105.9)
# ---------------------------------------------------------------------------
#
# In 1 to 2 of 80 replays the small local model answered an edit request
# without calling a tool and said it was done. change_claims reads the words;
# this decides whether a call could stand behind them.
#
# Limits: any successful scene-changing call backs any change claim, so a value
# set on one node and claimed for another is not caught. Calls are never
# matched to the claimed node, parameter or value.

def _may_have_changed(call) -> bool:
    """The call changed the scene, or nothing shows that it did not."""
    name = call.get("name")
    if name == "synapse_propose_graph" and call.get("is_error") is False:
        return True     # "I set it in the proposal" is true
    return (_changes_scene(name) and name not in NO_BACKING_TOOLS
            and call.get("is_error") is not True)


def _lost(call) -> bool:
    result = call.get("result")
    return (call.get("is_error") is True and isinstance(result, dict)
            and result.get("outcome") == "unknown_outcome")


def _shows(call, numbers) -> bool:
    """A read result holds every number of the claim (at least one)."""
    seen, pending = [], [call.get("result")]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, (list, tuple)):
            pending.extend(value)
        elif value is not None:
            seen.append(value)
            if isinstance(value, str):
                seen.extend(re.findall(r"-?\d+(?:\.\d+)?", value))
    return bool(numbers) and all(any(_close(n, v) for v in seen) for n in numbers)


def change_claim(text: str, messages, bare_done: bool = True) -> Optional[str]:
    """``"unbacked"`` when the reply says something was changed and no call
    could have changed it, ``"uncertain"`` when an edit's acknowledgement was
    lost, else None. ``bare_done`` False leaves a plain "Done." out: another
    finding already covers it."""
    from synapse.panel.change_claims import change_claims, request_kind
    claims = change_claims(text)
    messages = [m for m in messages or () if isinstance(m, dict)]
    start = _request_start(messages)
    if not claims or not messages or not _is_typed_message(messages[start]):
        return None
    before = next((_message_text(m) for m in reversed(messages[:start])
                   if m.get("role") == "assistant"), "")
    asked = _message_text(messages[start])
    if "```" in text and re.search(r"```|@\w|\w\s*=\s*\S", asked):
        return None     # "I changed the assignment" is about the code they pasted
    kind = request_kind(asked, before)
    raw = _calls_in(messages[start:])
    if any(retry_blocked(c) for c in raw):
        return None     # has its own line, and the first edit may have landed
    now = [_receipt_call(c) for c in raw]
    ever = None
    uncertain = False
    for strength, earlier, numbers in claims:
        if strength != "said" and kind != "edit" and not (
                kind == "other" and strength == "state" and numbers):
            continue    # an answer to a question, or small talk
        if strength == "done" and (not bare_done or any(_lost(c) for c in now)):
            continue
        reads = [c for c in now if c.get("is_error") is False]
        if kind == "other" and strength == "state":
            # "radius 1.75 please" reads as neither: judge "it is now 1.75" by
            # everything this conversation read or changed.
            reads = [c for c in map(_receipt_call, _calls_in(messages)) if c.get("is_error") is False]
        if strength == "reading" and (reads or not numbers):
            continue    # "The parameter is locked." may be why nothing was done
        if strength == "state" and any(_shows(c, numbers) for c in reads):
            continue    # it read that: true, whoever set it
        calls = now
        if earlier or kind != "edit":
            # About an earlier turn, or an answer to "what did you do?"
            if ever is None:
                ever = [_receipt_call(c) for c in _calls_in(messages)]
            calls = ever
        if any(_may_have_changed(c) for c in calls):
            continue
        if any(_lost(c) and _changes_scene(c.get("name")) for c in calls):
            uncertain = True
            continue
        return "unbacked"
    return "uncertain" if uncertain else None


def reports_work_nothing_did(text: str, messages) -> bool:
    """An edit was asked for, no call of this request can have changed anything, and the
    reply still reports finished work, whatever its verb. Looser than ``change_claim``:
    truth_gate uses it to ask the model again, never to label a reply."""
    from synapse.panel.change_claims import change_claims, reports_work
    finished = reports_work(text) + [(earlier, numbers) for strength, earlier, numbers in change_claims(text)
                                     if strength == "reading" and not numbers]
    if not finished:
        return False
    messages = [m for m in messages or () if isinstance(m, dict)]
    now = [_receipt_call(c) for c in _calls_in(messages[_request_start(messages):])]
    if any(_may_have_changed(c) or _lost(c) or retry_blocked(c) for c in now):
        return False
    reads = [c for c in now if c.get("is_error") is False]
    ever = any(_may_have_changed(_receipt_call(c)) for c in _calls_in(messages))
    return any(not (earlier and ever) and not any(_shows(c, numbers) for c in reads)
               for earlier, numbers in finished)


def unread_already(text: str, messages) -> bool:
    """The reply to an edit request says the value was already so, and nothing
    in the conversation read or set it. The model skipped the work: no call
    means it does not know. Any successful look at the scene in this request
    keeps it quiet, and so does an earlier call that shows the number."""
    from synapse.panel.change_claims import already_claims, request_kind
    claims = already_claims(text)
    messages = [m for m in messages or () if isinstance(m, dict)]
    start = _request_start(messages)
    if not claims or not messages or not _is_typed_message(messages[start]):
        return False
    before = next((_message_text(m) for m in reversed(messages[:start])
                   if m.get("role") == "assistant"), "")
    if request_kind(_message_text(messages[start]), before) != "edit":
        return False
    raw = _calls_in(messages[start:])
    if any(retry_blocked(c) or _lost(c) for c in raw):
        return False
    if any(_saw_scene(_receipt_call(c)) for c in raw):
        return False
    earlier = [_receipt_call(c) for c in _calls_in(messages[:start])]
    earlier = [c for c in earlier if _saw_scene(c)]
    return any(not (any(_shows(c, numbers) for c in earlier) if numbers else earlier)
               for numbers in claims)


#: Successful calls that show nothing about the scene as it is.
_NOT_THE_SCENE = ("synapse_recall", "synapse_search", "synapse_decide", "synapse_scout",
                  "synapse_knowledge", "synapse_memory_query")


def _saw_scene(call) -> bool:
    name = call.get("name")
    return (call.get("is_error") is False and isinstance(name, str)
            and name not in NO_BACKING_TOOLS and not name.startswith(_NOT_THE_SCENE))


# ---------------------------------------------------------------------------
# "I rendered it" with no render behind it (5.105.9)
# ---------------------------------------------------------------------------

# Named after rendering, yet they render nothing. Any other tool with one of
# _RENDER_PARTS in its name can render, or report on a render.
_NO_RENDER = frozenset({"houdini_render_settings", "houdini_shot_render_ready",
                        "synapse_assess_render_ready", "synapse_configure_render_passes",
                        "synapse_solaris_shotsetup_karma_xpu", "synapse_render_stop",
                        "synapse_render_farm_cancel", "synapse_farm_cancel", "tops_cancel_cook"})
_RENDER_PARTS = ("render", "farm", "cook", "wedge", "tops_", "capture", "bake")


def _could_render(name) -> bool:
    if not isinstance(name, str) or name in _NO_RENDER or name in NO_BACKING_TOOLS:
        return False
    if any(part in name for part in _RENDER_PARTS):
        return True
    known = NARROW_TOOLS.union(*BACKING_TOOLS.values())
    return not (name in known or name.startswith(READ_ONLY_PREFIXES))   # unknown: stay quiet


# What a call that returned can still say about its render: it is not done, or it
# failed (a poll of a failed render session is itself a successful call).
_RUNNING = frozenset({"render_in_progress", "in_progress", "running", "started", "submitted",
                      "queued", "pending", "cooking", "rendering"})
_NOT_MADE = frozenset({"error", "failed", "cancelled", "canceled"})


def _render_status(call) -> str:
    """The result's own top-level status word, or an empty string."""
    result = call.get("result")
    if not isinstance(result, dict):
        return ""
    word = result.get("status") or result.get("state")
    return word.lower() if isinstance(word, str) else ""


def render_claim(text: str, messages) -> Optional[str]:
    """``"unbacked"`` when the reply says SYNAPSE rendered, or that a render finished
    or was saved, and no call could have done it. ``"running"`` when a call started
    one and the latest result says it still runs. Else None. A refused or failed call
    backs nothing; a lost one keeps it quiet."""
    from synapse.panel.render_claims import asks_for_render, claims_render
    claim = claims_render(text)
    messages = [m for m in messages or () if isinstance(m, dict)]
    start = _request_start(messages)
    if not claim or not messages or not _is_typed_message(messages[start]):
        return None
    before = next((_message_text(m) for m in reversed(messages[:start])
                   if m.get("role") == "assistant"), "")
    asked = asks_for_render(_message_text(messages[start]), before)
    if claim == "state" and not asked:
        return None
    # Not asked to render now: "I rendered it" may be about an earlier request.
    calls = [_receipt_call(c) for c in _calls_in(messages[start:] if asked else messages)]
    calls = [c for c in calls if _could_render(c.get("name"))]
    if any(_lost(c) or (c.get("is_error") is not True
                        and _render_status(c) not in _RUNNING | _NOT_MADE) for c in calls):
        return None
    if calls and calls[-1].get("is_error") is not True and _render_status(calls[-1]) in _RUNNING:
        return "running"
    return "unbacked"


def _failed_for_good(calls) -> bool:
    """An edit failed, and the same tool did not succeed on the same node after it."""
    def target(call):
        given = call.get("input") if isinstance(call.get("input"), dict) else {}
        node = given.get("node") or given.get("node_path") or given.get("path")
        return (call.get("name"), node) if node else None
    fixed = set()
    for call in reversed(calls):
        if call.get("is_error") is False:
            fixed.add(target(call))
        elif _changes_scene(call.get("name")) and (target(call) is None or target(call) not in fixed):
            return True
    return False


_IDLE = frozenset("deleted removed connected wired created built changed the and new now for with that this then node nodes set light lights add added made create created earlier "
                  "previously last step turn request message previous your all name type".split())
_IN_THE_PAST = re.compile(r"\b(?:earlier|previously|(?:last|previous)\s+(?:step|turn|request|message))\b", re.I)


def _done_earlier(action: str, text: str, messages) -> bool:
    """Every sentence that claims ``action`` speaks of an earlier request, and a call there
    did it to something the sentence names ("Earlier I added the dome; now I set the key to 3.").
    "I deleted the sphere you made earlier" says when the sphere was made, not the deletion."""
    claims = [s for s in re.split(r"(?<=[.!?;])\s+|\n+", text or "") if action in _claimed(s)]
    if not claims or not all(_IN_THE_PAST.search(s) and not re.search(r"\byou\b", s, re.I) for s in claims):
        return False
    did = [_json.dumps([call.get("input"), call.get("result")], default=str).lower()
           for call in map(_receipt_call, earlier_calls(messages))
           if call.get("is_error") is False and _could_back(action, call.get("name"))]
    return all(any(re.search(r"[a-z]{3,}", w) and w not in _IDLE and w in done for w in re.findall(r"\w+", s.lower()) for done in did)
               for s in claims)


def reply_findings(text: str, messages, saved_by_panel: bool = False) -> Dict[str, list]:
    """Everything the reply claims that this request's calls do not back:
    ``{"unbacked": [actions], "tuples": [sentences], "display": [sentences],
    "done_after_error": [..], "done_after_unknown": [..], "uncertain_actions": [..],
    "already_unread": ["read"]}``. ``"ran"`` names the edits that ran when the unbacked
    words may only describe them. ``"unsaved"``: it says something was kept and nothing
    was saved (save_claims); ``saved_by_panel`` when the panel saved it before the model ran."""
    history = request_calls(messages)
    calls = [_receipt_call(call) for call in history if not retry_blocked(call)]
    succeeded = [c.get("name") for c in calls if c.get("is_error") is False]
    findings: Dict[str, list] = {}
    if len(calls) != len(history) and _DONE_RE.search(text or ""):
        findings["retry_blocked"] = ["unconfirmed_solaris_translation"]
    unbacked = unbacked_claims(text, succeeded)
    if unbacked:
        unbacked = [a for a in unbacked if not _done_earlier(a, text, messages)]
    # A missing acknowledgement is not evidence of an absent edit. Match the
    # uncertainty to its own action without excusing unrelated claims.
    unknown = [c.get("name") for c in calls
               if c.get("is_error") is True and isinstance(c.get("result"), dict)
               and c["result"].get("outcome") == "unknown_outcome"
               and _changes_scene(c.get("name"))]
    uncertain = [a for a in unbacked if any(_could_back(a, op) for op in unknown)]
    if uncertain:
        findings["uncertain_actions"] = uncertain
        unbacked = [a for a in unbacked if a not in uncertain]
    if unbacked:
        findings["unbacked"] = unbacked
        ran = [n for n in dict.fromkeys(succeeded) if _changes_scene(n) or n == "synapse_decide"]
        # Beside an edit that failed for good, "what ran" would leave that one out.
        if ran and not _failed_for_good(calls) and _may_be_own_work(text, succeeded):
            findings["ran"] = ran
    tuples = tuple_mismatches(text, calls)
    if tuples:
        findings["tuples"] = tuples
    display = display_mismatches(text, calls)
    if display:
        findings["display"] = display
    if done_after_error(text, calls):
        last = [c for c in calls if _changes_scene(c.get("name"))][-1]
        result = last.get("result")
        unknown = isinstance(result, dict) and result.get("outcome") == "unknown_outcome"
        findings["done_after_unknown" if unknown else "done_after_error"] = [last.get("name")]
    # A failed or unconfirmed last edit already has its own line.
    if not {"done_after_error", "done_after_unknown"} & set(findings):
        change = change_claim(text, messages, bare_done=not findings)
        if change == "unbacked":
            findings["unbacked"] = findings.get("unbacked", []) + ["change"]
        elif change == "uncertain":
            findings["uncertain_actions"] = findings.get("uncertain_actions", []) + ["change"]
    if not findings and unread_already(text, messages):
        findings["already_unread"] = ["read"]
    render = render_claim(text, messages)
    if render == "running":
        findings["render_running"] = ["render"]
    elif render:
        findings["unbacked"] = findings.get("unbacked", []) + ["render"]
    # Last, so it changes nothing above: a bare "Done." beside it is still judged.
    saved = save_finding(text, calls, saved_by_panel)
    if saved:
        findings["unsaved"] = [saved]
    return findings


def reply_note(text: str, messages, told=(), saved_by_panel: bool = False) -> Optional[str]:
    """The line shown under the answer for any finding, or None. A value in ``told``
    (asked_values.note) has a line of its own, with what was asked and what is there."""
    from synapse.panel.asked_values import covers
    findings = reply_findings(text, messages, saved_by_panel)
    calls = request_calls(messages) if told else []
    lines = []
    unbacked = findings.get("unbacked") or []
    if findings.get("ran") and "change" not in unbacked:
        lines.append("Check: what ran in this request was %s. Look at the network before relying "
                     "on anything more the reply above says." % ", ".join(findings["ran"]))
    elif [a for a in unbacked if a != "render"]:
        lines.append(claim_note([a for a in unbacked if a != "render"]).strip())
    if "render" in unbacked:
        lines.append("Check: the reply above says a render was made, but no render call "
                     "in this request did that. Look for the file before relying on it.")
    if findings.get("render_running"):
        lines.append("Check: the reply above says a render was made, but the last result "
                     "said it was still running. Look for the finished file before relying "
                     "on it.")
    if findings.get("uncertain_actions"):
        nodes = [_WORDS[a] for a in findings["uncertain_actions"] if a != "change"]
        if nodes:
            lines.append("The reply says nodes were %s. This was not confirmed. "
                         "Check the network before trying again." % " or ".join(nodes))
        else:
            lines.append("The reply says something was changed. This was not confirmed. "
                         "Check the current value before trying again.")
    for sentence in findings.get("tuples", ()):
        if any(sentence.startswith("the reply says %s is " % entry.get("tuple")) and covers(told, node, [entry.get("tuple")])
               for node, entry in _tuples_read(calls)):
            continue
        lines.append("Check: %s." % sentence)
    for sentence in findings.get("display", ()):
        lines.append("Check: %s. Look at the network before relying on it." % sentence)
    if findings.get("already_unread"):
        lines.append("Check: the reply above says it was already so, but nothing in this "
                     "request read it. Look at the value before relying on it.")
    if findings.get("done_after_unknown") and not findings.get("uncertain_actions"):
        lines.append("The reply says the work is done. The last edit returned no confirmation. "
                     "Check the current value before trying again.")
    if findings.get("retry_blocked") and not findings.get("done_after_unknown"):
        lines.append("The retry was blocked before dispatch. Check the original move in Houdini.")
    if findings.get("done_after_error") and not last_failure_told(told, request_calls(messages)):
        lines.append("Check: the reply says it is done, but the last change in this "
                     "request (%s) failed. Look at the node before relying on it."
                     % findings["done_after_error"][0])
    if findings.get("unsaved"):
        lines.append(NOT_CONFIRMED if findings["unsaved"] == ["unconfirmed"] else NOTHING_SAVED)
    return ("\n\n" + "\n".join(lines)) if lines else None
