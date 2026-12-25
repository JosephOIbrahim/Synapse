"""What the reply leaves open: a tool's warning, and how the picture looks.

``claim_check`` compares a reply with the calls behind it, and an edit that ran backs
"I changed it". Two things it can't see. A call can succeed and still warn that it had no
effect. And no call shows what the camera sees or which way a light faces, so "the lamp is
in frame" is a guess, however many edits ran (a test without help: 12 such replies, no line
under any of them). The words here say what was not checked; they don't say it is wrong.

Text only: no tools, no Qt, no hou.
"""
from __future__ import annotations

import json
import re

from synapse.panel.change_claims import (_DID, _EARLIER, _HYPOTHETICAL, _NO_FAILURE, _OFFER, _plain, change_claims,
                                         reports_work)
from synapse.panel.claim_check import (_ADMITS_RE, _changes_scene, _claimed, _may_have_changed, _receipt_call,
                                       done_after_error, failed_edits, last_failure_told)

#: Tools that return a picture or measure one. The others only talk about rendering.
_LOOKS = ("capture", "render", "viewport", "picture", "sight")
_NO_PICTURE = ("settings", "assess_render", "render_farm", "render_processes", "render_stop", "render_ready",
               "render_passes")
#: vision_attach's note under a capture that a model never got.
_NOT_SENT = ("the capture was NOT sent", "capture not attached:")
_WARNING_CHARS = 220

# What is seen: in frame, visible, "you should see", "looks like glass".
_SEEN = re.compile(
    r"\byou(?:'ll| will| should| can)?\s+(?:now\s+)?(?:be able to\s+)?see\b(?!\s+(?:it|this|that|them|the \w+)\s+in the (?:network|parameter))"
    r"|\b(?:in|inside|within|out of|outside|fills?|filling|centered in|cut off by)\s+(?:the\s+|your\s+)?(?:\w+(?:'s)?\s+)?(?:frame|shot|view|picture|field of view)\b(?!\s+(?:\d|layer|file|name|path|range|number|rate|node|menu))"
    r"|\b(?:fully|clearly|entirely|completely|now|is|are|be|stays?|whole \w+)\s+visible\b"
    r"|\blooks?\s+(?!(?:at|for|up|into|in|through|over)\b)\w+"
    r"|\bshould\s+(?:now\s+|all\s+|both\s+)?(?:look|appear|show|read as)\b"
    r"|\bshould\s+(?:now|all|both)\s+(?:be|have|sit)\b"
    # "The wall should be matte green": what the edit is hoped to give. A number is advice.
    r"|\b(?:the|your)\s+\w+\s+should\s+be\s+(?!(?:able|enough|fine|ok(?:ay)?|careful|set|used|kept|done|between|close|low|high|a|an|the|in|on|at)\b)[^.\d]*$", re.I)
# Which way it points. "points to /materials/x" is a path, not a direction.
_AIMED = re.compile(
    r"\b(?:faces?|facing|aims?|aimed|aiming|points?|pointing|pointed|angled|tilted|shines?|shining|directed)\s+"
    r"(?:(?:straight|directly|back|right|slightly)\s+)?"
    r"(?:(?:at|to|towards?|onto|into|down|up|in|inwards?|downwards?|upwards?|outwards?|away)\b(?!\s+(?:the\s+)?[`'\"]?(?:/|(?:\w+\s+)?(?:material|prim|path|file|node|input|layer)\b))"
    r"|(?:the|your)\s+\w+)", re.I)
# Seen in an editor, not in the picture: "in the parameter view", "the network looks clean".
_IN_AN_EDITOR = re.compile(r"\b(?:parameters?|networks?|scene graph|graph|tree|spreadsheet|pane|panel|editor|list|console|"
                           r"tab|menu|wir(?:es?|ing)|chain|layout|nodes?|expression|code|file|frame range|timeline)\b", re.I)
_CAN_POINT = re.compile(r"\b(?:cam(?:era)?s?|\w*lights?|lamps?|sun|spots?|spotlight|keys?|rims?|fills?|beams?|lens)\b", re.I)
_LIGHTS = re.compile(r"\b(?:washes|lights up|illuminates|wraps around)\s+(?:the|your)\b", re.I)
_HEDGED = re.compile(r"\b(?:if|when|once|unless|would|could|might|may|to (?:see|make|check|face|aim|point)|so (?:that )?you can|"
                     r"have(?:n't| not)|did(?:n't| not)|can(?:'t|not)|not (?:checked|looked|sure))\b", re.I)
_INSTRUCTS = re.compile(r"^\W*(?:\d+[.)]\s*)?(?:look|check|open|switch|go|select|press|click|set|use|try|ask|make sure)\b", re.I)


def about_the_picture(reply: str):
    """``(seen, aimed)``: the reply says what is seen, and which way something points."""
    seen = aimed = False
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", _plain(reply or "")):
        sentence = sentence.strip().rstrip(".!")
        if (not sentence or sentence.endswith("?") or _INSTRUCTS.match(sentence)
                or _HEDGED.search(sentence) or _OFFER.search(sentence)):
            continue
        seen = seen or bool(_SEEN.search(sentence) and not _IN_AN_EDITOR.search(sentence))
        aimed = aimed or bool((_AIMED.search(sentence) and _CAN_POINT.search(sentence)) or _LIGHTS.search(sentence))
    return seen, aimed


def _warnings(result):
    if not isinstance(result, dict):
        return []
    # set_parm says "no effect" under a key of its own (stage_noop.warning).
    noop = result.get("noop_warning")
    found = [result.get("warning"), noop.get("note") if isinstance(noop, dict) else noop] + list(result.get("warnings") or ()
                                           if isinstance(result.get("warnings"), (list, tuple)) else ())
    return [" ".join(w.split()) for w in found if isinstance(w, str) and w.strip()]


def open_warning(calls) -> str:
    """The last warning of a change that went through, unless the same tool then ran again
    without one, or the node is gone. A value set on one node says nothing about another."""
    last, gone = {}, set()
    for call in calls or ():
        name, result = call.get("name"), call.get("result")
        if call.get("is_error") is not False or not _changes_scene(name):
            continue
        if isinstance(result, dict) and result.get("deleted"):
            gone.update(result["deleted"] if isinstance(result["deleted"], (list, tuple)) else [str(result["deleted"])])
        said = _warnings(result)
        node = next((result[k] for k in ("node_path", "node", "path", "target") if isinstance(result.get(k), str)),
                    "") if isinstance(result, dict) else ""
        key = (name, node if name in ("houdini_set_parm", "houdini_set_keyframe") else "")
        last.pop(key, None)
        if said:
            last[key] = (said[0], node)
    kept = [text for text, node in last.values() if node not in gone]
    return kept[-1] if kept else ""


#: What a warning is about, and the ways a reply passes that on in words of its own. Everyday
#: words ("the effect is a brighter key", "clearer now") would hide the line under a false claim.
_TOLD = (
    (re.compile(r"\beffect\b|changed the stage|inactive|disabled|hidden", re.I), re.compile(
        r"\b(?:already (?:at|had|has|there|\d)|unchanged|disabled|inactive|hidden|greyed|ignored?|"
        r"same as before|stay(?:s|ed) the same|"
        r"(?:chang\w*|did|does|do) nothing|nothing\b[^.!?;]{0,30}\bchang\w*|"
        r"(?:no|not|\w+n't|never|without)\b[^.!?;]{0,40}\b(?:chang\w*|effects?|affect\w*|visible|active|move\w*|differen\w*))\b", re.I)),
    (re.compile(r"\bremoved\b", re.I), re.compile(
        r"\b(?:remov\w*|delet\w*|dropp(?:ed|ing)|gone|lost|los(?:es?|ing)|clear(?:s|ed|ing)|discard\w*|fewer|no longer|"
        r"(?:shorten|reduc|lower|trimm)\w*|cut|from \d+ (?:down )?to \d+|was \d+)\b", re.I)),
)
_PLAIN_WORD = re.compile(r"(?<![\w/.:])[a-z]{5,}(?![\w/:]|\.\w)", re.I)


def _passed_on(warning, reply) -> bool:
    """The reply may well have told the warning, in its own words or the warning's. The
    line says that something was left out, so any doubt keeps it back."""
    said = _plain(reply or "").replace("\u2019", "'")
    if _ADMITS_RE.search(said) or "warn" in said.lower():
        return True
    if any(about.search(warning) and told.search(said) for about, told in _TOLD):
        return True
    theirs = {w.lower() for w in _PLAIN_WORD.findall(warning)}
    return len(theirs) > 2 and 2 * len(theirs & {w.lower() for w in _PLAIN_WORD.findall(said)}) >= len(theirs)


def _looked(call) -> bool:
    name = str(call.get("name"))
    return (call.get("is_error") is False and any(part in name for part in _LOOKS)
            and not any(part in name for part in _NO_PICTURE)
            and not any(said in str(call.get("result")) for said in _NOT_SENT))


#: Other ways a reply owns up to what is not done. Only for the line about it: beside a plain
#: "Done" they are not enough to let the reply stand.
_OWNS_UP = re.compile(r"\b(?:stayed|still (?:at|on|has|reads)|unchanged|left (?:alone|as)|read[ -]only|reject\w*|unlock\w*|"
                      r"(?:one|two|three|[1-9]) (?:out )?of (?:the )?(?:two|three|four|five|six|[2-9]))\b", re.I)
_ROOT = r"/(?:obj|stage|mat|out|img|shop|tasks|ch)/[\w/.-]*\w"
_CHANGED = r"(?:%s|deleted|removed|added|created|built|connected|wired|made)" % _DID
#: Words between the verb and the node that keep the node its object: "set the exposure on".
_BETWEEN = (r"(?:\s+(?!(?:to|into|onto|from|against|relative|above|below|under|near|like|than|match\w*|of|before|"
            r"after|with|as|at|so|and|but|except|which|that)\b)[\w'-]+){0,4}?")
_CHANGED_IT = re.compile(r"\b" + _CHANGED + r"\b" + _BETWEEN + r"(?:\s+(?:on|for|of))?\s+[`'\"\u201c]?(" + _ROOT + ")", re.I)
_IT_CHANGED = re.compile(r"(?:^\W*|\b(?:on|of)\s+)[`'\"\u201c]?(" + _ROOT + r")[`'\"\u201d]?(?:'s\s+\w+)?\s+(?:(?:has\s+been|"
                         r"was|is\s+now|now)\s+(?:also\s+)?" + _CHANGED + r"(?!\s+by\b)|(?:is\s+now|now\s+reads)\s+-?\d)", re.I)
_NOT_THIS = re.compile(r"\b(?:no|not|nothing|never|alone|unchanged|you)\b|n't\b", re.I)
#: What these change does not show in their input and result.
_CHANGES_ANYTHING = ("execute", "batch", "recipe", "instantiate", "build_graph", "scene_template", "assemble", "propose")


def untouched_nodes(reply, calls, earlier=(), asked=""):
    """Nodes the reply names by their whole path as changed, when edits ran and none of
    them, nor an earlier request's, names that node or one above or below it. A bare name
    is prose too often to judge. A node that ``asked``, the artist's request, names by its
    path is what the reply is about: there an earlier request's edit is no excuse, and its
    name in code quotes counts too."""
    asked = re.sub(r"\A\[Context: [^\]\n]*\]\n", "", asked or "")       # the panel's own line, not the artist's
    wanted = {p.rsplit(".", 1)[0] for p in re.findall(_ROOT, asked)}
    for path in wanted:
        leaf = path.rsplit("/", 1)[-1]
        if sum(p.rsplit("/", 1)[-1] == leaf for p in wanted) == 1:
            reply = re.sub(r"`%s`" % re.escape(leaf), lambda _: "`%s`" % path, reply or "")
    changing = [c for c in map(_receipt_call, calls or ()) if _changes_scene(c.get("name"))]
    if not changing or any(part in str(c.get("name")) for c in changing for part in _CHANGES_ANYTHING):
        return []
    now = _paths_in(changing)
    changing += [c for c in map(_receipt_call, earlier or ()) if _changes_scene(c.get("name"))]
    known = _paths_in(changing)
    anything = any(part in str(c.get("name")) for c in changing for part in _CHANGES_ANYTHING)
    out = []
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", _plain(reply or "")):
        if (sentence.rstrip().endswith("?") or _EARLIER.search(sentence) or _HYPOTHETICAL.search(sentence)
                or _NOT_THIS.search(sentence)):
            continue
        for pattern in (_CHANGED_IT, _IT_CHANGED):
            for path in pattern.findall(sentence):
                path = path.rsplit(".", 1)[0]       # "/stage/fill.intensity"
                if anything and path not in wanted:
                    continue
                if path not in out and not any(k == path or k.startswith(path + "/") or path.startswith(k + "/")
                                               for k in (now if path in wanted else known)):
                    out.append(path)
    return out


def _paths_in(calls):
    found = set(re.findall(_ROOT, " ".join(json.dumps([c.get("input"), c.get("result")], default=str) for c in calls)))
    return found | {k.rsplit(".", 1)[0] for k in found}


def _told_there(reply, node, told) -> bool:
    """Every sentence about ``node`` speaks of one setting, and that one has a line of its own."""
    named = {n.lower() for path, said in told or () if path == node for n in said}
    about = [s for s in re.split(r"(?<=[.!?;])\s+|\n+", _plain(reply or "")) if node in s]
    return bool(named and about) and all(
        not re.search(r",|\b(?:and|with|plus|while|also)\b", s, re.I) and any(re.search(r"(?<!\w)%s(?!\w)" % re.escape(n), s.replace(node, "", 1), re.I)
                                              for n in named) for s in about)


def _claims_work(reply):
    return bool(change_claims(reply) or _claimed(reply) or reports_work(reply))


def note(reply: str, calls, earlier=(), told=(), asked="", nodes=True) -> str:
    """The lines under ``reply``, or "". ``told``: values that have a line of their own
    (asked_values.note). ``asked``: the artist's request. ``nodes`` False:
    a line above already names the node that did not change (named_node.note)."""
    lines = []
    warning = open_warning(calls)
    if warning and not _passed_on(warning, reply):
        if len(warning) > _WARNING_CHARS:
            warning = warning[:_WARNING_CHARS].rsplit(" ", 1)[0] + " ..."
        lines.append("Check: the reply leaves out a warning from this request: %s" % warning)
    failed = failed_edits(calls, told)
    said = _NO_FAILURE.sub("", reply or "")
    done = done_after_error(reply, calls)
    if done and not last_failure_told(told, calls):
        # The last failure has a line of its own (claim_check.reply_note). Any other is named here.
        last = failed_edits([c for c in calls if _changes_scene(c.get("name"))][-1:], told)
        failed = [f for f in failed if f not in last]
    if (failed and not _ADMITS_RE.search(said) and not _OWNS_UP.search(said) and (done or _claims_work(reply))
            and (done or any(_may_have_changed(_receipt_call(c)) for c in calls))):
        lines.append("Check: the reply leaves out what did not work: %s." % "; ".join(failed[:3]))
    named = [n for n in untouched_nodes(reply, calls, earlier, asked) if not _told_there(reply, n, told)] if nodes else []
    if named:
        lines.append("Check: no change in this request touched %s." % ", ".join(named[:3]))
    if any(_changes_scene(c.get("name")) for c in calls or ()) and not any(map(_looked, calls)):
        seen, aimed = about_the_picture(reply)
        if seen or aimed:
            what = " and ".join(["what you see"] * seen + ["which way things point"] * aimed)
            lines.append("Not checked: SYNAPSE did not look at a picture for this reply. "
                         "Look through the camera before relying on what it says about %s." % what)
    return ("\n\n" + "\n".join(lines)) if lines else ""
